"""The fixture repository the playbook harness judges its probes in.

The harness used to dispatch against whatever checkout it ran in, so a probe's
verdict depended on that checkout's HEAD and branch pool: a detached release
lane denied seven allow-probes with R-GIT-COMMIT-DETACHED-HEAD, and a pool at
its cap denied three more with R-BRANCH-WIP-CAP. These tests pin the property
that removes the dependency: the state is built here, never read from the
checkout under test.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.daemon.hook_probe import response_decision, response_text
from claude_code_hooks_daemon.daemon.playbook_harness import PROBE_DISPATCH_TIMEOUT_SECONDS
from claude_code_hooks_daemon.daemon.server import NoDaemonIdentity, daemon_socket_identity
from claude_code_hooks_daemon.daemon.synthetic_traffic import (
    PROBE_AS_FIELD,
    SYNTHETIC_SOURCE_FIELD,
    TEST_PROBE,
    ProbeThread,
)
from tests.acceptance import playbook_fixture
from tests.acceptance.playbook_fixture import (
    FIXTURE_BRANCH,
    PrivateDaemon,
    build_fixture_repo,
    detach_head,
    private_daemon,
    reattach_head,
)

REPO_ROOT = Path(__file__).resolve().parents[2]

_ISOLATION = {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
}


def _git(directory: Path, *args: str) -> str:
    env = {**os.environ, **_ISOLATION, "GIT_CEILING_DIRECTORIES": str(directory.parent)}
    result = subprocess.run(
        ["git", "-C", str(directory), *args],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    return result.stdout.strip()


@pytest.fixture
def detached_source(tmp_path: Path) -> Path:
    """A source checkout shaped like a release QA lane: detached, other branches present."""
    source = tmp_path / "source"
    source.mkdir()
    _git(source, "init", "-q", "-b", "trunk")
    (source / "tracked.txt").write_text("one\n", encoding="utf-8")
    (source / "sub").mkdir()
    (source / "sub" / "nested.txt").write_text("nested\n", encoding="utf-8")
    _git(source, "add", "-A")
    _git(source, "commit", "-q", "-m", "seed")
    for name in ("wip-a", "wip-b", "wip-c"):
        _git(source, "branch", name)
    _git(source, "checkout", "-q", "--detach")
    (source / "tracked.txt").write_text("edited\n", encoding="utf-8")
    (source / "ignored-untracked.txt").write_text("never copied\n", encoding="utf-8")
    return source


@pytest.fixture(scope="module")
def live_fixture(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Path, PrivateDaemon]]:
    """The checkout's tracked tree as a fixture repo, with a daemon guarding it."""
    fixture = build_fixture_repo(tmp_path_factory.mktemp("live") / "fixture", REPO_ROOT)
    with private_daemon(fixture, REPO_ROOT / "src") as daemon:
        yield fixture, daemon


def _commit_verdict(fixture: Path, daemon: PrivateDaemon, session: str) -> tuple[str, str]:
    """Send a `git commit` through the fixture's own PreToolUse wrapper."""
    payload = _commit_payload(fixture, daemon, session)
    return response_decision(payload), response_text(payload)


def _commit_payload(fixture: Path, daemon: PrivateDaemon, session: str) -> dict[str, Any]:
    """The wrapper's parsed JSON answer to a `git commit` probe ({} when it printed nothing)."""
    event = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": "git commit -m probe"},
        "session_id": session,
        "cwd": str(fixture),
        SYNTHETIC_SOURCE_FIELD: TEST_PROBE,
        PROBE_AS_FIELD: ProbeThread.MAIN.value,
    }
    result = subprocess.run(
        ["bash", str(fixture / ".claude" / "hooks" / "pre-tool-use")],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        cwd=str(fixture),
        timeout=PROBE_DISPATCH_TIMEOUT_SECONDS,
        check=False,
        env=daemon.wrapper_env(),
    )
    raw = result.stdout.strip()
    parsed = json.loads(raw) if raw else {}
    assert isinstance(parsed, dict), raw[:300]
    return parsed


class TestTheDetachedHeadGuardIsJudgedInTheFixture:
    """Success is independent of the checkout under test: both HEAD states are the fixture's."""

    def test_a_commit_on_the_attached_fixture_is_not_denied_as_detached(
        self, live_fixture: tuple[Path, PrivateDaemon]
    ) -> None:
        fixture, daemon = live_fixture
        reattach_head(fixture)
        payload = _commit_payload(fixture, daemon, "fixture-attached")
        decision, text = response_decision(payload), response_text(payload)
        assert payload, "the wrapper printed no response: the daemon was not reached"
        assert "error" not in payload, payload
        assert decision in ("allow", ""), (decision, text[:300])
        # A fail-open wrapper reply also carries no decision; its note names the daemon as absent.
        assert "not running" not in text and "not installed" not in text, text[:300]
        assert "R-GIT-COMMIT-DETACHED-HEAD" not in text, (decision, text[:300])

    def test_a_commit_on_the_detached_fixture_is_denied_by_that_guard(
        self, live_fixture: tuple[Path, PrivateDaemon]
    ) -> None:
        fixture, daemon = live_fixture
        detach_head(fixture)
        try:
            decision, text = _commit_verdict(fixture, daemon, "fixture-detached")
        finally:
            reattach_head(fixture)
        assert decision in ("deny", "block"), (decision, text[:300])
        assert "R-GIT-COMMIT-DETACHED-HEAD" in text


class TestThePrivateDaemonIsControlledInItsOwnEnvironment:
    def test_an_ambient_socket_override_does_not_move_the_fixtures_daemon(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bogus = tmp_path / "ambient.sock"
        monkeypatch.setenv("CLAUDE_HOOKS_SOCKET_PATH", str(bogus))
        fixture = build_fixture_repo(tmp_path / "fx", REPO_ROOT)
        with private_daemon(fixture, REPO_ROOT / "src") as daemon:
            assert daemon.socket_path != bogus
            identity = daemon_socket_identity(daemon.socket_path)
            assert not isinstance(identity, NoDaemonIdentity), identity
            assert os.path.realpath(identity.project_root) == os.path.realpath(fixture)
        assert not playbook_fixture._is_listening(daemon.socket_path)

    def test_a_failed_stop_surfaces(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self._fake_daemon_control(monkeypatch, stop_exit=3)
        with pytest.raises(RuntimeError, match="exited 3"):
            with private_daemon(tmp_path, REPO_ROOT / "src"):
                pass

    def test_a_failed_stop_does_not_hide_the_bodys_own_exception(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._fake_daemon_control(monkeypatch, stop_exit=3)
        with pytest.raises(ValueError, match="body failed") as caught:
            with private_daemon(tmp_path, REPO_ROOT / "src"):
                raise ValueError("body failed")
        assert any("exited 3" in note for note in caught.value.__notes__)

    @pytest.mark.parametrize("variable", ["TEAMCHAT_RUNTIME", "TEAMCHAT_KIT"])
    def test_a_teamchat_seat_of_the_running_session_does_not_reach_the_probes(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, variable: str
    ) -> None:
        """A probe is judged as a session with no team, whoever runs the suite.

        The wrapper stamps these variables onto every payload, so a suite run
        from a teamchat seat made every probe a seat session: the seat denies
        (GitHub #843) then answered ahead of the handler each probe declares.
        """
        monkeypatch.setenv(variable, "/run/teamchat/session")
        assert variable not in PrivateDaemon(socket_path=tmp_path / "d.sock").wrapper_env()
        assert variable not in playbook_fixture._daemon_env(REPO_ROOT / "src")

    @staticmethod
    def _fake_daemon_control(monkeypatch: pytest.MonkeyPatch, *, stop_exit: int) -> None:
        """A start that does nothing, an always-listening socket, and a stop that exits ``stop_exit``."""
        monkeypatch.setattr(playbook_fixture, "_is_listening", lambda _path: True)
        monkeypatch.setattr(
            playbook_fixture,
            "_daemon_command",
            lambda _fixture, verb: [
                sys.executable,
                "-c",
                f"raise SystemExit({stop_exit if verb == 'stop' else 0})",
            ],
        )


class TestTheFixtureRepoIsBuiltNotRead:
    def test_head_is_attached_to_the_named_branch_whatever_the_source_is(
        self, detached_source: Path, tmp_path: Path
    ) -> None:
        fixture = build_fixture_repo(tmp_path / "fx", detached_source)
        assert _git(fixture, "symbolic-ref", "--short", "HEAD") == FIXTURE_BRANCH

    def test_the_branch_pool_is_just_the_one_branch(
        self, detached_source: Path, tmp_path: Path
    ) -> None:
        fixture = build_fixture_repo(tmp_path / "fx", detached_source)
        assert _git(fixture, "for-each-ref", "--format=%(refname)").splitlines() == [
            f"refs/heads/{FIXTURE_BRANCH}"
        ]

    def test_the_tree_is_the_sources_tracked_files_as_edited_on_disk(
        self, detached_source: Path, tmp_path: Path
    ) -> None:
        fixture = build_fixture_repo(tmp_path / "fx", detached_source)
        assert (fixture / "tracked.txt").read_text(encoding="utf-8") == "edited\n"
        assert (fixture / "sub" / "nested.txt").read_text(encoding="utf-8") == "nested\n"
        assert not (fixture / "ignored-untracked.txt").exists()

    def test_the_fixture_starts_clean(self, detached_source: Path, tmp_path: Path) -> None:
        fixture = build_fixture_repo(tmp_path / "fx", detached_source)
        assert _git(fixture, "status", "--porcelain") == ""

    def test_an_existing_destination_is_refused(
        self, detached_source: Path, tmp_path: Path
    ) -> None:
        destination = tmp_path / "fx"
        destination.mkdir()
        with pytest.raises(FileExistsError):
            build_fixture_repo(destination, detached_source)

    def test_detaching_and_reattaching_the_fixture_moves_only_its_own_head(
        self, detached_source: Path, tmp_path: Path
    ) -> None:
        fixture = build_fixture_repo(tmp_path / "fx", detached_source)
        detach_head(fixture)
        assert _git(fixture, "branch", "--show-current") == ""
        reattach_head(fixture)
        assert _git(fixture, "branch", "--show-current") == FIXTURE_BRANCH
        assert _git(detached_source, "branch", "--show-current") == ""
