"""DC solve of a resistor network and of a whole current loop.

The loop is a series circuit: copper of the involved nets + components (ideal links or
ESR) + one ideal current source placed in the "source" component. Because everything is
in one linear system, parallel branches (e.g. several input caps) take whatever share of
the current the copper resistances give them — no path is picked by hand.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np
import scipy.sparse as sp
from scipy.sparse.csgraph import connected_components
from scipy.sparse.linalg import spsolve

from loopviz.assumptions import SolverSettings, describe
from loopviz.model.board import Board
from loopviz.model.loop import LoopDefinition, Segment
from loopviz.solver.network import BARREL, EXTERNAL, Network, TerminalSpec, build_network


class LoopError(ValueError):
    """The loop cannot be solved as defined (open copper path, invalid segment, ...)."""


@dataclass
class SolveStats:
    method: str
    unknowns: int
    seconds: float
    residual: float  # max |KCL residual| / injected current


@dataclass
class NetworkSolution:
    v: np.ndarray  # potential per original node (V); NaN = not connected to the excitation
    link_current: np.ndarray  # current a->b per link (A); 0 for merges/floating
    stats: SolveStats


def _merge_labels(n: int, pairs: list[tuple[int, int]]) -> np.ndarray:
    if not pairs:
        return np.arange(n)
    a = np.array([p[0] for p in pairs])
    b = np.array([p[1] for p in pairs])
    m = sp.coo_matrix((np.ones(len(a)), (a, b)), shape=(n, n))
    _, lab = connected_components(m, directed=False)
    return lab


def solve_network(
    net: Network,
    injections: dict[int, float],
    ground: int,
    merges: list[tuple[int, int]] = (),
    extra: list[tuple[int, int, float]] = (),
    direct_max: int = 1_000_000,
) -> tuple[NetworkSolution, np.ndarray]:
    """Solve G·v = i. Returns the solution and the component label per node (for diagnostics)."""
    t0 = time.perf_counter()
    a, b, g = net.a, net.b, net.g
    if extra:
        a = np.concatenate([a, [e[0] for e in extra]])
        b = np.concatenate([b, [e[1] for e in extra]])
        g = np.concatenate([g, [e[2] for e in extra]])
    inf = ~np.isfinite(g)
    pairs = list(merges) + list(zip(a[inf].tolist(), b[inf].tolist(), strict=True))
    rep = _merge_labels(net.n_nodes, pairs)
    m = int(rep.max()) + 1
    ra, rb = rep[a], rep[b]
    keep = (ra != rb) & np.isfinite(g) & (g > 0)
    ra, rb, gk = ra[keep], rb[keep], g[keep]

    adj = sp.coo_matrix((np.ones(len(ra)), (ra, rb)), shape=(m, m))
    _, comp = connected_components(adj, directed=False)
    gnd = rep[ground]
    in_comp = comp == comp[gnd]
    for node, cur in injections.items():
        if cur and comp[rep[node]] != comp[gnd]:
            raise LoopError("excitation terminals are not connected through copper")

    # reduced system on the grounded component, ground removed
    order = np.full(m, -1, np.int64)
    members = np.flatnonzero(in_comp & (np.arange(m) != gnd))
    order[members] = np.arange(len(members))
    sel = in_comp[ra] & in_comp[rb]
    ra, rb, gk = ra[sel], rb[sel], gk[sel]
    oa, ob = order[ra], order[rb]
    n = len(members)
    diag = np.zeros(n)
    np.add.at(diag, oa[oa >= 0], gk[oa >= 0])
    np.add.at(diag, ob[ob >= 0], gk[ob >= 0])
    both = (oa >= 0) & (ob >= 0)
    rows = np.concatenate([oa[both], ob[both], np.arange(n)])
    cols = np.concatenate([ob[both], oa[both], np.arange(n)])
    vals = np.concatenate([-gk[both], -gk[both], diag])
    G = sp.csr_matrix((vals, (rows, cols)), shape=(n, n))
    rhs = np.zeros(n)
    total_inj = 0.0
    for node, cur in injections.items():
        o = order[rep[node]]
        total_inj += abs(cur)
        if o >= 0:
            rhs[o] += cur

    # scale for conditioning: conductances are ~1e3 S
    scale = 1.0 / max(np.median(gk), 1e-30)
    Gs = (G * scale).tocsr()
    # pyamg's kernels assume canonical CSR (summed duplicates, sorted indices); without this the
    # AMG hierarchy can be silently wrong and CG stalls at a large residual
    Gs.sum_duplicates()
    Gs.sort_indices()

    def residual(x: np.ndarray) -> float:
        return float(np.abs(G @ x - rhs).max() / max(total_inj, 1e-30))

    try:
        import pyamg
    except ImportError:  # e.g. in the browser (Pyodide has no pyamg): direct solve, slower on huge grids
        pyamg = None
    if n <= direct_max or pyamg is None:
        x = spsolve(Gs.tocsc(), rhs * scale)
        method = "direct (SuperLU)" if n <= direct_max else "direct (SuperLU; pyamg not available)"
    else:
        ml = pyamg.smoothed_aggregation_solver(Gs, symmetry="symmetric", max_coarse=500)
        x = ml.solve(rhs * scale, tol=1e-11, accel="cg", maxiter=400)
        method = "AMG-preconditioned CG (pyamg)"
        if residual(x) > 1e-8:  # did not converge: fall back to the (slower, memory-hungry) direct solve
            x = spsolve(Gs.tocsc(), rhs * scale)
            method = "direct (SuperLU), after AMG did not converge"
    resid = residual(x)

    vrep = np.full(m, np.nan)
    vrep[gnd] = 0.0
    vrep[members] = x
    v = vrep[rep]
    with np.errstate(invalid="ignore"):
        cur = net.g * (v[net.a] - v[net.b])
    cur[~np.isfinite(cur)] = 0.0
    stats = SolveStats(method, n, time.perf_counter() - t0, resid)
    return NetworkSolution(v, cur, stats), comp[rep]


# ---- loop level ---------------------------------------------------------------------------


@dataclass
class BranchResult:
    ref: str
    current_a: float
    share: float


@dataclass
class SegmentResult:
    index: int
    kind: str
    net: str | None
    refs: tuple[str, ...]
    label: str
    r_mohm: float | None = None  # copper segments: (V_in - V_out) / I
    branches: list[BranchResult] = field(default_factory=list)
    is_source: bool = False


@dataclass
class ViaResult:
    label: str
    kind: str
    x: float
    y: float
    net: str
    current_a: float  # largest barrel current along the via
    share: float


@dataclass
class LoopSolution:
    loop: LoopDefinition
    settings: SolverSettings
    network: Network
    solution: NetworkSolution
    segments: list[SegmentResult]
    vias: list[ViaResult]
    total_copper_r_mohm: float
    warnings: list[str]
    node_v: list[float] = field(default_factory=list)  # current-weighted potential of each loop node, V
    # per node, per branch: (terminal pads, current leaving that terminal into the copper, A)
    node_terms: list[list[tuple[list, float]]] = field(default_factory=list)

    @property
    def assumptions(self) -> list[dict]:
        return describe(self.settings, self.network.grid.h)


def _term_key(i: int, b: int) -> str:
    return f"n{i}b{b}"


def _pick_source(segs: list[Segment], loop: LoopDefinition, s: SolverSettings) -> int:
    comps = [x for x in segs if x.kind == "component"]
    if not comps:
        raise LoopError("the loop has no component segment to drive it (needs at least one component)")
    if s.source_ref:
        for x in comps:
            if s.source_ref in x.refs:
                return x.index
        raise LoopError(f"source component {s.source_ref} is not a component segment of the loop")
    single = [x for x in comps if len(x.refs) == 1]
    return (single or comps)[0].index


def _checked_segments(board: Board, loop: LoopDefinition) -> list[Segment]:
    segs = loop.segments(board)
    bad = [x for x in segs if x.kind == "invalid"]
    if bad:
        raise LoopError("; ".join(x.problem or "invalid segment" for x in bad))
    return segs


class _OpenCopper(LoopError):
    """A loop is not closed through the copper of the (possibly windowed) network."""


@dataclass
class LoopSetup:
    """Checked segments, terminals and solve window of one or several loops on one network."""

    segss: list[list[Segment]]
    nets: set[str]
    prefixes: list[str]  # terminal key prefix per loop ("" for a single loop)
    terms_per: list[list[TerminalSpec]]
    window: tuple[float, float, float, float] | None

    @property
    def all_terms(self) -> list[TerminalSpec]:
        return [t for ts in self.terms_per for t in ts]


def loop_setup(board: Board, loops: list[LoopDefinition], s: SolverSettings) -> LoopSetup:
    segss = [_checked_segments(board, lp) for lp in loops]
    nets = {x.net for segs in segss for x in segs if x.kind == "copper" and x.net}
    prefixes = [f"L{k}:" if len(loops) > 1 else "" for k in range(len(loops))]
    terms_per: list[list[TerminalSpec]] = []
    for lp, pre in zip(loops, prefixes, strict=True):
        terms_per.append([
            TerminalSpec(pre + _term_key(i, bi), lp.resolve_terminal(board, t))
            for i, node in enumerate(lp.nodes)
            for bi, t in enumerate(node.branches)
        ])
    window = None
    if s.window_margin_mm > 0:
        xs = [p.x for ts in terms_per for t in ts for p in t.pads]
        ys = [p.y for ts in terms_per for t in ts for p in t.pads]
        m = s.window_margin_mm
        window = (min(xs) - m, min(ys) - m, max(xs) + m, max(ys) + m)
    return LoopSetup(segss, nets, prefixes, terms_per, window)


def solve_loop(board: Board, loop: LoopDefinition, settings: SolverSettings | None = None) -> LoopSolution:
    return solve_loops(board, [loop], settings)[0]


def solve_loops(
    board: Board, loops: list[LoopDefinition], settings: SolverSettings | None = None
) -> list[LoopSolution]:
    """Solve several loops on ONE shared network (same grid, same pad/via nodes), so their
    link currents can be added or subtracted cell by cell — e.g. hot loop = on-state − off-state.
    Each loop is still solved on its own: components of one loop are not links in another."""
    s = settings or SolverSettings()
    ls = loop_setup(board, loops, s)
    window = ls.window
    net = build_network(board, ls.nets, ls.all_terms, s, window)
    try:
        return solve_loops_on(board, loops, s, ls, net)
    except _OpenCopper as e:
        if window is None:
            raise LoopError(str(e)) from None
        # the copper path leaves the window: redo on the whole board
        s2 = SolverSettings.from_json({**s.to_json(), "window_margin_mm": 0.0})
        out = solve_loops(board, loops, s2)
        for r in out:
            r.warnings.insert(0, f"the loop's copper path leaves the {s.window_margin_mm:g} mm solve window; "
                                 "solved on the whole board instead (coarser grid)")
            r.settings = s2
        return out


def copper_outflow(net: Network, cur: np.ndarray) -> np.ndarray:
    """Current leaving each node into the copper (component links excluded). Nodes joined by
    ideal merges (a pad shared by two loops' terminals) count as one: each reports the group's
    total, since the copper may attach to either of them."""
    out = np.zeros(net.n_nodes)
    cu = net.kind != EXTERNAL
    np.add.at(out, net.a[cu], cur[cu])
    np.add.at(out, net.b[cu], -cur[cu])
    if (~cu).any():
        adj = sp.coo_matrix((np.ones(int((~cu).sum())), (net.a[~cu], net.b[~cu])), shape=(net.n_nodes,) * 2)
        _, lab = connected_components(adj, directed=False)
        out = np.bincount(lab, out, lab.max() + 1)[lab]
    return out


def solve_loops_on(
    board: Board, loops: list[LoopDefinition], s: SolverSettings, ls: LoopSetup, net: Network
) -> list[LoopSolution]:
    """Solve loops on a network built from ``ls`` already (e.g. the HF model's own network, so the
    DC and FastHenry currents share every link). Raises LoopError if a loop is open on it."""
    return [
        _solve_on_network(board, lp, segs, net, terms, pre, s)
        for lp, segs, terms, pre in zip(loops, ls.segss, ls.terms_per, ls.prefixes, strict=True)
    ]


def _solve_on_network(
    board: Board, loop: LoopDefinition, segs: list[Segment], net: Network, terms: list[TerminalSpec],
    prefix: str, s: SolverSettings,
) -> LoopSolution:
    def key(i: int, b: int) -> str:
        return prefix + _term_key(i, b)

    T = net.terminals
    n = len(loop.nodes)
    src = _pick_source(segs, loop, s)

    merges: list[tuple[int, int]] = []
    extra: list[tuple[int, int, float]] = []
    for x in segs:
        if x.kind != "component" or x.index == src:
            continue
        i, j = x.index, (x.index + 1) % n
        for bi, ref in enumerate(x.refs):
            ta, tb = T[key(i, bi)], T[key(j, bi)]
            esr = loop.components.get(ref)
            if esr and esr.esr_mohm > 0:
                extra.append((ta, tb, 1.0 / (esr.esr_mohm * 1e-3)))
            else:
                merges.append((ta, tb))
    # the source: with parallel branches, all branch terminals on each side share one ideal bus
    i, j = src, (src + 1) % n
    from_t = [T[key(i, bi)] for bi in range(len(loop.nodes[i].branches))]
    to_t = [T[key(j, bi)] for bi in range(len(loop.nodes[j].branches))]
    merges += [(from_t[0], f) for f in from_t[1:]] + [(to_t[0], t) for t in to_t[1:]]
    I = s.current_a
    try:
        sol, comp = solve_network(net, {to_t[0]: I, from_t[0]: -I}, ground=from_t[0], merges=merges,
                                  extra=extra, direct_max=s.direct_max_unknowns)
    except LoopError:
        raise _OpenCopper(_diagnose_open(board, loop, segs, net, key)) from None

    out = copper_outflow(net, sol.link_current)

    def node_potential(i: int) -> float:
        ids = [T[key(i, bi)] for bi in range(len(loop.nodes[i].branches))]
        w = np.array([abs(out[t]) for t in ids])
        vs = np.array([sol.v[t] for t in ids])
        return float((vs * w).sum() / w.sum()) if w.sum() > 0 else float(vs.mean())

    results: list[SegmentResult] = []
    total_r = 0.0
    for x in segs:
        i, j = x.index, (x.index + 1) % n
        label = f"{loop.nodes[i]} → {loop.nodes[j]}"
        r = SegmentResult(x.index, x.kind, x.net, x.refs, label, is_source=x.index == src)
        if x.kind == "copper":
            r.r_mohm = (node_potential(i) - node_potential(j)) / I * 1e3
            total_r += r.r_mohm
        else:
            for bi, ref in enumerate(x.refs):
                c = float(out[T[key(j, bi)]])
                r.branches.append(BranchResult(ref, c, c / I))
        results.append(r)

    vias = []
    for v in net.vias:
        if not v.barrel_links:
            continue
        c = float(np.abs(sol.link_current[v.barrel_links]).max())
        if c > 1e-6 * I:
            vias.append(ViaResult(v.label, v.kind, v.x, v.y, v.net, c, c / I))
    vias.sort(key=lambda r: -r.current_a)
    warnings = list(net.warnings)
    if sol.stats.residual > 1e-6:
        warnings.append(f"solver residual {sol.stats.residual:.1e} of the loop current is high")
    pads_of = {t.key: t.pads for t in terms}
    node_terms = [
        [(pads_of[key(i, bi)], float(out[T[key(i, bi)]])) for bi in range(len(loop.nodes[i].branches))]
        for i in range(n)
    ]
    return LoopSolution(loop, s, net, sol, results, vias, total_r, warnings,
                        [node_potential(i) for i in range(n)], node_terms)


def _diagnose_open(board, loop, segs, net, key=_term_key) -> str:
    """Find which copper segment is open, for a helpful error message."""
    T = net.terminals
    n = len(loop.nodes)
    # component labels of the copper-only network (no component links at all)
    a, b, g = net.a, net.b, net.g
    keep = np.isfinite(g) & (g > 0)
    adj = sp.coo_matrix((np.ones(int(keep.sum())), (a[keep], b[keep])), shape=(net.n_nodes, net.n_nodes))
    _, comp = connected_components(adj, directed=False)
    for x in segs:
        if x.kind != "copper":
            continue
        i, j = x.index, (x.index + 1) % n
        ci = {comp[T[key(i, bi)]] for bi in range(len(loop.nodes[i].branches))}
        cj = {comp[T[key(j, bi)]] for bi in range(len(loop.nodes[j].branches))}
        if not (ci & cj):
            return (f"net {x.net}: no copper path between {loop.nodes[i]} and {loop.nodes[j]} "
                    "(missing track, unfilled zone or via?)")
    return "the loop is not closed through copper"


def solve_two_terminal(
    board: Board, a_pads: list[str], b_pads: list[str], settings: SolverSettings | None = None
) -> tuple[float, Network, NetworkSolution]:
    """Resistance between two pad groups of the same conductor (inject at A, extract at B).
    Returns (R in ohm, network, solution)."""
    s = settings or SolverSettings()

    def pads(ids: list[str]):
        out = []
        for pid in ids:
            ref, num = pid.rsplit(".", 1)
            found = board.find_pads(ref, num)
            if not found:
                raise LoopError(f"pad {pid} not found")
            out += found
        return out

    pa, pb = pads(a_pads), pads(b_pads)
    nets = {p.net for p in pa + pb}
    net = build_network(board, nets, [TerminalSpec("A", pa), TerminalSpec("B", pb)], s)
    ta, tb = net.terminals["A"], net.terminals["B"]
    sol, _ = solve_network(net, {ta: s.current_a, tb: -s.current_a}, ground=tb,
                           direct_max=s.direct_max_unknowns)
    return float(sol.v[ta] / s.current_a), net, sol


__all__ = ["BARREL", "LoopError", "LoopSolution", "solve_loop", "solve_network", "solve_two_terminal"]
