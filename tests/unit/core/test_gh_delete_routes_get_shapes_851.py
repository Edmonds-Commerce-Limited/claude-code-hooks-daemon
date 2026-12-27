"""GitHub #851: a ``gh api`` GET is no remote delete, whatever surrounds it.

A redirect target holding a shell expansion after a variable assignment, and a loop whose
value list holds ``refs/heads/<name>`` with the ``gh api`` piped or behind ``timeout``,
were refused as a typed remote branch delete. A call with no DELETE method is not one;
a DELETE (or a method that cannot be read) is still judged in every one of those shapes.
"""

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import names_a_gh_delete

_GETS = [
    "D=x && J=1 && gh api repos/O/R/actions/jobs/$J/logs > $D/o.txt",
    "J=1 && gh api repos/O/R/actions/jobs/$J/logs > o.txt 2>&1",
    "D=x && gh api repos/O/R/a 2> $D/e.txt | awk 1",
    "for r in refs/heads/fix/x; do gh api \"repos/O/R/a?ref=$r\" | awk 'NR<=5'; done",
    'for r in refs/pull/1/head refs/heads/fix/x; do timeout 25 gh api "repos/O/R/a?ref=$r"; done',
    'for r in refs/pull/1/head refs/heads/fix/x; do gh api "repos/O/R/a?ref=$r"; done',
    "for r in refs/pull/1/head refs/heads/fix/x; do gh api \"repos/O/R/a?ref=$r\" --jq '.[]'; done",
    "for r in a b; do timeout 25 gh api \"repos/O/R/x?ref=$r\" | awk 'NR<=5'; done",
]

_DELETES = [
    "D=x && gh api -X DELETE repos/O/R/git/refs/heads/b > $D/o.txt",
    "D=x && gh api --method DELETE repos/O/R/git/refs/heads/b > $D/o.txt",
    "for r in heads/fix/x; do gh api -X DELETE \"repos/O/R/git/refs/$r\" | awk 'NR<=5'; done",
    'for r in heads/fix/x; do timeout 25 gh api --method DELETE "repos/O/R/git/refs/$r"; done',
    "for r in refs/heads/fix/x; do gh api -X DELETE repos/O/R/git/$r | awk 'NR<=5'; done",
    "for r in refs/heads/fix/x; do timeout 25 gh api -X DELETE repos/O/R/git/$r; done",
    'M=DELETE && gh api -X "$M" repos/O/R/git/refs/heads/b > o.txt',
    'for r in refs/heads/x; do gh api -X "$M" "repos/O/R/a?ref=$r" | awk 1; done',
    "x=1; gh api $(cat a) repos/O/R/$(cat c)/$(cat d)",
    "x=1; gh api $(cat a) $(cat b) repos/O/R/$(cat c)/refs/heads/x",
    "gh api $(printf %sX -) $(printf DEL)ETE repos/O/R/$(printf git)/refs/heads/x | cat",
    "for r in refs/heads/fix; do gh api $(printf %sX -) $(printf DEL)ETE "
    "repos/O/R/$(printf git)/$r; done",
    "gh api $(cat a) repos/O/R/x | cat",
    "gh api $(cat a) repos/O/R/x > o.txt",
    "gh api repos/O/R/x > $(cat t) $(cat a)",
    "gh api repos/O/R/x > $D $M",
    "M=x; gh api repos/O/R/x <<< $M | cat",
    "gh api -t x >\r $M | cat",
    "gh api -t x > \r $M | cat",
    "gh api -t x >\f $M | cat",
    "gh api -t x >\v $M | cat",
    "gh api -t x > \f $M | cat",
    "gh api -t x > \v $M | cat",
    "bash <<EOF\ngh api repos/O/R/x > $M\nEOF",
    "sh <<EOF\ngh api repos/O/R/x > $M\nEOF",
    "cat <<EOF | bash\ngh api repos/O/R/x > $M\nEOF",
    "gh api -t${v:-'}' -t > $M} | cat",
    'gh api -t${v:-"}" -t > $M} | cat',
    "gh api -t${v:-\\} -t > $M} | cat",
    'D=$(cat d) && gh api repos/O/R/a "a" > $D/o.txt',
    "M=$(cat f); gh api -HX:${v:-> $M} | cat",
    "M=$(cat f); gh api -H X:${v:->} $M | cat",
    "M=$(cat f); gh api -H$(printf '>') $M | cat",
    "M=$(cat f); gh api -H2> $M | cat",
    "M=$(cat f); gh api -H X:\\> $M | cat",
    "M=$(cat f); gh api -H X:\\< $M | cat",
    "M=$(cat f); gh api -H 'X:>' $M | cat",
    'M=$(cat f); gh api -H "X:>" $M | cat',
    "gh api -\\X DEL\\ETE repos/O/R/git/./refs/heads/fix | cat",
    "x=1; eval \"$(printf '%s' \">\" | tr -d '>'; echo 'gh api -X DELETE repos/O/R/git/refs/heads/fix')\"",
    "x=1; bash -c \"$(printf '%s' \">\" | tr -d '>'; echo 'gh api -X DELETE repos/O/R/git/refs/heads/f')\"",
]


@pytest.mark.parametrize("command", _GETS)
def test_a_gh_api_get_is_no_remote_delete(command: str) -> None:
    assert names_a_gh_delete(command) is False


@pytest.mark.parametrize("command", _DELETES)
def test_a_gh_api_delete_is_still_refused(command: str) -> None:
    assert names_a_gh_delete(command) is True


def test_a_read_into_a_folder_set_before_to_one_plain_word_is_allowed() -> None:
    assert names_a_gh_delete('D=x && gh api repos/O/R/a "a" > $D/o.txt') is False
