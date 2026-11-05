"""Loader interface. Each input format registers a loader keyed by file suffix.

Adding ODB++ or IPC-2581 later means implementing ``BoardLoader`` and calling
``register`` — nothing downstream depends on the source format.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from loopviz.model.board import Board


class BoardLoader(Protocol):
    format_name: str
    suffixes: tuple[str, ...]

    def load(self, path: Path) -> Board: ...


_REGISTRY: dict[str, BoardLoader] = {}


def register(loader: BoardLoader) -> None:
    for s in loader.suffixes:
        _REGISTRY[s.lower()] = loader


def load_board(path: str | Path) -> Board:
    path = Path(path)
    _ensure_builtin_loaders()
    loader = _REGISTRY.get(path.suffix.lower())
    if loader is None:
        known = ", ".join(sorted(_REGISTRY)) or "none"
        raise ValueError(f"no loader for '{path.suffix}' files (supported: {known})")
    return loader.load(path)


def _ensure_builtin_loaders() -> None:
    if not _REGISTRY:
        from loopviz.io.kicad.loader import KicadLoader

        register(KicadLoader())
