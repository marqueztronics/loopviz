"""Local web backend. Holds loaded boards in memory (single user, localhost only)."""

from __future__ import annotations

import tempfile
import threading
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from loopviz.assumptions import SolverSettings
from loopviz.io.base import load_board
from loopviz.loop.analysis import analyze
from loopviz.loop.switching import analyze_switching
from loopviz.model.board import Board
from loopviz.model.loop import LoopDefinition
from loopviz.server.results import solution_to_json, switching_to_json
from loopviz.server.serialize import board_to_json
from loopviz.solver.dc import LoopError, loop_setup, solve_loop

STATIC_DIR = Path(__file__).parent / "static"


class LoopRequest(BaseModel):
    pads: str
    name: str = "loop"


class SolveRequest(BaseModel):
    pads: str
    name: str = "loop"
    components: dict[str, dict] = {}
    settings: dict = {}


class LoopSpec(BaseModel):
    pads: str
    name: str = "loop"
    components: dict[str, dict] = {}


class SwitchingRequest(BaseModel):
    on: LoopSpec
    off: LoopSpec
    settings: dict = {}


class HFRequest(BaseModel):
    loops: list[LoopSpec]  # [loop] or [on, off]
    freq_hz: float = 50e6
    cell_mm: float = 1.0
    settings: dict = {}


def create_app(initial_boards: list[str | Path] | None = None) -> FastAPI:
    app = FastAPI(title="loopviz", version="0.1")
    app.add_middleware(GZipMiddleware, minimum_size=2048)  # board JSON compresses ~5x
    boards: dict[str, Board] = {}
    cache: dict[str, dict] = {}

    def _add(board: Board) -> str:
        bid = chr(ord("a") + len(boards))
        boards[bid] = board
        return bid

    for p in initial_boards or []:
        _add(load_board(p))

    def _get(bid: str) -> Board:
        if bid not in boards:
            raise HTTPException(404, f"no board '{bid}'")
        return boards[bid]

    @app.get("/api/boards")
    def list_boards() -> list[dict]:
        return [{"id": k, "source": Path(b.source).name, "warnings": len(b.warnings)} for k, b in boards.items()]

    @app.get("/api/boards/{bid}")
    def get_board(bid: str) -> dict:
        if bid not in cache:
            cache[bid] = board_to_json(_get(bid), bid)
        return cache[bid]

    @app.post("/api/boards")
    async def upload_board(request: Request, filename: str = "upload.kicad_pcb") -> dict:
        """Upload a board as the raw request body (keeps us free of multipart deps)."""
        data = await request.body()
        suffix = Path(filename).suffix or ".kicad_pcb"
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / ("board" + suffix)
            p.write_bytes(data)
            try:
                board = load_board(p)
            except Exception as e:  # report parser problems to the UI instead of a 500
                raise HTTPException(400, f"could not load {filename}: {e}") from e
        board.source = filename
        return {"id": _add(board)}

    @app.post("/api/boards/{bid}/loop/validate")
    def validate_loop(bid: str, req: LoopRequest) -> dict:
        board = _get(bid)
        try:
            loop = LoopDefinition.parse(req.pads, req.name)
        except ValueError as e:
            return {"ok": False, "segments": [], "error": str(e)}
        segs = loop.segments(board)
        return {
            "ok": all(s.kind != "invalid" for s in segs),
            "pads": loop.to_text(),
            "segments": [
                {"index": s.index, "kind": s.kind, "net": s.net, "refs": list(s.refs), "problem": s.problem}
                for s in segs
            ],
        }

    @app.post("/api/boards/{bid}/solve")
    def solve(bid: str, req: SolveRequest) -> dict:
        """DC current-spreading solve of a loop plus its path, area and inductance estimate
        (synchronous; a few seconds on typical boards)."""
        board = _get(bid)
        try:
            loop = LoopDefinition.from_json({"name": req.name, "pads": req.pads, "components": req.components})
            res = solve_loop(board, loop, SolverSettings.from_json(req.settings))
        except (LoopError, ValueError) as e:
            raise HTTPException(422, str(e)) from e
        return solution_to_json(res, analyze(res, board))

    @app.post("/api/boards/{bid}/solve_switching")
    def solve_switching(bid: str, req: SwitchingRequest) -> dict:
        """On-state and off-state loops on one network; the hot loop is their difference."""
        board = _get(bid)
        try:
            on = LoopDefinition.from_json(req.on.model_dump())
            off = LoopDefinition.from_json(req.off.model_dump())
            sw = analyze_switching(board, on, off, SolverSettings.from_json(req.settings))
        except (LoopError, ValueError) as e:
            raise HTTPException(422, str(e)) from e
        return switching_to_json(sw)

    @app.get("/api/capabilities")
    def capabilities() -> dict:
        from loopviz.hf.fasthenry import find_fasthenry

        return {"fasthenry": find_fasthenry()}

    # FastHenry runs take seconds to many minutes, so they run as a background job that the UI
    # polls for progress (the step FastHenry is in) and can cancel. One job at a time: FastHenry
    # is single-threaded and memory-hungry, and FastHenry2 is one COM server.
    jobs: dict[str, dict] = {}
    jobs_lock = threading.Lock()

    @app.post("/api/boards/{bid}/hf")
    def start_hf(bid: str, req: HFRequest) -> dict:
        """Start a FastHenry run on one loop or an on/off pair (hot loop); returns the job id."""
        from loopviz.hf.fasthenry import HFCancelled, HFSettings, analyze_hf

        board = _get(bid)
        try:
            loops = [LoopDefinition.from_json(x.model_dump()) for x in req.loops]
            if len(loops) not in (1, 2):
                raise ValueError("give one loop, or the on- and the off-state loop")
            settings = SolverSettings.from_json(req.settings)
            loop_setup(board, loops, settings)  # report a bad loop now, not from inside the job
        except (LoopError, ValueError) as e:
            raise HTTPException(422, str(e)) from e
        with jobs_lock:
            if any(j["state"] == "running" for j in jobs.values()):
                raise HTTPException(409, "a FastHenry run is already in progress: wait for it or cancel it")
            jid = uuid.uuid4().hex[:12]
            job = {"id": jid, "state": "running", "progress": None, "result": None, "error": None,
                   "cancel": threading.Event(), "t0": time.monotonic(), "t_progress": time.monotonic()}
            jobs[jid] = job

        def update(snapshot: dict) -> None:
            job["progress"], job["t_progress"] = snapshot, time.monotonic()

        def work() -> None:
            try:
                hs = HFSettings(freq_hz=req.freq_hz, cell_mm=req.cell_mm)
                r = analyze_hf(board, loops, hs, settings,
                               on_progress=update, cancel=job["cancel"])
                job["result"], job["state"] = r.to_json(), "done"
            except HFCancelled:
                job["state"] = "cancelled"
            except Exception as e:  # noqa: BLE001 - reported to the UI as the job's error
                job["error"], job["state"] = str(e), "error"

        threading.Thread(target=work, daemon=True, name=f"fasthenry-{jid}").start()
        return {"job": jid}

    def _job(jid: str) -> dict:
        if jid not in jobs:
            raise HTTPException(404, f"no FastHenry job {jid}")
        return jobs[jid]

    @app.get("/api/hf/{jid}")
    def hf_status(jid: str) -> dict:
        """State (running | done | error | cancelled), progress steps, and the result when done."""
        job = _job(jid)
        out = {k: v for k, v in job.items() if k in ("id", "state", "progress", "result", "error")}
        if job["progress"] is not None and job["state"] == "running":  # times as of now, not of the last change
            now = time.monotonic()
            pr = out["progress"] = dict(job["progress"])
            pr["elapsed_s"] = round(now - job["t0"], 1)
            if pr["eta_s"] is not None:
                pr["eta_s"] = max(0.0, pr["eta_s"] - (now - job["t_progress"]))
        return out

    @app.post("/api/hf/{jid}/cancel")
    def hf_cancel(jid: str) -> dict:
        job = _job(jid)
        job["cancel"].set()
        return {"state": job["state"]}

    if (STATIC_DIR / "index.html").exists():
        app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
    else:

        @app.get("/", response_class=HTMLResponse)
        def no_frontend() -> str:
            return (
                "<h1>loopviz API is running</h1><p>The web UI is not built. Run <code>npm install && "
                "npm run build</code> in <code>web/</code>, or <code>npm run dev</code> for development.</p>"
            )

    return app
