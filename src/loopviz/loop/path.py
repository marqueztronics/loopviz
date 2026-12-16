"""Current-centroid path of a solved loop (the "centerline" used for area and inductance).

Method (an estimate; see docs and the assumptions panel)
-------------------------------------------------------
For each copper segment between loop nodes *i* → *j*, every link of the resistor network that
belongs to the segment's net (cell faces on every layer and via barrels) has a potential
``v`` (mean of its two ends), a position (face midpoint or barrel midpoint, including the
layer height ``z``) and a dissipated power ``p = I²/g``. The normalised potential

    u = (V_i − v) / (V_i − V_j)        (0 at the entry terminal, 1 at the exit)

is binned into equal levels (lightly smoothed along the segment afterwards). Within a bin the
power-weighted centroid is the current-weighted
centroid of the equipotential lines it contains: a strip of width dn along an isoline carries
current K·dl and dissipates K·dl·Δv, and Δv is the same for every element of the bin. Joining
the bin centroids (x, y, z) from entry to exit gives the path the current takes on average —
it dips into an inner plane where the current does, and runs through the vias it uses.

The weight ``p = I·Δv = I²/g`` of a link (its current times the potential step along it) is the
current crossing the bin's equipotentials there, times the bin's potential step.

``cuts=True`` is for a current that is not the potential's own (the FastHenry current with the DC
potential, ``loopviz.hf.views``): at each level the links whose two ends straddle the
equipotential form an exact cut through the copper, which carries the whole loop current (KCL)
whatever the current's distribution, and the centroid of the current crossing it (signed: an
eddy crossing back counts negative) is the path point. Thin potential bins would be noisy there,
as such a current does not follow the potential gradient.

The spread of the current across the path around each centroid gives an effective conductor
width ``w = √(12·variance)`` (exact for a uniformly loaded strip), used by the inductance estimate.

Component segments are straight lines between the terminal centroids at copper height (the
package's own height above the board is not modelled — add its inductance as L_pkg).
Parallel branches are merged into one path through their current-weighted centroid, which
is what an average-current filament sees; the per-branch split is reported separately.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from loopviz.model.board import Board, Pad
from loopviz.solver.dc import LoopSolution

LEVELS = 32  # potential bins per copper segment
SMOOTH_PASSES = 2  # [1, 2, 1]/4 passes over the bin centroids (end points fixed)


@dataclass
class PathPoint:
    x: float
    y: float
    z: float  # mm above the board's bottom face
    w: float  # effective conductor width around this point, mm
    t: float  # conductor thickness, mm
    seg: int  # loop segment index this point belongs to
    shares: list[float]  # fraction of the segment's current on each copper layer here (top first)


@dataclass
class LoopPath:
    points: list[PathPoint]  # closed: the last point connects back to the first
    layer_names: list[str]
    layer_z: list[float]
    warnings: list[str] = field(default_factory=list)

    def xyz(self) -> np.ndarray:
        return np.array([[p.x, p.y, p.z] for p in self.points], float)

    def arc_length(self) -> np.ndarray:
        """Cumulative arc length (mm) at each point; the closing edge is not included."""
        a = self.xyz()
        d = np.r_[0.0, np.linalg.norm(np.diff(a, axis=0), axis=1)]
        return np.cumsum(d)


@dataclass
class _Links:
    x: np.ndarray
    y: np.ndarray
    z: np.ndarray
    layer: np.ndarray  # copper layer index (barrels: one end; see l2)
    l2: np.ndarray  # other end for barrels; equal to ``layer`` for in-layer faces
    t: np.ndarray  # thickness of the copper carrying the link (barrels: plating)
    net: np.ndarray  # index into network.nets
    v: np.ndarray  # mean potential
    p: np.ndarray  # I·Δv: current crossing the equipotentials × potential step (the power, for DC)
    va: np.ndarray  # potential at each end (a, b) and current a -> b, for exact cuts
    vb: np.ndarray
    cur: np.ndarray


def _links(res: LoopSolution) -> _Links:
    net, sol = res.network, res.solution
    g = net.grid
    lname = [L.name for L in net.layers]
    cols: dict[str, list[np.ndarray]] = {k: [] for k in ("x", "y", "z", "layer", "l2", "t", "net", "id")}

    def add(ids, xs, ys, zs, li, l2, ts, nets):
        cols["id"].append(np.asarray(ids, np.int64))
        cols["x"].append(np.asarray(xs, float))
        cols["y"].append(np.asarray(ys, float))
        cols["z"].append(np.broadcast_to(np.asarray(zs, float), len(ids)).copy())
        cols["layer"].append(np.broadcast_to(np.asarray(li, np.int64), len(ids)).copy())
        cols["l2"].append(np.broadcast_to(np.asarray(l2, np.int64), len(ids)).copy())
        cols["t"].append(np.broadcast_to(np.asarray(ts, float), len(ids)).copy())
        cols["net"].append(np.asarray(nets, np.int64))

    for li, L in enumerate(net.layers):
        for arr, dx, dy in ((L.link_x, 1.0, 0.5), (L.link_y, 0.5, 1.0)):
            r, k = np.nonzero(arr >= 0)
            add(arr[r, k], g.x0 + (k + dx) * g.h, g.y0 + (r + dy) * g.h, L.z_mm, li, li, L.thickness_mm,
                L.net[r, k])
    st = res.network
    plating = res.settings.plating_um * 1e-3
    for v in st.vias:
        if not v.barrel_links:
            continue
        pairs = [(a, b) for a, b in zip(v.layer_nodes, v.layer_nodes[1:], strict=False) if a[1] != b[1]]
        ni = st.nets.index(v.net)
        for lid, ((la, _), (lb, _)) in zip(v.barrel_links, pairs, strict=True):
            ia, ib = lname.index(la), lname.index(lb)
            z = (net.layers[ia].z_mm + net.layers[ib].z_mm) / 2
            add([lid], [v.x], [v.y], z, ia, ib, plating, [ni])
    c = {k: np.concatenate(v) if v else np.empty(0) for k, v in cols.items()}
    ids = c["id"]
    cur = sol.link_current[ids]
    va, vb = sol.v[net.a[ids]], sol.v[net.b[ids]]
    p = cur * (va - vb)  # = I²/g for the DC current itself
    vm = (va + vb) / 2
    ok = np.isfinite(vm) & np.isfinite(p)
    return _Links(c["x"][ok], c["y"][ok], c["z"][ok], c["layer"][ok], c["l2"][ok], c["t"][ok],
                  c["net"][ok], vm[ok], p[ok], va[ok], vb[ok], cur[ok])


def _pad_z(board: Board, pad: Pad) -> float:
    zs = [board.stackup.layer(n).z_mm for n in pad.layers if n in board.stackup.names]
    return float(np.mean(zs)) if zs else 0.0


def _node_point(res: LoopSolution, board: Board, i: int, seg: int, nl: int) -> PathPoint:
    """Current-weighted centroid of a loop node's terminal pads."""
    xs, ys, zs, ws, wt = [], [], [], [], []
    for pads, cur in res.node_terms[i]:
        for p in pads:
            share = abs(cur) / len(pads) if len(res.node_terms[i]) > 1 else 1.0 / len(pads)
            xs.append(p.x)
            ys.append(p.y)
            zs.append(_pad_z(board, p))
            ws.append(min(p.size))
            wt.append(share)
    wt_a = np.asarray(wt)
    if wt_a.sum() <= 0:
        wt_a = np.ones_like(wt_a)
    wt_a = wt_a / wt_a.sum()
    return PathPoint(float(wt_a @ xs), float(wt_a @ ys), float(wt_a @ zs), float(wt_a @ ws), 0.0, seg,
                     [0.0] * nl)


def _smooth(seq: list[PathPoint]) -> None:
    """Binomial smoothing of the interior points' position in place. Where current splits between
    parallel terminals at slightly different potentials, neighbouring bins can alternate between
    the branches; this removes that zig-zag without moving the segment's end points."""
    if len(seq) < 3:
        return
    a = np.array([[p.x, p.y, p.z] for p in seq])
    for _ in range(SMOOTH_PASSES):
        a[1:-1] = (a[:-2] + 2 * a[1:-1] + a[2:]) / 4
    for p, (x, y, z) in zip(seq[1:-1], a[1:-1], strict=True):
        p.x, p.y, p.z = float(x), float(y), float(z)


def _widths(seq: list[PathPoint], covs: list[np.ndarray]) -> None:
    """Effective width of the interior points: √12·σ of the current across the path. A bin also
    has extent *along* the path (its share of the segment length), so the variance along the
    local tangent is removed from the bin's position covariance."""
    a = np.array([[p.x, p.y, p.z] for p in seq])
    for k, (p, c) in enumerate(zip(seq[1:-1], covs, strict=True), start=1):
        t = a[k + 1] - a[k - 1]
        nt = np.linalg.norm(t)
        along = float(t @ c @ t) / nt**2 if nt > 0 else 0.0
        p.w = float(np.sqrt(12 * max(np.trace(c) - along, 0.0)))


def _band_levels(lk: _Links, sel: np.ndarray, va: float, vb: float):
    """(links, weights) per potential bin: every link in the bin, weighted by I·Δv."""
    u = (va - lk.v[sel]) / (va - vb)
    keep = (u >= -0.02) & (u <= 1.02)
    u = np.clip(u[keep], 0, 1 - 1e-12)
    idx = np.flatnonzero(sel)[keep]
    b = (u * LEVELS).astype(np.int64)
    P = np.bincount(b, lk.p[idx], LEVELS)
    floor = 1e-4 * P.max() if P.max() > 0 else np.inf
    for k in range(LEVELS):
        if P[k] > floor:
            m = idx[b == k]
            yield m, lk.p[m] / P[k]


def _cut_levels(lk: _Links, sel: np.ndarray, va: float, vb: float):
    """(links, weights) per equipotential: the links straddling it, weighted by the current
    crossing it (signed, downhill positive); the weights sum to 1 (the whole loop current)."""
    idx = np.flatnonzero(sel)
    a, b, c = lk.va[idx], lk.vb[idx], lk.cur[idx]
    for k in range(LEVELS):
        vc = va - (k + 0.5) / LEVELS * (va - vb)
        x = (a - vc) * (b - vc) < 0
        if not x.any():
            continue
        f = np.where(a[x] > b[x], c[x], -c[x])  # current crossing towards lower potential
        tot = f.sum()
        if not abs(tot) > 1e-9 * np.abs(f).sum():
            continue
        yield idx[x], f / tot


def loop_path(res: LoopSolution, board: Board, cuts: bool = False) -> LoopPath:
    net = res.network
    lk = _links(res)
    nl = len(net.layers)
    n = len(res.loop.nodes)
    warnings: list[str] = []
    seen_nets: dict[str, int] = {}
    nodes = [_node_point(res, board, i, -1, nl) for i in range(n)]
    pts: list[PathPoint] = []

    def node(i: int, seg: int) -> PathPoint:
        q = nodes[i]
        return PathPoint(q.x, q.y, q.z, q.w, q.t, seg, list(q.shares))

    for s in res.segments:
        i, j = s.index, (s.index + 1) % n
        pts.append(node(i, s.index))
        if s.kind != "copper" or not s.net:
            continue
        if s.net in seen_nets:
            warnings.append(f"net {s.net} appears in two copper segments; their paths are mixed")
        seen_nets[s.net] = s.index
        va, vb = res.node_v[i], res.node_v[j]
        if not va - vb > 0:
            continue
        sel = lk.net == net.nets.index(s.net)
        start = len(pts)
        covs: list[np.ndarray] = []
        for m, w in (_cut_levels(lk, sel, va, vb) if cuts else _band_levels(lk, sel, va, vb)):
            x, y, z = float(w @ lk.x[m]), float(w @ lk.y[m]), float(w @ lk.z[m])
            d = np.c_[lk.x[m] - x, lk.y[m] - y, lk.z[m] - z]
            covs.append((d * w[:, None]).T @ d)
            # layer shares from in-layer (face) current only: barrels carry current between layers.
            # (Weights can be negative for a current that is not the potential's own, e.g. HF eddies
            # crossing a cut backwards; shares count only forward crossings.)
            face = lk.layer[m] == lk.l2[m]
            wf = np.where(face, np.maximum(w, 0.0), 0.0)
            shares = np.bincount(lk.layer[m], wf, nl) / wf.sum() if wf.sum() > 0 else np.zeros(nl)
            pts.append(PathPoint(x, y, z, 0.0, float(w @ lk.t[m]), s.index, [float(v) for v in shares]))
        seq = pts[start - 1:] + [nodes[j]]
        _smooth(seq)
        _widths(seq, covs)
    # drop consecutive duplicates (e.g. a node shared by two empty segments)
    out: list[PathPoint] = []
    for p in pts:
        if out and abs(p.x - out[-1].x) + abs(p.y - out[-1].y) + abs(p.z - out[-1].z) < 1e-9:
            continue
        out.append(p)
    return LoopPath(out, [L.name for L in net.layers], [L.z_mm for L in net.layers], warnings)
