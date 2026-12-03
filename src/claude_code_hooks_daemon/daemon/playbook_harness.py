"""Turn a playbook block into a dispatchable probe (Plan 00243 Phase 2).

`playbook_generator` renders the acceptance tests; this module decides what a
harness can actually DO with each rendered block. The two live side by side
because they are two halves of one contract: what the generator declares in
`tool_payload`, this consumes.

**Everything here is pure.** No dispatch, no subprocess, no filesystem. The
harness that owns those lives in `tests/acceptance/` and needs a running
daemon; the judgement calls do not, and they are the part that decides whether
the harness is trustworthy. Plan 00243 Task 1.2 measured an ad-hoc checker that
reported 29 failures, all 29 of them artefacts of the checker rather than
defects in what it checked. Each of those artefacts is a named rule below.

**A probe is inert.** A command payload is DATA: it is placed in `tool_input`
and handed to the daemon, which answers what it would decide. No shell ever
runs it. That is what makes it safe to probe a destructive command at all.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from claude_code_hooks_daemon.constants.paths import ProjectPath
from claude_code_hooks_daemon.constants.protocol import HookInputField
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.daemon.synthetic_traffic import (
    PLAYBOOK_PROBE,
    SYNTHETIC_SOURCE_FIELD,
)
from claude_code_hooks_daemon.handlers.post_tool_use.lint_on_edit import (
    LINT_TIMEOUT_NOTICE,
    LintOnEditHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.branch_creation_guard import (
    BranchCreationGuardHandler,
)
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to

#: How long a probe dispatch may take before the harness gives up on the hook.
#: It must outlast the SLOWEST thing a handler may legitimately do, or the
#: harness kills the hook before the handler's own fail-open can answer — and
#: one slow lint then reports as a dead gate rather than as a probe verdict.
#: DERIVED rather than pinned: the previous value borrowed a constant named for
#: restart verification, which happened to equal `LINT_CHECK` exactly, and
#: nothing would have caught the two drifting back into agreement.
PROBE_DISPATCH_TIMEOUT_SECONDS = 2 * max(Timeout.LINT_CHECK, Timeout.ESLINT_CHECK)

#: One rendered playbook entry, as `generate_json` emits it. Named rather than
#: spelled `dict[str, Any]` at each use: it is the input format this whole
#: module is written against, and a reader should be able to see that.
PlaybookBlock = dict[str, Any]

#: The events a tool payload can drive. A payload describes a TOOL CALL, so an
#: event that carries no tool call cannot be dispatched from one however
#: complete the block is -- `SessionStart` has no `tool_name` to populate.
DISPATCHABLE_EVENTS = frozenset({"PreToolUse", "PostToolUse"})

#: Written unexpanded into the playbook so it stays portable across installs
#: (`acceptance_path`, `project_dir_path`); a client's root is not this one's.
_PROJECT_DIR_PATTERN = re.compile(r"\$\{CLAUDE_PROJECT_DIR\}|\$CLAUDE_PROJECT_DIR")

#: The checkout a worktree was made from; see `main_checkout_root`.
_MAIN_CHECKOUT_PATTERN = re.compile(r"\$\{MAIN_CHECKOUT_DIR\}|\$MAIN_CHECKOUT_DIR")

_WORKTREE_PREFIX_PARTS = (
    Path(ProjectPath.CLAUDE_WORKTREES_DIR).parts,
    Path(ProjectPath.WORKTREES_DIR).parts,
)

_FILE_PATH_KEY = "file_path"

#: One `Decision.DENY`, two wire spellings. The daemon's own
#: `REFUSAL_CAPABLE_EVENTS` table records both against the same enum member:
#: `PreToolUse # permissionDecision: deny` beside `PostToolUse # decision:
#: block`. A harness that knows only the first reports every PostToolUse deny
#: probe as a failure — 7 of this harness's own first-run mismatches.
_REFUSAL_SPELLINGS = frozenset({"deny", "block"})


@dataclass(frozen=True)
class ExecutableProbe:
    """One playbook block, resolved into something a harness can dispatch."""

    test_number: int
    handler_name: str
    title: str
    event_type: str
    tool_name: str
    tool_input: dict[str, Any]
    expected_decision: str
    #: The checkout this probe was planned against, and the directory its
    #: event reports as the session's. Carried here rather than passed to
    #: `build_event` so no caller can point a probe at a directory that is not
    #: the project -- see that function for what the temp-dir caller broke.
    project_root: Path = Path()
    expected_message_patterns: list[str] = field(default_factory=list)
    requires_existing_file: bool = False
    requires_absent_file: bool = False
    #: Already translated and contained by `vet_probe_commands`, so a probe
    #: carrying any command the harness will not run is a SkippedProbe instead.
    #: The dispatcher performs these as plain filesystem operations -- there is
    #: no shell anywhere in this path.
    setup_actions: list[FixtureAction] = field(default_factory=list)
    cleanup_actions: list[FixtureAction] = field(default_factory=list)
    #: Extra top-level event keys a test declared alongside its `tool_payload`
    #: (`AcceptanceTest.extra_hook_input`) -- a precondition the payload
    #: itself cannot carry, e.g. a fixture `transcript_path`. Merged into the
    #: dispatched event by `build_event`.
    extra_hook_input: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.tool_name or not self.tool_name.strip():
            raise ValueError("tool_name must be a non-empty string")

    @property
    def file_path(self) -> str | None:
        """The path this probe writes to, if it declares one."""
        value = self.tool_input.get(_FILE_PATH_KEY)
        return value if isinstance(value, str) and value else None


#: The ONLY command shapes the harness will execute, and the reason the list is
#: closed rather than a path check. Measured across all 79 blocks that carry
#: setup: 77 are `mkdir -p`, and the remaining handful author a small fixture
#: file. Nothing else appears, so nothing else is permitted -- refusing an
#: unrecognised shape costs one skipped probe and says so in the report, while
#: running an unreviewed one because its path looked acceptable is unbounded.
#:
#: Anchored end to end, so a shape cannot be reached by appending to a
#: permitted one: `mkdir -p <fixture> && rm -rf /` matches none of these.
_PERMITTED_PROBE_COMMANDS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^mkdir -p (?P<path>[^\s;&|<>]+)$"), "mkdir"),
    (re.compile(r"^install -d (?P<path>[^\s;&|<>]+)$"), "mkdir"),
    (re.compile(r"^rm -[rf]{1,2} (?P<path>[^\s;&|<>]+)$"), "remove"),
    (re.compile(r"^printf '(?P<printf>[^']*)' > (?P<path>[^\s;&|<>]+)$"), "write"),
    (
        re.compile(r"""^echo (?:'(?P<echo>[^']*)'|"(?P<echo2>[^"]*)") > (?P<path>[^\s;&|<>]+)$"""),
        "write",
    ),
)

#: Where a probe is allowed to act, relative to the checkout. The same rule the
#: harness applies to its own deletes. Deliberately not the human scratch
#: directory (Plan 00422 N11): a cleanup `rm -rf` there could take an agent's
#: working notes with it.
_PROBE_ROOT = tuple(ProjectPath.ACCEPTANCE_DIR.split("/"))


@dataclass(frozen=True)
class RefusedCommands:
    """A probe whose fixture commands the harness declines to run, and why.

    Returned rather than raised: a refusal turns into a SKIP with a reason,
    which is this harness's whole contract for anything it will not do. Raising
    would abort a run of ~190 probes over one unrecognised fixture command.
    """

    reason: str

    def __post_init__(self) -> None:
        if not self.reason or not self.reason.strip():
            raise ValueError("a refusal must carry a reason")


@dataclass(frozen=True)
class FixtureAction:
    """One filesystem effect a probe's setup or cleanup asks for.

    A probe's fixture commands are TRANSLATED into these rather than handed to
    a shell. That is the whole reason the permitted list is closed: each shape
    corresponds to a plain filesystem operation, so the harness needs no shell
    at all and there is no command-injection surface to reason about. A shape
    nobody has translated is a shape nobody runs.
    """

    kind: str
    path: Path
    content: str = ""


def vet_probe_commands(
    commands: list[str] | None, project_root: Path
) -> RefusedCommands | list[FixtureAction]:
    """Translate a probe's fixture commands, or refuse them.

    Fixture commands are the one part of this harness that is NOT inert.
    Everywhere else a command is data placed in `tool_input` and answered by
    the daemon; these describe real changes to the tree. So each is checked
    twice -- the shape must be on the closed list above, and the path it acts
    on must resolve inside the checkout's acceptance root -- and then
    converted to a `FixtureAction` the caller performs directly.

    Resolved, not string-matched: `untracked/acceptance/../../etc` starts with
    the sanctioned prefix and is not inside it.
    """
    actions: list[FixtureAction] = []
    for command in commands or []:
        stripped = command.strip()
        for pattern, kind in _PERMITTED_PROBE_COMMANDS:
            match = pattern.match(stripped)
            if match is None:
                continue
            target = expand_project_dir(match.group("path"), project_root)
            resolved = Path(target)
            if not resolved.is_absolute():
                resolved = project_root / resolved
            probe_root = project_root.joinpath(*_PROBE_ROOT)
            try:
                inside = path_is_relative_to(resolved.resolve(), probe_root.resolve())
            except OSError as exc:
                # A path the filesystem cannot resolve is its own refusal, not a
                # quiet vote for "outside": the two have different remedies, and
                # a skip that says which one applies is the point of the reason.
                return RefusedCommands(
                    reason=f"fixture command path could not be resolved: {command!r} ({exc})"
                )
            if not inside:
                return RefusedCommands(
                    reason=f"fixture command acts outside {ProjectPath.ACCEPTANCE_DIR}: {command!r}"
                )
            actions.append(
                FixtureAction(
                    kind=kind,
                    path=resolved,
                    # `$CLAUDE_PROJECT_DIR` expanded the same way the target
                    # PATH above is: a fixture that must embed its own
                    # absolute location (e.g. a plugin install record's
                    # `installPath`) states it portably rather than baking in
                    # the rendering machine's root.
                    content=expand_project_dir(_fixture_content(match), project_root),
                )
            )
            break
        else:
            return RefusedCommands(
                reason=f"fixture command is not one the harness will run: {command!r}"
            )
    return actions


def _fixture_content(match: re.Match[str]) -> str:
    """The bytes a writing shape puts on disk, with shell escapes resolved.

    `printf 'def broken(\\n'` writes a real newline; `echo` does not interpret
    the escape. Getting this backwards would author a fixture whose content is
    not what the playbook shows, which is the same class of defect as a payload
    disagreeing with its prose.
    """
    groups = match.groupdict()
    if groups.get("printf") is not None:
        return groups["printf"].replace("\\n", "\n").replace("\\t", "\t")
    literal = groups.get("echo") if groups.get("echo") is not None else groups.get("echo2")
    return f"{literal}\n" if literal is not None else ""


@dataclass(frozen=True)
class SkippedProbe:
    """A block the harness deliberately does not run, and why.

    The reason is mandatory. Plan 00241 Phase 2 discarded a 23-handler guard
    because it reported failures that were not real, and a skip with no reason
    is the same defect one step earlier: indistinguishable from a test that was
    silently never covered.
    """

    test_number: int
    handler_name: str
    title: str
    reason: str

    def __post_init__(self) -> None:
        if not self.reason or not self.reason.strip():
            raise ValueError("a skipped probe must carry a reason")


def main_checkout_root(project_root: Path) -> Path:
    """The checkout `project_root` was made from, when it is a worktree.

    A suite run from a worktree under `.claude/worktrees/` or
    `untracked/worktrees/` has that worktree as its project root. A probe that
    must be read from the main checkout names it with `$MAIN_CHECKOUT_DIR` so
    its verdict does not depend on where QA runs. That verdict also needs the
    answering daemon to guard the main checkout; `plan_probe` skips the probe
    when its `daemon_root` says otherwise. Outside a worktree this is
    `project_root` itself.
    """
    for prefix in _WORKTREE_PREFIX_PARTS:
        width = len(prefix)
        parts = project_root.parts
        for start in range(len(parts) - width):
            if parts[start : start + width] == prefix:
                return Path(*parts[:start])
    return project_root


def expand_project_dir(value: str, project_root: Path) -> str:
    """Resolve `$CLAUDE_PROJECT_DIR` and `$MAIN_CHECKOUT_DIR` against this checkout.

    Substring replacement rather than a prefix strip: the variable appears
    mid-string in Bash payloads, not only as a path prefix.
    """
    expanded = _PROJECT_DIR_PATTERN.sub(str(project_root), value)
    return _MAIN_CHECKOUT_PATTERN.sub(str(main_checkout_root(project_root)), expanded)


def _expand(value: Any, project_root: Path) -> Any:
    """Expand strings anywhere in a payload, leaving other types alone.

    Recursive because `tool_input` is not flat -- `AskUserQuestion` carries a
    list of dicts, and a path could be nested under any of them.
    """
    if isinstance(value, str):
        return expand_project_dir(value, project_root)
    if isinstance(value, dict):
        return {key: _expand(item, project_root) for key, item in value.items()}
    if isinstance(value, list):
        return [_expand(item, project_root) for item in value]
    return value


def _skip(block: PlaybookBlock, reason: str) -> SkippedProbe:
    return SkippedProbe(
        test_number=block.get("test_number", 0),
        handler_name=block.get("handler_name", "unknown"),
        title=block.get("title", ""),
        reason=reason,
    )


def _main_checkout_unguarded(
    block: PlaybookBlock, project_root: Path, daemon_root: Path | None
) -> str | None:
    """Why a `$MAIN_CHECKOUT_DIR` block cannot be judged by this daemon, or None.

    Such a probe states the verdict of a daemon whose project root is the main
    checkout. A linked worktree's own daemon is rooted at the worktree, so
    `project_containment` refuses the main-checkout path before the handler
    under test answers. A path inside the worktree is no stand-in: it reads as
    a worktree path, so the copy becomes a worktree-to-worktree one judged by
    a different branch of the handler, and getting there would mean rewriting
    the probe's declared command. None when the daemon root is unknown.
    """
    if daemon_root is None:
        return None
    declared = json.dumps([block.get("tool_payload"), block.get("extra_hook_input")])
    if _MAIN_CHECKOUT_PATTERN.search(declared) is None:
        return None
    main = main_checkout_root(project_root)
    if os.path.realpath(main) == os.path.realpath(daemon_root):
        return None
    return (
        f"its verdict needs a daemon guarding the main checkout {main}, and the daemon "
        f"answering here guards {daemon_root}"
    )


def plan_probe(
    block: PlaybookBlock, project_root: Path, daemon_root: Path | None = None
) -> ExecutableProbe | SkippedProbe:
    """Decide what the harness does with one block: dispatch it, or skip it.

    Never guesses. A block that does not declare how to produce its input is
    skipped rather than reconstructed from its prose -- reconstructing it with
    regexes is the failure this plan exists to remove. `daemon_root` is the
    project the answering daemon guards, when known.
    """
    if block.get("harness_cannot_produce"):
        return _skip(block, str(block["harness_cannot_produce"]))

    unguarded = _main_checkout_unguarded(block, project_root, daemon_root)
    if unguarded is not None:
        return _skip(block, unguarded)

    if block.get("tools_available") is False:
        required = block.get("required_tools") or []
        missing = ", ".join(str(tool) for tool in required) or "an unnamed tool"
        return _skip(block, f"required tool not installed: {missing}")

    # Event type is asked FIRST so the residual reads honestly. A SessionStart
    # block has no payload either, but calling it "prose a human runs" would
    # misreport an OBSERVABLE/VERIFIED_BY_LOAD test as unfinished conversion
    # work -- and the point of reporting a skip at all is that someone can act
    # on it. Only the tests a payload COULD drive should read that way.
    event_type = block.get("event_type") or "none"
    if event_type not in DISPATCHABLE_EVENTS:
        return _skip(block, f"{event_type} carries no tool call for a payload to drive")

    payload = block.get("tool_payload")
    if not payload:
        return _skip(block, "declares no tool payload, so it is prose a human runs")

    tool_input = _expand(dict(payload.get(HookInputField.TOOL_INPUT) or {}), project_root)

    # An event states WHEN it fires relative to the tool call, so the world
    # has to match that claim or the handler answers a different question.
    # Both directions were measured, and both produced failures that said
    # nothing about the handler under test:
    #
    # PostToolUse says the call ALREADY happened, so the file must exist.
    # `lint_on_edit._is_lintable` ends with `Path(file_path).exists()` --
    # load-bearing and documented as such -- so without the write first, all
    # ten "invalid code blocked" probes report a failure that is not there.
    #
    # PreToolUse says it has NOT happened, so the file must be absent. At a
    # path that already exists the event describes a CLOBBER instead, and
    # `write_clobber_guard` correctly denies it -- which turned three ALLOW
    # probes into failures on nothing worse than residue from an earlier run.
    # Vetted while PLANNING, before anything runs, so a block carrying one
    # unacceptable command is skipped whole rather than half-executed.
    setup = vet_probe_commands(block.get("setup_commands"), project_root)
    if isinstance(setup, RefusedCommands):
        return _skip(block, setup.reason)
    cleanup = vet_probe_commands(block.get("cleanup_commands"), project_root)
    if isinstance(cleanup, RefusedCommands):
        return _skip(block, cleanup.reason)

    names_a_file = bool(tool_input.get(_FILE_PATH_KEY))
    requires_existing_file = event_type == "PostToolUse" and names_a_file
    requires_absent_file = event_type == "PreToolUse" and names_a_file
    extra_hook_input: dict[str, Any] = dict(
        _expand(dict(block.get("extra_hook_input") or {}), project_root)
    )

    return ExecutableProbe(
        test_number=block.get("test_number", 0),
        handler_name=block.get("handler_name", "unknown"),
        title=block.get("title", ""),
        event_type=event_type,
        tool_name=str(payload.get(HookInputField.TOOL_NAME) or ""),
        tool_input=tool_input,
        expected_decision=str(block.get("expected_decision") or "").lower(),
        project_root=project_root,
        expected_message_patterns=list(block.get("expected_message_patterns") or []),
        requires_existing_file=requires_existing_file,
        requires_absent_file=requires_absent_file,
        setup_actions=setup,
        cleanup_actions=cleanup,
        extra_hook_input=extra_hook_input,
    )


def split_playbook(
    blocks: list[PlaybookBlock], project_root: Path, daemon_root: Path | None = None
) -> tuple[list[ExecutableProbe], list[SkippedProbe]]:
    """Partition every block into exactly one of the two buckets.

    Total by construction, which is the point: this plan's second success
    criterion is that no test can silently fail to be covered by either route,
    and a partition makes "covered by neither" unrepresentable rather than
    merely unlikely.
    """
    executable: list[ExecutableProbe] = []
    skipped: list[SkippedProbe] = []
    for block in blocks:
        planned = plan_probe(block, project_root, daemon_root)
        if isinstance(planned, ExecutableProbe):
            executable.append(planned)
        else:
            skipped.append(planned)
    return executable, skipped


def daemon_error(payload: PlaybookBlock) -> str | None:
    """Report a daemon-level rejection, which is NOT a verdict on the probe.

    This is the subtlest way the harness could pass everything while checking
    nothing. A malformed event is refused by the input schema before any
    handler runs, and the refusal carries no decision at all. Folded into the
    "no decision means allow" rule it makes every ALLOW probe pass vacuously,
    while the DENY probes fail -- which reads like a scatter of handler bugs
    rather than the single harness bug it is.

    It was not hypothetical: this harness's first run sent all 26 PostToolUse
    probes without the `tool_response` that `POST_TOOL_USE_INPUT_SCHEMA`
    requires, and the ALLOW half reported green.
    """
    error = payload.get(HookInputField.ERROR)
    if not error:
        return None
    details = payload.get("details") or []
    rendered = "; ".join(str(detail) for detail in details)
    return f"{error}: {rendered}" if rendered else str(error)


#: The wrapper's own stderr marker for "I could not reach a daemon at all",
#: emitted by ``init.sh``'s ``emit_hook_error``. Matched rather than the stdout
#: payload because the JSON a failed wrapper returns carries its text in
#: ``systemMessage``, where it is indistinguishable from a handler's advisory.
_WRAPPER_ERROR_MARKER: Final[str] = "HOOKS DAEMON ERROR ["


def wrapper_unreachable_reason(stderr: str) -> str | None:
    """Report that a dispatch never reached a daemon, or ``None`` if it did.

    This is NOT a verdict about a probe, and conflating the two is expensive.
    A wrapper that cannot find a live socket spends ``DAEMON_STARTUP_TIMEOUT``
    trying to start one before answering — per dispatch. Across a full
    playbook that is about an hour of silence, and what finally surfaces reads
    as a scatter of handler mismatches rather than the single connection
    problem it is (Plan 00422 N6 fault 2).

    So the caller aborts on the first one instead of collecting 224 of them.
    That is the opposite of the batching rule the dispatch loop otherwise
    follows — deliberately: probe mismatches are worth seeing side by side
    because their SHAPE is the diagnosis, whereas repeating an unreachable
    daemon 224 times adds no information to the first occurrence.
    """
    for line in stderr.splitlines():
        marker = line.find(_WRAPPER_ERROR_MARKER)
        if marker == -1:
            continue
        remainder = line[marker + len(_WRAPPER_ERROR_MARKER) :]
        error_type, separator, details = remainder.partition("]")
        if not separator:
            continue
        detail = details.lstrip(":").strip()
        return f"{error_type}: {detail}" if detail else error_type
    return None


def build_event(probe: ExecutableProbe, run_id: str) -> dict[str, Any]:
    """Assemble the hook event that carries this probe to the daemon.

    The `session_id` is unique in BOTH directions, and each half was measured.

    Per probe, because handlers here carry disclosure ladders that go terse on
    a second fire for the same agent -- a shared session would let one probe
    mute the message another asserts on.

    Per RUN, because some handlers are once-per-session by design.
    `lsp_enforcement` defaults to `block_once`: the first symbol-lookup grep
    in a session is denied and later ones are allowed. A session id fixed to
    the test number means the daemon has already spent that block, so the
    second run sees an allow and reports a perfectly working handler as
    broken. A harness that is only truthful on its first run is worse than no
    harness, because nobody re-reads a green one.

    **`cwd` is the probe's own project root, and deliberately not an
    argument.** An isolated temp directory here is safe for a WRITE payload,
    whose `file_path` is absolute -- which is why measuring isolation over
    those probes shows no difference and makes it look free. It is unsafe for
    a BASH payload, where a relative path resolves against `cwd` and the
    isolation silently relocates the command: `mkdir -p
    CLAUDE/Plan/99999-probe` then lands outside the repository, and
    `project_containment` answers in `plan_number_helper`'s place -- a deny
    that still reads as a pass, plus a sibling allow-probe that denies. 14
    dispatchable handlers read this field, and none wants a directory that is
    not the project, so there is no caller-supplied cwd to get wrong.
    """
    event: dict[str, Any] = {
        "hook_event_name": probe.event_type,
        "tool_name": probe.tool_name,
        "tool_input": probe.tool_input,
        "session_id": f"playbook-probe-{run_id}-{probe.test_number}",
        "cwd": str(probe.project_root),
        # The harness declares itself (Plan 00418). Its fires land in the same
        # verdicts.jsonl as a real agent's and were half the record, with
        # nothing on the line to separate them -- so every statistic drawn
        # from that log blended a harness with a workflow. Recognising the
        # session-id shape is the fallback for the already-written window;
        # saying so outright is the truthful route, and it is also what lets a
        # blocking handler decline to deny a probe instead of turning this
        # very suite red.
        SYNTHETIC_SOURCE_FIELD: PLAYBOOK_PROBE,
        # A declared precondition (`AcceptanceTest.extra_hook_input`), e.g.
        # `transcript_path` pointing at a fixture Claude config. Spread last,
        # so a test CAN override a fixed key above if it deliberately
        # declares one -- there is no other way to state that precondition.
        **probe.extra_hook_input,
    }
    if probe.event_type == "PostToolUse":
        # Required by the schema, and its absence is rejected before any
        # handler runs. Minimal rather than tool-specific: no handler reached
        # by a declared payload reads it, and inventing a richer shape per
        # tool would be fabricating detail the playbook never declared.
        event[HookInputField.TOOL_RESPONSE] = {"success": True}
    return event


def verdict(probe: ExecutableProbe, observed_decision: str, observed_text: str) -> str | None:
    """Judge one dispatched probe. `None` is a pass; a string is the failure.

    Two asymmetries, both deliberate and both measured rather than assumed.

    **An absent decision is an allow.** A handler that correctly declines to
    match an allowed input returns no decision at all -- there is nothing to
    report, so nothing is reported. Reading that silence as a failure produced
    18 of Task 1.2's 29 false failures.

    **Patterns are asserted on a deny, not on an allow.** A deny always
    carries its own reason, so the reason can be required, and requiring it is
    the point of Task 2.3: a deny for the WRONG reason is a passing test
    today. An allow's patterns describe advisory text, and this project's
    handlers carry disclosure ladders that deliberately vary that text between
    a first and a later fire. Asserting it would make the harness report
    defects that are not there, which is how a harness gets switched off.
    """
    decision = (observed_decision or "").strip().lower()
    denied = decision in _REFUSAL_SPELLINGS

    if probe.expected_decision == "deny":
        if not denied:
            # Quote whatever the handler DID say. A handler that fails open can
            # do so for several reasons and they all arrive as an empty
            # decision, so the advisory text is the only thing separating them
            # -- `lint_on_edit` alone names a timeout, a linter that could not
            # analyse the file, and a silent pass. Reporting the decision alone
            # made probe #144 unexplainable from a CI log, which is the one
            # place it reproduces (Plan 00250 Task 2.4e). The mirror-image
            # branch below already does this.
            said = f": {observed_text[:300]!r}" if observed_text.strip() else ""
            return (
                f"expected deny, observed {decision or 'no decision at all'} "
                f"(handler {probe.handler_name}){said}"
            )
        missing = [
            pattern
            for pattern in probe.expected_message_patterns
            if not re.search(pattern, observed_text)
        ]
        if missing:
            return (
                "denied, but for a reason that does not match "
                f"{missing!r} -- observed: {observed_text[:300]!r}"
            )
        return None

    if denied:
        return (
            f"expected allow, observed deny (handler {probe.handler_name}): {observed_text[:300]!r}"
        )
    return None


_RULE_HEADLINE_PATTERN: Final = re.compile(r"BLOCKED \[(R-[A-Z0-9-]+)\]")


def missing_rule_pointer(observed_decision: str, observed_text: str) -> str | None:
    """A deny filed under a rule must name that rule's ``explain-rule`` pointer (Plan 00644).

    Once a cold rule's Fix left CLAUDE.md, the block message is where an agent
    finds it, so a live deny that carries a ``BLOCKED [R-...]`` headline and no
    ``explain-rule <ID>`` pointer for that same ID is a gap. Only a deny is
    judged, and only one carrying a rule headline; the wrapper path in front of
    ``explain-rule`` differs per install, so it is not compared.
    """
    if (observed_decision or "").strip().lower() not in _REFUSAL_SPELLINGS:
        return None
    match = _RULE_HEADLINE_PATTERN.search(observed_text)
    if match is None:
        return None
    rule_id = match.group(1)
    if f"explain-rule {rule_id}" in observed_text:
        return None
    return f"deny filed under {rule_id} names no `explain-rule {rule_id}` pointer"


#: The largest share of a run's lint_on_edit probes that may time out and still
#: leave the run meaningful. One slow toolchain on a loaded runner is an
#: environment fact; past this share the linters as a whole did not run, and
#: reporting that as a handful of skips would hide a handler that checks nothing.
MAX_LINT_TIMEOUT_SHARE: Final = 0.2


def _template_pattern(template: str) -> re.Pattern[str]:
    """A regex matching `template` with each `{field}` captured by name."""
    parts = re.split(r"\{(\w+)\}", template)
    return re.compile(
        "".join(
            re.escape(part) if index % 2 == 0 else f"(?P<{part}>.+?)"
            for index, part in enumerate(parts)
        )
    )


#: Derived from the handler's own template, so the advisory and its
#: recognition cannot drift apart: there is no second copy of the prose.
_LINT_TIMEOUT_PATTERN = _template_pattern(LINT_TIMEOUT_NOTICE)


@dataclass(frozen=True)
class LintTimeout:
    """A lint_on_edit advisory saying the linter overran its budget."""

    language: str
    budget: str


def lint_timeout(observed_text: str) -> LintTimeout | None:
    """The linter timeout `observed_text` reports, or `None` if it reports none."""
    match = _LINT_TIMEOUT_PATTERN.search(observed_text)
    if match is None:
        return None
    return LintTimeout(language=match["language"], budget=match["budget"])


@dataclass(frozen=True)
class InconclusiveProbe:
    """A probe whose handler never reached a verdict, so none was scored (N455)."""

    label: str
    timeout: LintTimeout

    @property
    def reason(self) -> str:
        return (
            f"{self.label}: the {self.timeout.language} linter timed out after "
            f"{self.timeout.budget}s, so the handler's verdict was never reached"
        )


def is_lint_probe(probe: ExecutableProbe) -> bool:
    """Whether `probe`'s verdict depends on a linter finishing in time."""
    return probe.handler_name == LintOnEditHandler.__name__


def inconclusive_probe(
    probe: ExecutableProbe, observed_decision: str, observed_text: str
) -> InconclusiveProbe | None:
    """`probe` as inconclusive when its linter timed out, else `None`.

    Checked BEFORE `verdict`. `lint_on_edit` fails open on a timeout by design,
    so a timed-out deny probe arrives as an allow; scoring it would report a
    slow runner as a handler defect, and passing it would hide a handler that
    stopped denying. Only a lint_on_edit probe that was NOT refused qualifies:
    a refusal is an answer, whatever else the response carries.
    """
    if not is_lint_probe(probe):
        return None
    if (observed_decision or "").strip().lower() in _REFUSAL_SPELLINGS:
        return None
    timeout = lint_timeout(observed_text)
    if timeout is None:
        return None
    return InconclusiveProbe(label=f"#{probe.test_number} {probe.handler_name}", timeout=timeout)


#: Rules whose verdict is the repository's live branch state (how many open,
#: how old), which a probe's event does not carry and the harness cannot set.
BRANCH_STATE_RULE_IDS: Final[tuple[str, ...]] = (
    RuleID.BRANCH_WIP_CAP,
    RuleID.BRANCH_DORMANT,
    RuleID.BRANCH_PARKED_POOL,
    RuleID.BRANCH_MERGED_POOL,
)


def environment_blocked(
    probe: ExecutableProbe, observed_decision: str, observed_text: str
) -> str | None:
    """Why ``probe`` measured the repository's branches rather than its handler, or None.

    Checked BEFORE ``verdict``. A probe for another handler that expected an
    allow, refused by the creation guard's cap or dormancy rule, says only how
    many branches this checkout holds (in CI every remote branch counts). It is
    reported, never scored as that handler passing or failing. The creation
    guard's own probes are scored as usual, and so is any other refusal.
    """
    if probe.handler_name == BranchCreationGuardHandler.__name__:
        return None
    if probe.expected_decision.strip().lower() in _REFUSAL_SPELLINGS:
        return None
    if (observed_decision or "").strip().lower() not in _REFUSAL_SPELLINGS:
        return None
    rule = next((rule for rule in BRANCH_STATE_RULE_IDS if f"[{rule}]" in observed_text), None)
    if rule is None:
        return None
    return (
        f"#{probe.test_number} {probe.handler_name}: refused by {rule}, the repository's "
        "branch state, so its own verdict was never observed"
    )


def lint_unusable_failure(
    inconclusive: Sequence[InconclusiveProbe], lint_probes: int
) -> str | None:
    """A failure when too many of a run's `lint_probes` timed out to trust it."""
    if not inconclusive:
        return None
    if len(inconclusive) < lint_probes and len(inconclusive) / lint_probes <= (
        MAX_LINT_TIMEOUT_SHARE
    ):
        return None
    return (
        f"linter unusable on this runner: {len(inconclusive)} of {lint_probes} "
        f"lint_on_edit probes timed out (more than {MAX_LINT_TIMEOUT_SHARE:.0%} "
        "is a failure, not an inconclusive result):\n"
        + "\n".join(probe.reason for probe in inconclusive)
    )


def inconclusive_skip_reason(inconclusive: Sequence[InconclusiveProbe]) -> str | None:
    """The skip reason for a run whose only shortfall is inconclusive probes."""
    if not inconclusive:
        return None
    return "INCONCLUSIVE, not passed: " + "; ".join(probe.reason for probe in inconclusive)
