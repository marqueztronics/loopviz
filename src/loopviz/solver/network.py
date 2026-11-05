"""Resistor network for DC current spreading.

Unknowns
--------
* one node per copper cell of the involved nets on every copper layer, and
* one "super node" per equipotential region: each loop terminal (all its pads), and each
  via / plated-hole pad on each layer. Cells under such a region are absorbed into it.

Links (conductances, siemens)
-----------------------------
* between edge-adjacent cells of the same net on a layer, finite-volume style:
  each cell is a square of sheet conductance σ·t·f (f = copper fill fraction), so the link
  between two cells is the series connection of two half cells:
      g = σ·t · 2·f_a·f_b / (f_a + f_b)          (= σ·t, one square, for full cells)
  and between a super node and a free cell only the free half cell counts: g = 2·σ·t·f.
  A straight strip whose pads end on cell boundaries is therefore solved exactly.
* via / PTH barrels between consecutive layers:  g = σ·π(r² − (r − t_p)²) / Δz.

Coordinates stay in mm; σ·t is evaluated with t in metres, giving siemens per square.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from shapely.geometry import box
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from loopviz.assumptions import SolverSettings
from loopviz.geometry import shapes
from loopviz.model.board import Board, Pad
from loopviz.solver.raster import Grid, coverage

# link kinds
FACE_X, FACE_Y, BARREL, EXTERNAL = 0, 1, 2, 3


@dataclass
class TerminalSpec:
    key: str
    pads: list[Pad]


@dataclass
class SuperNode:
    id: int
    name: str  # e.g. "T:n0b0", "via:12@In1.Cu"
    kind: str  # "terminal" | "via" | "pth"
    layer: str | None  # None for a terminal spanning layers


@dataclass
class ViaInfo:
    x: float
    y: float
    net: str
    drill: float
    kind: str  # "via" | "pth"
    label: str
    layer_nodes: list[tuple[str, int]]  # (layer, node id) top to bottom
    barrel_links: list[int] = field(default_factory=list)  # indices into Network link arrays


@dataclass
class LayerGrid:
    name: str
    thickness_mm: float
    z_mm: float
    net: np.ndarray  # int16 net index per cell, -1 = no involved copper
    frac: np.ndarray  # float32 copper fill fraction
    node: np.ndarray  # int64 node id per cell, -1 = none
    is_super: np.ndarray  # bool, cell absorbed into a super node
    pcov: np.ndarray  # float32, coverage of each cell by pad/via regions (claimed or not)
    # face links: index into Network link arrays, -1 where there is no link
    link_x: np.ndarray  # (ny, nx-1)
    link_y: np.ndarray  # (ny-1, nx)


@dataclass
class Network:
    grid: Grid
    nets: list[str]
    layers: list[LayerGrid]
    n_nodes: int
    supers: list[SuperNode]
    terminals: dict[str, int]  # terminal key -> super node id
    vias: list[ViaInfo]
    a: np.ndarray  # link endpoints (node ids)
    b: np.ndarray
    g: np.ndarray  # conductance, S
    kind: np.ndarray  # FACE_X / FACE_Y / BARREL / EXTERNAL
    warnings: list[str]

    def add_links(self, a, b, g, kind: int) -> np.ndarray:
        start = len(self.a)
        self.a = np.concatenate([self.a, np.asarray(a, np.int64)])
        self.b = np.concatenate([self.b, np.asarray(b, np.int64)])
        self.g = np.concatenate([self.g, np.asarray(g, np.float64)])
        self.kind = np.concatenate([self.kind, np.full(len(np.atleast_1d(a)), kind, np.int8)])
        return np.arange(start, len(self.a))

    @property
    def n_cells(self) -> int:
        return int(sum(int((L.node >= 0).sum() - L.is_super.sum()) for L in self.layers))


def net_copper(board: Board, net: str, layer: str) -> BaseGeometry:
    """All copper of one net on one layer (zone fills, tracks, arcs, pads, via pads)."""
    parts: list[BaseGeometry] = []
    for z in board.zones:
        if z.net == net and layer in z.fills:
            parts.append(z.fills[layer])
    parts += [t.geom for t in board.tracks if t.net == net and t.layer == layer]
    parts += [a.geom for a in board.arcs if a.net == net and a.layer == layer]
    parts += [p.geom for p in board.pads() if p.net == net and layer in p.layers]
    parts += [v.geom for v in board.vias if v.net == net and layer in v.layers]
    return shapes.union(parts)


def choose_cell(total_area_mm2: float, s: SolverSettings) -> float:
    if s.cell_mm:
        return float(s.cell_mm)
    h = math.sqrt(max(total_area_mm2, 1e-6) / s.target_cells)
    return float(min(max(h, s.min_cell_mm), s.max_cell_mm))


def build_network(
    board: Board, nets: set[str], terminals: list[TerminalSpec], settings: SolverSettings,
    window: tuple[float, float, float, float] | None = None,
) -> Network:
    """``window`` (x0, y0, x1, y1, mm) clips all copper to that box; None = whole board."""
    warnings: list[str] = []
    st = board.stackup
    net_list = sorted(nets)
    layer_names = board.copper_layers

    # ---- geometry per (layer, net) ---------------------------------------------------------
    copper: dict[tuple[str, str], BaseGeometry] = {}
    clip = box(*window) if window else None
    for layer in layer_names:
        for n in net_list:
            g = net_copper(board, n, layer)
            if clip is not None and not g.is_empty:
                g = g.intersection(clip)
            if not g.is_empty:
                copper[(layer, n)] = g
    if not copper:
        raise ValueError("no copper found for nets: " + ", ".join(net_list))
    all_geom = unary_union(list(copper.values()))
    total_area = sum(g.area for g in copper.values())
    h = choose_cell(total_area, settings)
    grid = Grid.covering(all_geom.bounds, h)
    sigma = settings.sigma_s_per_m
    ss = settings.supersample

    # narrow-track warning
    widths = [t.width for t in board.tracks if t.net in nets] + [a.width for a in board.arcs if a.net in nets]
    if widths and min(widths) < 3 * h:
        warnings.append(
            f"narrowest loop track {min(widths):.3f} mm is less than 3 cells ({3 * h:.3f} mm) wide; its "
            "resistance may be off by >5 % — set a smaller cell size for accuracy"
        )

    # ---- rasterize ---------------------------------------------------------------------------
    layers: list[LayerGrid] = []
    for layer in layer_names:
        best = np.zeros((grid.ny, grid.nx), np.float32)
        lab = np.full((grid.ny, grid.nx), -1, np.int16)
        conflicts = 0
        for ni, n in enumerate(net_list):
            if (layer, n) not in copper:
                continue
            f = coverage(copper[(layer, n)], grid, ss)
            conflicts += int(((f > 0) & (best > 0)).sum())
            take = f > best
            lab[take] = ni
            best[take] = f[take]
        if conflicts:
            warnings.append(
                f"{layer}: {conflicts} cells contain copper of two loop nets (clearance below the cell size); "
                "each cell was given to the net with more copper"
            )
        cu = st.layer(layer)
        layers.append(
            LayerGrid(layer, cu.thickness_mm, cu.z_mm, lab, best,
                      np.full((grid.ny, grid.nx), -1, np.int64), np.zeros((grid.ny, grid.nx), bool),
                      np.zeros((grid.ny, grid.nx), np.float32), np.empty(0), np.empty(0))
        )
    by_name = {L.name: L for L in layers}

    # ---- super nodes ---------------------------------------------------------------------------
    supers: list[SuperNode] = []
    term_ids: dict[str, int] = {}
    pad_owner: dict[tuple[str, float, float], int] = {}

    def new_super(name: str, kind: str, layer: str | None) -> int:
        sid = len(supers)
        supers.append(SuperNode(sid, name, kind, layer))
        return sid

    # claimed: per layer, super index per cell (-1 none); filled before numbering nodes
    claim = {L.name: np.full((grid.ny, grid.nx), -1, np.int64) for L in layers}

    def claim_region(geom: BaseGeometry, layer: str, net: str, sid: int) -> bool:
        """Absorb cells of ``net`` under ``geom`` into super ``sid``. Returns True if any cell is
        (or already was, for another super) covered; merges are reported via the return code."""
        L = by_name[layer]
        if net not in net_list:
            return False
        ni = net_list.index(net)
        win = grid.window(geom.bounds)
        if win is None:
            return False
        sub, rs, cs = win  # rasterize only the pad's own neighbourhood, not the whole grid
        cov = np.where(L.net[rs, cs] == ni, coverage(geom, sub, ss), 0.0)
        np.maximum(L.pcov[rs, cs], cov, out=L.pcov[rs, cs])
        local = cov >= 0.5
        if not local.any():
            # small region: take the cell under its centre
            c = geom.centroid
            r, k = grid.cell_of(c.x, c.y)
            if 0 <= r < grid.ny and 0 <= k < grid.nx and L.net[r, k] == ni:
                if claim[layer][r, k] < 0:
                    claim[layer][r, k] = sid
                return True
            return False
        view = claim[layer][rs, cs]
        view[local & (view < 0)] = sid
        return True

    merges: list[tuple[int, int]] = []  # super pairs that are the same conductor

    for t in terminals:
        sid = new_super(f"T:{t.key}", "terminal", None)
        term_ids[t.key] = sid
        for p in t.pads:
            key = (p.id, round(p.x, 4), round(p.y, 4))
            if key in pad_owner:  # same pad used by two terminals: they are one conductor
                merges.append((pad_owner[key], sid))
                continue
            pad_owner[key] = sid
            for layer in p.layers:
                if p.net not in net_list:
                    continue
                # cells already owned by another terminal stay with it (pads never overlap in practice)
                if not claim_region(p.geom, layer, p.net, sid):
                    warnings.append(f"pad {p.id} has no copper cell on {layer}")

    vias: list[ViaInfo] = []
    plated: list[tuple[float, float, str, float, list[str], str, str, BaseGeometry]] = []
    for i, v in enumerate(board.vias):
        if v.net in nets and len(v.layers) >= 2 and (clip is None or clip.contains(v.geom.centroid)):
            plated.append((v.x, v.y, v.net, v.drill, v.layers, "via", f"via{i}", v.geom))
    for p in board.pads():
        if (p.net in nets and p.kind == "thru_hole" and p.drill and len(p.layers) >= 2
                and (p.id, round(p.x, 4), round(p.y, 4)) not in pad_owner
                and (clip is None or clip.contains(p.geom.centroid))):
            plated.append((p.x, p.y, p.net, p.drill, p.layers, "pth", p.id, p.geom))

    for x, y, net, drill, vlayers, kind, label, shape in plated:
        nodes: list[tuple[str, int]] = []
        for layer in vlayers:
            L = by_name[layer]
            geom = shape  # via pad disc, or the PTH pad's own shape
            r, k = grid.cell_of(x, y)
            existing = claim[layer][r, k] if (0 <= r < grid.ny and 0 <= k < grid.nx) else -1
            if existing >= 0:
                # via inside a terminal pad or overlapping another via: same conductor on this layer
                nodes.append((layer, int(existing)))
                continue
            sid = new_super(f"{kind}:{label}@{layer}", kind, layer)
            if claim_region(geom, layer, net, sid):
                nodes.append((layer, sid))
            else:
                supers.pop()
        if len(nodes) >= 2:
            vias.append(ViaInfo(x, y, net, drill, kind, label, nodes))

    # ---- number nodes ------------------------------------------------------------------------------
    n_super = len(supers)
    next_id = n_super
    for L in layers:
        c = claim[L.name]
        cu = L.net >= 0
        L.is_super = cu & (c >= 0)
        L.node[L.is_super] = c[L.is_super]
        free = cu & ~L.is_super
        nfree = int(free.sum())
        L.node[free] = np.arange(next_id, next_id + nfree)
        next_id += nfree

    net = Network(grid, net_list, layers, next_id, supers, term_ids, vias,
                  np.empty(0, np.int64), np.empty(0, np.int64), np.empty(0), np.empty(0, np.int8), warnings)

    # ---- face links ---------------------------------------------------------------------------------
    for L in layers:
        gs = sigma * L.thickness_mm * 1e-3  # S per square
        for axis, kind in ((1, FACE_X), (0, FACE_Y)):
            sl_a = (slice(None), slice(None, -1)) if axis == 1 else (slice(None, -1), slice(None))
            sl_b = (slice(None), slice(1, None)) if axis == 1 else (slice(1, None), slice(None))
            A, B = L.node[sl_a], L.node[sl_b]
            ok = (A >= 0) & (B >= 0) & (A != B) & (L.net[sl_a] == L.net[sl_b])
            fa, fb = L.frac[sl_a].astype(np.float64), L.frac[sl_b].astype(np.float64)
            sa, sb = L.is_super[sl_a], L.is_super[sl_b]
            pa, pb = L.pcov[sl_a].astype(np.float64), L.pcov[sl_b].astype(np.float64)
            # Super node <-> free cell: the equipotential pad edge sits inside one of the two cells.
            # In 1-D, with q = pad coverage of the super cell and p of the free cell, the distance from
            # the pad edge to the free cell's centre is h·(1.5 − q − p); for a pad ending exactly on
            # the shared face (q = 1, p = 0) that is h/2, i.e. g = 2·σt·f. Off-grid pad edges thus keep
            # their true position instead of snapping by up to half a cell.
            d_ab = np.maximum(1.5 - pa - pb, 0.05)
            with np.errstate(divide="ignore", invalid="ignore"):
                g = np.where(~sa & ~sb, 2 * fa * fb / (fa + fb),
                             np.where(sa & ~sb, fb / d_ab, np.where(~sa & sb, fa / d_ab, 2.0)))
            g = g * gs
            ok &= g > 0
            idx = np.full(A.shape, -1, np.int64)
            ids = net.add_links(A[ok], B[ok], g[ok], kind)
            idx[ok] = ids
            if kind == FACE_X:
                L.link_x = idx
            else:
                L.link_y = idx

    # ---- barrels ------------------------------------------------------------------------------------
    t_p = settings.plating_um * 1e-3
    ba: list[int] = []
    bb: list[int] = []
    bg: list[float] = []
    owner: list[int] = []
    for vi, v in enumerate(vias):
        r = v.drill / 2
        area_mm2 = math.pi * (r**2 - max(r - t_p, 0.0) ** 2)
        for (la, na), (lb, nb) in zip(v.layer_nodes, v.layer_nodes[1:], strict=False):
            if na == nb:
                continue
            dz = abs(st.layer(la).z_mm - st.layer(lb).z_mm)
            ba.append(na)
            bb.append(nb)
            bg.append(sigma * (area_mm2 * 1e-6) / (dz * 1e-3))
            owner.append(vi)
    if ba:  # one concatenation for all barrels (per-via appends are quadratic on big boards)
        ids = net.add_links(ba, bb, bg, BARREL)
        for vi, li in zip(owner, ids, strict=True):
            vias[vi].barrel_links.append(int(li))

    # ---- merges of supers that are one conductor (shared pads) ---------------------------------
    for sa_, sb_ in merges:
        net.add_links([sa_], [sb_], [np.inf], EXTERNAL)  # resolved as an ideal merge by the solver
    return net
