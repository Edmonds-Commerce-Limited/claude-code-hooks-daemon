"""GitHub #1185: what a read-only ``gh`` command searches for, or a loop only prints, is text."""

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import (
    GhDeleteNotCanonical,
    gh_delete_routes,
    names_a_gh_delete,
)

_ITEMS = "'one two' 'an alias here' 'gh pr checkout'"


@pytest.mark.parametrize(
    "command",
    [
        "gh issue list --search 'an alias here'",
        "gh pr list --search 'an alias here'",
        "gh search issues 'an alias here'",
        "gh search code 'alias' --repo o/r",
        "gh -R o/r issue list --search 'an alias here'",
        f'for q in {_ITEMS}; do echo "$q"; done',
        f"for q in {_ITEMS}; do printf '%s\\n' \"$q\"; done",
        f'for q in {_ITEMS}; do echo "$q"; done | cut -c 1-90',
    ],
)
def test_the_word_alias_in_text_is_no_delete(command: str) -> None:
    assert names_a_gh_delete(command) is False
    assert gh_delete_routes(command) == []


@pytest.mark.parametrize(
    "command",
    [
        "gh alias set rm 'pr merge -d'",
        "for q in 'gh alias set rm x' '--pre=sh'; do rg \"$q\" n.md; done",
        "gh repo sync --force --branch 'alias'",
        "gh issue list --search \"$(gh alias set rm 'pr merge -d')\"",
        "gh issue list --search 'an alias here' && gh alias set rm 'pr merge -d'",
        "for q in 'gh pr merge 5 --delete-branch' 'two'; do $q; done",
        "for q in 'gh pr merge 5 --delete-branch' 'two'; do sh -c \"$q\"; done",
        "for q in 'gh api -X DELETE repos/o/r/git/refs/heads/x' 'two'; do eval \"$q\"; done",
        "for q in 'gh alias set rm x' 'two'; do $q; done",
        "for q in 'gh alias set rm x' 'two'; do bash -c \"$q\"; done",
        "for q in 'gh alias set rm x' 'two'; do echo \"$q\" | sh; done",
        "for q in 'gh alias set rm x' 'two'; do echo \"$q\"; done | bash",
        "for q in 'gh alias set rm x' 'two'; do echo \"$q\" > run.sh; done",
        "for q in 'gh alias set rm x' 'two'; do echo \"$q\"; gh $q; done",
        "for q in 'gh alias set rm x' \"$(gh alias set rm 'pr merge -d')\"; do echo \"$q\"; done",
    ],
)
def test_a_command_that_may_run_or_store_it_stays_refused(command: str) -> None:
    with pytest.raises(GhDeleteNotCanonical):
        gh_delete_routes(command)
