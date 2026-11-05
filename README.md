# loopviz

Open-source PCB current-loop visualizer for power hot loops. Load a KiCad board, pick the
pads that form a current loop (e.g. CIN+ → high-side FET → SW → low-side FET → GND → CIN−),
and see how current spreads through the copper, the loop area and an estimated loop
inductance.

> **Every number is an estimate.** loopviz is a layout-comparison aid, not a field solver.
> Assumptions are listed in the UI and in every report.

Status: **milestone 2** — KiCad loader, board viewer (layers, nets), pad picking and loop
validation, synthetic test boards, and a DC current-spreading solver (heatmaps, current
direction, via current shares, per-segment resistance, parallel-branch current split).
Loop area and inductance arrive in milestone 3.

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

Loop text syntax (also used by the CLI):

```
C1.1|C2.1 Q1.D Q1.S Q2.D Q2.S C1.2|C2.2
```

## Development

```bash
pytest                 # unit tests; KiCad cross-checks run if KiCad is installed
cd web && npm run dev  # UI with hot reload, proxies /api to `loopviz serve` on :8765
```

Zones must be filled in the board file (KiCad: press **B**, then save); unfilled zones are
reported as warnings and ignored.
