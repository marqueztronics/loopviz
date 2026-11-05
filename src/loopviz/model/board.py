"""Format-independent board model.

Conventions
-----------
* Lengths in millimetres, angles in degrees, coordinates in the source file's frame.
  For KiCad that is x to the right, **y downwards** (screen convention); the model
  keeps it so that what the user sees matches KiCad.
* ``z`` (height) is measured upwards from the bottom surface of the board, in mm.
* Copper layers are ordered top (index 0) to bottom.
* Nets are identified by name; ``""`` means "no net".
* Every copper feature carries a ready-to-use shapely geometry in absolute coordinates
  (``geom``) so downstream code (renderer, rasterizer) never needs to know about
  pad-shape or arc conventions of the source format.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from shapely.geometry.base import BaseGeometry


@dataclass(frozen=True)
class CopperLayer:
    name: str  # e.g. "F.Cu", "In1.Cu", "B.Cu"
    index: int  # 0 = top
    thickness_mm: float
    z_mm: float  # centre of the copper foil above the board bottom surface


@dataclass(frozen=True)
class Dielectric:
    name: str
    thickness_mm: float
    epsilon_r: float | None
    material: str | None
    above: str  # copper layer name above it
    below: str  # copper layer name below it


@dataclass
class Stackup:
    copper: list[CopperLayer]
    dielectrics: list[Dielectric]
    board_thickness_mm: float
    # Human-readable notes for every value that was not in the file and got a default.
    defaults_used: list[str] = field(default_factory=list)

    def layer(self, name: str) -> CopperLayer:
        for c in self.copper:
            if c.name == name:
                return c
        raise KeyError(name)

    @property
    def names(self) -> list[str]:
        return [c.name for c in self.copper]


@dataclass
class Pad:
    ref: str  # footprint reference, e.g. "C5"
    number: str  # pad number/name, e.g. "1", "S", "EP"
    net: str
    kind: str  # "smd" | "thru_hole" | "np_thru_hole" | "connect"
    shape: str  # "rect" | "circle" | "oval" | "roundrect" | "trapezoid" | "custom" | ...
    x: float
    y: float
    angle: float  # absolute orientation, degrees
    size: tuple[float, float]
    layers: list[str]  # copper layers this pad has copper on
    drill: float | None  # plated/non-plated hole diameter (min dimension for slots)
    geom: BaseGeometry  # absolute copper shape (same on every listed layer)
    pinfunction: str = ""

    @property
    def id(self) -> str:
        return f"{self.ref}.{self.number}"


@dataclass
class Footprint:
    ref: str
    value: str
    x: float
    y: float
    angle: float
    side: str  # "top" | "bottom"
    pads: list[Pad]


@dataclass
class Track:
    start: tuple[float, float]
    end: tuple[float, float]
    width: float
    layer: str
    net: str
    geom: BaseGeometry


@dataclass
class Arc:
    start: tuple[float, float]
    mid: tuple[float, float]
    end: tuple[float, float]
    width: float
    layer: str
    net: str
    geom: BaseGeometry


@dataclass
class Via:
    x: float
    y: float
    diameter: float  # pad (annular ring) outer diameter
    drill: float
    layers: list[str]  # every copper layer the barrel connects, top to bottom
    net: str
    via_type: str  # "through" | "blind" | "buried" | "micro"
    geom: BaseGeometry  # annular pad disc (same on all layers in this model)


@dataclass
class Zone:
    net: str
    layers: list[str]
    name: str
    priority: int
    outline: BaseGeometry  # the user-drawn zone boundary
    # Filled copper per layer, exactly as stored in the file (thermal reliefs, hatching,
    # clearances already applied by the EDA tool). Empty if the zone was never filled.
    fills: dict[str, BaseGeometry]


@dataclass
class Board:
    source: str
    source_format: str  # "kicad" | ...
    format_version: str
    stackup: Stackup
    nets: list[str]
    footprints: list[Footprint]
    tracks: list[Track]
    arcs: list[Arc]
    vias: list[Via]
    zones: list[Zone]
    edge: BaseGeometry | None  # board outline polygon(s) if it could be closed
    edge_lines: list[list[tuple[float, float]]]  # raw Edge.Cuts polylines for drawing
    warnings: list[str] = field(default_factory=list)

    @property
    def copper_layers(self) -> list[str]:
        return self.stackup.names

    def pads(self) -> list[Pad]:
        return [p for fp in self.footprints for p in fp.pads]

    def find_pads(self, ref: str, number: str) -> list[Pad]:
        """All pads of footprint ``ref`` with this number (packages often repeat e.g. 'S')."""
        return [p for fp in self.footprints if fp.ref == ref for p in fp.pads if p.number == number]

    def footprint(self, ref: str) -> Footprint | None:
        return next((f for f in self.footprints if f.ref == ref), None)
