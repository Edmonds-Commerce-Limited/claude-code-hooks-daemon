"""The reading of a command line that only reads through ``gh api``."""

import sys
import time

import pytest

from claude_code_hooks_daemon.core import gh_read_lines
from claude_code_hooks_daemon.core.gh_read_lines import only_reads_through_gh
from tests.load_scaling import scaled_cpu_seconds

_READ = "gh api repos/o/n/commits/main"

_READS = {
    "alone": _READ,
    "options": f"{_READ} --paginate --jq '.[] | .sha' -X GET",
    "option-in-front": "gh api --allow-escape-sequences repos/o/n/actions/jobs/1/logs",
    "errors-into-the-pipe": f"{_READ} 2>&1 | head -n 3",
    "into-a-file": f"{_READ} > a.json 2> b.txt",
    "loop-with-its-output-in-a-file": f"for a in b c; do {_READ}; done > a.json",
    # With $a and $d in the address, in no named place, it is judged as before: loop-in-a-loop
    # in test_gh_delete_routes_places_in_an_address.py.
    "loop-in-a-loop": f"for a in b c; do for d in e f; do echo $a $d; {_READ}; done; done",
    "new-folder": f"D=$(mktemp -d); {_READ} > $D/a.json && tar -xzf $D/a.json",
    "value-in-a-value": "O=a/b; K=repos/$O; gh api $K/commits/main",
    "query-without-quotes": "gh api repos/o/n/contents/a.txt?ref=main",
    "bracket": f'for a in b c; do [ "$a" = b ] && {_READ}; done',
    "tested": f'for a in b c; do test "$a" = b && {_READ}; done',
    "sorted-and-counted": f"{_READ} | sort -k2,2 -rn | uniq -c",
    "archive": f"{_READ} > a.tar && tar -x -z -f a.tar",
    "into-a-file-behind-a-value-that-is-sure": f"S=sc; {_READ} > $S/a",
    "into-a-file-of-each-word": f"for a in b c; do {_READ} > $a.txt; done",
    "into-a-file-of-this-folder": f"{_READ} > ./a.json && tar -xf ./a.json",
    "made": f"mkdir a; mkdir -p b/c; {_READ} > b/c/d.json",
    # Known limit, Task 4.39: allowed also when the folder could not be made, which is not
    # seen; the line then works below the root.
    "known-limit-made-in-a-new-folder": f'D=$(mktemp -d); mkdir -p "$D/a"; {_READ} > "$D/a/b.json"',
    "folder-that-a-name-says": f'cd "$X"; {_READ}',
    "folder-from-the-root": f"cd /srv/x && {_READ} 2> /dev/null",
    "pattern-that-ends-a-line": f'{_READ} | grep -E "main$"',
}

_NOT_READ = {
    "other-command-of-gh": "gh pr merge 1",
    "no-address": "gh api --paginate",
    "two-addresses": "gh api repos/o/n repos/o/m",
    "values-in-no-named-place": "for a in b c; do gh api repos/$a/n; done",
    "method": "gh api -X POST repos/o/n/issues",
    "field": "gh api repos/o/n/issues -f title=a",
    "typed-field": "gh api repos/o/n/issues -F title=a",
    "body-from-a-file": "gh api repos/o/n/issues --input a.json",
    "option-that-begins-in-quotes": 'gh api "-X$M" repos/o/n',
    "option-without-its-value": "gh api repos/o/n --jq",
    "header": "gh api repos/o/n -H 'X-A: b'",
    "header-that-names-a-format": f"{_READ} -H 'Accept: application/json'",
    "program-that-is-not-listed": f"{_READ}; make",
    "program-in-a-variable": f"$P; {_READ}",
    "grep-with-a-long-option": f"{_READ} | grep --filter=a x",
    "sort-with-a-long-option": f"{_READ} | sort --compress-program=a",
    "sort-into-a-file": f"{_READ} | sort -o a.txt",
    "tar-with-a-program": "tar -xIf a a.tar",
    "tar-with-a-script": "tar -xf a.tar -F a",
    "test-of-a-variable": f"test -v 'a[$(gh api -X DELETE repos/o/n)]'; {_READ}",
    "bracket-test-of-a-variable": f"[ -v 'a[$(gh api -X DELETE repos/o/n)]' ]; {_READ}",
    "test-of-a-reference": f"test -R a; {_READ}",
    "bracket-test-of-a-reference": f"[ -R a ]; {_READ}",
    "printed-into-a-variable": f"printf -v 'a[$(gh api -X DELETE repos/o/n)]' x; {_READ}",
    "second-file-of-uniq": f"uniq a.txt b.txt; {_READ}",
    "second-file-of-uniq-behind-an-option": f"uniq -c a.txt b.txt; {_READ}",
    "jq-with-a-file": f"{_READ} | jq -f a.jq",
    "git-with-a-setting": f"git -c a.b=c rev-parse HEAD; {_READ}",
    "option-of-the-shell": f"set -a; {_READ}",
    "other-verb-of-a-message-program": f"teamchat start; {_READ}",
    "awk-into-a-file": "awk '{print $1 > \"a.txt\"}' b.txt",
    "placeholders": "gh api repos/{owner}/{repo}/commits/main",
    "list-in-braces": "gh api {repos/o/n,-XDELETE}",
    "range-in-braces": "gh api repos/o/n/issues/{1..2}",
    "star-behind-a-value": "K=repos/o/n; gh api $K/*",
    "path-of-gh": "/usr/bin/gh api repos/o/n",
    "value-in-front-of-a-listed-program": f"PATH=a cat b.txt; {_READ}",
    "tar-with-a-long-option": "tar -xf a.tar --to-command=a",
    "tar-with-an-unknown-word": "tar -xf $A",
    "awk-with-a-file": "awk -f a.awk b.txt",
    "input-from-a-file": f"{_READ} < a.txt",
    "here-document": "cat << E\na\nE",
    "background": f"{_READ} & echo a",
    "subshell": f"({_READ})",
    "group": f"{{ {_READ}; }}",
    "condition": f"if true; then {_READ}; fi",
    "comment": f"{_READ} # a",
    "backslash": f"{_READ} \\\n -X DELETE",
    "backtick": f"echo `{_READ}`",
    "quote-that-never-closes": f"{_READ} 'a",
    "substitution-that-never-closes": f"echo $({_READ}",
    "loop-that-never-ends": f"for a in b; do {_READ}",
    "loop-over-nothing": f"for a in ; do {_READ}; done",
    "file-in-the-folder-of-git": f"{_READ} > .git/config",
    "file-in-the-folder-of-git-behind-a-move": f"cd .git && {_READ} > a.json",
    "file-in-the-root-behind-a-move": f"cd /; {_READ} > a.json",
    "file-above-behind-a-move": f"cd ..; {_READ} > a.json",
    "file-above-on-the-way-behind-a-move": f"cd a/..; {_READ} > a.json",
    "file-in-the-home-folder-behind-a-move": f"cd; {_READ} > a.json",
    "file-where-a-name-says": f'cd "$X"; {_READ} > a.json',
    "file-that-grows-where-a-name-says": f'cd "$X"; {_READ} >> a.json',
    "file-of-tee-where-a-name-says": f'cd "$X"; {_READ} | tee a.json',
    "archive-where-a-name-says": f'cd "$X"; {_READ}; tar -xzf a.tgz',
    "file-behind-a-name-set-in-a-chain-that-ended": f"cd sub && S=sc; {_READ} > $S/a",
    "file-with-a-dot-in-a-new-folder": f"D=$(mktemp -d); {_READ} > $D/.a",
    "removed-hidden-file": f"{_READ}; rm .gitignore",
    "removed-configuration-file": f"{_READ}; rm .claude/settings.json",
    # Known limits: no removal is read, and a move to the same folder names no place.
    "known-limit-removed": f"{_READ}; rm b.txt",
    "known-limit-removed-with-the-option": f"{_READ}; rm -f a/b.txt",
    "known-limit-removed-behind-a-value": f"S=sc; {_READ} > $S/a; rm -f $S/a",
    "known-limit-removed-in-a-new-folder": f"D=$(mktemp -d); {_READ} > $D/a; rm -f $D/a",
    "known-limit-removed-in-a-loop": f"for a in b c; do {_READ} > $a.txt; rm -f $a.txt; done",
    "known-limit-written-behind-a-move-to-the-same-folder": f"cd . && {_READ} > a.json",
    "value-in-front-of-a-command": f"A=b {_READ}",
}
#: Names a line may give a value: nothing reads them.
_FREE_NAMES = [
    *("K", "R", "s", "a", "j2", "K12", "run_id", "job", "tag"),
    *("REPO", "OWNER", "BRANCH", "HEAD", "BASE", "COMMIT", "NAME", "FILE", "SHA", "RUN"),
    *("repo", "owner", "branch", "head", "base", "commit", "name", "file", "sha", "run"),
]
#: Names that the shell or a program may read, and names of a form that is not taken.
_OTHER_NAMES = [
    *("PATH", "HOME", "PAGER", "BASH_ENV", "LD_PRELOAD", "TAR_OPTIONS", "XDG_CONFIG_HOME"),
    *("GH_PAGER", "GH_CONFIG_DIR", "GH_REPO", "GH_HOST", "GH_TOKEN"),
    *("GIT_DIR", "GIT_SSH_COMMAND", "SSH_AUTH_SOCK", "CURL_HOME"),
    *("LC_ALL", "EDITOR", "TERM", "TMPDIR"),
    *("IFS", "ENV", "PWD", "UID", "TZ", "TMP", "PS4"),
    *("histchars", "auto_resume", "path", "cdpath", "fpath", "argv", "tmpdir"),
    *("editor", "term"),
    *("lang", "lc_all", "http_proxy", "https_proxy", "no_proxy", "all_proxy"),
    *("AB", "R2D", "K1a", "Repo", "RUN_ID", "JOB", "TAG", "jobs", "word"),
    *("LONGER", "A_B", "Mixed", "_a", "_"),
]


@pytest.mark.parametrize("command", _READS.values(), ids=_READS)
def test_a_line_that_only_reads_is_one(command: str) -> None:
    assert only_reads_through_gh(command) is True


@pytest.mark.parametrize("command", _NOT_READ.values(), ids=_NOT_READ)
def test_a_line_that_may_do_more_is_none(command: str) -> None:
    assert only_reads_through_gh(command) is False


@pytest.mark.parametrize("name", _FREE_NAMES)
def test_a_name_that_nothing_reads_may_be_set(name: str) -> None:
    assert only_reads_through_gh(f"{name}=repos/o/n; gh api ${name}/commits/main") is True


@pytest.mark.parametrize("name", _OTHER_NAMES)
def test_any_other_name_ends_the_reading(name: str) -> None:
    assert only_reads_through_gh(f"{name}=a; {_READ}") is False


@pytest.mark.parametrize(
    ("name", "is_read"),
    [("K", True), ("run_id", True), ("PATH", False), ("GH_REPO", False), ("https_proxy", False)],
)
def test_the_name_of_a_loop_is_judged_in_the_same_way(name: str, is_read: bool) -> None:
    assert only_reads_through_gh(f"for {name} in a b; do {_READ}; done") is is_read


def test_nested_text_ends_the_reading() -> None:
    assert only_reads_through_gh(f"{'echo $(' * 400}{_READ}{')' * 400}") is False
    assert only_reads_through_gh(f"{'for a in b; do ' * 400}{_READ}{'; done' * 400}") is False


def test_a_very_long_line_is_not_read() -> None:
    assert only_reads_through_gh(f"{_READ}; echo {'a' * 20_000}") is False


def _read_with_uses(size: int) -> tuple[gh_read_lines._Reader, int]:
    """The reader behind a loop over ``size`` words with ``size`` uses, and its steps."""
    uses = "$j " * size
    line = f"for j in {'a ' * size}; do for k in {uses}; do echo b; done; done"
    reader = gh_read_lines._Reader(line)
    steps: list[str] = []
    before = sys.getprofile()
    sys.setprofile(lambda _frame, event, _argument: steps.append(event))
    try:
        reader.read()
    finally:
        sys.setprofile(before)
    return reader, len(steps)


@pytest.mark.parametrize("size", [100, 400])
def test_a_name_keeps_only_a_few_texts(size: int) -> None:
    reader, _steps = _read_with_uses(size)
    kept = [*reader._held.values(), *reader._given.values()]
    assert max(map(len, kept)) <= gh_read_lines._MOST_TEXTS


def test_the_steps_grow_only_with_the_length_of_the_line() -> None:
    _reader, few = _read_with_uses(100)
    _reader, many = _read_with_uses(400)
    assert many < 5 * few


@pytest.mark.perf_sweep
@pytest.mark.parametrize("piece", ["echo a; ", 'echo "a$" ', "a=b; ", "$a", "'a'", "> a ", "\n"])
def test_a_long_line_is_read_quickly(piece: str) -> None:
    line = f"echo {piece * (19_000 // len(piece))}"
    began = time.process_time()
    only_reads_through_gh(line)
    assert time.process_time() - began < scaled_cpu_seconds(1.0)
