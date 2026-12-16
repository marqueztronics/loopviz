"""Loop-level results on top of a DC solution: path, areas, inductance estimate."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from loopviz.loop.inductance import equivalent_radius, loop_inductance, top_view_area, vector_area
from loopviz.loop.path import LoopPath, loop_path
from loopviz.model.board import Board
from loopviz.solver.dc import LoopSolution


@dataclass
class SegmentGeometry:
    index: int
    length_mm: float
    l_nh: float  # partial-inductance share of the geometric loop inductance
    l_pkg_nh: float  # user-entered package inductance (component segments)


@dataclass
class LoopAnalysis:
    path: LoopPath
    length_mm: float
    area_top_mm2: float  # top-view projection, lobes summed
    area_vertical_mm2: float  # in-plane component of the vector area (cross-section loop)
    area_vector_mm2: float  # |½∮ r × dr|
    l_geom_nh: float  # external inductance of the current-centroid path
    l_pkg_nh: float  # sum of package inductances (parallel branches combined)
    segments: list[SegmentGeometry]
    assumptions: list[dict] = field(default_factory=list)

    @property
    def l_total_nh(self) -> float:
        return self.l_geom_nh + self.l_pkg_nh


ASSUMPTIONS = [
    ("Loop path", "current-weighted centroid of the DC current along equipotential levels of each copper "
                  "segment (x, y and layer height), straight lines through components at copper height; "
                  "parallel branches are merged into their current-weighted centroid."),
    ("Loop inductance", "external (high-frequency) inductance of that path treated as one conductor whose "
                        "equivalent radius is 0.2235·(w + t), w = the current's spread around the path "
                        "(√12·σ). Package inductance is added only where entered. Because DC return current "
                        "spreads wider and deeper than HF current, the path — and so area and L — is a "
                        "pessimistic estimate for plane returns: compare layouts, don't sign off on it."),
    ("Loop area", "top view: projection of the path with self-crossing lobes summed; vertical: in-plane part "
                  "of the vector area, i.e. the loop the current closes through the stackup."),
]


def analyze(res: LoopSolution, board: Board, cuts: bool = False) -> LoopAnalysis:
    """``cuts``: path from exact equipotential cuts (for a current that is not the potential's
    own, see ``loop_path``)."""
    path = loop_path(res, board, cuts)
    xyz = path.xyz()
    w = np.array([p.w for p in path.points])
    t = np.array([p.t for p in path.points])
    l_h, per_edge = loop_inductance(xyz, equivalent_radius(w, t))
    va = vector_area(xyz)
    edges = np.linalg.norm(np.roll(xyz, -1, axis=0) - xyz, axis=1)
    seg_of_edge = np.array([p.seg for p in path.points])
    n = len(res.segments)
    l_seg = np.bincount(seg_of_edge, per_edge * 1e9, n)
    len_seg = np.bincount(seg_of_edge, edges, n)

    pkg_total = 0.0
    segs = []
    for s in res.segments:
        lp = 0.0
        if s.kind == "component":
            vals = [res.loop.components[r].l_pkg_nh for r in s.refs if r in res.loop.components]
            vals = [v for v in vals if v > 0]
            if vals and len(vals) == len(s.refs):
                lp = 1.0 / sum(1.0 / v for v in vals)  # parallel branches; ignores their mutual coupling
            elif vals:
                lp = 0.0  # incomplete: some branches have no value; don't guess
        pkg_total += lp
        segs.append(SegmentGeometry(s.index, float(len_seg[s.index]), float(l_seg[s.index]), lp))
    return LoopAnalysis(
        path=path,
        length_mm=float(edges.sum()),
        area_top_mm2=top_view_area(xyz),
        area_vertical_mm2=float(np.hypot(va[0], va[1])),
        area_vector_mm2=float(np.linalg.norm(va)),
        l_geom_nh=l_h * 1e9,
        l_pkg_nh=pkg_total,
        segments=segs,
        assumptions=[{"name": a, "text": b} for a, b in ASSUMPTIONS],
    )
