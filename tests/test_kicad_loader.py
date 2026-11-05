import math

import pytest

from loopviz.io.base import load_board

KICAD10_SNIPPET = """(kicad_pcb (version 20260206) (generator "pcbnew")
  (general (thickness 1.6))
  (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
  (footprint "R" (layer "B.Cu") (at 10 20 90)
    (property "Reference" "R7")
    (pad "1" smd roundrect (at 1 0 90) (size 1 0.5) (layers "B.Cu") (roundrect_rratio 0.25) (net "VCC"))
    (pad "2" thru_hole circle (at -1 0 90) (size 1 1) (drill 0.5) (layers "*.Cu" "*.Mask") (net "GND")))
  (segment (start 0 0) (end 5 0) (width 0.25) (layer "F.Cu") (net "VCC"))
  (arc (start 0 0) (mid 1 1) (end 2 0) (width 0.2) (layer "B.Cu") (net "GND"))
  (via (at 5 0) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "VCC"))
  (zone (net "GND") (layer "B.Cu") (polygon (pts (xy 0 0) (xy 1 0) (xy 1 1))))
  (gr_rect (start 0 0) (end 30 30) (layer "Edge.Cuts"))
)"""


@pytest.fixture
def kicad10(tmp_path):
    p = tmp_path / "k10.kicad_pcb"
    p.write_text(KICAD10_SNIPPET)
    return load_board(p)


def test_kicad10_net_names_and_no_stackup(kicad10):
    b = kicad10
    assert b.nets == ["GND", "VCC"]
    assert b.tracks[0].net == "VCC" and b.arcs[0].net == "GND" and b.vias[0].net == "VCC"
    assert {p.id: p.net for p in b.pads()} == {"R7.1": "VCC", "R7.2": "GND"}
    assert any("no stackup" in w for w in b.warnings)
    assert any("no filled copper" in w for w in b.warnings)  # zone never filled
    assert b.edge is not None and b.edge.area == pytest.approx(900)


def test_rotated_footprint_pad_positions(kicad10):
    # footprint at (10,20) rotated 90 deg (CCW on screen, y down): local (1,0) -> (0,-1)
    p1 = next(p for p in kicad10.pads() if p.number == "1")
    assert (p1.x, p1.y) == pytest.approx((10, 19))
    p2 = next(p for p in kicad10.pads() if p.number == "2")
    assert (p2.x, p2.y) == pytest.approx((10, 21))
    assert p2.layers == ["F.Cu", "B.Cu"] and p2.drill == 0.5


def test_arc_geometry_length(kicad10):
    # semicircle radius 1 -> centreline length pi; area ~ pi * width
    assert kicad10.arcs[0].geom.area == pytest.approx(math.pi * 0.2 + math.pi * 0.1**2, rel=0.02)


def test_four_layer_stackup(boards):
    st = boards["buck_good"].stackup
    assert st.names == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    z = {c.name: c.z_mm for c in st.copper}
    assert z["F.Cu"] - z["In1.Cu"] == pytest.approx(0.1 + 0.035)
    assert z["B.Cu"] == pytest.approx(0.0175)
    assert st.board_thickness_mm == pytest.approx(4 * 0.035 + 0.1 + 1.265 + 0.1)
    assert not st.defaults_used


def test_synthetic_contents(boards):
    s = boards["straight_strip"]
    assert len(s.zones) == 1 and s.zones[0].fills["F.Cu"].area == pytest.approx(60.0)
    g = boards["buck_good"]
    assert {fp.ref for fp in g.footprints} == {"J1", "J2", "C1", "C2", "C3", "Q1", "Q2", "L1"}
    q2d = g.find_pads("Q2", "D")[0]
    assert (q2d.x, q2d.y) == pytest.approx((118.0, 102.5))
    minx, miny, maxx, maxy = q2d.geom.bounds  # rotated 270: 3 wide, 2 tall
    assert (maxx - minx, maxy - miny) == pytest.approx((3.0, 2.0))
    assert all(v.layers == g.copper_layers for v in g.vias)
    assert not g.warnings


def test_slot_plane_has_notch(boards):
    plane = boards["plane_slot"].zones[0].fills["B.Cu"]
    from shapely.geometry import Point

    assert not plane.contains(Point(115, 100))  # inside the slot
    assert plane.contains(Point(115, 110))  # below the slot end


def test_unknown_suffix(tmp_path):
    with pytest.raises(ValueError, match="no loader"):
        load_board(tmp_path / "x.brd")
