"""The brand icon generator's size table: which web sizes come out of the master logo."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

_REPO_ROOT = Path(__file__).resolve().parents[4]
_SCRIPT = _REPO_ROOT / "scripts" / "brand" / "make_icons.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("make_icons", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["make_icons"] = module
    spec.loader.exec_module(module)
    return module


make_icons = _load()


def test_icon_targets_name_every_web_size() -> None:
    assert make_icons.icon_targets() == [
        ("logo-512.png", 512),
        ("logo-256.png", 256),
        ("logo-128.png", 128),
        ("favicon-32.png", 32),
        ("favicon-16.png", 16),
    ]


def test_icon_targets_are_square_sizes_smaller_than_the_master() -> None:
    for name, size in make_icons.icon_targets():
        assert name.endswith(f"-{size}.png")
        assert 0 < size < make_icons.MASTER_SIZE


def test_hex_colour_formats_rgb_as_lowercase_hex() -> None:
    assert make_icons.hex_colour((200, 16, 46)) == "#c8102e"
    assert make_icons.hex_colour((255, 255, 255)) == "#ffffff"


def test_module_imports_without_pillow_installed() -> None:
    assert "PIL" not in make_icons.__dict__
