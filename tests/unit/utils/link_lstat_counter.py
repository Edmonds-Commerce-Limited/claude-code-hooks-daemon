"""Test helper: count the directory lstats the link index itself makes (GitHub #1001).

``os.path.realpath`` and friends lstat too, so the counter only records a call whose
caller lives in :mod:`claude_code_hooks_daemon.utils.link_index`.
"""

from __future__ import annotations

import os
import sys
from collections import Counter

import pytest

from claude_code_hooks_daemon.utils import link_index


def count_index_lstats(monkeypatch: pytest.MonkeyPatch) -> Counter[str]:
    """Patch ``os.lstat`` so each call made from the link index is tallied by path."""
    seen: Counter[str] = Counter()
    real = os.lstat

    def counting(path: str) -> os.stat_result:
        if sys._getframe(1).f_globals.get("__name__") == link_index.__name__:
            seen[path] += 1
        return real(path)

    monkeypatch.setattr(os, "lstat", counting)
    return seen
