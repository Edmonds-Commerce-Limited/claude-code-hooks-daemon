"""A gh command that could delete a branch is exempt only in its canonical form."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import (
    GhDeleteNotCanonical,
    GhDeleteUnreadable,
    check_canonical_origin,
    gh_delete_routes,
    names_a_gh_delete,
    remote_for_repository,
)
from tests.support.git_fixtures import run_git

_PR = "gh pr {verb} 5 --delete-branch -R github.com/Acme/Widgets"
_API = "gh api --hostname github.com -X DELETE repos/Acme/Widgets/git/refs/heads/topic"


_SSH_CONFIG_NAME = "ssh_test_config"
_SSH_CONFIG = (
    "Host github.com-work\n  HostName github.com\n"
    "Host github.com-evil\n  HostName evil.example.test\n"
)


@pytest.fixture(autouse=True)
def _hermetic_ssh_and_git(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the user's own ssh overrides and global git config out of the judgement."""
    monkeypatch.delenv("GIT_SSH_COMMAND", raising=False)
    monkeypatch.delenv("GIT_SSH", raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    run_git(tmp_path, "init", "--initial-branch=main")
    run_git(tmp_path, "remote", "add", "origin", "git@github.com:Acme/Widgets.git")
    run_git(tmp_path, "remote", "add", "alias", "git@github.com-work:Acme/Widgets.git")
    run_git(tmp_path, "remote", "add", "evil", "git@github.com-evil:Acme/Widgets.git")
    run_git(tmp_path, "remote", "add", "ghes", "https://git.example.test/Acme/Widgets")
    (tmp_path / _SSH_CONFIG_NAME).write_text(_SSH_CONFIG, encoding="utf-8")
    return tmp_path


def _judge(repo: Path, command: str, default: str = "origin") -> None:
    (route,) = gh_delete_routes(command)
    check_canonical_origin(
        route,
        remote_for_repository(repo, None, default),
        ssh_config_file=repo / _SSH_CONFIG_NAME,
    )


@pytest.mark.parametrize(
    ("command", "kind", "repository"),
    [
        (_PR.format(verb="merge"), "pr-merge", "Acme/Widgets"),
        (_PR.format(verb="close"), "pr-close", "Acme/Widgets"),
        (
            "gh pr merge topic --delete-branch -R github.com/Acme/Widgets",
            "pr-merge",
            "Acme/Widgets",
        ),
        (
            "gh pr merge 5 -R github.com/Acme/Widgets --delete-branch --squash",
            "pr-merge",
            "Acme/Widgets",
        ),
        (
            "gh pr merge 5 --repo github.com/Acme/Widgets --delete-branch --rebase",
            "pr-merge",
            "Acme/Widgets",
        ),
        (
            "gh pr merge 5 --repo=github.com/Acme/Widgets --delete-branch --merge",
            "pr-merge",
            "Acme/Widgets",
        ),
        (
            "gh pr merge 5 --delete-branch -R github.com/Acme/Widgets --match-head-commit abc1234",
            "pr-merge",
            "Acme/Widgets",
        ),
        (
            "gh pr merge 5 --delete-branch -R github.com/Acme/Widgets -b 'body text' "
            "-t 'a subject'",
            "pr-merge",
            "Acme/Widgets",
        ),
        (_API, "api", "Acme/Widgets"),
        (
            "gh api --hostname github.com -X DELETE repos/Acme/Widgets/git/refs/heads/feat/x",
            "api",
            "Acme/Widgets",
        ),
    ],
)
def test_a_canonical_shape_is_read_as_a_route(command: str, kind: str, repository: str) -> None:
    (route,) = gh_delete_routes(command)
    assert route.kind == kind
    assert route.repository == repository
    assert route.host == "github.com"


@pytest.mark.parametrize(
    "command",
    [
        # options before the verb
        "gh -R github.com/Acme/Widgets pr close 5 -d",
        "gh pr -R github.com/Acme/Widgets close 5 -d",
        "gh pr --delete-branch=true close 5",
        "gh -R github.com/Acme/Widgets pr close 5 --delete-branch",
        # a wrapper that changes directory, or any wrapper
        "env -C /x gh pr merge 5 -d -R github.com/Acme/Widgets",
        "env --chdir=/x gh pr merge 5 -d -R github.com/Acme/Widgets",
        "sudo -D /x gh pr merge 5 --delete-branch -R github.com/Acme/Widgets",
        "sudo gh pr merge 5 --delete-branch -R github.com/Acme/Widgets",
        "xargs gh pr merge --delete-branch -R github.com/Acme/Widgets",
        # the repository is not named, or is named another way (no host)
        "gh pr close 5 --delete-branch",
        "gh pr close 5 -d",
        "gh pr close 5 -d -R github.com/Acme/Widgets",
        "gh pr close 5 --delete-branch -R Acme/Widgets",
        "gh pr close 5 --delete-branch --repo=Acme/Widgets",
        "gh pr close 5 --delete-branch -R {owner}/{repo}",
        "gh pr close 5 --delete-branch --repo=$R",
        "gh pr close 5 --delete-branch=false -R github.com/Acme/Widgets",
        "gh pr close 5 --delete-branch --delete-branch=true -R github.com/Acme/Widgets",
        # a URL selector, a host option
        "gh pr close https://github.com/Acme/Widgets/pull/5 --delete-branch -R github.com/Acme/Widgets",
        "gh pr close 5 --delete-branch -R github.com/Acme/Widgets --hostname git.example.test",
        # environment assignments anywhere
        "GH_REPO=Acme/Widgets gh pr close 5 --delete-branch -R github.com/Acme/Widgets",
        "GH_HOST=git.example.test gh pr close 5 --delete-branch -R github.com/Acme/Widgets",
        "FOO=1 gh pr close 5 --delete-branch -R github.com/Acme/Widgets",
        "export GH_REPO=a/b; gh pr close 5 --delete-branch -R github.com/Acme/Widgets",
        "export GH_HOST=git.example.test && gh pr close 5 -d",
        "GH_REPO+=x; gh pr close 5 -d",
        "set -a; GH_HOST=git.example.test; gh pr close 5 -d",
        "sh -c 'export GH_REPO=a/b; gh pr close 5 -d'",
        # context
        "source f && gh pr close 5 --delete-branch -R github.com/Acme/Widgets",
        ". f && gh pr close 5 --delete-branch -R github.com/Acme/Widgets",
        'eval "gh pr close 5 --delete-branch -R github.com/Acme/Widgets"',
        "cd /x && gh pr close 5 --delete-branch -R github.com/Acme/Widgets",
        "(cd /x && gh pr close 5 --delete-branch -R github.com/Acme/Widgets)",
        "(gh pr close 5 --delete-branch -R github.com/Acme/Widgets)",
        "{ gh pr close 5 --delete-branch -R github.com/Acme/Widgets; }",
        "gh pr close 5 --delete-branch -R github.com/Acme/Widgets && cd /x",
        "gh pr close $(echo 5) --delete-branch -R github.com/Acme/Widgets",
        # extra options
        "gh pr close 5 --delete-branch -R github.com/Acme/Widgets -c why",
        "gh pr merge 5 --delete-branch -R github.com/Acme/Widgets --auto",
        "gh pr merge 5 --delete-branch -R github.com/Acme/Widgets --squash --rebase",
        "gh pr merge 5 6 --delete-branch -R github.com/Acme/Widgets",
        "gh pr merge --delete-branch -R github.com/Acme/Widgets",
        "gh pr merge 5 --delete-branch -R github.com/Acme/Widgets --match-head-commit nothex",
        "gh pr merge 5 -sd -R github.com/Acme/Widgets",
        "gh pr merge 3 -bdone -R github.com/Acme/Widgets",
        "gh pr close 5 --delete-branch -R",
    ],
)
def test_a_pr_command_that_could_delete_a_branch_is_refused_unless_canonical(
    command: str,
) -> None:
    with pytest.raises(GhDeleteNotCanonical) as refusal:
        gh_delete_routes(command)
    assert "gh pr " in str(refusal.value)
    assert "--delete-branch -R <host>/<owner>/<name>" in str(refusal.value)
    assert names_a_gh_delete(command) is True


@pytest.mark.parametrize(
    "command",
    [
        "gh api --method DELETE repos/Acme/Widgets/git/refs/heads/t",
        "gh api --method=DELETE repos/Acme/Widgets/git/refs/heads/t",
        "gh api -XDELETE repos/Acme/Widgets/git/refs/heads/t",
        "gh api -X=DELETE repos/Acme/Widgets/git/refs/heads/t",
        "gh api -iX DELETE repos/Acme/Widgets/git/refs/heads/t",
        "gh api -X delete repos/Acme/Widgets/git/refs/heads/t",
        "gh api repos/Acme/Widgets/git/refs/heads/t -X DELETE",
        "gh api -X DELETE /repos/Acme/Widgets/git/refs/heads/t",
        "gh api -X DELETE https://api.github.com/repos/Acme/Widgets/git/refs/heads/t",
        "gh api -X DELETE repos/Acme/Widgets/git/refs/heads/t",
        "gh api --hostname=github.com -X DELETE repos/Acme/Widgets/git/refs/heads/t",
        "gh api -X DELETE --hostname github.com repos/Acme/Widgets/git/refs/heads/t",
        "gh api --hostname github.com -X DELETE repos/Acme/Widgets/git/refs/heads/t --silent",
        "gh api --hostname github.com -X DELETE repos/Acme/Widgets/git/refs/heads/t%2Fu",
        "gh api --hostname github.com -X DELETE repos/{owner}/{repo}/git/refs/heads/t",
        "gh api --hostname github.com -X DELETE repos/Acme/Widgets/git/refs/tags/v1",
        "gh api --hostname github.com -X DELETE repos/Acme/Widgets/git/refs/heads/$B",
        "gh api --hostname github.com -X DELETE repos/Acme/Widgets/git/refs",
        "gh api repos/Acme/Widgets/git/refs/heads/t -f sha=1 -f force=true",
        "gh -R Acme/Widgets api -X DELETE repos/Acme/Widgets/git/refs/heads/t",
        "GH_REPO=Other/x gh api -X DELETE repos/Acme/Widgets/git/refs/heads/t",
        "GH_HOST=git.example.test gh api -X DELETE repos/Acme/Widgets/git/refs/heads/t",
        "env GH_REPO=Other/x gh api -X DELETE repos/Acme/Widgets/git/refs/heads/t",
        "source f && gh api -X DELETE repos/Acme/Widgets/git/refs/heads/t",
        "cd /x && gh api -X DELETE repos/Acme/Widgets/git/refs/heads/t",
        "cd - && gh api -X DELETE repos/Acme/Widgets/git/refs/heads/t",
        "sh -c 'gh api -X DELETE repos/{owner}/b/git/refs/heads/t'",
        "gh api --hostname github.com -X DELETE repos/Acme/Widgets/git/refs/heads/a "
        "repos/Acme/Widgets/git/refs/heads/b",
    ],
)
def test_an_api_command_that_could_delete_a_ref_is_refused_unless_canonical(
    command: str,
) -> None:
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes(command)
    assert names_a_gh_delete(command) is True


def test_a_refusal_prints_the_canonical_command_for_the_judged_remote() -> None:
    with pytest.raises(GhDeleteNotCanonical) as refusal:
        gh_delete_routes("gh pr close 5 -d")
    assert "`-d`" in refusal.value.reason
    assert refusal.value.message("Acme/Widgets", "github.com").endswith(
        "`gh pr close <number|branch> --delete-branch -R github.com/Acme/Widgets`"
    )
    with pytest.raises(GhDeleteNotCanonical) as api_refusal:
        gh_delete_routes("gh api --method DELETE repos/a/b/git/refs/heads/t")
    assert api_refusal.value.message("Acme/Widgets", "github.com").endswith(
        "`gh api --hostname github.com -X DELETE repos/Acme/Widgets/git/refs/heads/<branch>`"
    )


def test_a_refusal_that_cannot_tell_the_route_prints_both_canonical_commands() -> None:
    with pytest.raises(GhDeleteNotCanonical) as refusal:
        gh_delete_routes("echo gh repo delete Acme/Widgets")
    text = refusal.value.message("Acme/Widgets", "github.com")
    assert "`gh pr close|merge <number|branch> --delete-branch -R github.com/Acme/Widgets`" in text
    assert text.endswith(
        "`gh api --hostname github.com -X DELETE repos/Acme/Widgets/git/refs/heads/<branch>`"
    )


def test_a_refusal_names_what_made_the_command_non_canonical() -> None:
    reasons = {
        "env -C /x gh pr merge 5 --delete-branch -R github.com/a/b": "the command it runs is `env`",
        "FOO=1 gh pr merge 5 --delete-branch -R github.com/a/b": "assigns an environment variable "
        "(`FOO`)",
        "cd /x && gh pr merge 5 --delete-branch -R github.com/a/b": "operator `&&`",
        "export GH_REPO=a/b; gh pr merge 5 --delete-branch -R github.com/a/b": "operator `;`",
        "true && (gh pr merge 5 --delete-branch -R github.com/a/b)": "operator",
        "gh pr merge 5 --delete-branch": "`-R <host>/<owner>/<name>`",
    }
    for command, expected in reasons.items():
        with pytest.raises(GhDeleteNotCanonical) as refusal:
            gh_delete_routes(command)
        assert expected in refusal.value.reason


@pytest.mark.parametrize(
    "command",
    [
        "gh pr create -d",
        "gh pr create --draft --title close",
        "gh pr create -d --title 'merge it'",
        "gh pr view 5 --json state",
        "gh pr view 5",
        "gh pr list",
        "gh pr close 5",
        "gh pr merge 5 --squash",
        "gh pr merge 5 --squash -R github.com/o/r",
        "gh api repos/Acme/Widgets/pulls",
        "gh api -X GET repos/Acme/Widgets",
        "gh issue close 5",
        "git push origin topic",
        "git status",
        "ls -d /tmp",
    ],
)
def test_a_command_that_could_not_delete_a_ref_is_not_triggered(command: str) -> None:
    assert gh_delete_routes(command) == []
    assert names_a_gh_delete(command) is False


@pytest.mark.parametrize(
    "command",
    [
        # the gh word is the head of nothing the position reading follows
        "echo gh pr close 5 -d",
        "if true; then gh pr close 5 --delete-branch -R github.com/Acme/Widgets; fi",
        "for n in 5 6; do gh pr close $n -d; done",
        "while true; do gh pr close 5 -d; done",
        "! gh pr close 5 -d",
        "coproc gh pr close 5 -d",
        "flock /tmp/x gh pr close 5 -d",
        "uv run gh pr close 5 -d",
        "parallel gh pr close {} -d ::: 5 6",
        "find . -maxdepth 0 -exec gh pr close 5 -d ;",
        "script -qc 'gh pr close 5 -d' /dev/null",
        "bash <<< 'gh pr close 5 -d'",
        "bash <<EOF\ngh pr close 5 -d\nEOF",
        "cat <(gh pr close 5 -d)",
        "echo 5 | xargs gh pr close -d",
        "echo '--delete-branch' | xargs gh pr close 5",
        "/usr/bin/gh pr close 5 -d",
        # other routes that change or remove a branch
        "gh api repos/Acme/Widgets/branches/topic/rename -X POST -f new_name=other",
        "gh api --method POST repos/Acme/Widgets/branches/topic/rename",
        "gh repo delete Acme/Widgets --yes",
        "gh repo sync Acme/Widgets",
        "gh alias set drop 'pr close -d'",
        "gh api --input body.json repos/Acme/Widgets/git/refs",
        "gh api -X PATCH repos/Acme/Widgets/git/refs/heads/t",
        "gh api graphql -f query='mutation { deleteRef(input: {refId: \"a\"}) { __typename } }'",
        "gh api $ENDPOINT",
    ],
)
def test_a_gh_command_that_is_not_one_simple_canonical_command_is_refused(command: str) -> None:
    """The whole command is judged. `echo gh pr close 5 -d` is an accepted over-refusal."""
    with pytest.raises(GhDeleteUnreadable):
        gh_delete_routes(command)
    assert names_a_gh_delete(command) is True


@pytest.mark.parametrize(
    "command",
    [
        "gh pr close 5 --de''lete-branch -R github.com/Acme/Widgets",
        "gh pr close 5 --delete\\-branch -R github.com/Acme/Widgets",
    ],
)
def test_a_split_spelling_is_read_as_the_word_it_spells(command: str) -> None:
    (route,) = gh_delete_routes(command)
    assert route.kind == "pr-close"


@pytest.mark.parametrize(
    "command",
    [
        "gh pr close 5 --de''lete-branch -R Acme/Widgets",
        "gh pr close 5 --delete\\-branch -R Acme/Widgets -c x",
        "echo gh pr close 5 --de''lete-branch",
    ],
)
def test_a_split_spelling_still_triggers_the_judgement(command: str) -> None:
    with pytest.raises(GhDeleteNotCanonical):
        gh_delete_routes(command)


def test_a_canonical_pr_command_beside_other_commands_is_refused() -> None:
    with pytest.raises(GhDeleteNotCanonical, match="not exactly one simple"):
        gh_delete_routes(f"git fetch origin && {_PR.format(verb='close')}; echo done")


def test_every_ref_deleting_step_of_a_command_must_be_canonical() -> None:
    with pytest.raises(GhDeleteNotCanonical):
        gh_delete_routes(f"{_API} && gh pr close 5 -d")


def test_a_canonical_route_on_the_judged_remote_is_accepted(repo: Path) -> None:
    _judge(repo, _PR.format(verb="close"))
    _judge(repo, _API)
    _judge(repo, _API, default="alias")


def test_an_ssh_alias_whose_hostname_is_elsewhere_is_refused(repo: Path) -> None:
    with pytest.raises(GhDeleteNotCanonical, match=r"evil\.example\.test"):
        _judge(repo, _API, default="evil")


def test_an_ssh_alias_whose_hostname_is_github_is_accepted(repo: Path) -> None:
    _judge(repo, _PR.format(verb="close"), default="alias")


def test_a_core_ssh_command_wrapper_is_not_judgeable(repo: Path) -> None:
    run_git(repo, "config", "core.sshCommand", "/opt/bin/wrapper -o ProxyCommand=none")
    with pytest.raises(GhDeleteNotCanonical, match=r"unknown.*core\.sshCommand runs"):
        _judge(repo, _API)


@pytest.mark.parametrize("variable", ["GIT_SSH_COMMAND", "GIT_SSH"])
def test_an_ssh_wrapper_in_the_environment_is_not_judgeable(
    repo: Path, monkeypatch: pytest.MonkeyPatch, variable: str
) -> None:
    monkeypatch.setenv(variable, "/opt/bin/wrapper")
    with pytest.raises(GhDeleteNotCanonical, match="unknown"):
        _judge(repo, _API, default="alias")


def test_a_missing_ssh_is_not_judgeable(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real_run = subprocess.run

    def missing(argv: list[str], *args: Any, **kwargs: Any) -> Any:
        if argv[0] == "ssh":
            raise FileNotFoundError("ssh")
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", missing)
    with pytest.raises(GhDeleteNotCanonical, match=r"unknown.*ssh could not be run"):
        _judge(repo, _API)


def test_a_timed_out_ssh_is_refused_with_its_reason(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_run = subprocess.run

    def hung(argv: list[str], *args: Any, **kwargs: Any) -> Any:
        if argv[0] == "ssh":
            raise subprocess.TimeoutExpired(argv, 5)
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", hung)
    with pytest.raises(GhDeleteNotCanonical, match=r"unknown.*timed out"):
        _judge(repo, _API)


def test_an_unparseable_ssh_answer_is_refused_with_its_reason(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_run = subprocess.run

    def garbled(argv: list[str], *args: Any, **kwargs: Any) -> Any:
        if argv[0] == "ssh":
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", garbled)
    with pytest.raises(GhDeleteNotCanonical, match=r"unknown.*no readable hostname"):
        _judge(repo, _API)


def test_a_file_url_is_never_a_remote_for_the_proof(repo: Path) -> None:
    run_git(repo, "remote", "add", "local", "file://github.com/Acme/Widgets")
    with pytest.raises(GhDeleteUnreadable, match="not configured with a hosted repository URL"):
        remote_for_repository(repo, None, "local")


def test_a_canonical_route_names_the_judged_remotes_host(repo: Path) -> None:
    _judge(repo, "gh pr close 5 --delete-branch -R Git.Example.Test/Acme/Widgets", default="ghes")
    _judge(
        repo,
        "gh api --hostname git.example.test -X DELETE repos/Acme/Widgets/git/refs/heads/t",
        default="ghes",
    )


def test_a_canonical_route_naming_another_repository_is_refused(repo: Path) -> None:
    with pytest.raises(GhDeleteNotCanonical, match=r"Other/Widgets.*not `Acme/Widgets`"):
        _judge(repo, "gh pr close 5 --delete-branch -R github.com/Other/Widgets")


@pytest.mark.parametrize(
    "command",
    [
        _PR.format(verb="close"),
        _API,
    ],
)
def test_a_canonical_route_naming_another_host_is_refused(repo: Path, command: str) -> None:
    with pytest.raises(GhDeleteNotCanonical, match=r"names host `github.com`.*git.example.test"):
        _judge(repo, command, default="ghes")


def test_a_canonical_route_is_refused_when_the_judged_host_differs_in_the_command(
    repo: Path,
) -> None:
    with pytest.raises(GhDeleteNotCanonical, match="git.example.test"):
        _judge(repo, "gh pr close 5 --delete-branch -R git.example.test/Acme/Widgets")


def test_a_remote_with_two_urls_is_refused(repo: Path) -> None:
    run_git(repo, "config", "--add", "remote.origin.url", "https://github.com/Other/Widgets")
    with pytest.raises(GhDeleteUnreadable, match="more than one URL"):
        remote_for_repository(repo, None, "origin")
    with pytest.raises(GhDeleteUnreadable, match="more than one URL"):
        remote_for_repository(repo, "Other/Widgets", "origin")


def test_a_remote_with_a_different_push_url_is_refused(repo: Path) -> None:
    run_git(repo, "config", "remote.origin.pushurl", "https://github.com/Other/Widgets")
    with pytest.raises(GhDeleteUnreadable, match="push URL"):
        remote_for_repository(repo, None, "origin")


def test_a_remote_whose_push_url_equals_its_url_is_usable(repo: Path) -> None:
    run_git(repo, "config", "remote.origin.pushurl", "git@github.com:Acme/Widgets.git")
    assert remote_for_repository(repo, None, "origin").owner == "Acme"


@pytest.fixture
def plain(tmp_path: Path) -> Path:
    run_git(tmp_path, "init", "--initial-branch=main")
    run_git(tmp_path, "remote", "add", "origin", "https://github.com/acme/app")
    return tmp_path


@pytest.mark.parametrize("key", ["insteadOf", "pushInsteadOf"])
@pytest.mark.parametrize("named", ["acme/app", "other/fork"])
def test_a_url_rewrite_to_another_repository_refuses_either_name(
    plain: Path, key: str, named: str
) -> None:
    run_git(
        plain, "config", f"url.https://github.com/other/fork.{key}", "https://github.com/acme/app"
    )
    command = f"gh pr close 5 --delete-branch -R github.com/{named}"
    with pytest.raises(GhDeleteUnreadable):
        _judge(plain, command)
    with pytest.raises(GhDeleteUnreadable):
        remote_for_repository(plain, named, "origin")


def test_a_rewrite_that_keeps_the_repository_is_usable(tmp_path: Path) -> None:
    run_git(tmp_path, "init", "--initial-branch=main")
    run_git(tmp_path, "remote", "add", "origin", "git@github.com:acme/app.git")
    run_git(tmp_path, "config", "url.https://github.com/.insteadOf", "git@github.com:")
    (tmp_path / _SSH_CONFIG_NAME).write_text(_SSH_CONFIG, encoding="utf-8")
    target = remote_for_repository(tmp_path, None, "origin")
    assert (target.owner, target.name) == ("acme", "app")
    _judge(tmp_path, "gh pr close 5 --delete-branch -R github.com/acme/app")


def test_a_rewrite_to_another_host_is_refused(plain: Path) -> None:
    run_git(plain, "config", "url.https://git.example.test/.insteadOf", "https://github.com/")
    with pytest.raises(GhDeleteUnreadable, match="rewrite"):
        remote_for_repository(plain, None, "origin")


def test_an_ambiguous_remote_does_not_hide_the_others(repo: Path) -> None:
    run_git(repo, "config", "--add", "remote.origin.url", "https://github.com/Other/Widgets")
    assert remote_for_repository(repo, None, "ghes").remote == "ghes"
