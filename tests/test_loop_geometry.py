"""Loop path, area and inductance estimates."""

from __future__ import annotations

import numpy as np
import pytest

from loopviz.loop.analysis import analyze
from loopviz.loop.inductance import (
    circle_inductance,
    loop_inductance,
    rectangle_inductance,
    top_view_area,
    vector_area,
)
from loopviz.model.loop import LoopDefinition
from loopviz.solver.dc import solve_loop
from loopviz.synth.boards import BUCK_LOOPS


@pytest.mark.parametrize("b,a", [(10, 0.1), (10, 1.0), (5, 0.02)])
def test_circle_inductance(b, a):
    th = np.linspace(0, 2 * np.pi, 200, endpoint=False)
    pts = np.c_[b * np.cos(th), b * np.sin(th), 0 * th]
    L, per_edge = loop_inductance(pts, np.full(len(pts), a))
    assert L == pytest.approx(circle_inductance(b, a), rel=0.005)
    assert per_edge.sum() == pytest.approx(L, rel=1e-9)


@pytest.mark.parametrize("x,y,a", [(20, 10, 0.1), (30, 1, 0.05)])
def test_rectangle_inductance_grover(x, y, a):
    pts = np.array([[0, 0, 0], [x, 0, 0], [x, y, 0], [0, y, 0]], float)
    L, _ = loop_inductance(pts, np.full(4, a))
    assert L == pytest.approx(rectangle_inductance(x, y, a), rel=0.005)
    # extra collinear vertices must not change the answer
    pts2 = np.array([[0, 0, 0], [x / 3, 0, 0], [x, 0, 0], [x, y / 2, 0], [x, y, 0], [0, y, 0]], float)
    assert loop_inductance(pts2, np.full(6, a))[0] == pytest.approx(L, rel=1e-3)


def test_inductance_is_orientation_and_position_invariant():
    pts = np.array([[0, 0, 0], [20, 0, 0], [20, 10, 0], [0, 10, 0]], float)
    L, _ = loop_inductance(pts, np.full(4, 0.1))
    c, s = np.cos(0.7), np.sin(0.7)
    rot = np.array([[1, 0, 0], [0, c, -s], [0, s, c]])  # tilt out of the board plane
    assert loop_inductance(pts @ rot.T + 50, np.full(4, 0.1))[0] == pytest.approx(L, rel=1e-6)
    assert loop_inductance(pts[::-1], np.full(4, 0.1))[0] == pytest.approx(L, rel=1e-6)


def test_areas():
    rect = np.array([[0, 0, 0], [20, 0, 0], [20, 10, 0], [0, 10, 0]], float)
    assert vector_area(rect) == pytest.approx([0, 0, 200])
    assert top_view_area(rect) == pytest.approx(200)
    # a figure eight: the signed area cancels, the lobe sum does not
    eight = np.array([[0, 0, 0], [2, 2, 0], [2, 0, 0], [0, 2, 0]], float)
    assert vector_area(eight)[2] == pytest.approx(0)
    assert top_view_area(eight) == pytest.approx(2)
    # a loop closing vertically through the stackup (side view 10 × 1 mm)
    side = np.array([[0, 0, 1.5], [10, 0, 1.5], [10, 0, 0.5], [0, 0, 0.5]], float)
    va = vector_area(side)
    assert np.hypot(va[0], va[1]) == pytest.approx(10)


def test_path_follows_track_and_detours_round_slot(boards):
    b = boards["plane_slot"]
    res = solve_loop(b, LoopDefinition.parse("J1.1 R1.1 R1.2 J1.2"))
    a = analyze(res, b)
    sig = [p for p in a.path.points if res.segments[p.seg].net == "SIG" and p.t > 0]
    assert len(sig) > 10
    ys = np.array([p.y for p in sig if 103 < p.x < 127])
    assert np.all(np.abs(ys - 100.0) < 0.02)  # centred on the 0.5 mm track at y = 100
    widths = np.array([p.w for p in sig if 103 < p.x < 127])
    assert np.median(widths) == pytest.approx(0.5, rel=0.1)  # √12·σ of a uniform strip = its width
    # the GND return passes below the slot end (y > 108) where it crosses x = 115
    gnd = np.array([[p.x, p.y, p.z] for p in a.path.points if res.segments[p.seg].net == "GND"])
    near = gnd[np.abs(gnd[:, 0] - 115) < 2]
    assert len(near) and near[:, 1].min() > 108
    assert near[:, 2].max() < 0.1  # on B.Cu


def test_buck_good_has_smaller_loop(boards):
    lp = LoopDefinition.parse(BUCK_LOOPS["hot"])
    good = analyze(solve_loop(boards["buck_good"], lp), boards["buck_good"])
    bad = analyze(solve_loop(boards["buck_bad"], lp), boards["buck_bad"])
    assert good.area_top_mm2 * 2 < bad.area_top_mm2
    assert good.l_geom_nh * 2 < bad.l_geom_nh
    # buck_good returns through the plane right under the top layer: small vertical loop;
    # buck_bad returns on the far side of a 1.6 mm board
    assert good.area_vertical_mm2 < bad.area_vertical_mm2
    for a in (good, bad):
        assert sum(s.l_nh for s in a.segments) == pytest.approx(a.l_geom_nh, rel=1e-6)


def test_package_inductance_is_added(boards):
    b = boards["buck_good"]
    lp = LoopDefinition.parse(BUCK_LOOPS["hot"])
    base = analyze(solve_loop(b, lp), b)
    lp2 = LoopDefinition.from_json({**lp.to_json(), "components": {"Q1": {"l_pkg_nh": 0.5},
                                                                  "C1": {"l_pkg_nh": 1.0}, "C2": {"l_pkg_nh": 1.0}}})
    with_pkg = analyze(solve_loop(b, lp2), b)
    assert with_pkg.l_pkg_nh == pytest.approx(0.5 + 0.5)  # Q1 + (C1 ∥ C2)
    assert with_pkg.l_total_nh == pytest.approx(base.l_geom_nh + 1.0, rel=1e-3)  # iterative solve
