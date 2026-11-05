"""Machine-readable reports for ``loopviz analyze``: the UI's result JSON without the heatmap images.

Every report has a ``summary`` with the same headline keys, whatever the kind, so reports of
different variants can be compared (``loopviz compare``):

    kind                    "loop" | "switching"
    loop_inductance_nh      the loop's (single) or the hot loop's (switching) inductance
    area_top_mm2            top-view area of that loop
    area_vertical_mm2       its vertical (cross-section) area
    copper_resistance_mohm  copper resistance of the loop (switching: the on-state loop)
"""

from __future__ import annotations

from loopviz import __version__
from loopviz.loop.analysis import LoopAnalysis
from loopviz.loop.switching import SwitchingAnalysis
from loopviz.server.results import solution_to_json, switching_to_json
from loopviz.solver.dc import LoopSolution

NOTE = "All numbers are estimates from a DC current-spreading model; see 'assumptions'."


def _strip_images(d: dict) -> dict:
    for L in d.get("layers", []):
        L.pop("png", None)
        L.pop("arrows", None)
    return {k: v for k, v in d.items() if k not in ("grid", "scale")}


def report_json(res: LoopSolution, a: LoopAnalysis, board_path: str) -> dict:
    d = solution_to_json(res, a)
    g = d["geometry"]
    return {
        "tool": "loopviz",
        "version": __version__,
        "board": board_path,
        "note": NOTE,
        "summary": {
            "kind": "loop",
            "name": res.loop.name,
            "loop_inductance_nh": g["l_total_nh"],
            "loop_inductance_geometric_nh": g["l_geom_nh"],
            "package_inductance_nh": g["l_pkg_nh"],
            "area_top_mm2": g["area_top_mm2"],
            "area_vertical_mm2": g["area_vertical_mm2"],
            "path_length_mm": g["length_mm"],
            "copper_resistance_mohm": d["total_copper_r_mohm"],
            "copper_loss_mw_at_current": d["copper_loss_mw"],
            "current_a": d["current_a"],
        },
        **_strip_images(d),
    }


def report_json_switching(sw: SwitchingAnalysis, board_path: str, name: str) -> dict:
    d = switching_to_json(sw)
    s = d["summary"]
    return {
        "tool": "loopviz",
        "version": __version__,
        "board": board_path,
        "note": NOTE,
        "summary": {
            "kind": "switching",
            "name": name,
            "loop_inductance_nh": s["l_hot_nh"],
            "loop_inductance_geometric_nh": s["l_hot_geom_nh"],
            "package_inductance_nh": s["l_hot_pkg_nh"],
            "area_top_mm2": s["area_hot_top_mm2"],
            "area_vertical_mm2": s["area_hot_vertical_mm2"],
            "copper_resistance_mohm": s["r_on_mohm"],
            "on_loop_inductance_nh": s["l_on_nh"],
            "off_loop_inductance_nh": s["l_off_nh"],
            "mutual_on_off_nh": s["m_on_off_nh"],
            "off_copper_resistance_mohm": s["r_off_mohm"],
            "hot_components": s["hot_components"],
            "shared_components": s["shared_components"],
            "current_a": sw.on.settings.current_a,
        },
        "assumptions": d["assumptions"],
        "warnings": d["warnings"],
        "on": _strip_images(d["on"]),
        "off": _strip_images(d["off"]),
        "hot": _strip_images(d["hot"]),
    }
