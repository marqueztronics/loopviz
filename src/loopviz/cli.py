"""Command line entry point: ``loopviz analyze | serve | info | synth``."""

from __future__ import annotations

import json
import re
import webbrowser
from pathlib import Path

import typer

app = typer.Typer(add_completion=False, help="PCB current-loop visualizer (estimates, not a field solver).")


@app.command()
def serve(
    boards: list[Path] = typer.Argument(None, help="Board file(s) to open (.kicad_pcb)"),
    host: str = typer.Option("127.0.0.1", help="Bind address (keep it local)"),
    port: int = typer.Option(8765),
    open_browser: bool = typer.Option(True, "--open/--no-open", help="Open the UI in a browser"),
) -> None:
    """Start the local web UI."""
    import uvicorn

    from loopviz.server.app import create_app

    application = create_app(boards or [])
    url = f"http://{host}:{port}/"
    typer.echo(f"loopviz UI on {url}  (Ctrl+C to stop)")
    if open_browser:
        webbrowser.open(url)
    uvicorn.run(application, host=host, port=port, log_level="warning")


@app.command()
def analyze(
    board: Path = typer.Argument(..., help="Board file (.kicad_pcb)"),
    pads: str = typer.Option(None, "--pads", "-p",
                             help='Loop as text, e.g. "C1.1|C2.1 Q1.D Q1.S Q2.D Q2.S C1.2|C2.2"'),
    loop_file: Path = typer.Option(None, "--loop", "-l", help="Loop definition .loop.json (from the UI)"),
    name: str = typer.Option(None, help="Loop name (default: from the loop file, else 'loop')"),
    out: Path = typer.Option(Path("loopviz-report"), "--out", "-o", help="Output directory"),
    current: float = typer.Option(1.0, help="Loop current, A (results scale linearly)"),
    cell: float = typer.Option(None, help="Raster cell size, mm (default: automatic)"),
    window: float = typer.Option(10.0, help="Solve-window margin around the loop pads, mm (0 = whole board)"),
    png: bool = typer.Option(True, "--png/--no-png", help="Write PNG renders"),
) -> None:
    """Solve a loop and write a JSON report (and PNGs). Every number is an estimate."""
    from loopviz.assumptions import SolverSettings
    from loopviz.io.base import load_board
    from loopviz.loop.analysis import analyze as analyze_loop
    from loopviz.model.loop import LoopDefinition
    from loopviz.report.json_report import report_json
    from loopviz.solver.dc import LoopError, solve_loop

    if (pads is None) == (loop_file is None):
        raise typer.BadParameter("give exactly one of --pads or --loop")
    if loop_file is not None:
        loop = LoopDefinition.from_json(json.loads(loop_file.read_text(encoding="utf-8")))
    else:
        loop = LoopDefinition.parse(pads, "loop")
    if name:
        loop.name = name
    b = load_board(board)
    settings = SolverSettings(current_a=current, cell_mm=cell, window_margin_mm=window)
    try:
        res = solve_loop(b, loop, settings)
    except LoopError as e:
        typer.secho(f"error: {e}", fg="red", err=True)
        raise typer.Exit(2) from None
    a = analyze_loop(res, b)

    out.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", loop.name) or "loop"
    report = report_json(res, a, str(board))
    jpath = out / f"{stem}.json"
    jpath.write_text(json.dumps(report, indent=2), encoding="utf-8")
    written = [jpath]
    if png:
        from loopviz.report.render_png import render_cross_section, render_layers

        written += render_layers(res, a, b, out, stem)
        written.append(render_cross_section(res, a, b, out, stem))

    sm = report["summary"]
    typer.echo(f"{board.name} · loop '{loop.name}': {loop.to_text()}   (DC estimate, {current:g} A)")
    typer.echo(f"  loop inductance  {sm['loop_inductance_nh']:8.2f} nH"
               + (f"  (incl. {sm['package_inductance_nh']:.2f} nH packages)" if sm["package_inductance_nh"] else ""))
    typer.echo(f"  area, top view   {sm['area_top_mm2']:8.1f} mm²    vertical {sm['area_vertical_mm2']:.2f} mm²")
    typer.echo(f"  copper R         {sm['copper_resistance_mohm']:8.3f} mΩ    path {sm['path_length_mm']:.1f} mm")
    for s, g in zip(res.segments, a.segments, strict=True):
        extra = ", ".join(f"{x.ref} {x.share * 100:.0f} %" for x in s.branches) if len(s.branches) > 1 else ""
        r = f"{s.r_mohm:.3f} mΩ" if s.r_mohm is not None else ""
        typer.echo(f"   {s.index + 1}. {s.label:40s} {r:>11s} {g.l_nh:7.2f} nH  {extra}")
    for w in report["warnings"]:
        typer.secho(f"  warning: {w}", fg="yellow")
    for p in written:
        typer.echo(f"  wrote {p}")


@app.command()
def info(board: Path) -> None:
    """Print a summary of a board as loopviz sees it."""
    from loopviz.io.base import load_board

    b = load_board(board)
    typer.echo(f"{board.name}: {b.source_format} format {b.format_version}")
    for c in b.stackup.copper:
        typer.echo(f"  {c.name:8s} t={c.thickness_mm * 1000:.0f} µm  z={c.z_mm:.3f} mm")
    typer.echo(
        f"  {len(b.footprints)} footprints, {len(b.pads())} pads, {len(b.tracks)} tracks, {len(b.arcs)} arcs, "
        f"{len(b.vias)} vias, {len(b.zones)} zones, {len(b.nets)} nets"
    )
    for w in b.warnings:
        typer.secho(f"  warning: {w}", fg="yellow")


@app.command()
def synth(outdir: Path = typer.Argument(Path("examples/boards"))) -> None:
    """Write the synthetic test boards."""
    from loopviz.synth.boards import write_all

    for p in write_all(outdir):
        typer.echo(p)


if __name__ == "__main__":
    app()
