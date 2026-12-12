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
_ROUTE: Final[str] = "untracked/release-route"


def _invoke(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(_RELEASE_INVOKE), *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
        timeout=Timeout.REQUEST_DEFAULT,
    )


_TOKEN: Final[str] = "teamchat:$evt1"
_MAX_AGE: Final[timedelta] = timedelta(hours=24)


def _write_state(
    root: Path,
    args: list[str],
    age: timedelta = timedelta(minutes=5),
    valid_until_ms: int | None = None,
) -> None:
    path = root / _STATE
    path.parent.mkdir(exist_ok=True)
    now = datetime.now(UTC)
    sent_ms = int((now - age).timestamp() * 1000)
    path.write_text(
        json.dumps(
            {
                "event_id": "$evt1",
                "args": args,
                "accepted_at": now.isoformat(),
                "sent_ms": sent_ms,
                "valid_until_ms": (
                    sent_ms + int(_MAX_AGE.total_seconds() * 1000)
                    if valid_until_ms is None
                    else valid_until_ms
                ),
            }
        ),
        encoding="utf-8",
    )


def _assert_refused(result: subprocess.CompletedProcess[str], reason: str) -> None:
    """A given token that fails its check prints one stderr line and no prompt."""
    assert result.returncode == _EXIT_REFUSED, result.stderr
    assert result.stdout == ""
    lines = result.stderr.strip().splitlines()
    assert len(lines) == 1, result.stderr
    assert lines[0].startswith("release refused: teamchat:"), lines[0]
    assert reason in lines[0], lines[0]


#: invoke.sh's documented exit status for a refused teamchat token (RELEASING.md).
_EXIT_REFUSED = 3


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

    def test_teamchat_when_token_fresh_and_args_match(self, repo: Path) -> None:
        _write_state(repo, ["patch"])
        result = _invoke(repo, "patch", _TOKEN)
        assert "authorised_by: teamchat:$evt1" in result.stdout
        assert "Version: patch" in result.stdout

    def test_teamchat_with_no_args(self, repo: Path) -> None:
        _write_state(repo, [])
        assert "authorised_by: teamchat:$evt1" in _invoke(repo, _TOKEN).stdout

    def test_plain_terminal_release_does_not_use_the_file(self, repo: Path) -> None:
        _write_state(repo, ["patch"])
        assert "authorised_by: terminal" in _invoke(repo, "patch").stdout
        assert (repo / _STATE).exists()
        assert not (repo / _USED).exists()

    def test_plain_terminal_release_with_no_args_does_not_use_the_file(self, repo: Path) -> None:
        _write_state(repo, [])
        assert "authorised_by: terminal" in _invoke(repo).stdout
        assert (repo / _STATE).exists()

    def test_token_for_another_event_is_refused(self, repo: Path) -> None:
        _write_state(repo, ["patch"])
        result = _invoke(repo, "patch", "teamchat:$other")
        _assert_refused(result, "event")
        assert (repo / _STATE).exists()

    def test_invoke_leaves_the_file_for_stage_0_to_consume(self, repo: Path) -> None:
        """#646 part B: a stopped attempt must not burn the authorisation."""
        _write_state(repo, ["patch"])
        first = _invoke(repo, "patch", _TOKEN)
        assert first.returncode == 0, first.stderr
        assert (repo / _STATE).exists()
        assert not (repo / _USED).exists()
        again = _invoke(repo, "patch", _TOKEN)
        assert "authorised_by: teamchat:$evt1" in again.stdout

    def test_stage_0_command_carries_the_consume_token(self, repo: Path) -> None:
        _write_state(repo, ["patch"])
        out = _invoke(repo, "patch", _TOKEN).stdout
        assert "release-slate-check --consume 'teamchat:$evt1'" in out

    def test_terminal_stage_0_command_has_no_consume(self, repo: Path) -> None:
        assert "--consume" not in _invoke(repo, "patch").stdout

    def test_a_used_file_cannot_authorise_again(self, repo: Path) -> None:
        _write_state(repo, ["patch"])
        (repo / _STATE).rename(repo / _USED)
        _assert_refused(_invoke(repo, "patch", _TOKEN), "missing")

    def test_args_mismatch_is_refused_and_keeps_the_file(self, repo: Path) -> None:
        _write_state(repo, ["patch"])
        _assert_refused(_invoke(repo, "minor", _TOKEN), "args")
        assert (repo / _STATE).exists()

    def test_token_is_not_taken_as_the_version(self, repo: Path) -> None:
        _write_state(repo, ["patch", "hotfix"])
        out = _invoke(repo, "patch", "hotfix", _TOKEN).stdout
        assert "Version: patch" in out
        assert "authorised_by: teamchat:$evt1" in out

    def test_resumed_release_does_not_consume_the_file(self, repo: Path) -> None:
        _write_state(repo, ["patch"])
        (repo / "untracked" / "release-state.json").write_text("{}", encoding="utf-8")
        result = _invoke(repo, "patch", _TOKEN)
        assert result.returncode == 0, result.stderr
        assert "authorised_by: terminal" in result.stdout
        assert "in flight" in result.stderr
        assert (repo / _STATE).exists()
        assert not (repo / _USED).exists()

    def test_token_without_a_file_is_refused(self, repo: Path) -> None:
        _assert_refused(_invoke(repo, "patch", _TOKEN), "missing")

    def test_token_outside_a_repository_is_refused(self, tmp_path: Path) -> None:
        _assert_refused(_invoke(tmp_path, "patch", _TOKEN), "repository")

    def test_stale_state_file_is_refused_with_a_reason(self, repo: Path) -> None:
        _write_state(repo, ["patch"], age=timedelta(hours=25))
        _assert_refused(_invoke(repo, "patch", _TOKEN), "window")

    def test_future_stamped_file_never_authorises(self, repo: Path) -> None:
        _write_state(repo, ["patch"], age=timedelta(hours=-2))
        _assert_refused(_invoke(repo, "patch", _TOKEN), "window")
        assert (repo / _STATE).exists()

    def test_file_without_valid_until_is_refused(self, repo: Path) -> None:
        _write_state(repo, ["patch"])
        state = json.loads((repo / _STATE).read_text(encoding="utf-8"))
        del state["valid_until_ms"]
        (repo / _STATE).write_text(json.dumps(state), encoding="utf-8")
        _assert_refused(_invoke(repo, "patch", _TOKEN), "unreadable")

    def test_age_counts_from_the_message_not_its_acceptance(self, repo: Path) -> None:
        # Accepted just now, but the message itself was sent 25 hours ago.
        _write_state(repo, ["patch"], age=timedelta(hours=25))
        state = json.loads((repo / _STATE).read_text(encoding="utf-8"))
        assert datetime.fromisoformat(state["accepted_at"]) > datetime.now(UTC) - timedelta(
            minutes=1
        )
        _assert_refused(_invoke(repo, "patch", _TOKEN), "window")

    def test_malformed_file_is_refused(self, repo: Path) -> None:
        (repo / "untracked").mkdir()
        (repo / _STATE).write_text("not json", encoding="utf-8")
        _assert_refused(_invoke(repo, "patch", _TOKEN), "unreadable")

    def test_releasing_md_says_to_record_it(self) -> None:
        text = (_REPO_ROOT / "CLAUDE" / "development" / "RELEASING.md").read_text()
        assert "authorised_by:" in text
        assert "release-authorisation.used.json" in text


class TestRouteRecord:
    """#657: invoke.sh records the route itself, so Step 13 need not trust the state file."""

    def _route(self, repo: Path) -> str:
        return (repo / _ROUTE).read_text(encoding="utf-8").strip()

    def test_a_terminal_start_records_terminal(self, repo: Path) -> None:
        assert _invoke(repo, "patch").returncode == 0
        assert self._route(repo) == "terminal"

    def test_an_accepted_token_records_the_teamchat_route(self, repo: Path) -> None:
        _write_state(repo, ["patch"])
        assert _invoke(repo, "patch", _TOKEN).returncode == 0
        assert self._route(repo) == "teamchat:$evt1"

    def test_a_refused_token_records_nothing(self, repo: Path) -> None:
        _write_state(repo, ["patch"])
        _invoke(repo, "minor", _TOKEN)
        assert not (repo / _ROUTE).exists()

    def test_a_resumed_release_leaves_the_record(self, repo: Path) -> None:
        (repo / "untracked").mkdir()
        (repo / _ROUTE).write_text("teamchat:$evt1\n", encoding="utf-8")
        (repo / "untracked" / "release-state.json").write_text("{}", encoding="utf-8")
        _invoke(repo, "patch")
        assert self._route(repo) == "teamchat:$evt1"

    def test_a_tokenless_rerun_keeps_a_pending_teamchat_route(self, repo: Path) -> None:
        _write_state(repo, ["patch"])
        _invoke(repo, "patch", _TOKEN)
        again = _invoke(repo, "patch")
        assert again.returncode == 0, again.stderr
        assert self._route(repo) == "teamchat:$evt1"
        assert "authorised_by: teamchat:$evt1" in again.stdout
        assert "--consume 'teamchat:$evt1'" in again.stdout

    def test_a_tokenless_run_after_the_consume_records_terminal(self, repo: Path) -> None:
        _write_state(repo, ["patch"])
        _invoke(repo, "patch", _TOKEN)
        (repo / _STATE).rename(repo / _USED)
        assert _invoke(repo, "patch").returncode == 0
        assert self._route(repo) == "terminal"
