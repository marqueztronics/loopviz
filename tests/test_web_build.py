"""Browser-only build: the shared request handling (loopviz.server.core, what the Pyodide worker
calls) and the site packer (scripts/pack_web.py)."""

from __future__ import annotations

import importlib.util
import io
import json
import zipfile
from pathlib import Path

import pytest

from loopviz.server.core import ApiError, Session
from loopviz.synth.boards import BUCK_LOOPS

ROOT = Path(__file__).resolve().parent.parent


def test_session_without_a_web_framework(synth_dir):
    s = Session()
    bid = s.upload((synth_dir / "buck_good.kicad_pcb").read_bytes(), "buck_good.kicad_pcb")["id"]
    assert s.list_boards()[0]["source"] == "buck_good.kicad_pcb"
    assert s.board_json(bid)["layers"]
    assert s.validate_loop(bid, BUCK_LOOPS["hot"])["ok"]
    sw = s.solve_switching(bid, {"on": {"pads": BUCK_LOOPS["on"]}, "off": {"pads": BUCK_LOOPS["off"]}})
    json.dumps(sw, allow_nan=False)  # what the worker sends must be strict JSON
    assert sw["summary"]["l_hot_nh"] > 0
    with pytest.raises(ApiError) as e:
        s.solve(bid, {"pads": "Q1.D Q2.S"})
    assert e.value.status == 422
    with pytest.raises(ApiError) as e:
        s.upload(b"(not a board", "x.kicad_pcb")
    assert e.value.status == 400
    with pytest.raises(ApiError) as e:
        s.get("zz")
    assert e.value.status == 404


def _pack_web():
    spec = importlib.util.spec_from_file_location("pack_web", ROOT / "scripts" / "pack_web.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_pack_web(tmp_path):
    pw = _pack_web()
    data = pw.package_zip()
    assert data == pw.package_zip()  # reproducible: same code, same zip name
    names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    assert "loopviz/server/core.py" in names and "loopviz/__init__.py" in names
    assert all(n.endswith(".py") and "static/" not in n for n in names)
    (tmp_path / "index.html").write_text("<html></html>")
    pw.main(tmp_path)
    m = json.loads((tmp_path / "py" / "manifest.json").read_text())
    assert (tmp_path / "py" / m["zip"]).exists()
    assert {p.name for p in (tmp_path / "examples").iterdir()} == {"buck_good.kicad_pcb", "buck_bad.kicad_pcb"}
