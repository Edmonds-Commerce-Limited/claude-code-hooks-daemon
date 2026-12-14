"""The GitHub routes that delete a remote branch meet the same merged proof as `git push --delete`.

`gh api -X DELETE repos/<o>/<r>/git/refs/heads/<b>` and `gh pr close|merge <n> --delete-branch`
delete a branch on the remote exactly as a push does. A merged branch passes; an unmerged one,
a tag, the default branch and anything that cannot be read are refused.
"""

import json
import re
import shutil
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.support.git_fixtures import commit_content, run_git

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core.active_wip import add_active_wip
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler
from claude_code_hooks_daemon.utils.git_repo import run_git as read_git
from claude_code_hooks_daemon.utils.github_issue_validity import GhError, GhRunner

_GITHUB_URL = "https://github.com/acme/widgets.git"


@pytest.fixture(autouse=True)
def _reset_disclosure_tracker() -> Any:
    reset_data_layer()
    yield
    reset_data_layer()


_LOCAL_ORIGIN = re.compile(r"\S*/origin\.git")


@pytest.fixture(autouse=True)
def _local_bare_repository_stands_for_the_hosted_one(monkeypatch: pytest.MonkeyPatch) -> None:
    """Report the fixture's local bare repository, where git resolves a URL, as the hosted one.

    The clone's `insteadOf` sends transport to a local bare repository, so `git remote
    get-url` answers with that path. Only that answer is mapped back to the hosted URL, so
    the identity check itself runs for real; any other rewrite is judged as it resolves.
    """

    def run(directory: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        answer = read_git(directory, *args, **kwargs)
        if args[:2] == ("remote", "get-url"):
            answer.stdout = _LOCAL_ORIGIN.sub(_GITHUB_URL, answer.stdout)
        return answer

    monkeypatch.setattr("claude_code_hooks_daemon.core.gh_delete_routes.run_git", run)


class _FakeGh:
    """A `gh` runner that answers `pr view` from a fixed answer and records every call."""

    def __init__(self, view: Any = None, error: str | None = None) -> None:
        self.view = view
        self.error = error
        self.calls: list[list[str]] = []

    def __call__(self, args: Sequence[str]) -> str:
        self.calls.append(list(args))
        if self.error is not None:
            raise GhError(self.error)
        return json.dumps(self.view)

    def factory(self) -> Callable[[Path], GhRunner]:
        return lambda _directory: self


_SOME_OID = "1" * 40


def _pr(
    head: str,
    *,
    owner: str = "acme",
    base: str = "main",
    oid: str = _SOME_OID,
    state: str | None = "OPEN",
) -> dict[str, Any]:
    answer: dict[str, Any] = {
        "headRefName": head,
        "headRepositoryOwner": {"login": owner},
        "baseRefName": base,
        "headRefOid": oid,
    }
    if state is not None:
        answer["state"] = state
    return answer


def _tip(clone: Path, ref: str) -> str:
    return read_git(clone, "rev-parse", ref).stdout.strip()


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """A clone whose `origin` is a GitHub URL served by a local bare repository."""
    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    run_git(tmp_path, "init", "--bare", "--initial-branch=main", str(origin))
    run_git(tmp_path, "init", "--initial-branch=main", str(work))
    run_git(work, "config", "user.email", "t@example.invalid")
    run_git(work, "config", "user.name", "Tester")
    run_git(work, "config", "commit.gpgsign", "false")
    run_git(work, "config", f"url.{origin}.insteadOf", _GITHUB_URL)
    run_git(work, "remote", "add", "origin", _GITHUB_URL)
    run_git(work, "commit", "--allow-empty", "-m", "base")
    run_git(work, "push", "-u", "origin", "main")
    run_git(work, "remote", "set-head", "origin", "main")
    run_git(work, "push", "origin", "main:refs/heads/merged")
    run_git(work, "checkout", "-b", "unmerged")
    commit_content(work, "only on unmerged")
    run_git(work, "push", "-u", "origin", "unmerged")
    run_git(work, "checkout", "main")
    run_git(work, "fetch", "origin")
    run_git(work, "tag", "v1")
    run_git(work, "push", "origin", "v1")
    return work


def _input(command: str, cwd: Path) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


@pytest.mark.parametrize("repository", ["acme/widgets", "other/fork"])
def test_a_url_rewrite_to_another_repository_is_refused_for_either_name(
    clone: Path, repository: str
) -> None:
    run_git(clone, "config", "--remove-section", f"url.{clone.parent / 'origin.git'}")
    run_git(clone, "config", "url.https://github.com/other/fork.insteadOf", _GITHUB_URL)
    command = f"gh api --hostname github.com -X DELETE repos/{repository}/git/refs/heads/merged"
    result = DestructiveGitHandler().handle(_input(command, clone))
    assert result.decision == "deny"
    assert "rewrite" in (result.reason or "")


_API_SPELLINGS = ["gh api --hostname github.com -X DELETE repos/acme/widgets/git/refs/heads/{b}"]
_API_CANONICAL = "gh api --hostname github.com -X DELETE repos/acme/widgets/git/refs/heads/<branch>"

#: Forms of a ref delete that are not the canonical command; each is refused, whatever it deletes.
_NON_CANONICAL_API = [
    "gh api --method DELETE repos/acme/widgets/git/refs/heads/{b}",
    "gh api --method=DELETE repos/acme/widgets/git/refs/heads/{b}",
    "gh api -XDELETE repos/acme/widgets/git/refs/heads/{b}",
    "gh api -X delete repos/acme/widgets/git/refs/heads/{b}",
    "gh api repos/acme/widgets/git/refs/heads/{b} -X DELETE",
    "gh api -X DELETE /repos/acme/widgets/git/refs/heads/{b}",
    "gh api -X DELETE https://api.github.com/repos/acme/widgets/git/refs/heads/{b}",
    "gh api -H 'Accept: application/vnd.github+json' -X DELETE "
    "repos/acme/widgets/git/refs/heads/{b}",
    "gh api -X DELETE repos/{{owner}}/{{repo}}/git/refs/heads/{b}",
    "gh api -X DELETE repos/acme/widgets/git/refs/heads/{b} --silent",
    "GH_TOKEN=x gh api -X DELETE repos/acme/widgets/git/refs/heads/{b}",
]


def test_a_patch_of_a_ref_is_refused_naming_git_push(clone: Path) -> None:
    handler = DestructiveGitHandler()
    command = "gh api -X PATCH repos/acme/widgets/git/refs/heads/merged -F force=true"
    hook_input = _input(command, clone)
    assert handler.matches(hook_input) is True
    result = handler.handle(hook_input)
    assert result.decision == "deny"
    assert "git push" in (result.reason or "")


@pytest.mark.parametrize("template", _NON_CANONICAL_API)
def test_a_non_canonical_ref_delete_is_refused_with_the_canonical_command(
    clone: Path, template: str
) -> None:
    handler = DestructiveGitHandler()
    hook_input = _input(template.format(b="merged"), clone)
    assert handler.matches(hook_input) is True
    result = handler.handle(hook_input)
    assert result.decision == "deny"
    assert result.rule == RuleID.GIT_PUSH_DELETE_REMOTE
    assert _API_CANONICAL in (result.reason or "")


@pytest.mark.parametrize("template", _API_SPELLINGS)
def test_api_delete_of_a_merged_branch_is_allowed(clone: Path, template: str) -> None:
    handler = DestructiveGitHandler()
    hook_input = _input(template.format(b="merged"), clone)
    assert handler.matches(hook_input) is True
    assert handler.handle(hook_input).decision == "allow"


@pytest.mark.parametrize("template", _API_SPELLINGS)
def test_api_delete_of_an_unmerged_branch_is_refused_with_the_two_routes(
    clone: Path, template: str
) -> None:
    handler = DestructiveGitHandler()
    hook_input = _input(template.format(b="unmerged"), clone)
    assert handler.matches(hook_input) is True
    result = handler.handle(hook_input)
    assert result.decision == "deny"
    assert result.rule == RuleID.GIT_PUSH_DELETE_REMOTE
    reason = result.reason or ""
    assert "unmerged" in reason
    assert "branch-reject request" in reason
    assert "--remote-only" in reason
    assert "human" in reason


@pytest.mark.parametrize(
    "command",
    [
        "gh api -X DELETE repos/acme/widgets/git/refs/tags/v1",
        "gh api -X DELETE repos/acme/widgets/git/refs/heads/main",
        "gh api -X DELETE repos/acme/widgets/git/refs/heads/nonesuch",
        "gh api -X DELETE repos/other/elsewhere/git/refs/heads/merged",
        "gh api -X DELETE repos/acme/widgets/git/refs/heads/$BRANCH",
        "gh api -X DELETE repos/acme/widgets/git/refs/heads/{{branch}}",
        "gh api -X DELETE repos/acme/widgets/git/refs",
        "gh api -X DELETE repos/acme/widgets/git/refs/notes/x",
        "gh api -X DELETE $ENDPOINT/git/refs/heads/merged",
        "gh api -X DELETE repos/acme/widgets/git/refs/heads/merged $(echo x)",
        "gh api -X DELETE repos/acme/widgets/git/refs/heads/merged "
        "repos/acme/widgets/git/refs/heads/unmerged",
    ],
)
def test_api_delete_that_cannot_be_proven_is_refused(clone: Path, command: str) -> None:
    handler = DestructiveGitHandler()
    hook_input = _input(command, clone)
    assert handler.matches(hook_input) is True
    assert handler.handle(hook_input).decision == "deny"


@pytest.mark.parametrize(
    "command",
    [
        "gh api repos/acme/widgets/pulls",
        "gh pr create -d",
        "gh pr close 12",
        "gh pr merge 12 --squash",
        "gh pr merge 12 --squash -R github.com/acme/widgets",
        "gh pr view 12 --json headRefName",
        "gh pr list",
    ],
)
def test_commands_that_delete_no_remote_branch_are_not_ours(clone: Path, command: str) -> None:
    assert DestructiveGitHandler().matches(_input(command, clone)) is False


@pytest.mark.parametrize(
    "command",
    [
        "gh api repos/acme/widgets/git/refs/heads/unmerged",
        "gh api -X DELETE repos/acme/widgets/issues/1/labels/bug",
        "git commit -m 'refuse gh pr close 5 -d unless canonical'",
    ],
)
def test_plain_api_calls_and_inert_message_text_are_not_ours(clone: Path, command: str) -> None:
    hook_input = _input(command, clone)
    handler = DestructiveGitHandler()
    assert not handler.matches(hook_input) or handler.handle(hook_input).decision == "allow"


@pytest.mark.parametrize(
    "command",
    [
        "echo gh api -X DELETE repos/acme/widgets/git/refs/heads/unmerged",
        "gh pr close 12 --comment 'no --delete-branch here'",
    ],
)
def test_a_gh_command_carrying_a_trigger_token_is_judged_as_a_whole(
    clone: Path, command: str
) -> None:
    """Accepted over-refusal: a trigger token next to a `gh` token is judged, whatever it means."""
    handler = DestructiveGitHandler()
    hook_input = _input(command, clone)
    assert handler.matches(hook_input) is True
    assert handler.handle(hook_input).decision == "deny"


@pytest.mark.parametrize(
    "command",
    [
        "gh api graphql -f query='mutation { deleteRef(input: {refId: \"x\"}) { __typename } }'",
        "gh api graphql -F query=@/nonexistent/q.graphql",
    ],
)
def test_a_graphql_ref_delete_is_refused_naming_the_supported_route(
    clone: Path, command: str
) -> None:
    handler = DestructiveGitHandler()
    hook_input = _input(command, clone)
    assert handler.matches(hook_input) is True
    result = handler.handle(hook_input)
    assert result.decision == "deny"
    assert result.rule == RuleID.GIT_PUSH_DELETE_REMOTE
    assert "delete-branch --remote-only" in (result.reason or "")


def test_a_graphql_read_is_not_ours(clone: Path) -> None:
    command = "gh api graphql -f query='query { viewer { login } }'"
    assert DestructiveGitHandler().matches(_input(command, clone)) is False


def test_a_chain_of_gh_deletes_is_refused_as_not_one_simple_command(clone: Path) -> None:
    handler = DestructiveGitHandler()
    command = f"{_API_SPELLINGS[0].format(b='merged')} && {_API_SPELLINGS[0].format(b='unmerged')}"
    result = handler.handle(_input(command, clone))
    assert result.decision == "deny"
    assert "not exactly one simple" in (result.reason or "")


def test_the_api_route_agrees_with_git_push_delete(clone: Path) -> None:
    handler = DestructiveGitHandler()
    for branch, expected in (("merged", "allow"), ("unmerged", "deny")):
        push = handler.handle(_input(f"git push origin --delete {branch}", clone)).decision
        api = handler.handle(_input(_API_SPELLINGS[0].format(b=branch), clone)).decision
        assert push == api == expected


_R = "--delete-branch -R github.com/acme/widgets"


@pytest.mark.parametrize("verb", ["close", "merge"])
def test_a_pr_delete_of_a_merged_head_is_allowed(clone: Path, verb: str) -> None:
    fake = _FakeGh(_pr("merged", oid=_tip(clone, "origin/merged")))
    handler = DestructiveGitHandler(gh_runner_factory=fake.factory())
    hook_input = _input(f"gh pr {verb} 12 {_R}", clone)
    assert handler.matches(hook_input) is True
    assert handler.handle(hook_input).decision == "allow"
    assert fake.calls[0][:3] == ["pr", "view", "12"]
    assert "headRefName" in " ".join(fake.calls[0])
    assert "headRepositoryOwner" in " ".join(fake.calls[0])


@pytest.mark.parametrize(
    "command",
    [
        "gh pr close 12 --delete-branch -R github.com/acme/widgets",
        "gh pr close feature-x --delete-branch -R github.com/acme/widgets",
        "gh pr close 12 --repo github.com/acme/widgets --delete-branch",
        "gh pr close 12 --repo=github.com/acme/widgets --delete-branch",
    ],
)
def test_pr_close_of_an_unmerged_head_is_refused_with_the_two_routes(
    clone: Path, command: str
) -> None:
    fake = _FakeGh(_pr("unmerged"))
    handler = DestructiveGitHandler(gh_runner_factory=fake.factory())
    hook_input = _input(command, clone)
    assert handler.matches(hook_input) is True
    result = handler.handle(hook_input)
    assert result.decision == "deny"
    assert result.rule == RuleID.GIT_PUSH_DELETE_REMOTE
    reason = result.reason or ""
    assert "unmerged" in reason
    assert "branch-reject request" in reason
    assert "human" in reason


@pytest.mark.parametrize(
    "fake",
    [
        _FakeGh(error="no pull request found"),
        _FakeGh(view={"headRefName": "merged"}),
        _FakeGh(view={"headRefName": "merged", "headRepositoryOwner": None, "baseRefName": "main"}),
        _FakeGh(view={"headRefName": "", "headRepositoryOwner": {"login": "acme"}}),
        _FakeGh(view=_pr("merged", owner="someone-else")),
        _FakeGh(view=_pr("main")),
        _FakeGh(view=_pr("a b")),
        _FakeGh(view=["not", "an", "object"]),
    ],
)
@pytest.mark.parametrize("verb", ["close", "merge"])
def test_a_head_that_cannot_be_resolved_or_placed_is_refused(
    clone: Path, verb: str, fake: _FakeGh
) -> None:
    handler = DestructiveGitHandler(gh_runner_factory=fake.factory())
    assert handler.handle(_input(f"gh pr {verb} 12 {_R}", clone)).decision == "deny"


def test_a_failed_lookup_is_refused_and_says_why(clone: Path) -> None:
    fake = _FakeGh(error="gh: not found")
    handler = DestructiveGitHandler(gh_runner_factory=fake.factory())
    result = handler.handle(_input(f"gh pr close 12 {_R}", clone))
    assert result.decision == "deny"
    assert "not found" in (result.reason or "")


@pytest.mark.parametrize(
    "command",
    [
        "gh pr close --delete-branch -R acme/widgets",
        "gh pr close 12 --delete-branch",
        "gh pr close 12 -d",
        "gh pr close -d 12",
        "gh pr close 12 --comment done --delete-branch -R acme/widgets",
        "gh pr close 12 -c done -d",
        "gh pr close https://github.com/acme/widgets/pull/12 --delete-branch -R acme/widgets",
        "gh pr close feature-x -d",
        "gh pr close 12 --repo acme/widgets -d",
        "gh pr close 12 -R acme/widgets -d",
        "gh -R acme/widgets pr close 12 -d",
        "gh pr -R acme/widgets close 12 --delete-branch",
        "gh pr close 12 --delete-branch=true -R acme/widgets",
        "GH_TOKEN=x gh pr close 12 --delete-branch -R acme/widgets",
        "GH_REPO=other/elsewhere gh pr close 12 --delete-branch -R acme/widgets",
        "env -C /tmp gh pr close 12 --delete-branch -R acme/widgets",
        "gh pr close 12 --delete-branch -R acme/widgets --hostname example.invalid",
        "gh pr merge 12 --merge -d --auto -R acme/widgets",
        "gh pr merge 12 -sd -R acme/widgets",
        "gh pr merge 12 -t subject -b body -d -R acme/widgets",
    ],
)
def test_a_pr_command_that_is_not_canonical_is_refused_without_asking_gh(
    clone: Path, command: str
) -> None:
    fake = _FakeGh(_pr("merged", oid=_tip(clone, "origin/merged")))
    handler = DestructiveGitHandler(gh_runner_factory=fake.factory())
    hook_input = _input(command, clone)
    assert handler.matches(hook_input) is True
    result = handler.handle(hook_input)
    assert result.decision == "deny"
    assert "--delete-branch -R github.com/acme/widgets" in (result.reason or "")
    assert fake.calls == []


def test_a_pr_repository_other_than_the_judged_remote_is_refused(clone: Path) -> None:
    fake = _FakeGh(_pr("merged", owner="other"))
    handler = DestructiveGitHandler(gh_runner_factory=fake.factory())
    result = handler.handle(
        _input("gh pr close 12 --delete-branch -R github.com/other/elsewhere", clone)
    )
    assert result.decision == "deny"
    assert "other/elsewhere" in (result.reason or "")
    assert fake.calls == []


def test_a_pr_host_other_than_the_judged_remote_is_refused(clone: Path) -> None:
    fake = _FakeGh(_pr("merged"))
    handler = DestructiveGitHandler(gh_runner_factory=fake.factory())
    result = handler.handle(
        _input("gh pr close 12 --delete-branch -R git.example.test/acme/widgets", clone)
    )
    assert result.decision == "deny"
    assert "git.example.test" in (result.reason or "")
    assert fake.calls == []


def test_a_remote_with_two_urls_is_refused_without_asking_gh(clone: Path) -> None:
    run_git(clone, "config", "--add", "remote.origin.url", "https://github.com/other/elsewhere.git")
    fake = _FakeGh(_pr("merged"))
    handler = DestructiveGitHandler(gh_runner_factory=fake.factory())
    result = handler.handle(_input(f"gh pr close 12 {_R}", clone))
    assert result.decision == "deny"
    assert "more than one URL" in (result.reason or "")
    assert fake.calls == []


def test_pr_repo_flag_is_passed_to_the_lookup_with_its_host(clone: Path) -> None:
    fake = _FakeGh(_pr("merged"))
    handler = DestructiveGitHandler(gh_runner_factory=fake.factory())
    assert handler.handle(_input(f"gh pr close 12 {_R}", clone)).decision == "allow"
    assert "-R" in fake.calls[0]
    assert "github.com/acme/widgets" in fake.calls[0]


@pytest.mark.parametrize(
    "command",
    [
        "gh pr merge 12 --delete-branch -R github.com/acme/widgets",
        "gh pr merge 12 --squash --delete-branch -R github.com/acme/widgets",
        "gh pr merge 12 --rebase --delete-branch -R github.com/acme/widgets",
        "gh pr merge 12 --merge --delete-branch -R github.com/acme/widgets",
        "gh pr merge 12 -t subject -b body --delete-branch -R github.com/acme/widgets",
    ],
)
def test_pr_merge_into_the_default_branch_deletes_its_own_merged_head(
    clone: Path, command: str
) -> None:
    fake = _FakeGh(_pr("unmerged", base="main", oid=_tip(clone, "unmerged")))
    handler = DestructiveGitHandler(gh_runner_factory=fake.factory())
    assert handler.handle(_input(command, clone)).decision == "allow"


@pytest.mark.parametrize("state", ["MERGED", "CLOSED", "", None, "open"])
def test_pr_merge_delete_of_a_pull_request_not_open_goes_through_the_remote_proof(
    clone: Path, state: str | None
) -> None:
    fake = _FakeGh(_pr("unmerged", base="main", oid=_tip(clone, "unmerged"), state=state))
    handler = DestructiveGitHandler(gh_runner_factory=fake.factory())
    result = handler.handle(_input(f"gh pr merge 12 {_R}", clone))
    assert result.decision == "deny"
    assert "branch-reject request" in (result.reason or "")


def test_pr_merge_delete_of_a_closed_pull_request_with_a_merged_head_is_allowed(
    clone: Path,
) -> None:
    fake = _FakeGh(_pr("merged", state="MERGED", oid=_tip(clone, "origin/merged")))
    handler = DestructiveGitHandler(gh_runner_factory=fake.factory())
    assert handler.handle(_input(f"gh pr merge 12 {_R}", clone)).decision == "allow"


def test_pr_merge_delete_is_refused_when_the_remote_tip_is_past_the_pull_request_head(
    clone: Path,
) -> None:
    head = _tip(clone, "unmerged")
    run_git(clone, "checkout", "unmerged")
    commit_content(clone, "pushed after the pull request head")
    run_git(clone, "push", "origin", "unmerged")
    run_git(clone, "checkout", "main")
    run_git(clone, "branch", "-D", "unmerged")
    fake = _FakeGh(_pr("unmerged", base="main", oid=head))
    handler = DestructiveGitHandler(gh_runner_factory=fake.factory())
    result = handler.handle(_input(f"gh pr merge 12 {_R}", clone))
    assert result.decision == "deny"
    assert "branch-reject request" in (result.reason or "")


def test_pr_merge_delete_is_refused_when_the_remote_tip_cannot_be_read_live(
    clone: Path,
) -> None:
    fake = _FakeGh(_pr("unmerged", base="main", oid=_tip(clone, "unmerged")))
    handler = DestructiveGitHandler(gh_runner_factory=fake.factory())
    module = "claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git"
    with (
        patch(f"{module}.live_remote_listing", return_value=({}, ["unreachable"])),
        patch(f"{module}.prove_remote_merged") as proof,
    ):
        result = handler.handle(_input(f"gh pr merge 12 {_R}", clone))
    assert result.decision == "deny"
    assert "live tip" in (result.reason or "")
    proof.assert_not_called()


def test_pr_merge_delete_with_a_moved_remote_tip_is_refused_without_the_proof(
    clone: Path,
) -> None:
    fake = _FakeGh(_pr("unmerged", base="main", oid=_tip(clone, "unmerged")))
    handler = DestructiveGitHandler(gh_runner_factory=fake.factory())
    run_git(clone, "checkout", "unmerged")
    commit_content(clone, "pushed after the pull request head")
    run_git(clone, "push", "origin", "unmerged")
    run_git(clone, "checkout", "main")
    module = "claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git"
    with patch(f"{module}.prove_remote_merged") as proof:
        result = handler.handle(_input(f"gh pr merge 12 {_R}", clone))
    assert result.decision == "deny"
    assert "the remote branch has moved past the pull request head" in (result.reason or "")
    assert "--match-head-commit" in (result.reason or "")
    proof.assert_not_called()


def test_the_proof_of_a_pull_request_not_open_is_given_the_remaining_remote_budget(
    clone: Path,
) -> None:
    fake = _FakeGh(_pr("unmerged", base="main", oid=_tip(clone, "unmerged"), state="MERGED"))
    handler = DestructiveGitHandler(gh_runner_factory=fake.factory())
    module = "claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git"
    with patch(f"{module}.prove_remote_merged") as proof:
        proof.return_value.problems = {}
        handler.handle(_input(f"gh pr merge 12 {_R}", clone))
    budget = proof.call_args.kwargs["remote_budget"]
    assert 0 < budget <= 15


def test_pr_merge_delete_refusal_suggests_matching_the_head_commit(clone: Path) -> None:
    fake = _FakeGh(_pr("unmerged", base="feature-x"))
    handler = DestructiveGitHandler(gh_runner_factory=fake.factory())
    result = handler.handle(_input(f"gh pr merge 12 {_R}", clone))
    assert "--match-head-commit" in (result.reason or "")


@pytest.mark.parametrize(
    "command",
    [
        "GH_REPO=other/elsewhere gh api -X DELETE repos/acme/widgets/git/refs/heads/merged",
        "GH_HOST=example.invalid gh api -X DELETE repos/acme/widgets/git/refs/heads/merged",
        "GH_REPO=other/elsewhere gh api -X DELETE repos/{owner}/{repo}/git/refs/heads/merged",
        "env GH_REPO=other/elsewhere gh api -X DELETE "
        "repos/{owner}/{repo}/git/refs/heads/merged",
    ],
)
def test_api_delete_with_a_repository_override_is_refused(clone: Path, command: str) -> None:
    result = DestructiveGitHandler().handle(_input(command, clone))
    assert result.decision == "deny"
    assert _API_CANONICAL in (result.reason or "")


def _move_remote_default(clone: Path) -> None:
    """Make the remote's live default `newmain` while the clone still caches `main`."""
    run_git(clone, "push", "origin", "main:refs/heads/newmain")
    origin = clone.parent / "origin.git"
    run_git(origin, "symbolic-ref", "HEAD", "refs/heads/newmain")


def test_pr_merge_is_judged_against_the_live_default_not_the_cached_one(clone: Path) -> None:
    _move_remote_default(clone)
    oid = _tip(clone, "unmerged")
    old = DestructiveGitHandler(
        gh_runner_factory=_FakeGh(_pr("unmerged", base="main", oid=oid)).factory()
    )
    refused = old.handle(_input(f"gh pr merge 12 {_R}", clone))
    assert refused.decision == "deny"
    assert "branch-reject request" in (refused.reason or "")
    live = DestructiveGitHandler(
        gh_runner_factory=_FakeGh(_pr("unmerged", base="newmain", oid=oid)).factory()
    )
    assert live.handle(_input(f"gh pr merge 12 {_R}", clone)).decision == "allow"


def test_pr_merge_is_refused_when_the_live_default_cannot_be_read(clone: Path) -> None:
    shutil.rmtree(clone.parent / "origin.git")
    fake = _FakeGh(_pr("unmerged", base="main", oid=_tip(clone, "unmerged")))
    handler = DestructiveGitHandler(gh_runner_factory=fake.factory())
    result = handler.handle(_input(f"gh pr merge 12 {_R}", clone))
    assert result.decision == "deny"
    assert "live" in (result.reason or "")


def test_a_local_branch_with_commits_the_head_lacks_is_refused(clone: Path) -> None:
    head = _tip(clone, "origin/unmerged")
    run_git(clone, "checkout", "unmerged")
    commit_content(clone, "local only")
    run_git(clone, "checkout", "main")
    for verb in ("merge", "close"):
        fake = _FakeGh(_pr("unmerged", base="main", oid=head))
        handler = DestructiveGitHandler(gh_runner_factory=fake.factory())
        result = handler.handle(_input(f"gh pr {verb} 12 {_R}", clone))
        assert result.decision == "deny"
        assert "local branch `unmerged`" in (result.reason or "")


def test_a_merged_remote_head_with_extra_local_commits_is_refused(clone: Path) -> None:
    head = _tip(clone, "origin/merged")
    run_git(clone, "checkout", "-b", "merged", "origin/merged")
    commit_content(clone, "local only")
    run_git(clone, "checkout", "main")
    fake = _FakeGh(_pr("merged", oid=head))
    handler = DestructiveGitHandler(gh_runner_factory=fake.factory())
    result = handler.handle(_input(f"gh pr close 12 {_R}", clone))
    assert result.decision == "deny"
    assert "holds commits the pull request's head does not" in (result.reason or "")


def test_a_local_branch_behind_the_head_is_deleted_with_it(clone: Path) -> None:
    run_git(clone, "checkout", "-b", "ahead", "unmerged")
    commit_content(clone, "pushed head")
    head = _tip(clone, "ahead")
    run_git(clone, "push", "origin", "ahead:refs/heads/unmerged")
    run_git(clone, "checkout", "main")
    fake = _FakeGh(_pr("unmerged", base="main", oid=head))
    handler = DestructiveGitHandler(gh_runner_factory=fake.factory())
    assert handler.handle(_input(f"gh pr merge 12 {_R}", clone)).decision == "allow"


@pytest.mark.parametrize("oid", ["not-a-commit", "--all", "2" * 40])
def test_a_local_branch_that_cannot_be_compared_is_refused(clone: Path, oid: str) -> None:
    fake = _FakeGh(_pr("unmerged", base="main", oid=oid))
    handler = DestructiveGitHandler(gh_runner_factory=fake.factory())
    assert handler.handle(_input(f"gh pr merge 12 {_R}", clone)).decision == "deny"


def test_the_merge_exception_says_a_squash_lands_the_content_not_by_ancestry(
    clone: Path,
) -> None:
    claude_md = DestructiveGitHandler().get_claude_md() or ""
    assert "squash or rebase merge lands the content in the base, not by ancestry" in claude_md
    rule = next(
        rule
        for rule in DestructiveGitHandler().get_rules()
        if rule.rule_id == RuleID.GIT_PUSH_DELETE_REMOTE
    )
    assert "squash or rebase merge lands the content in the base, not by ancestry" in rule.verbose


def test_pr_merge_into_another_base_is_judged_by_the_proof(clone: Path) -> None:
    fake = _FakeGh(_pr("unmerged", base="feature-x"))
    handler = DestructiveGitHandler(gh_runner_factory=fake.factory())
    result = handler.handle(_input(f"gh pr merge 12 {_R}", clone))
    assert result.decision == "deny"
    assert "branch-reject request" in (result.reason or "")


def test_pr_merge_into_an_integration_line_deletes_its_own_head(clone: Path) -> None:
    fake = _FakeGh(_pr("unmerged", base="release/1.0", oid=_tip(clone, "unmerged")))
    handler = DestructiveGitHandler(gh_runner_factory=fake.factory())
    handler._branches = BranchesConfig(integration_lines=["release/*"])
    assert handler.handle(_input(f"gh pr merge 12 {_R}", clone)).decision == "allow"


@pytest.mark.parametrize("head", ["main", "release/1.0"])
def test_pr_merge_never_deletes_the_default_or_a_protected_head(clone: Path, head: str) -> None:
    fake = _FakeGh(_pr(head, base="main"))
    handler = DestructiveGitHandler(gh_runner_factory=fake.factory())
    handler._branches = BranchesConfig(protected_names=["release/1.0"])
    assert handler.handle(_input(f"gh pr merge 12 {_R}", clone)).decision == "deny"


def test_pr_merge_never_deletes_a_ledgered_head_even_when_it_lands_on_the_default(
    clone: Path,
) -> None:
    add_active_wip(clone, "unmerged", "seat", "keep it")
    fake = _FakeGh(_pr("unmerged", base="main", oid=_tip(clone, "unmerged")))
    handler = DestructiveGitHandler(gh_runner_factory=fake.factory())
    result = handler.handle(_input(f"gh pr merge 12 {_R}", clone))
    assert result.decision == "deny"
    assert "active wip" in (result.reason or "")


def test_a_pr_command_without_the_delete_flag_never_asks_gh(clone: Path) -> None:
    fake = _FakeGh(_pr("unmerged"))
    handler = DestructiveGitHandler(gh_runner_factory=fake.factory())
    assert handler.matches(_input("gh pr close 12", clone)) is False
    assert fake.calls == []


def test_the_refusal_is_neutral_about_other_routes(clone: Path) -> None:
    handler = DestructiveGitHandler()
    result = handler.handle(_input(_API_SPELLINGS[0].format(b="unmerged"), clone))
    reason = (result.reason or "").lower()
    for word in ("bypass", "workaround", "instead use", "trick"):
        assert word not in reason
