"""`invoke.sh` prints who authorised the release (Plan 00643 Task 1.7).

The teamchat route leaves ``untracked/release-authorisation.json``; invoke.sh
honours it once, only when fresh and only for the args it was written for.
"""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

import pytest

from claude_code_hooks_daemon.constants import Timeout

_REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[2]
_RELEASE_INVOKE: Final[Path] = _REPO_ROOT / ".claude" / "skills" / "release" / "invoke.sh"
_STATE: Final[str] = "untracked/release-authorisation.json"
_USED: Final[str] = "untracked/release-authorisation.used.json"


def _invoke(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(_RELEASE_INVOKE), *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
        timeout=Timeout.REQUEST_DEFAULT,
    )


def _write_state(root: Path, args: list[str], age: timedelta = timedelta(minutes=5)) -> None:
    path = root / _STATE
    path.parent.mkdir(exist_ok=True)
    accepted = datetime.now(UTC) - age
    path.write_text(
        json.dumps({"event_id": "$evt1", "args": args, "accepted_at": accepted.isoformat()}),
        encoding="utf-8",
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True, capture_output=True)
    return tmp_path


class TestAuthorisedBy:
    def test_terminal_without_a_file(self, repo: Path) -> None:
        result = _invoke(repo, "patch")
        assert result.returncode == 0, result.stderr
        assert "authorised_by: terminal" in result.stdout

    def test_terminal_outside_a_repository(self, tmp_path: Path) -> None:
        result = _invoke(tmp_path)
        assert result.returncode == 0, result.stderr
        assert "authorised_by: terminal" in result.stdout

    def test_teamchat_when_fresh_and_args_match(self, repo: Path) -> None:
        _write_state(repo, ["patch"])
        result = _invoke(repo, "patch")
        assert "authorised_by: teamchat:$evt1" in result.stdout

    def test_teamchat_with_no_args(self, repo: Path) -> None:
        _write_state(repo, [])
        assert "authorised_by: teamchat:$evt1" in _invoke(repo).stdout

    def test_file_is_consumed_and_cannot_authorise_twice(self, repo: Path) -> None:
        _write_state(repo, ["patch"])
        _invoke(repo, "patch")
        assert not (repo / _STATE).exists()
        assert (repo / _USED).exists()
        assert "authorised_by: terminal" in _invoke(repo, "patch").stdout

    def test_args_mismatch_is_terminal_and_keeps_the_file(self, repo: Path) -> None:
        _write_state(repo, ["patch"])
        assert "authorised_by: terminal" in _invoke(repo, "minor").stdout
        assert (repo / _STATE).exists()

    def test_stale_file_is_terminal(self, repo: Path) -> None:
        _write_state(repo, ["patch"], age=timedelta(hours=25))
        assert "authorised_by: terminal" in _invoke(repo, "patch").stdout

    def test_malformed_file_is_terminal(self, repo: Path) -> None:
        (repo / "untracked").mkdir()
        (repo / _STATE).write_text("not json", encoding="utf-8")
        result = _invoke(repo, "patch")
        assert result.returncode == 0, result.stderr
        assert "authorised_by: terminal" in result.stdout

    def test_releasing_md_says_to_record_it(self) -> None:
        text = (_REPO_ROOT / "CLAUDE" / "development" / "RELEASING.md").read_text()
        assert "authorised_by:" in text
        assert "release-authorisation.used.json" in text
