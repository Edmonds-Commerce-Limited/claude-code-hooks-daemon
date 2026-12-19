"""A7: every branch-hygiene refusal names a fix that loses nothing and publishes nothing.

One row per refusal. Each provokes the refusal on a throwaway repository with a bare
remote, where ``work`` is UNPUBLISHED and holds unmerged commits, and checks the text the
refusal gives the agent. The table is compared with the rule registry, so a new
``R-BRANCH-*`` rule ID with no row (and no recorded reason it needs none) fails here.
"""

from __future__ import annotations

import re
import shlex
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import (
    BranchesConfig,
    BranchMergedConfig,
    BranchParkedConfig,
    BranchWipConfig,
)
from claude_code_hooks_daemon.constants.branch_guard import REASONS_ARGUMENT
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import branch_inventory
from claude_code_hooks_daemon.core import branch_stop_gate as gate
from claude_code_hooks_daemon.core.branch_creation import creation_report
from claude_code_hooks_daemon.core.branch_inventory import build_inventory
from claude_code_hooks_daemon.core.branch_keep import KEEP_NOTES_REF
from claude_code_hooks_daemon.core.branch_removal_request import FiledRemoval, RemovalNotFiled
from claude_code_hooks_daemon.core.branch_stop_gate import decide_stop
from claude_code_hooks_daemon.core.branch_sweep import (
    remote_agent_orphans,
    render_report,
    report_json,
    session_summary,
)
from claude_code_hooks_daemon.daemon import cli
from claude_code_hooks_daemon.daemon.cli import apply_global_project_root, build_parser
from claude_code_hooks_daemon.handlers.pre_tool_use.branch_creation_guard import (
    BranchCreationGuardHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler
from claude_code_hooks_daemon.handlers.stop.branch_stop_guard import BranchStopGuardHandler
from claude_code_hooks_daemon.handlers.subagent_stop.branch_subagent_stop_guard import (
    BranchSubagentStopGuardHandler,
)
from claude_code_hooks_daemon.utils.teamchat_seat import (
    ProbeReason,
    RoleKind,
    SeatContext,
    SeatState,
    TeamSeat,
)
from tests.support.git_fixtures import content_tree
from tests.unit.core.test_branch_stop_guard_removal import AGENT, SESSION, _git, _work, repo

__all__ = ["repo"]

Row = Callable[[Path, Path, pytest.MonkeyPatch], list[str]]

#: A fix must name at least one of these: the merge, the no-value vote, or a proven delete.
_LOCAL_ROUTES = ("git merge --no-ff", "branch-reject request", "delete-branch")

#: 400 days: past every dormancy stage.
_AGE_SECONDS = 400 * 86400

#: What a fix line must never contain while the branch is unpublished and unmerged:
#: a push (it publishes, or deletes a remote ref), a force delete, a forced or hard
#: history change.
_FORBIDDEN = {
    "a push": re.compile(r"\bgit\s+(?:-C\s+\S+\s+)?push\b"),
    "push wording": re.compile(r"\bpush(?:ing)?\b(?!\s+remote)", re.IGNORECASE),
    "a force branch delete": re.compile(r"\bgit\b[^\n`]*\bbranch\s+-[a-zA-Z]*D"),
    "a forced command": re.compile(r"--force(?![-\w])"),
    "a hard reset": re.compile(r"\breset\s+--hard\b"),
    "a ref delete": re.compile(r"\bupdate-ref\s+-d\b"),
}

#: The _FORBIDDEN entries about a push; destructive_git's refusals name the push they refuse.
_PUSH_CHECKS = frozenset({"a push", "push wording"})

#: Branch-hygiene rules that are not a refusal to lose or publish an unmerged branch.
_NO_ROW_NEEDED = {
    RuleID.BRANCH_SINGLE_BRANCH_MODE: "refuses a branch creation; the fix is commit on the default",
    RuleID.BRANCH_REJECT_DISPATCH: "gates a reviewer dispatch, not a branch's loss or publication",
    RuleID.BRANCH_RESCUE_CAP: "refuses a staged-only rescue creation past the cap; the fix is land or vote",
}


def _registry_branch_rules() -> set[str]:
    """Every ``R-BRANCH-*`` member of the RuleID registry."""
    return {
        value
        for value in vars(RuleID).values()
        if isinstance(value, str) and value.startswith("R-BRANCH-")
    }


def _git_input(repo: Path, stdin: str, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, input=stdin
    ).stdout


def _unpublished_work(repo: Path, tmp_path: Path) -> None:
    """``work`` (unmerged, never pushed), plus a parked and a merged branch for the pools."""
    _work(repo, "work", creator=f"{SESSION}:{AGENT}")
    _work(repo, "work2", creator=f"{SESSION}:{AGENT}")
    # `held` carries a file main lacks, so deleting it would lose content, not just a label.
    blob = _git_input(repo, "held work\n", "hash-object", "-w", "--stdin").strip()
    tree = _git_input(repo, f"100644 blob {blob}\theld.txt\n", "mktree").strip()
    main = _git(repo, "rev-parse", "main").strip()
    unique = _git(repo, "commit-tree", tree, "-p", main, "-m", "held work").strip()
    parked = _git(
        repo,
        "commit-tree",
        tree,
        "-p",
        unique,
        "-m",
        "park\n\nParked-Reason: waiting\nParked-By: t\n",
    ).strip()
    _git(repo, "update-ref", "refs/heads/held", parked)
    _git(repo, "update-ref", "refs/heads/done", main)
    _git(repo, "commit", "-q", "--allow-empty", "-m", "main moves on")
    assert _git(repo, "ls-remote", "--heads", "origin", "work").strip() == ""


def _creation_texts(rule_id: str) -> Row:
    def row(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
        _unpublished_work(repo, tmp_path)
        config = BranchesConfig(
            wip=BranchWipConfig(cap=1, mode="block", creation_grace=0),
            parked=BranchParkedConfig(cap=1),
            merged=BranchMergedConfig(cap=1),
        )
        # Age the repository so `work` is dormant (and contained nowhere), as it is
        # after months idle, rather than live.
        later = time.time() + _AGE_SECONDS
        inventory = build_inventory(repo, config, now=later, cache_path=None)
        labels = {
            str(entry["name"]): {
                "group": entry.get("group"),
                "action": entry.get("action"),
                "stage": entry.get("dormancy_stage"),
                "stale": "true" if entry.get("stale") else None,
                "local_tip": entry.get("local_tip"),
                "remote_tip": entry.get("remote_tip"),
            }
            for entry in report_json(inventory, cap=1, config=config)["branches"]
        }
        report = creation_report(repo, config, "fresh", labels=labels, now=later)
        texts = [
            "\n".join((*section.lines, *section.fixes))
            for section in report.sections
            if section.rule_id == rule_id
        ]
        assert texts, f"{rule_id} gave no section: {[s.rule_id for s in report.sections]}"
        guard = BranchCreationGuardHandler()
        texts.extend(
            f"{rule.fix}\n{rule.blocked}" for rule in guard.get_rules() if rule.rule_id == rule_id
        )
        return texts

    return row


def _stop_text(agent: str | None) -> Row:
    def row(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
        def refuse(*_args: object, **_kwargs: object) -> FiledRemoval:
            raise RemovalNotFiled("the no-value route is unavailable here")

        monkeypatch.setattr(gate, "file_removal", refuse)
        _work(repo, "work", creator=f"{SESSION}:{agent or ''}")
        decision = decide_stop(
            repo,
            BranchesConfig(),
            tmp_path / "untracked",
            session_id=SESSION,
            agent_id=agent,
            handoff=False,
            now=time.time(),
        )
        assert decision.reason is not None
        return [decision.reason]

    return row


def _destructive_text(command: str) -> Row:
    def row(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
        _work(repo, "work", creator=None)
        hook_input: dict[str, Any] = {
            "tool_name": "Bash",
            "tool_input": {"command": command},
            "cwd": str(repo),
        }
        result = DestructiveGitHandler().handle(hook_input)
        assert result.reason is not None
        return [_without_the_refused_command(result.reason)]

    return row


#: The commands a denial quotes to name what it refused; they are not fix lines.
_REFUSED_COMMANDS = (
    "`git push --delete <name>` / `git push <remote> :<name>`",
    "`git branch -D` / `git update-ref -d refs/heads/<name>`",
)


def _without_the_refused_command(reason: str) -> str:
    """The reason less its header line and the quoted refused command."""
    body = "\n".join(reason.splitlines()[1:])
    for refused in _REFUSED_COMMANDS:
        body = body.replace(refused, "")
    return body


def _session_start_text(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    _unpublished_work(repo, tmp_path)
    config = BranchesConfig()
    inventory = build_inventory(repo, config, now=time.time() + _AGE_SECONDS, cache_path=None)
    # A remote-only agent branch with no creator record: the orphan's fix line runs here too.
    # It holds a commit of its own, so `work` stays contained nowhere.
    tree = content_tree(repo, _git(repo, "rev-parse", "main^{tree}").strip())
    main = _git(repo, "rev-parse", "main").strip()
    tip = _git(repo, "commit-tree", tree, "-p", main, "-m", "orphan work").strip()
    _git(repo, "push", "-q", "origin", f"{tip}:refs/heads/agent-orphan")
    inventory = build_inventory(repo, config, now=time.time() + _AGE_SECONDS, cache_path=None)
    orphans = remote_agent_orphans(repo, inventory)
    assert [r.name for r in orphans] == ["agent-orphan"]
    lines = session_summary(inventory, config, cap=1, new_session=True, orphans=orphans)
    lines.extend(render_report(inventory, config, cap=1, orphans=orphans))
    assert any("CONTAINED NOWHERE: work " in line for line in lines)
    assert any("branch-reject request agent-orphan --remote-only --reasons" in x for x in lines)
    return ["\n".join(lines)]


#: The table: refusal -> provoker returning the text that carries its fix lines.
ROWS: dict[str, Row] = {
    RuleID.BRANCH_WIP_CAP: _creation_texts(RuleID.BRANCH_WIP_CAP),
    RuleID.BRANCH_DORMANT: _creation_texts(RuleID.BRANCH_DORMANT),
    RuleID.BRANCH_PARKED_POOL: _creation_texts(RuleID.BRANCH_PARKED_POOL),
    RuleID.BRANCH_MERGED_POOL: _creation_texts(RuleID.BRANCH_MERGED_POOL),
    RuleID.BRANCH_STOP_GUARD: _stop_text(None),
    RuleID.BRANCH_SUBAGENT_STOP_GUARD: _stop_text(AGENT),
    RuleID.GIT_PUSH_DELETE_REMOTE: _destructive_text("git push origin --delete work"),
    RuleID.GIT_BRANCH_FORCE_DELETE: _destructive_text("git branch -D work"),
    "session-start": _session_start_text,
}


#: The destructive_git rules that guard a branch's deletion, local or remote. They are listed
#: by hand because destructive_git also carries rules for resets, stashes and worktrees that
#: are not branch hygiene; the test below checks each is still a rule that handler declares.
_DESTRUCTIVE_BRANCH_RULES = frozenset(
    {RuleID.GIT_BRANCH_FORCE_DELETE, RuleID.GIT_PUSH_DELETE_REMOTE}
)


def _declared_rule_ids(handler: Any) -> set[str]:
    return {rule.rule_id for rule in handler.get_rules()}


#: Every rule ID of the branch-hygiene handlers. It is DERIVED from what each handler
#: declares (``get_rules``), so a rule added to branch_creation_guard, branch_stop_guard or
#: branch_subagent_stop_guard appears here with no edit, and fails the test until it has a row
#: in ROWS or a reason in _NO_ROW_NEEDED. The prefix of the ID plays no part.
BRANCH_HYGIENE_RULES: frozenset[str] = frozenset(
    _declared_rule_ids(BranchCreationGuardHandler())
    | _declared_rule_ids(BranchStopGuardHandler())
    | _declared_rule_ids(BranchSubagentStopGuardHandler())
    | _DESTRUCTIVE_BRANCH_RULES
)


def test_every_branch_hygiene_rule_has_a_row() -> None:
    rows = {rule for rule in ROWS if rule.startswith("R-")}
    missing = BRANCH_HYGIENE_RULES - rows - set(_NO_ROW_NEEDED)
    assert not missing, f"branch-hygiene rule IDs with no A7 row: {sorted(missing)}"
    stale = rows - BRANCH_HYGIENE_RULES
    assert not stale, f"rows for rule IDs no branch-hygiene handler declares: {sorted(stale)}"


def test_every_registry_branch_rule_has_a_row_or_a_reason() -> None:
    registry = _registry_branch_rules()
    assert registry, "the RuleID registry holds no R-BRANCH-* rule"
    rows = {rule for rule in ROWS if rule.startswith("R-")}
    unaccounted = registry - rows - set(_NO_ROW_NEEDED)
    assert not unaccounted, f"R-BRANCH-* rule IDs with no A7 row or reason: {sorted(unaccounted)}"
    unknown = (rows | set(_NO_ROW_NEEDED)) - registry - _DESTRUCTIVE_BRANCH_RULES
    assert not unknown, f"rows or exemptions naming no registry rule: {sorted(unknown)}"


def test_the_destructive_branch_rules_are_declared_by_destructive_git() -> None:
    declared = _declared_rule_ids(DestructiveGitHandler())
    assert _DESTRUCTIVE_BRANCH_RULES <= declared


@pytest.mark.parametrize("rule_id", sorted(ROWS))
def test_the_fix_loses_nothing_and_publishes_nothing(
    rule_id: str, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    texts = ROWS[rule_id](repo, tmp_path, monkeypatch)
    joined = "\n".join(texts)
    assert any(route in joined for route in _LOCAL_ROUTES), f"{rule_id} names no local route"
    for text in texts:
        for what, pattern in _FORBIDDEN.items():
            if rule_id in _DESTRUCTIVE_BRANCH_RULES and what in _PUSH_CHECKS:
                continue  # a refusal names the typed push it refuses; it never offers it
            assert not pattern.search(text), f"{rule_id} offers {what}:\n{text}"
    assert (
        subprocess.run(
            ["git", "-C", str(repo), "ls-remote", "--heads", "origin", "work"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        == ""
    )


# --- running the fix lines ---------------------------------------------------------------

#: A daemon route in a refusal: ``[path/]hooks-daemon <verb> <arguments>``, up to the end of
#: the line, a backtick, a semicolon or a parenthesis.
_DAEMON_ROUTE = re.compile(
    r"(?:\S*/)?hooks-daemon (branch-park|delete-branch|branch-reject request|branch-sweep"
    r"|branch-keep)([^`;()\n]*)"
)

#: A git command in a refusal, up to the same terminators.
_GIT_ROUTE = re.compile(
    r"(?<![\w-])git ((?:merge|switch|checkout|branch|tag|fetch|rebase|update-ref|reset|push)"
    r"\b[^`;()\n]*)"
)

#: What an elided argument (``--reason ...``) is run with.
_REASON = "waiting-on-review"

#: What the vote's ``--reasons '<why it holds no value>'`` placeholder is run with.
_VOTE = "--reasons 'superseded by other work'"

#: A printed vote line names its reason: ``branch-reject request <name> ... --reasons ...``.
_VOTE_LINE = re.compile(r"branch-reject request (?![-`])[^`\n;)]+")

#: Routes this harness skips because they need a forge or a human, with why. None does: a
#: vote (`branch-reject request`) is admitted and stored in-process, and a human-approved
#: remote delete (`--approval`) is never named by a refusal for an unpublished branch. The
#: test asserts this is empty, so a skip has to be added here, with its reason, on purpose.
SKIPPED_ROUTES: dict[str, str] = {}

#: (rule, route) pairs whose non-zero exit is the expected refusal on this repository, with
#: why. Such a route is still checked to have lost and published nothing; every other daemon
#: route must exit 0.
#: The seat following the fix lines: a worker in one team, so it may vote on its own branches and
#: on branches with no creator record, never on a branch recorded to another seat.
_WORKER_SEAT = SeatContext(
    SeatState.RESOLVED, ProbeReason.RESOLVED, (TeamSeat("t", RoleKind.DECLARED, "worker"),)
)


class _FixedSeat:
    """A seat resolver that always answers with one seat."""

    def __init__(self, seat: SeatContext) -> None:
        self.seat = seat

    def resolve(self, signals: object) -> SeatContext:
        return self.seat


_NO_REVIEWER_VERDICT = "unmerged content, and no reviewer verdict is on file: the delete refuses"
_NOT_THE_CREATOR = "the seat is not the branch's creator, so it may not request its removal"
_NEVER_PUBLISHED = "the branch was never published, so the remote has nothing to delete"
EXPECTED_REFUSALS: dict[tuple[str, str], str] = {
    (
        RuleID.GIT_PUSH_DELETE_REMOTE,
        "hooks-daemon delete-branch --remote-only work",
    ): _NEVER_PUBLISHED,
    (RuleID.BRANCH_DORMANT, "hooks-daemon delete-branch work"): _NO_REVIEWER_VERDICT,
    (RuleID.GIT_BRANCH_FORCE_DELETE, "hooks-daemon delete-branch work"): _NO_REVIEWER_VERDICT,
    (RuleID.BRANCH_DORMANT, "hooks-daemon delete-branch work2"): _NO_REVIEWER_VERDICT,
    (RuleID.BRANCH_PARKED_POOL, "hooks-daemon delete-branch held"): _NO_REVIEWER_VERDICT,
    (
        RuleID.GIT_BRANCH_FORCE_DELETE,
        "hooks-daemon branch-reject request work --reasons superseded by other work",
    ): _NOT_THE_CREATOR,
    (
        "session-start",
        "hooks-daemon branch-reject request agent-orphan --remote-only "
        "--reasons superseded by other work",
    ): "the test remote is a local path, so no pull request state can be read for it",
}


@dataclass(frozen=True)
class Route:
    """One actionable line of a refusal: a git command or a daemon CLI route."""

    kind: str  # "git" or the daemon verb, e.g. "branch-park"
    argv: tuple[str, ...]

    def __str__(self) -> str:
        return " ".join(("git" if self.kind == "git" else "hooks-daemon", *self.argv))


def extract_routes(texts: list[str]) -> list[Route]:
    """The concrete, runnable routes the texts name, de-duplicated, in order of appearance."""
    routes: list[Route] = []
    for text in texts:
        found: list[tuple[int, Route]] = []
        for match in _DAEMON_ROUTE.finditer(text):
            # The two placeholders a person fills in: the park reason and the vote's reason.
            arguments = match.group(2).replace("...", _REASON).replace(REASONS_ARGUMENT, _VOTE)
            if "<" in arguments:
                continue  # a placeholder (`<name>`): a pattern, not a command
            verb = match.group(1)
            found.append((match.start(), Route(verb, tuple(shlex.split(f"{verb} {arguments}")))))
        for match in _GIT_ROUTE.finditer(text):
            git_words = tuple(shlex.split(match.group(1)))
            if "<" in match.group(1) or git_words[-1].startswith("-"):
                continue  # a placeholder, or a bare option with no operand
            found.append((match.start(), Route("git", git_words)))
        for _, route in sorted(found, key=lambda item: item[0]):
            if route not in routes:
                routes.append(route)
    return routes


def _run_order(route: Route) -> int:
    """Votes, parks and keeps first, then deletes, then merges, so each sees its branch.

    A merge makes a branch ``merged`` and a delete removes it; run first, either would
    leave the routes after it nothing unmerged to act on.
    """
    if route.kind == "git":
        return 2
    return 1 if route.kind == "delete-branch" or "--apply" in route.argv else 0


def _ref_tips(repo: Path) -> dict[str, str]:
    out = _git(repo, "for-each-ref", "--format=%(refname) %(objectname)")
    return dict(line.split(" ", 1) for line in out.splitlines())


def _reachable(repo: Path) -> set[str]:
    return set(_git(repo, "rev-list", "--all").split())


def _is_ancestor(repo: Path, old: str, new: str) -> bool:
    return (
        subprocess.run(
            ["git", "-C", str(repo), "merge-base", "--is-ancestor", old, new], check=False
        ).returncode
        == 0
    )


def run_route(repo: Path, route: Route) -> int:
    """Run one route in ``repo``: git directly, a daemon route in-process through its CLI."""
    if route.kind == "git":
        return subprocess.run(
            ["git", "-C", str(repo), *route.argv], check=False, capture_output=True
        ).returncode
    parser = build_parser()
    args = apply_global_project_root(parser.parse_args(["--project-root", str(repo), *route.argv]))
    return int(args.func(args))


def _run_at_the_reports_clock(patch: pytest.MonkeyPatch) -> None:
    """Make the CLI's inventory read the clock the refusal's report was aged to.

    The refusals are provoked 400 days on; ``branch-keep`` builds its own inventory at real
    time, where a merged branch is still ``live`` and not yet ``merged``.
    """
    real = branch_inventory.build_inventory

    def aged(repo: Path, config: BranchesConfig, **kwargs: Any) -> Any:
        kwargs.setdefault("now", time.time() + _AGE_SECONDS)
        return real(repo, config, **kwargs)

    patch.setattr(branch_inventory, "build_inventory", aged)


def _run_and_check(repo: Path, remote: Path, route: Route) -> int:
    """Run ``route`` and assert it lost no work, published nothing and moved no ref back."""
    # A keep is a note on a branch's tip, pushed so every clone sees it: that note ref is the
    # one remote ref `branch-keep` is meant to publish. It carries no branch and no commit
    # of the kept branch's, so every other remote ref must still be untouched.
    published = (KEEP_NOTES_REF,) if route.kind == "branch-keep" else ()

    def remote_refs() -> dict[str, str]:
        return {k: v for k, v in _ref_tips(remote).items() if k not in published}

    remote_before = remote_refs()
    refs_before = _ref_tips(repo)
    commits_before = _reachable(repo)
    code = run_route(repo, route)
    assert remote_refs() == remote_before, f"`{route}` changed the remote's refs"
    lost = commits_before - _reachable(repo)
    assert not lost, f"`{route}` left commits reachable from no ref: {sorted(lost)}"
    refs_after = _ref_tips(repo)
    for name, old in refs_before.items():
        new = refs_after.get(name)
        if new is not None and new != old:
            assert _is_ancestor(repo, old, new), f"`{route}` moved {name} backwards or sideways"
    return code


def _routes_of(
    rule_id: str, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> list[Route]:
    (repo / ".claude" / "hooks-daemon").mkdir(parents=True, exist_ok=True)
    return extract_routes(ROWS[rule_id](repo, tmp_path, monkeypatch))


@pytest.mark.parametrize("rule_id", sorted(ROWS))
def test_every_printed_vote_line_names_its_reasons(
    rule_id: str, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``branch-reject request`` requires ``--reasons``: a line printed without it fails."""
    joined = "\n".join(ROWS[rule_id](repo, tmp_path, monkeypatch))
    lines = [m.group(0) for m in _VOTE_LINE.finditer(joined)]
    assert lines, f"{rule_id} prints no vote line"
    for line in lines:
        assert REASONS_ARGUMENT in line, f"{rule_id} prints `{line}` without --reasons"


@pytest.mark.parametrize("rule_id", sorted(ROWS))
def test_running_each_fix_line_loses_nothing_and_publishes_nothing(
    rule_id: str, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The agent that created `work` is the one following its refusal, from a worker seat:
    # pinned, because with no team at all any session may file a removal request, so the
    # creator rule in EXPECTED_REFUSALS would otherwise depend on the host running the test.
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SESSION)
    monkeypatch.setattr(cli, "_requester_seat_resolver", lambda repo: _FixedSeat(_WORKER_SEAT))
    routes = sorted(_routes_of(rule_id, repo, tmp_path, monkeypatch), key=_run_order)
    assert routes, f"{rule_id} names no runnable route"
    remote = tmp_path / "remote.git"
    assert not SKIPPED_ROUTES, "a skipped route needs a forge or a human; name it with its reason"
    for route in routes:
        with monkeypatch.context() as clock:
            if route.kind == "branch-keep":
                _run_at_the_reports_clock(clock)
            code = _run_and_check(repo, remote, route)
        if route.kind == "git" and route.argv[:2] != ("merge", "--no-ff"):
            continue  # a plain git command's exit is not a daemon route's promise
        why = EXPECTED_REFUSALS.get((rule_id, str(route)))
        if why is not None:
            assert code != 0, f"`{route}` was expected to refuse: {why}"
        else:
            assert code == 0, f"`{route}` failed with exit {code}"
