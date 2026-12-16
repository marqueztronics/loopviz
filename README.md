# loopviz

Open-source PCB current-loop visualizer for power hot loops. Load a KiCad board, pick the
pads that form a current loop (e.g. CIN+ → high-side FET → SW → low-side FET → GND → CIN−),
and see how current spreads through the copper, the loop area and an estimated loop
inductance. Built for comparing layouts.

![A buck converter's hot loop: current density heatmap, current arrows, on-state (blue) and off-state (green) paths, and the hot-loop inductance and area](docs/img/hot-loop.png)

**Try it in your browser: [marqueztronics.github.io/loopviz](https://marqueztronics.github.io/loopviz/)**.
Nothing to install, and your board is not uploaded: loopviz's Python code runs in the browser.

> **Every number is an estimate.** loopviz is a layout-comparison aid, not a field solver.
> Assumptions are listed next to every result in the UI and in every report.
> See [how it works and its limits](docs/how-it-works.md).

## Features

* **KiCad boards** (6–10): layers, nets, tracks, zones, vias and pads, read straight from the
  `.kicad_pcb` file.
* **DC current spreading** through every layer of the loop's nets: |J| heatmaps, current
  direction, each via's share of the current, per-segment resistance, and how parallel parts
  (e.g. input caps) split the current.
* **Loop path, area and inductance:** where the current flows on average (including dips
  into inner planes), the area it encloses, an inductance estimate split per segment, and a
  cross-section along the loop.
* **Switching converters:** on-state and off-state loops, and the **hot loop** as their exact
  difference, with L_hot = L_on + L_off − 2M.
* **Variant comparison:** pin results, open another layout, and compare the numbers and the
  boards side by side.
* **High frequency (optional):** loop impedance at the switching edge frequency with
  [FastHenry](https://www.fastfieldsolvers.com/), including skin and proximity effect, and the
  HF current on the board: heatmap, arrows and the path and area the HF current takes.
* **Command line** for JSON + PNG reports and comparisons.
* **Private:** in the [web version](#web-version) the solver runs in your browser; locally it
  runs on your computer. Either way, boards are not uploaded anywhere.

## Quick start

Requires Python ≥ 3.11, and Node ≥ 20 to build the UI.

```bash
git clone https://github.com/marqueztronics/loopviz.git
cd loopviz
python -m venv .venv
.venv/Scripts/pip install -e .          # Linux/macOS: .venv/bin/pip install -e .
cd web && npm install && npm run build && cd ..
.venv/Scripts/loopviz serve             # Linux/macOS: .venv/bin/loopviz serve
```

`loopviz serve` opens the UI in your browser on a home page: drop a `.kicad_pcb` file there,
or choose one. To try it first, open the example boards in
[`examples/boards`](examples/boards): `buck_good` and `buck_bad` are the same buck converter
with a tight and a loose layout.

![Home page: drop a .kicad_pcb file](docs/img/home.png)

## Using the UI

**Pick a loop.** Click copper to highlight a net and toggle layers. Then press **Pick pads**
and click the loop's pads in the order the current flows. `shift+click` adds a pad to the
same terminal (e.g. an IC's several GND pins), `ctrl/alt+click` adds a parallel part (e.g. a
second input cap). You can also type the loop as text (below).

**Solve DC.** The heatmap shows |J| on the active layer (click a layer name to switch),
arrows show the current direction, and vias carrying loop current are ringed with their
share. The board shows the **loop path** with its enclosed area shaded, and the strip below is
a **cross-section** along the path: which layer carries the current where. The results panel
leads with the loop inductance and area, splits the inductance per segment so you can see
which part of the loop to shorten, and lists every assumption behind the numbers.

![Single loop on buck_good: loop inductance and area, per-segment resistance and inductance, path and cross-section](docs/img/dc-loop.png)

**Loop text syntax** (also used by the CLI):

```
C1.1|C2.1 Q1.D Q1.S Q2.D Q2.S C1.2|C2.2
```

Nodes are separated by spaces, in the order the current flows. Consecutive nodes are joined
either by copper (same net) or by a component (pads of one part). `+` joins pads of one
terminal (`U1.7+U1.9`); `|` lists parallel parts, and the next node lists their other pads in
the same order.

### Switching converters: on-state, off-state, hot loop

Choose **Switching: on / off** and enter two loops, each in the direction its current flows.
For a buck:

```
on:   C1.1|C2.1 Q1.D Q1.S L1.2 L1.1 C3.1 C3.2 C1.2|C2.2     # CIN+ → HS FET → L → COUT → CIN−
off:  Q2.S Q2.D L1.2 L1.1 C3.1 C3.2                        # GND → LS FET (or diode) → L → COUT
```

Both are solved on one network. The **hot loop**, the current that switches on and off, is
on − off: the inductor and output-cap current, common to both states, cancels. The view
buttons show on (blue), off (green) and hot (heat colours) on one colour scale, and the
headline panel lists which parts carry switched current and which cancel.

### Comparing layout variants

**Pin current result** keeps a result's headline numbers. Change the layout, open another
board or revision with **Open…**, and solve again: the compare table shows the pinned
variants next to the current result, with the change relative to the first column. Pick a
pinned variant for **side by side** to see its board next to the current one, on the same
colour scale, with zoom and pan linked.

![buck_bad (left) against the pinned buck_good (right): hot-loop L +179 %, area +114 %](docs/img/compare.png)

### High frequency (FastHenry, optional)

At DC, return current through a plane spreads along the lowest-resistance path. At switching
frequencies it gathers under the forward path instead, so the real loop is smaller. With
FastHenry installed, the **High frequency** panel (and `loopviz analyze --hf`) solves the same
loop, or both states of a switching loop, at a chosen frequency (default 50 MHz). It
reports L and R at that frequency. A **DC current / HF current** switch then shows FastHenry's
current on the board in place of the DC one, for the hot loop and each state. That includes the
loop path, the cross-section and the HF path area.

* **Windows:** install the free [FastFieldSolvers](https://www.fastfieldsolvers.com/) bundle.
  loopviz drives its `FastHenry2.exe` through COM Automation via Windows PowerShell, with
  nothing else to install. **Elsewhere:** build `fasthenry` from source. loopviz looks on
  `PATH`, in the FastFieldSolvers install folder, or at `$LOOPVIZ_FASTHENRY`.
* **Run time:** about 15 s per run on the example boards at the default 1 mm mesh. A switching
  loop on a small 4-layer buck board with ground on every layer took about 13 min at 1 mm and
  under 3 min at 1.5 mm. A 0.5 mm mesh is about 20× slower and changed L by under 10 % on the
  examples. Very coarse meshes can fail on fine-pitch pads (the error names the pad). While it runs, the panel shows which step FastHenry is in
  (read from its log, so there is no percentage), the elapsed time, and the time left once
  it can be estimated; **Cancel** stops the run.
* `loopviz hf-export ... -o loop.inp` writes the FastHenry model without running it.

## Web version

[marqueztronics.github.io/loopviz](https://marqueztronics.github.io/loopviz/) is the same UI as
a static site on GitHub Pages. The Python code runs in your browser with
[Pyodide](https://pyodide.org) (Python compiled to WebAssembly), in a background worker. So there
is no server, and your board never leaves your computer.

* **First visit:** the browser downloads Python with numpy, scipy, shapely and Pillow (about
  32 MB, from the jsDelivr CDN) and keeps them for next time. Startup takes a few seconds; the
  home page shows the progress and offers the two example boards.
* **Speed:** solves take about twice as long as in the local version: a few seconds for a loop
  on the examples or on a 4-layer motherboard.
* **Not in the web version:** FastHenry (it is a separate program; use the local version) and the
  command line.

Every push to `main` rebuilds and publishes the site
([`.github/workflows/pages.yml`](.github/workflows/pages.yml)). To build and try it locally:

```bash
cd web && npm run build:pages && cd ..     # writes web/dist-pages (needs `python` on PATH)
python scripts/serve_pages.py               # http://127.0.0.1:8770/loopviz/
```

## Command line

```bash
loopviz analyze board.kicad_pcb --pads "C1.1|C2.1 Q1.D Q1.S Q2.D Q2.S C1.2|C2.2" --name hot -o report/
loopviz analyze board.kicad_pcb --loop hot.loop.json -o report/      # loop saved from the UI
```

Prints the headline numbers and writes `report/hot.json` (summary, per-segment resistance and
inductance, current split, vias, loop path, assumptions, warnings) plus per-layer heatmap PNGs
with the loop path and a cross-section PNG. Options: `--current`, `--cell`, `--window`,
`--no-png`.

Switching analysis and comparison of variants:

```bash
loopviz analyze examples/boards/buck_good.kicad_pcb --on "C1.1|C2.1 Q1.D Q1.S L1.2 L1.1 C3.1 C3.2 C1.2|C2.2" --off "Q2.S Q2.D L1.2 L1.1 C3.1 C3.2" --name good -o cmp/
loopviz analyze examples/boards/buck_bad.kicad_pcb  --on "..." --off "..." --name bad -o cmp/
loopviz compare cmp/good.json cmp/bad.json --md cmp/compare.md
```

A switching report has the same headline keys as a single-loop one (for the hot loop), plus
the on/off inductances and their mutual inductance, and writes hot-loop heatmaps and an on
and an off cross-section. `--loop` also accepts an on/off loop file saved from the UI.
`compare` prints each report's headline numbers with the change relative to the first.

Add `--hf` (with `--freq`, `--hf-cell`) to also run FastHenry. The report then carries
`hf_loop_inductance_nh` and `hf_resistance_mohm`, which `compare` lists too, plus the HF path
area (`hf_area_top_mm2`, `hf_area_vertical_mm2`).

## How it works, in short

* **DC solve:** the copper of the loop's nets is rasterized per layer and solved as a
  resistor network, with vias as barrel resistors and components as ideal links.
* **Loop path:** the current-weighted centroid along equipotential levels, including layer
  height.
* **Inductance:** the external inductance of that path, treated as a conductor as wide as the
  current spreads.
* **Hot loop:** both switching states on one network, so on − off is exact.

The DC model spreads plane return current wider than it flows at switching frequencies, so
for plane returns the area and L are **pessimistic**: compare layouts with them, or run
FastHenry and look at the HF current and its path. The details, the tests behind them and the limits are in
[docs/how-it-works.md](docs/how-it-works.md).

## Contributing

Bug reports, test boards and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT, see [LICENSE](LICENSE). FastHenry, when used, is a separate program with its own
license; loopviz only runs it and includes none of its code.
