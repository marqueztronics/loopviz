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
