"""FastHenry backend: model export (checked against the DC solver), result parsing, and — when
FastHenry is installed — real runs."""

from __future__ import annotations

import math
import os
import re
import sys
import time

import numpy as np
import pytest

from loopviz.assumptions import SolverSettings
from loopviz.hf import fasthenry as fh
from loopviz.hf.fasthenry import HFSettings, analyze_hf, build_model, find_fasthenry, parse_zc
from loopviz.model.loop import LoopDefinition as LD
from loopviz.solver.dc import LoopError, solve_loop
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


def test_pad_smaller_than_the_cell_is_named(boards):
    # a cell much coarser than the pads: a port pad's only cell goes to a neighbouring net
    loops = [LD.parse(BUCK_LOOPS["on"], "on"), LD.parse(BUCK_LOOPS["off"], "off")]
    with pytest.raises(LoopError, match=r"Q2\.D: no copper cell of its own in the 3 mm HF mesh.*smaller HF cell"):
        build_model(boards["buck_good"], loops, HFSettings(cell_mm=3.0))


def test_inp_is_consistent(boards):
    m = build_model(boards["buck_good"], [LD.parse(BUCK_LOOPS["hot"])], HFSettings(cell_mm=0.5, freq_hz=10e6))
    text = m.to_inp()
    lines = text.splitlines()
    assert ".units mm" in lines and lines[-1] == ".end"
    assert re.search(r"^\.freq fmin=1e\+07 fmax=1e\+07", text, re.M)
    defined = {ln.split()[0] for ln in lines if ln.startswith("N")}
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


# A stand-in for the FastHenry binary: prints a FastHenry-like log (GMRES iterations without a
# newline, as the real one does) and writes Zc.mat for the number of ports in loop.inp.
# With FAKE_FH_SLEEP set it hangs inside the "preconditioner", for the cancel test.
FAKE_FH = r"""
import os, sys, time
inp = open("loop.inp").read()
if not inp.startswith("* "):
    sys.exit("not a loopviz model")
n = inp.count(".external")
out = sys.stdout
out.write("Total number of filaments: 1234\nForming sparse matrix preconditioner..\n"); out.flush()
time.sleep(float(os.environ.get("FAKE_FH_SLEEP", "0")))
for k in range(n):
    out.write(f"conductor {k} from node n0_1_1\nCalling gmres...\n1 2 3 ")
    out.flush()
    time.sleep(0.05)
    out.write("4 5\n")
out.write("All impedance matrices dumped to file Zc.mat\n")
z1 = "Impedance matrix for frequency = 5e+07 1 x 1\n 0.002 +3.0e+00j\n"
open("Zc.mat", "w").write(z1 if n == 1 else os.environ["FAKE_ZC2"])
"""


@pytest.fixture
def fake_fasthenry(monkeypatch, tmp_path):
    """FastHenry 'installed' (the Python interpreter stands in for the binary), running FAKE_FH."""
    script = tmp_path / "fake_fasthenry.py"
    script.write_text(FAKE_FH)
    monkeypatch.setenv("LOOPVIZ_FASTHENRY", sys.executable)
    monkeypatch.setenv("FAKE_ZC2", ZC)
    monkeypatch.setattr(fh, "_command", lambda exe, work: [sys.executable, str(script)])


def test_analyze_hf_with_fake_solver(boards, fake_fasthenry):
    """The run/parse/combine path, with progress read from the streamed log."""
    seen = []
    hs = HFSettings(cell_mm=0.5)
    r = analyze_hf(boards["buck_good"], [LD.parse(BUCK_LOOPS["on"], "on"), LD.parse(BUCK_LOOPS["off"], "off")], hs,
                   on_progress=lambda p: seen.append((p["steps"][p["step"]], p["detail"])))
    w = 2 * math.pi * 5e7
    assert r.kind == "switching"
    assert r.l_nh == pytest.approx((5.4 - 0.1 - 2 * 3.1) / w * 1e9)
    assert r.m_nh == pytest.approx(3.1 / w * 1e9)
    assert r.port_l_nh[0] == pytest.approx(5.4 / w * 1e9)
    assert any("negative" in x for x in r.warnings)  # this made-up matrix has L_hot < 0
    j = r.to_json()
    assert j["mode"] == "fasthenry@5e+07Hz" and np.array(j["z_ohm"]).shape == (2, 2, 2)
    steps = [s for s, _ in seen]
    order = ["Build the model", "FastHenry setup", "Preconditioner", "Solve on-state port",
             "Solve off-state port", "Read results"]
    assert sorted(set(steps), key=steps.index) == order  # every step, in order
    assert ("Solve off-state port", "GMRES iteration 5") in seen


def test_progress_from_chunked_log():
    """Log text can arrive in any pieces; iterations count up live, and the time left is
    estimated once a port's solve has been timed."""
    seen = []
    p = fh.HFProgress(["on", "off"], lambda s: seen.append(s))
    log = ("Total number of filaments: 99\nForming sparse matrix pre", "conditioner..\nconductor 0 from node a\n",
           "Calling gmres...\n1 2 ", "3 4\nconductor 1 from node b\nCalling gmres...\n1 ")
    for chunk in log:
        p.feed(chunk)
    assert [s["detail"] for s in seen if s["step"] == 3][-1] == "GMRES iteration 4"
    assert p.steps[p.step] == "Solve off-state port" and p.detail == "GMRES iteration 1"
    assert p.eta_s() is not None and seen[0]["eta_s"] is None
    p.feed("2\nAll impedance matrices dumped to file Zc.mat\n")
    assert p.steps[p.step] == "Read results" and p.eta_s() is None


def test_cancel_stops_the_run(boards, fake_fasthenry, monkeypatch):
    import threading
    import time

    monkeypatch.setenv("FAKE_FH_SLEEP", "60")
    cancel = threading.Event()

    def on_progress(p):
        if p["steps"][p["step"]] == "Preconditioner":
            cancel.set()

    t0 = time.perf_counter()
    with pytest.raises(fh.HFCancelled):
        analyze_hf(boards["buck_good"], [LD.parse(BUCK_LOOPS["hot"])], HFSettings(cell_mm=0.5),
                   on_progress=on_progress, cancel=cancel)
    assert time.perf_counter() - t0 < 30


def test_missing_fasthenry_is_a_clear_error(boards, monkeypatch):
    monkeypatch.setattr(fh, "find_fasthenry", lambda explicit=None: None)
    with pytest.raises(fh.LoopError, match="FastHenry not found"):
        analyze_hf(boards["buck_good"], [LD.parse(BUCK_LOOPS["hot"])])


@pytest.mark.skipif(not HAVE_FH, reason="FastHenry not installed")
def test_real_fasthenry_good_vs_bad(boards):
    hs = HFSettings(cell_mm=1.0, freq_hz=50e6, nhinc=2)  # coarse: a real run takes a while
    res = {}
    for name in ("buck_good", "buck_bad"):
        on, off = LD.parse(BUCK_LOOPS["on"], "on"), LD.parse(BUCK_LOOPS["off"], "off")
        res[name] = analyze_hf(boards[name], [on, off], hs)
    g, b = res["buck_good"], res["buck_bad"]
    assert 0 < g.l_nh < b.l_nh
    assert g.r_mohm > g.r_dc_model_mohm  # skin effect raises R
    single = analyze_hf(boards["buck_good"], [LD.parse(BUCK_LOOPS["hot"])], hs)
    assert single.l_nh == pytest.approx(g.l_nh, rel=0.1)  # direct hot loop vs on − off
    assert set(g.views["views"]) == {"on", "off", "hot"} and set(single.views["views"]) == {"loop"}


def test_filament_fractions():
    assert fh.filament_fractions(1) == pytest.approx([1])
    assert fh.filament_fractions(4) == pytest.approx(np.array([1, 2, 2, 1]) / 6)
    assert fh.filament_fractions(5) == pytest.approx(np.array([1, 2, 4, 2, 1]) / 10)


@pytest.mark.skipif(not HAVE_FH, reason="FastHenry not installed")
def test_real_fasthenry_current_views(boards):
    """FastHenry's filament currents, read back per segment, are a proper current field: KCL holds
    at every inner node, each port's current equals its admittance column, and the HF loop is
    the DC loop's direction with a tighter return (smaller area)."""
    from loopviz.hf.views import hf_views
    from loopviz.loop.switching import analyze_switching

    b = boards["buck_good"]
    loops = [LD.parse(BUCK_LOOPS["on"], "on"), LD.parse(BUCK_LOOPS["off"], "off")]
    m = build_model(b, loops, HFSettings(cell_mm=1.0, nhinc=2))
    run = fh.run_model(m, find_fasthenry())
    assert run.seg_currents is not None and run.seg_currents.shape == (2, len(m.segments))

    # KCL on FastHenry's own nodes (.equiv groups merged); net inflow at the ports = -Y columns
    names = {n: i for i, n in enumerate(m.nodes)}
    parent = list(range(len(names)))

    def find(i):
        while parent[i] != i:
            i = parent[i]
        return i

    for grp in m.equivs:
        for x in grp[1:]:
            parent[find(names[x])] = find(names[grp[0]])
    root = np.array([find(i) for i in range(len(names))])
    a = root[[names[x.n1] for x in m.segments]]
    bb = root[[names[x.n2] for x in m.segments]]
    y = np.linalg.inv(run.z)
    port_nodes = {root[names[p]]: (k, 1) for k, (p, _, _) in enumerate(m.ports)}
    port_nodes |= {root[names[q]]: (k, -1) for k, (_, q, _) in enumerate(m.ports)}
    for k in range(2):
        inflow = np.zeros(len(names), complex)
        np.add.at(inflow, a, -run.seg_currents[k])
        np.add.at(inflow, bb, run.seg_currents[k])
        inner = [i for i in set(root.tolist()) if i not in port_nodes]
        assert np.abs(inflow[inner]).max() < 1e-3 * np.abs(run.seg_currents[k]).max()
        for node, (port, sign) in port_nodes.items():
            assert inflow[node] == pytest.approx(-sign * y[port, k], rel=1e-3, abs=1e-6)

    hv = hf_views(b, loops, m, run)
    sw = analyze_switching(b, *loops)
    on, off, hot = (hv.views[k] for k in ("on", "off", "hot"))
    assert hot.solution.link_current == pytest.approx(on.solution.link_current - off.solution.link_current)
    for k, dc_a in (("on", sw.on_a), ("off", sw.off_a)):
        v = hv.views[k]
        assert v.quadrature < 0.2
        # currents along the loop: every component carries the whole loop current
        for seg in v.res.segments:
            if seg.kind == "component":
                assert sum(x.share for x in seg.branches) == pytest.approx(1.0, abs=0.02), seg.refs
        assert v.analysis.area_top_mm2 < dc_a.area_top_mm2
    assert hv.area_hot_top_mm2 < sw.area_hot_top_mm2


def test_server_hf_endpoint(synth_dir, fake_fasthenry):
    from fastapi.testclient import TestClient

    from loopviz.server.app import create_app

    c = TestClient(create_app([synth_dir / "buck_good.kicad_pcb"]))
    assert c.get("/api/capabilities").json()["fasthenry"] == sys.executable
    r = c.post("/api/boards/a/hf", json={"loops": [{"pads": BUCK_LOOPS["hot"]}], "freq_hz": 5e7})
    assert r.status_code == 200, r.text
    jid = r.json()["job"]
    for _ in range(300):
        st = c.get(f"/api/hf/{jid}").json()
        if st["state"] != "running":
            break
        time.sleep(0.1)
    assert st["state"] == "done", st
    assert st["progress"]["steps"][st["progress"]["step"]] == "Read results"
    d = st["result"]
    assert d["kind"] == "loop" and d["l_nh"] == pytest.approx(3.0 / (2 * math.pi * 5e7) * 1e9)
    assert c.get("/api/hf/nope").status_code == 404
    bad = c.post("/api/boards/a/hf", json={"loops": [{"pads": "Q1.D Q2.S"}]})
    assert bad.status_code == 422


def test_cli_hf_export_and_analyze_hf(synth_dir, tmp_path, fake_fasthenry):
    from typer.testing import CliRunner

    from loopviz.cli import app

    board = str(synth_dir / "buck_good.kicad_pcb")
    inp = tmp_path / "sw.inp"
    r = CliRunner().invoke(app, ["hf-export", board, "--on", BUCK_LOOPS["on"], "--off", BUCK_LOOPS["off"],
                                 "-o", str(inp)])
    assert r.exit_code == 0, r.output
    assert inp.read_text().count(".external") == 2
    r = CliRunner().invoke(app, ["analyze", board, "--pads", BUCK_LOOPS["hot"], "--hf", "--no-png",
                                 "-o", str(tmp_path), "--name", "hot", "--cell", "0.1"])
    assert r.exit_code == 0, r.output
    assert "HF loop inductance" in r.output
    import json
    d = json.loads((tmp_path / "hot.json").read_text(encoding="utf-8"))
    assert d["summary"]["hf_loop_inductance_nh"] > 0 and d["hf"]["mode"].startswith("fasthenry@")


@pytest.mark.skipif(os.name != "nt", reason="FastHenry2.exe automation is Windows-only")
def test_fasthenry2_is_driven_through_automation(tmp_path):
    exe = r"C:\Program Files (x86)\FastFieldSolvers\FastHenry2\FastHenry2.exe"
    assert fh.is_automation_binary(exe) and not fh.is_automation_binary(r"C:\tools\fasthenry.exe")
    cmd = fh._command(exe, str(tmp_path))
    assert cmd[0] == "powershell.exe" and cmd[cmd.index("-StopFile") + 1].endswith("stop")
    assert cmd[cmd.index("-Options") + 1] == "-p seg -d grids"  # fast preconditioner, filament currents
    assert fh._command(r"C:\tools\fasthenry.exe", str(tmp_path))[1:] == ["loop.inp", "-p", "seg", "-d", "grids"]
    script = (tmp_path / "run_fasthenry2.ps1").read_text()
    assert "FastHenry2.Document" in script and "IsRunning()" in script  # a method, not a property
    assert "SetLogCallback" in script and "Stop()" in script and "$Options" in script
