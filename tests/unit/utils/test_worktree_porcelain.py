"""The one ``git worktree list --porcelain`` parser (Plan 00470 Task 4.5).

Both ``core.worktree_reaping`` and ``utils.stale_checkouts`` read the listing
through it, so the two cannot disagree about what git said.
"""

from pathlib import Path

from claude_code_hooks_daemon.utils.git_repo import WorktreeRecord, parse_worktree_porcelain

_LISTING = (
    "worktree /repo\nHEAD aaa\nbranch refs/heads/main\n\n"
    "worktree /repo/untracked/worktrees/a\nHEAD bbb\nbranch refs/heads/feat/a\nlocked reason\n\n"
    "worktree /gone\nHEAD ccc\nbranch refs/heads/old\nprunable gitdir file points to missing\n\n"
    "worktree /repo/detached\nHEAD ddd\ndetached\n"
)


def test_every_record_carries_path_branch_and_markers() -> None:
    assert parse_worktree_porcelain(_LISTING) == (
        WorktreeRecord(Path("/repo"), "main", locked=False, prunable=False, head="aaa"),
        WorktreeRecord(
            Path("/repo/untracked/worktrees/a"),
            "feat/a",
            locked=True,
            prunable=False,
            lock_reason="reason",
            head="bbb",
        ),
        WorktreeRecord(Path("/gone"), "old", locked=False, prunable=True, head="ccc"),
        WorktreeRecord(Path("/repo/detached"), None, locked=False, prunable=False, head="ddd"),
    )


def test_a_record_with_no_head_line_has_no_head() -> None:
    (record,) = parse_worktree_porcelain("worktree /a\nbare\n")

    assert record.head is None


def test_a_c_quoted_lock_reason_is_unquoted() -> None:
    # git C-quotes a reason holding non-ASCII bytes, quotes or backslashes.
    listing = 'worktree /a\nlocked "from /home/jos\\303\\251/r \\"x\\" \\\\ \\t"\n'

    (record,) = parse_worktree_porcelain(listing)

    assert record.lock_reason == 'from /home/josé/r "x" \\ \t'


def test_a_plain_reason_with_inner_quotes_is_kept_as_is() -> None:
    (record,) = parse_worktree_porcelain('worktree /a\nlocked say "hi"\n')

    assert record.lock_reason == 'say "hi"'


def test_a_lock_without_a_reason_reads_as_an_empty_reason() -> None:
    records = parse_worktree_porcelain("worktree /a\nlocked\n\nworktree /b\n")

    assert [(r.locked, r.lock_reason) for r in records] == [(True, ""), (False, None)]


def test_records_without_blank_separators_are_still_split_on_the_worktree_line() -> None:
    listing = "worktree /a\nbranch refs/heads/x\nworktree /b\nbranch refs/heads/y\n"

    records = parse_worktree_porcelain(listing)

    assert [(r.path, r.branch) for r in records] == [(Path("/a"), "x"), (Path("/b"), "y")]


def test_bare_line_marks_the_record_bare() -> None:
    records = parse_worktree_porcelain(
        "worktree /r.git\nbare\n\nworktree /w\nbranch refs/heads/x\n"
    )

    assert [r.bare for r in records] == [True, False]


def test_empty_listing_has_no_records() -> None:
    assert parse_worktree_porcelain("") == ()
