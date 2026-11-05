"""Single source of truth for solver settings and the physics assumptions behind them.

Every result (UI panel, JSON report) carries ``describe(settings)`` so that the numbers
are never shown without the assumptions that produced them.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

SIGMA_CU_20C = 5.8e7  # S/m, annealed copper at 20 °C (IACS ≈ 5.80e7)


@dataclass
class SolverSettings:
    sigma_s_per_m: float = SIGMA_CU_20C
    plating_um: float = 25.0  # via / PTH barrel plating thickness (IPC class 2 ≈ 20-25 µm)
    cell_mm: float | None = None  # raster cell size; None = automatic
    target_cells: int = 400_000  # automatic cell size aims for about this many copper cells
    min_cell_mm: float = 0.02
    max_cell_mm: float = 0.25
    supersample: int = 4  # sub-samples per cell edge used to compute copper fill fractions
    current_a: float = 1.0  # loop current; DC results are linear in it
    source_ref: str | None = None  # component that drives the loop (default: first single-branch component)
    # above this, use AMG-preconditioned CG instead of a direct (SuperLU) solve. Direct is faster up to at least
    # ~1.6 M unknowns on real boards, and AMG converges poorly when ideal component links merge large pads;
    # the limit keeps the direct solver's fill-in memory bounded on very fine grids.
    direct_max_unknowns: int = 1_000_000
    # Copper is clipped to the loop pads' bounding box grown by this margin (0 = whole board).
    # Large planes otherwise force a coarse grid; current far from the loop carries little of it.
    window_margin_mm: float = 10.0

    def to_json(self) -> dict:
        return asdict(self)

    @classmethod
    def from_json(cls, d: dict | None) -> SolverSettings:
        s = cls()
        for k, v in (d or {}).items():
            if hasattr(s, k) and v is not None:
                setattr(s, k, type(getattr(s, k))(v) if getattr(s, k) is not None else v)
        return s


def describe(s: SolverSettings, cell_mm: float | None = None) -> list[dict]:
    """Human-readable assumptions with the values actually used."""
    rho = 1 / s.sigma_s_per_m
    out = [
        ("Mode", "DC resistive current spreading (Laplace equation in each copper layer). Not a field solver: "
                 "no inductance-driven current crowding, no skin or proximity effect."),
        ("Copper conductivity", f"σ = {s.sigma_s_per_m:.3g} S/m (ρ = {rho * 1e8:.3g} µΩ·cm), uniform, temperature "
                                "rise ignored."),
        ("Copper thickness", "from the board stackup (35 µm where missing); current uniform through the "
                             "foil thickness; plating on outer layers not added."),
        ("Via / PTH barrels", "resistor ρ·Δz / (π(r² − (r − t)²)) with r = drill/2 and plating "
                              f"t = {s.plating_um:g} µm, between copper layer centres; via pads equipotential "
                              "on each layer."),
        ("Pads", "every loop pad is an equipotential terminal (ideal solder/lead contact); through-hole loop "
                 "pads tie all their layers together (component lead in the barrel)."),
        ("Components", "ideal internal links between their pads unless an ESR is entered; package inductance "
                       "does not affect a DC solution."),
        ("Parallel components", "at DC the current split between parallel branches is set by copper "
                                "resistance only (at switching frequencies inductance dominates the split)."),
        ("Return currents", "at DC, plane currents spread along the lowest-resistance path; at high frequency "
                            "they concentrate under the forward path. DC loop sizes are therefore pessimistic "
                            "for plane returns — use them to compare layouts."),
        ("Discretisation", f"uniform raster, cell {cell_mm if cell_mm else s.cell_mm or 'auto'} mm, copper fill "
                           f"fraction from {s.supersample}×{s.supersample} sub-samples per cell; narrow tracks "
                           "need ≥3 cells across for accurate resistance."),
        ("Solve window", (f"copper clipped to the loop pads' bounding box + {s.window_margin_mm:g} mm; current "
                          "that would spread further through planes is forced to stay inside, which slightly "
                          "raises plane resistance (check by increasing the margin)")
                         if s.window_margin_mm > 0 else "whole board"),
        ("Loop current", f"{s.current_a:g} A (all DC results scale linearly)."),
    ]
    return [{"name": n, "text": t} for n, t in out]
