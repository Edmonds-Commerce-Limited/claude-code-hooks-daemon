"""The one assertion for "the reaper's commit answer refuses": shared by the owner-model tests."""

from __future__ import annotations

from claude_code_hooks_daemon.core.worktree_reaping import CommitVerdict, LandedProof


def assert_commits_refused(answer: LandedProof | CommitVerdict | None) -> None:
    """The answer proves nothing AND keeps the commit rules in force.

    A ``LandedProof`` is a proof. A ``CommitVerdict`` with an empty reason is the verdict
    that CLEARS the commit rules (a proof exists and only a keep rule refuses), so it is
    no refusal either. What remains is None or a verdict that states why the commits stay.
    """
    assert answer is None or (isinstance(answer, CommitVerdict) and bool(answer.reason)), answer
