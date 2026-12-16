"""Command line entry point: ``loopviz analyze | compare | serve | info | synth``."""

from __future__ import annotations

import json
import re
import sys
import webbrowser
from pathlib import Path

import typer

app = typer.Typer(add_completion=False, help="PCB current-loop visualizer (estimates, not a field solver).")


@app.callback()
def _utf8_output() -> None:
    """Output redirected to a file or pipe gets the system code page on Windows (cp1252), which
    cannot encode characters loopviz prints (−, Ω, µ, →): write UTF-8 there instead."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and not stream.isatty() and stream.encoding.lower() not in ("utf-8", "utf8"):
            stream.reconfigure(encoding="utf-8")


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", help="Bind address (keep it local)"),
    port: int = typer.Option(8765),
    open_browser: bool = typer.Option(True, "--open/--no-open", help="Open the UI in a browser"),
) -> None:
    """Start the local web UI; open a .kicad_pcb from its start page."""
    import uvicorn

    from loopviz.server.app import create_app

    application = create_app()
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
    on: str = typer.Option(None, "--on", help="On-state loop (switching analysis; needs --off)"),
    off: str = typer.Option(None, "--off", help="Off-state loop (switching analysis; needs --on)"),
    loop_file: Path = typer.Option(None, "--loop", "-l",
                                   help="Loop definition .loop.json saved from the UI (single or on/off)"),
    name: str = typer.Option(None, help="Report name (default: from the loop file, else 'loop' / 'switching')"),
    out: Path = typer.Option(Path("loopviz-report"), "--out", "-o", help="Output directory"),
    current: float = typer.Option(1.0, help="Loop current, A (results scale linearly)"),
    cell: float = typer.Option(None, help="Raster cell size, mm (default: automatic)"),
    window: float = typer.Option(10.0, help="Solve-window margin around the loop pads, mm (0 = whole board)"),
    png: bool = typer.Option(True, "--png/--no-png", help="Write PNG renders"),
    hf: bool = typer.Option(False, "--hf/--no-hf", help="Also run FastHenry (must be installed) at --freq"),
    freq: float = typer.Option(50e6, help="FastHenry frequency, Hz"),
    hf_cell: float = typer.Option(1.0, help="FastHenry model mesh size, mm"),
) -> None:
    """Solve a loop (or on/off-state loops and their hot loop) and write a JSON report and PNGs.
    Every number is an estimate."""
    from loopviz.assumptions import SolverSettings
    from loopviz.io.base import load_board
    from loopviz.solver.dc import LoopError

    single, on_def, off_def, spec = _loops_from_options(pads, on, off, loop_file)
    report_name = name or (spec or {}).get("name") or ("loop" if single else "switching")
    b = load_board(board)
    settings = SolverSettings(current_a=current, cell_mm=cell, window_margin_mm=window)
    out.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", report_name) or "loop"
    try:
        if single is not None:
            single.name = report_name
            written, report = _analyze_single(b, single, settings, out, stem, png, board)
        else:
            written, report = _analyze_switching(b, on_def, off_def, settings, out, stem, png, board, report_name)
        if hf:
            _add_hf(b, [single] if single is not None else [on_def, off_def], settings, freq, hf_cell, report,
                    out / f"{stem}.json")
    except LoopError as e:
        typer.secho(f"error: {e}", fg="red", err=True)
        raise typer.Exit(2) from None
    for w in report["warnings"]:
        typer.secho(f"  warning: {w}", fg="yellow")
    for p in written:
        typer.echo(f"  wrote {p}")


def _loops_from_options(pads, on, off, loop_file):
    """(single, on, off, spec) from --pads / --on --off / --loop; exactly one form is allowed."""
    from loopviz.model.loop import LoopDefinition

    spec = json.loads(loop_file.read_text(encoding="utf-8")) if loop_file is not None else None
    given = [x is not None for x in (pads, on or off, spec)]
    if sum(given) != 1:
        raise typer.BadParameter("give exactly one of --pads, --on/--off or --loop")
    if spec is not None and "on" in spec:
        return None, LoopDefinition.from_json(spec["on"]), LoopDefinition.from_json(spec["off"]), spec
    if spec is not None:
        return LoopDefinition.from_json(spec), None, None, spec
    if pads is not None:
        return LoopDefinition.parse(pads, "loop"), None, None, None
    if not (on and off):
        raise typer.BadParameter("--on and --off go together")
    return None, LoopDefinition.parse(on, "on"), LoopDefinition.parse(off, "off"), None


def _add_hf(b, loops, settings, freq: float, hf_cell: float, report: dict, jpath: Path) -> None:
    """Run FastHenry, add its result to the report (rewriting the JSON) and print it."""
    from loopviz.hf.fasthenry import HFSettings, analyze_hf

    typer.echo(f"  FastHenry at {freq:g} Hz (mesh {hf_cell:g} mm) ...")
    shown = [-1]

    def step(p: dict) -> None:  # one line per step, not per GMRES iteration
        if p["step"] != shown[0]:
            shown[0] = p["step"]
            typer.echo(f"    [{p['elapsed_s']:6.1f} s] {p['step'] + 1}/{len(p['steps'])} {p['steps'][p['step']]}")

    r = analyze_hf(b, loops, HFSettings(freq_hz=freq, cell_mm=hf_cell), settings, on_progress=step)
    sm = report["summary"]
    pkg = sm.get("package_inductance_nh") or 0.0
    report["hf"] = r.to_json(views=False)  # the heatmaps are for the web UI
    sm["hf_freq_hz"] = r.freq_hz
    sm["hf_loop_inductance_nh"] = r.l_nh + pkg
    sm["hf_resistance_mohm"] = r.r_mohm
    area = None  # area of the HF current's path (loop, or hot loop = on − off)
    if r.views:
        v = r.views
        if "area_hot_top_mm2" in v:
            area = (v["area_hot_top_mm2"], v["area_hot_vertical_mm2"])
        elif v["views"].get("loop", {}).get("geometry"):
            g = v["views"]["loop"]["geometry"]
            area = (g["area_top_mm2"], g["area_vertical_mm2"])
    if area:
        sm["hf_area_top_mm2"], sm["hf_area_vertical_mm2"] = area
    report["warnings"] += [f"HF: {w}" for w in r.warnings]
    jpath.write_text(json.dumps(report, indent=2), encoding="utf-8")
    what = "hot-loop" if r.kind == "switching" else "loop"
    typer.echo(f"  HF {what} inductance {sm['hf_loop_inductance_nh']:8.2f} nH at {r.freq_hz:g} Hz"
               + (f" (incl. {pkg:.2f} nH packages)" if pkg else "")
               + f"   R {r.r_mohm:.3f} mΩ   (DC-path estimate {sm['loop_inductance_nh']:.2f} nH)")
    if area:
        typer.echo(f"  HF {what} area (path of the HF current) {area[0]:8.1f} mm² top view, "
                   f"{area[1]:.1f} mm² vertical")
    typer.echo(f"     {r.n_segments} segments, {r.n_filaments} filaments, {r.seconds:.1f} s")


def _analyze_single(b, loop, settings, out: Path, stem: str, png: bool, board: Path):
    from loopviz.loop.analysis import analyze as analyze_loop
    from loopviz.report.json_report import report_json
    from loopviz.solver.dc import solve_loop

    res = solve_loop(b, loop, settings)
    a = analyze_loop(res, b)
    report = report_json(res, a, str(board))
    jpath = out / f"{stem}.json"
    jpath.write_text(json.dumps(report, indent=2), encoding="utf-8")
    written = [jpath]
    if png:
        from loopviz.report.render_png import render_cross_section, render_layers

        written += render_layers(res, a, b, out, stem)
        written.append(render_cross_section(res, a, b, out, stem))

    sm = report["summary"]
    typer.echo(f"{board.name} · loop '{loop.name}': {loop.to_text()}   (DC estimate, {settings.current_a:g} A)")
    typer.echo(f"  loop inductance  {sm['loop_inductance_nh']:8.2f} nH"
               + (f"  (incl. {sm['package_inductance_nh']:.2f} nH packages)" if sm["package_inductance_nh"] else ""))
    typer.echo(f"  area, top view   {sm['area_top_mm2']:8.1f} mm²    vertical {sm['area_vertical_mm2']:.2f} mm²")
    typer.echo(f"  copper R         {sm['copper_resistance_mohm']:8.3f} mΩ    path {sm['path_length_mm']:.1f} mm")
    for s, g in zip(res.segments, a.segments, strict=True):
        extra = ", ".join(f"{x.ref} {x.share * 100:.0f} %" for x in s.branches) if len(s.branches) > 1 else ""
        r = f"{s.r_mohm:.3f} mΩ" if s.r_mohm is not None else ""
        typer.echo(f"   {s.index + 1}. {s.label:40s} {r:>11s} {g.l_nh:7.2f} nH  {extra}")
    return written, report


def _analyze_switching(b, on_def, off_def, settings, out: Path, stem: str, png: bool, board: Path, name: str):
    from loopviz.loop.switching import analyze_switching
    from loopviz.report.json_report import report_json_switching

    sw = analyze_switching(b, on_def, off_def, settings)
    report = report_json_switching(sw, str(board), name)
    jpath = out / f"{stem}.json"
    jpath.write_text(json.dumps(report, indent=2), encoding="utf-8")
    written = [jpath]
    if png:
        from loopviz.report.render_png import render_switching

        written += render_switching(sw, b, out, stem)
    sm = report["summary"]
    typer.echo(f"{board.name} · switching '{name}'   (DC estimate, {settings.current_a:g} A)")
    typer.echo(f"  on-state   {on_def.to_text()}")
    typer.echo(f"  off-state  {off_def.to_text()}")
    typer.echo(f"  hot-loop inductance  {sm['loop_inductance_nh']:8.2f} nH   = L_on {sm['on_loop_inductance_nh']:.2f}"
               f" + L_off {sm['off_loop_inductance_nh']:.2f} − 2·M {sm['mutual_on_off_nh']:.2f}"
               + (f" + packages {sm['package_inductance_nh']:.2f}" if sm["package_inductance_nh"] else ""))
    typer.echo(f"  hot-loop area        {sm['area_top_mm2']:8.1f} mm²  vertical {sm['area_vertical_mm2']:.2f} mm²")
    typer.echo(f"  copper R on / off    {sm['copper_resistance_mohm']:8.3f} / "
               f"{sm['off_copper_resistance_mohm']:.3f} mΩ")
    typer.echo(f"  switched current in: {', '.join(sm['hot_components'])}"
               f"   continuous (cancels): {', '.join(sm['shared_components']) or '—'}")
    return written, report


@app.command("hf-export")
def hf_export(
    board: Path = typer.Argument(..., help="Board file (.kicad_pcb)"),
    pads: str = typer.Option(None, "--pads", "-p", help="Loop as text"),
    on: str = typer.Option(None, "--on", help="On-state loop (two-port model; needs --off)"),
    off: str = typer.Option(None, "--off", help="Off-state loop"),
    loop_file: Path = typer.Option(None, "--loop", "-l", help="Loop definition .loop.json"),
    out: Path = typer.Option(Path("loop.inp"), "--out", "-o", help="FastHenry input file to write"),
    freq: float = typer.Option(50e6, help="Frequency, Hz"),
    hf_cell: float = typer.Option(1.0, help="Model mesh size, mm"),
    window: float = typer.Option(5.0, help="Window margin around the loop pads, mm (0 = whole board)"),
) -> None:
    """Write the FastHenry model of a loop (one port) or an on/off pair (two ports) without running it."""
    from loopviz.hf.fasthenry import HFSettings, build_model
    from loopviz.io.base import load_board
    from loopviz.solver.dc import LoopError

    single, on_def, off_def, _ = _loops_from_options(pads, on, off, loop_file)
    try:
        m = build_model(load_board(board), [single] if single else [on_def, off_def],
                        HFSettings(freq_hz=freq, cell_mm=hf_cell, window_margin_mm=window))
    except LoopError as e:
        typer.secho(f"error: {e}", fg="red", err=True)
        raise typer.Exit(2) from None
    out.write_text(m.to_inp(), encoding="ascii", newline="\n")
    for w in m.warnings:
        typer.secho(f"  warning: {w}", fg="yellow")
    typer.echo(f"wrote {out}: {len(m.nodes)} nodes, {len(m.segments)} segments, ports "
               + ", ".join(p[2] for p in m.ports) + f"; run: fasthenry {out.name}  (results in Zc.mat)")


@app.command()
def compare(
    reports: list[Path] = typer.Argument(..., help="Two or more report .json files from `loopviz analyze`"),
    md: Path = typer.Option(None, "--md", help="Also write the table as Markdown to this file"),
) -> None:
    """Compare headline numbers of several analyze reports (changes are relative to the first)."""
    from loopviz.report.compare import load_reports, markdown, text

    if len(reports) < 2:
        raise typer.BadParameter("give at least two reports")
    try:
        rs = load_reports(reports)
    except (ValueError, OSError) as e:
        typer.secho(f"error: {e}", fg="red", err=True)
        raise typer.Exit(2) from None
    typer.echo(text(rs), nl=False)
    typer.echo("(DC-model estimates; % relative to the first column)")
    if md:
        md.write_text(markdown(rs), encoding="utf-8")
        typer.echo(f"wrote {md}")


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
