"""Board -> compact JSON for the browser.

Polygons are sent as lists of rings, each ring a flat [x0, y0, x1, y1, ...] list rounded
to 1 µm; the frontend fills them with the even-odd rule so holes just work. Tracks and
arcs are sent as centre polylines + width (cheaper than their outline polygons).
"""

from __future__ import annotations

from shapely.geometry import MultiPolygon, Polygon
from shapely.geometry.base import BaseGeometry

from loopviz.geometry import shapes
from loopviz.model.board import Board

PREC = 4


def _ring(coords) -> list[float]:
    out: list[float] = []
    for x, y in list(coords)[:-1]:
        out.append(round(x, PREC))
        out.append(round(y, PREC))
    return out


def rings(g: BaseGeometry) -> list[list[float]]:
    polys: list[Polygon]
    if isinstance(g, Polygon):
        polys = [g]
    elif isinstance(g, MultiPolygon):
        polys = list(g.geoms)
    else:
        polys = [p for p in getattr(g, "geoms", []) if isinstance(p, Polygon)]
    out = []
    for p in polys:
        if p.is_empty:
            continue
        out.append(_ring(p.exterior.coords))
        out.extend(_ring(i.coords) for i in p.interiors)
    return out


def board_to_json(board: Board, board_id: str) -> dict:
    layers = board.copper_layers
    if board.edge is not None:
        bounds = board.edge.bounds
    else:
        xs, ys = [], []
        for fp in board.footprints:
            for p in fp.pads:
                b = p.geom.bounds
                xs += [b[0], b[2]]
                ys += [b[1], b[3]]
        for z in board.zones:
            for g in z.fills.values():
                b = g.bounds
                xs += [b[0], b[2]]
                ys += [b[1], b[3]]
        bounds = (min(xs), min(ys), max(xs), max(ys)) if xs else (0, 0, 100, 100)

    copper: dict[str, dict[str, list]] = {name: {"zones": [], "tracks": [], "pads": []} for name in layers}
    for z in board.zones:
        for lay, g in z.fills.items():
            if lay in copper:
                copper[lay]["zones"].append({"net": z.net, "rings": rings(g)})
    for t in board.tracks:
        copper[t.layer]["tracks"].append(
            {"net": t.net, "w": t.width, "pts": [round(v, PREC) for v in (*t.start, *t.end)]}
        )
    for a in board.arcs:
        pts = shapes.arc_points(a.start, a.mid, a.end)
        copper[a.layer]["tracks"].append(
            {"net": a.net, "w": a.width, "pts": [round(v, PREC) for p in pts for v in p]}
        )

    footprints = []
    for fp in board.footprints:
        pads = []
        for p in fp.pads:
            pads.append(
                {
                    "id": p.id,
                    "number": p.number,
                    "net": p.net,
                    "kind": p.kind,
                    "layers": p.layers,
                    "x": round(p.x, PREC),
                    "y": round(p.y, PREC),
                    "drill": p.drill,
                    "rings": rings(p.geom),
                    "pinfunction": p.pinfunction,
                }
            )
        footprints.append(
            {"ref": fp.ref, "value": fp.value, "side": fp.side, "x": fp.x, "y": fp.y, "pads": pads}
        )

    vias = [
        {"x": v.x, "y": v.y, "d": v.diameter, "drill": v.drill, "net": v.net, "layers": v.layers, "type": v.via_type}
        for v in board.vias
    ]
    st = board.stackup
    return {
        "id": board_id,
        "source": board.source,
        "format": board.source_format,
        "version": board.format_version,
        "warnings": board.warnings,
        "bounds": [round(v, PREC) for v in bounds],
        "stackup": {
            "board_thickness_mm": st.board_thickness_mm,
            "copper": [
                {"name": c.name, "index": c.index, "thickness_mm": c.thickness_mm, "z_mm": c.z_mm} for c in st.copper
            ],
            "dielectrics": [
                {"name": d.name, "thickness_mm": d.thickness_mm, "epsilon_r": d.epsilon_r, "above": d.above,
                 "below": d.below}
                for d in st.dielectrics
            ],
            "defaults_used": st.defaults_used,
        },
        "layers": layers,
        "nets": board.nets,
        "copper": copper,
        "footprints": footprints,
        "vias": vias,
        "edge": [_ring_open(l) for l in board.edge_lines],
    }


def _ring_open(line: list[tuple[float, float]]) -> list[float]:
    return [round(v, PREC) for p in line for v in p]
