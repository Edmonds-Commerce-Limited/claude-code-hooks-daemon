"""Shared fixtures for the utils tests."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from claude_code_hooks_daemon.utils import link_index


@pytest.fixture(autouse=True)
def _trees_under_tmp_are_watchable(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Let the link index watch synthetic trees wherever the temp directory lives.

    The temp directory of a container is usually an overlay, which the directory
    watch deliberately does not trust (a write straight to a layer raises no
    event). The tests exercise the watch itself, so they take the filesystem check
    as passed; which filesystems pass is tested on synthetic mount tables in
    ``test_link_watch.py``.
    """
    monkeypatch.setattr(link_index, "watchable_filesystem", lambda root: True)
    yield
