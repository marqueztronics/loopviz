"""HF current views: FastHenry's current distribution on the board, and the HF loop path.

FastHenry (run with ``-d grids``) reports the current in every filament for 1 V on each port
with the other ports shorted, i.e. one admittance column per port. ``read_segment_currents``
sums each segment's filaments; every segment stands for one link of the DC network the HF model
was built from, so the HF current lands on the same cell faces and via barrels as the DC
current and the DC heatmap, arrow and via code draws it unchanged.

Excitations (port currents, then the segment currents by superposition):

* one loop: I_port = [I];
* on-state: [I, 0] — the off-state's port open, as its switch is;
* off-state: [0, I];
* hot loop: [I, −I], i.e. on − off (the switched current).

V = Z·I_port gives the port voltages and the segment currents are Σ_k V_k·column_k. The current
drawn is the part in phase with the port current (FastHenry's currents are phasors; the
quadrature part is the small resistive/inductive phase lag between paths and is reported).

HF loop path: the DC path is the centroid of the current crossing each equipotential of the DC
potential. FastHenry gives no node potentials, but the DC potential on the same mesh is the
natural cut anyway: a potential fitted to the HF currents by least squares (min Σ g·(Δv − I/g)²)
solves the same Laplace problem with the same sources — both currents obey KCL with the same
terminal injections — so it *is* the DC potential. Each equipotential is cut exactly (the links
straddling it; ``loop_path(cuts=True)``): every cut carries the whole loop current, and the
centroid of where the HF current crosses it is the HF path. Its area and its inductance
estimate use the same code as DC.
"""

from __future__ import annotations

import dataclasses

import numpy as np

from loopviz.hf.fasthenry import FHModel, RunOutput
from loopviz.loop.analysis import LoopAnalysis, analyze
from loopviz.loop.inductance import vector_area
from loopviz.model.board import Board
from loopviz.model.loop import LoopDefinition
from loopviz.solver.dc import BranchResult, LoopSolution, NetworkSolution, SolveStats, copper_outflow, solve_loops_on

ASSUMPTION = {
    "name": "HF current",
    "text": "FastHenry's filament currents at the analysis frequency, summed per segment and drawn on the HF "
            "mesh's cells; the part in phase with the loop current is shown. HF path: centroid of the HF current "
            "crossing the equipotentials of the DC potential on the same mesh (each still carries the whole "
            "loop current). Mesh cells are coarser than the DC view's.",
}


@dataclasses.dataclass
class HFView:
    key: str  # "loop" | "on" | "off" | "hot"
    res: LoopSolution | None  # None for the hot view (a difference of two loops, like DC)
    solution: NetworkSolution
    analysis: LoopAnalysis | None
    r_mohm: float  # FastHenry resistance for this excitation
    l_nh: float  # FastHenry inductance for this excitation
    quadrature: float  # |out-of-phase| / |in-phase| current, network-wide (rms over links)


@dataclasses.dataclass
class HFViews:
    kind: str  # "loop" | "switching"
    views: dict[str, HFView]
    current_a: float
    area_hot_top_mm2: float | None = None
    area_hot_vertical_mm2: float | None = None
    warnings: list[str] = dataclasses.field(default_factory=list)


def _excitations(n_ports: int) -> dict[str, np.ndarray]:
    if n_ports == 1:
        return {"loop": np.array([1.0])}
    return {"on": np.array([1.0, 0.0]), "off": np.array([0.0, 1.0]), "hot": np.array([1.0, -1.0])}


def link_currents(model: FHModel, run: RunOutput, port_i: np.ndarray) -> np.ndarray:
    """Complex current on every link of ``model.network`` for port currents ``port_i`` (A)."""
    assert run.seg_currents is not None and model.network is not None
    v = run.z @ port_i
    seg = v @ run.seg_currents
    out = np.zeros(len(model.network.g), complex)
    links = np.array([s.link for s in model.segments])
    ok = links >= 0
    np.add.at(out, links[ok], seg[ok])
    return out


def _with_hf_current(res: LoopSolution, cur: np.ndarray, terms, stats: SolveStats) -> LoopSolution:
    """The DC solution on the HF mesh with its link currents replaced by the HF ones: the
    potential (the cuts) stays DC; terminal and branch currents are recomputed from the HF field."""
    net = res.network
    out = copper_outflow(net, cur)
    T = net.terminals
    flat = iter(terms)
    node_terms = [[(t.pads, float(out[T[t.key]])) for t in (next(flat) for _ in node.branches)]
                  for node in res.loop.nodes]
    n = len(res.loop.nodes)
    segs = []
    for s in res.segments:
        s2 = dataclasses.replace(s, r_mohm=None, branches=[])
        if s.kind == "component":
            j = (s.index + 1) % n
            I = res.settings.current_a
            s2.branches = [BranchResult(ref, c, c / I) for ref, (_, c) in zip(s.refs, node_terms[j], strict=True)]
        segs.append(s2)
    sol = NetworkSolution(res.solution.v, cur, stats)
    return dataclasses.replace(res, solution=sol, segments=segs, node_terms=node_terms, warnings=[])


def hf_views(board: Board, loops: list[LoopDefinition], model: FHModel, run: RunOutput) -> HFViews | None:
    """HF current fields (and paths) for each excitation; None if FastHenry wrote no currents."""
    if run.seg_currents is None or model.network is None or model.setup is None or model.settings is None:
        return None
    s = model.settings
    I = s.current_a
    dc = solve_loops_on(board, loops, s, model.setup, model.network)
    w = 2 * np.pi * run.freq_hz
    views: dict[str, HFView] = {}
    for k, (key, ex) in enumerate(_excitations(len(loops)).items()):
        c = link_currents(model, run, ex * I)
        re, im = c.real.copy(), c.imag
        quad = float(np.linalg.norm(im) / np.linalg.norm(re)) if np.linalg.norm(re) > 0 else 0.0
        z = complex(ex @ run.z @ ex)  # impedance seen by this excitation
        st = SolveStats("fasthenry", len(model.segments), run.seconds, 0.0)
        if key == "hot":
            views[key] = HFView(key, None, NetworkSolution(dc[0].solution.v - dc[1].solution.v, re, st), None,
                                z.real * 1e3, z.imag / w * 1e9, quad)
            continue
        res = _with_hf_current(dc[k], re, model.setup.terms_per[k], st)
        a = analyze(res, board, cuts=True)
        views[key] = HFView(key, res, res.solution, a, z.real * 1e3, z.imag / w * 1e9, quad)
    out = HFViews("loop" if len(loops) == 1 else "switching", views, I)
    if "hot" in views:
        va = vector_area(views["on"].analysis.path.xyz()) - vector_area(views["off"].analysis.path.xyz())
        out.area_hot_top_mm2 = abs(float(va[2]))
        out.area_hot_vertical_mm2 = float(np.hypot(va[0], va[1]))
    q = max(v.quadrature for v in views.values())
    if q > 0.2:
        out.warnings.append(f"the HF current is up to {q:.0%} out of phase with the loop current somewhere "
                            "(resistance comparable to reactance): the in-phase part is drawn")
    return out


def views_to_json(hv: HFViews) -> dict:
    """SolveResult-shaped JSON per view (same heatmap/arrow/path format as DC), sharing one colour scale."""
    from loopviz.server.results import field_to_json, peak_j, solution_to_json, vias_json

    first = next(v.res for v in hv.views.values() if v.res is not None)
    net = first.network
    jmax = max(peak_j(net, v.solution) for v in hv.views.values())
    out: dict[str, dict] = {}
    for key, v in hv.views.items():
        loss = hv.current_a**2 * v.r_mohm
        if v.res is not None:
            d = solution_to_json(v.res, v.analysis, jmax)
        else:
            on = out["on"]
            d = {**{k: on[k] for k in ("settings", "stats")},
                 "loop": {"name": "hot (on − off)", "pads": "", "components": {}}, "geometry": None,
                 "segments": [], "current_a": hv.current_a, "vias": vias_json(net, v.solution, hv.current_a),
                 **field_to_json(net, v.solution, hv.current_a, jmax)}
        d.update({"mode": "hf", "total_copper_r_mohm": v.r_mohm, "copper_loss_mw": loss, "l_hf_nh": v.l_nh,
                  "assumptions": [ASSUMPTION] + (v.analysis.assumptions if v.analysis else []),
                  "warnings": (v.analysis.path.warnings if v.analysis else [])})
        d["stats"] = {**d["stats"], "method": "fasthenry"}
        out[key] = d
    res: dict = {"views": out, "warnings": hv.warnings}
    if hv.area_hot_top_mm2 is not None:
        res["area_hot_top_mm2"] = hv.area_hot_top_mm2
        res["area_hot_vertical_mm2"] = hv.area_hot_vertical_mm2
    return res
