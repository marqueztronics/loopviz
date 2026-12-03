# Contributing to loopviz

Thanks for helping. Bug reports, test boards, physics checks and pull requests are all
welcome.

## Reporting a problem

Open an issue with:

* what you did (the loop text, or the `.loop.json` saved from the UI) and what you expected;
* the loopviz version (`pip show loopviz`), your OS and your KiCad version;
* if possible, a board that shows the problem. **Only share boards you are allowed to
  share.** A small board that reproduces the issue is better than a full product design.

If a number looks wrong, include the *Assumptions* panel or the report's `assumptions` and
`warnings`: many surprises come from a zone that was not refilled, a solve window that clips
a plane, or a cell size too coarse for a narrow track.

## Development setup

Python ≥ 3.11 and Node ≥ 20.

```bash
python -m venv .venv
.venv/Scripts/pip install -e ".[dev]"     # Linux/macOS: .venv/bin/pip
cd web && npm install && npm run build && cd ..
```

Run the backend and the UI with hot reload:

```bash
loopviz serve --no-open                   # API on :8765
cd web && npm run dev                     # UI on Vite's port, proxies /api to :8765
```

## Checks before a pull request

```bash
pytest                                    # Python tests
ruff check src tests                      # Python lint
cd web && npm run lint && npx tsc -b      # UI lint and type check
cd web && npx prettier --check src        # UI formatting (config in web/.prettierrc)
```

* Tests that need KiCad (`kicad-cli`) or FastHenry are skipped when those are not installed.
  If you have them, run the tests with them installed too.
* The built UI (`src/loopviz/server/static/`) is not committed; `npm run build` writes it.
* The web version (GitHub Pages) runs the same Python code in the browser with Pyodide, through
  `loopviz.server.core` (shared with the FastAPI server) and `web/src/pyodide.worker.ts`. Code
  used by the UI must therefore run in Pyodide: only numpy, scipy, shapely and Pillow, no
  threads or subprocesses, and 32-bit WebAssembly (use `np.intp` for index arrays, not
  `np.int64`). Check it with `npm run build:pages` and `python scripts/serve_pages.py`.

## Project layout

```
src/loopviz/
  io/kicad/        tolerant .kicad_pcb reader
  model/           board and loop data model
  solver/          rasterization, resistor network, DC solve, current fields
  loop/            loop path, area, inductance, switching (hot loop)
  hf/              FastHenry export, runner and result parsing
  report/          JSON and PNG reports, compare
  server/          FastAPI backend for the UI; core.py is shared with the web version
  synth/           synthetic test boards
  assumptions.py   solver defaults and the assumption texts shown with every result
  cli.py           loopviz serve | analyze | compare | hf-export | synth
web/src/           React + TypeScript UI (canvas board view); pyodide.worker.ts for the web version
scripts/           web version build and local preview
tests/             pytest suite
examples/boards/   synthetic boards (regenerate with `loopviz synth examples/boards`)
docs/              how it works, screenshots
```

## Guidelines

* **Every number is an estimate, with its assumptions visible.** A new physics feature
  adds its assumptions to `assumptions.py` (or the module's `ASSUMPTIONS` list), so the UI
  and reports show them, and documents its limits in `docs/how-it-works.md`.
* **Physics changes come with a test against something known:** an analytic formula, a
  conservation law, a convergence check, or a comparison of two layouts whose ranking is
  clear.
* **Test boards are synthetic.** Generate them in `src/loopviz/synth/` rather than adding
  real designs. Keep private boards in `boards/private/`, which git ignores.
* **New dependencies need a reason** in the pull request: what they do that the existing
  ones cannot, and their license (it must be compatible with MIT).
* Keep commits small, with messages that say what changed and why.

## License

By contributing you agree that your contributions are licensed under the project's
[MIT license](LICENSE).
