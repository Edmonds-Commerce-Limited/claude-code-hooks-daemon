"""Each statement of a command is judged by itself: a ``gh api`` read stays one beside others."""

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import names_a_gh_delete

_REF = "repos/o/n/git/refs/heads"
_JOBS = "for j in 111 222; do "
_LOG = "gh api repos/o/n/actions/jobs/$j/logs"
_QUOTED_LOG = 'gh api "repos/o/n/actions/jobs/$j/logs"'
#: Words that a delete has as well, in a pattern that is only looked for.
_FIND = "| grep -E 'error|delete|force'"
_READ = "gh api repos/o/n/commits/main"

_ALLOWED = {
    # A loop over words that are written out.
    "loop": f"{_JOBS}{_LOG} {_FIND}; done",
    "loop-quoted": f"{_JOBS}{_QUOTED_LOG} {_FIND}; done",
    "loop-braces": f"{_JOBS}gh api repos/o/n/actions/jobs/${{j}}/logs {_FIND}; done",
    "loop-timeout": f"{_JOBS}timeout 25 {_LOG} {_FIND}; done",
    "loop-query": f'{_JOBS}gh api "repos/o/n/actions/runs/$j/jobs?per_page=100" {_FIND}; done',
    "loop-line-breaks": f"for j in 111 222\ndo\n{_LOG} {_FIND}\ndone",
    "loop-name-printed": f'{_JOBS}echo "$j"; {_LOG} {_FIND}; done',
    "loop-behind-other-programs": (
        f"cat a.txt > b.txt; cut -d: -f1 b.txt; {_JOBS}{_LOG} {_FIND}; done"
    ),
    "loop-into-a-file": f"{_JOBS}{_LOG} > out.txt; grep -c delete out.txt; done",
    "loop-filter": f"{_JOBS}{_QUOTED_LOG} --jq '.[]|select(.name!=\"delete\")'; done",
    # The words of a program beside the read.
    "pattern-behind": f"{_READ} {_FIND}",
    "field-option-behind": f'{_READ} | cut -d " " -f 1 | grep -F "$X"',
    "searched-behind": f"{_READ} > a.json && grep -c force a.json",
    # Allowed by the older check too.
    "removed-behind": f"{_READ} > a.json && grep -c force a.json && rm -f a.json",
    "searched-in-front": f"grep -c delete a.txt; {_READ}",
    "decoded": f"{_READ} --jq .content | base64 -d | grep -c delete",
    "listed": f"{_READ} > a.json && ls -d a/*/ | grep -c force && D=$(ls -d a/*/) && echo $D",
    # A read inside the quoted address of a read.
    "inner-read": f'gh api "repos/o/n/commits/$({_READ} --jq .sha)" {_FIND}',
    "inner-read-quoted-filter": f"gh api \"repos/o/n/commits/$({_READ} --jq '.sha')\" {_FIND}",
    "inner-commit": f'gh api "repos/o/n/contents/a.txt?ref=$(git rev-parse HEAD)" {_FIND}',
    # Numbered arguments in a quoted address.
    "numbered-arguments": (
        "for p in 'o/n 111' 'o/m 222'; do set -- $p; "
        f'gh api "repos/$1/actions/runs/$2" --jq .status {_FIND}; done'
    ),
    # A value that is set once, as one plain word.
    "value": f"K=repos/o/n; gh api $K/commits/main {_FIND}",
    "value-quoted": f'K=repos/o/n; gh api "$K/commits/main" {_FIND}',
    "value-behind-a-cd": f"cd . && K=repos/o/n; gh api $K/commits/main {_FIND}",
    # An address made of two names, and a program beside it that only counts lines.
    "two-names": (
        "timeout 25 teamchat verify a > b.txt; cut -c 1-80 b.txt; R=repos/o/n; "
        "for j in 111 222; do gh api --allow-escape-sequences $R/actions/jobs/$j/logs "
        "| grep -E -- 'analyzers: passed|golangci: passed|FAIL|FAILED' | cut -c 1-200 "
        "| awk 'NR<=20'; echo $j; done"
    ),
    "awk-counts-lines": f"R=repos/o/n; gh api $R/commits/main {_FIND} | awk 'NR>=2 && NR<=20'",
    "statements-in-the-address": (
        'for j in a b; do gh api "repos/o/n/contents/$j.txt?ref='
        '$(test "$j" = a && echo main || echo dev)" --jq .content | base64 -d '
        "| grep -c delete; done"
    ),
}

_REFUSED = {
    # Known limits: what the line removes here is judged as before.
    "known-limit-removed-in-front": f"rm -f b.txt; {_JOBS}{_LOG} {_FIND}; done",
    "known-limit-removed-in-front-of-two-names": (
        "timeout 25 teamchat verify a > b.txt; rm b.txt; R=repos/o/n; "
        f"for j in 111 222; do gh api $R/actions/jobs/$j/logs {_FIND}; done"
    ),
    # A delete, in the statement itself or beside the read.
    "delete": f'for j in main dev; do gh api -X DELETE "{_REF}/$j"; done',
    "delete-bare": f"for j in main dev; do gh api -X DELETE {_REF}/$j; done",
    "delete-long-option": f"for j in main dev; do gh api --method DELETE {_REF}/$j; done",
    "delete-behind-the-address": f"for j in main dev; do gh api {_REF}/$j -X DELETE; done",
    "delete-in-front-of-the-read": f"{_JOBS}gh api -X DELETE {_REF}/$j; {_LOG} {_FIND}; done",
    "delete-behind-the-read": f"{_JOBS}{_LOG} {_FIND}; gh api -X DELETE {_REF}/$j; done",
    "delete-behind-the-loop": f"{_JOBS}{_LOG} {_FIND}; done; gh api -X DELETE {_REF}/main",
    "delete-in-front-of-the-loop": f"gh api -X DELETE {_REF}/main; {_JOBS}{_LOG} {_FIND}; done",
    "delete-behind-a-pipe": f"{_READ} | gh api -X DELETE {_REF}/main",
    "delete-in-a-substitution": f"{_READ}; echo $(gh api -X DELETE {_REF}/main)",
    "delete-behind-a-listing": f"{_READ} > a.json && ls -d a/*/ && gh api -X DELETE {_REF}/main",
    "delete-from-a-listing": f"{_READ}; gh api -X DELETE {_REF}/$(ls a)",
    "delete-with-the-pull-request": f"{_JOBS}{_LOG} {_FIND}; done; gh pr merge 1 --delete-branch",
    "forced-sync": f"{_READ} {_FIND}; gh repo sync o/n --force",
    # A name that could hold an option, or that is one.
    "word-is-the-method": f"for j in GET DELETE; do gh api -X $j {_REF}/main; done",
    "word-is-the-method-quoted": f'for j in GET DELETE; do gh api -X "$j" {_REF}/main; done',
    "word-is-an-option": f"for j in -XDELETE; do gh api $j {_REF}/main; done",
    "word-is-an-option-quoted": f'for j in -XDELETE; do gh api "$j" {_REF}/main; done',
    "word-with-a-blank": f"for j in 'main -X DELETE'; do gh api {_REF}/$j; done",
    "value-is-an-option": f"K=-XDELETE; gh api $K {_REF}/main",
    "value-is-an-option-quoted": f'K=-XDELETE; gh api "$K" {_REF}/main',
    "value-with-a-blank": f"K='main -X DELETE'; gh api {_REF}/$K",
    # A name whose value the line does not show.
    "words-from-a-variable": f"for j in $L; do gh api {_REF}/$j {_FIND}; done",
    "words-from-a-substitution": f"for j in $(cat l); do gh api {_REF}/$j {_FIND}; done",
    "words-from-file-names": f"for j in *; do gh api {_REF}/$j {_FIND}; done",
    "word-with-a-question-mark": f"for j in a?; do gh api {_REF}/$j {_FIND}; done",
    "set-again": f"{_JOBS}j=$X; gh api {_REF}/$j {_FIND}; done",
    "read-again": f"{_JOBS}read j; gh api {_REF}/$j {_FIND}; done",
    "printed-into-again": f"{_JOBS}printf -v j %s x; gh api {_REF}/$j {_FIND}; done",
    "set-by-a-name-reference": f"declare -n r=j; {_JOBS}r=$X; gh api {_REF}/$j {_FIND}; done",
    "set-by-a-function": f"f() {{ j=$X; }}; {_JOBS}f; gh api {_REF}/$j {_FIND}; done",
    "set-by-a-file": f"{_JOBS}. ./a; gh api {_REF}/$j {_FIND}; done",
    "used-in-front-of-the-loop": f"gh api {_REF}/$j {_FIND}; {_JOBS}echo $j; done",
    "used-behind-the-loop": f"{_JOBS}echo $j; done; gh api {_REF}/$j {_FIND}",
    "used-in-two-loops": f"{_JOBS}echo $j; done; for j in $L; do gh api {_REF}/$j {_FIND}; done",
    "value-in-a-branch": f"if test -f a; then K=main; fi; gh api {_REF}/$K {_FIND}",
    "value-behind-or": f"test -f a || K=main; gh api {_REF}/$K {_FIND}",
    "value-in-the-background": f"K=main & gh api {_REF}/$K {_FIND}",
    "value-in-a-loop": f"for i in 1; do K=main; done; gh api {_REF}/$K {_FIND}",
    "value-set-twice": f"K=main; K=$X; gh api {_REF}/$K {_FIND}",
    "separator-changed": f"IFS=1; for j in 111; do gh api {_REF}/$j {_FIND}; done",
    # Bare: the output of a command and a numbered argument may be more than one word.
    "inner-read-bare": f"gh api {_REF}/$({_READ} --jq .sha) {_FIND}",
    "numbered-arguments-bare": f"set -- $p; gh api {_REF}/$1 {_FIND}",
    "all-arguments": f'set -- $p; gh api "$@" {_FIND}',
    # An option that no list of reads has.
    "field": f"{_JOBS}gh api {_REF}/$j -F force=true; done",
    "body": f"{_JOBS}gh api {_REF}/$j --input a.json; done",
    "header-from-a-variable": f'gh api -H "$H" {_REF}/main {_FIND}',
    "host-from-a-variable": f'gh api --hostname "$H" {_REF}/main {_FIND}',
    "two-addresses": f"gh api {_REF}/main {_REF}/dev {_FIND}",
    # What may give a later word another meaning, or runs what it is given.
    "unknown-program-beside": f"./a delete; gh api {_REF}/$X",
    "shell-beside": f"{_READ}; sh -c 'gh api -X DELETE {_REF}/main'",
    "words-handed-on": f"{_READ}; echo {_REF}/main | xargs gh api -X DELETE",
    "sort-starts-a-program": f"{_READ} | sort --compress-program='gh api -X DELETE {_REF}/main'",
    "pager": f"GH_PAGER='gh api -X DELETE {_REF}/main' {_READ}",
    "pager-exported": f"export PAGER='gh api -X DELETE {_REF}/main'; {_READ}",
    "process-substitution": f"{_READ} > >(gh api -X DELETE {_REF}/main)",
    "unknown-option": f"gh api --unknown {_REF}/main {_FIND}",
    "awk-starts-a-program": f"{_READ} | awk 'BEGIN {{system(\"gh api -X DELETE {_REF}/main\")}}'",
    "awk-feeds-a-program": f"echo {_REF}/main | awk '{{print | \"xargs gh api -X DELETE\"}}'",
    "delete-among-the-statements-in-the-address": (
        f'gh api "repos/o/n/contents/a?ref=$(test -f a && gh api -X DELETE {_REF}/main)"'
    ),
    "delete-beside-a-file-that-grows": f"{_READ} >> a.txt; gh api -X DELETE {_REF}/main >> a.txt",
}


@pytest.mark.parametrize("command", _ALLOWED.values(), ids=_ALLOWED)
def test_a_read_beside_other_statements_is_no_delete(command: str) -> None:
    assert names_a_gh_delete(command) is False


@pytest.mark.parametrize("command", _REFUSED.values(), ids=_REFUSED)
def test_no_delete_that_was_refused_is_allowed_now(command: str) -> None:
    assert names_a_gh_delete(command) is True
