"""FastHenry backend: model export (checked against the DC solver), result parsing, and — when
FastHenry is installed — real runs."""

from __future__ import annotations

import math
import os
import re
import sys

import numpy as np
import pytest

from loopviz.assumptions import SolverSettings
from loopviz.hf import fasthenry as fh
from loopviz.hf.fasthenry import HFSettings, analyze_hf, build_model, find_fasthenry, parse_zc
from loopviz.model.loop import LoopDefinition as LD
from loopviz.solver.dc import solve_loop
from loopviz.synth.boards import BUCK_LOOPS

HAVE_FH = find_fasthenry() is not None


@pytest.mark.parametrize("name", ["buck_good", "buck_bad"])
@pytest.mark.parametrize("key", ["hot", "on", "off"])
def test_model_dc_resistance_equals_dc_solver(boards, name, key):
    """Same cell size and window: the exported segment mesh is the DC network, so its DC
    resistance must equal the DC solver's (checks nodes, widths, vias, pads, components, port)."""
    b = boards[name]
    m = build_model(b, [LD.parse(BUCK_LOOPS[key])], HFSettings(cell_mm=0.5, window_margin_mm=5))
    dc = solve_loop(b, LD.parse(BUCK_LOOPS[key]), SolverSettings(cell_mm=0.5, window_margin_mm=5))
    assert m.dc_resistance()[0, 0] * 1e3 == pytest.approx(dc.total_copper_r_mohm, rel=1e-6)


def test_two_port_hot_combination_is_the_hot_loop(boards):
    """Ports along each loop: Z11 + Z22 − 2·Z12 drives exactly the switched current, so at DC it
    equals the directly defined hot loop (C1/C2 → Q1 → Q2 → back)."""
    b = boards["buck_good"]
    hs = HFSettings(cell_mm=0.5)
    sw = build_model(b, [LD.parse(BUCK_LOOPS["on"], "on"), LD.parse(BUCK_LOOPS["off"], "off")], hs)
    R = sw.dc_resistance()
    assert R.shape == (2, 2) and R[0, 1] == pytest.approx(R[1, 0], rel=1e-9)
    direct = build_model(b, [LD.parse(BUCK_LOOPS["hot"])], hs).dc_resistance()[0, 0]
    assert R[0, 0] + R[1, 1] - 2 * R[0, 1] == pytest.approx(direct, rel=0.02)
    assert [p[2] for p in sw.ports] == ["on", "off"]


def test_inp_is_consistent(boards):
    m = build_model(boards["buck_good"], [LD.parse(BUCK_LOOPS["hot"])], HFSettings(cell_mm=0.5, freq_hz=10e6))
    text = m.to_inp()
    lines = text.splitlines()
    assert ".units mm" in lines and lines[-1] == ".end"
    assert re.search(r"^\.freq fmin=1e\+07 fmax=1e\+07", text, re.M)
    defined = {ln.split()[0] for ln in lines if ln.startswith(("N", "V"))}
    for ln in lines:
        if ln.startswith("E"):
            n1, n2 = ln.split()[1:3]
            assert n1 in defined and n2 in defined
        if ln.startswith((".equiv", ".external")):
            assert all(n in defined for n in ln.split()[1:3])
    assert sum(ln.startswith(".external") for ln in lines) == 1
    # 35 µm foil, δ(10 MHz) ≈ 21 µm → 2 filaments through the thickness
    assert m.nhinc == math.ceil(0.035 / fh.skin_depth_mm(10e6, 5.8e7))


ZC = """Row 1:  on  from N0_1_2 to N0_3_4
Row 2:  off  from N1_1_1 to N1_2_2
Impedance matrix for frequency = 5e+07 2 x 2
   0.00512   +5.4e+00j     0.0011   +3.1e+00j
   0.0011   +3.1e+00j     .004   -1.0e-01j
"""


def test_parse_zc():
    (f, z), = parse_zc(ZC)
    assert f == 5e7
    assert z[0, 0] == pytest.approx(0.00512 + 5.4j)
    assert z[1, 1] == pytest.approx(0.004 - 0.1j)
    with pytest.raises(ValueError):
        parse_zc("nothing here")


def test_analyze_hf_with_fake_solver(boards, monkeypatch, tmp_path):
    """The run/parse/combine path, with subprocess replaced by a fake that writes Zc.mat."""
    calls = []

    def fake_run(cmd, cwd, **kw):
        calls.append((cmd, cwd))
        assert open(os.path.join(cwd, cmd[1])).read().startswith("* ")
        with open(os.path.join(cwd, "Zc.mat"), "w") as f:
            f.write(ZC)

        class P:
            returncode, stdout, stderr = 0, "ok", ""
        return P()

    monkeypatch.setattr(fh.subprocess, "run", fake_run)
    hs = HFSettings(cell_mm=0.5, executable=sys.executable)
    r = analyze_hf(boards["buck_good"], [LD.parse(BUCK_LOOPS["on"], "on"), LD.parse(BUCK_LOOPS["off"], "off")], hs)
    w = 2 * math.pi * 5e7
    assert r.kind == "switching" and len(calls) == 1
    assert r.l_nh == pytest.approx((5.4 - 0.1 - 2 * 3.1) / w * 1e9)
    assert r.m_nh == pytest.approx(3.1 / w * 1e9)
    assert r.port_l_nh[0] == pytest.approx(5.4 / w * 1e9)
    assert any("negative" in x for x in r.warnings)  # this made-up matrix has L_hot < 0
    j = r.to_json()
    assert j["mode"] == "fasthenry@5e+07Hz" and np.array(j["z_ohm"]).shape == (2, 2, 2)


def test_missing_fasthenry_is_a_clear_error(boards, monkeypatch):
    monkeypatch.setattr(fh, "find_fasthenry", lambda explicit=None: None)
    with pytest.raises(fh.LoopError, match="FastHenry not found"):
        analyze_hf(boards["buck_good"], [LD.parse(BUCK_LOOPS["hot"])])


@pytest.mark.skipif(not HAVE_FH, reason="FastHenry not installed")
def test_real_fasthenry_good_vs_bad(boards):
    hs = HFSettings(cell_mm=0.5, freq_hz=50e6)
    res = {}
    for name in ("buck_good", "buck_bad"):
        on, off = LD.parse(BUCK_LOOPS["on"], "on"), LD.parse(BUCK_LOOPS["off"], "off")
        res[name] = analyze_hf(boards[name], [on, off], hs)
    g, b = res["buck_good"], res["buck_bad"]
    assert 0 < g.l_nh < b.l_nh
    assert g.r_mohm > g.r_dc_model_mohm  # skin effect raises R
    single = analyze_hf(boards["buck_good"], [LD.parse(BUCK_LOOPS["hot"])], hs)
    assert single.l_nh == pytest.approx(g.l_nh, rel=0.1)  # direct hot loop vs on − off
