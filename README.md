# loopviz

Open-source PCB current-loop visualizer for power hot loops. Load a KiCad board, pick the
pads that form a current loop (e.g. CIN+ → high-side FET → SW → low-side FET → GND → CIN−),
and see how current spreads through the copper, the loop area and an estimated loop
inductance.

> **Every number is an estimate.** loopviz is a layout-comparison aid, not a field solver.
> Assumptions are listed in the UI and in every report.

Status: **milestone 3** — KiCad loader, board viewer (layers, nets), pad picking and loop
validation, synthetic test boards, a DC current-spreading solver (heatmaps, current
direction, via current shares, per-segment resistance, parallel-branch current split), the
loop's current-centroid path with top-view and vertical area, an estimated loop inductance,
a cross-section view, and `loopviz analyze` for JSON + PNG reports.
On/off-state loops and variant comparison arrive in milestone 4.

## Quick start

Requires Python ≥ 3.11 (Node ≥ 20 only to build the UI).

```bash
python -m venv .venv
.venv/Scripts/pip install -e ".[dev]"      # Linux/macOS: .venv/bin/pip
cd web && npm install && npm run build && cd ..
loopviz synth examples/boards              # writes the synthetic test boards
loopviz serve examples/boards/buck_good.kicad_pcb examples/boards/buck_bad.kicad_pcb
```

In the UI: click copper to highlight a net, toggle layers, then **Pick pads** and click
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
  compare layouts. A FastHenry backend for frequency-dependent results is planned.

## Development

```bash
pytest                 # unit tests; KiCad cross-checks run if KiCad is installed
cd web && npm run dev  # UI with hot reload, proxies /api to `loopviz serve` on :8765
```

Zones must be filled in the board file (KiCad: press **B**, then save); unfilled zones are
reported as warnings and ignored.
