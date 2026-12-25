"""Two daemons in one checkout do not act on each other's usage reading (GitHub #1166).

A container and its host can work in the same checkout on different accounts. Both write the
one snapshot file, so a daemon without a reading of its own took the other account's.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import usage_snapshot
from claude_code_hooks_daemon.core.session_state_document import build_session_state
from claude_code_hooks_daemon.core.usage_snapshot import UsageTracker, usage_state_file

_NOW = 1_700_000_000.0


def _event(percentage: float) -> dict[str, Any]:
    window = {"used_percentage": percentage, "resets_at": int(_NOW) + 200_000}
    return {"rate_limits": {"seven_day": window}}


def _on_host(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    monkeypatch.setattr(usage_snapshot.socket, "gethostname", lambda: name)


@pytest.fixture
def state_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A snapshot file the daemon on ``one`` wrote at 97 percent."""
    path = usage_state_file(tmp_path)
    _on_host(monkeypatch, "one")
    UsageTracker().update_from_status_event(_event(97), now=_NOW, state_file=path)
    return path


def test_a_daemon_on_another_host_has_no_reading_until_its_own(
    state_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _on_host(monkeypatch, "two")
    tracker = UsageTracker()
    assert tracker.latest(now=_NOW, state_file=state_file) is None
    tracker.update_from_status_event(_event(65), now=_NOW, state_file=state_file)
    snapshot = tracker.latest(now=_NOW, state_file=state_file)
    assert snapshot is not None and snapshot.seven_day is not None
    assert snapshot.seven_day.used_percentage == 65


def test_a_restarted_daemon_on_the_same_host_still_has_its_reading(state_file: Path) -> None:
    snapshot = UsageTracker().latest(now=_NOW, state_file=state_file)
    assert snapshot is not None and snapshot.seven_day is not None
    assert snapshot.seven_day.used_percentage == 97


def test_a_file_that_names_no_writer_is_read(
    state_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = json.loads(state_file.read_text())
    del data["writer"]
    state_file.write_text(json.dumps(data))
    _on_host(monkeypatch, "two")
    assert UsageTracker().latest(now=_NOW, state_file=state_file) is not None


def test_the_file_does_not_name_the_host(state_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _on_host(monkeypatch, "a-private-host-name")
    UsageTracker().update_from_status_event(_event(50), now=_NOW, state_file=state_file)
    assert "a-private-host-name" not in state_file.read_text()


def test_the_session_state_document_reports_either_reading(
    state_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A supervisor on the host asks about the daemon in the container."""
    _on_host(monkeypatch, "two")
    document = build_session_state("s", modes=[], untracked_dir=state_file.parent, now=_NOW)
    assert "97" in json.dumps(document)
