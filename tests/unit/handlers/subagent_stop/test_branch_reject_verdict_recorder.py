"""Tests for BranchRejectVerdictRecorderHandler (Plan 00620 Task 2.2 item 5).

The SubagentStop recorder is a thin shell over ``core.branch_reject.record_review_stop``:
it resolves the reviewer's own transcript and ``meta.json``, takes the reply strictly
from the payload, and lets the core decide. It never blocks a stop. Every failure writes
no verdict, which is the closed state: no verdict, no removal.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants import HandlerTag, Priority
from claude_code_hooks_daemon.core import Decision, branch_reject
from claude_code_hooks_daemon.core.branch_reject import (
    DECISION_CONCEDE,
    REVIEWER_AGENT_TYPE,
    VERDICT_BLOCK_END,
    VERDICT_BLOCK_START,
    AgentPointer,
    DispatchCall,
    Inventory,
    RejectError,
    RejectRequest,
    RejectStore,
    admit_dispatch,
    bind_agent,
    compose_prompt,
    new_id,
    prompt_digest,
)
from claude_code_hooks_daemon.handlers.subagent_stop import (
    branch_reject_verdict_recorder as recorder,
)
from claude_code_hooks_daemon.handlers.subagent_stop.branch_reject_verdict_recorder import (
    BranchRejectVerdictRecorderHandler,
)
from claude_code_hooks_daemon.handlers.subagent_stop.subagent_report_size_blocker import (
    SubagentReportSizeBlockerHandler,
)
from claude_code_hooks_daemon.install.config_migrations import unreleased_manifests_dir

OPUS = "claude-opus-5-5"
SESSION = "s1"
TOOL_USE = "toolu_1"
AGENT = "a0123456789abcdef"
SHA_A = "3" * 40
TIP = "1" * 40
DEFAULT = "2" * 40


@pytest.fixture
def root(tmp_path: Path) -> Path:
    project = tmp_path / "project"
    project.mkdir()
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    return project.resolve()


@pytest.fixture
def handler(root: Path, monkeypatch: pytest.MonkeyPatch) -> BranchRejectVerdictRecorderHandler:
    monkeypatch.setattr(
        BranchRejectVerdictRecorderHandler, "_project_root", staticmethod(lambda: root)
    )
    return BranchRejectVerdictRecorderHandler()


def _store(root: Path) -> RejectStore:
    return RejectStore(root / BranchesConfig().reject.state_dir)


def _requested(root: Path, *, named: bool = False) -> tuple[RejectRequest, str]:
    """A request, its dispatch admitted and bound to AGENT, as the gate and binder leave it.

    ``named`` makes the prompt carry the store line, as a current ``branch-reject request`` does.
    """
    store = _store(root)
    nonce = new_id()
    prompt = compose_prompt(
        nonce=nonce,
        branch="feat",
        tip=TIP,
        default_sha=DEFAULT,
        commits=((SHA_A, "subject"),),
        paths=("src/feature.py",),
        reasons="superseded by the merged rewrite",
        store=store.root if named else None,
    )
    request = RejectRequest(
        nonce=nonce,
        branch="feat",
        tip=TIP,
        default_sha=DEFAULT,
        inventory=Inventory(commits=(SHA_A,), paths=("src/feature.py",)),
        reviewers_required=1,
        prompt_sha256=prompt_digest(prompt),
        created_at=1_800_000_000.0 - 60,
    )
    store.write_request(request)
    admit_dispatch(
        DispatchCall(
            session_id=SESSION,
            tool_use_id=TOOL_USE,
            subagent_type=REVIEWER_AGENT_TYPE,
            prompt=prompt,
            predicted_family="opus",
            resume=False,
            definition_current=True,
        ),
        store,
    )
    assert bind_agent(store, nonce, session_id=SESSION, tool_use_id=TOOL_USE, agent_id=AGENT)
    return request, prompt


def _reply(request: RejectRequest) -> str:
    return "\n".join(
        [
            "I read every commit.",
            "",
            f"{VERDICT_BLOCK_START} nonce={request.nonce} tip={request.tip}",
            f"commit {SHA_A} {DECISION_CONCEDE}: scratch work",
            f"path src/feature.py {DECISION_CONCEDE}: scratch file",
            f"overall {DECISION_CONCEDE}",
            VERDICT_BLOCK_END,
        ]
    )


def _rec(kind: str, **fields: Any) -> dict[str, Any]:
    return {"isSidechain": True, "agentId": AGENT, "sessionId": SESSION, "type": kind, **fields}


def _transcript(
    directory: Path, prompt: str, reply: str, *, meta: dict[str, Any] | None = None
) -> Path:
    """``agent-<id>.jsonl`` and its ``meta.json``, in the shape of a live agent's."""
    directory.mkdir(parents=True, exist_ok=True)
    records = [
        _rec("user", promptId="p1", message={"role": "user", "content": prompt}),
        _rec(
            "assistant",
            message={
                "role": "assistant",
                "model": OPUS,
                "content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}],
            },
        ),
        _rec(
            "user",
            message={
                "role": "user",
                "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}],
            },
        ),
        _rec(
            "assistant",
            message={
                "role": "assistant",
                "model": OPUS,
                "content": [{"type": "text", "text": reply}],
            },
        ),
    ]
    path = directory / f"agent-{AGENT}.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    if meta is None:
        meta = {"agentType": REVIEWER_AGENT_TYPE, "toolUseId": TOOL_USE, "model": "opus"}
    if meta:
        (directory / f"agent-{AGENT}.meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return path


def _event(transcript: Path, reply: Any, **overrides: Any) -> dict[str, Any]:
    event: dict[str, Any] = {
        "hook_event_name": "SubagentStop",
        "session_id": SESSION,
        "transcript_path": str(transcript.parent.parent / f"{SESSION}.jsonl"),
        "stop_hook_active": False,
        "agent_id": AGENT,
        "agent_type": REVIEWER_AGENT_TYPE,
        "agent_transcript_path": str(transcript),
        "last_assistant_message": reply,
    }
    event.update(overrides)
    return event


def _state_files(root: Path, sub: str) -> list[str]:
    directory = root / BranchesConfig().reject.state_dir / sub
    if not directory.exists():
        return []
    return sorted(p.name for p in directory.iterdir() if p.is_file())


def _setup(root: Path, tmp_path: Path) -> tuple[RejectRequest, Path, str]:
    request, prompt = _requested(root)
    reply = _reply(request)
    transcript = _transcript(tmp_path / "transcripts" / SESSION / "subagents", prompt, reply)
    return request, transcript, reply


class TestShape:
    def test_identity(self, handler: BranchRejectVerdictRecorderHandler) -> None:
        assert handler.priority == Priority.BRANCH_REJECT_VERDICT_RECORDER == 13
        assert handler.terminal is False
        assert HandlerTag.NON_TERMINAL in handler.tags
        assert HandlerTag.WORKFLOW in handler.tags
        assert HandlerTag.BLOCKING not in handler.tags
        assert HandlerTag.SAFETY not in handler.tags
        assert handler.get_claude_md() is None

    def test_declares_branches_for_registry_injection(self) -> None:
        assert isinstance(BranchRejectVerdictRecorderHandler()._branches, BranchesConfig)


class TestMatches:
    def test_matches_a_reviewer_stop(
        self, handler: BranchRejectVerdictRecorderHandler, tmp_path: Path
    ) -> None:
        assert handler.matches(_event(tmp_path / "agent.jsonl", "x")) is True

    @pytest.mark.parametrize("active", [True, "true", 1, None])
    def test_matches_a_re_entry_stop(
        self, handler: BranchRejectVerdictRecorderHandler, tmp_path: Path, active: Any
    ) -> None:
        event = _event(tmp_path / "agent.jsonl", "x", stop_hook_active=active)
        assert handler.matches(event) is True

    @pytest.mark.parametrize("agent_type", ["Explore", "fork", "", None, 5])
    def test_ignores_other_agents(
        self, handler: BranchRejectVerdictRecorderHandler, tmp_path: Path, agent_type: Any
    ) -> None:
        event = _event(tmp_path / "agent.jsonl", "x", agent_type=agent_type)
        assert handler.matches(event) is False

    def test_ignores_a_synthetic_stop(
        self,
        handler: BranchRejectVerdictRecorderHandler,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(recorder, "is_synthetic_event", lambda _event: True)
        assert handler.matches(_event(tmp_path / "agent.jsonl", "x")) is False

    def test_matches_never_reads_the_store(
        self,
        handler: BranchRejectVerdictRecorderHandler,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def explode() -> Path:
            raise AssertionError("matches must be store-free")

        monkeypatch.setattr(
            BranchRejectVerdictRecorderHandler, "_project_root", staticmethod(explode)
        )
        assert handler.matches(_event(tmp_path / "missing" / "agent.jsonl", "x")) is True


class TestHandle:
    @pytest.mark.parametrize("error", [KeyError("message"), AttributeError("get"), IndexError()])
    def test_an_unexpected_lookup_error_never_blocks_the_stop(
        self,
        handler: BranchRejectVerdictRecorderHandler,
        root: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        error: Exception,
    ) -> None:
        """Strict mode turns a handler crash into a deny, so the recorder must not crash."""
        _request, transcript, reply = _setup(root, tmp_path)

        def _raise(*_args: object, **_kwargs: object) -> str:
            raise error

        monkeypatch.setattr(branch_reject, "record_review_stop", _raise)
        result = handler.handle(_event(transcript, reply))
        assert result.decision == Decision.ALLOW
        assert _state_files(root, "verdicts") == []

    def test_a_clean_stop_records_the_verdict(
        self, handler: BranchRejectVerdictRecorderHandler, root: Path, tmp_path: Path
    ) -> None:
        request, transcript, reply = _setup(root, tmp_path)
        result = handler.handle(_event(transcript, reply))
        assert result.decision == Decision.ALLOW
        assert _state_files(root, "verdicts") == [f"{request.nonce}.json"]
        verdict = _store(root).read_verdict(request.nonce)
        assert verdict is not None
        assert verdict.reviewer.agent_id == AGENT
        assert verdict.reviewer.models == (OPUS,)

    def test_the_dispatch_agent_id_and_ledger_are_untouched(
        self, handler: BranchRejectVerdictRecorderHandler, root: Path, tmp_path: Path
    ) -> None:
        request, transcript, reply = _setup(root, tmp_path)
        before = _store(root).read_dispatch(request.nonce)
        handler.handle(_event(transcript, reply))
        assert _store(root).read_dispatch(request.nonce) == before
        ledger = root / BranchesConfig().reject.ledger_path
        assert not ledger.exists()

    def test_a_second_stop_withdraws_the_verdict(
        self, handler: BranchRejectVerdictRecorderHandler, root: Path, tmp_path: Path
    ) -> None:
        _request, transcript, reply = _setup(root, tmp_path)
        handler.handle(_event(transcript, reply))
        result = handler.handle(_event(transcript, reply))
        assert result.decision == Decision.ALLOW
        assert _state_files(root, "verdicts") == []

    @pytest.mark.parametrize("active", [True, "true", "false", 1, 0, None])
    def test_anything_but_a_literal_false_stop_hook_active_records_nothing(
        self,
        handler: BranchRejectVerdictRecorderHandler,
        root: Path,
        tmp_path: Path,
        active: Any,
    ) -> None:
        _request, transcript, reply = _setup(root, tmp_path)
        result = handler.handle(_event(transcript, reply, stop_hook_active=active))
        assert result.decision == Decision.ALLOW
        assert _state_files(root, "verdicts") == []

    def test_a_missing_stop_hook_active_records_nothing(
        self, handler: BranchRejectVerdictRecorderHandler, root: Path, tmp_path: Path
    ) -> None:
        _request, transcript, reply = _setup(root, tmp_path)
        event = _event(transcript, reply)
        del event["stop_hook_active"]
        handler.handle(event)
        assert _state_files(root, "verdicts") == []

    def test_a_re_entry_withdraws_an_earlier_verdict(
        self, handler: BranchRejectVerdictRecorderHandler, root: Path, tmp_path: Path
    ) -> None:
        _request, transcript, reply = _setup(root, tmp_path)
        handler.handle(_event(transcript, reply))
        handler.handle(_event(transcript, reply, stop_hook_active=True))
        assert _state_files(root, "verdicts") == []

    @pytest.mark.parametrize("reply", [None, 7, "", "a different reply"])
    def test_the_reply_comes_only_from_the_payload(
        self,
        handler: BranchRejectVerdictRecorderHandler,
        root: Path,
        tmp_path: Path,
        reply: Any,
    ) -> None:
        _request, transcript, _real = _setup(root, tmp_path)
        result = handler.handle(_event(transcript, reply))
        assert result.decision == Decision.ALLOW
        assert _state_files(root, "verdicts") == []

    @pytest.mark.parametrize("agent_id", ["../x", "", None, "a/b"])
    def test_an_unsafe_agent_id_writes_nothing(
        self,
        handler: BranchRejectVerdictRecorderHandler,
        root: Path,
        tmp_path: Path,
        agent_id: Any,
    ) -> None:
        _request, transcript, reply = _setup(root, tmp_path)
        result = handler.handle(_event(transcript, reply, agent_id=agent_id))
        assert result.decision == Decision.ALLOW
        assert _state_files(root, "verdicts") == []
        assert _state_files(root, "stops") == []

    def test_a_transcript_of_another_agent_writes_nothing(
        self, handler: BranchRejectVerdictRecorderHandler, root: Path, tmp_path: Path
    ) -> None:
        _request, transcript, reply = _setup(root, tmp_path)
        handler.handle(_event(transcript, reply, agent_id="aother"))
        assert _state_files(root, "verdicts") == []
        assert _state_files(root, "stops") == []

    def test_a_missing_meta_writes_nothing_and_takes_no_marker(
        self, handler: BranchRejectVerdictRecorderHandler, root: Path, tmp_path: Path
    ) -> None:
        request, prompt = _requested(root)
        reply = _reply(request)
        transcript = _transcript(tmp_path / "t", prompt, reply, meta={})
        handler.handle(_event(transcript, reply))
        assert _state_files(root, "verdicts") == []
        assert _state_files(root, "stops") == []

    def test_a_fork_meta_writes_nothing(
        self, handler: BranchRejectVerdictRecorderHandler, root: Path, tmp_path: Path
    ) -> None:
        request, prompt = _requested(root)
        reply = _reply(request)
        meta = {"agentType": "fork", "toolUseId": TOOL_USE}
        transcript = _transcript(tmp_path / "t", prompt, reply, meta=meta)
        handler.handle(_event(transcript, reply))
        assert _state_files(root, "verdicts") == []

    def test_an_unresolvable_transcript_writes_nothing(
        self, handler: BranchRejectVerdictRecorderHandler, root: Path, tmp_path: Path
    ) -> None:
        _request, transcript, reply = _setup(root, tmp_path)
        event = _event(transcript, reply, agent_transcript_path=str(tmp_path / "nope.jsonl"))
        result = handler.handle(event)
        assert result.decision == Decision.ALLOW
        assert _state_files(root, "verdicts") == []


_GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
    "PATH": "/usr/bin:/bin",
}


@pytest.fixture
def other_repo(tmp_path: Path) -> Path:
    """The repository the vote was requested in: a main checkout with a tracked config."""
    project = tmp_path / "other"
    (project / ".claude").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    config = project / ".claude" / "hooks-daemon.yaml"
    config.write_text('version: "2.0"\n', encoding="utf-8")
    subprocess.run(["git", "-C", str(project), "add", str(config)], check=True, env=_GIT_ENV)
    subprocess.run(
        ["git", "-C", str(project), "commit", "-q", "-m", "config"], check=True, env=_GIT_ENV
    )
    return project.resolve()


def _point(root: Path, other: Path, request: RejectRequest) -> None:
    """File the pointer the binder writes in the session's store for a vote in ``other``."""
    pointer = AgentPointer(agent_id=AGENT, nonce=request.nonce, store=str(_store(other).root))
    assert _store(root).create_pointer(pointer)


class TestAVoteRequestedInAnotherRepository:
    """#895: the verdict lands in the requesting repository's store, found by pointer."""

    def test_the_verdict_is_recorded_in_the_requesting_store(
        self,
        handler: BranchRejectVerdictRecorderHandler,
        root: Path,
        other_repo: Path,
        tmp_path: Path,
    ) -> None:
        request, prompt = _requested(other_repo, named=True)
        _point(root, other_repo, request)
        transcript = _transcript(tmp_path / "t" / SESSION / "subagents", prompt, _reply(request))
        result = handler.handle(_event(transcript, _reply(request)))
        assert result.decision == Decision.ALLOW
        assert _state_files(other_repo, "verdicts") == [f"{request.nonce}.json"]
        assert _state_files(root, "verdicts") == []
        assert _state_files(root, "stops") == []

    def test_citations_resolve_in_the_requesting_repository(
        self,
        handler: BranchRejectVerdictRecorderHandler,
        root: Path,
        other_repo: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from claude_code_hooks_daemon.core import branch_block

        asked: list[Path] = []
        real = branch_block.default_lookups

        def spy(repo: Path, default_ref: str | None) -> Any:
            asked.append(repo)
            return real(repo, default_ref)

        monkeypatch.setattr(branch_block, "default_lookups", spy)
        request, prompt = _requested(other_repo, named=True)
        _point(root, other_repo, request)
        transcript = _transcript(tmp_path / "t" / SESSION / "subagents", prompt, _reply(request))
        handler.handle(_event(transcript, _reply(request)))
        assert asked == [other_repo]

    def test_a_transcript_naming_another_store_records_nothing_anywhere(
        self,
        handler: BranchRejectVerdictRecorderHandler,
        root: Path,
        other_repo: Path,
        tmp_path: Path,
    ) -> None:
        request, prompt = _requested(other_repo, named=True)
        _point(root, other_repo, request)
        forged = prompt.replace(str(_store(other_repo).root), str(_store(root).root))
        assert forged != prompt
        transcript = _transcript(tmp_path / "t" / SESSION / "subagents", forged, _reply(request))
        handler.handle(_event(transcript, _reply(request)))
        for repo in (root, other_repo):
            assert _state_files(repo, "verdicts") == []
            assert _state_files(repo, "stops") == []
            assert _state_files(repo, "failures") == []

    def test_a_pointer_to_an_unvetted_store_records_nothing(
        self,
        handler: BranchRejectVerdictRecorderHandler,
        root: Path,
        other_repo: Path,
        tmp_path: Path,
    ) -> None:
        request, prompt = _requested(other_repo, named=True)
        assert _store(root).create_pointer(
            AgentPointer(AGENT, request.nonce, str(other_repo / "elsewhere"))
        )
        transcript = _transcript(tmp_path / "t" / SESSION / "subagents", prompt, _reply(request))
        assert handler.handle(_event(transcript, _reply(request))).decision == Decision.ALLOW
        assert _state_files(other_repo, "verdicts") == []

    def test_a_stranded_vote_with_no_pointer_is_logged_with_nonce_and_named_store(
        self,
        handler: BranchRejectVerdictRecorderHandler,
        root: Path,
        other_repo: Path,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        request, prompt = _requested(other_repo, named=True)
        transcript = _transcript(tmp_path / "t" / SESSION / "subagents", prompt, _reply(request))
        with caplog.at_level("WARNING"):
            handler.handle(_event(transcript, _reply(request)))
        warnings = [r for r in caplog.records if r.levelname == "WARNING"]
        assert any(
            request.nonce in r.getMessage() and str(_store(other_repo).root) in r.getMessage()
            for r in warnings
        )

    def test_a_stranded_vote_with_a_refused_pointer_is_logged(
        self,
        handler: BranchRejectVerdictRecorderHandler,
        root: Path,
        other_repo: Path,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        request, prompt = _requested(other_repo, named=True)
        assert _store(root).create_pointer(
            AgentPointer(AGENT, request.nonce, str(other_repo / "elsewhere"))
        )
        transcript = _transcript(tmp_path / "t" / SESSION / "subagents", prompt, _reply(request))
        with caplog.at_level("WARNING"):
            handler.handle(_event(transcript, _reply(request)))
        assert any(
            r.levelname == "WARNING"
            and request.nonce in r.getMessage()
            and str(_store(other_repo).root) in r.getMessage()
            for r in caplog.records
        )
        assert _state_files(other_repo, "verdicts") == []

    def test_a_session_own_prompt_with_no_pointer_logs_no_stranded_warning(
        self,
        handler: BranchRejectVerdictRecorderHandler,
        root: Path,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        request, prompt = _requested(root, named=True)
        transcript = _transcript(tmp_path / "t" / SESSION / "subagents", prompt, _reply(request))
        with caplog.at_level("WARNING"):
            handler.handle(_event(transcript, _reply(request)))
        assert not [r for r in caplog.records if "stranded" in r.getMessage()]

    def test_with_no_pointer_only_the_session_store_is_used(
        self,
        handler: BranchRejectVerdictRecorderHandler,
        root: Path,
        other_repo: Path,
        tmp_path: Path,
    ) -> None:
        request, prompt = _requested(other_repo, named=True)
        transcript = _transcript(tmp_path / "t" / SESSION / "subagents", prompt, _reply(request))
        handler.handle(_event(transcript, _reply(request)))
        assert _state_files(other_repo, "verdicts") == []
        assert _state_files(other_repo, "stops") == []
        assert _state_files(root, "verdicts") == []


class TestOverCapReply:
    """A reply over the report-size cap still stands as the verdict, through the whole chain."""

    def _run_chain(
        self,
        handler: BranchRejectVerdictRecorderHandler,
        event: dict[str, Any],
    ) -> list[str]:
        """Dispatch ``event`` through the recorder then the size blocker, as the daemon does.

        A deny makes the agent stop again with ``stop_hook_active`` set; that second stop
        runs the chain once more. Returns the names of the handlers that denied.
        """
        blocker = SubagentReportSizeBlockerHandler()
        chain = sorted([handler, blocker], key=lambda h: h.priority)
        denied: list[str] = []
        pending: dict[str, Any] | None = event
        while pending is not None:
            current, pending = pending, None
            for member in chain:
                if member.matches(current) and member.handle(current).decision == Decision.DENY:
                    denied.append(type(member).__name__)
                    pending = {**current, "stop_hook_active": True}
                    break
        return denied

    def test_an_over_cap_vote_is_not_withdrawn_by_the_size_blocker(
        self, handler: BranchRejectVerdictRecorderHandler, root: Path, tmp_path: Path
    ) -> None:
        request, prompt = _requested(root)
        reply = "I read every commit. " + "analysis " * 800 + "\n" + _reply(request)
        assert len(reply) > SubagentReportSizeBlockerHandler()._threshold()
        transcript = _transcript(tmp_path / "transcripts" / SESSION / "subagents", prompt, reply)
        denied = self._run_chain(handler, _event(transcript, reply))
        assert denied == []
        assert _state_files(root, "verdicts") == [f"{request.nonce}.json"]
        assert not _state_files(root, "failures")

    def test_the_same_reply_from_another_agent_type_is_still_held_to_the_cap(
        self, handler: BranchRejectVerdictRecorderHandler, root: Path, tmp_path: Path
    ) -> None:
        event = _event(tmp_path / "agent.jsonl", "x" * 5000, agent_type="general-purpose")
        assert self._run_chain(handler, event) == ["SubagentReportSizeBlockerHandler"]
        assert _state_files(root, "verdicts") == []


class TestFailsClosed:
    def test_an_uninitialised_project_allows_and_writes_nothing(
        self,
        handler: BranchRejectVerdictRecorderHandler,
        root: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _request, transcript, reply = _setup(root, tmp_path)

        def uninitialised() -> Path:
            raise RuntimeError("ProjectContext not initialised")

        monkeypatch.setattr(
            BranchRejectVerdictRecorderHandler, "_project_root", staticmethod(uninitialised)
        )
        assert handler.handle(_event(transcript, reply)).decision == Decision.ALLOW
        assert _state_files(root, "verdicts") == []

    def test_an_unreadable_transcript_allows_and_writes_nothing(
        self,
        handler: BranchRejectVerdictRecorderHandler,
        root: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _request, transcript, reply = _setup(root, tmp_path)

        def unreadable(_path: Path) -> Any:
            raise RejectError("too big")

        monkeypatch.setattr(branch_reject, "read_review_transcript", unreadable)
        assert handler.handle(_event(transcript, reply)).decision == Decision.ALLOW
        assert _state_files(root, "verdicts") == []

    @pytest.mark.parametrize("exc", [OSError("disk"), ValueError("bad")])
    def test_a_store_failure_allows_and_writes_nothing(
        self,
        handler: BranchRejectVerdictRecorderHandler,
        root: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        exc: Exception,
    ) -> None:
        _request, transcript, reply = _setup(root, tmp_path)

        def broken(*_args: Any, **_kwargs: Any) -> str:
            raise exc

        monkeypatch.setattr(branch_reject, "record_review_stop", broken)
        assert handler.handle(_event(transcript, reply)).decision == Decision.ALLOW
        assert _state_files(root, "verdicts") == []


class TestAcceptance:
    def test_declares_one_allow_case(self, handler: BranchRejectVerdictRecorderHandler) -> None:
        tests = handler.get_acceptance_tests()
        assert len(tests) == 1
        assert tests[0].expected_decision == Decision.ALLOW


_REPO = Path(__file__).resolve().parents[4]
_KEY = "branch_reject_verdict_recorder"


class TestRegistration:
    """Registered at priority 13 on SubagentStop everywhere the gate and binder are."""

    @pytest.mark.parametrize(
        "name", [".claude/hooks-daemon.yaml", ".claude/hooks-daemon.yaml.example"]
    )
    def test_config_files_enable_it_at_13(self, name: str) -> None:
        import yaml

        config = yaml.safe_load((_REPO / name).read_text(encoding="utf-8"))
        entry = config["handlers"]["subagent_stop"][_KEY]
        assert entry["enabled"] is True
        assert entry["priority"] == 13

    def test_init_config_template_carries_it(self) -> None:
        text = (_REPO / "src/claude_code_hooks_daemon/daemon/init_config.py").read_text(
            encoding="utf-8"
        )
        assert f"    {_KEY}: {{enabled: true, priority: 13}}" in text

    def test_a_config_changes_manifest_adds_it(self) -> None:
        """Staged or released: release prep moves the manifest, so either location counts."""
        import yaml

        released = _REPO / "CLAUDE/UPGRADES/config-changes"
        manifests = [*released.glob("v*.yaml"), *unreleased_manifests_dir(released).glob("v*.yaml")]
        keys = {
            entry["key"]
            for path in manifests
            for entry in (
                yaml.safe_load(path.read_text(encoding="utf-8"))["config_changes"].get("added")
                or []
            )
        }
        assert f"handlers.subagent_stop.{_KEY}" in keys
