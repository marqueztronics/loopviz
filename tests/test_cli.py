"""``loopviz analyze`` end to end."""

from __future__ import annotations

import json

from typer.testing import CliRunner

from loopviz.cli import app
from loopviz.synth.boards import BUCK_LOOPS


def test_analyze_writes_json_and_pngs(synth_dir, tmp_path):
    out = tmp_path / "rep"
    r = CliRunner().invoke(app, ["analyze", str(synth_dir / "buck_good.kicad_pcb"), "--pads", BUCK_LOOPS["hot"],
                                 "--name", "hot", "-o", str(out), "--cell", "0.1"])
    assert r.exit_code == 0, r.output
    assert "loop inductance" in r.output
    d = json.loads((out / "hot.json").read_text(encoding="utf-8"))
    sm = d["summary"]
    assert sm["loop_inductance_nh"] > 0 and sm["area_top_mm2"] > 0 and sm["copper_resistance_mohm"] > 0
    assert d["geometry"]["path"] and d["assumptions"]
    assert all("png" not in L for L in d["layers"])
    assert (out / "hot_F_Cu.png").stat().st_size > 1000
    assert (out / "hot_cross_section.png").stat().st_size > 1000


def test_analyze_loop_file_and_errors(synth_dir, tmp_path):
    lf = tmp_path / "hot.loop.json"
    lf.write_text(json.dumps({"name": "from file", "pads": BUCK_LOOPS["hot"], "components": {}}), encoding="utf-8")
    r = CliRunner().invoke(app, ["analyze", str(synth_dir / "buck_good.kicad_pcb"), "--loop", str(lf),
                                 "-o", str(tmp_path), "--no-png", "--cell", "0.1"])
    assert r.exit_code == 0, r.output
    assert (tmp_path / "from_file.json").exists()
    bad = CliRunner().invoke(app, ["analyze", str(synth_dir / "buck_good.kicad_pcb"), "--pads", "Q1.D Q2.S",
                                   "-o", str(tmp_path)])
    assert bad.exit_code == 2


def test_analyze_switching_and_compare(synth_dir, tmp_path):
    out = tmp_path / "cmp"
    for b in ("buck_good", "buck_bad"):
        r = CliRunner().invoke(app, ["analyze", str(synth_dir / f"{b}.kicad_pcb"), "--on", BUCK_LOOPS["on"],
                                     "--off", BUCK_LOOPS["off"], "--name", b, "-o", str(out), "--cell", "0.1"])
        assert r.exit_code == 0, r.output
        assert "hot-loop inductance" in r.output
    good = json.loads((out / "buck_good.json").read_text(encoding="utf-8"))
    sm = good["summary"]
    assert sm["kind"] == "switching"
    assert sorted(sm["shared_components"]) == ["C3", "L1"]
    l_hot = sm["on_loop_inductance_nh"] + sm["off_loop_inductance_nh"] - 2 * sm["mutual_on_off_nh"]
    assert abs(sm["loop_inductance_geometric_nh"] - l_hot) < 1e-6 * max(1.0, l_hot)
    assert (out / "buck_good_hot_F_Cu.png").exists() and (out / "buck_good_on_cross_section.png").exists()

    md = tmp_path / "cmp.md"
    r = CliRunner().invoke(app, ["compare", str(out / "buck_good.json"), str(out / "buck_bad.json"), "--md", str(md)])
    assert r.exit_code == 0, r.output
    assert "buck_good" in r.output and "buck_bad" in r.output
    row = next(line for line in md.read_text(encoding="utf-8").splitlines() if line.startswith("| Loop inductance"))
    assert "(+" in row  # the bad layout's hot loop is larger


def test_compare_rejects_bad_input(tmp_path):
    f = tmp_path / "x.json"
    f.write_text("{}", encoding="utf-8")
    r = CliRunner().invoke(app, ["compare", str(f), str(f)])
    assert r.exit_code == 2
    r = CliRunner().invoke(app, ["analyze", "nope.kicad_pcb", "--on", "A.1 B.1"])
    assert r.exit_code != 0
