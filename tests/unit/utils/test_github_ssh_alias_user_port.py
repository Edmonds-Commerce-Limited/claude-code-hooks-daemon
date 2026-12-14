"""`ssh -G` is asked with the user and port the URL carries, as git's ssh would be."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.support.git_fixtures import run_git

from claude_code_hooks_daemon.core.branch_reject_remote import repository_slug
from claude_code_hooks_daemon.core.gh_delete_routes import (
    GhDeleteNotCanonical,
    check_canonical_origin,
    gh_delete_routes,
    remote_for_repository,
)
from claude_code_hooks_daemon.utils.github_ssh_alias import (
    RefusedHost,
    resolve_ssh_host_for_proof,
)

_CONFIG_NAME = "ssh_match_config"
_CONFIG = "Match user git host github.com\n  HostName other.example.test\n"
_COMMAND = "gh pr merge 5 --delete-branch -R github.com/Acme/Widgets"


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GIT_SSH_COMMAND", raising=False)
    monkeypatch.delenv("GIT_SSH", raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    run_git(tmp_path, "init", "--initial-branch=main")
    (tmp_path / _CONFIG_NAME).write_text(_CONFIG, encoding="utf-8")
    return tmp_path


def _host(repo: Path, user: str | None = None, port: str | None = None) -> str:
    proof = resolve_ssh_host_for_proof(
        "github.com",
        directory=repo,
        ssh_config_file=repo / _CONFIG_NAME,
        user=user,
        port=port,
    )
    return f"refused: {proof.reason}" if isinstance(proof, RefusedHost) else proof.host


def test_a_match_user_block_applies_to_the_user_the_url_names(repo: Path) -> None:
    assert _host(repo, user="git") == "other.example.test"


def test_without_that_user_the_block_does_not_apply(repo: Path) -> None:
    assert _host(repo) == "github.com"
    assert _host(repo, user="someone") == "github.com"


def test_a_port_is_passed_through(repo: Path) -> None:
    assert _host(repo, user="git", port="22") == "other.example.test"


@pytest.mark.parametrize(("user", "port"), [("-oProxyCommand=x", None), ("git", "22; x")])
def test_an_option_like_user_or_a_non_numeric_port_is_refused(
    repo: Path, user: str, port: str | None
) -> None:
    assert _host(repo, user=user, port=port).startswith("refused: ")


@pytest.mark.parametrize(
    "url",
    ["git@github.com:Acme/Widgets.git", "ssh://git@github.com/Acme/Widgets.git"],
)
def test_the_branch_reject_slug_uses_the_urls_user(repo: Path, url: str) -> None:
    slug = repository_slug(url, repo, ssh_config_file=repo / _CONFIG_NAME)
    assert slug == "other.example.test/Acme/Widgets"


def test_a_gh_route_is_refused_when_the_users_match_block_changes_the_host(
    repo: Path,
) -> None:
    run_git(repo, "remote", "add", "origin", "git@github.com:Acme/Widgets.git")
    (route,) = gh_delete_routes(_COMMAND)
    with pytest.raises(GhDeleteNotCanonical, match="other.example.test"):
        check_canonical_origin(
            route,
            remote_for_repository(repo, None, "origin"),
            ssh_config_file=repo / _CONFIG_NAME,
        )
