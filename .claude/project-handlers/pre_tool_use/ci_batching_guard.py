"""CiBatchingGuardHandler - one batch, one push, one CI run (Plan 00653).

PROJECT-SPECIFIC, dogfooded here before any promotion to a library handler.
CLAUDE/QA.md ("The Batched Integration Gate") already says to merge ready
branches `--no-ff` into ONE integration branch and push it once. A rule stated
in prose and enforced by nothing got broken: one day carried about twenty
per-ticket pull requests, each with its own full CI run, and follow-up pushes
re-ran CI on them again (evidence in the plan folder).

What it does, on a Bash command:

* `gh pr create` whose head is not `batch/*` or `release/*`, aimed at `main`:
  DENY, with the merge to run instead. Two modes, chosen by `mode:` in the
  settings file beside this module: `conditional` (the default) denies only
  while another non-release pull request to `main` has CI queued or in
  progress, and names it and the open `batch/*` one if there is one;
  `unconditional` denies always, with no `gh` call. An invalid settings file
  falls back to `conditional` with a visible warning and notice. A pull request
  CI would run only its docs tier for (every changed path markdown, by the
  workflow's own classifier) is allowed in both modes; a check QUEUED longer
  than `QUEUED_STALE_SECONDS` is a stuck queue and does not count as busy.
* `git push` to a branch with an open pull request to `main` (not `batch/*` or
  `release/*`): ADVISE that each push is a full CI run, so batch the fixes.

A trailing shell comment `# ci-urgent: <specific reason>` lets a genuine hotfix
through; it is logged with a `CI-URGENT` line.

Cost: `matches` reads only the command text, and never calls `gh`. `handle`
then asks `gh` once, with a short timeout, through the shared 60-second answer
cache. This is a throughput guard, not a safety guard, so it fails OPEN: an
unreachable or unreadable `gh` allows with an advisory, and the failure is
remembered briefly so an offline machine does not pay the timeout every call.

Known limits: this guards against careless per-ticket PRs, it is not an
adversary boundary. Deliberately not recognised: the `function` keyword form
(`function f { gh pr create; }; f`), `exec gh pr create`, `xargs gh pr create`
and `coproc gh pr create`. A `# ci-urgent:` after a heredoc terminator on the
same line is accepted, although bash treats that line as heredoc body.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import yaml

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core import AcceptanceTest, GatingResult, TestType
from claude_code_hooks_daemon.core.branch_block import cached_gh
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.hook_result import Decision
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.utils.command_evasion import SHELL_RESERVED_COMMAND_PREFIXES
from claude_code_hooks_daemon.utils.escape_hatch import is_acceptable_reason
from claude_code_hooks_daemon.utils.git_commit_parsing import (
    GitInvocation,
    SimpleCommand,
    is_assignment_word,
    simple_commands,
)
from claude_code_hooks_daemon.utils.git_invocation_directory import (
    invocation_directory,
    placement_problem,
)
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.git_sync import current_branch
from claude_code_hooks_daemon.utils.github_issue_validity import (
    GhError,
    GhRunner,
    make_gh_runner,
)
from claude_code_hooks_daemon.utils.heredoc_operators import COMMENT_PRECEDERS
from claude_code_hooks_daemon.utils.shell_segmentation import (
    peel_command_wrappers,
    split_unquoted_spans,
)
from claude_code_hooks_daemon.utils.unknown_verdict import unknown_verdict_allow

logger = logging.getLogger(__name__)

RULE_ID: Final[str] = "R-CI-BATCH-PR-CREATE"
_GUARD: Final[str] = "ci_batching_guard"
_QA_DOC: Final[str] = 'CLAUDE/QA.md, "The Batched Integration Gate"'

_RULE: Final[Rule] = Rule(
    rule_id=RULE_ID,
    blocked=(
        "`gh pr create` to main for a branch that is not `batch/*` or `release/*`: "
        "always in `unconditional` mode, and in `conditional` mode (the default) while "
        "another pull request to main has CI queued or in progress"
    ),
    why=(
        "Every per-ticket pull request, and every push to it, is a full CI run; parallel "
        "runs queue behind each other and re-pushes cancel and restart them"
    ),
    fix=(
        "Merge the branch `--no-ff` into the open `batch/*` integration branch and push "
        f"that once ({_QA_DOC}); a genuine hotfix appends `# ci-urgent: <reason>`"
    ),
    verbose=(
        "CLAUDE/QA.md batches CI: merge ready branches --no-ff into ONE integration\n"
        "branch (batch/<version>), then one push and one CI run. Opening a pull request\n"
        "per ticket multiplies the runs. A genuine hotfix that cannot wait appends a\n"
        "trailing `# ci-urgent: <specific reason>` comment, which is allowed and logged."
    ),
)

_MAIN: Final[str] = "main"
#: Heads that ARE the batched shape, so never judged.
_EXEMPT_PREFIXES: Final[tuple[str, ...]] = ("batch/", "release/")
_BATCH_PREFIX: Final[str] = "batch/"
_RELEASE_PREFIX: Final[str] = "release/"
_HEADS_PREFIX: Final[str] = "refs/heads/"

#: How long one `gh` lookup may hold up a Bash call.
GH_TIMEOUT_SECONDS: Final[float] = 3.0
#: How long a failed lookup is remembered before `gh` is asked again.
FAILURE_MEMORY_SECONDS: Final[float] = 60.0
#: The most busy pull requests a deny names.
_MAX_NAMED: Final[int] = 3

#: Check-run statuses and status-context states that mean CI is genuinely running
#: or queued for a runner. EXPECTED (a required check that never reported), WAITING
#: and REQUESTED are deliberately absent: they can persist indefinitely on an
#: abandoned pull request, and counting them would deny every ticket PR with no
#: time limit. Excluding them is simpler and safer than a start-time bound.
_BUSY_STATES: Final[frozenset[str]] = frozenset({"QUEUED", "IN_PROGRESS", "PENDING"})
_QUEUED: Final[str] = "QUEUED"
#: A check QUEUED longer than this is a stuck queue (no runner will take it), not CI
#: that is about to run, so it stops counting as busy. A QUEUED check whose start
#: time is missing or unreadable keeps counting: its age cannot be told.
QUEUED_STALE_SECONDS: Final[float] = 3600.0
#: gh's placeholder for a time that never happened.
_NO_TIME_YEAR: Final[int] = 1

#: The workflow's own change classifier: a pull request it would run only the
#: narrow docs tier for is never denied, so the guard and CI cannot disagree.
_CLASSIFIER_PATH: Final[Path] = (
    Path(__file__).resolve().parents[3] / "scripts" / "ci" / "classify_changes.py"
)
_TIER_DOCS: Final[str] = "docs"
_DIFF_BASE: Final[str] = "origin/main"

#: The marker at the start of a trailing shell comment (see `_trailing_comment`).
_URGENT: Final[re.Pattern[str]] = re.compile(r"\A#\s*ci-urgent:(.*)\Z", re.DOTALL)

_REPO_ENV: Final[str] = "GH_REPO="
#: `gh pr new` is gh's alias of `gh pr create`.
_CREATE_SUBCOMMANDS: Final[frozenset[str]] = frozenset({"create", "new"})
#: Cheap text pre-filter for a `gh pr create|new`: whole words, so prose such as
#: "go through the news" is never parsed.
_GH_WORD: Final[re.Pattern[str]] = re.compile(r"\bgh\b")
_CREATE_WORD: Final[re.Pattern[str]] = re.compile(r"\b(?:create|new)\b")
#: Reserved words that stand before a command inside a compound command
#: (`then gh ...`, `{ gh ...`, `! gh ...`, `time gh ...`); never the command.
_RESERVED_PREFIXES: Final[frozenset[str]] = frozenset(SHELL_RESERVED_COMMAND_PREFIXES)
_TIME: Final[str] = "time"
_TIME_POSIX_FLAG: Final[str] = "-p"
_COMMENT: Final[str] = "#"
_NEWLINE: Final[str] = "\n"

#: `gh pr create --help`: the short flags that take a value, by long name.
_PR_CREATE_VALUED_SHORT: Final[dict[str, str]] = {
    "a": "assignee", "B": "base", "b": "body", "F": "body-file", "H": "head",
    "l": "label", "m": "milestone", "p": "project", "r": "reviewer", "t": "title",
    "T": "template", "R": "repo",
}  # fmt: skip
#: Every long flag that takes a value; any other flag is a boolean
#: (-d/--draft, -f/--fill, --fill-first, --fill-verbose, -w/--web, --dry-run,
#: --no-maintainer-edit, and -h/--help).
_PR_CREATE_VALUED_LONG: Final[frozenset[str]] = frozenset(
    {*_PR_CREATE_VALUED_SHORT.values(), "recover"}
)
_END_OF_FLAGS: Final[str] = "--"
_LOCAL_REMOTE_PREFIXES: Final[tuple[str, ...]] = ("/", ".", "file:")
_PUSH_VALUED: Final[frozenset[str]] = frozenset(
    {"-o", "--push-option", "--repo", "--receive-pack", "--exec"}
)
#: Push forms that move no single PR branch this guard can name.
_PUSH_SKIP_FLAGS: Final[frozenset[str]] = frozenset(
    {"--tags", "--all", "--mirror", "--delete", "-d"}
)

_PR_LIST_FIELDS: Final[str] = "number,headRefName,baseRefName,statusCheckRollup,updatedAt"
_PR_LIST_LIMIT: Final[str] = "100"


_CONDITIONAL: Final[str] = "conditional"
_UNCONDITIONAL: Final[str] = "unconditional"
_SETTINGS_PATH: Final[Path] = Path(__file__).with_name("ci_batching_guard.settings.yaml")


def _read_mode(path: Path) -> str:
    """The configured mode; a missing file or key is ``conditional``.

    Raises:
        ValueError: When the file is unreadable, not a mapping, carries a key other
            than ``mode``, or names an unknown mode.
    """
    if not path.exists():
        return _CONDITIONAL
    try:
        data = yaml.safe_load(path.read_text())
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"cannot be read: {exc}") from exc
    if data is None:
        return _CONDITIONAL
    if not isinstance(data, dict) or set(data) - {"mode"}:
        raise ValueError("must be a mapping with only the key `mode`")
    mode = data.get("mode", _CONDITIONAL)
    if mode not in (_CONDITIONAL, _UNCONDITIONAL):
        raise ValueError(f"mode must be `{_CONDITIONAL}` or `{_UNCONDITIONAL}`, got {mode!r}")
    return str(mode)


def _load_mode(path: Path) -> tuple[str, str | None]:
    """The mode to run, and the notice to show when the settings are invalid.

    An invalid settings file fails OPEN to the default ``conditional`` mode, so a
    typo can never deny every ticket PR. The problem is logged as a warning and
    returned as a notice that rides every command the guard judges.
    """
    try:
        return _read_mode(path), None
    except ValueError as exc:
        notice = (
            f"{_GUARD}: settings file {path} is invalid ({exc}); the guard is running "
            f"in the default `{_CONDITIONAL}` mode until it is fixed."
        )
        logger.warning(notice)
        return _CONDITIONAL, notice


@dataclass(frozen=True)
class _Intent:
    """One CI-triggering action a command takes: `create` a PR or `push` a branch."""

    kind: str
    branch: str | None
    directory: Path
    placed: bool = True


@dataclass(frozen=True)
class _OpenPr:
    number: int
    head: str
    base: str
    busy: bool


def _create_flags(argv: Sequence[str]) -> dict[str, str]:
    """The valued flags of a ``gh pr create`` argv, by long name; the last one wins.

    One walk, as gh's flag parser reads it: the word after every valued flag is
    its value (so ``--title -Rfoo`` sets the title, not the repository), short
    flags combine (``-dB dev``, ``-dBdev``, ``-dB=dev``) with the first valued one
    taking the rest of the word or the next word, and ``--`` ends the flags.
    """
    flags: dict[str, str] = {}
    index = 0
    while index < len(argv):
        word = argv[index]
        index += 1
        if word == _END_OF_FLAGS:
            break
        if word.startswith("--"):
            name, joined, attached = word[2:].partition("=")
            if name not in _PR_CREATE_VALUED_LONG:
                continue
            if joined:
                flags[name] = attached
            elif index < len(argv):
                flags[name] = argv[index]
                index += 1
        elif word.startswith("-") and word != "-":
            for position, letter in enumerate(word[1:], start=2):
                long_name = _PR_CREATE_VALUED_SHORT.get(letter)
                if long_name is None:
                    continue  # a boolean, or a letter gh would reject
                rest = word[position:]
                if rest:
                    flags[long_name] = rest.removeprefix("=")
                elif index < len(argv):
                    flags[long_name] = argv[index]
                    index += 1
                break
    return flags


def _repo_slug(value: str) -> str | None:
    """``owner/name`` (lowercase) from a repository spelling, or None.

    Reads a remote URL (``https://host/o/n(.git)``, ``ssh://git@host/o/n.git``,
    the scp-like ``git@host:o/n.git`` including host aliases such as
    ``github.com-lts:o/n.git``) and gh's ``--repo`` forms ``HOST/o/n`` and ``o/n``.
    """
    text = value.strip().removesuffix("/").removesuffix(".git")
    if "://" in text:
        _scheme, _, rest = text.partition("://")
        _host, _, text = rest.partition("/")
    elif ":" in text:
        text = text.split(":", 1)[1]
    parts = [part for part in text.split("/") if part]
    if len(parts) < 2 or len(parts) > 3:
        return None
    return "/".join(parts[-2:]).lower()


def _origin_slug(directory: Path) -> str | None:
    """``owner/name`` of ``directory``'s ``origin``, or None when unreadable."""
    result = run_git(directory, "remote", "get-url", "origin", timeout=Timeout.GIT_CONTEXT)
    url = result.stdout.strip()
    if result.returncode != 0 or url.startswith(_LOCAL_REMOTE_PREFIXES):
        return None  # a local-path remote names no GitHub repository
    return _repo_slug(url)


def _names_other_repository(repo: str, directory: Path) -> bool:
    """True only when ``repo`` names a repository other than ``directory``'s origin.

    An unreadable or unparseable origin is NOT another repository: the create is
    judged, never skipped.
    """
    origin = _origin_slug(directory)
    return origin is not None and _repo_slug(repo) != origin


def _trailing_comment(command: str) -> str | None:
    """The shell comment that ends ``command``, from its ``#``, or None.

    Only the last line counts, as the quote-aware splitter reads lines: a newline
    inside a quoted argument (a ``--body "$(cat <<'EOF' ...)"``, whose ``## Summary``
    is body text) does not end one, so a comment ending an earlier line never
    counts. On that line the comment opens at the first ``#`` outside quotes that
    starts a word; a later ``#999`` is part of the same comment, and ``a#b`` is no
    comment at all.
    """
    text = command.rstrip()
    line_start = split_unquoted_spans(text, (_NEWLINE,), comments_end_at_newline=True)[-1][0]
    line = text[line_start:]
    # Each split point is a `#` outside quotes; one after a word break opens a comment.
    for _start, end in split_unquoted_spans(line, (_COMMENT,))[:-1]:
        if end == 0 or line[end - 1] in COMMENT_PRECEDERS:
            return line[end:]
    return None


def _positionals(arguments: Sequence[str], valued: frozenset[str]) -> list[str]:
    """The non-flag words of ``arguments``, skipping the value of a valued flag."""
    found: list[str] = []
    skip = False
    for word in arguments:
        if skip:
            skip = False
        elif word.startswith("-") and word != "-":
            skip = word in valued
        else:
            found.append(word)
    return found


def _exempt(branch: str | None) -> bool:
    return branch is not None and (branch == _MAIN or branch.startswith(_EXEMPT_PREFIXES))


def _gh_pr_create_argv(step: SimpleCommand) -> tuple[tuple[str, ...], str | None] | None:
    """The words after ``gh pr create`` and its ``GH_REPO`` value, when ``step`` runs it.

    None when ``step`` is not a ``gh pr create``.
    """
    words = step.words
    # Reserved words, assignments and wrappers interleave (`then GH_REPO=x env gh`,
    # `time -p gh`), so all are peeled until none moves.
    start = 0
    while True:
        moved = start
        while start < len(words) and words[start] in _RESERVED_PREFIXES:
            start += 1
            time_flag = start < len(words) and words[start] == _TIME_POSIX_FLAG
            if words[start - 1] == _TIME and time_flag:
                start += 1
        while start < len(words) and is_assignment_word(words[start]):
            start += 1
        _, offset = peel_command_wrappers(words[start:])
        start += offset
        if start == moved:
            break
    argv = words[start:]
    if len(argv) < 3 or argv[0].rsplit("/", 1)[-1] != "gh" or argv[1] != "pr":
        return None
    # Flags may sit between `pr` and the subcommand (`gh pr -R x create`); they stay
    # in the returned argv so `--repo` is still seen.
    rest = argv[2:]
    index = 0
    while index < len(rest) and rest[index].startswith("-") and rest[index] != "-":
        index += 2 if rest[index] in ("-R", "--repo") else 1
    if index >= len(rest) or rest[index] not in _CREATE_SUBCOMMANDS:
        return None
    flags, after = rest[:index], rest[index + 1 :]
    env_repo = None
    for word in words[:start]:
        if word.startswith(_REPO_ENV):
            env_repo = word.removeprefix(_REPO_ENV)
    return (*flags, *after), env_repo


def _step_directory(step: SimpleCommand, cwd: Path) -> Path | None:
    """Where `step` really runs (its `cd`/`-C` chain applied), or None when unplaceable.

    A gh step has no git invocation, so a stand-in carrying its directory chain
    goes through the same helpers the git gates use.
    """
    run = step.git or GitInvocation(
        subcommand="",
        global_options=(),
        arguments=(),
        assignments=tuple(w for w in step.words if is_assignment_word(w)),
        directory=step.directory,
        moves_certain=step.moves_certain,
        position=step.position,
    )
    if not run.moves_certain or placement_problem(run, cwd) is not None:
        return None
    return invocation_directory(run, cwd)


def _create_intent(argv: tuple[str, ...], env_repo: str | None, directory: Path) -> _Intent | None:
    flags = _create_flags(argv)
    repo = flags.get("repo", env_repo)  # `--repo` beats `GH_REPO`, as in gh
    if repo and _names_other_repository(repo, directory):
        return None  # another repository: its CI is not this guard's to judge
    base = flags.get("base")
    if base is not None and base != _MAIN:
        return None
    head = flags.get("head")
    branch = head.rsplit(":", 1)[-1] if head else current_branch(directory)
    if branch is None or _exempt(branch):
        return None  # no branch to name (not a repository, detached): fail open
    return _Intent("create", branch, directory)


def _push_intents(run: GitInvocation, directory: Path) -> list[_Intent]:
    if _PUSH_SKIP_FLAGS & set(run.arguments):
        return []
    refspecs = _positionals(run.arguments, _PUSH_VALUED)[1:]
    intents: list[_Intent] = []
    for refspec in refspecs or ["HEAD"]:
        source, _, destination = refspec.lstrip("+").rpartition(":")
        if ":" in refspec and not source:
            continue  # `:branch` deletes it
        branch: str | None = (destination or refspec).removeprefix(_HEADS_PREFIX)
        if branch == "HEAD":
            branch = current_branch(directory)
        if branch and not _exempt(branch):
            intents.append(_Intent("push", branch, directory))
    return intents


def _moment(value: object) -> datetime | None:
    """A real, timezone-aware time from gh, or None (missing, unreadable, gh's zero)."""
    if not isinstance(value, str) or not value:
        return None
    try:
        when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.year <= _NO_TIME_YEAR or when.tzinfo is None:
        return None
    return when


def _queued_too_long(check: dict[str, Any], now: datetime, updated: datetime | None) -> bool:
    """True when a QUEUED check has waited over QUEUED_STALE_SECONDS.

    gh often gives a queued check run a zero ``startedAt``, and a check run carries
    no ``createdAt``, so the wait is read from the first of: ``startedAt``, the
    check's ``createdAt``, the pull request's ``updatedAt``. The last only errs
    towards busy: a comment or push makes the pull request look younger.
    """
    when = _moment(check.get("startedAt")) or _moment(check.get("createdAt")) or updated
    return when is not None and (now - when).total_seconds() > QUEUED_STALE_SECONDS


def _busy(rollup: object, updated: datetime | None = None) -> bool:
    if not isinstance(rollup, list):
        return False
    now = datetime.now(UTC)
    for check in rollup:
        if not isinstance(check, dict):
            continue
        state = check.get("status") or check.get("state")
        if not isinstance(state, str) or state.upper() not in _BUSY_STATES:
            continue
        if state.upper() == _QUEUED and _queued_too_long(check, now, updated):
            continue
        return True
    return False


def _classify_paths() -> Callable[[Sequence[str]], str] | None:
    """The workflow classifier's ``classify_paths``, or None when it cannot be loaded."""
    spec = importlib.util.spec_from_file_location("_ci_classify_changes", _CLASSIFIER_PATH)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as exc:  # any load failure: judge as before, and say why in the log
        logger.warning("%s: cannot load %s (%r)", _GUARD, _CLASSIFIER_PATH, exc)
        return None
    classify = getattr(module, "classify_paths", None)
    if not callable(classify):
        return None
    return lambda paths: str(classify(paths))


def _docs_tier_only(directory: Path, branch: str | None) -> bool:
    """True when CI would run only its docs tier for ``branch`` against main.

    Any doubt (no branch, a diff git cannot produce, no classifier) is False, so
    the pull request is judged exactly as it was before this exemption.
    """
    if branch is None:
        return False
    diff = run_git(directory, "diff", "--name-only", "--no-renames", f"{_DIFF_BASE}...{branch}")
    if diff.returncode != 0:
        return False
    classify = _classify_paths()
    if classify is None:
        return False
    paths = [line for line in diff.stdout.splitlines() if line]
    if not paths:
        return False
    try:
        tier = classify(paths)
    except Exception as exc:  # a classifier bug: judge as before, and say why in the log
        logger.warning("%s: classifier raised (%r); judging as before", _GUARD, exc)
        return False
    return tier == _TIER_DOCS


def _parse_prs(text: str) -> list[_OpenPr]:
    """Open pull requests from a ``gh pr list --json`` answer.

    Raises:
        GhError: When the answer is not a JSON list of pull requests.
    """
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise GhError(f"gh pr list answered with non-JSON ({exc})") from exc
    if not isinstance(data, list):
        raise GhError("gh pr list did not answer with a JSON list")
    prs: list[_OpenPr] = []
    for item in data:
        if not isinstance(item, dict):
            raise GhError("gh pr list answered with a non-object entry")
        number, head, base = item.get("number"), item.get("headRefName"), item.get("baseRefName")
        if not isinstance(number, int) or not isinstance(head, str):
            raise GhError("gh pr list entry lacks a number or headRefName")
        base_name = base if isinstance(base, str) else _MAIN
        busy = _busy(item.get("statusCheckRollup"), _moment(item.get("updatedAt")))
        prs.append(_OpenPr(number, head, base_name, busy))
    return prs


class CiBatchingGuardHandler(PreToolUseHandlerBase):
    """Deny per-ticket PRs while CI is busy; advise on pushes that re-run CI."""

    def __init__(self, runner: GhRunner | None = None, settings_path: Path | None = None) -> None:
        self._mode, self._settings_notice = _load_mode(settings_path or _SETTINGS_PATH)
        super().__init__(
            handler_id="ci-batching-guard",
            # 61, in the advisory band: the workflow band (36-55) has no PreToolUse
            # slot free, and a project handler may not share one
            # (tests/integration/test_project_handler_priority_collisions.py). Every
            # safety and workflow deny still runs first; only non-denying advisories
            # at 56-60 run before this guard.
            priority=61,
            terminal=True,
            tags=["project", "blocking", "workflow", "ci"],
        )
        self._runner = runner
        # When and why `gh` last failed, per directory: another repository is not
        # excused by this one being offline.
        self._failures: dict[Path, tuple[float, str]] = {}
        # The intents `matches` just computed, so `handle` need not re-read the branch.
        self._memo: tuple[dict[str, Any], list[_Intent]] | None = None

    @property
    def mode(self) -> str:
        """``conditional`` or ``unconditional`` (see the settings file)."""
        return self._mode

    @staticmethod
    def _cwd(hook_input: dict[str, Any]) -> Path:
        cwd = hook_input.get("cwd")
        if isinstance(cwd, str) and cwd:
            return Path(cwd)
        from claude_code_hooks_daemon.core.project_context import ProjectContext

        return Path(str(ProjectContext.project_root()))

    @staticmethod
    def _command(hook_input: dict[str, Any]) -> str:
        if hook_input.get("tool_name") != "Bash":
            return ""
        tool_input = hook_input.get("tool_input", {})
        command = tool_input.get("command", "") if isinstance(tool_input, dict) else ""
        return command if isinstance(command, str) else ""

    def _intents(self, hook_input: dict[str, Any]) -> list[_Intent]:
        """What the command does that runs CI; text checks first, no ``gh`` call."""
        command = self._command(hook_input)
        wants_create = bool(_GH_WORD.search(command) and _CREATE_WORD.search(command))
        if not wants_create and "push" not in command:
            return []
        cwd = self._cwd(hook_input)
        intents: list[_Intent] = []
        for step in simple_commands(command):
            is_push = step.git is not None and step.git.subcommand == "push"
            create = _gh_pr_create_argv(step) if wants_create and not is_push else None
            if not is_push and create is None:
                continue
            directory = _step_directory(step, cwd)
            if step.git is not None and is_push:
                if directory is not None:  # an unplaceable push is not advised on
                    intents.extend(_push_intents(step.git, directory))
            elif create is not None:
                intent = self._placed_create(create, directory, cwd)
                if intent is not None:
                    intents.append(intent)
        return intents

    def _placed_create(
        self, create: tuple[tuple[str, ...], str | None], directory: Path | None, cwd: Path
    ) -> _Intent | None:
        """The create's intent; an unplaceable one is read against the hook's ``cwd``.

        Whether another pull request's CI is busy barely depends on which branch
        the create is for, so it is judged there like any other create, flagged
        ``placed=False`` so ``_judge`` says the directory was not placed.
        """
        intent = _create_intent(*create, directory or cwd)
        if directory is not None or intent is None:
            return intent
        return _Intent(intent.kind, intent.branch, intent.directory, placed=False)

    def _gh(self, directory: Path) -> GhRunner:
        if self._runner is not None:
            return self._runner
        return cached_gh(
            make_gh_runner(timeout=GH_TIMEOUT_SECONDS, cwd=directory), f"{_GUARD}:{directory}"
        )

    def _lookup(self, directory: Path, args: Sequence[str]) -> list[_OpenPr]:
        """``gh`` once for ``directory``, through the failure memory.

        Raises:
            GhError: When gh failed now, or failed for this directory within the
                last :data:`FAILURE_MEMORY_SECONDS`.
        """
        now = time.monotonic()
        failed = self._failures.get(directory)
        if failed is not None and now - failed[0] < FAILURE_MEMORY_SECONDS:
            raise GhError(failed[1])
        try:
            return _parse_prs(self._gh(directory)(args))
        except GhError as exc:
            self._failures[directory] = (now, str(exc))
            raise

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Match a PR creation or a push this guard would judge, without calling gh."""
        intents = self._intents(hook_input)
        self._memo = (hook_input, intents)
        return bool(intents)

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Deny a per-ticket PR while CI is busy; advise on a CI-rerunning push.

        When the settings file is invalid the guard runs ``conditional`` and the
        result carries a notice naming the file, so the problem is seen.
        """
        memo = self._memo
        intents = (
            memo[1] if memo is not None and memo[0] is hook_input else self._intents(hook_input)
        )
        result = self._judge(hook_input, intents)
        notice = self._settings_notice
        if notice is None:
            return result
        if result.decision == Decision.DENY:
            return GatingResult(decision=Decision.DENY, reason=f"{notice}\n\n{result.reason}")
        return GatingResult(decision=result.decision, context=[notice, *result.context])

    def _judge(self, hook_input: dict[str, Any], intents: list[_Intent]) -> GatingResult:
        command = self._command(hook_input)
        comment = _trailing_comment(command)
        urgent = _URGENT.match(comment) if comment is not None else None
        if intents and urgent is not None and is_acceptable_reason(urgent.group(1)):
            reason = urgent.group(1).strip()
            logger.info("CI-URGENT %s: %s", ",".join(i.kind for i in intents), reason)
            return GatingResult(
                decision=Decision.ALLOW,
                context=[f"{_GUARD}: allowed by `# ci-urgent: {reason}` (logged)."],
            )
        # Every create is judged before any push, so an unknown push advisory can
        # never turn a create deny into an allow.
        creates = [i for i in intents if i.kind == "create"]
        pushes = [i for i in intents if i.kind == "push" and i.branch is not None]
        docs_only = [i for i in creates if _docs_tier_only(i.directory, i.branch)]
        creates = [i for i in creates if i not in docs_only]
        if docs_only and not creates and not pushes:
            return GatingResult(
                decision=Decision.ALLOW,
                context=[
                    f"{_GUARD}: `{i.branch}` changes only markdown, so CI runs its narrow "
                    "docs tier for it; allowed whatever CI is doing."
                    for i in docs_only
                ],
            )
        if self._mode == _UNCONDITIONAL and creates:
            return GatingResult(
                decision=Decision.DENY, reason=self._unconditional_reason(creates[0].branch)
            )
        # Each create is judged on its own lookup: one unreachable repository never
        # excuses another create's deny. Fail open only when no create denies.
        unknown: GhError | None = None
        for intent in creates:
            try:
                deny = self._judge_create(intent.directory, intent.branch)
            except GhError as exc:
                unknown = unknown or exc
                continue
            if deny is not None:
                return GatingResult(decision=Decision.DENY, reason=deny)
        unplaced = [
            f"{_GUARD}: could not place this create's directory (`{i.branch}`); "
            "judged against the hook's directory instead."
            for i in creates
            if not i.placed
        ]
        if unknown is not None:
            verdict = unknown_verdict_allow(
                _GUARD,
                f"whether pull requests to main have CI running, because {unknown}",
                f"Batch per {_QA_DOC} anyway; the guard retries gh after "
                f"{FAILURE_MEMORY_SECONDS:g}s",
            )
            return GatingResult(decision=verdict.decision, context=[*verdict.context, *unplaced])
        context: list[str] = list(unplaced)
        for intent in pushes:
            try:
                context.extend(self._judge_push(intent.directory, str(intent.branch)))
            except GhError as exc:
                context.extend(
                    unknown_verdict_allow(
                        _GUARD,
                        f"whether `{intent.branch}` has an open pull request, because {exc}",
                        f"The push is allowed; the guard retries gh after "
                        f"{FAILURE_MEMORY_SECONDS:g}s",
                    ).context
                )
        return GatingResult(decision=Decision.ALLOW, context=context)

    def _judge_create(self, directory: Path, branch: str | None) -> str | None:
        args = ["pr", "list", "--base", _MAIN, "--state", "open"]
        prs = self._lookup(directory, [*args, "--json", _PR_LIST_FIELDS, "--limit", _PR_LIST_LIMIT])
        others = [pr for pr in prs if pr.head != branch and not pr.head.startswith(_RELEASE_PREFIX)]
        busy = [pr for pr in others if pr.busy]
        if not busy:
            return None
        batch = next((pr for pr in others if pr.head.startswith(_BATCH_PREFIX)), None)
        return self._reason(busy, batch, branch or "<this branch>")

    def _judge_push(self, directory: Path, branch: str) -> list[str]:
        args = ["pr", "list", "--head", branch, "--state", "open"]
        prs = self._lookup(directory, [*args, "--json", _PR_LIST_FIELDS, "--limit", "5"])
        open_to_main = [pr for pr in prs if pr.head == branch and pr.base == _MAIN]
        if not open_to_main:
            return []
        number = open_to_main[0].number
        return [
            f"{_GUARD}: `{branch}` has open pull request #{number} to main, so this push "
            "is a full CI run (and cancels the one in flight). Batch fixes: commit them all, "
            f"push once, or merge the branch into the open batch/* branch ({_QA_DOC})."
        ]

    @staticmethod
    def _unconditional_reason(branch: str | None) -> str:
        name = branch or "<this branch>"
        return (
            f"{RuleFormatter().headline(_RULE)}\n\n"
            "CI BATCHING - this project opens pull requests to main only from `batch/*` or "
            f"`release/*`, whatever CI is doing; `{name}` is a ticket branch.\n\n"
            f"Instead: push `{name}` (`git push origin {name}`), with no pull request. If it "
            "is finished, reviewed work for an open release/* branch, merge it there; "
            "otherwise the batch is assembled on a `batch/<version>` branch "
            f"(`git merge --no-ff {name}`), and that branch gets the ONE pull request "
            f"({_QA_DOC}).\n\n"
            "A genuine hotfix that cannot wait: append `# ci-urgent: <specific reason>` "
            "to the command. It is allowed and logged."
        )

    @staticmethod
    def _reason(busy: list[_OpenPr], batch: _OpenPr | None, branch: str) -> str:
        named = ", ".join(f"#{pr.number} ({pr.head})" for pr in busy[:_MAX_NAMED])
        if batch is not None:
            target = (
                f"Open batch: `{batch.head}` (#{batch.number}). Merge this branch into it:\n"
                f"  git merge --no-ff {branch}   # run on {batch.head}\n"
                f"then push {batch.head} once, when the batch is assembled."
            )
        else:
            target = (
                "There is no open batch/* pull request. If finished, reviewed work belongs "
                "in an open release/* branch, merge it there. Otherwise create the "
                "integration branch from main (batch/<next-version>), then:\n"
                f"  git merge --no-ff {branch}   # run on the release or batch branch\n"
                "and open ONE pull request for the batch."
            )
        return (
            f"{RuleFormatter().headline(_RULE)}\n\n"
            f"CI BATCHING - CI is already queued or running on {named}.\n\n"
            "A pull request per ticket is a full CI run each, plus one per follow-up push. "
            f"{_QA_DOC} batches instead: one integration branch, one push, one CI run.\n\n"
            f"{target}\n\n"
            "A genuine hotfix that cannot wait: append `# ci-urgent: <specific reason>` "
            "to the command. It is allowed and logged."
        )

    def get_rules(self) -> list[Rule]:
        """The rule behind this handler's deny."""
        return [_RULE]

    def get_claude_md(self) -> str | None:
        return None

    def get_acceptance_tests(self) -> list[AcceptanceTest]:
        # A deny needs another pull request's CI to be running, which an
        # acceptance run must not arrange; the unit tests cover the denies.
        return [
            AcceptanceTest(
                title="Allow a pr create mentioned in an echo",
                command="echo 'gh pr create --fill'",
                description="Mentioning a pull request creation is not running one",
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="Uses echo - safe to execute",
                test_type=TestType.BLOCKING,
                dispatch_as_bash=True,
            ),
        ]
