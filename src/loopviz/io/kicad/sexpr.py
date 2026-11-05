"""Minimal, fast, tolerant s-expression reader for KiCad files.

We read only; unknown tokens are kept in the tree and simply ignored by the loader,
which is what makes this robust across KiCad 6..10 file versions.

Representation: a list node is a Python ``list`` whose first item is the head symbol
(``str``); atoms are ``str`` (quoted strings are unquoted/unescaped). Numbers are left
as strings and converted on access, so the parser stays a single regex pass.
(Chosen over the ``sexpdata`` package: ~10x faster on multi-MB boards, no dependency.)
"""

from __future__ import annotations

import re
from collections.abc import Iterator

_TOKEN = re.compile(r'\(|\)|"((?:[^"\\]|\\.)*)"|[^\s()"]+')
_ESCAPES = re.compile(r"\\(.)")


class SexprError(ValueError):
    pass


def parse(text: str) -> list:
    """Parse one top-level s-expression and return it as nested lists."""
    stack: list[list] = []
    root: list | None = None
    for m in _TOKEN.finditer(text):
        tok = m.group(0)
        if tok == "(":
            node: list = []
            if stack:
                stack[-1].append(node)
            stack.append(node)
        elif tok == ")":
            if not stack:
                raise SexprError(f"unbalanced ')' at offset {m.start()}")
            done = stack.pop()
            if not stack:
                root = done
                break
        else:
            if not stack:
                raise SexprError(f"atom outside list at offset {m.start()}")
            s = m.group(1)
            if s is not None:
                tok = _ESCAPES.sub(r"\1", s) if "\\" in s else s
            stack[-1].append(tok)
    if root is None:
        raise SexprError("no complete top-level expression found")
    return root


# ---- small helpers used by the loader -------------------------------------------------


def head(node: object) -> str | None:
    return node[0] if isinstance(node, list) and node and isinstance(node[0], str) else None


def children(node: list, name: str) -> Iterator[list]:
    """All direct child lists with the given head."""
    for c in node[1:]:
        if isinstance(c, list) and c and c[0] == name:
            yield c


def child(node: list, name: str) -> list | None:
    return next(children(node, name), None)


def atoms(node: list | None) -> list[str]:
    """The non-list items after the head."""
    if node is None:
        return []
    return [c for c in node[1:] if not isinstance(c, list)]


def value(node: list, name: str, default: str | None = None) -> str | None:
    c = child(node, name)
    a = atoms(c)
    return a[0] if a else default


def fvalue(node: list, name: str, default: float | None = None) -> float | None:
    v = value(node, name)
    return float(v) if v is not None else default


def floats(node: list | None) -> list[float]:
    out = []
    for a in atoms(node):
        try:
            out.append(float(a))
        except ValueError:
            pass
    return out
