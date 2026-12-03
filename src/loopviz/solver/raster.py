"""Polygon rasterization onto the solver grid.

Fill fractions are computed by exact pixel-centre sampling of ``supersample²`` points
per cell with an even-odd scanline fill, fully vectorized with numpy:
for every polygon edge we compute where it crosses each sub-sample row centre, toggle a
parity bit at the first sub-sample centre to the right of the crossing, and a cumulative
XOR along each row gives inside/outside. Even-odd handles holes (and islands inside holes)
without special cases, and there is no rasterizer-specific edge bias.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from shapely.geometry import MultiPolygon, Polygon
from shapely.geometry.base import BaseGeometry


@dataclass(frozen=True)
class Grid:
    x0: float  # mm, left edge of column 0
    y0: float  # mm, top edge of row 0 (y grows downwards, like the board)
    h: float  # cell size, mm
    nx: int
    ny: int

    @classmethod
    def covering(cls, bounds: tuple[float, float, float, float], h: float, pad_cells: int = 2) -> Grid:
        """Grid centred on ``bounds`` (so symmetric geometry gets a symmetric grid)."""
        x0, y0, x1, y1 = bounds
        nx = int(math.ceil((x1 - x0) / h)) + 2 * pad_cells
        ny = int(math.ceil((y1 - y0) / h)) + 2 * pad_cells
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        return cls(cx - nx * h / 2, cy - ny * h / 2, h, nx, ny)

    def cell_centers(self) -> tuple[np.ndarray, np.ndarray]:
        xs = self.x0 + (np.arange(self.nx) + 0.5) * self.h
        ys = self.y0 + (np.arange(self.ny) + 0.5) * self.h
        return xs, ys

    def cell_of(self, x: float, y: float) -> tuple[int, int]:
        return int(math.floor((y - self.y0) / self.h)), int(math.floor((x - self.x0) / self.h))

    def window(self, bounds: tuple[float, float, float, float]) -> tuple[Grid, slice, slice] | None:
        """Cell-aligned sub-grid covering ``bounds`` (clipped to this grid), with the row/column
        slices that place it in the full grid. None if it does not overlap."""
        x0, y0, x1, y1 = bounds
        c0 = max(int(math.floor((x0 - self.x0) / self.h)), 0)
        r0 = max(int(math.floor((y0 - self.y0) / self.h)), 0)
        c1 = min(int(math.ceil((x1 - self.x0) / self.h)), self.nx)
        r1 = min(int(math.ceil((y1 - self.y0) / self.h)), self.ny)
        if c1 <= c0 or r1 <= r0:
            return None
        sub = Grid(self.x0 + c0 * self.h, self.y0 + r0 * self.h, self.h, c1 - c0, r1 - r0)
        return sub, slice(r0, r1), slice(c0, c1)


def _rings(g: BaseGeometry) -> list[np.ndarray]:
    if isinstance(g, Polygon):
        polys = [g]
    elif isinstance(g, MultiPolygon):
        polys = list(g.geoms)
    else:
        polys = [p for p in getattr(g, "geoms", []) if isinstance(p, (Polygon, MultiPolygon))]
        out: list[np.ndarray] = []
        for p in polys:
            out += _rings(p)
        return out
    out = []
    for p in polys:
        if p.is_empty:
            continue
        out.append(np.asarray(p.exterior.coords))
        out += [np.asarray(i.coords) for i in p.interiors]
    return out


def coverage(geom: BaseGeometry, grid: Grid, supersample: int = 4) -> np.ndarray:
    """Fraction (0..1, float32, shape ny×nx) of each cell covered by ``geom``."""
    s = supersample
    H, W = grid.ny * s, grid.nx * s
    if geom is None or geom.is_empty:
        return np.zeros((grid.ny, grid.nx), np.float32)
    rings = _rings(geom)
    if not rings:
        return np.zeros((grid.ny, grid.nx), np.float32)
    # all edges in sub-sample pixel units
    p0 = np.concatenate([r[:-1] for r in rings])
    p1 = np.concatenate([r[1:] for r in rings])
    sc = s / grid.h
    x0 = (p0[:, 0] - grid.x0) * sc
    y0 = (p0[:, 1] - grid.y0) * sc
    x1 = (p1[:, 0] - grid.x0) * sc
    y1 = (p1[:, 1] - grid.y0) * sc
    nz = y0 != y1
    x0, y0, x1, y1 = x0[nz], y0[nz], x1[nz], y1[nz]
    ymin = np.minimum(y0, y1)
    ymax = np.maximum(y0, y1)
    # rows whose centre r + 0.5 lies in [ymin, ymax)  (half-open: vertices counted once).
    # np.intp, not int64: np.repeat needs native index counts (32-bit in WebAssembly)
    r_start = np.clip(np.ceil(ymin - 0.5), 0, H).astype(np.intp)
    r_end = np.clip(np.ceil(ymax - 0.5), 0, H).astype(np.intp)
    counts = r_end - r_start
    keep = counts > 0
    if not keep.any():
        return np.zeros((grid.ny, grid.nx), np.float32)
    x0, y0, x1, y1, r_start, counts = x0[keep], y0[keep], x1[keep], y1[keep], r_start[keep], counts[keep]
    edge = np.repeat(np.arange(len(counts)), counts)
    offs = np.arange(counts.sum()) - np.repeat(np.cumsum(counts) - counts, counts)
    rows = r_start[edge] + offs
    yc = rows + 0.5
    t = (yc - y0[edge]) / (y1[edge] - y0[edge])
    xi = x0[edge] + t * (x1[edge] - x0[edge])
    cols = np.clip(np.ceil(xi - 0.5), 0, W).astype(np.int64)  # first sample centre right of crossing
    toggles = np.zeros((H, W + 1), np.uint8)
    np.add.at(toggles, (rows, cols), 1)
    inside = (np.cumsum(toggles, axis=1, dtype=np.uint8) & 1)[:, :W]
    frac = inside.reshape(grid.ny, s, grid.nx, s).sum(axis=(1, 3), dtype=np.int32)
    return (frac / float(s * s)).astype(np.float32)
