"""What the web UI asks of loopviz, without any web framework.

Used by the local FastAPI server (``app.py``) and, in the browser-only build, by the Pyodide
Web Worker (``web/src/pyodide.worker.ts``), so both answer the same requests with the same
code. Requests and results are plain dicts (JSON); a problem the UI should show is raised as
``ApiError`` with an HTTP-like status.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from loopviz.assumptions import SolverSettings
from loopviz.io.base import load_board
from loopviz.loop.analysis import analyze
from loopviz.loop.switching import analyze_switching
from loopviz.model.board import Board
from loopviz.model.loop import LoopDefinition
from loopviz.server.results import solution_to_json, switching_to_json
from loopviz.server.serialize import board_to_json
from loopviz.solver.dc import LoopError, solve_loop


class ApiError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


class Session:
    """The boards one UI has open (single user)."""

    def __init__(self) -> None:
        self.boards: dict[str, Board] = {}
        self._json: dict[str, dict] = {}

    def add(self, board: Board) -> str:
        bid = chr(ord("a") + len(self.boards))
        self.boards[bid] = board
        return bid

    def get(self, bid: str) -> Board:
        if bid not in self.boards:
            raise ApiError(404, f"no board '{bid}'")
        return self.boards[bid]

    def list_boards(self) -> list[dict]:
        return [{"id": k, "source": Path(b.source).name, "warnings": len(b.warnings)} for k, b in self.boards.items()]

    def board_json(self, bid: str) -> dict:
        if bid not in self._json:
            self._json[bid] = board_to_json(self.get(bid), bid)
        return self._json[bid]

    def upload(self, data: bytes, filename: str = "upload.kicad_pcb") -> dict:
        suffix = Path(filename).suffix or ".kicad_pcb"
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / ("board" + suffix)
            p.write_bytes(data)
            try:
                board = load_board(p)
            except Exception as e:  # report parser problems to the UI instead of a 500
                raise ApiError(400, f"could not load {filename}: {e}") from e
        board.source = filename
        return {"id": self.add(board)}

    def validate_loop(self, bid: str, pads: str, name: str = "loop") -> dict:
        board = self.get(bid)
        try:
            loop = LoopDefinition.parse(pads, name)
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

    def solve(self, bid: str, req: dict) -> dict:
        """DC current spreading of a loop plus its path, area and inductance estimate."""
        board = self.get(bid)
        try:
            loop = LoopDefinition.from_json({"name": req.get("name", "loop"), "pads": req["pads"],
                                             "components": req.get("components", {})})
            res = solve_loop(board, loop, SolverSettings.from_json(req.get("settings", {})))
        except (LoopError, ValueError) as e:
            raise ApiError(422, str(e)) from e
        return solution_to_json(res, analyze(res, board))

    def solve_switching(self, bid: str, req: dict) -> dict:
        """On-state and off-state loops on one network; the hot loop is their difference."""
        board = self.get(bid)
        try:
            on = LoopDefinition.from_json({"name": "on", "components": {}, **req["on"]})
            off = LoopDefinition.from_json({"name": "off", "components": {}, **req["off"]})
            sw = analyze_switching(board, on, off, SolverSettings.from_json(req.get("settings", {})))
        except (LoopError, ValueError) as e:
            raise ApiError(422, str(e)) from e
        return switching_to_json(sw)
