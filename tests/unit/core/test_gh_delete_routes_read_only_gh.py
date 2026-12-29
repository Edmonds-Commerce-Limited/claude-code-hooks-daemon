"""GitHub #757: read-only and filing ``gh`` commands are never judged as remote deletes.

A ``gh`` subcommand that can never delete a branch or a tag (issue, search, run,
label, gist, and the reading verbs of pr and release) treats its arguments as data:
a title, a search string or a jq program holding a trigger word is no delete. A
statement inside a loop or a list is judged on its own words. The subcommands that
can delete (pr close|merge, api, repo, release delete) keep the strict reading.
"""

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import names_a_gh_delete


@pytest.mark.parametrize(
    "command",
    [
        'gh issue create --repo o/r --title "x: --delete-all is refused" --body-file r.md',
        "gh issue create --repo o/r --title 'Repo pr api refs delete words' --body-file r.md",
        "gh issue view 12 --repo o/r --json title,body,comments",
        'gh issue list --repo o/r --state all --search "branch delete refs" --json number,title',
        "gh search issues 'delete branch refs' --repo o/r",
        "gh pr view 7 --repo o/r --json body,comments",
        "gh pr list --repo o/r --search 'delete-branch' --json number",
        "gh run view 9 --repo o/r --log-failed",
        "for n in 1 2; do gh api \"repos/o/r/pulls/$n\" --jq '.title[0:9]'; done; gh pr checks 3",
        "gh pr checks 3 --repo o/r && gh issue view 4 --repo o/r --json title",
    ],
    ids=[
        "issue-create-flag-like-title",
        "issue-create-trigger-words-in-title",
        "issue-view-json",
        "issue-list-search",
        "search-issues",
        "pr-view-json",
        "pr-list-search",
        "run-view",
        "api-get-loop-with-jq-slice-then-checks",
        "checks-then-issue-view",
    ],
)
def test_a_read_only_or_filing_gh_command_is_no_delete(command: str) -> None:
    assert names_a_gh_delete(command) is False


def test_a_quoted_pattern_of_a_non_gh_program_is_data() -> None:
    """A grep whose quoted pattern names gh and trigger words runs no gh command."""
    assert names_a_gh_delete("grep -nE 'gh pr close|--delete|repo sync' notes.md") is False


@pytest.mark.parametrize(
    "command",
    [
        "echo 'gh pr close 5 -d' | sh",
        "echo 'gh pr close 5 -d' | xargs -I{} sh -c {}",
        "bash -c 'gh pr close 5 -d'",
        "sudo gh pr close 5 -d",
        "FOO=1 gh pr close 5 -d",
        "(gh pr close 5 -d)",
        "echo $(gh pr close 5 -d)",
        "gh pr close 5 -d > out.txt",
        "rg --pre ./x 'gh pr close -d' notes.md; gh pr view 1",
        "for n in 1 2; do n='x -X DELETE'; gh api repos/o/r/pulls/$n; done",
        "for n in refs; do gh api repos/o/r/git/$n/heads/x; done",
        "for n in refs; do gh api -X DELETE repos/o/r/git/$n/heads/x; done",
        "gh release delete v1 -y --cleanup-tag",
        "gh release delete --cleanup-tag v1; gh pr checks 3",
    ],
)
def test_the_strict_reading_is_kept_where_the_text_could_run(command: str) -> None:
    assert names_a_gh_delete(command) is True


#: Statements that change the loop variable or the field separator before the call.
_BEFORE_THE_CALL = [
    "",
    "printf -v n x; ",
    'm=n; declare "$m=x"; ',
    "IFS=-; ",
]


@pytest.mark.parametrize("before", _BEFORE_THE_CALL)
def test_a_loop_value_read_unquoted_in_a_pulls_endpoint_is_unreadable_but_no_delete(
    before: str,
) -> None:
    command = f"for n in 1 2; do {before}gh api repos/o/r/pulls/$n; done"
    assert names_a_gh_delete(command) is False


def test_a_loop_value_over_a_command_substitution_is_unreadable_but_no_delete() -> None:
    assert names_a_gh_delete("for n in $(seq 2); do gh api repos/o/r/pulls/$n; done") is False


@pytest.mark.parametrize("before", _BEFORE_THE_CALL)
def test_a_loop_value_read_double_quoted_in_an_endpoint_is_a_plain_get(before: str) -> None:
    command = f'for n in 1 2; do {before}gh api "repos/o/r/pulls/$n"; done'
    assert names_a_gh_delete(command) is False


def test_a_quoted_loop_value_in_a_writing_call_is_still_refused() -> None:
    assert names_a_gh_delete('for n in 1 2; do gh api -X "$n" "repos/o/r/pulls/1"; done') is True


_ASSIGNED = "m='-H x -X DELETE'; "


@pytest.mark.parametrize("before", ["", "IFS=-; "])
def test_an_unquoted_plain_variable_in_an_option_value_is_refused(before: str) -> None:
    command = f"{_ASSIGNED}{before}gh api repos/o/r/pulls/1 -H a:$m"
    assert names_a_gh_delete(command) is True


def test_a_double_quoted_plain_variable_in_a_method_is_refused() -> None:
    assert names_a_gh_delete(f'{_ASSIGNED}gh api -X "$m" repos/o/r/pulls/1') is True


def test_a_double_quoted_plain_variable_in_an_option_value_is_a_plain_get() -> None:
    assert names_a_gh_delete(f'{_ASSIGNED}gh api repos/o/r/pulls/1 -H "a:$m"') is False


def test_a_quote_inside_a_comment_does_not_make_a_later_read_look_quoted() -> None:
    command = 'for n in 1 2; do # a " quote\n gh api repos/o/r/pulls/$n; done; echo "'
    assert names_a_gh_delete(command) is False
    assert names_a_gh_delete(command.replace("pulls/$n", "git/refs/heads/$n")) is True


def test_a_quote_in_a_comment_makes_the_quoting_untrusted() -> None:
    command = 'for n in 1 2; do # a " note\n gh api "repos/o/r/pulls/$n"; done'
    assert names_a_gh_delete(command) is False
    assert names_a_gh_delete(command.replace("pulls/$n", "git/refs/heads/$n")) is True


def test_a_comment_without_a_quote_leaves_a_read_of_a_ref_a_read() -> None:
    read = 'for n in 1 2; do # note\n gh api "repos/o/r/git/refs/heads/$n"; done'
    assert names_a_gh_delete(read) is False
    assert names_a_gh_delete(read.replace("gh api", "gh api -X DELETE")) is True


def test_a_quoted_loop_value_in_a_verb_is_refused() -> None:
    assert names_a_gh_delete('for n in view; do gh pr "$n" 5 -d; done') is True


def test_a_quoted_loop_value_in_an_argument_of_a_read_verb_is_allowed() -> None:
    assert names_a_gh_delete('for n in 1 2; do gh pr view "$n" -d --json title; done') is False


def test_a_release_delete_without_cleanup_tag_removes_only_the_release() -> None:
    assert names_a_gh_delete("gh release delete v1 --yes --repo o/r") is False


@pytest.mark.parametrize(
    "command",
    [
        "gh pr close 5 -d",
        "gh pr merge 5 --delete-branch",
        "gh api -X DELETE repos/o/r/git/refs/heads/x",
        "gh repo sync o/r --force",
        "gh release delete v1 --cleanup-tag",
        "for n in 1 2; do gh pr close $n -d; done",
        "gh issue view 4 && gh pr close 5 -d",
    ],
    ids=[
        "pr-close-d",
        "pr-merge-delete-branch",
        "api-delete-ref",
        "repo-sync",
        "release-delete-cleanup-tag",
        "pr-close-d-in-a-loop",
        "pr-close-d-after-a-read",
    ],
)
def test_a_command_that_can_delete_keeps_the_strict_reading(command: str) -> None:
    assert names_a_gh_delete(command) is True
