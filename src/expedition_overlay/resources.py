"""Bundled-data lookup that works from a source checkout and from a freeze.

PyInstaller's onedir layout (the one Velopack requires) puts ``assets/``,
``data/`` and ``ocr-helper/`` next to the launcher executable, while a onefile
build unpacks them under ``sys._MEIPASS``. A source checkout has them at the
repository root. Every runtime path goes through :func:`resource_path` so those
three layouts are resolved in one place instead of once per module.
"""

from __future__ import annotations

import sys
from pathlib import Path

# .../src/expedition_overlay/resources.py -> repository root.
SOURCE_ROOT = Path(__file__).resolve().parents[2]


def resource_roots() -> tuple[Path, ...]:
    """Return the candidate roots, frozen layouts first."""
    meipass = getattr(sys, "_MEIPASS", None)
    roots = [Path(sys.executable).resolve().parent]
    if meipass:
        roots.append(Path(meipass))
    roots.append(SOURCE_ROOT)
    return tuple(roots)


def resource_root() -> Path:
    """Return the root that actually holds the bundled data.

    ``assets`` is the marker: it ships in every build and in the checkout. When
    no candidate has it the source root is returned, so the caller reports a
    missing file rather than a missing root.
    """
    for root in resource_roots():
        if (root / "assets").is_dir():
            return root
    return SOURCE_ROOT


def resource_path(*parts: str) -> Path:
    """Resolve a bundled path, preferring the first root that has it."""
    for root in resource_roots():
        candidate = root.joinpath(*parts)
        if candidate.exists():
            return candidate
    return SOURCE_ROOT.joinpath(*parts)
