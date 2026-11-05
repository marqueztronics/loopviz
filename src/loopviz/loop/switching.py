"""Switching converters: on-state loop, off-state loop and the hot loop as their difference.

In a buck the on-state current runs CIN → high-side switch → SW → L → COUT → GND → CIN and the
off-state current runs low-side switch (or diode) → SW → L → COUT → GND. The inductor current is
continuous, so what *switches* — the part that rings and radiates — is

    J_hot = J_on − J_off

which leaves CIN → high side → low side → CIN (the classic hot loop) while the shared inductor,
output capacitor and common return cancel. Both loops are solved on one shared network so the
subtraction is exact cell by cell (linearity of the DC solution).

Both loops must be written in the direction the current flows, so that the shared part (through
the inductor and output capacitor) has the same orientation in both.

Hot-loop inductance: the hot current is the superposition of the on path (+I) and the off path
(−I), so  L_hot = L_on + L_off − 2·M(on, off), computed as one double sum over both paths
(see ``current_inductance``). The hot-loop vector area is A_on − A_off for the same reason.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from loopviz.assumptions import SolverSettings
from loopviz.loop.analysis import LoopAnalysis, analyze
from loopviz.loop.inductance import current_inductance, equivalent_radius, vector_area
from loopviz.model.board import Board
from loopviz.model.loop import LoopDefinition
from loopviz.solver.dc import LoopError, LoopSolution, NetworkSolution, SolveStats, solve_loops


@dataclass
class SwitchingAnalysis:
    on: LoopSolution
    off: LoopSolution
    on_a: LoopAnalysis
    off_a: LoopAnalysis
    hot: NetworkSolution  # J_on − J_off on the shared network
    l_hot_geom_nh: float
    l_hot_pkg_nh: float
    m_on_off_nh: float
    area_hot_top_mm2: float  # |z component of A_on − A_off|
    area_hot_vertical_mm2: float
    hot_components: list[str]  # components carrying switched current (in exactly one loop)
    shared_components: list[str]  # in both loops: their current is continuous and cancels
    warnings: list[str] = field(default_factory=list)

    @property
    def l_hot_nh(self) -> float:
        return self.l_hot_geom_nh + self.l_hot_pkg_nh


def _refs(res: LoopSolution) -> set[str]:
    return {r for s in res.segments if s.kind == "component" for r in s.refs}


def _radius(a: LoopAnalysis) -> np.ndarray:
    return equivalent_radius([p.w for p in a.path.points], [p.t for p in a.path.points])


def analyze_switching(
    board: Board, on: LoopDefinition, off: LoopDefinition, settings: SolverSettings | None = None
) -> SwitchingAnalysis:
    s = settings or SolverSettings()
    if s.source_ref:
        raise LoopError("source_ref cannot be used with on/off loops")
    res_on, res_off = solve_loops(board, [on, off], s)
    a_on, a_off = analyze(res_on, board), analyze(res_off, board)
    net = res_on.network

    v = np.nan_to_num(res_on.solution.v) - np.nan_to_num(res_off.solution.v)
    cur = res_on.solution.link_current - res_off.solution.link_current
    st_on, st_off = res_on.solution.stats, res_off.solution.stats
    hot = NetworkSolution(v, cur, SolveStats(st_on.method, st_on.unknowns, st_on.seconds + st_off.seconds,
                                             max(st_on.residual, st_off.residual)))

    p_on, p_off = a_on.path.xyz(), a_off.path.xyz()
    l_h, _ = current_inductance([(p_on, _radius(a_on), 1.0), (p_off, _radius(a_off), -1.0)])
    l_hot = l_h * 1e9
    m = (a_on.l_geom_nh + a_off.l_geom_nh - l_hot) / 2
    va = vector_area(p_on) - vector_area(p_off)

    r_on, r_off = _refs(res_on), _refs(res_off)
    shared = sorted(r_on & r_off)
    hot_refs = sorted(r_on ^ r_off)
    pkg = 0.0
    for res, a in ((res_on, a_on), (res_off, a_off)):
        for seg, g in zip(res.segments, a.segments, strict=True):
            if seg.kind == "component" and not (set(seg.refs) & set(shared)):
                pkg += g.l_pkg_nh
    warnings = []
    if not shared:
        warnings.append("the on and off loops share no component; usually both run through the inductor "
                        "(check that they describe the same converter)")
    if net is not res_off.network:
        raise RuntimeError("on/off loops were not solved on one network")
    return SwitchingAnalysis(res_on, res_off, a_on, a_off, hot, l_hot, pkg, m, abs(float(va[2])),
                             float(np.hypot(va[0], va[1])), hot_refs, shared, warnings)
