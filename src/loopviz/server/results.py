"""LoopSolution -> JSON for the browser (summary + compact per-layer heatmaps + arrows).

Heatmaps are 8-bit grayscale PNGs (base64), one per layer, on the solver grid:
    0      no loop copper
    1      pad / via region (equipotential, no internal field)
    2..255 log10(|J|) linearly mapped onto [log10(j_lo), log10(j_hi)], shared by all layers
so colours are comparable between layers. 254 log steps over 4 decades ≈ 3.7 % per step,
plenty for a heatmap; exact numbers are in the summary tables.
"""

from __future__ import annotations

import base64
import io

import numpy as np
from PIL import Image

from loopviz.loop.analysis import LoopAnalysis
from loopviz.loop.switching import SwitchingAnalysis
from loopviz.solver.dc import LoopSolution, NetworkSolution
from loopviz.solver.fields import LayerField, layer_fields
from loopviz.solver.network import Network

DECADES = 4.0


def _png(a: np.ndarray) -> str:
    buf = io.BytesIO()
    Image.fromarray(a, mode="L").save(buf, format="PNG", optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _arrows(f: LayerField, x0: float, y0: float, h: float, block: int) -> list[float]:
    """Block-averaged current direction: flat [x, y, ux, uy, |J|, ...]."""
    ny, nx = f.j.shape
    by, bx = ny // block, nx // block
    if by == 0 or bx == 0:
        return []
    sl = (slice(0, by * block), slice(0, bx * block))
    cu = (f.copper & ~f.terminal)[sl].reshape(by, block, bx, block)
    kx = f.kx[sl].reshape(by, block, bx, block)
    ky = f.ky[sl].reshape(by, block, bx, block)
    n = cu.sum(axis=(1, 3))
    with np.errstate(invalid="ignore", divide="ignore"):
        mx = (kx * cu).sum(axis=(1, 3)) / n
        my = (ky * cu).sum(axis=(1, 3)) / n
    mag = np.hypot(mx, my)
    ok = (n >= 0.3 * block * block) & (mag > 0)
    out: list[float] = []
    rr, cc = np.nonzero(ok)
    for r, c in zip(rr.tolist(), cc.tolist(), strict=True):
        m = float(mag[r, c])
        out += [
            round(x0 + (c + 0.5) * block * h, 4),
            round(y0 + (r + 0.5) * block * h, 4),
            round(float(mx[r, c]) / m, 4),
            round(float(my[r, c]) / m, 4),
            m,  # A/mm, converted below
        ]
    return out


def analysis_to_json(a: LoopAnalysis) -> dict:
    s = a.path.arc_length()
    return {
        "length_mm": a.length_mm,
        "area_top_mm2": a.area_top_mm2,
        "area_vertical_mm2": a.area_vertical_mm2,
        "area_vector_mm2": a.area_vector_mm2,
        "l_geom_nh": a.l_geom_nh,
        "l_pkg_nh": a.l_pkg_nh,
        "l_total_nh": a.l_total_nh,
        "segments": [{"index": g.index, "length_mm": g.length_mm, "l_nh": g.l_nh, "l_pkg_nh": g.l_pkg_nh}
                     for g in a.segments],
        "layers": [{"name": n, "z_mm": z} for n, z in zip(a.path.layer_names, a.path.layer_z, strict=True)],
        # closed path; per point: arc length, position, effective width, segment, per-layer current share
        "path": [
            {"s": round(float(si), 4), "x": round(p.x, 4), "y": round(p.y, 4), "z": round(p.z, 4),
             "w": round(p.w, 4), "seg": p.seg, "shares": [round(v, 4) for v in p.shares]}
            for si, p in zip(s, a.path.points, strict=True)
        ],
        "warnings": a.path.warnings,
    }


def peak_j(net: Network, sol: NetworkSolution) -> float:
    return max((float(np.nanmax(f.j)) if np.isfinite(f.j).any() else 0.0) for f in layer_fields(net, sol)) or 1.0


def field_to_json(net: Network, sol: NetworkSolution, I: float, jmax: float | None = None) -> dict:
    """Per-layer heatmaps (8-bit PNG codes), arrows, colour scale and grid for one current field.
    ``jmax`` fixes the top of the colour scale, so several fields can share one scale."""
    g = net.grid
    fields = layer_fields(net, sol)
    jmax = jmax or max((float(np.nanmax(f.j)) if np.isfinite(f.j).any() else 0.0) for f in fields) or 1.0
    lo, hi = np.log10(jmax) - DECADES, np.log10(jmax)
    block = max(2, int(round(max(g.nx, g.ny) / 70)))
    layers = []
    for f, L in zip(fields, net.layers, strict=True):
        q = np.zeros(f.j.shape, np.uint8)
        cu = f.copper & ~f.terminal
        with np.errstate(divide="ignore"):
            lj = np.log10(np.where(cu, np.nan_to_num(f.j), 0.0))
        v = np.clip((lj - lo) / (hi - lo), 0, 1)
        q[cu] = (2 + np.round(v[cu] * 253)).astype(np.uint8)
        q[f.terminal] = 1
        arrows = _arrows(f, g.x0, g.y0, g.h, block)
        for k in range(4, len(arrows), 5):
            arrows[k] = round(arrows[k] / L.thickness_mm, 6)  # A/mm -> A/mm²
        jm = float(np.nanmax(np.where(cu, f.j, np.nan))) if cu.any() else 0.0
        layers.append(
            {
                "name": f.name,
                "png": _png(q) if f.copper.any() else None,
                "max_j_a_mm2": jm,
                "has_current": bool(jm > 1e-9 * I),
                "arrows": arrows,
            }
        )

    return {
        "grid": {"x0": g.x0, "y0": g.y0, "h": g.h, "nx": g.nx, "ny": g.ny},
        "scale": {"j_lo": 10**lo, "j_hi": 10**hi, "decades": DECADES, "unit": "A/mm²"},
        "layers": layers,
    }


def vias_json(net: Network, sol: NetworkSolution, I: float) -> list[dict]:
    out = []
    for v in net.vias:
        if not v.barrel_links:
            continue
        c = float(np.abs(sol.link_current[v.barrel_links]).max())
        if c > 1e-6 * I:
            out.append({"label": v.label, "kind": v.kind, "x": v.x, "y": v.y, "net": v.net, "current_a": c,
                        "share": c / I})
    return sorted(out, key=lambda d: -d["current_a"])


def solution_to_json(res: LoopSolution, analysis: LoopAnalysis | None = None, jmax: float | None = None) -> dict:
    net, sol, I = res.network, res.solution, res.settings.current_a
    g = net.grid
    fld = field_to_json(net, sol, I, jmax)
    segs = []
    for s in res.segments:
        segs.append(
            {
                "index": s.index,
                "kind": s.kind,
                "net": s.net,
                "refs": list(s.refs),
                "label": s.label,
                "r_mohm": s.r_mohm,
                "is_source": s.is_source,
                "branches": [{"ref": b.ref, "current_a": b.current_a, "share": b.share} for b in s.branches],
            }
        )
    st = sol.stats
    return {
        "mode": "dc",
        "loop": res.loop.to_json(),
        "settings": res.settings.to_json(),
        "assumptions": res.assumptions + (analysis.assumptions if analysis else []),
        "warnings": res.warnings + (analysis.path.warnings if analysis else []),
        "geometry": analysis_to_json(analysis) if analysis else None,
        "stats": {
            "method": st.method,
            "unknowns": st.unknowns,
            "seconds": round(st.seconds, 3),
            "residual": st.residual,
            "cell_mm": g.h,
        },
        "current_a": I,
        "total_copper_r_mohm": res.total_copper_r_mohm,
        "copper_loss_mw": I**2 * res.total_copper_r_mohm,
        "segments": segs,
        "vias": vias_json(net, sol, I),
        **fld,
    }


SWITCHING_ASSUMPTION = {
    "name": "Hot loop",
    "text": "hot-loop current = on-state − off-state current, cell by cell on one shared network (exact by "
            "linearity of the DC model). Its inductance is L_on + L_off − 2·M(on, off) of the two current "
            "paths. Both loops must follow the current direction so the inductor/output-capacitor part cancels.",
}


def switching_to_json(sw: SwitchingAnalysis) -> dict:
    I = sw.on.settings.current_a
    net = sw.on.network
    jmax = max(peak_j(net, sw.on.solution), peak_j(net, sw.off.solution), peak_j(net, sw.hot))
    on = solution_to_json(sw.on, sw.on_a, jmax)
    off = solution_to_json(sw.off, sw.off_a, jmax)
    st = sw.hot.stats
    hot = {
        "mode": "dc",
        "loop": {"name": "hot (on − off)", "pads": "", "components": {}},
        "geometry": None,
        "settings": on["settings"],
        "assumptions": [],
        "warnings": [],
        "stats": {"method": st.method, "unknowns": st.unknowns, "seconds": round(st.seconds, 3),
                  "residual": st.residual, "cell_mm": net.grid.h},
        "current_a": I,
        "total_copper_r_mohm": 0.0,
        "copper_loss_mw": 0.0,
        "segments": [],
        "vias": vias_json(net, sw.hot, I),
        **field_to_json(net, sw.hot, I, jmax),
    }
    return {
        "kind": "switching",
        "on": on,
        "off": off,
        "hot": hot,
        "summary": {
            "l_hot_nh": sw.l_hot_nh,
            "l_hot_geom_nh": sw.l_hot_geom_nh,
            "l_hot_pkg_nh": sw.l_hot_pkg_nh,
            "l_on_nh": sw.on_a.l_total_nh,
            "l_off_nh": sw.off_a.l_total_nh,
            "m_on_off_nh": sw.m_on_off_nh,
            "area_hot_top_mm2": sw.area_hot_top_mm2,
            "area_hot_vertical_mm2": sw.area_hot_vertical_mm2,
            "r_on_mohm": sw.on.total_copper_r_mohm,
            "r_off_mohm": sw.off.total_copper_r_mohm,
            "hot_components": sw.hot_components,
            "shared_components": sw.shared_components,
        },
        "assumptions": on["assumptions"] + [SWITCHING_ASSUMPTION],
        "warnings": sorted(set(on["warnings"] + off["warnings"] + sw.warnings)),
    }
