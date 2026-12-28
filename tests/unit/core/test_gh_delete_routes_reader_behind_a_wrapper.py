"""A program that only reads is one behind a word that merely starts it, too."""

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import names_a_gh_delete

_SEARCH = r"grep -ln 'gh api\|gh read' -- a.txt b.md"
_DELETE = "gh api -X DELETE repos/o/r/git/refs/heads/b"
_STARTS = (
    *("command", "builtin", "env", "nice", "nice -n 5", "nice -n -5", "timeout 5", "timeout 1.5m"),
    *("command command", "nice timeout 5", "env nice -n 5 command"),
)


@pytest.mark.parametrize("starts", ["", *_STARTS])
@pytest.mark.parametrize(
    "command",
    [
        "{starts} {search}",
        "cd d && {starts} {search}; true",
        "cat a.txt | {starts} grep 'gh api\\|gh read'",
        "for f in a b; do {starts} {search}; done",
        "{starts} {search} | {starts} wc -l",
    ],
)
def test_a_search_for_the_words_is_no_delete(starts: str, command: str) -> None:
    assert not names_a_gh_delete(command.format(starts=starts, search=_SEARCH).strip())


@pytest.mark.parametrize("starts", ["", *_STARTS])
@pytest.mark.parametrize(
    "command",
    [
        "{starts} {delete}",
        "{starts} {search} && {delete}",
        "{starts} {search}; {starts} {delete}",
        "{starts} grep '{delete}' a.txt | bash",
        "{starts} grep '{delete}' a.txt | {starts} bash",
        "{starts} {search} | xargs gh api",
        "{starts} rg --pre '{delete}' x",
        "{starts} bash -c '{delete}'",
        "{starts} {search} $({delete})",
    ],
)
def test_a_delete_beside_or_behind_it_is_one(starts: str, command: str) -> None:
    assert names_a_gh_delete(command.format(starts=starts, search=_SEARCH, delete=_DELETE).strip())


@pytest.mark.parametrize("starts", _STARTS)
@pytest.mark.parametrize("receiver", ["bash", "command bash", "nice sh", "xargs -I{} sh -c '{}'"])
def test_what_it_finds_is_judged_as_before_when_a_shell_runs_it(starts: str, receiver: str) -> None:
    assert names_a_gh_delete(f"{starts} {_SEARCH} | {receiver}")


@pytest.mark.parametrize(
    "starts",
    [
        *("command -v", "command -p", "env -i", "env -S", "env PATH=.", "env A=b", "nice -5"),
        *("nice --adjustment=5", "nice -n", "timeout", "timeout -k 1 5", "timeout x", "sudo"),
        *("exec", "nohup"),
    ],
)
def test_any_other_form_is_judged_as_before(starts: str) -> None:
    assert names_a_gh_delete(f"{starts} {_SEARCH}")
