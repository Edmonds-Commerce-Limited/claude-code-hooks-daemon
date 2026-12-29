"""A ``gh api`` read into a file, with another program behind it that has options of its own."""

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import names_a_gh_delete

_SET = "cd sub && S=sc && "
_READ = _SET + "gh api repos/o/n/tarball/0123abc > $S/a"
_DELETE = "gh api -X DELETE repos/o/n/git/refs/heads/x"

_ALLOWED = {
    "unpack": f"{_READ} && tar -xz -f $S/a",
    "unpack-in-a-cluster": f"{_READ} && tar -xzf $S/a",
    "two-programs": f"{_READ} && tar -xzf $S/a && cat $S/b",
    "folder-made-in-front": f"mkdir -p sc; {_READ} && tar -xzf $S/a",
    "address-in-a-variable": (
        "cd sub && S=sc && R=repos/o/n && gh api $R/tarball/0123abc > $S/a && tar -xzf $S/a"
    ),
    "address-in-quotes": (
        'cd sub && S=sc && R=repos/o/n && gh api "$R/tarball/0123abc" > "$S/a" && tar -xzf "$S/a"'
    ),
    "listed-in-a-substitution": f"{_READ} && tar -xzf $S/a && echo $(ls sc)",
    "folder-from-a-substitution": (
        "D=$(mktemp -d); gh api repos/o/n/tarball/0123abc > $D/a && tar -xzf $D/a"
    ),
    "two-reads": f"{_READ} && tar -xzf $S/a && gh api repos/o/n/tarball/4567def > $S/b",
}

_REFUSED = {
    # Known limits: what the line removes here is judged as before, also when it is named.
    "known-limit-removed": f"{_READ} && rm -f $S/a",
    "known-limit-removed-behind-a-program": f"{_READ} && tar -xzf $S/a && rm -f $S/a",
    "known-limit-removed-behind-a-semicolon": f"{_READ}; rm -f $S/a",
    "known-limit-removed-behind-or": f"{_READ} || rm -f $S/a",
    "delete-behind-and": f"{_READ} && {_DELETE}",
    "delete-behind-a-semicolon": f"{_READ}; {_DELETE}",
    "delete-first": f"{_DELETE} && gh api repos/o/n/tarball/0123abc > $S/a",
    "delete-first-then-a-program": f"{_DELETE} && tar -xzf $S/a",
    "delete-behind-a-program": f"{_READ} && tar -xzf $S/a && {_DELETE}",
    "delete-in-a-loop": f"{_READ}; for b in x y; do gh api -X DELETE repos/o/n/git/refs/heads/$b; done",
    "delete-in-a-subshell": f"{_READ}; ({_DELETE})",
    "delete-in-a-substitution": f"{_READ}; echo $({_DELETE})",
    "delete-behind-a-pipe": f"{_READ}; echo a | {_DELETE}",
    "xargs-with-the-delete": f"{_READ}; echo x | xargs {_DELETE}",
    "xargs-with-the-address": f"{_READ}; echo repos/o/n/git/refs/heads/x | xargs gh api -X DELETE",
    "shell-with-the-delete": f"{_READ}; sh -c '{_DELETE}'",
    "method-in-a-variable": f"{_READ}; M=DELETE; gh api -X $M repos/o/n/git/refs/heads/x",
    "address-and-method-in-variables": f"{_READ}; gh api $A -X $M",
    "method-behind-the-file": "gh api $A > $S/a -X $M",
    "field-behind-the-file": "gh api $A > $S/a -f $M",
    "method-on-the-next-line": f"{_READ}; gh api repos/o/n/git/refs/heads/x \\\n -X DELETE",
    "delete-on-the-next-line": f"{_READ}\n{_DELETE}",
    "pull-request": f"{_READ} && gh pr merge 1 --delete-branch",
    "pull-request-first": "gh pr merge 1 --delete-branch && tar -xzf $S/a",
    "forced-sync": f"{_READ} && gh repo sync o/n --force",
}


@pytest.mark.parametrize("command", _ALLOWED.values(), ids=_ALLOWED)
def test_a_read_with_another_program_behind_it_is_no_delete(command: str) -> None:
    assert names_a_gh_delete(command) is False


@pytest.mark.parametrize("command", _REFUSED.values(), ids=_REFUSED)
def test_any_other_program_or_a_delete_is_judged_as_before(command: str) -> None:
    assert names_a_gh_delete(command) is True
