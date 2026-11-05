"""DC solver validation against analytic cases and physical invariants."""

from __future__ import annotations

import math

import numpy as np
import pytest
from shapely.geometry import box

from loopviz.assumptions import SolverSettings
from loopviz.io.base import load_board
from loopviz.model.loop import LoopDefinition
from loopviz.solver.dc import LoopError, solve_loop, solve_two_terminal
from loopviz.solver.fields import layer_fields, line_current
from loopviz.solver.network import BARREL
from loopviz.synth.boards import BUCK_LOOPS, TWO_LAYER
from loopviz.synth.builder import BoardBuilder, PadSpec

SIGMA_T = 5.8e7 * 35e-6  # S per square for 35 µm copper
L_CORNER_SQUARES = 0.559  # classic value for the corner square of an L bend of equal widths


def test_straight_strip_exact(boards):
    # 26 mm between pad edges, 2 mm wide -> 13 squares
    for h in (0.1, 0.05):
        R, _, sol = solve_two_terminal(boards["straight_strip"], ["TP1.1"], ["TP2.1"], SolverSettings(cell_mm=h))
        assert R == pytest.approx(13 / SIGMA_T, rel=1e-6)
        assert sol.stats.residual < 1e-9


def test_off_grid_strip_within_half_percent(boards):
    # a cell size that does not divide the geometry: fill fractions must keep the error small
    R, _, _ = solve_two_terminal(boards["straight_strip"], ["TP1.1"], ["TP2.1"], SolverSettings(cell_mm=0.073))
    assert R == pytest.approx(13 / SIGMA_T, rel=5e-3)


def test_l_bend_corner_squares_and_convergence(boards):
    vals = []
    for h in (0.1, 0.05):
        R, _, _ = solve_two_terminal(boards["l_strip"], ["TP1.1"], ["TP2.1"], SolverSettings(cell_mm=h))
        vals.append(R * SIGMA_T - 16.0)  # two straight arms of 8 squares each
    assert vals[1] == pytest.approx(L_CORNER_SQUARES, abs=0.005)
    assert abs(vals[1] - L_CORNER_SQUARES) < abs(vals[0] - L_CORNER_SQUARES)  # converges


def _via_board(n_vias: int) -> BoardBuilder:
    """Strip on F.Cu to a via field, strip on B.Cu back out."""
    b = BoardBuilder(**TWO_LAYER, outline=(95, 95, 135, 105), title=f"vias{n_vias}")
    b.zone("SIG", "F.Cu", box(100, 99, 116, 101))
    b.zone("SIG", "B.Cu", box(114, 99, 130, 101))
    b.footprint("TP1", "TP", 101, 100, [PadSpec("1", 0, 0, 2, 2, "SIG")])
    # through-hole pad so it reaches the B.Cu strip
    b.footprint("TP2", "TP", 129, 100, [PadSpec("1", 0, 0, 2, 2, "SIG", kind="thru_hole", drill=0.8)])
    b.footprint("TP3", "TPB", 120, 103, [PadSpec("1", 0, 0, 1, 1, "X")])  # unrelated net
    for k in range(n_vias):
        b.via(115, 99.5 + k * 1.0 / max(n_vias - 1, 1) if n_vias > 1 else 100, "SIG", size=0.5, drill=0.3)
    return b


def _load(builder: BoardBuilder, tmp_path):
    p = tmp_path / f"{builder.title}.kicad_pcb"
    p.write_text(builder.build())
    return load_board(p)


def test_via_barrel_resistance_and_parallel_vias(tmp_path):
    s = SolverSettings(cell_mm=0.05)
    r = 0.15
    a = math.pi * (r**2 - (r - 0.025) ** 2) * 1e-6
    dz = (1.53 + 0.035) * 1e-3
    r_barrel = dz / (5.8e7 * a)
    R1, net1, sol1 = solve_two_terminal(_load(_via_board(1), tmp_path), ["TP1.1"], ["TP2.1"], s)
    R2, _, _ = solve_two_terminal(_load(_via_board(2), tmp_path), ["TP1.1"], ["TP2.1"], s)
    # every amp passes through the single barrel
    barrels = np.flatnonzero(net1.kind == BARREL)
    assert len(barrels) == 1
    assert abs(sol1.link_current[barrels[0]]) == pytest.approx(1.0, rel=1e-9)
    assert net1.g[barrels[0]] == pytest.approx(1 / r_barrel, rel=1e-9)
    # 6.5 squares on each layer (pad edge to via centre) in series with the barrel; the 2 mm
    # overlap of the strips around the via makes the exact value slightly different
    assert R1 == pytest.approx(r_barrel + 13 / SIGMA_T, rel=0.05)
    # a second via in parallel removes about half a barrel resistance
    assert R1 - R2 == pytest.approx(r_barrel / 2, rel=0.25)


def test_kcl_and_power_balance(boards):
    lp = LoopDefinition.parse(BUCK_LOOPS["hot"])
    res = solve_loop(boards["buck_good"], lp)
    net, sol = res.network, res.solution
    I = res.settings.current_a
    # Kirchhoff: net current at every free cell is zero
    out = np.zeros(net.n_nodes)
    np.add.at(out, net.a, sol.link_current)
    np.add.at(out, net.b, -sol.link_current)
    n_super = len(net.supers)
    assert np.abs(out[n_super:]).max() < 1e-8 * I
    # power dissipated in copper equals I * sum of segment voltage drops
    fin = np.isfinite(net.g)
    p_links = float((sol.link_current[fin] ** 2 / net.g[fin]).sum())
    assert p_links == pytest.approx(I**2 * res.total_copper_r_mohm * 1e-3, rel=1e-6)
    # parallel caps: branch currents add up to the loop current
    caps = next(s for s in res.segments if s.refs == ("C1", "C2"))
    assert sum(b.current_a for b in caps.branches) == pytest.approx(I, rel=1e-9)


def test_slot_forces_detour_and_symmetry(boards):
    b = boards["plane_slot"]
    res = solve_loop(b, LoopDefinition.parse("J1.1 R1.1 R1.2 J1.2"))
    f = {x.name: x for x in layer_fields(res.network, res.solution)}["B.Cu"]
    I = res.settings.current_a
    # no current in the slot, and the whole return current crosses x = 115 below the slot end
    assert line_current(f, res.network, 115.0, 90, 108) == pytest.approx(0.0, abs=1e-9)
    assert abs(line_current(f, res.network, 115.0, 108, 115)) == pytest.approx(I, rel=0.02)
    # the board is mirror-symmetric about x = 115: |J| must be too
    j = np.nan_to_num(f.j)
    assert np.allclose(j, j[:, ::-1], atol=1e-6 * np.nanmax(j))


def test_buck_good_beats_bad(boards):
    lp = LoopDefinition.parse(BUCK_LOOPS["hot"])
    good = solve_loop(boards["buck_good"], lp)
    bad = solve_loop(boards["buck_bad"], lp)
    assert good.total_copper_r_mohm * 5 < bad.total_copper_r_mohm
    # the cap closest to the switches takes the larger share
    share = {b.ref: b.share for s in good.segments for b in s.branches}
    assert share["C1"] > share["C2"]
    share = {b.ref: b.share for s in bad.segments for b in s.branches}
    assert share["C2"] > share["C1"]


def test_open_copper_is_reported(boards, tmp_path):
    b = BoardBuilder(**TWO_LAYER, outline=(95, 95, 135, 115), title="open")
    b.footprint("J1", "SRC", 100, 102, [PadSpec("1", 0, -2, 2, 2, "SIG"), PadSpec("2", 0, 2, 2, 2, "GND")])
    b.footprint("R1", "LOAD", 130, 102, [PadSpec("1", 0, -2, 2, 2, "SIG"), PadSpec("2", 0, 2, 2, 2, "GND")])
    b.track([(100, 100), (114, 100)], 0.5, "F.Cu", "SIG")  # broken signal track
    b.track([(116, 100), (130, 100)], 0.5, "F.Cu", "SIG")
    b.track([(100, 104), (130, 104)], 0.5, "F.Cu", "GND")
    with pytest.raises(LoopError, match="net SIG: no copper path"):
        solve_loop(_load(b, tmp_path), LoopDefinition.parse("J1.1 R1.1 R1.2 J1.2"))


def test_invalid_loop_is_rejected(boards):
    with pytest.raises(LoopError):
        solve_loop(boards["buck_good"], LoopDefinition.parse("Q1.D Q2.S"))


def test_solve_window_matches_whole_board(boards):
    lp = LoopDefinition.parse("J1.1 R1.1 R1.2 J1.2")
    whole = solve_loop(boards["plane_slot"], lp, SolverSettings(window_margin_mm=0))
    win = solve_loop(boards["plane_slot"], lp, SolverSettings(window_margin_mm=10))
    assert win.solution.stats.residual < 1e-8 and whole.solution.stats.residual < 1e-8
    # clipping the plane can only remove spreading room: slightly higher, never lower
    assert whole.total_copper_r_mohm <= win.total_copper_r_mohm < 1.03 * whole.total_copper_r_mohm


def test_window_falls_back_when_path_leaves_it(tmp_path):
    b = BoardBuilder(**TWO_LAYER, outline=(95, 85, 135, 110), title="detour")
    b.footprint("J1", "SRC", 100, 100, [PadSpec("1", 0, 0, 2, 2, "SIG"), PadSpec("2", 0, 4, 2, 2, "GND")])
    b.footprint("R1", "LOAD", 130, 100, [PadSpec("1", 0, 0, 2, 2, "SIG"), PadSpec("2", 0, 4, 2, 2, "GND")])
    # SIG detours 12 mm above the pads, outside a 5 mm window
    b.track([(100, 100), (100, 88), (130, 88), (130, 100)], 0.5, "F.Cu", "SIG")
    b.track([(100, 104), (130, 104)], 0.5, "F.Cu", "GND")
    res = solve_loop(_load(b, tmp_path), LoopDefinition.parse("J1.1 R1.1 R1.2 J1.2"),
                     SolverSettings(window_margin_mm=5))
    assert any("leaves the 5 mm solve window" in w for w in res.warnings)
    assert res.settings.window_margin_mm == 0
