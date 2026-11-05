from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from loopviz.io.base import load_board
from loopviz.synth.boards import write_all


def _find_kicad_bin() -> Path | None:
    env = os.environ.get("KICAD_BIN")
    cands = [Path(env)] if env else []
    cli = shutil.which("kicad-cli")
    if cli:
        cands.append(Path(cli).parent)
    cands += sorted(Path("C:/Program Files/KiCad").glob("*/bin"), reverse=True)
    cands += [Path("/usr/bin"), Path("/Applications/KiCad/KiCad.app/Contents/MacOS")]
    for c in cands:
        if (c / "kicad-cli").exists() or (c / "kicad-cli.exe").exists():
            return c
    return None


KICAD_BIN = _find_kicad_bin()


@pytest.fixture(scope="session")
def kicad_bin() -> Path:
    if KICAD_BIN is None:
        pytest.skip("KiCad not installed (set KICAD_BIN to its bin directory)")
    return KICAD_BIN


@pytest.fixture(scope="session")
def synth_dir(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("synth")
    write_all(d)
    return d


@pytest.fixture(scope="session")
def boards(synth_dir):
    return {p.stem: load_board(p) for p in synth_dir.glob("*.kicad_pcb")}
