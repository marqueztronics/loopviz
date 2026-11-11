# loopviz

Open-source PCB current-loop visualizer for power hot loops. Load a KiCad board, pick the
pads that form a current loop (e.g. CIN+ → high-side FET → SW → low-side FET → GND → CIN−),
and see how current spreads through the copper, the loop area and an estimated loop
inductance.

> **Every number is an estimate.** loopviz is a layout-comparison aid, not a field solver.
> Assumptions are listed in the UI and in every report.

Status: **milestone 5** — KiCad loader, board viewer (layers, nets), pad picking and loop
validation, synthetic test boards, a DC current-spreading solver (heatmaps, current
direction, via current shares, per-segment resistance, parallel-branch current split), the
loop's current-centroid path with top-view and vertical area, an estimated loop inductance,
a cross-section view, buck on/off-state loops with the **hot loop** as their difference,
variant comparison (UI and `loopviz compare`), `loopviz analyze` for JSON + PNG reports, and an
optional FastHenry backend for the loop impedance at switching frequencies.

## Quick start

Requires Python ≥ 3.11 (Node ≥ 20 only to build the UI).

```bash
python -m venv .venv
.venv/Scripts/pip install -e ".[dev]"      # Linux/macOS: .venv/bin/pip
cd web && npm install && npm run build && cd ..
loopviz serve                              # opens the UI in your browser
```

The UI starts on a home page: drop a `.kicad_pcb` file there (or choose one). The file goes
only to the local loopviz server. To try it without a board of your own,
`loopviz synth examples/boards` writes the synthetic test boards (buck converters with a good
and a bad layout, and simple strips) for you to open.

With a board open: click copper to highlight a net, toggle layers, then **Pick pads** and click
the pads of the loop in order. `shift+click` adds a pad to the same terminal,
`ctrl/alt+click` adds a parallel component branch (e.g. several input caps).

Then press **Solve DC**: the heatmap shows |J| on the active layer (click a layer name to
switch), arrows show the current direction, and vias carrying loop current are ringed with
their share. The results panel lists per-segment DC resistance, how parallel components
split the current, via currents, and every assumption behind the numbers.

With a result, the board shows the **loop path** — where the DC current flows on average,
including dips into inner planes — with its enclosed area shaded, and the strip below the
board is a **cross-section** along that path (which layer carries the current where). The
results panel leads with the loop inductance and area estimates and splits the inductance
per segment, so you can see which part of the loop to shorten.

### Switching converters: on-state, off-state, hot loop

Choose **Switching: on / off** and enter two loops, each in the direction its current flows.
For a buck:

```
on:   C1.1|C2.1 Q1.D Q1.S L1.2 L1.1 C3.1 C3.2 C1.2|C2.2     # CIN+ → HS FET → L → COUT → CIN−
off:  Q2.S Q2.D L1.2 L1.1 C3.1 C3.2                        # GND → LS FET (or diode) → L → COUT
```

Both are solved on one network. The **hot loop** — the current that switches on and off — is
on − off: the inductor and output-cap current, common to both states, cancels. Its field is
the exact difference of the two DC solutions, and its inductance is
L_hot = L_on + L_off − 2·M(on, off). The view buttons show on (blue), off (green) and hot
(heat colours) on one colour scale; the headline panel lists which parts carry switched
current and which cancel.

### Comparing layout variants

**Pin current result** keeps a result's headline numbers (L, areas, R; on/off L for switching).
Change the layout, open another board or revision, solve again: the compare table shows the
pinned variants next to the current result, with the change relative to the first column.
Pick a pinned variant for **side by side** to see its board next to the current one — on the
current view's colour scale, with zoom and pan linked.

### High frequency (FastHenry, optional)

The DC model spreads return current along the lowest-resistance path; at switching
frequencies it crowds under the forward path instead (lowest inductance). With
[FastHenry](https://www.fastfieldsolvers.com/) installed, the **High frequency** panel (and
`loopviz analyze --hf`) solves the same loop — or both states of a switching loop, as a
two-port — at a chosen frequency (default 50 MHz), with skin and proximity effect.

* Windows: install the free FastFieldSolvers bundle; elsewhere build `fasthenry` from source.
  loopviz looks on `PATH`, in the FastFieldSolvers install folder, or at `$LOOPVIZ_FASTHENRY`.
  The Windows `FastHenry2.exe` takes no command-line arguments, so loopviz drives it through
  its COM Automation interface (via Windows PowerShell; nothing extra to install).
* Run time: on the synthetic buck boards about 25 s at 1 mm; a real two-layer-plus board
  loop took about 17 min. A 0.5 mm mesh is ~20× slower and moved L by under 10 % on the test
  boards. On dense boards 1 mm is coarser than the clearances — loopviz warns where cells hold
  copper of two loop nets.
* The model is the DC network on a coarser mesh (`--hf-cell`, default 1 mm): copper cells
  become a mesh of segments, vias plated barrels, pads equipotential, components ideal shorts,
  and the driving part a port. For on/off loops each state's own switch is a port and
  L_hot = Z11 + Z22 − 2·Z12. Only the loop nets' copper inside the window is modelled.
* `loopviz hf-export ... -o loop.inp` writes the model without running it.

Loop text syntax (also used by the CLI):

```
C1.1|C2.1 Q1.D Q1.S Q2.D Q2.S C1.2|C2.2
```

Nodes are separated by spaces, in the order the current flows; consecutive nodes are joined
either by copper (same net) or by a component (pads of one part). `+` joins pads of one
terminal (`U1.7+U1.9`), `|` lists parallel parts (the next node lists their other pads in the
same order).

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
loopviz analyze good.kicad_pcb --on "C1.1|C2.1 Q1.D Q1.S L1.2 L1.1 C3.1 C3.2 C1.2|C2.2"     --off "Q2.S Q2.D L1.2 L1.1 C3.1 C3.2" --name good -o cmp/
loopviz analyze bad.kicad_pcb  --on "..." --off "..." --name bad -o cmp/
loopviz compare cmp/good.json cmp/bad.json --md cmp/compare.md
```

A switching report has the same headline summary keys as a single-loop one (for the hot
loop), plus the on/off inductances and their mutual inductance; it writes hot-loop heatmaps
showing both paths and an on and an off cross-section. `--loop` also accepts an on/off loop
file saved from the UI. `compare` prints each report's headline numbers with the change
relative to the first.

Add `--hf` (with `--freq`, `--hf-cell`) to also run FastHenry; the report then carries
`hf_loop_inductance_nh` and `hf_resistance_mohm`, which `compare` lists too.

## How the estimates are made (short version)

* **DC solve:** each copper layer of the loop's nets is rasterized onto a grid and solved as a
  resistor network with vias as barrel resistors; components are ideal links (or an ESR).
  The solve is clipped to the loop pads' area + 10 mm (`--window`).
* **Loop path:** along equipotential levels of each copper segment, the current-weighted
  centroid (x, y and layer height).
* **Inductance:** external inductance of that path treated as a conductor whose radius comes
  from how widely the current spreads (reduced-kernel Neumann integral; checked against the
  circle and rectangle formulas). DC return current spreads wider than at switching
  frequencies, so for plane returns the path, area and L are **pessimistic** — use them to
  compare layouts, or run FastHenry for frequency-dependent results.
* **Hot loop:** the solver is linear and both states are solved on the same copper, so the
  hot-loop current is exactly on − off. Its inductance uses both paths with weights +1 and −1,
  so the mutual inductance between the two states is included.

## Development

```bash
pytest                 # unit tests; KiCad cross-checks run if KiCad is installed
cd web && npm run dev  # UI with hot reload, proxies /api to `loopviz serve` on :8765
```

Zones must be filled in the board file (KiCad: press **B**, then save); unfilled zones are
reported as warnings and ignored.

## License

MIT — see [LICENSE](LICENSE). FastHenry, when used, is a separate program with its own
license; loopviz only runs it and includes none of its code.
