"""``--delete-branch=false`` asks ``gh`` to keep the branch, so it deletes nothing (GitHub #738)."""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import names_a_gh_delete

_MERGE = "gh pr merge 12 --repo OWNER/REPO --merge "


@pytest.mark.parametrize("value", ["false", "False", "FALSE", "f", "F", "0"])
def test_a_merge_told_to_keep_the_branch_is_no_delete(value: str) -> None:
    assert not names_a_gh_delete(f"{_MERGE}--delete-branch={value}")


@pytest.mark.parametrize(
    "command",
    [
        "gh pr close 12 --delete-branch=false",
        "gh pr merge --delete-branch=false 12 --merge && git status",
        "gh pr merge 12 --merge '--delete-branch=false'",
        "gh pr merge 12 --merge -d=false",
    ],
)
def test_other_places_of_the_option(command: str) -> None:
    assert not names_a_gh_delete(command)


@pytest.mark.parametrize(
    "options",
    [
        "--delete-branch",
        "-d",
        "-sd",
        "--delete-branch=true",
        "--delete-branch=1",
        # The option takes no separate value, so the word behind it is an argument.
        "--delete-branch false",
        "--delete-branch=$keep",
        "--delete-branch=falsey",
        "--delete-branch=false --delete-branch",
        "--delete-branch=false -d",
        "-ds=false",
        '--delete-branch=false"$more"',
        "--delete-branch=false$more",
    ],
)
def test_a_merge_that_may_delete_stays_refused(options: str) -> None:
    assert names_a_gh_delete(_MERGE + options)
