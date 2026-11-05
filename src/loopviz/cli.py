"""Command line entry point: ``loopviz serve | info | synth`` (``analyze`` arrives in milestone 3)."""

from __future__ import annotations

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
