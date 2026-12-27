"""GitHub #1206: a ``gh api`` read is no remote delete when quoted words stand before it.

A read inside a command substitution, a read after a quoted text that holds one, and a read
in the condition of a loop were refused as a typed remote branch delete. A call whose method
or arguments cannot be read is still refused in each of those places.
"""

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import names_a_gh_delete

_E = "repos/O/R/commits/abc/status"

_READS = [
    f'p="{_E}"; x=$(gh api "$p" --jq .x); echo "$x"',
    f'p={_E}; c=$(gh api "$p" --jq .y); [ "$c" = success ] && git push origin b',
    'p="x$(date)"; gh api "$p"',
    'p=$(date); gh api "$p"',
    'p="x$(date)"; x=$(gh api "$p"); y=$(gh api "$p" --jq .y); echo "$x$y"',
    'p="x"; if [ "$(gh api "$p" --jq .state)" = done ]; then echo "ok"; fi',
    'p="x"; x=$(echo "a" | awk "1"; timeout 20 gh api "$p" --jq ".y"); echo "$x"',
    'p="x"; x=$(cat "$(gh api "$p")")',
    'p="x"; x=$(echo "$(gh api "$p" --jq .y)")',
    'p="x"; x=`gh api "$p" --jq .y`; echo "$x"',
    'p="x"; echo "state: `gh api "$p"`"',
    'p="x"; until [ "$(gh api "$p" --jq .s)" = done ]; do sleep 5; done',
    'p="x"; until gh api "$p" --jq .s; do sleep 5; done',
    'p="x"; until x=$(gh api "$p"); do sleep 5; done',
    'p="x$(date)"; if gh api "$p" --jq .s; then echo "ok"; fi',
    'for p in "a" "b"; do x=$(gh api "$p"); echo "$x"; done',
    'bash -c \'echo a\'; x=$(gh api "$p"); echo "$x"',
    f'bash -c \'set -euo pipefail; p={_E}; x=$(gh api "$p" --jq .x); echo "$x"\'',
    'bash -c \'p="x$(date)"; gh api "$p"\'',
    "sh -ec 'gh api \"$1\"' _ repos/O/R",
    'bash -c \'gh api "$1" --jq .x\' _ "$p" && c=$(gh api "$p")',
    'c=$(gh api "$p"); /bin/bash -ec \'gh api "$1" --jq .x\' _ "$p"',
    'p="a/b"; bash -c \'until [ "$(gh api "$1" --jq .x)" = 0 ]; do sleep 30; done\' _ "$p" '
    '&& c=$(gh api "$p" --jq .y)',
]

_NOT_READS = [
    "p=$(date); gh api $p",
    'p="$(cat f)"; x=$(gh api $p)',
    'p="x"; x=$(gh api -X "$m" "$p")',
    'p="x"; x=$(gh api "$p" $m)',
    'p="x"; x=$(gh api "$p" "$m")',
    'p="x"; x=$(gh api -X DELETE "$p")',
    'p="x"; x=$(gh api --method DELETE repos/O/R/git/refs/heads/b)',
    'p="x$(date)"; gh api "$p" -X DELETE',
    'p="x$(gh api -X DELETE repos/O/R/git/refs/heads/b)"; gh api "$p"',
    'p="x"; x=$(gh api "$(gh api -X DELETE repos/O/R/git/refs/heads/b)")',
    'bash -c \'p="x"; gh api "$p" $0\' -XDELETE',
    "bash -c 'x=$(gh api -X DELETE \"$p\")'",
    'p="x"; gh api "$p" \'-X\' DELETE',
    'p="x"; x=$(gh api "$p"); y=$(gh api -X DELETE "$p")',
    'bash -c \'x=$(gh api "$p"); gh api -X DELETE "$p"\'',
    'bash <<\'EOF\'\np="x"\nx=$(gh api -X DELETE "$p")\nEOF',
    'p="x"; x=`gh api -X DELETE "$p"`',
    'p="x"; gh api "$p"`cat m`',
    'p="x"; gh api repos/O/R `cat m`',
    'bash -c \'gh api $1\' _ "$p" && c=$(gh api "$p")',
    'bash -c \'gh api -X "$2" "$1"\' _ "$p" "$m" && c=$(gh api "$p")',
    'bash -c \'gh api "$1" $2\' _ "$p" "$m" && c=$(gh api "$p")',
    'bash -c \'gh api -X DELETE "$1"\' _ "$p" && c=$(gh api "$p")',
    'bash -c \'gh api "$1"; gh api -X DELETE "$1"\' _ "$p" && c=$(gh api "$p")',
    'bash -c \'gh api "$1"\'" $m" _ "$p" && c=$(gh api "$p")',
    'bash -c "x=1; gh api "$p"" && c=$(gh api "$p")',
    'ssh h \'gh api "$1"\' && c=$(gh api "$p")',
]


@pytest.mark.parametrize("command", _READS)
def test_a_read_behind_a_quoted_word_is_no_remote_delete(command: str) -> None:
    assert names_a_gh_delete(command) is False


@pytest.mark.parametrize("command", _NOT_READS)
def test_a_call_that_cannot_be_read_is_still_refused(command: str) -> None:
    assert names_a_gh_delete(command) is True


def test_a_read_of_an_address_set_before_to_one_plain_word_is_allowed() -> None:
    assert names_a_gh_delete('p="x"; x=$(gh api $p)') is False


def test_a_comment_or_a_case_leaves_the_call_unread() -> None:
    call = 'p="x"; x=$(gh api "$p")'
    assert names_a_gh_delete(f"# it's a note\n{call}") is True
    assert names_a_gh_delete(f"case $a in b) echo;; esac; {call}") is True


@pytest.mark.parametrize(
    "command",
    [
        'p="x"; ' + 'x=$(gh api "$p"); ' * 300,
        'p="x"; ' + "$(" * 30 + 'gh api "$p"' + ")" * 30,
        'p="x"; ' + "$(" * 3000 + 'gh api "$p"',
    ],
    ids=["many-reads", "nested-reads", "never-closed"],
)
def test_a_long_command_is_judged(command: str) -> None:
    assert names_a_gh_delete(command) in (True, False)
