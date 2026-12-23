"""Tests for BranchRejectDispatchReleaserHandler (GitHub #753).

The dispatch gate records a review nonce as dispatched when it admits the Agent call. A
call the harness then rejects (PostToolUseFailure, for example an agent type that is not
found) starts no agent, so the record is released and the same prompt can be dispatched
again. A dispatch whose agent started keeps the one-agent-per-nonce guarantee.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants import HandlerTag, Priority
from claude_code_hooks_daemon.core import Decision, branch_reject
from claude_code_hooks_daemon.core.branch_reject import DispatchRecord, RejectStore, new_id
from claude_code_hooks_daemon.core.branch_reject_markers import (
    PROMPT_MARKER,
    REVIEWER_AGENT_TYPE,
    STORE_MARKER,
)
from claude_code_hooks_daemon.handlers.post_tool_use_failure.branch_reject_dispatch_releaser import (
    BranchRejectDispatchReleaserHandler,
)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    project = tmp_path / "project"
    project.mkdir()
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    return project.resolve()


@pytest.fixture
def handler(root: Path, monkeypatch: pytest.MonkeyPatch) -> BranchRejectDispatchReleaserHandler:
    monkeypatch.setattr(
        BranchRejectDispatchReleaserHandler, "_project_root", staticmethod(lambda: root)
    )
    return BranchRejectDispatchReleaserHandler()


def _store(root: Path) -> RejectStore:
    return RejectStore(root / BranchesConfig().reject.state_dir)


def _dispatched(root: Path, *, agent_id: str = "") -> str:
    nonce = new_id()
    _store(root).create_dispatch(
        DispatchRecord(nonce=nonce, session_id="s1", tool_use_id="toolu_1", agent_id=agent_id)
    )
    return nonce


def _event(
    nonce: str,
    *,
    session_id: Any = "s1",
    tool_use_id: Any = "toolu_1",
    tool_name: str = "Agent",
    prompt: Any = None,
) -> dict[str, Any]:
    return {
        "hook_event_name": "PostToolUseFailure",
        "session_id": session_id,
        "tool_use_id": tool_use_id,
        "tool_name": tool_name,
        "tool_input": {
            "subagent_type": REVIEWER_AGENT_TYPE,
            "description": "branch review",
            "prompt": f"{PROMPT_MARKER}{nonce}\nReview." if prompt is None else prompt,
        },
        "error": "Agent type 'branch-reject-reviewer' not found",
    }


class TestShape:
    def test_identity(self, handler: BranchRejectDispatchReleaserHandler) -> None:
        assert handler.priority == Priority.BRANCH_REJECT_DISPATCH_RELEASER
        assert not handler.terminal
        assert HandlerTag.NON_TERMINAL in handler.tags

    def test_default_config_is_the_projects_branches_config(
        self, handler: BranchRejectDispatchReleaserHandler
    ) -> None:
        assert isinstance(handler._branches, BranchesConfig)

    def test_matches_a_failed_review_dispatch(
        self, handler: BranchRejectDispatchReleaserHandler
    ) -> None:
        assert handler.matches(_event(new_id()))
        assert handler.matches(_event(new_id(), tool_name="Task"))

    @pytest.mark.parametrize("prompt", ["review this plan", "", None, 7])
    def test_ignores_a_prompt_with_no_nonce(
        self, handler: BranchRejectDispatchReleaserHandler, prompt: Any
    ) -> None:
        event = _event(new_id())
        event["tool_input"]["prompt"] = prompt
        assert not handler.matches(event)

    def test_ignores_other_tools(self, handler: BranchRejectDispatchReleaserHandler) -> None:
        assert not handler.matches(_event(new_id(), tool_name="Bash"))

    @pytest.mark.parametrize("tool_use_id", ["", None, 5])
    def test_ignores_a_call_with_no_tool_use_id(
        self, handler: BranchRejectDispatchReleaserHandler, tool_use_id: Any
    ) -> None:
        assert not handler.matches(_event(new_id(), tool_use_id=tool_use_id))

    def test_ignores_a_non_dict_tool_input(
        self, handler: BranchRejectDispatchReleaserHandler
    ) -> None:
        event = _event(new_id())
        event["tool_input"] = "x"
        assert not handler.matches(event)


class TestReleases:
    def test_a_failed_call_releases_the_dispatch(
        self, handler: BranchRejectDispatchReleaserHandler, root: Path
    ) -> None:
        nonce = _dispatched(root)
        assert handler.handle(_event(nonce)).decision == Decision.ALLOW
        assert _store(root).read_dispatch(nonce) is None

    def test_a_bound_dispatch_keeps_its_guarantee(
        self, handler: BranchRejectDispatchReleaserHandler, root: Path
    ) -> None:
        nonce = _dispatched(root, agent_id="agent-1")
        handler.handle(_event(nonce))
        record = _store(root).read_dispatch(nonce)
        assert record is not None
        assert record.agent_id == "agent-1"

    def test_a_stopped_reviewer_is_not_released(
        self, handler: BranchRejectDispatchReleaserHandler, root: Path
    ) -> None:
        nonce = _dispatched(root)
        _store(root).mark_stop(nonce)
        handler.handle(_event(nonce))
        assert _store(root).read_dispatch(nonce) is not None

    @pytest.mark.parametrize(("session_id", "tool_use_id"), [("s2", "toolu_1"), ("s1", "toolu_2")])
    def test_another_call_releases_nothing(
        self,
        handler: BranchRejectDispatchReleaserHandler,
        root: Path,
        session_id: str,
        tool_use_id: str,
    ) -> None:
        nonce = _dispatched(root)
        handler.handle(_event(nonce, session_id=session_id, tool_use_id=tool_use_id))
        assert _store(root).read_dispatch(nonce) is not None

    def test_no_dispatch_record_writes_nothing(
        self, handler: BranchRejectDispatchReleaserHandler, root: Path
    ) -> None:
        assert handler.handle(_event(new_id())).decision == Decision.ALLOW
        assert not (root / BranchesConfig().reject.state_dir).exists()


class TestAVoteRequestedInAnotherRepository:
    """#895: the failed dispatch is released in the requesting store, not the session's."""

    @pytest.fixture
    def other_repo(self, tmp_path: Path) -> Path:
        project = tmp_path / "other"
        (project / ".claude").mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(project)], check=True)
        config = project / ".claude" / "hooks-daemon.yaml"
        config.write_text('version: "2.0"\n', encoding="utf-8")
        env = {
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.invalid",
            "PATH": "/usr/bin:/bin",
        }
        subprocess.run(["git", "-C", str(project), "add", str(config)], check=True, env=env)
        subprocess.run(["git", "-C", str(project), "commit", "-q", "-m", "c"], check=True, env=env)
        return project.resolve()

    def test_it_releases_in_the_requesting_store(
        self,
        handler: BranchRejectDispatchReleaserHandler,
        root: Path,
        other_repo: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        nonce = _dispatched(other_repo)
        mine = _dispatched(root)
        prompt = f"{PROMPT_MARKER}{nonce}\n{STORE_MARKER}{_store(other_repo).root}\nReview."
        with caplog.at_level("INFO"):
            assert handler.handle(_event(nonce, prompt=prompt)).decision == Decision.ALLOW
        assert _store(other_repo).read_dispatch(nonce) is None
        assert _store(root).read_dispatch(mine) is not None
        assert str(_store(other_repo).root) in caplog.text

    def test_an_unvetted_store_releases_nothing(
        self, handler: BranchRejectDispatchReleaserHandler, root: Path, other_repo: Path
    ) -> None:
        nonce = _dispatched(other_repo)
        prompt = f"{PROMPT_MARKER}{nonce}\n{STORE_MARKER}{other_repo / 'elsewhere'}\nReview."
        assert handler.handle(_event(nonce, prompt=prompt)).decision == Decision.ALLOW
        assert _store(other_repo).read_dispatch(nonce) is not None


class TestFailsQuietly:
    def test_unreadable_record_allows_and_stays(
        self, handler: BranchRejectDispatchReleaserHandler, root: Path
    ) -> None:
        nonce = new_id()
        path = root / BranchesConfig().reject.state_dir / "dispatches" / f"{nonce}.json"
        path.parent.mkdir(parents=True)
        path.write_text("{not json", encoding="utf-8")
        assert handler.handle(_event(nonce)).decision == Decision.ALLOW
        assert path.read_text(encoding="utf-8") == "{not json"

    def test_uninitialised_project_root_allows(
        self,
        handler: BranchRejectDispatchReleaserHandler,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def uninitialised() -> Path:
            raise RuntimeError("ProjectContext not initialised")

        monkeypatch.setattr(
            BranchRejectDispatchReleaserHandler, "_project_root", staticmethod(uninitialised)
        )
        assert handler.handle(_event(new_id())).decision == Decision.ALLOW

    def test_main_checkout_failure_allows_and_keeps_the_record(
        self,
        handler: BranchRejectDispatchReleaserHandler,
        root: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        nonce = _dispatched(root)

        def broken(repo: Path) -> Path:
            raise OSError("git unavailable")

        monkeypatch.setattr(branch_reject, "main_checkout", broken)
        assert handler.handle(_event(nonce)).decision == Decision.ALLOW
        assert _store(root).read_dispatch(nonce) is not None


def test_acceptance_tests_declared(handler: BranchRejectDispatchReleaserHandler) -> None:
    tests = handler.get_acceptance_tests()
    assert tests
    assert all(t.expected_decision == Decision.ALLOW for t in tests)
