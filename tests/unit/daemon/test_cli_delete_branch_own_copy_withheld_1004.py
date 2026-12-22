"""A refused delete says why the branch's own remote copy did not prove it (GitHub #1004).

The own-copy proof (#817) is withheld from an agent branch: a creator record, the
harness's ``agent-`` name, or a creator record that could not be read (which counts as
an agent branch, so an unproven branch is never deleted). When that branch's own copy is
at exactly the local tip, the refusal names the copy and the reason it was not used, so
a later stop (the superseded proof running out of time) is never the only reason given.

Real git with a bare origin; nothing outside ``tmp_path`` is touched.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from tests.unit.daemon.test_cli_delete_branch_own_copy_agent import (
    AGENT,
    _branch_list,
    _delete_args,
    clone,
)

from claude_code_hooks_daemon.core import branch_delete_decision, branch_records
from claude_code_hooks_daemon.daemon.cli import cmd_delete_branch

_ = clone


def _refusal(repo: Path, name: str, capsys: pytest.CaptureFixture[str]) -> str:
    assert cmd_delete_branch(_delete_args(repo, name)) == 1
    captured = capsys.readouterr()
    return captured.out + captured.err


def test_an_agent_named_branch_names_its_withheld_own_copy(
    clone: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = _refusal(clone, AGENT, capsys)
    assert f"own remote copy origin/{AGENT} is at exactly this tip" in text
    assert "agent-" in text
    assert _branch_list(clone, AGENT)


def test_a_branch_with_a_creator_record_names_the_record(
    clone: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert branch_records.write_creator(clone, "wip", "s1:a7", "worktree")
    text = _refusal(clone, "wip", capsys)
    assert "own remote copy origin/wip is at exactly this tip" in text
    assert "creator record naming the sub-agent s1:a7" in text
    assert _branch_list(clone, "wip")


def test_an_unreadable_creator_record_says_it_could_not_be_read(
    clone: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def unreadable(*_args: object, **_kwargs: object) -> str | None:
        raise RuntimeError("git config timed out")

    with patch.object(branch_records, "agent_creator", unreadable):
        text = _refusal(clone, "wip", capsys)
    assert "own remote copy origin/wip is at exactly this tip" in text
    assert "could not be read" in text
    assert _branch_list(clone, "wip")


def test_a_superseded_timeout_is_never_the_only_reason(
    clone: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The issue's shape: the own-copy proof withheld, then the slow proof times out."""

    def out_of_time(*_args: object, **_kwargs: object) -> None:
        raise branch_delete_decision.SupersededOutOfTime

    with patch.object(branch_delete_decision, "_superseded", out_of_time):
        text = _refusal(clone, AGENT, capsys)
    # delete-branch grows its slice to the ceiling before it gives up, and says so.
    assert "exceeds the slice ceiling" in text
    assert f"own remote copy origin/{AGENT} is at exactly this tip" in text
