"""The no-value route for an unmerged REMOTE branch (N763).

Every fixture is a throwaway clone of a local bare ``origin`` under ``tmp_path``, and
``gh`` is a fake runner returning canned JSON, so nothing here reaches a real remote.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_reject_remote as remote_route
from claude_code_hooks_daemon.core.active_wip import add_active_wip
from claude_code_hooks_daemon.core.branch_reject import (
    DECISION_CONCEDE,
    DispatchRecord,
    LedgerLine,
    LedgerRefusal,
    RejectError,
    RejectRefusedError,
    RejectRequest,
    RejectRoute,
    RejectStore,
    RemovalApproval,
    Verdict,
    compute_inventory,
    new_id,
    read_ledger,
    read_ledger_entries,
    record_removal,
    unresolved_attempts,
)
from claude_code_hooks_daemon.utils.github_issue_validity import GhError
from tests.support.git_fixtures import run_git
from tests.unit.core.test_branch_reject import HOUR, NOW, REASONS, _items, _reviewer
from tests.unit.core.test_branch_reject import _git as _git_out

REMOTE = "origin"
PR = 17
GH_URL = "https://github.com/acme/widgets.git"
SLUG = "github.com/acme/widgets"


def _git(repo: Path, *args: str) -> str:
    """Stdout of git in ``repo``; raises on failure."""
    return _git_out(repo, *args)


@pytest.fixture
def origin_and_clone(tmp_path: Path) -> tuple[Path, Path]:
    """``origin`` holds ``main`` and ``novel`` (one unique file); the clone has no local ``novel``."""
    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    run_git(tmp_path, "init", "--bare", "--initial-branch=main", str(origin))
    run_git(tmp_path, "init", "--initial-branch=main", str(work))
    run_git(work, "config", "user.email", "t@example.invalid")
    run_git(work, "config", "user.name", "Tester")
    run_git(work, "config", "commit.gpgsign", "false")
    # The remote's CONFIGURED url names a GitHub repository (what gh is pointed at);
    # insteadOf sends every git transfer to the local bare repository instead.
    run_git(work, "remote", "add", REMOTE, GH_URL)
    run_git(work, "config", f"url.{origin}.insteadOf", GH_URL)
    (work / "README.md").write_text("base\n", encoding="utf-8")
    run_git(work, "add", "README.md")
    run_git(work, "commit", "-m", "base")
    run_git(work, "push", "-u", REMOTE, "main")
    run_git(work, "remote", "set-head", REMOTE, "main")
    run_git(work, "checkout", "-q", "-b", "novel", "main")
    (work / "src").mkdir()
    (work / "src" / "novel.py").write_text("x = 1\n", encoding="utf-8")
    run_git(work, "add", "src/novel.py")
    run_git(work, "commit", "-m", "novel work")
    run_git(work, "push", "-u", REMOTE, "novel")
    run_git(work, "checkout", "-q", "main")
    run_git(work, "branch", "-D", "novel")
    run_git(work, "fetch", REMOTE)
    return origin, work


@pytest.fixture
def work(origin_and_clone: tuple[Path, Path]) -> Path:
    return origin_and_clone[1]


@pytest.fixture
def branches() -> BranchesConfig:
    return BranchesConfig(default="main")


@pytest.fixture
def route(work: Path, branches: BranchesConfig) -> RejectRoute:
    return RejectRoute(
        store=RejectStore(work / branches.reject.state_dir),
        ledger_path=work / branches.reject.ledger_path,
        config=branches.reject,
        now=NOW,
        default_ref="main",
    )


def _tip(work: Path, name: str = "novel") -> str:
    return _git(work, "rev-parse", f"refs/remotes/{REMOTE}/{name}").strip()


def _heads(work: Path) -> str:
    return _git(work, "ls-remote", "--heads", REMOTE)


def _pr(
    state: str = "CLOSED", *, oid: str, name: str = "novel", **extra: object
) -> dict[str, object]:
    return {
        "number": PR,
        "state": state,
        "headRefName": name,
        "headRefOid": oid,
        "isCrossRepository": False,
        **extra,
    }


def review_threads(
    *resolved: bool, total: int | None = None, more: bool = False
) -> dict[str, object]:
    """A ``gh api graphql`` answer listing one review thread per ``resolved`` flag."""
    nodes = [{"isResolved": flag} for flag in resolved]
    threads = {
        "totalCount": len(nodes) if total is None else total,
        "pageInfo": {"hasNextPage": more},
        "nodes": nodes,
    }
    return {"data": {"repository": {"pullRequest": {"reviewThreads": threads}}}}


class FakeGh:
    """Answers ``gh pr list --head`` with ``payload`` and ``--base`` with ``based``.

    A ``gh api graphql`` review-thread query (Plan 00637) is answered from
    ``threads`` by the queried PR number, and with no threads when the number is
    absent. Each answer is JSON-encoded unless already a str, and raised when an
    exception.
    """

    def __init__(
        self,
        payload: object,
        based: object = (),
        threads: Mapping[int, object] | None = None,
    ) -> None:
        self.payload = payload
        self.based: object = list(based) if isinstance(based, tuple) else based
        self.threads: dict[int, object] = dict(threads or {})
        self.calls: list[list[str]] = []

    def __call__(self, args: Sequence[str]) -> str:
        self.calls.append(list(args))
        if list(args[:2]) == ["api", "graphql"]:
            number = int(args[args.index("-F") + 1].removeprefix("number="))
            answer = self.threads.get(number, review_threads())
        else:
            answer = self.based if "--base" in args else self.payload
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, str) else json.dumps(answer)


def _closed(work: Path) -> FakeGh:
    return FakeGh([_pr(oid=_tip(work))])


def _issue(
    work: Path, branches: BranchesConfig, route: RejectRoute, gh: FakeGh, *, at: float = NOW - HOUR
) -> Verdict:
    """Request a remote review, bind its dispatch and record a no-value verdict."""
    _subject, issued = remote_route.issue_remote_requests(
        work, branches, "main", "novel", route, gh, reasons=REASONS
    )
    (item,) = issued
    request = item.request
    reviewer = _reviewer()
    route.store.write_dispatch(
        DispatchRecord(
            nonce=request.nonce,
            session_id=reviewer.session_id,
            tool_use_id="toolu_x",
            agent_id=reviewer.agent_id,
        )
    )
    verdict = Verdict(
        verdict_id=request.nonce,
        nonce=request.nonce,
        branch=request.branch,
        tip=request.tip,
        default_sha=request.default_sha,
        inventory=request.inventory,
        items=_items(request.inventory, DECISION_CONCEDE),
        overall=DECISION_CONCEDE,
        issued_at=at,
        reviewer=reviewer,
        remote=request.remote,
    )
    route.store.write_verdict(verdict)
    return verdict


class TestBranchPrs:
    def test_the_query_names_the_repository_the_head_and_every_state(self) -> None:
        gh = FakeGh([_pr(oid="a" * 40)])
        remote_route.branch_prs(gh, SLUG, "novel")
        (call,) = gh.calls
        assert call[:2] == ["pr", "list"]
        assert call[call.index("-R") + 1] == SLUG
        assert call[call.index("--head") + 1] == "novel"
        assert call[call.index("--state") + 1] == "all"

    @pytest.mark.parametrize(
        "payload",
        [
            {"not": "a list"},
            "not json",
            [["not", "an object"]],
            [_pr(oid="a" * 40, number="17")],
            GhError("gh: not logged in"),
        ],
    )
    def test_an_unreadable_answer_is_refused(self, payload: object) -> None:
        with pytest.raises(RejectRefusedError, match="could not be read"):
            remote_route.branch_prs(FakeGh(payload), SLUG, "novel")

    def test_a_full_page_is_unreadable(self) -> None:
        page = [_pr(oid="a" * 40, number=n) for n in range(remote_route.PR_PAGE_LIMIT)]
        with pytest.raises(RejectRefusedError, match="could not be read"):
            remote_route.branch_prs(FakeGh(page), SLUG, "novel")

    def test_a_fork_or_other_head_pr_is_not_the_branchs(self) -> None:
        gh = FakeGh([_pr(oid="a" * 40, name="other"), _pr(oid="a" * 40, isCrossRepository=True)])
        assert remote_route.branch_prs(gh, SLUG, "novel") == []


class TestOpenBasePrs:
    """BLOCKER 1 of the N763 review: deleting a branch an open PR is BASED on closes it."""

    def test_no_open_pr_based_on_the_branch_passes(self) -> None:
        gh = FakeGh([], based=[])
        remote_route.refuse_open_base_prs(gh, SLUG, "novel")
        (call,) = gh.calls
        assert call[call.index("-R") + 1] == SLUG
        assert call[call.index("--base") + 1] == "novel"
        assert call[call.index("--state") + 1] == "open"

    @pytest.mark.parametrize(
        ("based", "needle"),
        [
            ([{"number": 99}], "#99"),
            ([{"number": 99}, {"number": 100}], "#99"),
            ("not json", "could not be read"),
            ({"number": 99}, "could not be read"),
            ([{"number": "99"}], "could not be read"),
            (GhError("offline"), "could not be read"),
        ],
    )
    def test_an_open_or_unreadable_based_pr_is_refused(self, based: object, needle: str) -> None:
        with pytest.raises(RejectRefusedError, match=needle):
            remote_route.refuse_open_base_prs(FakeGh([], based=based), SLUG, "novel")


_SSH_CONFIG = (
    "Host github.com-work github.com-lts github.com-my_key.2 work\n  HostName github.com\n"
    "Host corp\n  HostName git.corp.example\n"
    "Host github.com-evil\n  HostName evil.example.test\n"
)


class TestRepositorySlug:
    @pytest.fixture(autouse=True)
    def _ssh_context(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """A repository with no ssh override, and an ssh config naming the test aliases."""
        for name in ("GIT_SSH_COMMAND", "GIT_SSH"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
        monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
        self._repo = tmp_path / "slug-repo"
        self._repo.mkdir()
        run_git(self._repo, "init", "--initial-branch=main")
        self._config = tmp_path / "ssh_config"
        self._config.write_text(_SSH_CONFIG, encoding="utf-8")

    def _slug(self, url: str) -> str:
        return remote_route.repository_slug(url, self._repo, ssh_config_file=self._config)

    def test_an_alias_whose_hostname_is_elsewhere_names_that_host_not_github(self) -> None:
        """Proof, not spelling: ``github.com-evil`` reaches ``evil.example.test``."""
        slug = self._slug("git@github.com-evil:acme/widgets.git")
        assert slug == "evil.example.test/acme/widgets"

    def test_an_ssh_override_refuses_the_slug_with_its_reason(self) -> None:
        run_git(self._repo, "config", "core.sshCommand", "/opt/bin/wrapper -v")
        with pytest.raises(
            RejectRefusedError, match=r"core\.sshCommand runs /opt/bin/wrapper, not ssh.*repository"
        ):
            self._slug("git@github.com-work:acme/widgets.git")

    def test_a_missing_ssh_refuses_the_slug_with_its_reason(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real_run = subprocess.run

        def missing(args: list[str], *rest: Any, **kwargs: Any) -> Any:
            if args[0] == "ssh":
                raise FileNotFoundError("ssh")
            return real_run(args, *rest, **kwargs)

        monkeypatch.setattr(subprocess, "run", missing)
        with pytest.raises(RejectRefusedError, match=r"ssh could not be run.*repository"):
            self._slug("git@github.com-work:acme/widgets.git")

    @pytest.mark.parametrize(
        ("url", "slug"),
        [
            ("https://github.com/acme/widgets.git", "github.com/acme/widgets"),
            ("https://github.com/acme/widgets", "github.com/acme/widgets"),
            ("https://token@github.com/acme/widgets.git", "github.com/acme/widgets"),
            ("git@github.com:acme/widgets.git", "github.com/acme/widgets"),
            ("ssh://git@github.com/acme/widgets.git", "github.com/acme/widgets"),
            ("ssh://git@ghe.example.com/acme/my.repo.git", "ghe.example.com/acme/my.repo"),
            ("https://github.com:443/acme/widgets.git", "github.com/acme/widgets"),
            ("ssh://git@github.com:22/acme/widgets.git", "github.com/acme/widgets"),
        ],
    )
    def test_a_github_style_url_names_its_repository(self, url: str, slug: str) -> None:
        assert self._slug(url) == slug

    @pytest.mark.parametrize(
        ("url", "slug"),
        [
            ("git@github.com-work:acme/widgets", "github.com/acme/widgets"),
            ("git@github.com-work:acme/widgets.git", "github.com/acme/widgets"),
            ("github.com-work:acme/widgets.git", "github.com/acme/widgets"),
            ("ssh://git@github.com-work/acme/widgets.git", "github.com/acme/widgets"),
            ("ssh://git@github.com-work:22/acme/widgets", "github.com/acme/widgets"),
            ("git@github.com-my_key.2:acme/widgets.git", "github.com/acme/widgets"),
        ],
    )
    def test_an_ssh_host_alias_of_github_names_github(self, url: str, slug: str) -> None:
        """N772: ``github.com-<suffix>`` is an ssh config alias for GitHub, not a host."""
        assert self._slug(url) == slug

    @pytest.mark.parametrize(
        "url",
        [
            "git@github.com-lts:Owner/repo.git",
            "git@work:Owner/repo.git",
            "ssh://git@work/Owner/repo.git",
        ],
    )
    def test_any_ssh_alias_whose_hostname_is_github_names_github(self, url: str) -> None:
        """A Host alias of any name maps to github.com through the ssh config's HostName."""
        assert self._slug(url) == "github.com/Owner/repo"

    def test_an_ssh_alias_of_another_server_names_that_server(self) -> None:
        assert self._slug("git@corp:Owner/repo.git") == "git.corp.example/Owner/repo"

    def test_the_real_world_alias_url_names_github(self) -> None:
        """Regression: this repository's own origin shape made ``gh -R`` dial ``github.com-lts``."""
        slug = self._slug("git@github.com-lts:Owner/repo.git")
        assert slug == "github.com/Owner/repo"
        assert "github.com-lts" not in slug

    @pytest.mark.parametrize(
        ("url", "slug"),
        [
            ("https://github.com-work/acme/widgets.git", "github.com-work/acme/widgets"),
            ("http://github.com-work/acme/widgets", "github.com-work/acme/widgets"),
            ("git@ghe.example.com:acme/widgets.git", "ghe.example.com/acme/widgets"),
            ("ssh://git@ghe.example.com-work/acme/widgets", "ghe.example.com-work/acme/widgets"),
            ("git@github.com-:acme/widgets.git", "github.com-/acme/widgets"),
            ("git@gitlab.com-work:acme/widgets.git", "gitlab.com-work/acme/widgets"),
        ],
    )
    def test_any_other_host_passes_through_unchanged(self, url: str, slug: str) -> None:
        """Only ssh-style forms read ssh config; gh then fails closed on an unknown host."""
        assert self._slug(url) == slug

    @pytest.mark.parametrize(
        "url",
        [
            "git@github.com-a+b:acme/widgets.git",
            "ssh://git@github.com-a+b/acme/widgets.git",
            "git@github.com-work:-acme/widgets.git",
            "ssh://git@github.com-work:2222/acme/widgets.git",
        ],
    )
    def test_an_alias_never_weakens_the_other_checks(self, url: str) -> None:
        with pytest.raises(RejectRefusedError, match="repository"):
            self._slug(url)

    @pytest.mark.parametrize(
        ("url", "slug"),
        [
            ("git@GitHub.com-LTS:acme/widgets.git", "github.com/acme/widgets"),
            ("ssh://git@GitHub.com/acme/widgets.git", "github.com/acme/widgets"),
            ("https://GitHub.com/acme/widgets.git", "github.com/acme/widgets"),
            ("https://GitHub.com-lts/acme/widgets.git", "github.com-lts/acme/widgets"),
            ("git@GHE.Example.com:acme/widgets.git", "ghe.example.com/acme/widgets"),
        ],
    )
    def test_the_slug_host_is_lowercased(self, url: str, slug: str) -> None:
        """gh lowercases host names, so the slug names the host as gh will."""
        assert self._slug(url) == slug

    @pytest.mark.parametrize(
        "url",
        [
            "ssh://git@ssh.github.com:443/acme/widgets.git",
            "ssh://git@SSH.GitHub.com:443/acme/widgets",
            "ssh://git@ssh.github.com/acme/widgets.git",
            "git@ssh.github.com:acme/widgets.git",
        ],
    )
    def test_githubs_documented_ssh_over_https_address_names_github(self, url: str) -> None:
        """``ssh://git@ssh.github.com:443/...`` is GitHub's documented ssh-over-443 form."""
        assert self._slug(url) == "github.com/acme/widgets"

    @pytest.mark.parametrize(
        "url",
        [
            "ssh://git@ssh.github.com:2222/acme/widgets.git",
            "ssh://git@github.com:443/acme/widgets.git",
            "ssh://git@github.com-lts:443/acme/widgets.git",
            "ssh://git@ghe.example.com:443/acme/widgets.git",
            "git://ssh.github.com:443/acme/widgets.git",
        ],
    )
    def test_port_443_is_accepted_only_for_ssh_to_ssh_github_com(self, url: str) -> None:
        with pytest.raises(RejectRefusedError, match="port"):
            self._slug(url)

    def test_a_refused_alias_url_never_echoes_its_credentials(self) -> None:
        with pytest.raises(RejectRefusedError) as caught:
            self._slug("ssh://s3cr3t@github.com-work:2222/acme/widgets")
        assert "s3cr3t" not in str(caught.value)

    @pytest.mark.parametrize(
        "url",
        [
            "/tmp/origin.git",
            "file:///tmp/origin.git",
            "https://github.com/acme",
            "https://github.com/acme/widgets/extra",
            "https://github.com/-acme/widgets",
            "https://github.com/acme/..",
            "git@github.com:acme/.git",
            "",
        ],
    )
    def test_anything_else_is_refused(self, url: str) -> None:
        with pytest.raises(RejectRefusedError, match="repository"):
            self._slug(url)

    @pytest.mark.parametrize(
        "url",
        [
            "https://ghe.corp:8443/a/w",
            "ssh://git@ghe.example.com:2222/acme/widgets.git",
            "http://ghe.corp:8080/a/w.git",
            "git://ghe.corp:9999/a/w.git",
            "https://ghe.corp:22/a/w",
        ],
    )
    def test_a_non_default_port_is_refused(self, url: str) -> None:
        """``gh -R`` takes no port, so dropping it would name another server's repo."""
        with pytest.raises(RejectRefusedError, match="repository"):
            self._slug(url)

    def test_the_route_reads_the_configured_remote_url(
        self, work: Path, branches: BranchesConfig
    ) -> None:
        gh = _closed(work)
        remote_route.check_subject(work, branches, "main", "novel", gh)
        host, owner, repo = SLUG.split("/")
        graphql = [call for call in gh.calls if call[:2] == ["api", "graphql"]]
        listed = [call for call in gh.calls if call[:2] != ["api", "graphql"]]
        assert listed and all(call[call.index("-R") + 1] == SLUG for call in listed)
        assert graphql, "the review threads are read too (Plan 00637)"
        for call in graphql:
            assert call[call.index("--hostname") + 1] == host
            assert f"owner={owner}" in call and f"name={repo}" in call

    def test_a_remote_with_two_configured_urls_is_refused(
        self, work: Path, branches: BranchesConfig
    ) -> None:
        _git(work, "config", "--add", f"remote.{REMOTE}.url", "https://github.com/other/fork.git")
        with pytest.raises(RejectRefusedError, match="exactly one configured URL"):
            remote_route.check_subject(work, branches, "main", "novel", _closed(work))

    def test_a_remote_whose_url_names_no_repository_is_refused(
        self, origin_and_clone: tuple[Path, Path], branches: BranchesConfig
    ) -> None:
        origin, work = origin_and_clone
        _git(work, "remote", "set-url", REMOTE, str(origin))
        with pytest.raises(RejectRefusedError, match="repository"):
            remote_route.check_subject(work, branches, "main", "novel", _closed(work))


class TestSubject:
    def test_a_remote_only_closed_branch_is_accepted(
        self, work: Path, branches: BranchesConfig
    ) -> None:
        subject = remote_route.check_subject(work, branches, "main", "novel", _closed(work))
        assert subject.tip == _tip(work)
        assert subject.pr_number == PR
        assert subject.default_ref == f"refs/remotes/{REMOTE}/main"

    def test_a_remote_held_branch_is_accepted(self, work: Path, branches: BranchesConfig) -> None:
        _git(work, "branch", "novel", f"{REMOTE}/novel")
        subject = remote_route.check_subject(work, branches, "main", "novel", _closed(work))
        assert subject.tip == _tip(work)

    def test_a_nonexistent_branch_is_refused(self, work: Path, branches: BranchesConfig) -> None:
        with pytest.raises(RejectRefusedError, match="does not exist"):
            remote_route.check_subject(work, branches, "main", "absent", _closed(work))

    def test_the_default_branch_is_refused(self, work: Path, branches: BranchesConfig) -> None:
        with pytest.raises(RejectRefusedError, match="default"):
            remote_route.check_subject(work, branches, "main", "main", _closed(work))

    def test_an_unmerged_release_line_is_refused(
        self, work: Path, branches: BranchesConfig
    ) -> None:
        _git(work, "push", "-q", REMOTE, f"{REMOTE}/novel:refs/heads/release/1")
        _git(work, "fetch", "-q", REMOTE)
        with pytest.raises(RejectRefusedError, match="release"):
            remote_route.check_subject(work, branches, "main", "release/1", _closed(work))

    def test_an_unmerged_integration_line_is_refused(self, work: Path) -> None:
        config = BranchesConfig(default="main", integration_lines=["novel"])
        with pytest.raises(RejectRefusedError, match="integration"):
            remote_route.check_subject(work, config, "main", "novel", _closed(work))

    def test_a_merged_branch_keeps_the_existing_route(
        self, work: Path, branches: BranchesConfig
    ) -> None:
        _git(work, "merge", "-q", "--no-ff", "-m", "merge", f"{REMOTE}/novel")
        _git(work, "push", "-q", REMOTE, "main")
        with pytest.raises(RejectRefusedError, match="delete-branch --remote-only"):
            remote_route.check_subject(work, branches, "main", "novel", _closed(work))

    def test_a_branch_checked_out_in_a_worktree_is_refused(
        self, work: Path, branches: BranchesConfig, tmp_path: Path
    ) -> None:
        _git(work, "worktree", "add", "-q", str(tmp_path / "wt"), "-b", "novel", f"{REMOTE}/novel")
        with pytest.raises(RejectRefusedError, match="checked out") as refused:
            remote_route.check_subject(work, branches, "main", "novel", _closed(work))
        # The way on, once the work there is over (GitHub #1056).
        assert "branch-reject request novel --reasons" in str(refused.value)
        assert "delete-branch novel" in str(refused.value)
        assert "switch that checkout" not in str(refused.value)

    def test_a_branch_checked_out_in_the_main_checkout_is_refused(
        self, work: Path, branches: BranchesConfig
    ) -> None:
        _git(work, "checkout", "-q", "-b", "novel", f"{REMOTE}/novel")
        with pytest.raises(RejectRefusedError, match="switch that checkout to another branch"):
            remote_route.check_subject(work, branches, "main", "novel", _closed(work))

    @pytest.mark.parametrize(
        ("branches", "needle"),
        [
            (BranchesConfig(default="main", protected_names=["novel"]), "protected or exempt"),
            (BranchesConfig(default="main", protected_names=["nov*"]), "protected or exempt"),
            (BranchesConfig(default="main", exempt=["novel"]), "exempt"),
            (BranchesConfig(default="main", exempt=["n*l"]), "exempt"),
        ],
    )
    def test_a_protected_or_exempt_name_is_refused(
        self, work: Path, branches: BranchesConfig, needle: str
    ) -> None:
        with pytest.raises(RejectRefusedError, match=needle):
            remote_route.check_subject(work, branches, "main", "novel", _closed(work))

    def test_a_ledgered_branch_is_refused(self, work: Path, branches: BranchesConfig) -> None:
        add_active_wip(work, "novel", "seat-a", "still being worked on")
        with pytest.raises(RejectRefusedError, match="active wip"):
            remote_route.check_subject(work, branches, "main", "novel", _closed(work))

    @pytest.mark.parametrize("name", ["master", "develop", "trunk"])
    def test_the_default_protected_names_are_refused(
        self, origin_and_clone: tuple[Path, Path], branches: BranchesConfig, name: str
    ) -> None:
        _origin, work = origin_and_clone
        _git(work, "push", "-q", REMOTE, f"{REMOTE}/novel:refs/heads/{name}")
        _git(work, "fetch", "-q", REMOTE)
        gh = FakeGh([_pr(oid=_tip(work, name), name=name)])
        with pytest.raises(RejectRefusedError, match="protected or exempt"):
            remote_route.check_subject(work, branches, "main", name, gh)

    def test_the_default_branch_is_refused_by_name(
        self, work: Path, branches: BranchesConfig
    ) -> None:
        gh = FakeGh([_pr(oid=_tip(work, "main"), name="main")])
        with pytest.raises(RejectRefusedError, match="is the default branch"):
            remote_route.check_subject(work, branches, "main", "main", gh)

    @pytest.mark.parametrize("name", ["refs/tags/novel", "nov el", "nov*", "-novel"])
    def test_a_tag_or_non_literal_name_is_refused(
        self, work: Path, branches: BranchesConfig, name: str
    ) -> None:
        with pytest.raises(RejectRefusedError, match="literal"):
            remote_route.check_subject(work, branches, "main", name, _closed(work))

    def test_an_open_pr_based_on_the_branch_is_refused(
        self, work: Path, branches: BranchesConfig
    ) -> None:
        gh = FakeGh([_pr(oid=_tip(work))], based=[{"number": 99}])
        with pytest.raises(RejectRefusedError, match="#99"):
            remote_route.check_subject(work, branches, "main", "novel", gh)

    def test_unreadable_based_prs_are_refused(self, work: Path, branches: BranchesConfig) -> None:
        gh = FakeGh([_pr(oid=_tip(work))], based=GhError("offline"))
        with pytest.raises(RejectRefusedError, match="could not be read"):
            remote_route.check_subject(work, branches, "main", "novel", gh)

    def test_a_stale_tracking_ref_is_refused(
        self, origin_and_clone: tuple[Path, Path], branches: BranchesConfig, tmp_path: Path
    ) -> None:
        origin, work = origin_and_clone
        tip = _tip(work)
        other = tmp_path / "other"
        run_git(tmp_path, "clone", "-q", str(origin), str(other))
        run_git(other, "config", "user.email", "t@example.invalid")
        run_git(other, "config", "user.name", "Tester")
        run_git(other, "checkout", "-q", "novel")
        run_git(other, "commit", "-q", "--allow-empty", "-m", "pushed after close")
        run_git(other, "push", "-q", "origin", "novel")
        with pytest.raises(RejectRefusedError, match="fetch"):
            remote_route.check_subject(work, branches, "main", "novel", FakeGh([_pr(oid=tip)]))

    def test_an_unknown_remote_default_is_refused(
        self, work: Path, branches: BranchesConfig
    ) -> None:
        with pytest.raises(RejectRefusedError, match="default"):
            remote_route.check_subject(work, BranchesConfig(), "trunk", "novel", _closed(work))


def _unresolved_local_review(work: Path, route: RejectRoute) -> None:
    """A LOCAL-scope review of the same work, dispatched and never answered."""
    nonce = new_id()
    inventory = compute_inventory(work, "novel", f"refs/remotes/{REMOTE}/main", remote=REMOTE)
    route.store.write_request(
        RejectRequest(
            nonce=nonce,
            branch="novel",
            tip=_tip(work),
            default_sha=_tip(work, "main"),
            inventory=inventory,
            reviewers_required=1,
            prompt_sha256="b" * 64,
            created_at=NOW - 2 * HOUR,
        )
    )
    route.store.write_dispatch(
        DispatchRecord(nonce=nonce, session_id="s9", tool_use_id="toolu_y", agent_id="local9")
    )


class TestUnresolvedAttemptsByScope:
    def test_a_local_attempt_does_not_count_against_the_remote_scope(
        self, work: Path, route: RejectRoute
    ) -> None:
        _unresolved_local_review(work, route)
        inventory = compute_inventory(work, "novel", f"refs/remotes/{REMOTE}/main", remote=REMOTE)
        tip = _tip(work)
        assert unresolved_attempts(route.store, "novel", tip, inventory) == 1
        assert unresolved_attempts(route.store, "novel", tip, inventory, remote=REMOTE) == 0

    def test_a_local_attempt_raises_no_remote_reviewer_count(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        _unresolved_local_review(work, route)
        _subject, issued = remote_route.issue_remote_requests(
            work, branches, "main", "novel", route, _closed(work), reasons=REASONS
        )
        assert [item.request.reviewers_required for item in issued] == [1]

    def test_a_local_attempt_after_the_verdict_does_not_block_the_remote_delete(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        _issue(work, branches, route, _closed(work))
        _unresolved_local_review(work, route)
        remote_route.delete_rejected_remote(work, branches, "main", "novel", route, _closed(work))
        assert "refs/heads/novel" not in _heads(work)


class TestRequest:
    def test_a_request_is_stored_with_the_remote_scope_and_prompt(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        subject, issued = remote_route.issue_remote_requests(
            work, branches, "main", "novel", route, _closed(work), reasons=REASONS
        )
        (item,) = issued
        assert item.request.remote == REMOTE
        assert item.request.reasons == REASONS
        assert item.request.tip == subject.tip
        assert f"pull request #{PR} was closed" in item.prompt
        assert route.store.read_request(item.request.nonce) == item.request

    def test_an_open_pr_no_longer_refuses_the_request_and_is_named(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        subject, issued = remote_route.issue_remote_requests(
            work,
            branches,
            "main",
            "novel",
            route,
            FakeGh([_pr("OPEN", oid=_tip(work))]),
            reasons=REASONS,
        )
        assert subject.open_prs == (PR,)
        assert len(issued) == 1

    def test_an_open_pr_based_on_the_branch_stores_nothing(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        stacked = FakeGh([_pr(oid=_tip(work))], based=[{"number": 99}])
        with pytest.raises(RejectRefusedError, match="#99"):
            remote_route.issue_remote_requests(
                work, branches, "main", "novel", route, stacked, reasons=REASONS
            )
        assert not (route.store.root / "requests").exists()


class TestDelete:
    def test_a_no_value_verdict_removes_the_remote_branch_and_records_the_reasons(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        tip = _tip(work)
        _issue(work, branches, route, _closed(work))
        removal = remote_route.delete_rejected_remote(
            work, branches, "main", "novel", route, _closed(work)
        )
        assert "refs/heads/novel" not in _heads(work)
        assert removal.tip == tip
        assert removal.reasons == REASONS
        (line,) = read_ledger(route.ledger_path)
        assert (line.branch, line.remote, line.tip) == ("novel", REMOTE, tip)
        assert line.reasons == REASONS
        assert list(work.rglob("*.bundle")) == []

    def test_no_verdict_is_refused(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        with pytest.raises(RejectRefusedError, match="no reviewer verdict"):
            remote_route.delete_rejected_remote(
                work, branches, "main", "novel", route, _closed(work)
            )
        assert "refs/heads/novel" in _heads(work)

    def test_a_local_scope_verdict_never_unlocks_the_remote_delete(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        verdict = _issue(work, branches, route, _closed(work))
        request = route.store.read_request(verdict.nonce)
        assert request is not None
        route.store.write_request(replace(request, remote=""))
        route.store.write_verdict(replace(verdict, remote=""))
        with pytest.raises(RejectRefusedError, match="no reviewer verdict"):
            remote_route.delete_rejected_remote(
                work, branches, "main", "novel", route, _closed(work)
            )
        assert "refs/heads/novel" in _heads(work)

    def test_a_verdict_for_another_branch_is_refused(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        verdict = _issue(work, branches, route, _closed(work))
        route.store.write_verdict(replace(verdict, branch="other"))
        with pytest.raises(RejectRefusedError, match="no reviewer verdict"):
            remote_route.delete_rejected_remote(
                work, branches, "main", "novel", route, _closed(work)
            )

    def test_an_expired_verdict_is_refused(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        lifetime = branches.reject.verdict_lifetime_hours * HOUR
        _issue(work, branches, route, _closed(work), at=NOW - lifetime - HOUR)
        with pytest.raises(RejectRefusedError, match="expired"):
            remote_route.delete_rejected_remote(
                work, branches, "main", "novel", route, _closed(work)
            )
        assert "refs/heads/novel" in _heads(work)

    def test_a_tip_moved_after_the_verdict_is_refused(
        self,
        origin_and_clone: tuple[Path, Path],
        branches: BranchesConfig,
        route: RejectRoute,
        tmp_path: Path,
    ) -> None:
        origin, work = origin_and_clone
        _issue(work, branches, route, _closed(work))
        other = tmp_path / "other"
        run_git(tmp_path, "clone", "-q", str(origin), str(other))
        run_git(other, "config", "user.email", "t@example.invalid")
        run_git(other, "config", "user.name", "Tester")
        run_git(other, "checkout", "-q", "novel")
        run_git(other, "commit", "-q", "--allow-empty", "-m", "more")
        run_git(other, "push", "-q", "origin", "novel")
        run_git(work, "fetch", "-q", REMOTE)
        moved = FakeGh([_pr(oid=_tip(work))])
        with pytest.raises(RejectRefusedError, match="tip"):
            remote_route.delete_rejected_remote(work, branches, "main", "novel", route, moved)
        assert _tip(work) in _heads(work)

    def test_a_pr_reopened_after_the_verdict_is_closed_with_the_votes_then_deleted(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        _issue(work, branches, route, _closed(work))
        reopened = FakeGh([_pr("OPEN", oid=_tip(work))])
        remote_route.delete_rejected_remote(work, branches, "main", "novel", route, reopened)
        assert [c[:3] for c in reopened.calls if c[:2] == ["pr", "close"]] == [
            ["pr", "close", str(PR)]
        ]
        assert "refs/heads/novel" not in _heads(work)

    def test_unreadable_pr_state_at_delete_time_is_refused(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        _issue(work, branches, route, _closed(work))
        with pytest.raises(RejectRefusedError, match="could not be read"):
            remote_route.delete_rejected_remote(
                work, branches, "main", "novel", route, FakeGh(GhError("offline"))
            )
        assert "refs/heads/novel" in _heads(work)

    def test_an_open_pr_based_on_the_branch_at_delete_time_is_refused(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        _issue(work, branches, route, _closed(work))
        stacked = FakeGh([_pr(oid=_tip(work))], based=[{"number": 99}])
        with pytest.raises(RejectRefusedError, match="#99"):
            remote_route.delete_rejected_remote(work, branches, "main", "novel", route, stacked)
        assert "refs/heads/novel" in _heads(work)
        assert read_ledger_entries(route.ledger_path) == []

    def test_a_tip_pushed_between_the_checks_and_the_push_survives(
        self,
        origin_and_clone: tuple[Path, Path],
        branches: BranchesConfig,
        route: RejectRoute,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The lease is the only guard after the checks: a racing push must win."""
        origin, work = origin_and_clone
        judged = _tip(work)
        _issue(work, branches, route, _closed(work))
        other = tmp_path / "racer"
        run_git(tmp_path, "clone", "-q", str(origin), str(other))
        run_git(other, "config", "user.email", "t@example.invalid")
        run_git(other, "config", "user.name", "Tester")
        run_git(other, "checkout", "-q", "novel")
        run_git(other, "commit", "-q", "--allow-empty", "-m", "raced in")
        raced = _git(other, "rev-parse", "HEAD").strip()
        real = record_removal

        def push_then_record(approval: RemovalApproval, scoped: RejectRoute) -> LedgerLine:
            run_git(other, "push", "-q", "origin", "novel")
            return real(approval, scoped)

        monkeypatch.setattr(remote_route, "record_removal", push_then_record)
        with pytest.raises(RejectRefusedError, match="ledger records the refusal"):
            remote_route.delete_rejected_remote(
                work, branches, "main", "novel", route, _closed(work)
            )
        assert f"{raced}\trefs/heads/novel" in _heads(work)
        line, refusal = read_ledger_entries(route.ledger_path)
        assert isinstance(line, LedgerLine) and line.tip == judged
        assert isinstance(refusal, LedgerRefusal) and refusal.remote == REMOTE

    def test_a_raced_tip_closes_and_comments_on_no_pull_request(
        self,
        origin_and_clone: tuple[Path, Path],
        branches: BranchesConfig,
        route: RejectRoute,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        origin, work = origin_and_clone
        _issue(work, branches, route, _closed(work))
        other = tmp_path / "racer2"
        run_git(tmp_path, "clone", "-q", str(origin), str(other))
        run_git(other, "config", "user.email", "t@example.invalid")
        run_git(other, "config", "user.name", "Tester")
        run_git(other, "checkout", "-q", "novel")
        run_git(other, "commit", "-q", "--allow-empty", "-m", "raced in")
        real = record_removal

        def push_then_record(approval: RemovalApproval, scoped: RejectRoute) -> LedgerLine:
            run_git(other, "push", "-q", "origin", "novel")
            return real(approval, scoped)

        monkeypatch.setattr(remote_route, "record_removal", push_then_record)
        gh = FakeGh([_pr("OPEN", oid=_tip(work))])
        with pytest.raises(RejectRefusedError, match="ledger records the refusal") as info:
            remote_route.delete_rejected_remote(work, branches, "main", "novel", route, gh)
        assert str(info.value).strip()
        assert [c for c in gh.calls if c[:2] == ["pr", "close"]] == []

    def test_open_prs_are_re_listed_after_the_delete_and_closed_best_effort(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        tip = _tip(work)
        _issue(work, branches, route, _closed(work))

        class Late(FakeGh):
            """Lists the PRs closed during the checks, open once the branch is gone."""

            def __call__(self, args: Sequence[str]) -> str:
                if list(args[:2]) == ["pr", "close"] and args[2] == "7":
                    raise GhError("gh: forbidden")
                if list(args[:2]) == ["pr", "list"] and "refs/heads/novel" not in _heads(work):
                    self.payload = [
                        {**_pr("OPEN", oid=tip), "number": 7},
                        {**_pr("OPEN", oid=tip), "number": 8},
                    ]
                return super().__call__(args)

        gh = Late([_pr(oid=tip)])
        removal = remote_route.delete_rejected_remote(work, branches, "main", "novel", route, gh)
        assert removal.closed_prs == (8,)
        assert len(removal.pr_failures) == 1 and "#7" in removal.pr_failures[0]

    def test_an_unlistable_pr_state_after_the_delete_is_reported_not_raised(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        tip = _tip(work)
        _issue(work, branches, route, _closed(work))

        class Offline(FakeGh):
            def __call__(self, args: Sequence[str]) -> str:
                if list(args[:2]) == ["pr", "list"] and "refs/heads/novel" not in _heads(work):
                    raise GhError("offline")
                return super().__call__(args)

        removal = remote_route.delete_rejected_remote(
            work, branches, "main", "novel", route, Offline([_pr(oid=tip)])
        )
        assert "refs/heads/novel" not in _heads(work)
        assert "could not be listed" in removal.pr_failures[0]

    @pytest.mark.parametrize("reasons", ["ping @octocat now", "tick ``` @octocat ````"])
    def test_requester_reasons_are_fenced_so_a_mention_does_not_ping(self, reasons: str) -> None:
        fenced = remote_route._fenced(reasons)
        fence = fenced.split("\n", 1)[0]
        assert set(fence) == {"`"} and len(fence) >= 3
        assert fenced == f"{fence}\n{reasons}\n{fence}"
        assert fence not in reasons

    def test_a_used_verdict_is_refused_the_second_time(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        tip = _tip(work)
        _issue(work, branches, route, _closed(work))
        remote_route.delete_rejected_remote(work, branches, "main", "novel", route, _closed(work))
        _git(work, "push", "-q", REMOTE, f"{tip}:refs/heads/novel")
        _git(work, "fetch", "-q", REMOTE)
        with pytest.raises((RejectRefusedError, RejectError)):
            remote_route.delete_rejected_remote(
                work, branches, "main", "novel", route, _closed(work)
            )
        assert "refs/heads/novel" in _heads(work)


def test_the_inventory_matches_the_local_route(work: Path) -> None:
    _git(work, "branch", "novel", f"{REMOTE}/novel")
    assert compute_inventory(work, "novel", "main") == compute_inventory(
        work, "novel", f"refs/remotes/{REMOTE}/main", remote=REMOTE
    )
