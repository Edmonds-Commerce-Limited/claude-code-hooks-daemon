"""What stands beside a ``gh api`` read, in each shape of a line that only reads (GitHub #1241).

Every row is refused. The reads of the lines alone are rows of the other files of this family.
"""

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import names_a_gh_delete

_REF = "repos/o/n/git/refs/heads"
_REFS = "git/matching-refs/heads/main"
_FIND = "| grep -E 'error|delete|force'"
_PLAIN = "gh api repos/o/n/commits/main"
_LOOP = f"for j in 111 222; do gh api repos/o/n/actions/jobs/$j/logs {_FIND}; done"
_VALUE = f"cd . && K=repos/o/n; gh api $K/{_REFS}"
#: A line that only reads, and a delete that is written in the same shape.
_SHAPES = {
    "filter": (
        r"gh api repos/o/n/commits --jq '.a\n'",
        rf"gh api -X DELETE {_REF}/main --jq '.a\n'",
    ),
    "value": (_VALUE, "cd . && B=repos/o/n; gh api -X DELETE $B/git/refs/heads/main"),
    "program-behind": (
        "gh api repos/o/n/tarball/0123abc > a.tgz && tar -xzf a.tgz",
        f"gh api -X DELETE {_REF}/main > b.txt && rm -f b.txt",
    ),
    "inner-read": (
        f'gh api "repos/o/n/commits/$({_PLAIN} --jq .sha)" {_FIND}',
        f'gh api -X DELETE "{_REF}/$({_PLAIN} --jq .sha)"',
    ),
    "loop": (_LOOP, f"for b in main dev; do gh api -X DELETE {_REF}/$b; done"),
    "loop-quoted": (_LOOP, f'for b in main dev; do gh api -X DELETE "{_REF}/$b"; done'),
    "statements-in-the-address": (
        f'gh api "repos/o/n/contents/a?ref=$(test -f a && echo main || echo dev)" {_FIND}',
        f'gh api -X DELETE "{_REF}/$(test -f a && echo main || echo dev)"',
    ),
    "two-names": (
        f"{_VALUE}; for j in 111 222; do gh api $K/actions/jobs/$j/logs {_FIND}; done",
        "B=repos/o/n; for b in x y; do gh api -X DELETE $B/git/refs/heads/$b; done",
    ),
}
_PLACES = {
    "first": "{delete}; {read}; {plain}",
    "in-the-middle": "{plain}; {delete}; {read}",
    "last": "{plain}; {read}; {delete}",
}
#: Each stands beside a line that only reads: no read, no listed program, or a call that hides.
_BESIDE = {
    "call-that-writes": "gh issue close 1",
    "call-that-may-write": "gh api repos/o/n/issues -f title=a",
    "program-that-is-not-listed": "make",
    "bare-expansion": "gh api $X",
    "bare-expansion-behind-an-address": "gh api repos/o/n/commits/main $X",
    "method-from-an-expansion": 'gh api -X "$M" repos/o/n/commits/main',
    "method-from-a-substitution": 'gh api -X "$(cat m)" repos/o/n/commits/main',
    "body-from-a-file": "gh api repos/o/n/issues --input a.json",
    "body-from-the-input": "echo a | gh api repos/o/n/issues --input -",
    "post": "gh api -X POST repos/o/n/issues",
    "put": "gh api -X PUT repos/o/n/issues/1/lock",
    "patch": "gh api -X PATCH repos/o/n/issues/1",
    "typed-field": "gh api repos/o/n/issues -F title=a",
    "long-field": "gh api repos/o/n/issues --field title=a",
    "long-raw-field": "gh api repos/o/n/issues --raw-field title=a",
    "mutation": "gh api graphql -f query='mutation { deleteRef(input: {refId: \"a\"}) { a } }'",
    "query-in-a-variable": 'gh api graphql -f query="$Q"',
    "header-that-names-a-method": f"{_PLAIN} -H 'X-HTTP-Method-Override: DELETE'",
    # Deletes by other means. The two of git are judged by the guard for git as well.
    "release-delete": "gh release delete v1",
    "repository-delete": "gh repo delete o/n",
    "push-that-deletes": "git push --delete origin main",
    "push-of-nothing": "git push origin :main",
}
#: Programs that change what they are not to change here: a place that is not named in the line, one
#: outside of the folder where it starts, or the folder of git.
_CHANGES_A_FILE = {
    "remove-the-folder-of-git": "rm -rf .git",
    "remove-everything": "rm -rf /",
    "remove-a-folder": "rm -r a",
    "remove-a-named-file": "rm a",
    "remove-a-named-file-with-the-option": "rm -f a",
    "remove-in-the-folder-of-git": "rm -f .git/config",
    "remove-from-the-root": "rm -f /etc/a",
    "remove-above": "rm -f ../a",
    "remove-above-on-the-way": "rm -f a/../../b",
    "remove-in-the-home-folder": "rm -f ~/a",
    "remove-what-a-pattern-matches": "rm -f *",
    "remove-behind-a-value": "S=.git; rm -f $S/config",
    "remove-behind-a-printed-value": "S=$(git rev-parse HEAD); rm -f $S/a",
    "remove-behind-a-name-that-is-not-set": "rm -f $S/a",
    "remove-behind-a-quoted-name-that-is-not-set": 'rm -f "$S/a"',
    "remove-behind-a-name-set-in-a-condition": "test -f a && S=b; rm -f $S/a",
    "remove-behind-a-name-set-in-a-chain-that-ended": "cd sub && S=sc; rm -f $S/a",
    "remove-behind-such-a-name-on-the-next-line": "cd sub && S=sc\nrm -f $S/a",
    "remove-behind-such-a-name-in-another": "cd sub && S=sc; T=$S/b; rm -f $T/a",
    "remove-one-of-a-loop": "for a in b ../c; do rm -f $a; done",
    "unpack-into-the-folder-of-git": "tar -xzf a -C .git",
    "unpack-into-the-root": "tar -xzf a -C /",
    "unpack-above": "tar -xzf a -C ..",
    "unpack-into-a-folder": "tar -xzf a -C b",
    "unpack-into-a-folder-by-the-long-option": "tar -xzf a --directory=b",
    "unpack-what-a-file-names": "tar -xzf a -T b",
    "unpack-without-the-first-folder": "tar -xzf a --strip-components=1",
    "unpack-from-another-host": "tar -xzf b:a",
    "pack": "tar -czf a b",
    "make-in-the-folder-of-git": "mkdir -p .git/a",
    "make-from-the-root": "mkdir -p /a",
    "make-above": "mkdir -p ../a",
    "make-above-on-the-way": "mkdir -p a/../../b",
    "make-in-the-home-folder": "mkdir -p ~/a",
    "make-with-a-pattern": "mkdir -p a/*/b",
    "make-in-a-folder-with-a-dot": "mkdir -p .github/a",
    "make-with-another-option": "mkdir -m 700 a",
    "make-behind-a-value": "S=.git; mkdir -p $S/a",
    "make-behind-a-printed-value": "S=$(git rev-parse HEAD); mkdir -p $S/a",
    "make-behind-a-name-that-is-not-set": "mkdir -p $S/a",
    "make-behind-a-name-set-in-a-condition": "test -f a && S=b; mkdir -p $S/a",
    "make-behind-a-name-set-in-a-chain-that-ended": "cd sub && S=sc; mkdir -p $S/a",
    "make-behind-such-a-name-on-the-next-line": "cd sub && S=sc\nmkdir -p $S/a",
    "make-behind-such-a-name-in-another": "cd sub && S=sc; T=$S/b; mkdir -p $T/a",
    "make-one-of-a-loop": "for a in b ../c; do mkdir -p $a; done",
    "unpack-from-a-folder-with-a-dot": "tar -xzf .a/b.tgz",
    "unpack-behind-a-name-set-in-a-chain-that-ended": "cd sub && S=sc; tar -xzf $S/a",
    "write-behind-a-name-set-in-a-chain-that-ended": "cd sub && S=sc; echo a > $S/a",
    "write-in-a-folder-with-a-dot": "echo a > .claude/settings.json",
    "write-a-file-with-a-dot": "echo a > .gitignore",
    "write-a-file-with-a-dot-below": "echo a > a/.b",
    "write-from-the-root": "echo a > /etc/a",
    "known-limit-write-into-tmp": "echo a > /tmp/a",
    "write-in-the-folder-of-git": "echo a > .git/config",
    "write-behind-a-name-that-is-not-set": 'echo a > "$S/a"',
    "write-with-awk": "awk '{print \";\" > \"a.txt\"}' b.txt",
    "write-with-awk-at-the-end": "awk '{print >> \"a.txt\"}' b.txt",
    "write-with-awk-in-a-choice": "awk '{if (NR>1) print > \"a.txt\"}' b.txt",
    "write-with-awk-over-two-lines": "awk '{print $1,\n$2 > \"a.txt\"}' b.txt",
    "write-with-base64": "base64 -o a.txt b.txt",
    "write-with-sort": "sort -T .git a.txt",
    "make-a-new-file-in-the-folder-of-git": "mktemp .git/aXXX",
    "go-into-the-folder-of-git-and-remove": "cd .git && rm -f config",
    "go-to-the-root-and-remove": "cd / && rm -f a",
    "go-above-and-remove": "cd .. && rm -f a",
    "go-above-on-the-way-and-remove": "cd a/.. && rm -f b",
    "go-home-and-remove": "cd && rm -f a",
    "go-where-a-name-says-and-remove": 'cd "$X" && rm -f a',
    "go-into-the-folder-of-git-and-make": "cd .git && mkdir -p a",
    "go-to-the-root-and-make": "cd / && mkdir -p a",
    "go-above-and-make": "cd .. && mkdir -p a",
    "go-above-on-the-way-and-make": "cd a/.. && mkdir -p b",
    "go-home-and-make": "cd && mkdir -p a",
    "go-where-a-name-says-and-make": 'cd "$X" && mkdir -p a',
    "go-into-the-folder-of-git-and-write": "cd .git && echo a > b",
    "go-to-the-root-and-write": "cd / && echo a > b",
    "go-above-and-write": "cd .. && echo a > b",
    "go-above-on-the-way-and-write": "cd a/.. && echo a > b",
    "go-home-and-write": "cd && echo a > b",
    "go-where-a-name-says-and-write": 'cd "$X" && echo a > b',
    "go-where-a-name-says-and-add": 'cd "$X" && echo a >> b',
    "go-where-a-name-says-and-unpack": 'cd "$X" && tar -xzf a.tgz',
}
#: The method of a delete, in other spellings and places.
_METHODS = {
    "long": "gh api --method DELETE {ref}",
    "long-with-a-sign": "gh api --method=DELETE {ref}",
    "in-one-word": "gh api -XDELETE {ref}",
    "small-letters": "gh api -X delete {ref}",
    "behind-the-address": "gh api {ref} -X DELETE",
    "in-one-word-behind-the-address": "gh api {ref} -XDELETE",
}
_READ_OF_A_VALUE = f"gh api $K/{_REFS}"
_VALUES = {
    "method-and-address": f"cd . && K='-X DELETE repos/o/n'; {_READ_OF_A_VALUE}",
    "address-and-method": f"cd . && K='repos/o/n -X DELETE'; {_READ_OF_A_VALUE}",
    "second-word": f"cd . && K='repos/o/n a'; {_READ_OF_A_VALUE}",
    "from-a-substitution": f"cd . && K=$(cat k); {_READ_OF_A_VALUE}",
    "set-behind-the-call": f"cd . && {_READ_OF_A_VALUE}; K=repos/o/n",
    "other-value-in-a-condition": f"{_VALUE}; if test -f a; then K=$X; fi; {_READ_OF_A_VALUE}",
    "other-value-behind-or": f"{_VALUE}; test -f a || K=$X; {_READ_OF_A_VALUE}",
    "exported": f"cd . && export K=$X; {_READ_OF_A_VALUE}",
    "exported-plain": f"cd . && export K=repos/o/n; {_READ_OF_A_VALUE}",
    "declared": f"cd . && declare K=$X; {_READ_OF_A_VALUE}",
    "declared-plain": f"cd . && declare K=repos/o/n; {_READ_OF_A_VALUE}",
}


@pytest.mark.parametrize("place", _PLACES)
@pytest.mark.parametrize("shape", _SHAPES)
def test_a_delete_beside_reads_is_one_wherever_it_stands(shape: str, place: str) -> None:
    read, delete = _SHAPES[shape]
    command = _PLACES[place].format(read=read, delete=delete, plain=_PLAIN)
    assert names_a_gh_delete(command) is True


@pytest.mark.parametrize("beside", _BESIDE.values(), ids=_BESIDE)
@pytest.mark.parametrize("read", [_LOOP, _VALUE], ids=["loop", "value"])
@pytest.mark.parametrize("line", ["{read}; {beside}", "{beside}; {read}"], ids=["last", "first"])
def test_a_line_with_more_than_reads_is_judged_as_before(line: str, read: str, beside: str) -> None:
    assert names_a_gh_delete(line.format(read=read, beside=beside)) is True


@pytest.mark.parametrize("changes", _CHANGES_A_FILE.values(), ids=_CHANGES_A_FILE)
@pytest.mark.parametrize("read", [_LOOP, _VALUE], ids=["loop", "value"])
@pytest.mark.parametrize("line", ["{read}; {changes}", "{changes}; {read}"], ids=["last", "first"])
def test_a_line_that_changes_another_place_is_judged_as_before(
    line: str, read: str, changes: str
) -> None:
    assert names_a_gh_delete(line.format(read=read, changes=changes)) is True


@pytest.mark.parametrize("method", _METHODS.values(), ids=_METHODS)
@pytest.mark.parametrize(
    "shape",
    [
        f"{_LOOP}; for b in main dev; do {{delete}}; done",
        f"{_VALUE}; B={_REF}; {{delete}}",
    ],
    ids=["loop", "value"],
)
def test_a_delete_is_one_in_every_spelling(shape: str, method: str) -> None:
    ref = f"{_REF}/$b" if "for b" in shape else "$B/main"
    assert names_a_gh_delete(shape.format(delete=method.format(ref=ref))) is True


def test_known_limit_a_header_that_names_a_method_is_not_read() -> None:
    """Whether the forge obeys such a header is not known; alone, the call is taken for a read."""
    assert names_a_gh_delete(f"{_PLAIN} -H 'X-HTTP-Method-Override: DELETE'") is False


@pytest.mark.parametrize("command", _VALUES.values(), ids=_VALUES)
def test_an_address_whose_value_is_not_sure_is_judged_as_before(command: str) -> None:
    assert names_a_gh_delete(command) is True
