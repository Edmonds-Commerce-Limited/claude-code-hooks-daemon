"""The no-value route for an unmerged REMOTE branch (ledger N763).

A remote branch the remote-delete proof refuses (its work is found nowhere else) is
otherwise deletable by no agent route. This module lets one go on the same two facts
the local route rests on (:mod:`branch_reject`): an independent reviewer's no-value
verdict for exactly the remote tip, bound to it; no recovery copy is kept (Plan 00637
Phase 4, D8). It adds what only a remote copy needs, every one re-read at request time
AND at delete time:

- every pull request headed by the branch is read, in any state; a closed one headed
  at the remote tip is recorded with the verdict, and none is required (no pull
  request at all, or commits pushed after it closed);
- no OPEN pull request uses the branch as its BASE (deleting it would close them);
- every gh call names the repository of the remote's configured URL (``gh -R``);
- the remote tip and the remote's default are what ``refs/remotes/<remote>/`` records,
  on the fetch URL and on every push URL;
- the branch is not merged (the existing proven route deletes that) and no worktree
  has a local branch of that name checked out.

- no pull request of the branch, in any state, has an unresolved review thread
  (owner ruling Q17, Plan 00637), read through ``gh api graphql``.

Any seat may be voted on, and a pull request in any state: an open one is closed with a
comment citing the votes before the delete (Plan 00637 Phase 4, D3). Every unreadable fact
refuses. The delete is a ``--force-with-lease`` push on the approved tip, made only
after the ledger line and the single-use claim are written.
"""

from __future__ import annotations

import json
import re
import shlex
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Final

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_delete_decision import standard_refusals
from claude_code_hooks_daemon.core.branch_delete_exec import push_leased_deletes
from claude_code_hooks_daemon.core.branch_reject import (
    VOTE_DECIDE,
    IssuedRequest,
    LedgerLine,
    RejectError,
    RejectRefusedError,
    RejectRoute,
    RemovalApproval,
    approve_removal,
    issue_requests,
    read_ledger,
    record_git_refusal,
    record_removal,
    subject_ref,
)
from claude_code_hooks_daemon.core.remote_branch_proof import (
    live_refs_problem,
    named_ref_problem,
    prove_remote_merged,
    unmerged_line_problem,
)
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.git_repo import parse_worktree_porcelain, run_git
from claude_code_hooks_daemon.utils.git_sync import resolve_remote_default_branch
from claude_code_hooks_daemon.utils.github_issue_validity import GhError, GhRunner, make_gh_runner
from claude_code_hooks_daemon.utils.github_ssh_alias import (
    GITHUB_SSH_OVER_HTTPS_HOST,
    GITHUB_SSH_OVER_HTTPS_PORT,
    RefusedHost,
    resolve_ssh_host_for_proof,
)

#: ``gh pr list`` page size. A FULL page is unreadable: a PR past it could be open.
PR_PAGE_LIMIT = 20
_PR_FIELDS = "number,state,headRefName,headRefOid,isCrossRepository"
_STATE_CLOSED = "CLOSED"
_STATE_OPEN = "OPEN"
_STATE_MERGED = "MERGED"
_STATES = frozenset({_STATE_CLOSED, _STATE_OPEN, _STATE_MERGED})
_GIT_SUFFIX = ".git"
#: ``_`` is admitted for ssh config aliases (``github.com-my_key``); a real host that
#: carries one is passed to gh unchanged and fails closed there.
_HOST = r"(?P<host>[A-Za-z0-9][A-Za-z0-9._-]*)"
_SSH_SCHEME = "ssh"
#: ``(scheme, host, port)`` of GitHub's ssh-over-443 address: the only accepted pair of a
#: host and a non-default port, as that port reaches github.com itself.
_SSH_OVER_HTTPS = (_SSH_SCHEME, GITHUB_SSH_OVER_HTTPS_HOST, GITHUB_SSH_OVER_HTTPS_PORT)
_PATH = r"(?P<owner>[^/:@\s]+)/(?P<repo>[^/:@\s]+?)/?"
_URL_FORM = re.compile(
    rf"(?P<scheme>https|http|ssh|git)://(?:(?P<user>[^@/\s]+)@)?{_HOST}(?::(?P<port>[0-9]+))?/{_PATH}"
)
#: The only port each scheme may name: ``gh -R`` takes no port, so any other one
#: would be dropped and the PR state read from a different server.
_DEFAULT_PORTS = {"https": "443", "http": "80", "ssh": "22", "git": "9418"}
_SCP_FORM = re.compile(rf"(?:(?P<user>[A-Za-z0-9._-]+)@)?{_HOST}:{_PATH}")
_OWNER = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*")
_REPO = re.compile(r"[A-Za-z0-9_.][A-Za-z0-9_.-]*")


def pr_runner(repo: Path) -> GhRunner:
    """The ``gh`` runner the CLI uses; tests replace this function, never the network."""
    return make_gh_runner(cwd=repo)


@dataclass(frozen=True)
class BranchPr:
    """One same-repository pull request whose head branch is the subject."""

    number: int
    state: str
    head: str
    oid: str
    cross: bool


def parse_branch_prs(raw: str, name: str) -> list[BranchPr]:
    """The PRs of ``gh pr list --json`` headed by ``name`` from this repository.

    A PR from a fork (``isCrossRepository``) or with another head name is not this
    branch's. Raises RejectRefusedError on any malformed or page-filling answer.
    """
    return [pr for pr in _parse_prs(raw, name) if pr.head == name and not pr.cross]


def _parse_prs(raw: str, name: str) -> list[BranchPr]:
    """Every PR record of the answer; raises RejectRefusedError on any malformed one."""
    unreadable = f"the pull request state of `{name}` could not be read"
    try:
        data: Any = json.loads(raw)
    except ValueError as exc:
        raise RejectRefusedError(f"{unreadable}: gh did not answer JSON ({exc})") from exc
    if not isinstance(data, list):
        raise RejectRefusedError(f"{unreadable}: gh did not answer a list")
    if len(data) >= PR_PAGE_LIMIT:
        raise RejectRefusedError(f"{unreadable}: {len(data)} pull requests fill a page")
    prs: list[BranchPr] = []
    for record in data:
        if not isinstance(record, Mapping):
            raise RejectRefusedError(f"{unreadable}: a record is not an object")
        number = record.get("number")
        fields = [record.get(key) for key in ("state", "headRefName", "headRefOid")]
        cross = record.get("isCrossRepository")
        if (
            not isinstance(number, int)
            or isinstance(number, bool)
            or not all(isinstance(value, str) for value in fields)
            or not isinstance(cross, bool)
        ):
            raise RejectRefusedError(f"{unreadable}: a record lacks a typed field")
        state, head, oid = (str(value) for value in fields)
        prs.append(BranchPr(number=number, state=state, head=head, oid=oid, cross=cross))
    return prs


def repository_slug(url: str, directory: Path, *, ssh_config_file: Path | None = None) -> str:
    """``host/owner/repo`` of a GitHub-style remote URL, the form ``gh -R`` takes.

    ``directory`` is the repository the remote belongs to (its ``core.sshCommand`` is
    read for the ssh proof); ``ssh_config_file`` is a test seam for ``ssh -F``.

    Accepts ``https://[user@]host[:port]/owner/repo[.git]`` (the port only when it is the
    scheme's default, as ``gh -R`` carries none), the same with ``ssh://`` or
    ``git://``, and ``[user@]host:owner/repo[.git]``. The one non-default port accepted
    is 443 on ``ssh://ssh.github.com``, GitHub's documented ssh-over-443 address. The
    host is lowercased, as gh lowercases it. In the two ssh-style forms (scp and
    ``ssh://``) the host is the one ``ssh -G`` resolves
    (:func:`resolve_ssh_host_for_proof`), never one read from its spelling; a host that
    cannot be proven raises RejectRefusedError with the reason. Other hosts are kept,
    and gh fails closed on an unknown one. Anything else (a local path, a
    ``file://`` URL, a missing or extra path part, an option-like or dot-only part)
    raises RejectRefusedError: gh must never be left to choose the repository itself.
    """
    match = _URL_FORM.fullmatch(url) or _SCP_FORM.fullmatch(url)
    if match is None:
        raise RejectRefusedError(
            "the remote URL names no GitHub-style repository (host/owner/repo), so the "
            "pull request state cannot be read from the repository the delete goes to"
        )
    groups = match.groupdict()
    host, owner, repo = match.group("host").lower(), match.group("owner"), match.group("repo")
    port = groups.get("port")
    ssh_over_https = (groups.get("scheme"), host, port) == _SSH_OVER_HTTPS
    if port is not None and port != _DEFAULT_PORTS[str(groups["scheme"])] and not ssh_over_https:
        raise RejectRefusedError(
            f"the remote URL names port {port}, which `gh -R` cannot carry, so the "
            "repository the pull request state is read from cannot be named"
        )
    if groups.get("scheme", _SSH_SCHEME) == _SSH_SCHEME:
        proof = resolve_ssh_host_for_proof(
            host,
            directory=directory,
            ssh_config_file=ssh_config_file,
            user=groups.get("user"),
            port=port,
        )
        if isinstance(proof, RefusedHost):
            raise RejectRefusedError(
                f"the remote's ssh host cannot be judged ({proof.reason}), so the repository "
                "the pull request state is read from cannot be named"
            )
        host = proof.host
    repo = repo.removesuffix(_GIT_SUFFIX)
    if not _OWNER.fullmatch(owner) or not _REPO.fullmatch(repo) or repo in {".", ".."}:
        raise RejectRefusedError(
            "the remote URL's owner or repository part is not a plain name, so the "
            "repository the pull request state is read from cannot be named"
        )
    return f"{host}/{owner}/{repo}"


def configured_repository(top: Path, remote: str) -> str:
    """The ``gh -R`` repository of ``remote``'s configured URL (``remote.<r>.url``).

    The configured URL is the repository's identity; an ``insteadOf`` rewrite only
    changes how git reaches it, and :func:`live_refs_problem` separately confirms the
    fetch and push destinations hold the judged commits. Exactly one URL is required.
    """
    result = run_git(top, "config", "--get-all", f"remote.{remote}.url")
    urls = [line for line in result.stdout.splitlines() if line]
    if result.returncode != 0 or len(urls) != 1:
        raise RejectRefusedError(
            f"`{remote}` does not have exactly one configured URL, so the repository the "
            "pull request state is read from cannot be named"
        )
    return repository_slug(urls[0], top)


def refuse_open_base_prs(runner: GhRunner, repository: str, name: str) -> None:
    """Refuse when any OPEN pull request uses ``name`` as its BASE branch.

    Deleting a base branch closes every open pull request based on it, which is work
    the review never judged. An unreadable answer refuses too.
    """
    args = ["pr", "list", "-R", repository, "--base", name, "--state", "open"]
    unreadable = f"the open pull requests based on `{name}` could not be read"
    try:
        raw = runner([*args, "--json", "number", "--limit", str(PR_PAGE_LIMIT)])
        data: Any = json.loads(raw)
    except GhError as exc:
        raise RejectRefusedError(f"{unreadable} ({exc}); nothing is removed") from exc
    except ValueError as exc:
        raise RejectRefusedError(f"{unreadable}: gh did not answer JSON ({exc})") from exc
    if not isinstance(data, list) or not all(
        isinstance(record, Mapping)
        and isinstance(record.get("number"), int)
        and not isinstance(record.get("number"), bool)
        for record in data
    ):
        raise RejectRefusedError(f"{unreadable}: gh did not answer a list of numbered records")
    if data:
        numbers = ", ".join(f"#{record['number']}" for record in data)
        raise RejectRefusedError(
            f"open pull request(s) {numbers} are based on `{name}`; deleting it would close "
            "them. Retarget or close them first"
        )


def branch_prs(runner: GhRunner, repository: str, name: str) -> list[BranchPr]:
    """Every same-repository pull request headed by ``name``, in any state.

    Asked of ``repository`` (``gh -R``), never of whatever gh would pick. Raises
    RejectRefusedError when gh does not answer, or answers anything malformed.
    """
    args = ["pr", "list", "-R", repository, "--head", name, "--state", "all"]
    args += ["--json", _PR_FIELDS]
    try:
        raw = runner([*args, "--limit", str(PR_PAGE_LIMIT)])
    except GhError as exc:
        raise RejectRefusedError(
            f"the pull request state of `{name}` could not be read ({exc}); nothing is "
            "removed while it is unknown"
        ) from exc
    return parse_branch_prs(raw, name)


def retire_pr(prs: list[BranchPr], tip: str) -> int | None:
    """The closed PR headed at ``tip``, or None when no pull request carries the tip.

    Any seat and any PR state may be voted on (Plan 00637 Phase 4, D3); only a state
    gh does not define is refused, because it cannot be reasoned about.
    """
    for pr in prs:
        if pr.state not in _STATES:
            raise RejectRefusedError(f"pull request #{pr.number} has an unknown state {pr.state!r}")
    matching = [pr.number for pr in prs if pr.oid == tip and pr.state == _STATE_CLOSED]
    return max(matching) if matching else None


def open_pr_numbers(prs: list[BranchPr]) -> tuple[int, ...]:
    """The numbers of the OPEN pull requests headed by the branch, ascending."""
    return tuple(sorted(pr.number for pr in prs if pr.state == _STATE_OPEN))


@dataclass(frozen=True)
class PrCloseOutcome:
    """Which pull requests a best-effort close closed, and why the others were not."""

    closed: tuple[int, ...] = ()
    failures: tuple[str, ...] = ()


def close_open_prs(
    runner: GhRunner, repository: str, numbers: tuple[int, ...], comment: str
) -> PrCloseOutcome:
    """Close each pull request with ``comment``, whatever happens to the others.

    A gh refusal on one number is recorded in the outcome and the rest are still tried.
    """
    closed: list[int] = []
    failures: list[str] = []
    for number in numbers:
        try:
            runner(["pr", "close", str(number), "-R", repository, "--comment", comment])
        except GhError as exc:
            failures.append(f"pull request #{number} could not be closed ({exc})")
        else:
            closed.append(number)
    return PrCloseOutcome(closed=tuple(closed), failures=tuple(failures))


#: Review threads asked for per PR. A page with more is unreadable, never partly read.
REVIEW_THREAD_PAGE_LIMIT: Final[int] = 100
_REVIEW_THREADS_QUERY = (
    "query($owner:String!,$name:String!,$number:Int!){repository(owner:$owner,name:$name)"
    f"{{pullRequest(number:$number){{reviewThreads(first:{REVIEW_THREAD_PAGE_LIMIT})"
    "{totalCount pageInfo{hasNextPage} nodes{isResolved}}}}}"
)


def _mapping_at(data: object, *keys: str) -> Mapping[str, Any] | None:
    for key in keys:
        if not isinstance(data, Mapping):
            return None
        data = data.get(key)
    return data if isinstance(data, Mapping) else None


def open_review_threads(runner: GhRunner, repository: str, number: int) -> int:
    """How many review threads of PR ``number`` are unresolved; raises when unreadable.

    Read through ``gh api graphql`` on the repository's own host. A gh failure, a
    GraphQL error, a missing PR, a second page, a count that disagrees with the
    threads listed, or an untyped flag each raise RejectRefusedError: fail closed.
    """
    unreadable = f"the review comments of pull request #{number} could not be read"
    parts = repository.split("/")
    if len(parts) != 3 or not all(parts):
        raise RejectRefusedError(
            f"{unreadable}: repository {repository!r} is not host/owner/name; nothing is removed"
        )
    host, owner, repo = parts
    args = ["api", "graphql", "--hostname", host, "-f", f"query={_REVIEW_THREADS_QUERY}"]
    args += ["-f", f"owner={owner}", "-f", f"name={repo}", "-F", f"number={number}"]
    try:
        data: Any = json.loads(runner(args))
    except GhError as exc:
        raise RejectRefusedError(f"{unreadable} ({exc}); nothing is removed") from exc
    except ValueError as exc:
        raise RejectRefusedError(f"{unreadable}: gh did not answer JSON ({exc})") from exc
    if not isinstance(data, Mapping) or data.get("errors"):
        raise RejectRefusedError(f"{unreadable}: gh answered an error or no object")
    threads = _mapping_at(data, "data", "repository", "pullRequest", "reviewThreads")
    page = _mapping_at(threads, "pageInfo")
    if threads is None or page is None:
        raise RejectRefusedError(f"{unreadable}: the answer names no review threads")
    total, nodes, more = threads.get("totalCount"), threads.get("nodes"), page.get("hasNextPage")
    if (
        more is not False
        or not isinstance(total, int)
        or isinstance(total, bool)
        or not isinstance(nodes, list)
        or len(nodes) != total
        or not all(isinstance(node, Mapping) for node in nodes)
    ):
        raise RejectRefusedError(f"{unreadable}: the thread list is partial or malformed")
    flags = [node.get("isResolved") for node in nodes]
    if not all(isinstance(flag, bool) for flag in flags):
        raise RejectRefusedError(f"{unreadable}: a thread lacks a typed resolved flag")
    return sum(1 for flag in flags if flag is False)


def open_review_evidence(runner: GhRunner, repository: str, prs: list[BranchPr]) -> str:
    """The daemon's line naming every PR with unresolved review threads; "" when none.

    Unresolved threads no longer refuse: they make vote 3 required even on a
    concession and are quoted to votes 2 and 3 (Plan 00637 D5). Only the PR numbers
    and counts are quoted; thread text is caller text. Every PR is asked, and any
    unreadable answer refuses (:func:`open_review_threads`).
    """
    found = [
        f"pull request #{pr.number} has {count} unresolved review thread(s)"
        for pr in prs
        if (count := open_review_threads(runner, repository, pr.number))
    ]
    return "; ".join(found)


@dataclass(frozen=True)
class RemoteSubject:
    """A remote branch every precondition of the route accepts, as read just now."""

    remote: str
    name: str
    tip: str
    default: str
    default_ref: str
    default_sha: str
    #: The closed PR headed at the tip; None when no pull request carries it.
    pr_number: int | None
    top: Path
    #: ``host/owner/repo``: the repository every gh call of the route names (``-R``).
    repository: str
    #: The OPEN pull requests of the branch: a concede closes them before the delete.
    open_prs: tuple[int, ...] = ()
    #: Unresolved review threads, as quoted to the votes; non-empty requires vote 3.
    review_evidence: str = ""


def _git_top(repo: Path) -> Path:
    result = run_git(repo, "rev-parse", "--show-toplevel")
    if result.returncode != 0 or not result.stdout.strip():
        raise RejectError(f"{repo} is not inside a work tree: {result.stderr.strip()}")
    return Path(result.stdout.strip())


def _tracking_tip(top: Path, ref: str) -> str | None:
    """The commit ``ref`` resolves to; None when it does not exist; RejectError otherwise."""
    result = run_git(top, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    if result.returncode == 0 and result.stdout.strip():
        return result.stdout.strip()
    if result.returncode == 1 and not result.stdout.strip() and not result.stderr.strip():
        return None
    raise RejectError(f"could not resolve {ref}: {result.stderr.strip() or 'no detail'}")


def _worktree_problem(top: Path, name: str, on_remote: Sequence[str]) -> str | None:
    """Why a worktree holds ``name``; an unreadable worktree list raises RejectError.

    ``on_remote`` is the option the named commands need to judge the same remote.
    """
    listing = run_git(top, "worktree", "list", "--porcelain")
    if listing.returncode != 0:
        raise RejectError(f"git worktree list failed: {listing.stderr.strip() or 'no detail'}")
    for index, record in enumerate(parse_worktree_porcelain(listing.stdout)):
        if record.branch == name:
            quoted = shlex.quote(name)
            vote = daemon_cli_command_for_docs("branch-reject", "request", *on_remote, quoted)
            delete = daemon_cli_command_for_docs("delete-branch", *on_remote, quoted)
            # The first record is the main checkout, which no delete detaches.
            first = "switch that checkout to another branch, then " if index == 0 else ""
            return (
                f"a local `{name}` is checked out in the worktree {record.path}; work there "
                f"can still push to the remote branch. If that work is over, {first}remove the "
                f"local branch: `{vote} --reasons '<why it holds no value>'`, and once the "
                f"reviewer concedes, `{delete}`. Then ask for the remote copy again"
            )
    return None


def check_subject(
    repo: Path,
    branches: BranchesConfig,
    default: str,
    name: str,
    runner: GhRunner,
) -> RemoteSubject:
    """Every precondition of the remote route, read NOW; raises on the first refusal.

    Any seat, and a pull request in any state, may be voted on (D3); every seat is
    voted on whatever its review threads; unresolved ones are carried as evidence that
    makes vote 3 required (D5). RejectRefusedError
    for a refusal, RejectError for a git fact that cannot be read.
    """
    remote = branches.remote
    if name.startswith("-"):
        raise RejectRefusedError(f"`{name}` is not a literal branch name (it reads as an option)")
    problem = named_ref_problem(remote, name, default, branches)
    if problem is not None:
        raise RejectRefusedError(problem)
    for keep_rule in standard_refusals(repo, remote=remote):
        kept = keep_rule(name)
        if kept is not None:
            raise RejectRefusedError(kept)
    ref = subject_ref(name, remote)
    top = _git_top(repo)
    repository = configured_repository(top, remote)
    remote_default = resolve_remote_default_branch(branches, top, remote=remote)
    if remote_default != default:
        known = f"`{remote_default}`" if remote_default else "unknown here"
        raise RejectRefusedError(
            f"`{default}` is not confirmed as {remote}'s default branch ({known}); run "
            f"`git remote set-head {remote} --auto`"
            + ("" if branches.on_remote_args else " or set `branches.default`")
        )
    tip = _tracking_tip(top, ref)
    if tip is None:
        raise RejectRefusedError(
            f"`{remote}/{name}` does not exist here ({ref}); run `git fetch {remote}` if it "
            "was pushed since"
        )
    default_ref = subject_ref(default, remote)
    default_sha = _tracking_tip(top, default_ref)
    if default_sha is None:
        raise RejectRefusedError(f"{default_ref} does not exist; run `git fetch {remote}`")
    held = _worktree_problem(top, name, branches.on_remote_args)
    if held is not None:
        raise RejectRefusedError(held)
    unmerged = unmerged_line_problem(top, remote, name, tip, default, branches)
    if unmerged is not None:
        raise RejectRefusedError(unmerged)
    proof = prove_remote_merged(top, remote, [name], default, branches)
    if name in proof.tips:
        raise RejectRefusedError(
            f"`{remote}/{name}` is proven ({proof.evidence.get(name, 'merged')}); nothing needs "
            "a review. Run: "
            + " ".join(("hooks-daemon delete-branch --remote-only", *branches.on_remote_args, name))
        )
    live = live_refs_problem(top, remote, {name: tip, default: default_sha})
    if live is not None:
        raise RejectRefusedError(live)
    prs = branch_prs(runner, repository, name)
    pr_number = retire_pr(prs, tip)
    review_evidence = open_review_evidence(runner, repository, prs)
    refuse_open_base_prs(runner, repository, name)
    return RemoteSubject(
        remote=remote,
        name=name,
        tip=tip,
        default=default,
        default_ref=default_ref,
        default_sha=default_sha,
        pr_number=pr_number,
        top=top,
        repository=repository,
        open_prs=open_pr_numbers(prs),
        review_evidence=review_evidence,
    )


def issue_remote_requests(
    repo: Path,
    branches: BranchesConfig,
    default: str,
    name: str,
    route: RejectRoute,
    runner: GhRunner,
    *,
    reasons: str,
) -> tuple[RemoteSubject, list[IssuedRequest]]:
    """Check the subject, then admit a remote-scope review and store its requests.

    ``reasons`` is the requester's vote 1 (:func:`branch_reject.clean_reasons`)."""
    subject = check_subject(repo, branches, default, name, runner)
    scoped = replace(route, default_ref=subject.default_ref)
    issued = issue_requests(
        subject.top,
        name,
        scoped,
        reasons=reasons,
        remote=subject.remote,
        pr_number=subject.pr_number,
        retire=subject.pr_number is None,
        decider_required=subject.review_evidence,
    )
    if issued[0].request.tip != subject.tip:
        raise RejectError(f"`{subject.remote}/{name}` moved while it was reviewed; run again")
    return subject, issued


class RejectPushFailedError(RejectRefusedError):
    """Every vote was in and the delete was attempted; the leased push itself failed.

    Distinct from a refusal by the route: nothing about the votes was wrong.
    """


@dataclass(frozen=True)
class RemoteRemoval:
    """A remote branch the route deleted, with the reasons its removal was voted on."""

    remote: str
    name: str
    tip: str
    pr_number: int | None
    reasons: str
    closed_prs: tuple[int, ...] = ()
    pr_failures: tuple[str, ...] = ()


def _fenced(text: str) -> str:
    """``text`` in a code fence no backtick run inside it can end, so `@name` never pings."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}\n{text}\n{fence}"


def _votes_comment(approval: RemovalApproval) -> str:
    """The comment an open pull request is closed with: the votes that ended its branch."""
    voters = ", ".join(
        f"{v.reviewer.agent_id} ({', '.join(v.reviewer.models)})" for v in approval.verdicts
    )
    decided = any(v.vote == VOTE_DECIDE for v in approval.verdicts)
    outcome = (
        f"The decider ({voters}) answered remove in the final vote."
        if decided
        else f"The defender ({voters}) conceded it could make no case for keeping the work."
    )
    return (
        f"Closed by the hooks daemon: branch `{approval.branch}` at {approval.tip[:12]} "
        f"was removed by vote. {outcome} Requester's reasons:\n\n{_fenced(approval.reasons)}"
    )


def _close_prs_after_delete(
    runner: GhRunner, subject: RemoteSubject, approval: RemovalApproval
) -> PrCloseOutcome:
    """Re-list the open pull requests NOW, then close them; never raises.

    The branch is already gone, so a gh failure is reported, not refused.
    """
    try:
        numbers = open_pr_numbers(branch_prs(runner, subject.repository, subject.name))
    except RejectRefusedError as exc:
        return PrCloseOutcome(failures=(f"open pull requests could not be listed: {exc}",))
    return close_open_prs(runner, subject.repository, numbers, _votes_comment(approval))


def check_rejected_remote(
    repo: Path,
    branches: BranchesConfig,
    default: str,
    name: str,
    route: RejectRoute,
    runner: GhRunner,
) -> tuple[RemoteSubject, RejectRoute, RemovalApproval]:
    """Every precondition of :func:`delete_rejected_remote`, with nothing deleted or recorded.

    :func:`check_subject` then :func:`approve_removal`: raises what the delete would raise
    before it writes the ledger. A dry run calls this alone.
    """
    subject = check_subject(repo, branches, default, name, runner)
    scoped = replace(route, default_ref=subject.default_ref)
    approval = approve_removal(
        subject.top,
        name,
        subject.tip,
        scoped,
        default_ref=subject.default_ref,
        remote=subject.remote,
        decider_required=subject.review_evidence,
    )
    return subject, scoped, approval


def delete_rejected_remote(
    repo: Path,
    branches: BranchesConfig,
    default: str,
    name: str,
    route: RejectRoute,
    runner: GhRunner,
) -> RemoteRemoval:
    """Re-check everything, then delete ``<remote>/<name>`` under a lease on the judged tip.

    In order: :func:`check_subject` (the PR state, the open review comments, the
    seat and the live tips, re-read now);
    :func:`approve_removal` with verdicts of exactly this remote scope and tip;
    :func:`record_removal` (the ledger line and the
    exclusive single-use claim, before git); then the leased push. A git refusal is
    recorded with :func:`record_git_refusal` and raised as RejectRefusedError, with no
    pull request touched. Only after the delete are the open pull requests re-listed
    and closed, best effort; RemoteRemoval reports the closed and the failed ones.
    """
    subject, scoped, approval = check_rejected_remote(repo, branches, default, name, route, runner)
    line = record_removal(approval, scoped)
    gone, refusals = push_leased_deletes(subject.top, subject.remote, {name: approval.tip})
    if name not in gone:
        detail = "; ".join(refusals) or "git refused the remote delete"
        try:
            record_git_refusal(line, detail, scoped)
        except RejectError as exc:
            raise RejectError(
                f"{detail}; AND the git-refused line could not be appended ({exc}); the "
                f"ledger {route.ledger_path} wrongly records this branch as removed"
            ) from exc
        raise RejectPushFailedError(f"{detail}; the ledger records the refusal")
    outcome = _close_prs_after_delete(runner, subject, approval)
    return RemoteRemoval(
        remote=subject.remote,
        name=name,
        tip=approval.tip,
        pr_number=subject.pr_number,
        reasons=approval.reasons,
        closed_prs=outcome.closed,
        pr_failures=outcome.failures,
    )


_HOUR_SECONDS: Final[float] = 3600.0


def remote_retirements(ledger_path: Path, *, now: float, hours: int) -> list[LedgerLine]:
    """Every REMOTE removal in the last ``hours`` that git did not refuse (Plan 00637).

    The daily report's source: read from the ledger with :func:`read_ledger`, so a
    git-refused attempt is not listed and a damaged ledger raises RejectError.
    """
    since = now - hours * _HOUR_SECONDS
    return [
        line for line in read_ledger(ledger_path) if line.remote and since <= line.removed_at <= now
    ]


def retirement_line(line: LedgerLine) -> str:
    """One daily-report line: branch, tip, verdict ids, reviewers and the reasons."""
    ids, models = line.reviewer_agent_ids, line.reviewer_models
    shared = min(len(ids), len(models))
    parts = [
        f"{agent} ({model})" for agent, model in zip(ids[:shared], models[:shared], strict=True)
    ]
    parts += [f"{agent} (model unrecorded)" for agent in ids[shared:]]
    parts += [f"(reviewer id unrecorded) ({model})" for model in models[shared:]]
    reviewers = ", ".join(parts)
    if len(ids) != len(models):
        reviewers += f" [MISMATCH: {len(ids)} reviewer ids but {len(models)} models]"
    return (
        f"RETIRED {line.remote}/{line.branch} at {line.tip[:12]}: verdict "
        f"{', '.join(line.verdict_ids)}; reviewer {reviewers}; reasons: {line.reasons or '(none recorded)'}"
    )


__all__ = [
    "PR_PAGE_LIMIT",
    "REVIEW_THREAD_PAGE_LIMIT",
    "BranchPr",
    "PrCloseOutcome",
    "RemoteRemoval",
    "RemoteSubject",
    "branch_prs",
    "check_rejected_remote",
    "check_subject",
    "close_open_prs",
    "configured_repository",
    "delete_rejected_remote",
    "issue_remote_requests",
    "open_pr_numbers",
    "open_review_evidence",
    "open_review_threads",
    "parse_branch_prs",
    "pr_runner",
    "refuse_open_base_prs",
    "remote_retirements",
    "repository_slug",
    "retire_pr",
    "retirement_line",
]
