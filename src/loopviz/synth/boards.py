"""The synthetic test boards.

All boards use mm and KiCad coordinates (y down). Analytic expectations used by the
tests are documented next to each board.
"""

from __future__ import annotations

from pathlib import Path

from shapely.geometry import box

from loopviz.synth.builder import BoardBuilder, PadSpec

CU = 0.035  # 1 oz copper everywhere
TWO_LAYER = dict(copper=[("F.Cu", CU), ("B.Cu", CU)], dielectrics=[1.53])
FOUR_LAYER = dict(
    copper=[("F.Cu", CU), ("In1.Cu", CU), ("In2.Cu", CU), ("B.Cu", CU)],
    dielectrics=[0.1, 1.265, 0.1],  # GND plane 0.1 mm under the top layer
)


def _tp(net: str) -> list[PadSpec]:
    """Single square 2x2 mm test pad."""
    return [PadSpec("1", 0, 0, 2.0, 2.0, net)]


def _two_pin(n1: str, n2: str, w: float = 1.2, h: float = 1.8, pitch: float = 3.0) -> list[PadSpec]:
    return [PadSpec("1", pitch / 2, 0, w, h, n1), PadSpec("2", -pitch / 2, 0, w, h, n2)]


def _fet(d: str, s: str, g: str) -> list[PadSpec]:
    """Simplified power FET: drain left, source right (2x3 mm each, 0.5 mm gap), small gate."""
    return [
        PadSpec("D", -1.25, 0, 2.0, 3.0, d),
        PadSpec("S", 1.25, 0, 2.0, 3.0, s),
        PadSpec("G", 0, -2.5, 0.6, 0.6, g),
    ]


def straight_strip() -> BoardBuilder:
    """30 x 2 mm strip on F.Cu; 2x2 mm pads cover both ends.
    R between the pads' inner edges = 26 mm / (sigma * t * 2 mm) = 13 squares."""
    b = BoardBuilder(**TWO_LAYER, outline=(95, 95, 135, 105), title="straight_strip")
    b.zone("SIG", "F.Cu", box(100, 99, 130, 101))
    b.footprint("TP1", "TP", 101, 100, _tp("SIG"))
    b.footprint("TP2", "TP", 129, 100, _tp("SIG"))
    return b


def l_strip() -> BoardBuilder:
    """L-shaped 2 mm wide strip: 20 mm horizontal arm, 20 mm vertical arm."""
    b = BoardBuilder(**TWO_LAYER, outline=(95, 95, 125, 125), title="l_strip")
    b.zone("SIG", "F.Cu", [(100, 99), (120, 99), (120, 119), (118, 119), (118, 101), (100, 101)])
    b.footprint("TP1", "TP", 101, 100, _tp("SIG"))
    b.footprint("TP2", "TP", 119, 118, _tp("SIG"))
    return b


def plane_slot() -> BoardBuilder:
    """Signal track on top from J1 to load R1; return through a B.Cu GND plane that has a
    slot (from the top edge down to y=108) crossing under the track. The return current
    must detour around the slot end, enlarging the loop."""
    b = BoardBuilder(**TWO_LAYER, outline=(95, 90, 135, 115), title="plane_slot")
    b.footprint("J1", "SRC", 100, 102, [PadSpec("1", 0, -2, 2, 2, "SIG"), PadSpec("2", 0, 2, 2, 2, "GND")])
    b.footprint("R1", "LOAD", 130, 102, [PadSpec("1", 0, -2, 2, 2, "SIG"), PadSpec("2", 0, 2, 2, 2, "GND")])
    b.track([(100, 100), (130, 100)], 0.5, "F.Cu", "SIG")
    for x in (100, 130):
        b.track([(x, 104), (x, 106)], 0.5, "F.Cu", "GND")
        b.via(x, 106, "GND")
    plane = box(95, 90, 135, 115).difference(box(114, 89, 116, 108))
    b.zone("GND", "B.Cu", plane)
    return b


def buck_good() -> BoardBuilder:
    """Compact 4-layer buck power stage. CIN (C1||C2) sits right at the FETs; top GND pour
    stitched to a solid In1.Cu GND plane 0.1 mm below. Small hot loop."""
    b = BoardBuilder(**FOUR_LAYER, outline=(98, 94, 140, 114), title="buck_good")
    b.zone("VIN", "F.Cu", box(100, 96, 112.4, 103))
    b.zone("SW", "F.Cu", box(113.1, 96, 125.5, 103))
    b.zone("VOUT", "F.Cu", box(128, 96, 138, 103))
    b.zone("GND", "F.Cu", box(100, 104.4, 138, 112))
    b.zone("GND", "In1.Cu", box(98, 94, 140, 114))
    b.zone("GND", "In2.Cu", box(98, 94, 140, 114))
    b.footprint("J1", "VIN_IN", 101.5, 103.75, _two_pin("VIN", "GND"), angle=90)
    b.footprint("C1", "10u", 109.5, 103.75, _two_pin("VIN", "GND"), angle=90)
    b.footprint("C2", "10u", 107.0, 103.75, _two_pin("VIN", "GND"), angle=90)
    b.footprint("Q1", "HS_FET", 113.75, 99.5, _fet("VIN", "SW", "HG"))
    b.footprint("Q2", "LS_FET", 118.0, 103.75, _fet("SW", "GND", "LG"), angle=270)
    b.footprint("L1", "4u7", 127.0, 99.5, _two_pin("VOUT", "SW", 2.5, 3.0, 6.0))
    b.footprint("C3", "22u", 133.0, 103.75, _two_pin("VOUT", "GND"), angle=90)
    b.footprint("J2", "VOUT_OUT", 137.0, 103.75, _two_pin("VOUT", "GND"), angle=90)
    for x in [101 + 2 * i for i in range(19)]:
        b.via(x, 110.5, "GND")
    for x, y in ((118, 106.5), (119.2, 106.5), (116.8, 106.5), (109.5, 106.5), (107, 106.5), (133, 106.5)):
        b.via(x, y, "GND")
    return b


def buck_bad() -> BoardBuilder:
    """Same schematic, poor 2-layer layout: CIN ~18 mm away from the FETs on 0.8 mm tracks,
    GND returns through single vias into the B.Cu pour 1.5 mm below. Large hot loop."""
    b = BoardBuilder(**TWO_LAYER, outline=(98, 94, 152, 114), title="buck_bad")
    b.footprint("J1", "VIN_IN", 101.5, 103.75, _two_pin("VIN", "GND"), angle=90)
    b.footprint("C1", "10u", 104.0, 103.75, _two_pin("VIN", "GND"), angle=90)
    b.footprint("C2", "10u", 106.5, 103.75, _two_pin("VIN", "GND"), angle=90)
    b.footprint("Q1", "HS_FET", 124.75, 99.5, _fet("VIN", "SW", "HG"))
    b.footprint("Q2", "LS_FET", 130.0, 103.75, _fet("SW", "GND", "LG"), angle=270)
    b.footprint("L1", "4u7", 139.0, 99.5, _two_pin("VOUT", "SW", 2.5, 3.0, 6.0))
    b.footprint("C3", "22u", 145.0, 103.75, _two_pin("VOUT", "GND"), angle=90)
    b.footprint("J2", "VOUT_OUT", 149.0, 103.75, _two_pin("VOUT", "GND"), angle=90)
    w = 0.8
    for x in (101.5, 104.0, 106.5):
        b.track([(x, 102.25), (x, 99.5)], w, "F.Cu", "VIN")
    b.track([(101.5, 99.5), (123.5, 99.5)], w, "F.Cu", "VIN")
    b.track([(101.5, 105.25), (106.5, 105.25)], w, "F.Cu", "GND")
    b.track([(104.0, 105.25), (104.0, 107.5)], w, "F.Cu", "GND")
    b.via(104.0, 107.5, "GND")
    b.track([(130.0, 105.0), (130.0, 107.5)], w, "F.Cu", "GND")
    b.via(130.0, 107.5, "GND")
    b.track([(145.0, 105.25), (149.0, 105.25)], w, "F.Cu", "GND")
    b.track([(145.0, 105.25), (145.0, 107.5)], w, "F.Cu", "GND")
    b.via(145.0, 107.5, "GND")
    b.zone("SW", "F.Cu", box(125.6, 96, 137.5, 103))
    b.zone("VOUT", "F.Cu", box(140, 96, 150, 103))
    b.zone("GND", "B.Cu", box(98, 94, 152, 114))
    return b


BOARDS = {
    "straight_strip": straight_strip,
    "l_strip": l_strip,
    "plane_slot": plane_slot,
    "buck_good": buck_good,
    "buck_bad": buck_bad,
}

# Pad sequences of the loops on the buck boards (same refs on both variants).
# Syntax: "|" = parallel components, see loopviz.model.loop.
BUCK_LOOPS = {
    "hot": "C1.1|C2.1 Q1.D Q1.S Q2.D Q2.S C1.2|C2.2",
    # switching states, written in the direction the current flows (L1.2 = SW side, L1.1 = VOUT)
    "on": "C1.1|C2.1 Q1.D Q1.S L1.2 L1.1 C3.1 C3.2 C1.2|C2.2",
    "off": "Q2.S Q2.D L1.2 L1.1 C3.1 C3.2",
}


def write_all(outdir: str | Path) -> list[Path]:
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    paths = []
    for name, fn in BOARDS.items():
        p = outdir / f"{name}.kicad_pcb"
        p.write_text(fn().build(), encoding="utf-8")
        paths.append(p)
    return paths
