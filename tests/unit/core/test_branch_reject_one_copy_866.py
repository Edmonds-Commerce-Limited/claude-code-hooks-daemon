"""A vote covers one copy of a branch, and the texts the voters read say which (GitHub #866)."""

import re

import pytest

from claude_code_hooks_daemon.core.branch_reject import compose_decider_prompt
from claude_code_hooks_daemon.install.agent_assets import SHIPPED_AGENTS, spec_source_path

_TIP = "a" * 40
_BOTH = re.compile(r"local\s+and\s+remote")


def _prompt(remote: str) -> str:
    return compose_decider_prompt(
        nonce="n" * 32,
        branch="work",
        tip=_TIP,
        default_sha="b" * 40,
        commits=[(_TIP, "a change")],
        paths=["a.txt"],
        reasons="it holds nothing of use",
        defence=None,
        evidence="no answer",
        remote=remote,
        pr_number=7 if remote else None,
    )


def test_the_decider_of_a_local_branch_is_told_the_remote_copy_stays() -> None:
    prompt = _prompt("")
    assert "`remove` deletes the local branch only, not a copy on a remote" in prompt
    assert _BOTH.search(prompt) is None


def test_the_decider_of_a_remote_branch_is_told_the_local_copy_stays() -> None:
    prompt = _prompt("origin")
    assert "`remove` deletes the branch on the remote only, not a local copy" in prompt
    assert _BOTH.search(prompt) is None


@pytest.mark.parametrize("role", ["reviewer", "decider"])
def test_the_agent_of_a_vote_promises_one_copy(role: str) -> None:
    spec = next(s for s in SHIPPED_AGENTS if s.name == f"hooks-daemon-branch-reject-{role}")
    text = spec_source_path(spec).read_text(encoding="utf-8")
    assert _BOTH.search(text) is None
    assert re.search(r"only\s+the\s+copy\s+your\s+prompt\s+names", text)
