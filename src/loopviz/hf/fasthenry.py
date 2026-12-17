"""FastHenry backend: loop impedance R(f) + jωL(f) with skin, proximity and current crowding.

FastHenry (MIT; FastFieldSolvers' FastHenry2 on Windows) is a magnetoquasistatic solver: it
splits conductors into filaments and solves for the current distribution at each frequency
including all mutual inductances. It must be installed separately; loopviz finds it on PATH,
in the usual FastFieldSolvers install folder, or through ``LOOPVIZ_FASTHENRY``.

Two kinds of binary are supported: a console ``fasthenry`` (Unix builds; run as
``fasthenry loop.inp``) and FastFieldSolvers' Windows ``FastHenry2.exe``, a GUI program that
ignores command-line arguments and is driven through its COM Automation interface
(``FastHenry2.Document``). loopviz drives it with a short Windows PowerShell script, so no
extra Python package is needed. Both write ``Zc.mat`` next to the input file, which is what
loopviz reads.

Model export
------------
The model is built from the same network as the DC solve (``build_network``), on a coarser
grid (``HFSettings.cell_mm``):

* every copper cell is a FastHenry node at the cell centre and at its layer's height;
* edge-adjacent cells of the same net are joined by a segment one cell long, as wide as the
  copper shared by the two cells and as thick as the foil. The width is taken from the DC
  network's link conductance (g = σ·t·w/h), so the model's DC resistance equals the DC
  solver's at the same cell size (a test checks this) — so each pour becomes a mesh of segments, like FastHenry's own
  uniform planes but following arbitrary copper shapes;
* via / PTH barrels are vertical segments with a square cross-section of the drill's area,
  whose conductivity is scaled so the DC resistance equals the plated barrel's;
* pads are equipotential (``.equiv`` of all cells under them), as in the DC model, and
  components are ideal shorts (``.equiv`` of their terminals), except the driving component,
  which is replaced by a port (``.external``).

For a switching converter both states go into one model with one port each: the on-state's
and the off-state's own switch (a component in one loop but not the other). Components
both loops share are shorts. Port currents are both oriented along their loop, so
``Z_hot = Z11 + Z22 − Z12 − Z21`` (port 1 driven with +I, port 2 with −I: exactly the
switched current, nothing through the shared parts).

Limitations (also in ``ASSUMPTIONS``): only copper of the loop's nets inside the solve
window is modelled (no eddy currents in other nets' planes); one filament across each
segment's width (lateral crowding is resolved by the cell mesh, not inside a cell); package
inductance is added afterwards as user-entered values.
"""

from __future__ import annotations

import glob
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
import scipy.sparse as sp
from scipy.sparse.csgraph import connected_components
from scipy.sparse.linalg import spsolve

from loopviz.assumptions import SolverSettings
from loopviz.model.board import Board
from loopviz.model.loop import LoopDefinition, Segment
from loopviz.solver.dc import LoopError, LoopSetup, _pick_source, loop_setup
from loopviz.solver.network import EXTERNAL, Network, build_network

MU0 = 4e-7 * math.pi


@dataclass
class HFSettings:
    freq_hz: float = 50e6
    cell_mm: float = 1.0  # model mesh size; FastHenry time grows ~ segments^1.5 (0.5 mm: ~20x slower, L within ~10 %)
    window_margin_mm: float = 5.0  # copper beyond the loop pads' box + this margin is left out
    nhinc: int | None = None  # filaments through the foil thickness; None = from the skin depth
    max_segments: int = 60_000
    timeout_s: float = 3600.0  # 1 h: sub-millimetre meshes on real boards can take tens of minutes
    executable: str | None = None  # FastHenry binary; None = search

    def to_json(self) -> dict:
        return dict(self.__dict__)


ASSUMPTIONS = [
    ("HF mode", "FastHenry magnetoquasistatic solve at the stated frequency: current distribution with skin "
                "and proximity effect and all mutual inductances; no capacitance, no radiation."),
    ("HF model", "loop nets' copper inside the solve window as a mesh of segments (one per cell face), "
                 "vias as plated barrels, pads equipotential, components ideal shorts; the driving "
                 "component is the port. Other nets' copper (e.g. planes the loop does not use) is not "
                 "modelled, so eddy-current shielding by it is missing."),
    ("HF mesh", "one filament across each segment's width (lateral crowding is resolved by the cell mesh, "
                "so it is limited by the cell size); filaments through the foil from the skin depth."),
    ("HF switching", "on- and off-state ports are each state's own switch; parts both states share are "
                     "shorts. Z_hot = Z11 + Z22 − 2·Z12 drives exactly the switched current."),
]


def skin_depth_mm(freq_hz: float, sigma_s_per_m: float) -> float:
    return 1e3 * math.sqrt(2.0 / (2 * math.pi * freq_hz * MU0 * sigma_s_per_m))


# ---------------------------------------------------------------------------------------------
# finding the solver


_INSTALL_GLOBS = [
    r"C:\Program Files*\FastFieldSolvers\**\fasthenry*.exe",
    r"C:\Program Files*\FastFieldSolvers\**\FastHenry2*.exe",
    "/usr/local/bin/fasthenry",
    "/opt/*/bin/fasthenry",
]


def find_fasthenry(explicit: str | None = None) -> str | None:
    """Path of a FastHenry executable, or None. Order: argument, $LOOPVIZ_FASTHENRY, PATH,
    usual install folders."""
    for c in (explicit, os.environ.get("LOOPVIZ_FASTHENRY")):
        if c:
            return c if os.path.isfile(c) else shutil.which(c)
    for name in ("fasthenry", "fasthenry.exe", "FastHenry2"):
        p = shutil.which(name)
        if p:
            return p
    for pat in _INSTALL_GLOBS:
        hits = sorted(glob.glob(pat, recursive=True))
        # prefer the console solver over the GUI front end
        hits.sort(key=lambda h: (0 if os.path.basename(h).lower().startswith("fasthenry.") else 1, h))
        if hits:
            return hits[0]
    return None


# ---------------------------------------------------------------------------------------------
# model


@dataclass
class FHSegment:
    name: str
    n1: str
    n2: str
    w: float  # mm
    h: float  # mm
    sigma: float | None = None  # S/mm; None = default
    link: int = -1  # the DC network link this segment models (face or via barrel); -1 none


@dataclass
class FHModel:
    nodes: dict[str, tuple[float, float, float]]
    segments: list[FHSegment]
    equivs: list[list[str]]  # groups of nodes that are one node
    ports: list[tuple[str, str, str]]  # (node_plus, node_minus, name), oriented along each loop
    sigma_s_per_mm: float
    nhinc: int
    freq_hz: float
    cell_mm: float
    warnings: list[str] = field(default_factory=list)
    title: str = "loopviz model"
    # what the model was built from, for mapping FastHenry's currents back onto the grid
    network: Network | None = field(default=None, repr=False)
    setup: LoopSetup | None = field(default=None, repr=False)
    settings: SolverSettings | None = field(default=None, repr=False)

    @property
    def n_filaments(self) -> int:
        return len(self.segments) * self.nhinc

    def to_inp(self) -> str:
        out = [f"* {self.title}",
               "* generated by loopviz; coordinates in mm, sigma in S/mm",
               ".units mm",
               f".default sigma={self.sigma_s_per_mm:.6g} nhinc={self.nhinc} nwinc=1 rh=2"]
        out += [f"{n} x={x:.5f} y={y:.5f} z={z:.5f}" for n, (x, y, z) in self.nodes.items()]
        for s in self.segments:
            extra = f" sigma={s.sigma:.6g}" if s.sigma is not None else ""
            out.append(f"{s.name} {s.n1} {s.n2} w={s.w:.5f} h={s.h:.5f}{extra}")
        for g in self.equivs:
            for k in range(1, len(g), 16):  # rep + up to 16 per line keeps lines short
                out.append(".equiv " + " ".join([g[0], *g[k:k + 16]]))
        for a, b, name in self.ports:
            out.append(f".external {a} {b} {name}")
        out.append(f".freq fmin={self.freq_hz:.6g} fmax={self.freq_hz:.6g} ndec=1")
        out.append(".end")
        return "\n".join(out) + "\n"

    def dc_resistance(self) -> np.ndarray:
        """Port resistance matrix (Ω) of the model treated as a resistor network — a cheap check
        that the export is connected and matches the DC solver. Raises LoopError if a port is open."""
        idx: dict[str, int] = {n: i for i, n in enumerate(self.nodes)}
        parent = np.arange(len(idx))

        def find(i: int) -> int:
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        for g in self.equivs:
            r0 = find(idx[g[0]])
            for n in g[1:]:
                parent[find(idx[n])] = r0
        roots = np.array([find(i) for i in range(len(idx))])
        uniq, cls = np.unique(roots, return_inverse=True)
        a = np.array([cls[idx[s.n1]] for s in self.segments])
        b = np.array([cls[idx[s.n2]] for s in self.segments])
        length = np.array([np.linalg.norm(np.subtract(self.nodes[s.n1], self.nodes[s.n2])) for s in self.segments])
        sig = np.array([s.sigma if s.sigma is not None else self.sigma_s_per_mm for s in self.segments])
        g = sig * np.array([s.w * s.h for s in self.segments]) / length
        keep = a != b
        a, b, g = a[keep], b[keep], g[keep]
        n = len(uniq)
        G = sp.coo_matrix((np.concatenate([g, g, -g, -g]),
                           (np.concatenate([a, b, a, b]), np.concatenate([a, b, b, a]))), shape=(n, n)).tocsr()
        ncomp, comp = connected_components(G, directed=False)
        ports = [(cls[idx[p]], cls[idx[m]]) for p, m, _ in self.ports]
        for (p, m), (_, _, name) in zip(ports, self.ports, strict=True):
            if comp[p] != comp[m]:
                raise LoopError(f"port {name}: the loop is not closed through the modelled copper")
        # ground one node per connected piece (floating islands do not matter)
        grounds = {int(np.flatnonzero(comp == c)[0]) for c in range(ncomp)}
        free = np.array([i for i in range(n) if i not in grounds])
        pos = -np.ones(n, np.int64)
        pos[free] = np.arange(len(free))
        Gr = G[free][:, free].tocsc()
        R = np.zeros((len(ports), len(ports)))
        for j, (p, m) in enumerate(ports):
            rhs = np.zeros(len(free))
            if pos[p] >= 0:
                rhs[pos[p]] += 1.0
            if pos[m] >= 0:
                rhs[pos[m]] -= 1.0
            v = np.zeros(n)
            v[free] = spsolve(Gr, rhs)
            for i, (pi, mi) in enumerate(ports):
                R[i, j] = v[pi] - v[mi]
        return R


def _segment_role(loops: list[LoopDefinition], segss: list[list[Segment]], s: SolverSettings):
    """Per loop: index of the port segment, and the set of refs shared with another loop."""
    if len(loops) == 1:
        return [_pick_source(segss[0], loops[0], s)], set()
    refsets = [{r for x in segs if x.kind == "component" for r in x.refs} for segs in segss]
    shared = set.intersection(*refsets)
    ports = []
    for lp, segs in zip(loops, segss, strict=True):
        private = [x for x in segs if x.kind == "component" and not (set(x.refs) & shared)]
        if not private:
            raise LoopError(f"loop '{lp.name}' has no component of its own to drive it (all its parts are shared)")
        ports.append(_pick_source(private, lp, s))
    return ports, shared


def build_model(board: Board, loops: list[LoopDefinition], hs: HFSettings | None = None,
                settings: SolverSettings | None = None) -> FHModel:
    """FastHenry model of one loop (one port) or of an on/off pair (two ports)."""
    hs = hs or HFSettings()
    base = settings or SolverSettings()
    s = SolverSettings.from_json({**base.to_json(), "cell_mm": hs.cell_mm,
                                  "window_margin_mm": hs.window_margin_mm})
    ls = loop_setup(board, loops, s)
    net = build_network(board, ls.nets, ls.all_terms, s, ls.window)
    try:
        model = _model_from_network(board, loops, ls, net, hs, s)
        model.dc_resistance()
        model.network, model.setup, model.settings = net, ls, s
        return model
    except LoopError:
        if ls.window is None:
            raise
    s2 = SolverSettings.from_json({**s.to_json(), "window_margin_mm": 0.0})
    ls = loop_setup(board, loops, s2)
    net = build_network(board, ls.nets, ls.all_terms, s2, None)
    model = _model_from_network(board, loops, ls, net, hs, s2)
    model.network, model.setup, model.settings = net, ls, s2
    model.warnings.insert(0, f"the loop's copper leaves the {hs.window_margin_mm:g} mm HF window; "
                             "modelled the whole board instead")
    return model


def _no_cell_message(ls, net: Network, sid: int, h: float) -> str:
    """Why a port's terminal has no node in the HF model, naming its pads."""
    key = next((k for k, v in net.terminals.items() if v == sid), None)
    pads = next((t.pads for t in ls.all_terms if t.key == key), [])
    names = ", ".join(sorted({p.id for p in pads})) or "a port pad"
    g = net.grid
    inside = [p for p in pads if 0 <= g.cell_of(p.x, p.y)[0] < g.ny and 0 <= g.cell_of(p.x, p.y)[1] < g.nx]
    if pads and not inside:
        return f"{names}: outside the HF model's window"
    small = min((min(p.size) for p in pads), default=0.0)
    return (f"{names}: no copper cell of its own in the {h:g} mm HF mesh. The pad ({small:g} mm wide) is "
            f"smaller than a cell, and the cell under it went to a neighbouring net's copper. "
            f"Use a smaller HF cell size.")


def _model_from_network(board, loops, ls, net: Network, hs: HFSettings, s: SolverSettings) -> FHModel:
    warnings = list(net.warnings)
    grid = net.grid
    h = grid.h
    xs, ys = grid.cell_centers()
    sigma_mm = s.sigma_s_per_m * 1e-3
    t_min = min(L.thickness_mm for L in net.layers)
    delta = skin_depth_mm(hs.freq_hz, s.sigma_s_per_m)
    # rh=2 spaces the filaments geometrically towards both surfaces, so ~t/δ of them resolve the skin
    nhinc = hs.nhinc or int(min(5, max(1, math.ceil(t_min / delta))))

    # ---- which super nodes are one conductor --------------------------------------------------
    n_super = len(net.supers)
    parent = list(range(n_super))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        parent[find(j)] = find(i)

    for a, b in zip(net.a[net.kind == EXTERNAL], net.b[net.kind == EXTERNAL], strict=True):
        union(int(a), int(b))
    T = net.terminals
    port_ids, shared = _segment_role(loops, ls.segss, s)
    port_terms: list[tuple[int, int]] = []
    for lp, segs, pre, src in zip(loops, ls.segss, ls.prefixes, port_ids, strict=True):
        n = len(lp.nodes)
        for x in segs:
            if x.kind != "component":
                continue
            i, j = x.index, (x.index + 1) % n
            if x.index == src:
                fr = [T[f"{pre}n{i}b{b}"] for b in range(len(lp.nodes[i].branches))]
                to = [T[f"{pre}n{j}b{b}"] for b in range(len(lp.nodes[j].branches))]
                for f in fr[1:]:
                    union(fr[0], f)
                for t in to[1:]:
                    union(to[0], t)
                port_terms.append((to[0], fr[0]))
                continue
            for bi, ref in enumerate(x.refs):
                union(T[f"{pre}n{i}b{bi}"], T[f"{pre}n{j}b{bi}"])
                c = lp.components.get(ref)
                if c and c.esr_mohm > 0:
                    warnings.append(f"{ref}: ESR is ignored by the HF model (ideal short)")

    # ---- nodes ------------------------------------------------------------------------------------
    nodes: dict[str, tuple[float, float, float]] = {}
    members: dict[int, list[str]] = {}  # super root -> node names
    names_per_layer = []
    for li, L in enumerate(net.layers):
        names = np.full(L.node.shape, "", dtype=object)
        rr, cc = np.nonzero(L.node >= 0)
        for r, c in zip(rr.tolist(), cc.tolist(), strict=True):
            nm = f"N{li}_{r}_{c}"
            names[r, c] = nm
            nodes[nm] = (float(xs[c]), float(ys[r]), L.z_mm)
            if L.is_super[r, c]:
                members.setdefault(find(int(L.node[r, c])), []).append(nm)
        names_per_layer.append(names)

    # ---- face segments ----------------------------------------------------------------------------
    segments: list[FHSegment] = []
    for li, L in enumerate(net.layers):
        names = names_per_layer[li]
        root = np.where(L.is_super, L.node, -1)
        if L.is_super.any():
            sup = L.node[L.is_super]
            root[L.is_super] = np.array([find(int(v)) for v in sup])
        for axis in (1, 0):
            sa = (slice(None), slice(None, -1)) if axis == 1 else (slice(None, -1), slice(None))
            sb = (slice(None), slice(1, None)) if axis == 1 else (slice(1, None), slice(None))
            ok = (L.node[sa] >= 0) & (L.node[sb] >= 0) & (L.net[sa] == L.net[sb])
            ok &= ~((root[sa] >= 0) & (root[sa] == root[sb]))  # both in one equipotential region
            # width from the DC network's own link conductance (g = σ·t·w/h), so the model's DC
            # resistance equals the DC solver's, including its sub-cell placement of pad edges
            link = L.link_x if axis == 1 else L.link_y
            gs = s.sigma_s_per_m * L.thickness_mm * 1e-3
            w = np.where(link >= 0, h * net.g[np.maximum(link, 0)] / gs, 0.0)
            ok &= (link >= 0) & np.isfinite(w) & (w > 1e-3 * h)
            for r, c in zip(*np.nonzero(ok), strict=True):
                r2, c2 = (r, c + 1) if axis == 1 else (r + 1, c)
                segments.append(FHSegment(f"E{len(segments)}", names[r, c], names[r2, c2],
                                          float(w[r, c]), L.thickness_mm, link=int(link[r, c])))

    # ---- via / PTH barrels -------------------------------------------------------------------------
    t_p = s.plating_um * 1e-3
    zs = {L.name: L.z_mm for L in net.layers}
    for vi, v in enumerate(net.vias):
        r = v.drill / 2
        side = v.drill * math.sqrt(math.pi) / 2  # square with the drill's area
        ring = math.pi * (r**2 - max(r - t_p, 0.0) ** 2)
        prev = None
        nb = 0  # index into v.barrel_links (the network links barrels between different nodes)
        for k, (layer, sid) in enumerate(v.layer_nodes):
            nm = f"NV{vi}_{k}"  # FastHenry: node names start with N
            nodes[nm] = (v.x, v.y, zs[layer])
            members.setdefault(find(sid), []).append(nm)
            if prev is not None and prev[1] != sid:
                link = v.barrel_links[nb] if nb < len(v.barrel_links) else -1
                nb += 1
                if find(prev[1]) != find(sid):
                    segments.append(FHSegment(f"E{len(segments)}", prev[0], nm, side, side,
                                              sigma_mm * ring / side**2, link=link))
            prev = (nm, sid)

    if len(segments) > hs.max_segments:
        raise LoopError(f"HF model has {len(segments)} segments (limit {hs.max_segments}); increase the HF cell "
                        f"size (now {h:g} mm) or reduce the window")

    # ---- equivalences and ports ------------------------------------------------------------------
    equivs = [g for g in members.values() if len(g) > 1]
    ports = []
    for k, (to, fr) in enumerate(port_terms):
        a, b = members.get(find(to)), members.get(find(fr))
        if not a or not b:
            raise LoopError(_no_cell_message(ls, net, to if not a else fr, h))
        name = loops[k].name or f"port{k + 1}"
        ports.append((a[0], b[0], re.sub(r"\W+", "_", name)))
    title = " / ".join(f"{lp.name}: {lp.to_text()}" for lp in loops)
    return FHModel(nodes, segments, equivs, ports, sigma_mm, nhinc, hs.freq_hz, h, warnings, title)


# ---------------------------------------------------------------------------------------------
# running and reading results

_HEADER = re.compile(r"Impedance matrix for frequency\s*=\s*([-+0-9.eE]+)\s+(\d+)\s*x\s*(\d+)")
_UNUM = r"(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_COMPLEX = re.compile(rf"([-+]?{_UNUM})\s*([-+])\s*({_UNUM})j")


def parse_zc(text: str) -> list[tuple[float, np.ndarray]]:
    """Parse FastHenry's Zc.mat: [(frequency, complex impedance matrix in Ω)]."""
    out = []
    heads = list(_HEADER.finditer(text))
    for k, m in enumerate(heads):
        f, nr, nc = float(m.group(1)), int(m.group(2)), int(m.group(3))
        body = text[m.end(): heads[k + 1].start() if k + 1 < len(heads) else len(text)]
        vals = [complex(float(a), (1 if sg == "+" else -1) * float(b)) for a, sg, b in _COMPLEX.findall(body)]
        if len(vals) < nr * nc:
            raise ValueError(f"Zc.mat: expected {nr * nc} values at f = {f:g}, found {len(vals)}")
        out.append((f, np.array(vals[: nr * nc]).reshape(nr, nc)))
    if not out:
        raise ValueError("Zc.mat: no impedance matrix found")
    return out


@dataclass
class RunOutput:
    z: np.ndarray
    freq_hz: float
    seconds: float
    log: str
    # complex current (A, from n1 to n2) in each segment, per port: row k = 1 V on port k, the other
    # ports shorted (one admittance column). None if FastHenry wrote no current files.
    seg_currents: np.ndarray | None = None


class HFCancelled(LoopError):
    """The run was cancelled by the user."""


class HFProgress:
    """Which step of a FastHenry analysis is running, read from FastHenry's own log.

    FastHenry reports phases, not a percentage: setup, the sparse preconditioner (usually the
    longest step, with no progress output of its own), then one GMRES solve per port with its
    iteration numbers. Progress is therefore a list of steps, the current one, a detail line
    and, once one port's solve has been timed, an estimate of the time left for the others.
    ``on_change`` is called (from the runner's reader thread) with ``snapshot()`` on changes.
    """

    def __init__(self, ports: list[str], on_change: Callable[[dict], None] | None = None):
        self.ports = ports
        self.on_change = on_change
        solve = ["Solve"] if len(ports) == 1 else [f"Solve {p}-state port" for p in ports]
        self.steps = ["Build the model", "FastHenry setup", "Preconditioner", *solve, "Read results"]
        self.step = 0
        self.detail = ""
        self.t0 = time.perf_counter()
        self._port_t: list[float] = []  # start time of each port's solve
        self._tail = ""

    @property
    def _pre(self) -> int:
        return 2

    def _set(self, step: int, detail: str = "") -> None:
        if (step, detail) != (self.step, self.detail):
            self.step, self.detail = step, detail
            if self.on_change:
                self.on_change(self.snapshot())

    def model_built(self, n_filaments: int) -> None:
        self._set(1, f"{n_filaments:,} filaments")

    def feed(self, text: str) -> None:
        """Read new FastHenry log text (any chunking)."""
        lines = (self._tail + text).split("\n")
        self._tail = lines[-1][-400:]
        if not re.fullmatch(r"[\d ]+", lines[-1].strip() or "x"):
            lines.pop()  # an unfinished line is read once complete; GMRES iterations (no newline) now
        for ln in lines:
            s = ln.strip()
            if "Forming sparse matrix preconditioner" in s:
                self._set(self._pre, "usually the longest step; FastHenry reports no progress inside it")
            elif m := re.match(r"conductor (\d+) from node", s):
                self._port_t.append(time.perf_counter())
                self._set(min(self._pre + 1 + int(m.group(1)), len(self.steps) - 2), "starting GMRES")
            elif s and self.step > self._pre and re.fullmatch(r"[\d ]+", s):
                self._set(self.step, f"GMRES iteration {s.split()[-1]}")
            elif "impedance matrices dumped" in s:
                self._set(len(self.steps) - 1)

    def eta_s(self) -> float | None:
        """Seconds left, from the mean time per port so far (once a port's solve has finished)."""
        n = len(self._port_t)
        if n < 2 or self.step == len(self.steps) - 1:
            return None
        per = (self._port_t[-1] - self._port_t[0]) / (n - 1)
        left = per * (len(self.ports) - n + 1) - (time.perf_counter() - self._port_t[-1])
        return max(left, 0.0)

    def snapshot(self) -> dict:
        return {"steps": self.steps, "step": self.step, "detail": self.detail,
                "elapsed_s": round(time.perf_counter() - self.t0, 1), "eta_s": self.eta_s()}


def is_automation_binary(exe: str) -> bool:
    """FastFieldSolvers' Windows FastHenry2.exe: a GUI program driven through COM Automation."""
    return os.name == "nt" and os.path.basename(exe).lower().startswith("fasthenry2")


# Drives FastHenry2.exe through COM Automation: Run, poll IsRunning, Quit. FastHenry's log is
# forwarded to stdout through SetLogCallback (a small COM-visible class; if it cannot be
# compiled the run goes on without a log). Creating $StopFile stops the run. Zc.mat appears
# next to the input file. Exit code 0 = finished (Zc.mat is checked by the caller).
_COM_SCRIPT = r"""param([string]$Inp, [string]$StopFile, [string]$Options)
$ErrorActionPreference = 'Stop'
try { $fh = New-Object -ComObject FastHenry2.Document }
catch { Write-Output "cannot create the FastHenry2.Document COM object: $_"; exit 3 }
try {
  Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
[ComVisible(true), ClassInterface(ClassInterfaceType.AutoDispatch)]
public class LoopvizFHLog {
  public void log(string text, int color) { Console.Out.Write(text); Console.Out.Flush(); }
}
'@
  [void]$fh.SetLogCallback((New-Object LoopvizFHLog), 'log')
} catch { Write-Output "(no FastHenry log: $_)" }
try {
  if (-not $fh.Run('"' + $Inp + '" ' + $Options)) { Write-Output 'FastHenry2 did not start a simulation'; exit 4 }
  while ($fh.IsRunning()) {  # a method in the type library: as a property it reads $null
    Start-Sleep -Milliseconds 200
    if (Test-Path -LiteralPath $StopFile) { [void]$fh.Stop(); Write-Output 'stopped'; exit 6 }
  }
} finally { [void]$fh.Quit() }
exit 0
"""


# FastHenry options. "-p seg" (a preconditioner per segment) instead of the default sparse
# preconditioner: identical results, and forming the default one grows so fast with the number of
# filaments that on board-sized models it took most of the run (a 4-layer buck at 1.5 mm with 23k
# filaments: over 30 min with the default, 155 s with seg; the examples at 1 mm: 20 s -> 9 s).
# "-d grids" also writes the current density in every filament (Jreal<k>_<f>.mat, Jimag...), for
# the HF current view; about 1 s more on the examples.
FH_OPTIONS = ["-p", "seg", "-d", "grids"]


def filament_fractions(n: int, rh: float = 2.0) -> np.ndarray:
    """Thickness fraction of each of the ``n`` filaments through a segment's height, in FastHenry's
    order, for ``.default rh=2``: each filament is rh times thicker than its neighbour towards the
    nearest surface (n = 4: 1, 2, 2, 1 sixths). A test checks this against FastHenry's own output."""
    k = np.minimum(np.arange(n), n - 1 - np.arange(n))
    w = rh ** k.astype(float)
    return w / w.sum()


def read_segment_currents(work: str, model: FHModel) -> np.ndarray | None:
    """Per-port complex segment currents from FastHenry's ``-d grids`` files (see RunOutput).

    Each file line is one filament: its position (m) and its current density (A/m²) as a vector
    along it. The ``nhinc`` filaments of a segment are consecutive lines, one block; FastHenry may
    cut a long segment (a via barrel through the core) into several pieces, each its own block,
    so blocks are matched to segments by position — the block's centre lies on the segment's axis
    at its n1 end or along it — not by order. A filament's current is J × its cross-section
    (width × its share of the height); a segment's current is the mean over its pieces of the
    blocks' sums. Returns None if the files are missing or don't match the model."""
    from scipy.spatial import cKDTree

    nseg, n = len(model.segments), model.nhinc
    frac = filament_fractions(n)
    a = np.array([model.nodes[x.n1][:3] for x in model.segments], float)
    b = np.array([model.nodes[x.n2][:3] for x in model.segments], float)
    seglen = np.linalg.norm(b - a, axis=1)
    u = (b - a) / seglen[:, None]  # unit vector n1 -> n2
    area = np.array([x.w * x.h for x in model.segments]) * 1e-6  # m²
    tree = cKDTree((a + b) / 2)
    r = float(seglen.max()) / 2 + 0.01
    owner: np.ndarray | None = None
    out = []
    for k in range(1, len(model.ports) + 1):
        parts = []
        for kind in ("Jreal", "Jimag"):
            files = sorted(glob.glob(os.path.join(work, f"{kind}{k}_*.mat")))
            if not files:
                return None
            try:
                d = np.loadtxt(files[-1], ndmin=2)  # the last frequency point
            except ValueError:
                return None
            if d.ndim != 2 or d.shape[1] != 6 or len(d) % n:
                return None
            blocks = d.reshape(-1, n, 6)
            if owner is None:  # the same layout in every file: match blocks to segments once
                owner = _match_blocks(blocks[:, :, :3].mean(axis=1) * 1e3, a, u, seglen, tree, r)
                if owner is None:
                    return None
            # current of each block: Σ J·u × filament area, signed along n1 -> n2
            jb = np.einsum("bni,bi->bn", blocks[:, :, 3:], u[owner])
            ib = (jb * frac[None, :]).sum(axis=1) * area[owner]
            tot = np.bincount(owner, ib, nseg)
            pieces = np.bincount(owner, minlength=nseg)
            parts.append(tot / np.maximum(pieces, 1))
        out.append(parts[0] + 1j * parts[1])
    return np.array(out)


def _match_blocks(c: np.ndarray, a: np.ndarray, u: np.ndarray, seglen: np.ndarray, tree, r: float,
                  tol: float = 0.01) -> np.ndarray | None:
    """Segment index of each filament block centre ``c`` (mm): on the segment's axis, at
    0 <= t < length from its n1 end. A centre at a node fits every segment starting there (the x
    and the y face of a cell); blocks come in segment order, so the first fitting segment not
    before the previous block's is taken. None if a block fits none or a segment gets none."""
    owner = np.full(len(c), -1)
    prev = 0
    for i, cands in enumerate(tree.query_ball_point(c, r)):
        for sidx in sorted(cands):
            if sidx < prev:
                continue
            dv = c[i] - a[sidx]
            t = float(dv @ u[sidx])
            if -tol <= t < seglen[sidx] - tol and np.linalg.norm(dv - t * u[sidx]) < tol:
                owner[i] = prev = sidx
                break
        else:
            return None
    if (owner < 0).any() or len(np.unique(owner)) != len(a):
        return None
    return owner


def _command(exe: str, work: str) -> list[str]:
    if not is_automation_binary(exe):
        return [exe, "loop.inp", *FH_OPTIONS]
    script = os.path.join(work, "run_fasthenry2.ps1")
    with open(script, "w", encoding="utf-8", newline="\r\n") as f:
        f.write(_COM_SCRIPT)
    return ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", script,
            "-Inp", os.path.join(work, "loop.inp"), "-StopFile", os.path.join(work, "stop"),
            "-Options", " ".join(FH_OPTIONS)]


def _stop(p: subprocess.Popen, work: str, automation: bool) -> None:
    """Stop a run. FastHenry2 is asked to stop through its script, so it does not keep running
    unseen after the script is gone; anything else (or a script that does not react) is killed."""
    if automation:
        open(os.path.join(work, "stop"), "w").close()
        try:
            p.wait(15)
            return
        except subprocess.TimeoutExpired:
            pass
    p.kill()
    p.wait()


def run_model(model: FHModel, exe: str, timeout_s: float = 3600.0, keep_dir: str | None = None,
              progress: HFProgress | None = None, cancel: threading.Event | None = None) -> RunOutput:
    """Run FastHenry on the model and read Zc.mat. The log is streamed into ``progress``;
    setting ``cancel`` stops the run and raises HFCancelled."""
    # FastHenry2 may still hold the folder for a moment after a stop: never fail on cleanup
    with tempfile.TemporaryDirectory(prefix="loopviz_fh_", ignore_cleanup_errors=True) as tmp:
        work = keep_dir or tmp
        os.makedirs(work, exist_ok=True)
        inp = os.path.join(work, "loop.inp")
        with open(inp, "w", encoding="ascii", newline="\n") as f:
            f.write(model.to_inp())
        automation = is_automation_binary(exe)
        cmd = _command(exe, work)
        t0 = time.perf_counter()
        try:
            p = subprocess.Popen(cmd, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL)
        except OSError as e:
            raise LoopError(f"could not run FastHenry ({exe}): {e}") from None
        chunks: list[str] = []

        def read() -> None:  # chunks, not lines: GMRES iterations come without a newline
            assert p.stdout is not None
            while b := p.stdout.read1(4096):
                t = b.decode("ascii", errors="replace").replace("\r", "")
                chunks.append(t)
                if progress is not None:
                    progress.feed(t)

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        try:
            while True:
                try:
                    p.wait(0.25)
                    break
                except subprocess.TimeoutExpired:
                    pass
                if cancel is not None and cancel.is_set():
                    _stop(p, work, automation)
                    raise HFCancelled("FastHenry run cancelled")
                if time.perf_counter() - t0 > timeout_s:
                    _stop(p, work, automation)
                    raise LoopError(f"FastHenry did not finish within {timeout_s / 60:g} min: use a coarser HF mesh")
        finally:
            reader.join(5)
            if p.stdout is not None:
                p.stdout.close()
        dt = time.perf_counter() - t0
        log = "".join(chunks)
        zc = os.path.join(work, "Zc.mat")
        if not os.path.exists(zc):
            tail = "\n".join(log.strip().splitlines()[-8:])
            hint = (" FastHenry2 rejected the model or failed; export it with `loopviz hf-export` and open "
                    "it in FastHenry2 to see its messages." if automation else "")
            raise LoopError(f"FastHenry produced no Zc.mat (exit code {p.returncode}):{hint}\n{tail}")
        with open(zc, encoding="ascii", errors="replace") as f:
            f_hz, z = parse_zc(f.read())[-1]
        return RunOutput(z, f_hz, dt, log, read_segment_currents(work, model))


# ---------------------------------------------------------------------------------------------
# analysis


@dataclass
class HFResult:
    kind: str  # "loop" | "switching"
    freq_hz: float
    z: np.ndarray  # port impedance matrix, Ω
    ports: list[str]
    r_mohm: float  # loop (or hot loop) resistance at freq
    l_nh: float  # loop (or hot loop) inductance at freq, copper only
    r_dc_model_mohm: float  # same combination from the model's DC resistance (export check)
    port_l_nh: list[float]
    m_nh: float | None  # on/off mutual inductance (switching)
    cell_mm: float
    nhinc: int
    n_segments: int
    n_filaments: int
    seconds: float
    executable: str
    warnings: list[str]
    assumptions: list[dict]
    # HF current views (``loopviz.hf.views.views_to_json``): per-excitation heatmaps, arrows and
    # HF loop paths; None if FastHenry wrote no current files
    views: dict | None = None

    def to_json(self, views: bool = True) -> dict:
        d = {k: v for k, v in self.__dict__.items() if k not in ("z", "views")}
        d["z_ohm"] = [[[float(c.real), float(c.imag)] for c in row] for row in self.z]
        d["mode"] = f"fasthenry@{self.freq_hz:g}Hz"
        if views:
            d["views"] = self.views
        return d


def _combine(z: np.ndarray) -> complex:
    return complex(z[0, 0]) if z.shape[0] == 1 else complex(z[0, 0] + z[1, 1] - z[0, 1] - z[1, 0])


def analyze_hf(board: Board, loops: list[LoopDefinition], hs: HFSettings | None = None,
               settings: SolverSettings | None = None, keep_dir: str | None = None,
               on_progress: Callable[[dict], None] | None = None,
               cancel: threading.Event | None = None) -> HFResult:
    """Run FastHenry on one loop, or on [on, off] (hot loop = on − off).

    ``on_progress`` receives ``HFProgress.snapshot()`` dicts as the run moves through its
    steps; setting ``cancel`` stops FastHenry and raises HFCancelled."""
    hs = hs or HFSettings()
    exe = find_fasthenry(hs.executable)
    if not exe:
        raise LoopError("FastHenry not found: install it (FastFieldSolvers bundle on Windows, or build "
                        "fasthenry from source) and put it on PATH or set LOOPVIZ_FASTHENRY")
    progress = HFProgress([lp.name for lp in loops], on_progress)
    if on_progress:
        on_progress(progress.snapshot())
    model = build_model(board, loops, hs, settings)
    r_dc = model.dc_resistance()
    if cancel is not None and cancel.is_set():
        raise HFCancelled("FastHenry run cancelled")
    progress.model_built(model.n_filaments)
    run = run_model(model, exe, hs.timeout_s, keep_dir, progress, cancel)
    w = 2 * math.pi * run.freq_hz
    zl = _combine(run.z)
    rdc = r_dc[0, 0] if r_dc.shape[0] == 1 else r_dc[0, 0] + r_dc[1, 1] - r_dc[0, 1] - r_dc[1, 0]
    m = None
    if run.z.shape[0] == 2:
        m = float((run.z[0, 1] + run.z[1, 0]).imag / 2 / w * 1e9)
    warnings = list(model.warnings)
    if zl.real < 0 or zl.imag < 0:
        warnings.append("FastHenry returned a negative loop R or L: the model is probably too coarse")
    views = None
    try:
        from loopviz.hf.views import hf_views, views_to_json

        hv = hf_views(board, loops, model, run)
        if hv is not None:
            views = views_to_json(hv)
            warnings += hv.warnings
        else:
            warnings.append("FastHenry wrote no current files: no HF current view")
    except LoopError as e:  # the views are extra: never lose the impedance result over them
        warnings.append(f"no HF current view: {e}")
    return HFResult(
        kind="loop" if len(loops) == 1 else "switching",
        freq_hz=run.freq_hz, z=run.z, ports=[p[2] for p in model.ports],
        r_mohm=zl.real * 1e3, l_nh=zl.imag / w * 1e9, r_dc_model_mohm=float(rdc) * 1e3,
        port_l_nh=[float(run.z[i, i].imag / w * 1e9) for i in range(run.z.shape[0])], m_nh=m,
        cell_mm=model.cell_mm, nhinc=model.nhinc, n_segments=len(model.segments),
        n_filaments=model.n_filaments, seconds=run.seconds, executable=exe, warnings=warnings,
        assumptions=[{"name": n, "text": t} for n, t in ASSUMPTIONS]
        + [{"name": "HF settings", "text": f"f = {run.freq_hz:g} Hz, cell {model.cell_mm:g} mm, "
            f"{model.nhinc} filaments through the foil (skin depth "
            f"{skin_depth_mm(run.freq_hz, (settings or SolverSettings()).sigma_s_per_m) * 1e3:.1f} µm), "
            f"{len(model.segments)} segments"}],
        views=views,
    )
