"""The verdict recorder's scratch-sweep reviewer route (issue #608 step 2).

A scratch reviewer's first clean stop records its verdict in the main checkout's
`untracked/scratch-review/`; any other agent type's stop is not this route's business.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.branch_reject import DispatchCall
from claude_code_hooks_daemon.core.scratch_review import (
    DECISION_ARCHIVE,
    REPLY_END,
    REPLY_HEADER,
    STATE_DIR_PARTS,
    EntryFacts,
    ReviewRequest,
    ReviewStore,
    admit_dispatch,
    new_request,
)
from claude_code_hooks_daemon.core.scratch_review_markers import REVIEWER_AGENT_TYPE
from claude_code_hooks_daemon.handlers.subagent_stop.branch_reject_verdict_recorder import (
    BranchRejectVerdictRecorderHandler,
)

OPUS = "claude-opus-5-5"
SESSION = "s1"
TOOL_USE = "toolu_1"
AGENT = "a0123456789abcdef"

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
    return project.resolve()


@pytest.fixture
def handler(root: Path, monkeypatch: pytest.MonkeyPatch) -> BranchRejectVerdictRecorderHandler:
    monkeypatch.setattr(
        BranchRejectVerdictRecorderHandler, "_project_root", staticmethod(lambda: root)
    )
    return BranchRejectVerdictRecorderHandler()


def _store(root: Path) -> ReviewStore:
    return ReviewStore(root.joinpath(*STATE_DIR_PARTS))


def _dispatched(root: Path) -> tuple[ReviewRequest, str]:
    request, prompt = new_request("untracked/scratch", "old copies", (_ENTRY,), now=1.0)
    store = _store(root)
    store.save_request(request)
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
    return request, prompt


def _rec(kind: str, message: dict[str, Any]) -> dict[str, Any]:
    return {
        "isSidechain": True,
        "agentId": AGENT,
        "sessionId": SESSION,
        "type": kind,
        "message": message,
    }


def _transcript(directory: Path, prompt: str, reply: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    records = [
        _rec("user", {"role": "user", "content": prompt}),
        _rec(
            "assistant",
            {"role": "assistant", "model": OPUS, "content": [{"type": "text", "text": reply}]},
        ),
    ]
    path = directory / f"agent-{AGENT}.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    meta = {"agentType": REVIEWER_AGENT_TYPE, "toolUseId": TOOL_USE, "model": "opus"}
    (directory / f"agent-{AGENT}.meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return path


def _event(transcript: Path, reply: str, **overrides: Any) -> dict[str, Any]:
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


def _setup(root: Path, tmp_path: Path) -> tuple[ReviewRequest, Path, str]:
    request, prompt = _dispatched(root)
    reply = "\n".join(
        [
            f"{REPLY_HEADER}{request.request_id}",
            f"old-copy: {DECISION_ARCHIVE}: a finished capture nothing reads",
            REPLY_END,
        ]
    )
    transcript = _transcript(tmp_path / "transcripts" / SESSION / "subagents", prompt, reply)
    return request, transcript, reply


def test_the_scratch_reviewer_type_matches(handler: BranchRejectVerdictRecorderHandler) -> None:
    assert handler.matches({"agent_type": REVIEWER_AGENT_TYPE})


def test_a_clean_stop_records_the_verdict(
    handler: BranchRejectVerdictRecorderHandler, root: Path, tmp_path: Path
) -> None:
    request, transcript, reply = _setup(root, tmp_path)
    assert handler.handle(_event(transcript, reply)).decision == Decision.ALLOW
    verdict = _store(root).read_verdict(request.request_id)
    assert verdict is not None
    assert verdict.approved == frozenset({"old-copy"})


def test_a_re_entered_stop_withdraws(
    handler: BranchRejectVerdictRecorderHandler, root: Path, tmp_path: Path
) -> None:
    request, transcript, reply = _setup(root, tmp_path)
    handler.handle(_event(transcript, reply))
    assert handler.handle(_event(transcript, reply)).decision == Decision.ALLOW
    assert _store(root).read_verdict(request.request_id) is None
    assert _store(root).withdrawn(request.request_id)


def test_a_reply_that_differs_from_the_transcript_records_nothing(
    handler: BranchRejectVerdictRecorderHandler, root: Path, tmp_path: Path
) -> None:
    request, transcript, _reply = _setup(root, tmp_path)
    assert handler.handle(_event(transcript, "forged")).decision == Decision.ALLOW
    assert _store(root).read_verdict(request.request_id) is None
