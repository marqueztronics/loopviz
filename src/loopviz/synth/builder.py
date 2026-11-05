"""Tiny writer for synthetic ``.kicad_pcb`` test boards (KiCad 9 format, opens in KiCad 9/10).

Zones are written *with* filled polygons computed here (zone outline minus a clearance
around other-net copper, solid pad connections, no thermal reliefs), so the files are
usable without opening KiCad. Filled polygons with holes are split into hole-free
pieces because KiCad stores fills as simple (fractured) outlines.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from shapely.geometry import LineString, MultiPolygon, Polygon, box
from shapely.geometry.base import BaseGeometry
from shapely.ops import split, unary_union

from loopviz.geometry import shapes

_UUID_NS = uuid.UUID("6f1d9a52-6c1e-4d7a-9a0e-1f3c2b4d5e6f")

USER_LAYERS = [
    (9, "F.Adhes", "user", "F.Adhesive"),
    (11, "B.Adhes", "user", "B.Adhesive"),
    (13, "F.Paste", "user", None),
    (15, "B.Paste", "user", None),
    (5, "F.SilkS", "user", "F.Silkscreen"),
    (7, "B.SilkS", "user", "B.Silkscreen"),
    (1, "F.Mask", "user", None),
    (3, "B.Mask", "user", None),
    (17, "Dwgs.User", "user", "User.Drawings"),
    (19, "Cmts.User", "user", "User.Comments"),
    (25, "Edge.Cuts", "user", None),
    (27, "Margin", "user", None),
    (31, "F.CrtYd", "user", "F.Courtyard"),
    (29, "B.CrtYd", "user", "B.Courtyard"),
    (35, "F.Fab", "user", None),
    (33, "B.Fab", "user", None),
]


@dataclass
class PadSpec:
    number: str
    x: float  # relative to footprint origin
    y: float
    w: float
    h: float
    net: str
    shape: str = "rect"  # rect | roundrect | circle | oval
    kind: str = "smd"  # smd | thru_hole
    drill: float | None = None


@dataclass
class _Footprint:
    ref: str
    value: str
    x: float
    y: float
    angle: float
    side: str
    pads: list[PadSpec]


@dataclass
class _Zone:
    net: str
    layer: str
    outline: Polygon
    clearance: float
    priority: int


@dataclass
class BoardBuilder:
    """copper: list of (layer name, thickness mm) top to bottom;
    dielectrics: thicknesses (mm) between consecutive copper layers, with eps_r 4.5."""

    copper: list[tuple[str, float]]
    dielectrics: list[float]
    outline: tuple[float, float, float, float]  # x0, y0, x1, y1
    title: str = ""
    nets: list[str] = field(default_factory=list)
    footprints: list[_Footprint] = field(default_factory=list)
    tracks: list[tuple[tuple[float, float], tuple[float, float], float, str, str]] = field(
        default_factory=list
    )
    vias: list[tuple[float, float, float, float, str]] = field(default_factory=list)
    zones: list[_Zone] = field(default_factory=list)
    _uuid_counter: int = 0

    # ---- authoring API ---------------------------------------------------------------

    def net(self, name: str) -> str:
        if name and name not in self.nets:
            self.nets.append(name)
        return name

    def footprint(
        self, ref: str, value: str, x: float, y: float, pads: list[PadSpec], angle: float = 0.0
    ) -> None:
        for p in pads:
            self.net(p.net)
        self.footprints.append(_Footprint(ref, value, x, y, angle, "top", pads))

    def track(self, pts: list[tuple[float, float]], width: float, layer: str, net: str) -> None:
        self.net(net)
        for a, b in zip(pts, pts[1:], strict=False):
            self.tracks.append((a, b, width, layer, net))

    def via(self, x: float, y: float, net: str, size: float = 0.6, drill: float = 0.3) -> None:
        self.net(net)
        self.vias.append((x, y, size, drill, net))

    def zone(
        self,
        net: str,
        layer: str,
        outline: Polygon | list[tuple[float, float]],
        clearance: float = 0.25,
        priority: int = 0,
    ) -> None:
        self.net(net)
        poly = outline if isinstance(outline, Polygon) else Polygon(outline)
        self.zones.append(_Zone(net, layer, poly, clearance, priority))

    # ---- geometry helpers ------------------------------------------------------------

    def _pad_geom(self, fp: _Footprint, p: PadSpec) -> BaseGeometry:
        if p.shape == "circle":
            local = shapes.circle(p.w)
        elif p.shape == "oval":
            local = shapes.oval(p.w, p.h)
        elif p.shape == "roundrect":
            local = shapes.roundrect(p.w, p.h, 0.25)
        else:
            local = shapes.rect(p.w, p.h)
        dx, dy = shapes.rotate_point(p.x, p.y, fp.angle)
        return shapes.place(local, fp.x + dx, fp.y + dy, fp.angle)

    def _pad_layers(self, p: PadSpec) -> list[str]:
        return [c[0] for c in self.copper] if p.kind == "thru_hole" else [self.copper[0][0]]

    def _copper_on(self, layer: str, exclude_net: str | None = None) -> list[BaseGeometry]:
        """Non-zone copper on a layer (optionally excluding one net)."""
        out = []
        for fp in self.footprints:
            for p in fp.pads:
                if layer in self._pad_layers(p) and p.net != exclude_net:
                    out.append(self._pad_geom(fp, p))
        for a, b, w, lay, net in self.tracks:
            if lay == layer and net != exclude_net:
                out.append(shapes.segment(a, b, w))
        for x, y, size, _d, net in self.vias:
            if net != exclude_net:
                out.append(shapes.circle(size, x, y))
        return out

    def _fill(self, z: _Zone) -> BaseGeometry:
        board = box(*self.outline).buffer(-0.3, join_style="mitre")
        area = z.outline.intersection(board)
        others = self._copper_on(z.layer, exclude_net=z.net)
        # higher-or-equal priority zones of other nets on the same layer keep clearance too
        for o in self.zones:
            if o is not z and o.layer == z.layer and o.net != z.net and o.priority > z.priority:
                others.append(o.outline)
        if others:
            area = area.difference(unary_union(others).buffer(z.clearance, quad_segs=4))
        return area

    # ---- serialization ---------------------------------------------------------------

    def _uuid(self) -> str:
        self._uuid_counter += 1
        return str(uuid.uuid5(_UUID_NS, f"{self.title}:{self._uuid_counter}"))

    def _net_ref(self, name: str) -> str:
        code = self.nets.index(name) + 1 if name else 0
        return f'(net {code} "{name}")' if name else "(net 0)"

    def _net_code(self, name: str) -> str:
        return f"(net {self.nets.index(name) + 1 if name else 0})"

    def build(self) -> str:
        self._uuid_counter = 0
        cu_ids = {self.copper[0][0]: 0, self.copper[-1][0]: 2}
        for i, (name, _t) in enumerate(self.copper[1:-1]):
            cu_ids[name] = 4 + 2 * i
        total = sum(t for _, t in self.copper) + sum(self.dielectrics)
        o: list[str] = ["(kicad_pcb", "\t(version 20241229)", '\t(generator "loopviz-synth")',
                        '\t(generator_version "0.1")']
        o.append(f"\t(general\n\t\t(thickness {total:.4f})\n\t\t(legacy_teardrops no)\n\t)")
        o.append('\t(paper "A4")')
        if self.title:
            o.append(f'\t(title_block\n\t\t(title "{self.title}")\n\t)')
        o.append("\t(layers")
        for name, _t in self.copper:
            o.append(f'\t\t({cu_ids[name]} "{name}" signal)')
        for num, name, typ, alias in USER_LAYERS:
            o.append(f'\t\t({num} "{name}" {typ}' + (f' "{alias}")' if alias else ")"))
        o.append("\t)")
        o.append("\t(setup\n\t\t(stackup")
        o.append('\t\t\t(layer "F.Mask"\n\t\t\t\t(type "Top Solder Mask")\n\t\t\t\t(thickness 0.01)\n\t\t\t)')
        for i, (name, t) in enumerate(self.copper):
            o.append(f'\t\t\t(layer "{name}"\n\t\t\t\t(type "copper")\n\t\t\t\t(thickness {t})\n\t\t\t)')
            if i < len(self.dielectrics):
                kind = "core" if i == len(self.copper) // 2 - 1 else "prepreg"
                o.append(
                    f'\t\t\t(layer "dielectric {i + 1}"\n\t\t\t\t(type "{kind}")\n'
                    f"\t\t\t\t(thickness {self.dielectrics[i]})\n"
                    '\t\t\t\t(material "FR4")\n\t\t\t\t(epsilon_r 4.5)\n\t\t\t\t(loss_tangent 0.02)\n\t\t\t)'
                )
        o.append('\t\t\t(layer "B.Mask"\n\t\t\t\t(type "Bottom Solder Mask")\n\t\t\t\t(thickness 0.01)\n\t\t\t)')
        o.append('\t\t\t(copper_finish "None")\n\t\t\t(dielectric_constraints no)\n\t\t)')
        o.append("\t\t(pad_to_mask_clearance 0)\n\t\t(allow_soldermask_bridges_in_footprints no)\n\t)")
        o.append('\t(net 0 "")')
        for i, n in enumerate(self.nets):
            o.append(f'\t(net {i + 1} "{n}")')
        for fp in self.footprints:
            o.append(self._fp_text(fp))
        x0, y0, x1, y1 = self.outline
        o.append(
            f"\t(gr_rect\n\t\t(start {x0} {y0})\n\t\t(end {x1} {y1})\n"
            "\t\t(stroke\n\t\t\t(width 0.05)\n\t\t\t(type default)\n\t\t)\n\t\t(fill no)\n"
            f'\t\t(layer "Edge.Cuts")\n\t\t(uuid "{self._uuid()}")\n\t)'
        )
        for a, b, w, lay, net in self.tracks:
            o.append(
                f"\t(segment\n\t\t(start {a[0]:.4f} {a[1]:.4f})\n\t\t(end {b[0]:.4f} {b[1]:.4f})\n"
                f'\t\t(width {w})\n\t\t(layer "{lay}")\n\t\t{self._net_code(net)}\n'
                f'\t\t(uuid "{self._uuid()}")\n\t)'
            )
        top, bot = self.copper[0][0], self.copper[-1][0]
        for x, y, size, drill, net in self.vias:
            o.append(
                f"\t(via\n\t\t(at {x:.4f} {y:.4f})\n\t\t(size {size})\n\t\t(drill {drill})\n"
                f'\t\t(layers "{top}" "{bot}")\n\t\t{self._net_code(net)}\n'
                f'\t\t(uuid "{self._uuid()}")\n\t)'
            )
        for z in self.zones:
            o.append(self._zone_text(z))
        o.append(")")
        return "\n".join(o) + "\n"

    def _fp_text(self, fp: _Footprint) -> str:
        lay = "F"
        s = [
            f'\t(footprint "loopviz:{fp.value}"',
            f'\t\t(layer "{lay}.Cu")',
            f'\t\t(uuid "{self._uuid()}")',
            f"\t\t(at {fp.x:.4f} {fp.y:.4f}" + (f" {fp.angle:g})" if fp.angle else ")"),
        ]
        for prop, val, dy, layer in (("Reference", fp.ref, -2.5, "F.SilkS"), ("Value", fp.value, 2.5, "F.Fab")):
            s.append(
                f'\t\t(property "{prop}" "{val}"\n\t\t\t(at 0 {dy} {fp.angle:g})\n\t\t\t(layer "{layer}")\n'
                f'\t\t\t(uuid "{self._uuid()}")\n'
                "\t\t\t(effects\n\t\t\t\t(font\n\t\t\t\t\t(size 0.8 0.8)\n\t\t\t\t\t(thickness 0.12)\n"
                "\t\t\t\t)\n\t\t\t)\n\t\t)"
            )
        smd = all(p.kind == "smd" for p in fp.pads)
        s.append(f"\t\t(attr {'smd' if smd else 'through_hole'})")
        for p in fp.pads:
            layers = '"*.Cu" "*.Mask"' if p.kind == "thru_hole" else '"F.Cu" "F.Paste" "F.Mask"'
            drill = f"\n\t\t\t(drill {p.drill})" if p.kind == "thru_hole" and p.drill else ""
            rr = "\n\t\t\t(roundrect_rratio 0.25)" if p.shape == "roundrect" else ""
            ang = f" {fp.angle:g}" if fp.angle else ""
            s.append(
                f'\t\t(pad "{p.number}" {p.kind} {p.shape}\n\t\t\t(at {p.x:.4f} {p.y:.4f}{ang})\n'
                f"\t\t\t(size {p.w} {p.h}){drill}\n\t\t\t(layers {layers}){rr}\n"
                f"\t\t\t{self._net_ref(p.net)}\n\t\t\t(uuid \"{self._uuid()}\")\n\t\t)"
            )
        s.append("\t)")
        return "\n".join(s)

    def _zone_text(self, z: _Zone) -> str:
        net_code = self.nets.index(z.net) + 1
        pts = " ".join(f"(xy {x:.4f} {y:.4f})" for x, y in list(z.outline.exterior.coords)[:-1])
        s = [
            "\t(zone",
            f"\t\t(net {net_code})",
            f'\t\t(net_name "{z.net}")',
            f'\t\t(layer "{z.layer}")',
            f'\t\t(uuid "{self._uuid()}")',
            "\t\t(hatch edge 0.5)",
        ]
        if z.priority:
            s.append(f"\t\t(priority {z.priority})")
        s += [
            f"\t\t(connect_pads yes\n\t\t\t(clearance {z.clearance})\n\t\t)",
            "\t\t(min_thickness 0.2)",
            "\t\t(filled_areas_thickness no)",
            "\t\t(fill yes\n\t\t\t(thermal_gap 0.5)\n\t\t\t(thermal_bridge_width 0.5)\n\t\t)",
            f"\t\t(polygon\n\t\t\t(pts\n\t\t\t\t{pts}\n\t\t\t)\n\t\t)",
        ]
        for piece in _hole_free_pieces(self._fill(z)):
            fp = " ".join(f"(xy {x:.4f} {y:.4f})" for x, y in list(piece.exterior.coords)[:-1])
            s.append(f'\t\t(filled_polygon\n\t\t\t(layer "{z.layer}")\n\t\t\t(pts\n\t\t\t\t{fp}\n\t\t\t)\n\t\t)')
        s.append("\t)")
        return "\n".join(s)


def _polys(g: BaseGeometry) -> list[Polygon]:
    if isinstance(g, Polygon):
        return [g] if not g.is_empty else []
    if isinstance(g, MultiPolygon):
        return list(g.geoms)
    return [p for p in getattr(g, "geoms", []) if isinstance(p, Polygon)]


def _hole_free_pieces(g: BaseGeometry) -> list[Polygon]:
    """Cut each polygon with a vertical line through every hole so no piece has holes.
    Pieces touch along the cut lines; loaders that union same-net copper re-join them."""
    out: list[Polygon] = []
    todo = _polys(g)
    while todo:
        p = todo.pop()
        if not p.interiors:
            out.append(p)
            continue
        hole = Polygon(p.interiors[0])
        cx = hole.representative_point().x
        _, y0, _, y1 = p.bounds
        parts = _polys(split(p, LineString([(cx, y0 - 1), (cx, y1 + 1)])))
        if len(parts) <= 1:  # degenerate; give up on this hole rather than loop forever
            out.append(Polygon(p.exterior))
            continue
        todo.extend(parts)
    return out
