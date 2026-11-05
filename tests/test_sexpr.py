import pytest

from loopviz.io.kicad import sexpr as sx


def test_parse_nested_and_strings():
    t = sx.parse('(a (b 1 2.5) (c "x y") (d "esc \\" q") e)')
    assert t[0] == "a"
    assert sx.floats(sx.child(t, "b")) == [1.0, 2.5]
    assert sx.value(t, "c") == "x y"
    assert sx.value(t, "d") == 'esc " q'
    assert sx.atoms(t) == ["e"]


def test_children_and_missing():
    t = sx.parse("(r (p 1) (p 2) (q))")
    assert [sx.atoms(c)[0] for c in sx.children(t, "p")] == ["1", "2"]
    assert sx.child(t, "zz") is None
    assert sx.fvalue(t, "zz", 3.0) == 3.0


def test_parenthesis_inside_string():
    t = sx.parse('(net 3 "Net-(D1-K)")')
    assert sx.atoms(t) == ["3", "Net-(D1-K)"]


@pytest.mark.parametrize("bad", ["", "(a (b)", ") (a)", "x (a)"])
def test_errors(bad):
    with pytest.raises(sx.SexprError):
        sx.parse(bad)
