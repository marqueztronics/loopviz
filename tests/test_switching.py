"""On/off-state loops and the hot loop as their difference."""

from __future__ import annotations

import numpy as np
import pytest

from loopviz.assumptions import SolverSettings
from loopviz.loop.analysis import analyze
from loopviz.loop.switching import analyze_switching
from loopviz.model.loop import LoopDefinition
from loopviz.solver.dc import solve_loop, solve_loops
from loopviz.synth.boards import BUCK_LOOPS

ON1 = "C1.1 Q1.D Q1.S L1.2 L1.1 C3.1 C3.2 C1.2"  # single input cap: every component carries exactly I
HOT1 = "C1.1 Q1.D Q1.S Q2.D Q2.S C1.2"


def test_hot_equals_on_minus_off_exactly(boards):
    """Linearity: with series loops (no parallel branches) the on − off field must equal a direct
    solve of the hot loop on the same network."""
    b = boards["buck_good"]
    on, off, hot = solve_loops(b, [LoopDefinition.parse(x) for x in (ON1, BUCK_LOOPS["off"], HOT1)])
    assert on.network is off.network is hot.network
    diff = on.solution.link_current - off.solution.link_current
    I = on.settings.current_a
    assert np.abs(diff - hot.solution.link_current).max() < 1e-7 * I
    # nothing flows in the inductor's or output cap's copper in the difference (VOUT net)
    vout = on.network.nets.index("VOUT")
    face = [L.link_x[(L.net[:, :-1] == vout) & (L.link_x >= 0)] for L in on.network.layers]
    ids = np.concatenate(face)
    assert np.abs(diff[ids]).max() < 1e-7 * I
    assert np.abs(on.solution.link_current[ids]).max() > 0.01 * I


def test_switching_buck_good_vs_bad(boards):
    out = {}
    for name in ("buck_good", "buck_bad"):
        b = boards[name]
        sw = analyze_switching(b, LoopDefinition.parse(BUCK_LOOPS["on"], "on"),
                               LoopDefinition.parse(BUCK_LOOPS["off"], "off"))
        assert sw.shared_components == ["C3", "L1"]
        assert sw.hot_components == ["C1", "C2", "Q1", "Q2"]
        assert sw.l_hot_geom_nh == pytest.approx(sw.on_a.l_geom_nh + sw.off_a.l_geom_nh - 2 * sw.m_on_off_nh)
        assert 0 < sw.l_hot_geom_nh < min(sw.on_a.l_geom_nh, sw.on_a.l_geom_nh + sw.off_a.l_geom_nh)
        # close to an explicitly drawn hot loop (not equal: parallel caps split differently, and the
        # inductor/output-cap pads are equipotential nodes in the shared network)
        direct = analyze(solve_loop(b, LoopDefinition.parse(BUCK_LOOPS["hot"])), b)
        assert sw.l_hot_geom_nh == pytest.approx(direct.l_geom_nh, rel=0.15)
        out[name] = sw
    assert out["buck_good"].l_hot_nh * 2 < out["buck_bad"].l_hot_nh
    assert out["buck_good"].area_hot_top_mm2 < out["buck_bad"].area_hot_top_mm2


def test_amg_path_matches_direct(boards):
    b = boards["plane_slot"]
    lp = LoopDefinition.parse("J1.1 R1.1 R1.2 J1.2")
    d = solve_loop(b, lp, SolverSettings(direct_max_unknowns=10**9))
    a = solve_loop(b, lp, SolverSettings(direct_max_unknowns=1000))
    assert "AMG" in a.solution.stats.method and "direct" in d.solution.stats.method
    assert a.total_copper_r_mohm == pytest.approx(d.total_copper_r_mohm, rel=1e-6)


def test_shared_components_carry_the_loop_current_in_both_states(boards):
    """L1 and C3 are in both loops (their pads are shared terminals): each state's branch current
    through them is the whole loop current, not 0 (the off-loop's terminal is a merged copy)."""
    sw = analyze_switching(boards["buck_good"], LoopDefinition.parse(BUCK_LOOPS["on"], "on"),
                           LoopDefinition.parse(BUCK_LOOPS["off"], "off"))
    for res in (sw.on, sw.off):
        for seg in res.segments:
            if seg.kind == "component":
                assert sum(b.share for b in seg.branches) == pytest.approx(1.0, abs=1e-6), (res.loop.name, seg.refs)
