"""Primitive copper shapes (pads, tracks, arcs) as shapely geometries.

Rotation convention (KiCad, y axis pointing down): a positive angle turns a shape
counter-clockwise *as seen on screen*. With y down that is the matrix
    x' =  x cos a + y sin a
    y' = -x sin a + y cos a
This is cross-checked against KiCad's own pcbnew in tests/test_kicad_oracle.py.
"""

from __future__ import annotations

import math

from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, box
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

# Curves are approximated with segments of at most this sagitta-equivalent resolution.
ARC_SEGMENTS_PER_QUARTER = 8


def rotate_point(x: float, y: float, angle_deg: float) -> tuple[float, float]:
    a = math.radians(angle_deg)
    c, s = math.cos(a), math.sin(a)
    return (x * c + y * s, -x * s + y * c)


def place(geom: BaseGeometry, x: float, y: float, angle_deg: float) -> BaseGeometry:
    """Rotate a shape defined around the origin (KiCad convention) and move it to (x, y)."""
    if angle_deg:
        # shapely rotates CCW in a y-up frame; in our y-down frame that is the opposite,
        # so negate to keep the KiCad 'CCW on screen' meaning.
        geom = affinity.rotate(geom, -angle_deg, origin=(0, 0))
    return affinity.translate(geom, x, y)


def rect(w: float, h: float) -> Polygon:
    return box(-w / 2, -h / 2, w / 2, h / 2)


def circle(d: float, cx: float = 0.0, cy: float = 0.0) -> Polygon:
    return Point(cx, cy).buffer(d / 2, quad_segs=ARC_SEGMENTS_PER_QUARTER)


def oval(w: float, h: float) -> BaseGeometry:
    if abs(w - h) < 1e-9:
        return circle(w)
    if w > h:
        r, half = h / 2, (w - h) / 2
        return LineString([(-half, 0), (half, 0)]).buffer(r, quad_segs=ARC_SEGMENTS_PER_QUARTER)
    r, half = w / 2, (h - w) / 2
    return LineString([(0, -half), (0, half)]).buffer(r, quad_segs=ARC_SEGMENTS_PER_QUARTER)


def roundrect(w: float, h: float, ratio: float) -> BaseGeometry:
    r = max(0.0, min(ratio, 0.5)) * min(w, h)
    if r <= 1e-9:
        return rect(w, h)
    return rect(w - 2 * r, h - 2 * r).buffer(r, quad_segs=ARC_SEGMENTS_PER_QUARTER)


def chamfered_rect(w: float, h: float, ratio: float, corners: set[str]) -> Polygon:
    """corners: subset of {'top_left','top_right','bottom_left','bottom_right'} (y down)."""
    c = max(0.0, min(ratio, 0.5)) * min(w, h)
    x0, x1, y0, y1 = -w / 2, w / 2, -h / 2, h / 2
    pts: list[tuple[float, float]] = []
    pts += [(x0, y0 + c), (x0 + c, y0)] if "top_left" in corners else [(x0, y0)]
    pts += [(x1 - c, y0), (x1, y0 + c)] if "top_right" in corners else [(x1, y0)]
    pts += [(x1, y1 - c), (x1 - c, y1)] if "bottom_right" in corners else [(x1, y1)]
    pts += [(x0 + c, y1), (x0, y1 - c)] if "bottom_left" in corners else [(x0, y1)]
    return Polygon(pts)


def trapezoid(w: float, h: float, dx: float, dy: float) -> Polygon:
    """KiCad rect_delta: dx widens the bottom edge / narrows the top (and dy likewise)."""
    return Polygon(
        [
            (-w / 2 - dy / 2, h / 2 + dx / 2),
            (w / 2 + dy / 2, h / 2 - dx / 2),
            (w / 2 - dy / 2, -h / 2 + dx / 2),
            (-w / 2 + dy / 2, -h / 2 - dx / 2),
        ]
    )


def segment(start: tuple[float, float], end: tuple[float, float], width: float) -> BaseGeometry:
    """A track: a stadium (round end caps), like the copper KiCad actually produces."""
    if start == end:
        return circle(width, *start)
    return LineString([start, end]).buffer(width / 2, quad_segs=ARC_SEGMENTS_PER_QUARTER)


def arc_points(
    start: tuple[float, float], mid: tuple[float, float], end: tuple[float, float]
) -> list[tuple[float, float]]:
    """Polyline through a 3-point circular arc (falls back to a straight line if collinear)."""
    (x1, y1), (x2, y2), (x3, y3) = start, mid, end
    d = 2 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
    if abs(d) < 1e-12:
        return [start, end]
    ux = ((x1**2 + y1**2) * (y2 - y3) + (x2**2 + y2**2) * (y3 - y1) + (x3**2 + y3**2) * (y1 - y2)) / d
    uy = ((x1**2 + y1**2) * (x3 - x2) + (x2**2 + y2**2) * (x1 - x3) + (x3**2 + y3**2) * (x2 - x1)) / d
    r = math.hypot(x1 - ux, y1 - uy)
    a1 = math.atan2(y1 - uy, x1 - ux)
    a2 = math.atan2(y2 - uy, x2 - ux)
    a3 = math.atan2(y3 - uy, x3 - ux)

    def ccw_delta(a: float, b: float) -> float:
        return (b - a) % (2 * math.pi)

    sweep = ccw_delta(a1, a3)
    if ccw_delta(a1, a2) > sweep:  # mid not on the CCW path -> go the other way
        sweep -= 2 * math.pi
    n = max(2, int(math.ceil(abs(sweep) / (math.pi / 2) * ARC_SEGMENTS_PER_QUARTER)))
    pts = [
        (ux + r * math.cos(a1 + sweep * i / n), uy + r * math.sin(a1 + sweep * i / n))
        for i in range(1, n)
    ]
    # keep the exact end points so arcs chain with adjacent lines without gaps
    return [start, *pts, end]


def arc_track(
    start: tuple[float, float], mid: tuple[float, float], end: tuple[float, float], width: float
) -> BaseGeometry:
    return LineString(arc_points(start, mid, end)).buffer(
        width / 2, quad_segs=ARC_SEGMENTS_PER_QUARTER
    )


def union(geoms: list[BaseGeometry]) -> BaseGeometry:
    return unary_union([g for g in geoms if g is not None and not g.is_empty])
