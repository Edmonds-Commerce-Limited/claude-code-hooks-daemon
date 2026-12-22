"""GitHub #1024: branch protection and ruleset calls are no remote branch delete or move.

The screen that decides whether a ``gh api`` call may carry a ref delete matched any POST
or PATCH beside a ``/branches/`` path, which takes in the whole protection API, and any
``--input``, whatever route the call names. Only a DELETE of ``git/refs/...``, a POST to
``branches/<name>/rename``, a PATCH of ``git/refs/...`` and a GraphQL ``updateRef`` or
``deleteRef`` delete or move a branch; a call that names one of those, or whose route or
method cannot be read, is still judged. Related: #851 (the GET class), #729 (an earlier
POST false positive), #757 (message text).
"""

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import names_a_gh_delete

_PROTECTION_CALLS = [
    # The three shapes the issue reports.
    "gh api -X POST repos/O/R/branches/main/protection/required_status_checks/contexts"
    " -f 'contexts[]=ci / qa'",
    "gh api -X PUT repos/O/R/rulesets/123 --input ruleset.json",
    "timeout 30 gh api -X PUT repos/O/R/rulesets/123 --input ruleset.json",
    # The rest of the protection and ruleset API.
    "gh api -X PUT repos/O/R/branches/main/protection --input protection.json",
    "gh api --method PATCH repos/O/R/branches/main/protection/required_pull_request_reviews"
    " -F required_approving_review_count=1",
    "gh api -X POST repos/O/R/branches/main/protection/enforce_admins",
    "gh api -X POST repos/O/R/rulesets --input ruleset.json",
    "gh api --method=POST repos/O/R/branches/main/protection/restrictions/users -f 'users[]=x'",
]

_STILL_JUDGED = [
    "gh api -X POST repos/O/R/branches/main/rename -f new_name=trunk",
    "gh api --method POST repos/O/R/branches/fix/x/rename -f new_name=y",
    "gh api -X DELETE repos/O/R/git/refs/heads/x",
    "gh api -X PATCH repos/O/R/git/refs/heads/x -f sha=abc -F force=true",
    "gh api -X PATCH repos/O/R/git/refs/heads/x --input move.json",
    "gh api -X POST repos/O/R/git/refs --input create.json",
    "gh api graphql --input mutation.json",
    "gh api -X PUT $ROUTE --input body.json",
    "gh api -X $METHOD repos/O/R/branches/main/protection --input body.json",
    "gh api repos/O/R/branches/main/rename --input body.json",
    # Only the documented protection sub-paths count: the last segment is what routes.
    "gh api -X POST repos/O/R/branches/main/protection/rename -f new_name=y",
    "gh api -X POST repos/O/R/branches/main/protection/../rename -f new_name=y",
    "gh api -X PUT repos/O/R/rulesets/$ID --input ruleset.json",
    "gh api -X PUT -X DELETE repos/O/R/rulesets/1",
    "gh api -X PUT repos/O/R/rulesets/1 repos/O/R/git/refs/heads/x --input f.json",
    # Removing protection or a ruleset moves no ref, but takes away the cover against
    # force pushes and deletes, so it stays refused (review F1; coordinator ruling).
    "gh api -X DELETE repos/O/R/branches/main/protection",
    "gh api --method DELETE repos/O/R/branches/main/protection/required_pull_request_reviews",
    "gh api -X DELETE repos/O/R/rulesets/123",
    "gh api -X DELETE orgs/O/rulesets/123",
    "timeout 30 gh api -X DELETE repos/O/R/rulesets/123",
    # Any spelling of those routes: the refusal is looser than the allow pattern.
    "gh api -X DELETE repos/O/R/rulesets/5/",
    "gh api -X DELETE 'repos/O/R/rulesets/5?x=1'",
    "gh api -X DELETE repos/O/R/rulesets/5/history",
    "gh api -X DELETE repos/O/R/RuleSets/5",
    "gh api -X DELETE repos/O/R/branches/main/protection/required_linear_history",
    # A percent-encoded segment is still refused, whether or not GitHub's router
    # decodes it (seat .2's review nit).
    "gh api -X DELETE repos/O/R/rule%73ets/5",
    "gh api -X DELETE repos/O/R/%72ulesets/5",
    "gh api -X DELETE orgs/O/rule%73ets/5",
    "gh api -X DELETE repos/O/R/branches/main/prot%65ction",
    "gh api -X DELETE repos/O/R/branches/main/protection%2Frequired_signatures",
    # `timeout` is read through only for a call that cannot touch a ref.
    "timeout 30 gh pr merge 5 --delete-branch",
    "timeout 30 gh api -X DELETE repos/O/R/git/refs/heads/x",
    "timeout 30 gh api -X POST repos/O/R/branches/main/rename -f new_name=y",
    "timeout -s KILL 30 gh api -X DELETE repos/O/R/git/refs/heads/x",
    "timeout $T gh api -X DELETE repos/O/R/git/refs/heads/x",
    "timeout 30 gh api -X DELETE repos/O/R/git/refs/heads/x > out.txt",
]

#: Printed text that a later program in the pipeline RUNS is still judged.
_PRINTED_THEN_RUN = [
    "printf '%s\\n' 'gh api -X DELETE repos/O/R/git/refs/heads/x' | bash",
    "printf '%s\\n' 'gh api -X DELETE repos/O/R/git/refs/heads/x' | cat | sh",
    "echo 'gh api -X DELETE repos/O/R/git/refs/heads/x' | timeout 9 sh",
    "printf 'gh pr merge 5 --delete-branch' | xargs -I{} sh -c {}",
]


#: Seen while working this issue: a message piped to another program, whose prose names
#: ``gh``, holds an apostrophe (``I'm``) and the word ``deleted``. The text only ever
#: reaches ``teamchat`` on stdin; ``gh`` never runs (#757 is the message-text class).
_MESSAGE_PROSE = (
    "printf '%s\\n' \"The gh call now fetches the body.\nThe names are now deleted on "
    "removal.\nOn (2), I'm keeping it as ruled.\" | timeout 20 teamchat reply 'ID' 2>&1"
    " | cut -c 1-30"
)


def test_message_prose_naming_gh_is_no_ref_delete() -> None:
    assert not names_a_gh_delete(_MESSAGE_PROSE)


@pytest.mark.parametrize("command", _PROTECTION_CALLS)
def test_a_protection_or_ruleset_call_is_no_ref_delete(command: str) -> None:
    assert not names_a_gh_delete(command)


@pytest.mark.parametrize("command", _STILL_JUDGED)
def test_a_call_that_can_delete_or_move_a_branch_is_still_judged(command: str) -> None:
    assert names_a_gh_delete(command)


@pytest.mark.parametrize("command", _PRINTED_THEN_RUN)
def test_printed_text_a_pipeline_runs_is_still_judged(command: str) -> None:
    assert names_a_gh_delete(command)


def test_printed_text_through_several_text_readers_is_no_ref_delete() -> None:
    command = "printf '%s\\n' \"gh: deleted --input\" | cat | timeout 9 teamchat say | wc -l"
    assert not names_a_gh_delete(command)
