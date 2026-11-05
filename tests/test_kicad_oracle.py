"""Cross-checks against a real KiCad installation (skipped when KiCad is absent).

* Our parser vs KiCad's own ``pcbnew`` Python module: pad positions, nets, copper area.
* Our synthetic boards open in ``kicad-cli`` and pass DRC connectivity/clearance checks
  after KiCad refills the zones itself.
"""

from __future__ import annotations

import json
import math
import subprocess
from collections import defaultdict
from pathlib import Path

import pytest

from loopviz.io.base import load_board

pytestmark = pytest.mark.kicad
HERE = Path(__file__).parent


def _exe(bin_dir: Path, name: str) -> Path:
    p = bin_dir / (name + ".exe")
    return p if p.exists() else bin_dir / name


def _demo_boards(bin_dir: Path) -> list[Path]:
    share = bin_dir.parent / "share" / "kicad" / "demos"
    picks = ["pic_programmer", "stickhub", "video", "cm5_minima"]
    out = []
    for p in picks:
        out += sorted((share / p).glob("*.kicad_pcb"))[:1]
    return out


def test_pads_match_pcbnew(kicad_bin, synth_dir):
    py = _exe(kicad_bin, "python")
    if not py.exists():
        pytest.skip("KiCad bundled python not found")
    files = _demo_boards(kicad_bin) + [synth_dir / "buck_good.kicad_pcb"]
    checked = 0
    for f in files:
        res = subprocess.run(
            [str(py), str(HERE / "oracle" / "dump_pcbnew.py"), str(f)],
            capture_output=True, text=True, check=True,
        )
        ref = json.loads(res.stdout)
        board = load_board(f)
        assert sorted(ref["layers"]) == sorted(board.copper_layers), f
        mine = defaultdict(list)
        for p in board.pads():
            mine[(p.ref, p.number)].append(p)
        area_mismatch = 0
        for r in ref["pads"]:
            cands = mine[(r["ref"], r["num"])]
            assert cands, f"{f.name}: pad {r['ref']}.{r['num']} missing"
            p = min(cands, key=lambda p: math.hypot(p.x - r["x"], p.y - r["y"]))
            assert math.hypot(p.x - r["x"], p.y - r["y"]) < 1e-3, (f.name, r)
            assert p.net == r["net"], (f.name, r)
            if r["area"] and abs(p.geom.area - r["area"]) / r["area"] > 0.02:
                area_mismatch += 1  # e.g. per-layer padstacks (not modelled yet)
            checked += 1
        assert area_mismatch <= max(2, len(ref["pads"]) // 200), f
        assert len(ref["vias"]) == len(board.vias)
    assert checked > 1000


@pytest.mark.parametrize("name", ["straight_strip", "l_strip", "plane_slot", "buck_good", "buck_bad"])
def test_synthetic_board_passes_kicad_drc(kicad_bin, synth_dir, tmp_path, name):
    out = tmp_path / "drc.json"
    subprocess.run(
        [str(_exe(kicad_bin, "kicad-cli")), "pcb", "drc", "--refill-zones", "--format", "json",
         "-o", str(out), str(synth_dir / f"{name}.kicad_pcb")],
        capture_output=True, check=True,
    )
    rep = json.loads(out.read_text(encoding="utf-8"))
    serious = [v for v in rep["violations"] if v["type"] not in ("lib_footprint_issues", "silk_over_copper")]
    assert serious == []
    assert rep["unconnected_items"] == []
