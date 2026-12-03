"""Add loopviz's Python code and the example boards to the browser-only site build.

Usage: python scripts/pack_web.py web/dist-pages

Writes into the built site:
* py/loopviz-<hash>.zip: the ``loopviz`` package (.py files only; no server static files,
  no caches), which the Pyodide worker unpacks into its Python path. The hash in the name lets
  browsers cache it until the code changes.
* py/manifest.json: the zip's name and the loopviz version; the worker reads this first.
* examples/*.kicad_pcb: the synthetic example boards, offered on the home page.

Only the standard library is used, so it runs anywhere the site is built (also in CI).
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "src" / "loopviz"
EXAMPLES = ROOT / "examples" / "boards"


def package_zip() -> bytes:
    buf = io.BytesIO()
    files = sorted(p for p in PKG.rglob("*.py") if "static" not in p.relative_to(PKG).parts)
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in files:
            info = zipfile.ZipInfo(str(Path("loopviz") / p.relative_to(PKG)).replace("\\", "/"),
                                   date_time=(2020, 1, 1, 0, 0, 0))  # fixed time: same code, same zip
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, p.read_bytes())
    return buf.getvalue()


def main(out: Path) -> None:
    if not (out / "index.html").exists():
        sys.exit(f"{out} has no index.html: build the site first (npm run build:pages in web/)")
    version = re.search(r'__version__ = "([^"]+)"', (PKG / "__init__.py").read_text()).group(1)
    data = package_zip()
    name = f"loopviz-{hashlib.sha256(data).hexdigest()[:12]}.zip"
    py = out / "py"
    shutil.rmtree(py, ignore_errors=True)
    py.mkdir(parents=True)
    (py / name).write_bytes(data)
    (py / "manifest.json").write_text(json.dumps({"zip": name, "version": version}) + "\n")
    ex = out / "examples"
    ex.mkdir(exist_ok=True)
    for b in sorted(EXAMPLES.glob("buck_*.kicad_pcb")):
        shutil.copy2(b, ex / b.name)
    print(f"{py / name}: {len(data) // 1024} kB (loopviz {version}); examples: "
          + ", ".join(p.name for p in sorted(ex.iterdir())))


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "web" / "dist-pages")
