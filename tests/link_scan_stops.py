"""Ways to stop the project link scan in a test, by budget or by an unknown (GitHub #958).

The owner's rule for the secret guard: it warns, and never fails closed, on what
it could not judge. A scan stopped by its cap is a budget stop, so a word read
after a computed move is allowed with an advisory. A scan stopped because a
directory cannot be listed is not, and that word is still denied. A test that
pins either verdict uses the matching helper here.
"""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.utils import bounded_walk
from claude_code_hooks_daemon.utils import secret_file_matching as sfm


def stop_on_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    """No link index, and a fallback walk that stops at its directory cap (a budget stop)."""
    monkeypatch.setattr(sfm, "_scan_from_index", lambda _root: None)
    monkeypatch.setattr(sfm, "LINK_SCAN_DIRECTORY_CAP", 1)


def stop_on_unlisted(monkeypatch: pytest.MonkeyPatch) -> None:
    """No link index, and a fallback walk that reports a directory it cannot list."""
    monkeypatch.setattr(sfm, "_scan_from_index", lambda _root: None)
    walk = sfm._walk_project_links

    def unlisted(root: str) -> bounded_walk.Bounded[sfm.LinkScan]:
        return bounded_walk.stopped(walk(root).value, sfm._SCAN_UNLISTED)

    monkeypatch.setattr(sfm, "_walk_project_links", unlisted)
