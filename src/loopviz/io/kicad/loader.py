"""KiCad ``.kicad_pcb`` reader (KiCad 6 .. 10 file formats).

Only the copper-relevant subset is extracted. Both net syntaxes are supported:
* KiCad <= 9: a top-level net table ``(net 3 "GND")`` and references ``(net 3)``.
* KiCad 10:   no net table, references by name ``(net "GND")``.
Unknown tokens are ignored, so newer files usually still load (with warnings where
something relevant could not be interpreted).
"""

from __future__ import annotations

import math
import re
from pathlib import Path

from shapely import make_valid
from shapely.geometry import LineString, MultiPolygon, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import linemerge, polygonize, unary_union

from loopviz.geometry import shapes
from loopviz.io.kicad import sexpr as sx
from loopviz.model.board import (
    Arc,
    Board,
    CopperLayer,
    Dielectric,
    Footprint,
    Pad,
    Stackup,
    Track,
    Via,
    Zone,
)

DEFAULT_COPPER_MM = 0.035  # 1 oz
DEFAULT_BOARD_MM = 1.6
MIN_SUPPORTED_VERSION = 20211014  # KiCad 6.0


def _copper_sort_key(name: str) -> tuple[int, int]:
    if name == "F.Cu":
        return (0, 0)
    if name == "B.Cu":
        return (2, 0)
    m = re.match(r"In(\d+)\.Cu$", name)
    return (1, int(m.group(1)) if m else 0)


def _xy(node: list | None) -> tuple[float, float]:
    v = sx.floats(node)
    return (v[0], v[1]) if len(v) >= 2 else (0.0, 0.0)


def _pts(node: list | None) -> list[tuple[float, float]]:
    """Points of a (pts ...) list; inline (arc (start)(mid)(end)) entries are expanded."""
    out: list[tuple[float, float]] = []
    if node is None:
        return out
    for c in node[1:]:
        h = sx.head(c)
        if h == "xy":
            out.append(_xy(c))
        elif h == "arc":
            pts = shapes.arc_points(_xy(sx.child(c, "start")), _xy(sx.child(c, "mid")), _xy(sx.child(c, "end")))
            out.extend(pts[1:] if out else pts)
    return out


def _polygonal(g: BaseGeometry) -> BaseGeometry:
    """Repair a (possibly fractured/keyholed) KiCad polygon into valid polygonal geometry."""
    if not g.is_valid:
        g = make_valid(g)
    if g.geom_type in ("Polygon", "MultiPolygon"):
        return g
    polys = [p for p in getattr(g, "geoms", []) if p.geom_type in ("Polygon", "MultiPolygon")]
    return unary_union(polys) if polys else Polygon()


class KicadLoader:
    format_name = "kicad"
    suffixes = (".kicad_pcb",)

    def load(self, path: Path) -> Board:
        text = Path(path).read_text(encoding="utf-8")
        return _Parser(sx.parse(text), str(path)).board()


class _Parser:
    def __init__(self, root: list, source: str):
        if sx.head(root) != "kicad_pcb":
            raise ValueError(f"{source}: not a kicad_pcb file")
        self.root = root
        self.source = source
        self.warnings: list[str] = []
        self.version = sx.value(root, "version", "0") or "0"
        try:
            if int(self.version) < MIN_SUPPORTED_VERSION:
                self.warnings.append(
                    f"file format {self.version} predates KiCad 6; open and re-save it in a "
                    "current KiCad for reliable results"
                )
        except ValueError:
            pass
        # Legacy net table (KiCad <= 9). Empty for KiCad 10 files.
        self.net_table: dict[str, str] = {}
        for n in sx.children(root, "net"):
            a = sx.atoms(n)
            if len(a) >= 2:
                self.net_table[a[0]] = a[1]
        self.copper_names = self._copper_layer_names()
        self.unknown_pad_shapes: set[str] = set()

    # ---- nets & layers ------------------------------------------------------------------

    def _net(self, node: list) -> str:
        nn = sx.value(node, "net_name")  # zones in KiCad <= 9 carry the name separately
        if nn is not None:
            return nn
        a = sx.atoms(sx.child(node, "net"))
        if not a:
            return ""
        if len(a) >= 2:
            return a[1]
        if self.net_table:
            return self.net_table.get(a[0], "")
        return a[0]

    def _copper_layer_names(self) -> list[str]:
        names = []
        layers = sx.child(self.root, "layers")
        for entry in layers[1:] if layers else []:
            # entries look like (0 "F.Cu" signal) -- the head is the layer number
            if isinstance(entry, list) and len(entry) >= 2 and isinstance(entry[1], str):
                if entry[1].endswith(".Cu"):
                    names.append(entry[1])
        if not names:
            names = ["F.Cu", "B.Cu"]
            self.warnings.append("no copper layers declared; assuming 2-layer board")
        return sorted(names, key=_copper_sort_key)

    def _expand_layers(self, specs: list[str]) -> list[str]:
        out: set[str] = set()
        for s in specs:
            if s in ("*.Cu",):
                out.update(self.copper_names)
            elif s == "F&B.Cu":
                out.update({"F.Cu", "B.Cu"} & set(self.copper_names))
            elif s in self.copper_names:
                out.add(s)
        return sorted(out, key=_copper_sort_key)

    def _layer_span(self, a: str, b: str) -> list[str]:
        try:
            i, j = self.copper_names.index(a), self.copper_names.index(b)
        except ValueError:
            return self._expand_layers([a, b])
        lo, hi = min(i, j), max(i, j)
        return self.copper_names[lo : hi + 1]

    # ---- stackup -------------------------------------------------------------------------

    def _stackup(self) -> Stackup:
        defaults: list[str] = []
        general = sx.child(self.root, "general")
        board_t = sx.fvalue(general, "thickness") if general else None
        setup = sx.child(self.root, "setup")
        st = sx.child(setup, "stackup") if setup else None

        cu_t: dict[str, float] = {}
        # sequence of ("cu", name) / ("di", thickness, er, material, name) from top to bottom
        seq: list[tuple] = []
        if st is not None:
            for lay in sx.children(st, "layer"):
                name = sx.atoms(lay)[0] if sx.atoms(lay) else ""
                typ = (sx.value(lay, "type") or "").lower()
                t = sx.fvalue(lay, "thickness")
                if name.endswith(".Cu"):
                    if t is None:
                        t = DEFAULT_COPPER_MM
                        defaults.append(f"{name}: copper thickness missing, assumed 35 µm")
                    cu_t[name] = t
                    seq.append(("cu", name))
                elif typ in ("core", "prepreg") or name.startswith("dielectric"):
                    # sub-layers (addsublayer) are summed into one dielectric
                    ts = [float(v) for v in _all_values(lay, "thickness")]
                    seq.append(("di", sum(ts) if ts else 0.0, sx.fvalue(lay, "epsilon_r"),
                                sx.value(lay, "material"), name))
        if not cu_t:
            defaults.append("no stackup in file: copper 35 µm on every layer, dielectrics split evenly")
            if board_t is None:
                board_t = DEFAULT_BOARD_MM
                defaults.append("board thickness missing, assumed 1.6 mm")
            n = len(self.copper_names)
            di_t = (board_t - n * DEFAULT_COPPER_MM) / max(n - 1, 1)
            seq = []
            for i, name in enumerate(self.copper_names):
                cu_t[name] = DEFAULT_COPPER_MM
                seq.append(("cu", name))
                if i < n - 1:
                    seq.append(("di", di_t, None, None, f"dielectric {i + 1}"))
        for name in self.copper_names:
            if name not in cu_t:
                cu_t[name] = DEFAULT_COPPER_MM
                defaults.append(f"{name}: not in stackup, assumed 35 µm")

        # Heights: walk bottom-up, only between outermost copper layers (masks ignored).
        cu_seq = [s for s in seq if s[0] == "cu" and s[1] in self.copper_names]
        z: dict[str, float] = {}
        dielectrics: list[Dielectric] = []
        level = 0.0
        prev_cu: str | None = None
        pending_di: list[tuple] = []
        for item in reversed(seq):
            if item[0] == "cu" and item[1] in cu_t:
                name = item[1]
                if prev_cu is not None:
                    for d in pending_di:
                        level += d[1]
                        dielectrics.append(Dielectric(d[4], d[1], d[2], d[3], above=name, below=prev_cu))
                pending_di = []
                z[name] = level + cu_t[name] / 2
                level += cu_t[name]
                prev_cu = name
            elif item[0] == "di" and prev_cu is not None:
                pending_di.append(item)
        if not cu_seq:
            z = {}
        if board_t is None:
            board_t = level
        copper = [
            CopperLayer(name, i, cu_t[name], z.get(name, 0.0))
            for i, name in enumerate(self.copper_names)
        ]
        dielectrics.reverse()
        return Stackup(copper, dielectrics, board_t, defaults)

    # ---- footprints & pads ---------------------------------------------------------------

    def _footprints(self) -> list[Footprint]:
        out = []
        for fp in list(sx.children(self.root, "footprint")) + list(sx.children(self.root, "module")):
            at = sx.floats(sx.child(fp, "at"))
            fx, fy = (at[0], at[1]) if len(at) >= 2 else (0.0, 0.0)
            fa = at[2] if len(at) >= 3 else 0.0
            side = "bottom" if sx.value(fp, "layer") == "B.Cu" else "top"
            ref, val = "", ""
            for p in sx.children(fp, "property"):
                a = sx.atoms(p)
                if len(a) >= 2 and a[0] == "Reference":
                    ref = a[1]
                elif len(a) >= 2 and a[0] == "Value":
                    val = a[1]
            for t in sx.children(fp, "fp_text"):
                a = sx.atoms(t)
                if len(a) >= 2 and a[0] == "reference" and not ref:
                    ref = a[1]
                elif len(a) >= 2 and a[0] == "value" and not val:
                    val = a[1]
            pads = [p for p in (self._pad(pn, ref, fx, fy, fa) for pn in sx.children(fp, "pad")) if p]
            out.append(Footprint(ref, val, fx, fy, fa, side, pads))
        if self.unknown_pad_shapes:
            self.warnings.append(
                "unknown pad shapes approximated as rectangles: " + ", ".join(sorted(self.unknown_pad_shapes))
            )
        return out

    def _pad(self, pn: list, ref: str, fx: float, fy: float, fa: float) -> Pad | None:
        a = sx.atoms(pn)
        if len(a) < 3:
            return None
        number, kind, shape = a[0], a[1], a[2]
        at = sx.floats(sx.child(pn, "at"))
        lx, ly = (at[0], at[1]) if len(at) >= 2 else (0.0, 0.0)
        pa = at[2] if len(at) >= 3 else 0.0  # absolute orientation in the file
        dx, dy = shapes.rotate_point(lx, ly, fa)
        x, y = fx + dx, fy + dy
        sz = sx.floats(sx.child(pn, "size"))
        w, h = (sz[0], sz[1]) if len(sz) >= 2 else (sz[0], sz[0]) if sz else (0.0, 0.0)
        drill_node = sx.child(pn, "drill")
        drill = None
        if drill_node is not None:
            dv = sx.floats(drill_node)
            drill = min(dv) if dv else None
        layers = self._expand_layers(sx.atoms(sx.child(pn, "layers")))
        if kind == "np_thru_hole":
            layers = []  # NPTH: no plated copper connection in this model
        local = self._pad_shape(pn, shape, w, h)
        geom = shapes.place(local, x, y, pa)
        return Pad(
            ref=ref,
            number=number,
            net=self._net(pn),
            kind=kind,
            shape=shape,
            x=x,
            y=y,
            angle=pa,
            size=(w, h),
            layers=layers,
            drill=drill,
            geom=geom,
            pinfunction=sx.value(pn, "pinfunction", "") or "",
        )

    def _pad_shape(self, pn: list, shape: str, w: float, h: float) -> BaseGeometry:
        if shape == "circle":
            return shapes.circle(w)
        if shape == "rect":
            return shapes.rect(w, h)
        if shape == "oval":
            return shapes.oval(w, h)
        if shape == "roundrect":
            return shapes.roundrect(w, h, sx.fvalue(pn, "roundrect_rratio", 0.25) or 0.0)
        if shape == "chamfered_rect" or shape == "chamfered":
            ratio = sx.fvalue(pn, "chamfer_ratio", 0.2) or 0.0
            corners = set(sx.atoms(sx.child(pn, "chamfer")))
            return shapes.chamfered_rect(w, h, ratio, corners)
        if shape == "trapezoid":
            d = sx.floats(sx.child(pn, "rect_delta"))
            return shapes.trapezoid(w, h, d[0] if d else 0.0, d[1] if len(d) > 1 else 0.0)
        if shape == "custom":
            return self._custom_pad(pn, w, h)
        self.unknown_pad_shapes.add(shape)
        return shapes.rect(w, h)

    def _custom_pad(self, pn: list, w: float, h: float) -> BaseGeometry:
        opts = sx.child(pn, "options")
        anchor = sx.value(opts, "anchor", "rect") if opts else "rect"
        parts: list[BaseGeometry] = [shapes.circle(w) if anchor == "circle" else shapes.rect(w, h)]
        prims = sx.child(pn, "primitives")
        for p in prims[1:] if prims else []:
            hd = sx.head(p)
            width = sx.fvalue(p, "width", 0.0) or 0.0
            stroke = sx.child(p, "stroke")
            if stroke is not None:
                width = sx.fvalue(stroke, "width", width) or width
            fill = sx.value(p, "fill", "yes")
            filled = fill not in ("no", "none")
            if hd == "gr_poly":
                pts = _pts(sx.child(p, "pts"))
                if len(pts) >= 3:
                    poly = _polygonal(Polygon(pts))
                    parts.append(poly.buffer(width / 2) if width > 0 else poly)
            elif hd == "gr_circle":
                c, e = _xy(sx.child(p, "center")), _xy(sx.child(p, "end"))
                r = math.dist(c, e)
                disc = shapes.circle(2 * r + width, *c)
                parts.append(disc if filled else disc.difference(shapes.circle(max(2 * r - width, 0), *c)))
            elif hd == "gr_rect":
                (x0, y0), (x1, y1) = _xy(sx.child(p, "start")), _xy(sx.child(p, "end"))
                r = Polygon([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])
                parts.append(r.buffer(width / 2, join_style="mitre") if width > 0 else r)
            elif hd == "gr_line":
                parts.append(shapes.segment(_xy(sx.child(p, "start")), _xy(sx.child(p, "end")), width))
            elif hd == "gr_arc":
                parts.append(
                    shapes.arc_track(
                        _xy(sx.child(p, "start")), _xy(sx.child(p, "mid")), _xy(sx.child(p, "end")), width
                    )
                )
        return shapes.union(parts)

    # ---- routing -------------------------------------------------------------------------

    def _tracks(self) -> tuple[list[Track], list[Arc]]:
        tracks, arcs = [], []
        for s in sx.children(self.root, "segment"):
            layer = sx.value(s, "layer", "")
            if layer not in self.copper_names:
                continue
            a, b = _xy(sx.child(s, "start")), _xy(sx.child(s, "end"))
            w = sx.fvalue(s, "width", 0.0) or 0.0
            tracks.append(Track(a, b, w, layer, self._net(s), shapes.segment(a, b, w)))
        for s in sx.children(self.root, "arc"):
            layer = sx.value(s, "layer", "")
            if layer not in self.copper_names:
                continue
            a, m, b = _xy(sx.child(s, "start")), _xy(sx.child(s, "mid")), _xy(sx.child(s, "end"))
            w = sx.fvalue(s, "width", 0.0) or 0.0
            arcs.append(Arc(a, m, b, w, layer, self._net(s), shapes.arc_track(a, m, b, w)))
        return tracks, arcs

    def _vias(self) -> list[Via]:
        out = []
        for v in sx.children(self.root, "via"):
            x, y = _xy(sx.child(v, "at"))
            d = sx.fvalue(v, "size", 0.0) or 0.0
            drill = sx.fvalue(v, "drill", 0.0) or 0.0
            spec = sx.atoms(sx.child(v, "layers"))
            layers = self._layer_span(spec[0], spec[-1]) if len(spec) >= 2 else list(self.copper_names)
            vtype = "through"
            for a in sx.atoms(v):
                if a in ("blind", "micro", "buried"):
                    vtype = a
            tval = sx.value(v, "type")
            if tval in ("blind", "micro", "buried"):
                vtype = tval
            if vtype == "through" and len(layers) < len(self.copper_names):
                vtype = "blind"
            out.append(Via(x, y, d, drill, layers, self._net(v), vtype, shapes.circle(d, x, y)))
        return out

    def _zones(self) -> list[Zone]:
        out = []
        unfilled = 0
        for z in sx.children(self.root, "zone"):
            if sx.child(z, "keepout") is not None:
                continue  # rule area, not copper
            layer_specs = sx.atoms(sx.child(z, "layers")) or sx.atoms(sx.child(z, "layer"))
            layers = self._expand_layers(layer_specs)
            if not layers:
                continue
            outline_pts = _pts(sx.child(sx.child(z, "polygon") or [], "pts"))
            outline = _polygonal(Polygon(outline_pts)) if len(outline_pts) >= 3 else Polygon()
            fills: dict[str, list[BaseGeometry]] = {}
            for fpoly in sx.children(z, "filled_polygon"):
                lay = sx.value(fpoly, "layer", layers[0])
                pts = _pts(sx.child(fpoly, "pts"))
                if len(pts) >= 3:
                    fills.setdefault(lay, []).append(_polygonal(Polygon(pts)))
            fill_geoms = {k: unary_union(v) for k, v in fills.items()}
            if not fill_geoms:
                unfilled += 1
            out.append(
                Zone(
                    net=self._net(z),
                    layers=layers,
                    name=sx.value(z, "name", "") or "",
                    priority=int(sx.fvalue(z, "priority", 0) or 0),
                    outline=outline,
                    fills=fill_geoms,
                )
            )
        if unfilled:
            self.warnings.append(
                f"{unfilled} zone(s) have no filled copper in the file; refill zones in KiCad "
                "(press B) and save, otherwise their copper is ignored"
            )
        return out

    # ---- board outline -------------------------------------------------------------------

    def _edge(self) -> tuple[BaseGeometry | None, list[list[tuple[float, float]]]]:
        lines: list[list[tuple[float, float]]] = []
        for g in self.root[1:]:
            hd = sx.head(g)
            if hd not in ("gr_line", "gr_arc", "gr_circle", "gr_rect", "gr_poly"):
                continue
            if sx.value(g, "layer") != "Edge.Cuts":
                continue
            if hd == "gr_line":
                lines.append([_xy(sx.child(g, "start")), _xy(sx.child(g, "end"))])
            elif hd == "gr_arc":
                start, mid, end = (_xy(sx.child(g, k)) for k in ("start", "mid", "end"))
                lines.append(shapes.arc_points(start, mid, end))
            elif hd == "gr_circle":
                c, e = _xy(sx.child(g, "center")), _xy(sx.child(g, "end"))
                ring = list(shapes.circle(2 * math.dist(c, e), *c).exterior.coords)
                lines.append(ring)
            elif hd == "gr_rect":
                (x0, y0), (x1, y1) = _xy(sx.child(g, "start")), _xy(sx.child(g, "end"))
                lines.append([(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)])
            elif hd == "gr_poly":
                pts = _pts(sx.child(g, "pts"))
                if pts:
                    lines.append(pts + [pts[0]])
        if not lines:
            return None, lines
        # snap to 1 µm so tiny numeric gaps between drawn segments don't open the outline
        snapped = [[(round(x, 3), round(y, 3)) for x, y in l] for l in lines if len(l) >= 2]
        merged = linemerge([LineString(l) for l in snapped])
        polys = sorted(polygonize(merged), key=lambda p: -p.area)
        if not polys:
            self.warnings.append("board outline (Edge.Cuts) is not closed")
            return None, lines
        outer = polys[0]
        inner = [p for p in polys[1:] if outer.contains(p.representative_point())]
        edge = outer.difference(unary_union(inner)) if inner else outer
        return edge, lines

    # ---- assemble ------------------------------------------------------------------------

    def board(self) -> Board:
        stackup = self._stackup()
        footprints = self._footprints()
        tracks, arcs = self._tracks()
        vias = self._vias()
        zones = self._zones()
        edge, edge_lines = self._edge()
        nets: set[str] = set(self.net_table.values())
        for coll in (tracks, arcs, vias, zones):
            nets.update(o.net for o in coll)
        nets.update(p.net for fp in footprints for p in fp.pads)
        nets.discard("")
        refs = [f.ref for f in footprints]
        dupes = sorted({r for r in refs if refs.count(r) > 1 and r})
        if dupes:
            self.warnings.append("duplicate footprint references: " + ", ".join(dupes[:10]))
        return Board(
            source=self.source,
            source_format="kicad",
            format_version=self.version,
            stackup=stackup,
            nets=sorted(nets),
            footprints=footprints,
            tracks=tracks,
            arcs=arcs,
            vias=vias,
            zones=zones,
            edge=edge if isinstance(edge, (Polygon, MultiPolygon)) else None,
            edge_lines=lines_to_tuples(edge_lines),
            warnings=self.warnings + stackup.defaults_used,
        )


def _all_values(node: list, name: str) -> list[str]:
    """Every value of `name` children in order (used for dielectric sub-layers)."""
    out = []
    for c in node[1:]:
        if isinstance(c, list) and c and c[0] == name and len(c) > 1 and not isinstance(c[1], list):
            out.append(c[1])
    return out


def lines_to_tuples(lines: list[list[tuple[float, float]]]) -> list[list[tuple[float, float]]]:
    return [[(float(x), float(y)) for x, y in l] for l in lines]
