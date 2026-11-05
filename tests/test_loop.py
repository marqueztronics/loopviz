import pytest

from loopviz.model.loop import LoopDefinition, PadRef
from loopviz.synth.boards import BUCK_LOOPS


def test_parse_roundtrip():
    s = "C1.1|C2.1 Q1.5+Q1.6 Q1.S C1.2|C2.2"
    loop = LoopDefinition.parse(s)
    assert loop.to_text() == s
    assert loop.nodes[0].branches[1].pads == (PadRef("C2", "1"),)
    assert len(loop.nodes[1].branches[0].pads) == 2
    assert LoopDefinition.from_json(loop.to_json()).to_text() == s


def test_bad_pad_token():
    with pytest.raises(ValueError):
        LoopDefinition.parse("C1 Q1.D")


@pytest.mark.parametrize("name", ["buck_good", "buck_bad"])
def test_buck_hot_loop_segments(boards, name):
    segs = LoopDefinition.parse(BUCK_LOOPS["hot"]).segments(boards[name])
    assert [s.kind for s in segs] == ["copper", "component"] * 3
    assert [s.net for s in segs if s.kind == "copper"] == ["VIN", "SW", "GND"]
    assert segs[-1].refs == ("C1", "C2")  # parallel input caps


def test_invalid_segments_are_reported(boards):
    segs = LoopDefinition.parse("Q1.D Q2.S XX.1").segments(boards["buck_good"])
    assert segs[0].kind == "invalid" and "neither" in segs[0].problem
    assert segs[1].kind == "invalid" and "not found" in segs[1].problem
