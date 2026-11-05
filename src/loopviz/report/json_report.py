"""Machine-readable report for ``loopviz analyze``: the UI's result JSON without the heatmap images."""

from __future__ import annotations

from loopviz import __version__
from loopviz.loop.analysis import LoopAnalysis
from loopviz.server.results import solution_to_json
from loopviz.solver.dc import LoopSolution


def report_json(res: LoopSolution, a: LoopAnalysis, board_path: str) -> dict:
    d = solution_to_json(res, a)
    for L in d["layers"]:
        L.pop("png", None)
        L.pop("arrows", None)
    g = d["geometry"]
    return {
        "tool": "loopviz",
        "version": __version__,
        "board": board_path,
        "note": "All numbers are estimates from a DC current-spreading model; see 'assumptions'.",
        "summary": {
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
        **{k: v for k, v in d.items() if k not in ("grid", "scale")},
    }
