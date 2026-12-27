"""GitHub #851: what stands behind a redirection operator is no argument of ``gh api``.

A GET whose output goes to a file named with a variable stays a GET, with the name in
quotes or not, whatever other quoted words the command holds. A word behind the target is an
argument again, and a call that is no GET is judged as before.
"""

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import names_a_gh_delete

_LOG = "gh api repos/O/R/actions/jobs/1/logs"
_RAW_LOG = "gh api --allow-escape-sequences repos/O/R/actions/jobs/1/logs"

_GETS = {
    "in-quotes": f'd=out && {_LOG} > "$d/job.txt" && tail -n 40 "$d/job.txt"',
    "on-lines-of-their-own": f'd=out\n{_LOG} > "${{d}}/job.txt" 2>&1\ntail -n 40 "$d/job.txt"',
    "appended": f'd=out; {_LOG} >> "$d/job.txt"',
    "errors-to-a-file-too": f'd=out; {_LOG} > "$d/job.txt" 2> "$d/err.txt"',
    "no-blank": f'd=out; {_LOG} >"$d/job.txt"',
    "without-quotes-beside-quotes": f'd=out && {_LOG} > $d/job.txt && tail -n 40 "$d/job.txt"',
    "braces-without-quotes": f'd=out && {_LOG} > ${{d}}/job.txt && tail "$d/job.txt"',
    "as-reported": (
        f'd=out && {_RAW_LOG} > "$d/job.txt" && grep -n FAILED "$d/job.txt"'
        ' && tail -n 40 "$d/job.txt"'
    ),
    "as-reported-without-quotes": (
        f"d=out && {_RAW_LOG} > $d/job.txt && grep -n FAILED $d/job.txt && tail -n 40 $d/job.txt"
    ),
    "option-behind-the-endpoint": f'd=out; {_LOG} --allow-escape-sequences > "$d/job.txt"; ls "$d"',
    "a-blank-in-the-name": f'd=out; {_LOG} > "$d/a job.txt"; tail -n 40 "$d/a job.txt"',
    "a-name-in-single-quotes": f"d=out; {_LOG} > 'a job.txt'; tail -n 40 \"$d/x.txt\"",
    "over-a-file-that-is-there": f'd=out; {_LOG} >| "$d/job.txt"; tail -n 40 "$d/job.txt"',
    "both-streams": f'd=out; {_LOG} &> "$d/job.txt"; tail -n 40 "$d/job.txt"',
    "both-streams-appended": f'd=out; {_LOG} &>> "$d/job.txt"; tail -n 40 "$d/job.txt"',
    "behind-a-limit": f'd=out; timeout 25 {_LOG} > "$d/job.txt"; cat "$d/job.txt"',
}
_JUDGED = {
    "a-delete": 'd=x; gh api -X DELETE repos/O/R/git/refs/heads/b > "$d/o.txt"; cat "$d/o.txt"',
    "a-delete-without-quotes": "d=x; gh api -X DELETE repos/O/R/git/refs/heads/b > $d/o.txt",
    "a-word-behind-the-target": 'd=x; gh api repos/O/R/x > "$d/o.txt" $M | cat',
    "a-quoted-word-behind-the-target": 'd=x; gh api repos/O/R/x > "$d/o.txt" "$M" | cat',
    "a-word-behind-a-bare-target": 'd=x; gh api repos/O/R/x > $d/o.txt $M; cat "$d/o.txt"',
    "a-method-behind-the-target": 'd=x; gh api repos/O/R/x > "$d/o.txt" -X $M | cat',
    "a-method-behind-a-name-with-a-blank": (
        'd=x; gh api repos/O/R/x > "$d/a o.txt" -X $M; cat "$d/a o.txt"'
    ),
    "a-delete-with-both-streams": (
        'd=x; gh api -X DELETE repos/O/R/git/refs/heads/b &> "$d/o.txt"; cat "$d/o.txt"'
    ),
    "a-delete-beside-the-option": (
        "d=x; gh api --allow-escape-sequences -X DELETE repos/O/R/git/refs/heads/b"
        ' > "$d/o.txt"; cat "$d/o.txt"'
    ),
    "a-delete-behind-an-ampersand": (
        'd=x; gh api repos/O/R/x & gh api -X DELETE repos/O/R/git/refs/heads/b > "$d/o.txt"'
    ),
    "a-method-in-a-variable": 'd=x; gh api -X "$M" repos/O/R/x > "$d/o.txt"; cat "$d/o.txt"',
    "a-delete-inside-the-target": (
        'd=x; gh api repos/O/R/x > "$(gh api -X DELETE repos/O/R/git/refs/heads/b)"'
    ),
}


@pytest.mark.parametrize("command", _GETS.values(), ids=_GETS)
def test_a_get_into_a_file_named_with_a_variable_is_no_delete(command: str) -> None:
    assert names_a_gh_delete(command) is False


@pytest.mark.parametrize("command", _JUDGED.values(), ids=_JUDGED)
def test_the_words_of_the_call_are_judged_as_before(command: str) -> None:
    assert names_a_gh_delete(command) is True
