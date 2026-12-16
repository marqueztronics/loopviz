# How loopviz works, and where it stops being right

loopviz answers one practical question: **which of two layouts has the smaller current loop,
and where is the loop's inductance coming from?** It does that with a fast DC model plus a
geometric inductance estimate, and optionally a FastHenry run for the high-frequency answer.
Everything below is also listed, with the values actually used, in the UI's *Assumptions*
panels and in every JSON report.

> **Every number is an estimate.** loopviz is a layout-comparison aid, not a field solver.
> Differences between layouts are more trustworthy than absolute values.

## 1. Reading the board

* KiCad 6–10 `.kicad_pcb` files are read by a small, tolerant s-expression reader that
  ignores tokens it does not need, so newer KiCad versions keep working.
* Used: copper layers and the stackup (copper and dielectric thickness), nets, tracks and
  arcs, vias, footprint pads (shape, rotation, drill), and **filled zone polygons as stored in
  the file**. A zone that was never filled has no copper to read: loopviz warns, and you
  should refill (KiCad: **B**) and save.
* Missing stackup data falls back to 35 µm copper on a 1.6 mm board, with a warning.

## 2. The loop

A loop is an ordered list of pads in the direction the current flows, e.g.
`C1.1|C2.1 Q1.D Q1.S Q2.D Q2.S C1.2|C2.2`. Between consecutive nodes the connection is
either **copper** (all pads on one net) or a **component** (pads of the same part). `+` merges
pins of one terminal, `|` lists parallel parts. Invalid steps (different nets that are not
the same part) are reported before solving.

## 3. DC current spreading

* The copper of the loop's nets, on every layer, is rasterized onto a uniform grid
  (automatic cell size aiming at about 400 000 cells, between 0.02 and 0.25 mm). Each cell
  stores its copper fill fraction from 4×4 sub-samples, so slanted and curved edges are not
  all-or-nothing.
* Neighbouring cells are joined by conductances σ·t·w/h (σ = 5.8·10⁷ S/m, copper at 20 °C;
  t from the stackup). That is a resistor network for the 2-D Laplace equation in each
  layer.
* Vias and plated holes are barrel resistors ρ·Δz / (π(r² − (r − t_p)²)) with 25 µm plating,
  between layer centres. Pads are **equipotential** (ideal solder contact); through-hole loop
  pads tie their layers together.
* Components are ideal links (or the ESR you enter); one of them drives the loop with 1 A.
  The network is solved directly (SuperLU) or, above a million unknowns, with
  AMG-preconditioned CG. Every result is linear in the current.
* To keep large planes from forcing a coarse grid, copper is clipped to the loop pads'
  bounding box + 10 mm (`--window`). If the solution needs copper outside, loopviz falls back
  to the whole board.

**What you see:** |J| per layer (heatmap), current direction (arrows), each via's share of the
current, per-segment resistance and how parallel parts (e.g. several input caps) split the
current.

## 4. Loop path and area

* For each copper segment the current is binned by potential (32 equipotential levels from
  entry to exit). In each bin, the current-weighted centroid of the copper, **including the
  layer height**, is one point of the path. The path therefore dips into an inner plane where
  the return current flows there, and passes through the vias it uses.
* The spread of current around each centroid gives an effective conductor width, used by the
  inductance estimate.
* Component segments are straight lines between their pads at copper height; the package's
  own height is not modelled (enter its inductance as L_pkg instead).
* **Area, top view:** the path projected onto the board, with self-crossing lobes summed.
  **Area, vertical:** the part of the vector area that lies in the cross-section, i.e. what a
  loop closing through an inner layer encloses between the layers.

## 5. Inductance estimate

The path is treated as one closed conductor with a varying equivalent radius, and its
external (high-frequency) inductance is computed with the reduced-kernel Neumann integral

```
L = μ0/4π ∮∮ dl·dl' / √(|r − r'|² + a²)
```

For flat conductors a ≈ 0.2235·(w + t) (geometric mean distance). This reproduces the
classic formulas for a circle and for a rectangle (Grover), which the tests check. The UI
splits L per loop segment, so you can see which part of the loop to shorten. Package
inductances you enter are added on top.

## 6. Switching converters: the hot loop

A converter has two current loops: the on-state loop (e.g. input cap → high-side FET →
inductor → output cap) and the off-state loop (low-side FET or diode → inductor → output
cap). Both are solved on **one** network, so the hot loop, the current that switches on and
off, is exactly their difference:

* field: J_hot = J_on − J_off. The inductor and output-cap current, common to both, cancels;
* inductance: L_hot = L_on + L_off − 2·M(on, off), with the mutual inductance from the same
  Neumann integral between the two paths.

## 7. High frequency with FastHenry (optional)

At DC the return current through a plane spreads along the lowest-*resistance* path. At
switching frequencies it gathers under the forward path, the lowest-*inductance* path, so the
real loop is smaller. With [FastHenry](https://www.fastfieldsolvers.com/) installed, loopviz
exports the same network on a coarser mesh (default 1 mm) as a FastHenry model and solves it
at the chosen frequency (default 50 MHz), with skin and proximity effect:

* cells become a mesh of segments whose widths come from the DC model, so the model's DC
  resistance equals the DC solver's at the same cell size (a test checks this exactly);
* vias are plated barrels, pads equipotential, components ideal shorts; the driving part is
  the port;
* for on/off loops, each state's own switch is a port, shared parts are shorts, and
  Z_hot = Z11 + Z22 − Z12 − Z21, the same "on minus off" definition as the DC hot loop.

On Windows the FastFieldSolvers `FastHenry2.exe` is driven through its COM Automation
interface; elsewhere a console `fasthenry` binary is run directly.

Measured on the synthetic buck boards (hot loop, 50 MHz):

| Board | DC estimate | FastHenry, 1 mm mesh | FastHenry, 0.5 mm mesh |
|---|---|---|---|
| buck_good | 8.50 nH | 0.81 nH (25 s) | 0.75 nH (13 min) |
| buck_bad | 23.69 nH | 12.94 nH (27 s) | 14.13 nH (9 min) |

The DC estimate is pessimistic, and much more so for the good layout, whose return runs in
a plane right under the forward path. Both methods rank the layouts the same way.

**HF current view.** FastHenry also writes the current in every filament (`-d grids`, for 1 V on
each port with the others shorted). loopviz sums each segment's filaments (weighted by their
share of the foil, `rh=2` spacing) and puts the current back on the network link the segment
came from. The DC heatmap, arrow and via code then draws it on the HF mesh, for the loop, or for the
on state (off-state port open), the off state, and the hot loop (port currents I and −I). The
part in phase with the loop current is shown. A test checks the read-back currents: KCL holds
at every node and each port's current equals its admittance column.

**HF loop path.** FastHenry gives no node potentials, so the path uses the DC potential on the
same mesh. Fitting a potential to the HF currents by least squares gives exactly that one: both
currents obey KCL with the same terminal injections, so the fit solves the same Laplace problem.
Each equipotential is cut exactly: the links whose ends straddle it. A cut carries the whole loop
current, and the path point is the centroid of the HF current crossing it, signed, so an eddy that
crosses back counts negative. On the DC current this gives the same path as the DC method (areas
within 1 %). Area and path-based L then follow as at DC.

| Board | hot-loop area, top · vertical, DC | same, HF path (1 mm, 50 MHz) |
|---|---|---|
| buck_good | 57.5 · 4.8 mm² | 15.7 · 1.7 mm² |
| buck_bad | 123.0 · 40.3 mm² | 41.7 · 40.1 mm² |

The good layout's return moves under the forward path. The bad one's return has nowhere closer
to go, so its vertical loop through the board stays.

## 8. How it is checked

The test suite (`pytest`) includes:

* **Resistance:** a straight strip matches L/(σ·t·w) exactly on an aligned grid and within
  0.5 % off-grid; an L-bend matches the known corner-square value and converges with the grid;
  via barrels and parallel vias match their formulas.
* **Conservation:** Kirchhoff's current law at every terminal and via, and the power balance,
  to solver precision; a mirror-symmetric board gives a mirror-symmetric current.
* **Geometry:** the loop path follows a track and detours around a plane slot; areas of known
  shapes; L of a circle and a rectangle within 0.5 % of the analytic formulas; L independent of the
  loop's position and orientation.
* **Hot loop:** on − off equals the directly solved hot-loop field exactly.
* **Layouts:** the good buck layout scores clearly better than the bad one (DC and FastHenry).
* **KiCad:** synthetic boards open in KiCad's own `kicad-cli` and pass its DRC, and pad
  positions match KiCad's (these run when KiCad is installed).

## 9. Limits

* **DC model, not a field solver.** No skin or proximity effect, no inductive current
  crowding, no capacitance, no radiation. Run FastHenry for frequency-dependent results.
* **Plane returns are pessimistic at DC** (section 7). Use the DC numbers to compare
  layouts, not as the absolute hot-loop inductance.
* **Parallel parts split by resistance at DC.** At switching frequencies their inductance
  sets the split.
* **Components are ideal.** Their internal inductance (FET package, capacitor ESL, bond
  wires) is not computed: enter it as L_pkg per part.
* **Only the loop's nets are modelled.** Other nets' planes do not carry eddy currents in the
  model, so their shielding effect is missing (in FastHenry too).
* **Grid limits.** Tracks narrower than about 3 cells lose resistance accuracy (loopviz
  warns); on the FastHenry mesh, cells may hold copper of two nets on dense boards (loopviz
  warns and gives each cell to one net).
* **Uniform copper:** constant conductivity and thickness, no temperature rise, no plating
  added to outer layers.
* **Inputs:** KiCad only (no Gerber or other formats yet), filled zones required.
