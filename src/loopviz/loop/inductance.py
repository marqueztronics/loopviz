"""Loop area and inductance of a closed 3-D path with a finite conductor size.

Inductance
----------
External (high-frequency limit) inductance of a closed thin conductor, by the *reduced-kernel*
Neumann integral

    L = μ0/4π ∮∮ dl·dl' / √(|r − r'|² + a²)

where ``a`` is the conductor's equivalent radius. For a round wire of radius a this reproduces
the classic results: a straight piece of length l gets the partial self inductance
μ0·l/2π·(ln(2l/a) − 1), a circle of radius b gets μ0·b·(ln(8b/a) − 2) and a rectangle gets
Grover's formula (all external, i.e. without the μ0/8π per length internal inductance that
vanishes at high frequency). Flat conductors of width w and thickness t use their geometric
mean distance radius a ≈ 0.2235·(w + t) (Grover / Rosa). Between pieces with different radii
the kernel uses a² = a_i·a_j.

Numerics: the path is cut into pieces about one radius long (coarser if that would exceed
``max_pieces``). The self term of each piece is integrated exactly; nearby pairs use 6×6
Gauss–Legendre quadrature and distant pairs the midpoint rule.

Area
----
* top view: the path projected onto the board plane, polygon lobes summed (a figure-eight
  counts both lobes, not their difference);
* vector area ½∮ r × dr: its z component is the signed top-view area, its in-plane part the
  "vertical" area that a loop closing through an inner layer encloses in the cross-section.
"""

from __future__ import annotations

import math

import numpy as np
from shapely.geometry import Polygon
from shapely.validation import make_valid

MU0_4PI = 1e-7  # H/m
GMD_FLAT = 0.2235  # a = 0.2235 (w + t) for a rectangular cross-section

_GX, _GW = np.polynomial.legendre.leggauss(6)
_GX = (_GX + 1) / 2  # on [0, 1]
_GW = _GW / 2


def equivalent_radius(w: np.ndarray | float, t: np.ndarray | float) -> np.ndarray:
    return GMD_FLAT * (np.asarray(w, float) + np.asarray(t, float))


def _pieces(pts: np.ndarray, radius: np.ndarray, max_pieces: int):
    """Split the closed polyline into pieces of about one radius. Returns start, vector,
    radius and the index of the polyline edge each piece came from."""
    p0 = pts
    p1 = np.roll(pts, -1, axis=0)
    edge_len = np.linalg.norm(p1 - p0, axis=1)
    a_edge = (radius + np.roll(radius, -1)) / 2
    total = edge_len.sum()
    spacing = np.maximum(a_edge, total / max_pieces)
    counts = np.maximum(np.ceil(edge_len / spacing).astype(int), 1)
    counts[edge_len == 0] = 0
    starts, vecs, rads, owner = [], [], [], []
    for e in np.flatnonzero(counts):
        k = counts[e]
        f = np.arange(k)[:, None] / k
        d = (p1[e] - p0[e]) / k
        starts.append(p0[e] + f * (p1[e] - p0[e]))
        vecs.append(np.repeat(d[None], k, axis=0))
        rads.append(np.full(k, a_edge[e]))
        owner.append(np.full(k, e))
    return np.concatenate(starts), np.concatenate(vecs), np.concatenate(rads), np.concatenate(owner)


def _self_piece(length: np.ndarray, a: np.ndarray) -> np.ndarray:
    """∫∫ ds ds' / √((s − s')² + a²) over one straight piece (exact)."""
    return 2 * (length * np.arcsinh(length / a) - np.sqrt(length**2 + a**2) + a)


def loop_inductance(points_mm: np.ndarray, radius_mm: np.ndarray, max_pieces: int = 3000):
    """External inductance (H) of the closed path, and each polyline edge's share of it
    (partial-inductance attribution: edge k gets Σ over its pieces i and all pieces j of M_ij,
    so the shares add up to the total)."""
    total, per_edge = current_inductance([(points_mm, radius_mm, 1.0)], max_pieces)
    return total, per_edge[0]


def current_inductance(paths: list[tuple[np.ndarray, np.ndarray, float]], max_pieces: int = 4000):
    """Inductance (H) of a current distribution made of several closed paths, each carrying
    ``weight`` × the reference current:  L = Σ_ij w_i w_j M_ij  over all pieces of all paths.

    With paths (on, +1) and (off, −1) this is L_on + L_off − 2·M(on, off): the inductance of the
    hot loop current I_on − I_off. Pieces where both paths coincide (shared inductor, output
    capacitor, common return) cancel, because they use the same integration rules.
    Returns the total and, per path, each edge's attributed share."""
    budget = max_pieces / max(sum(len(p[0]) > 0 for p in paths), 1)
    S, D, A, W, own_path, own_edge = [], [], [], [], [], []
    for k, (pts_mm, rad_mm, weight) in enumerate(paths):
        pts = np.asarray(pts_mm, float) * 1e-3
        rad = np.maximum(np.asarray(rad_mm, float) * 1e-3, 1e-7)
        s_, d_, a_, o_ = _pieces(pts, rad, int(budget))
        S.append(s_)
        D.append(d_)
        A.append(a_)
        W.append(np.full(len(s_), float(weight)))
        own_path.append(np.full(len(s_), k))
        own_edge.append(o_)
    s, d, a, w = np.concatenate(S), np.concatenate(D), np.concatenate(A), np.concatenate(W)
    n = len(s)
    mid = s + d / 2
    length = np.linalg.norm(d, axis=1)
    contrib = np.zeros(n)
    chunk = max(1, 2_000_000 // max(n, 1))
    for i0 in range(0, n, chunk):
        i1 = min(n, i0 + chunk)
        R2 = ((mid[i0:i1, None, :] - mid[None, :, :]) ** 2).sum(-1)
        aa = a[i0:i1, None] * a[None, :]
        dot = d[i0:i1] @ d.T
        M = dot / np.sqrt(R2 + aa)
        # near pairs: quadrature over both pieces
        # 3.5, not an integer: regularly spaced pieces must not sit exactly on the threshold, or
        # round-off would flip pairs between the two rules when the loop is moved or rotated
        reach = 3.5 * np.maximum(length[i0:i1, None], length[None, :])
        near = R2 < reach**2
        rows = np.arange(i0, i1)
        near[rows - i0, rows] = False
        ii, jj = np.nonzero(near)
        if len(ii):
            gi = ii + i0
            pa = s[gi][:, None, :] + _GX[None, :, None] * d[gi][:, None, :]  # (m, 6, 3)
            pb = s[jj][:, None, :] + _GX[None, :, None] * d[jj][:, None, :]
            r2 = ((pa[:, :, None, :] - pb[:, None, :, :]) ** 2).sum(-1)  # (m, 6, 6)
            k = (_GW[None, :, None] * _GW[None, None, :] / np.sqrt(r2 + aa[ii, jj][:, None, None])).sum((1, 2))
            M[ii, jj] = dot[ii, jj] * k
        M[rows - i0, rows] = _self_piece(length[i0:i1], a[i0:i1])
        contrib[i0:i1] = w[i0:i1] * (M @ w)
    contrib *= MU0_4PI
    op, oe = np.concatenate(own_path), np.concatenate(own_edge)
    per_path = [np.bincount(oe[op == k], contrib[op == k], len(paths[k][0])) for k in range(len(paths))]
    return float(contrib.sum()), per_path


def vector_area(points_mm: np.ndarray) -> np.ndarray:
    """½ ∮ r × dr of the closed polyline, mm²."""
    p = np.asarray(points_mm, float)
    p = p - p.mean(axis=0)
    return 0.5 * np.cross(p, np.roll(p, -1, axis=0)).sum(axis=0)


def top_view_area(points_mm: np.ndarray) -> float:
    """Area enclosed by the top-view projection, lobes of a self-crossing path summed (mm²)."""
    xy = np.asarray(points_mm, float)[:, :2]
    if len(xy) < 3:
        return 0.0
    g = make_valid(Polygon(xy))
    return float(sum(x.area for x in getattr(g, "geoms", [g]) if x.geom_type in ("Polygon", "MultiPolygon")))


def circle_inductance(b_mm: float, a_mm: float) -> float:
    """Reference: external inductance of a circular wire loop (H)."""
    return 4 * math.pi * MU0_4PI * b_mm * 1e-3 * (math.log(8 * b_mm / a_mm) - 2)


def rectangle_inductance(x_mm: float, y_mm: float, a_mm: float) -> float:
    """Reference (Grover): external inductance of a rectangular wire loop (H)."""
    x, y, a = x_mm * 1e-3, y_mm * 1e-3, a_mm * 1e-3
    d = math.hypot(x, y)
    return 4 * MU0_4PI * (x * math.log(2 * x / a) + y * math.log(2 * y / a) - 2 * (x + y) + 2 * d
                          - x * math.asinh(x / y) - y * math.asinh(y / x))
