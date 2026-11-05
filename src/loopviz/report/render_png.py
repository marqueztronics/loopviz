"""Headless PNG renders for ``loopviz analyze`` (matplotlib, Agg backend)."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from loopviz.loop.analysis import LoopAnalysis
from loopviz.model.board import Board
from loopviz.solver.dc import LoopSolution
from loopviz.solver.fields import layer_fields

INNER_COLORS = ["#c2c200", "#c261c2", "#55aa55", "#d08a3c"]


def _layer_color(name: str, index: int) -> str:
    if name == "F.Cu":
        return "#c83434"
    if name == "B.Cu":
        return "#4d7fc4"
    return INNER_COLORS[(index - 1) % len(INNER_COLORS)]


def _plt():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    return plt


def _view_box(a: LoopAnalysis, margin: float = 4.0) -> tuple[float, float, float, float]:
    xyz = a.path.xyz()
    x0, y0 = xyz[:, 0].min() - margin, xyz[:, 1].min() - margin
    x1, y1 = xyz[:, 0].max() + margin, xyz[:, 1].max() + margin
    return x0, y0, x1, y1


def render_layers(res: LoopSolution, a: LoopAnalysis, board: Board, out: Path, stem: str) -> list[Path]:
    """One image per copper layer that carries loop current: |J| heatmap (log), loop path, pads."""
    from matplotlib.colors import LogNorm

    plt = _plt()
    net, g = res.network, res.network.grid
    fields = layer_fields(net, res.solution)
    peak = max(float(np.nanmax(f.j)) if np.isfinite(f.j).any() else 0.0 for f in fields) or 1.0
    lo = peak * 1e-4
    ext = (g.x0, g.x0 + g.nx * g.h, g.y0 + g.ny * g.h, g.y0)
    x0, y0, x1, y1 = _view_box(a)
    xyz = a.path.xyz()
    closed = np.vstack([xyz, xyz[:1]])
    refs = {r for s in res.segments for r in s.refs} | {
        p.ref for node in res.node_terms for pads, _ in node for p in pads
    }
    paths: list[Path] = []
    for f in fields:
        cu = f.copper & ~f.terminal
        if not cu.any() or float(np.nanmax(np.where(cu, f.j, np.nan))) < 1e-9 * res.settings.current_a:
            continue
        fig, ax = plt.subplots(figsize=(8, 8 * (y1 - y0) / max(x1 - x0, 1e-6) + 0.8), dpi=130)
        ax.set_facecolor("#101418")
        j = np.where(cu, np.clip(np.nan_to_num(f.j), lo, None), np.nan)
        im = ax.imshow(j, extent=ext, norm=LogNorm(lo, peak), cmap="inferno", interpolation="nearest")
        ax.imshow(np.where(f.terminal, 1.0, np.nan), extent=ext, cmap="gray", vmin=0, vmax=1.4, alpha=0.85,
                  interpolation="nearest")
        ax.fill(closed[:, 0], closed[:, 1], color="#00ffd0", alpha=0.12, lw=0)
        ax.plot(closed[:, 0], closed[:, 1], color="black", lw=3.2)
        ax.plot(closed[:, 0], closed[:, 1], color="#00ffd0", lw=1.6)
        for p in board.pads():
            if p.ref in refs and p.layers and x0 < p.x < x1 and y0 < p.y < y1:
                ax.annotate(p.id, (p.x, p.y), color="white", fontsize=6, ha="center", va="center")
        ax.set_xlim(x0, x1)
        ax.set_ylim(y1, y0)
        ax.set_aspect("equal")
        ax.set_xlabel("x (mm)")
        ax.set_ylabel("y (mm)")
        ax.set_title(f"{res.loop.name}: |J| on {f.name}, {res.settings.current_a:g} A DC (estimate)")
        fig.colorbar(im, ax=ax, label="|J| (A/mm²)", shrink=0.8)
        p = out / f"{stem}_{f.name.replace('.', '_')}.png"
        fig.savefig(p, bbox_inches="tight")
        plt.close(fig)
        paths.append(p)
    return paths


def render_cross_section(res: LoopSolution, a: LoopAnalysis, board: Board, out: Path, stem: str) -> Path:
    plt = _plt()
    pts = a.path.points
    s = a.path.arc_length()
    xyz = a.path.xyz()
    total = s[-1] + float(np.linalg.norm(xyz[0] - xyz[-1]))
    fig, ax = plt.subplots(figsize=(11, 3.2), dpi=130)
    zs = a.path.layer_z
    band = (max(zs) - min(zs)) / 25 or 0.02
    for li, (name, z) in enumerate(zip(a.path.layer_names, zs, strict=True)):
        col = _layer_color(name, li)
        ax.axhspan(z - band, z + band, color=col, alpha=0.15, lw=0)
        sh = np.array([p.shares[li] for p in pts])
        edges = np.r_[0, (s[1:] + s[:-1]) / 2, s[-1]]
        for k in np.flatnonzero(sh > 0.01):
            ax.fill_between([edges[k], edges[k + 1]], z - band, z + band, color=col, alpha=min(1, 0.15 + 0.85 * sh[k]),
                            lw=0)
        ax.text(-0.01 * total, z, name, ha="right", va="center", fontsize=8)
    ax.plot(np.r_[s, total], np.r_[xyz[:, 2], xyz[0, 2]], color="black", lw=1.5)
    prev = None
    for si, p in zip(s, pts, strict=True):
        if p.seg != prev:
            prev = p.seg
            seg = res.segments[p.seg]
            ax.axvline(si, color="gray", ls=":", lw=0.8)
            label = seg.net if seg.kind == "copper" else "∥".join(seg.refs)
            ax.text(si, max(zs) + 3 * band, label, fontsize=7, rotation=0, va="bottom")
    ax.set_xlim(0, total)
    ax.set_ylim(min(zs) - 2 * band, max(zs) + 6 * band)
    ax.set_yticks([])
    ax.set_xlabel("distance along the loop path (mm)")
    ax.set_title("Cross-section: band brightness = share of the loop current in each layer; line = path height",
                 fontsize=9)
    p = out / f"{stem}_cross_section.png"
    fig.savefig(p, bbox_inches="tight")
    plt.close(fig)
    return p
