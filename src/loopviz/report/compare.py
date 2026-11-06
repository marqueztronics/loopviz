"""Side-by-side comparison of ``loopviz analyze`` reports (layout variants, boards, revisions)."""

from __future__ import annotations

import json
from pathlib import Path

# (summary key, label, unit, format)
METRICS = [
    ("loop_inductance_nh", "Loop inductance (hot loop if switching)", "nH", "{:.2f}"),
    ("area_top_mm2", "Area, top view", "mm²", "{:.1f}"),
    ("area_vertical_mm2", "Area, vertical", "mm²", "{:.2f}"),
    ("copper_resistance_mohm", "Copper R (on-state if switching)", "mΩ", "{:.3f}"),
    ("hf_loop_inductance_nh", "FastHenry loop L (hot loop if switching)", "nH", "{:.2f}"),
    ("hf_resistance_mohm", "FastHenry loop R", "mΩ", "{:.3f}"),
    ("on_loop_inductance_nh", "On-state loop L", "nH", "{:.2f}"),
    ("off_loop_inductance_nh", "Off-state loop L", "nH", "{:.2f}"),
]


def load_reports(paths: list[Path]) -> list[dict]:
    out = []
    for p in paths:
        d = json.loads(Path(p).read_text(encoding="utf-8"))
        if "summary" not in d:
            raise ValueError(f"{p}: not a loopviz analyze report (no 'summary')")
        d["_file"] = str(p)
        out.append(d)
    return out


def label(d: dict) -> str:
    stem = Path(d.get("board", "?")).stem
    name = d["summary"].get("name") or d["summary"].get("kind")
    return stem if name in (None, stem) else f"{stem}:{name}"


def table(reports: list[dict]) -> tuple[list[str], list[list[str]]]:
    """Rows of formatted values; every column after the first shows the change vs the first report."""
    header = ["metric"] + [label(d) for d in reports]
    rows = []
    for key, name, unit, fmt in METRICS:
        vals = [d["summary"].get(key) for d in reports]
        if all(v is None for v in vals):
            continue
        row = [f"{name} ({unit})"]
        base = vals[0]
        for i, v in enumerate(vals):
            if v is None:
                row.append("—")
                continue
            cell = fmt.format(v)
            if i > 0 and base:
                cell += f" ({(v - base) / base * 100:+.0f} %)"
            row.append(cell)
        rows.append(row)
    kinds = {d["summary"].get("kind") for d in reports}
    if len(kinds) > 1:
        rows.append(["note", "loop and switching reports mixed: inductance rows compare different loops"]
                    + [""] * (len(reports) - 1))
    return header, rows


def markdown(reports: list[dict]) -> str:
    header, rows = table(reports)
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(r) + " |" for r in rows]
    lines.append("")
    lines.append("All values are DC-model estimates (see each report's assumptions); "
                 "percentages are relative to the first column.")
    return "\n".join(lines) + "\n"


def text(reports: list[dict]) -> str:
    header, rows = table(reports)
    widths = [max(len(r[i]) for r in [header, *rows]) for i in range(len(header))]
    lines = ["  ".join(c.ljust(w) for c, w in zip(r, widths, strict=True)).rstrip() for r in [header, *rows]]
    return "\n".join(lines) + "\n"
