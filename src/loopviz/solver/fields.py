"""Current-density fields per layer from a network solution.

For each cell, the sheet current density K (A per mm of width) is the average of the
currents through its two x faces (and two y faces) divided by the face width h.
Volume current density J = K / t (A/mm²) with t the layer's copper thickness.
Cells absorbed into a pad/via super node have no internal field: they are NaN.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from loopviz.solver.dc import NetworkSolution
from loopviz.solver.network import Network


@dataclass
class LayerField:
    name: str
    kx: np.ndarray  # A/mm, +x
    ky: np.ndarray  # A/mm, +y (board frame, y down)
    j: np.ndarray  # |J| in A/mm², NaN on pads/vias, 0 where no copper
    copper: np.ndarray  # bool, cell has involved copper
    terminal: np.ndarray  # bool, cell belongs to a pad/via super node


def layer_fields(net: Network, sol: NetworkSolution) -> list[LayerField]:
    h = net.grid.h
    out = []
    for L in net.layers:
        ix = np.where(L.link_x >= 0, sol.link_current[np.maximum(L.link_x, 0)], 0.0)
        iy = np.where(L.link_y >= 0, sol.link_current[np.maximum(L.link_y, 0)], 0.0)
        ny, nx = L.node.shape
        kx = np.zeros((ny, nx))
        ky = np.zeros((ny, nx))
        kx[:, :-1] += ix
        kx[:, 1:] += ix
        ky[:-1, :] += iy
        ky[1:, :] += iy
        kx /= 2 * h
        ky /= 2 * h
        copper = L.node >= 0
        floating = copper & ~np.isfinite(sol.v[np.maximum(L.node, 0)])
        j = np.hypot(kx, ky) / L.thickness_mm
        j[~copper | floating] = 0.0
        j[L.is_super] = np.nan
        out.append(LayerField(L.name, kx, ky, j, copper, L.is_super.copy()))
    return out


def line_current(f: LayerField, net: Network, x: float, y_from: float, y_to: float) -> float:
    """Total x-directed current crossing the vertical line x between y_from and y_to (A).

    Rows are selected by cell centre in [y_from, y_to), so adjacent ranges never count a row twice."""
    g = net.grid
    c = int(np.floor((x - g.x0) / g.h))
    r0 = int(np.ceil((y_from - g.y0) / g.h - 0.5))
    r1 = int(np.ceil((y_to - g.y0) / g.h - 0.5))
    return float(f.kx[max(r0, 0):min(r1, g.ny), c].sum() * g.h)
