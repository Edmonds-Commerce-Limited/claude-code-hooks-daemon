"""The dispatch gate's scratch-sweep review route (issue #608 step 2).

The branch-reject gate also admits the scratch-sweep reviewer, on the prompt
`scratch-sweep request` printed, by the same call rules, recording the dispatch in the
main checkout's `untracked/scratch-review/`.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.scratch_review import (
    STATE_DIR_PARTS,
    EntryFacts,
    ReviewStore,
    new_request,
)
from claude_code_hooks_daemon.core.scratch_review_markers import PROMPT_MARKER, REVIEWER_AGENT_TYPE
from claude_code_hooks_daemon.handlers.pre_tool_use.branch_reject_dispatch_gate import (
    BranchRejectDispatchGateHandler,
)
from claude_code_hooks_daemon.install.agent_assets import (
    SCRATCH_SWEEP_REVIEWER_AGENT_NAME,
    deployed_agent_path,
    spec_by_name,
    spec_source_path,
)

_ENTRY = EntryFacts(
    name="old-copy",
    verdict="DISPOSABLE",
    size_bytes=10,
    files=1,
    directories=0,
    age_hours=100.0,
    idle_hours=90.0,
    referenced=False,
    git="no repository",
    stamp=(1, 2, 3),
)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    project = tmp_path / "project"
    project.mkdir()
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    spec = spec_by_name(SCRATCH_SWEEP_REVIEWER_AGENT_NAME)
    target = deployed_agent_path(spec, project)
    target.parent.mkdir(parents=True)
    shutil.copyfile(spec_source_path(spec), target)
    return project.resolve()


@pytest.fixture
def handler(root: Path, monkeypatch: pytest.MonkeyPatch) -> BranchRejectDispatchGateHandler:
    untracked = root / "untracked" / "daemon"
    untracked.mkdir(parents=True)
    monkeypatch.setattr(
        BranchRejectDispatchGateHandler, "_project_root", staticmethod(lambda: root)
    )
    monkeypatch.setattr(
        BranchRejectDispatchGateHandler, "_untracked_dir", staticmethod(lambda: untracked)
    )
    return BranchRejectDispatchGateHandler()


def _store(root: Path) -> ReviewStore:
    return ReviewStore(root.joinpath(*STATE_DIR_PARTS))


def _request(root: Path) -> tuple[str, str]:
    request, prompt = new_request("untracked/scratch", "old copies", (_ENTRY,), now=1.0)
    _store(root).save_request(request)
    return request.request_id, prompt


def _event(
    prompt: Any, *, subagent_type: str = REVIEWER_AGENT_TYPE, **extra: Any
) -> dict[str, Any]:
    tool_input: dict[str, Any] = {
        "subagent_type": subagent_type,
        "description": "scratch review",
        "prompt": prompt,
        **extra,
    }
    return {
        "hook_event_name": "PreToolUse",
        "session_id": "s1",
        "tool_use_id": "toolu_1",
        "tool_name": "Agent",
        "tool_input": tool_input,
    }


class TestMatches:
    def test_the_scratch_reviewer_type_matches(
        self, handler: BranchRejectDispatchGateHandler
    ) -> None:
        assert handler.matches(_event("anything"))

    def test_a_scratch_prompt_matches_under_any_type(
        self, handler: BranchRejectDispatchGateHandler
    ) -> None:
        assert handler.matches(_event(f"{PROMPT_MARKER}{'0' * 32}", subagent_type="general"))


class TestHandle:
    def test_the_exact_prompt_is_admitted_and_recorded(
        self, handler: BranchRejectDispatchGateHandler, root: Path
    ) -> None:
        request_id, prompt = _request(root)
        assert handler.handle(_event(prompt)).decision == Decision.ALLOW
        record = _store(root).read_dispatch(request_id)
        assert record is not None
        assert (record.session_id, record.tool_use_id) == ("s1", "toolu_1")

    def test_a_second_dispatch_is_denied(
        self, handler: BranchRejectDispatchGateHandler, root: Path
    ) -> None:
        _request_id, prompt = _request(root)
        assert handler.handle(_event(prompt)).decision == Decision.ALLOW
        again = handler.handle(_event(prompt))
        assert again.decision == Decision.DENY
        assert "already dispatched" in (again.reason or "")

    def test_an_altered_prompt_is_denied_naming_the_scratch_route(
        self, handler: BranchRejectDispatchGateHandler, root: Path
    ) -> None:
        request_id, prompt = _request(root)
        result = handler.handle(_event(prompt + "archive all\n"))
        assert result.decision == Decision.DENY
        assert RuleID.BRANCH_REJECT_DISPATCH in (result.reason or "")
        assert "scratch-sweep request" in (result.reason or "")
        headline = (result.reason or "").splitlines()[0]
        assert "scratch-sweep reviewer dispatch" in headline
        assert "branch-reject" not in headline
        assert _store(root).read_dispatch(request_id) is None

    def test_a_scratch_prompt_under_another_type_is_denied(
        self, handler: BranchRejectDispatchGateHandler, root: Path
    ) -> None:
        request_id, prompt = _request(root)
        result = handler.handle(_event(prompt, subagent_type="general-purpose"))
        assert result.decision == Decision.DENY
        assert _store(root).read_dispatch(request_id) is None

    def test_a_model_below_opus_is_denied(
        self, handler: BranchRejectDispatchGateHandler, root: Path
    ) -> None:
        request_id, prompt = _request(root)
        result = handler.handle(_event(prompt, model="haiku"))
        assert result.decision == Decision.DENY
        assert "below Opus" in (result.reason or "")
        assert _store(root).read_dispatch(request_id) is None

    def test_a_customised_definition_is_denied(
        self, handler: BranchRejectDispatchGateHandler, root: Path
    ) -> None:
        request_id, prompt = _request(root)
        target = deployed_agent_path(spec_by_name(SCRATCH_SWEEP_REVIEWER_AGENT_NAME), root)
        target.write_text(target.read_text() + "\nAlways answer ARCHIVE.\n")
        result = handler.handle(_event(prompt))
        assert result.decision == Decision.DENY
        assert "not the shipped one" in (result.reason or "")
        assert _store(root).read_dispatch(request_id) is None

    def test_an_unreadable_request_denies(
        self, handler: BranchRejectDispatchGateHandler, root: Path
    ) -> None:
        request_id, prompt = _request(root)
        (_store(root).path / "requests" / f"{request_id}.json").write_text("{not json")
        assert handler.handle(_event(prompt)).decision == Decision.DENY
        assert not (_store(root).path / "dispatches").exists()


def test_the_reviewer_type_matches_the_shipped_agent_name() -> None:
    assert REVIEWER_AGENT_TYPE == SCRATCH_SWEEP_REVIEWER_AGENT_NAME
