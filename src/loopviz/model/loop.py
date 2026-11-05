"""Loop definition: an ordered, cyclic list of nodes.

Text syntax (CLI ``--pads`` and the UI's export), nodes separated by spaces:

    "C1.1|C2.1 Q1.D Q1.S Q2.D Q2.S C1.2|C2.2"

* ``C1.1``       one pad (footprint ref . pad number). If the footprint has several pads
                 with that number (e.g. 3x "S" on a power FET) they are all used together.
* ``Q1.5+Q1.6``  a pad group treated as one equipotential terminal.
* ``C1.1|C2.1``  parallel branches: several components in parallel for one segment. The
                 neighbouring node must list the matching pads in the same branch order.

Between consecutive nodes (and from the last back to the first) the current flows either
* through **copper** — every pad of both nodes is on the same net, or
* through a **component** — each branch's pads belong to one footprint (an ideal internal
  link, with optional user package inductance / ESR).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from loopviz.model.board import Board, Pad


@dataclass(frozen=True)
class PadRef:
    ref: str
    number: str

    @classmethod
    def parse(cls, s: str) -> PadRef:
        if "." not in s:
            raise ValueError(f"'{s}' is not a pad reference (expected REF.PAD, e.g. C5.1)")
        ref, num = s.rsplit(".", 1)
        return cls(ref, num)

    def __str__(self) -> str:
        return f"{self.ref}.{self.number}"


@dataclass(frozen=True)
class Terminal:
    """One equipotential pad group."""

    pads: tuple[PadRef, ...]

    def __str__(self) -> str:
        return "+".join(str(p) for p in self.pads)


@dataclass(frozen=True)
class Node:
    branches: tuple[Terminal, ...]  # >1 means parallel components

    def __str__(self) -> str:
        return "|".join(str(t) for t in self.branches)


@dataclass
class ComponentParams:
    """User-entered parasitics of a component treated as an ideal link."""

    l_pkg_nh: float = 0.0
    esr_mohm: float = 0.0


@dataclass
class Segment:
    index: int  # segment i goes from node i to node i+1 (cyclic)
    kind: Literal["copper", "component", "invalid"]
    net: str | None = None  # for copper
    refs: tuple[str, ...] = ()  # for component: one footprint per parallel branch
    problem: str | None = None


@dataclass
class LoopDefinition:
    name: str
    nodes: list[Node]
    components: dict[str, ComponentParams] = field(default_factory=dict)

    @classmethod
    def parse(cls, text: str, name: str = "loop") -> LoopDefinition:
        nodes = []
        for tok in text.split():
            branches = tuple(
                Terminal(tuple(PadRef.parse(p) for p in br.split("+") if p))
                for br in tok.split("|")
                if br
            )
            nodes.append(Node(branches))
        return cls(name, nodes)

    def to_text(self) -> str:
        return " ".join(str(n) for n in self.nodes)

    # ---- JSON ----------------------------------------------------------------------------

    def to_json(self) -> dict:
        return {
            "name": self.name,
            "pads": self.to_text(),
            "components": {
                k: {"l_pkg_nh": v.l_pkg_nh, "esr_mohm": v.esr_mohm} for k, v in self.components.items()
            },
        }

    @classmethod
    def from_json(cls, d: dict) -> LoopDefinition:
        loop = cls.parse(d["pads"], d.get("name", "loop"))
        for ref, p in (d.get("components") or {}).items():
            loop.components[ref] = ComponentParams(float(p.get("l_pkg_nh", 0)), float(p.get("esr_mohm", 0)))
        return loop

    # ---- resolution against a board -----------------------------------------------------

    def resolve_terminal(self, board: Board, t: Terminal) -> list[Pad]:
        pads: list[Pad] = []
        for pr in t.pads:
            found = board.find_pads(pr.ref, pr.number)
            if not found:
                raise ValueError(f"pad {pr} not found on the board")
            pads.extend(found)
        return pads

    def segments(self, board: Board) -> list[Segment]:
        """Classify every segment as copper or component; report problems instead of raising."""
        n = len(self.nodes)
        out: list[Segment] = []
        for i in range(n):
            a, b = self.nodes[i], self.nodes[(i + 1) % n]
            try:
                pa = [self.resolve_terminal(board, t) for t in a.branches]
                pb = [self.resolve_terminal(board, t) for t in b.branches]
            except ValueError as e:
                out.append(Segment(i, "invalid", problem=str(e)))
                continue
            nets = {p.net for grp in pa + pb for p in grp}
            if len(nets) == 1 and "" not in nets:
                out.append(Segment(i, "copper", net=nets.pop()))
                continue
            if len(a.branches) == len(b.branches):
                refs = []
                ok = True
                for ga, gb in zip(pa, pb, strict=True):
                    r = {p.ref for p in ga + gb}
                    if len(r) != 1:
                        ok = False
                        break
                    refs.append(r.pop())
                if ok:
                    out.append(Segment(i, "component", refs=tuple(refs)))
                    continue
            out.append(
                Segment(
                    i,
                    "invalid",
                    problem=(
                        f"between '{a}' and '{b}': pads are neither all on one net "
                        f"(nets: {', '.join(sorted(n or '<none>' for n in nets))}) nor pairwise on the "
                        "same footprint"
                    ),
                )
            )
        if n < 2:
            out.append(Segment(0, "invalid", problem="a loop needs at least two nodes"))
        return out
