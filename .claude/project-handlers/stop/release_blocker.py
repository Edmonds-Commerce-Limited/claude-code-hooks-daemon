"""ReleaseBlockerHandler - PROJECT-SPECIFIC handler for hooks-daemon releases.

This is a project-specific handler that enforces the hooks-daemon release
workflow. It detects that a release is in flight and prevents Claude from
stopping work until the release is finished.

This handler is NOT shipped as a built-in handler - it's specific to this
project.

Purpose: enforce the Acceptance Testing Gate in RELEASING.md - prevent AI
agents from skipping the mandatory acceptance testing process.

Why This Exists: during the v2.13.0 release, Claude repeatedly tried to skip
acceptance testing despite it being mandatory. Acceptance testing caught a real
bug that would have shipped. This handler enforces the workflow.

## The trigger is the release state file, not the working tree

RELEASING.md designates `untracked/release-state.json` as the authority on
whether a release is in progress, and says so in terms that exclude the
alternative:

    No state file ⇒ no release is in progress. A dirty tree, a bumped
    version, or a plan saying "finish the release" is NOT a substitute.

This handler used to infer a release from modified version files - the exact
inference that sentence forbids. Because the handler is `terminal=True` and
DENIES, each false positive trapped the session until the offending file was
committed or the handler was switched off. Narrowing the file set twice did not
fix it, because the file set was never the problem: a working tree cannot
express intent, so no subset of it can answer the question being asked.

Reading the state file is also STRICTER at the point that matters. Once Step 13
has committed and pushed, the tree is clean while tagging and publishing remain
- the least reversible part of a release. A dirty-tree trigger is blind exactly
there. The state file survives until Step 15 verification succeeds, so the
guard covers the whole window.

There is NO secondary publish gate (owner ruling, v3.57.0 release): the human
`/release` invocation is the only authorisation, and the pipeline's blocking
gates are the only gates. Once prep is complete the correct next action is to
PROCEED to tag and publish, so from the version-bump step on the guard holds at
every recorded step until Step 15 verification deletes the state file. There is
no stand-down after Step 13 to ask a human "yes, publish".

BEFORE the bump the guard only advises. A release assembling at an early step
(a hotfix batch can sit there for hours) has still done things: Step 1b cuts and
pushes release/X.Y.Z with an active-wip ledger entry, and 1H commits housekeeping
to it. Those states are pushed and resumable from the recorded step, not the
broken tree this guard exists for. From the bump on, a stop can leave a bumped
version and moved UNRELEASED/ directories. The bump happens INSIDE Step 3
(`RELEASE_STEP_VERSION_BUMP`; the Hotfix fast path's "2-5" row shares it), while
`last_completed_step` still reads 2, so the guard blocks from
`RELEASE_STEP_GUARD_FROM` (the step before). A missing, non-integer or negative
step, or an unrecognised `mode`, is doubt and keeps the guard blocking.

WHAT THIS TRADES AWAY. RELEASING.md also documents a "Manual Release (Bypass
Skill)" sequence that writes no state file, and on that path this handler is
inert. That is accepted deliberately: `CLAUDE.md` forbids manual releases
outright, `/release` is required to write the state file as its FIRST action,
and building the guard around the forbidden path is precisely what produced
the false positives. A guard aimed at a path nobody may take costs real
sessions and protects nothing.

Resolving the project root before the event's `cwd` also closes a latent
trapped-OPEN case: an agent running in `.claude/worktrees/<name>/` has a cwd
whose `untracked/` is empty, so a cwd-first lookup would find no state file
during a genuine release and wave the session through.

Priority: 8 — BELOW this project's AutoContinueStop, which is terminal.

That number is not arbitrary and must not be raised. AutoContinueStop is
terminal and matches nearly every Stop event, so the chain breaks there: any
Stop handler with a higher priority number never runs at all. This handler once
sat at 12, chosen when the daemon's config template put AutoContinueStop at 15
— which the template still does. This project's `.claude/hooks-daemon.yaml`
sets it to 10 instead, and that made this handler unreachable, silently, for as
long as both values have disagreed. Nothing reported it, because a shadowed
handler and a handler that did not match look identical from outside: no output
either way.

`tests/integration/test_stop_chain_terminal_shadowing.py` now fails by name if
any Stop handler drifts back above the terminal one.

Terminal: True (blocks session ending when a release is in flight)
"""

import json
import logging
from pathlib import Path
from typing import Any, ClassVar, Final

from claude_code_hooks_daemon.constants.tags import HandlerTag
from claude_code_hooks_daemon.core import BlockingResult, Decision, Handler, HookResult
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter

logger = logging.getLogger(__name__)

# This project's rule ID (a project handler's IDs live with the handler, not in the
# library's `RuleID`). `hooks-daemon explain-rule` resolves it (Plan 00484 G5).
RULE_ID: Final[str] = "R-RELEASE-IN-PROGRESS"

# RELEASING.md Step 3 ("Version Update") bumps the version, in the standard pipeline
# and on the Hotfix fast path alike (its "2-5" row). Before that step has completed
# nothing is bumped and no UNRELEASED/ directory has moved.
RELEASE_STEP_VERSION_BUMP: Final[int] = 3

# The bump happens INSIDE Step 3, while last_completed_step still reads 2, so the
# guard must already block once Step 2 is the last step completed.
RELEASE_STEP_GUARD_FROM: Final[int] = RELEASE_STEP_VERSION_BUMP - 1

_RULE: Final[Rule] = Rule(
    rule_id=RULE_ID,
    blocked="ending the session while `untracked/release-state.json` records an unfinished release",
    why="A part-done release (version bumped, UNRELEASED/ moved, nothing tagged) is its own broken state, and the state file is the human's authorisation to finish it",
    fix="Resume from the recorded last_completed_step and finish the release (RELEASING.md); to abort a failed gate, delete the state file and report which gate failed",
    verbose=(
        "The state file is the authority on whether a release is in flight (RELEASING.md).\n"
        "Before the bump a stop leaves only pushed, resumable state, so the guard only advises;\n"
        "from the bump on (Step 3 may be mid-bump once Step 2 completes) it holds until\n"
        "Step 15 verification deletes the file.\n"
        "The block message names the version, the last completed step and the abort route."
    ),
)


class ReleaseBlockerHandler(Handler):
    """Blocks Stop event while a release past its version bump is in flight.

    Detects release context by reading `untracked/release-state.json`, which
    `/release` writes once the slate gate clears and deletes only once the release
    is verified. From the version-bump step on, blocks session ending with a
    message naming the version and the step to resume from; before it, gives a
    one-line advisory instead.

    Prevents infinite loops by checking stop_hook_active. Fails safely by
    allowing the session to end whenever the state file is absent, unreadable
    or malformed — a guard that cannot read its evidence must never trap a
    session.
    """

    #: Location of the release state file, relative to the PROJECT ROOT.
    #: RELEASING.md gives this path literally; it is not the daemon's own
    #: untracked dir, which differs between self-install and client installs.
    RELEASE_STATE_PARTS: ClassVar[tuple[str, ...]] = ("untracked", "release-state.json")

    _FIELD_VERSION: ClassVar[str] = "version"
    _FIELD_LAST_COMPLETED_STEP: ClassVar[str] = "last_completed_step"
    _FIELD_MODE: ClassVar[str] = "mode"

    #: The one non-standard pipeline (Plan 00576). Absent `mode` = standard.
    MODE_HOTFIX: ClassVar[str] = "hotfix"

    _UNKNOWN: ClassVar[str] = "unknown"

    def __init__(self) -> None:
        """Initialise with a priority BELOW the terminal AutoContinueStop.

        See the module docstring: anything above it is unreachable, and this
        handler spent that period silently disabled.
        """
        super().__init__(
            name="release-blocker",
            priority=8,
            terminal=True,
            tags=[HandlerTag.WORKFLOW, HandlerTag.BLOCKING],
        )

    @staticmethod
    def _project_root(hook_input: dict) -> str | None:
        """Resolve the project whose release state should be inspected.

        Prefers the daemon's own project root, and only then the `cwd` the
        event carries. That order is the opposite of what a working-tree check
        wants, and deliberately so: the state file belongs to the PROJECT, but
        a session's cwd can be a subdirectory or an agent worktree whose
        `untracked/` is not where `/release` wrote it.

        Never relies on the process working directory. The daemon is
        long-lived with a cwd of `/`, so anything resolved implicitly resolves
        outside the repository — the failure mode that once made this handler
        unable to fire at all.

        Returns None when neither source yields a root, which the caller treats
        as "cannot tell" and allows the stop.
        """
        try:
            from claude_code_hooks_daemon.core.project_context import ProjectContext

            return str(ProjectContext.project_root())
        except (RuntimeError, AttributeError) as exc:
            logger.debug(
                "release-blocker: no ProjectContext (%s), falling back to the event cwd", exc
            )

        cwd = hook_input.get("cwd")
        if isinstance(cwd, str) and cwd:
            return cwd

        return None

    def _read_release_state(self, hook_input: dict) -> dict[str, Any] | None:
        """Return the parsed release state, or None when no release is in flight.

        Every failure path returns None and logs. A missing file is the
        documented meaning of "no release in progress", so it is not an error
        and is not logged as one; an unreadable or malformed file IS worth
        saying out loud, because a guard that has stopped working must not look
        identical to a guard with nothing to report.
        """
        root = self._project_root(hook_input)
        if root is None:
            logger.warning("release-blocker: no project root resolved, allowing stop")
            return None

        state_path = Path(root).joinpath(*self.RELEASE_STATE_PARTS)

        try:
            raw = state_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except OSError as exc:
            logger.warning(
                "release-blocker: could not read %s (%s), allowing stop", state_path, exc
            )
            return None

        try:
            state = json.loads(raw)
        except json.JSONDecodeError as exc:
            logger.warning(
                "release-blocker: %s is not valid JSON (%s), allowing stop", state_path, exc
            )
            return None

        if not isinstance(state, dict):
            logger.warning(
                "release-blocker: %s does not contain a JSON object, allowing stop", state_path
            )
            return None

        return state

    @staticmethod
    def _stopped_on_a_tool_error(hook_input: dict) -> bool:
        """True when the session stopped straight after a failed tool call.

        This guard is terminal at priority 8, so whatever it says is the ONLY
        thing the agent hears — it shadows `auto_continue_stop` at 10 entirely.
        That is correct for an ordinary stop, and wrong for this one: the
        tool-error branch answers with a specific, actionable directive (Read
        the file, then retry), and replacing it with "a release is in progress"
        tells the agent nothing about the error it just hit. Both handlers deny
        the stop, so standing down here costs the release nothing — the session
        continues either way, and this guard fires again on the next stop
        attempt, which by then carries no tool error.

        Reuses `get_transcript_reader` rather than re-parsing the transcript, so
        the two handlers cannot disagree about what "a tool error" means.
        """
        try:
            from claude_code_hooks_daemon.utils.stop_hook_helpers import get_transcript_reader
        except ImportError as exc:  # pragma: no cover - daemon always ships this
            logger.debug("release-blocker: no transcript helper (%s), staying active", exc)
            return False

        reader = get_transcript_reader(hook_input)
        if reader is None:
            return False
        return bool(reader.last_tool_result_was_error())

    def matches(self, hook_input: dict) -> bool:
        """Check if handler should trigger.

        Args:
            hook_input: Stop event data

        Returns:
            True if a release is in flight and the session must not end.
            False if no release state file exists, it cannot be read, or the
            stop_hook_active flag is set.
        """
        # Prevent infinite loops - check both snake_case and camelCase variants
        if hook_input.get("stop_hook_active") or hook_input.get("stopHookActive"):
            return False

        if self._stopped_on_a_tool_error(hook_input):
            logger.info("release-blocker: standing down so tool-error recovery can answer")
            return False

        state = self._read_release_state(hook_input)
        if state is None:
            return False

        return True

    @classmethod
    def _pipeline_paragraph(cls, mode: object) -> str:
        """Which pipeline the resumed release follows, from the state file's `mode`.

        A resumed session learns the mode only from here, so a hotfix release
        names its fast path. Anything other than the one known mode gets the
        standard pipeline: an unrecognised mode must never become a shortcut.
        """
        standard = (
            "Per the Acceptance Testing Gate in RELEASING.md (BLOCKING): you must "
            "execute the full acceptance playbook, and all acceptance tests must "
            "pass, before ending this session. "
            "RELEASING.md is the source of truth for what that covers — generate "
            "the current set with `./bin/hooks-daemon generate-playbook` rather "
            "than trusting a count quoted here, which would drift."
        )
        if mode == cls.MODE_HOTFIX:
            return (
                f"This is a HOTFIX release (mode: {cls.MODE_HOTFIX}): follow the "
                '"Hotfix fast path" section of RELEASING.md for every remaining '
                "step. Its Acceptance Testing Gate (BLOCKING) is Step 12.0's "
                "deterministic gates plus targeted acceptance tests for the "
                "handlers the hotfix changed, and all of them must pass before "
                "ending this session. The release pull request, the full Release "
                "gate CI run, the start-up budget gate, the merge freeze and "
                "Step 13 are unchanged."
            )
        if mode is None:
            return standard
        return (
            f"The state file records mode {mode!r}, which is not a known release "
            "mode, so the standard pipeline applies. " + standard
        )

    @classmethod
    def _is_still_assembling(cls, state: dict[str, Any]) -> bool:
        """True only when the state file PROVES the release is before the version bump.

        Needs a known mode (absent = standard, or hotfix) and a real, non-negative
        integer `last_completed_step` below the bump step. Both pipelines bump the
        version at the same step, so the mode only has to be recognised. Anything
        else (missing, string, float, bool, unknown mode) is doubt, and doubt keeps
        the guard on.
        """
        if state.get(cls._FIELD_MODE) not in (None, cls.MODE_HOTFIX):
            return False
        step = state.get(cls._FIELD_LAST_COMPLETED_STEP)
        if isinstance(step, bool) or not isinstance(step, int):
            return False
        return 0 <= step < RELEASE_STEP_GUARD_FROM

    def handle(self, hook_input: dict) -> HookResult:
        """Advise while a release is assembling, otherwise block the Stop.

        Before the version-bump step has completed nothing is bumped and no
        UNRELEASED/ directory has moved, so everything a stop leaves behind is
        pushed and resumable: the result is an ALLOW carrying a one-line
        advisory. From the step before the bump on (the bump happens inside
        Step 3), or
        whenever the step order cannot be read reliably, the Stop is denied.

        Args:
            hook_input: Stop event data, used to locate the release state file

        Returns:
            ALLOW with an advisory while assembling; otherwise HookResult with
            DENY decision and explanation referencing RELEASING.md
        """
        state = self._read_release_state(hook_input) or {}
        version = state.get(self._FIELD_VERSION, self._UNKNOWN)
        last_step = state.get(self._FIELD_LAST_COMPLETED_STEP, self._UNKNOWN)

        if self._is_still_assembling(state):
            return BlockingResult(
                decision=Decision.ALLOW,
                context=[
                    f"A release of version {version} is assembling (last completed "
                    f"step {last_step}, before the version bump in step "
                    f"{RELEASE_STEP_VERSION_BUMP}); resume from RELEASING.md. "
                    "The Stop guard blocks once step "
                    f"{RELEASE_STEP_GUARD_FROM} has completed."
                ],
            )

        state_file = "/".join(self.RELEASE_STATE_PARTS)

        reason = (
            "🚫 RELEASE IN PROGRESS: cannot end session while a release is unfinished\n\n"
            f"{state_file} records an authorised release of version {version}, "
            f"with last_completed_step: {last_step}. Resume from that step rather "
            "than restarting the release, and do not re-litigate whether it should "
            "happen — the file IS the authorisation.\n\n"
            f"{self._pipeline_paragraph(state.get(self._FIELD_MODE))}\n\n"
            "Abandoning a part-done release is its own broken state: version "
            "bumped, UNRELEASED/ directories moved, nothing tagged. Finish it, or "
            "revert it deliberately.\n\n"
            "There is NO secondary human publish gate: the /release invocation "
            "was the authorisation, and the pipeline's blocking gates are the "
            "only gates. Once the release pull request is merged (Step 13), "
            "PROCEED to tag and "
            "publish (Steps 14-15) and delete the state file after "
            "verification.\n\n"
            "ABORTING a failed gate: RELEASING.md mandates ABORT on any failed "
            "BLOCKING gate, and those gates are Steps 8-13 — below the step at "
            "which this guard stands down, so it will keep denying the Stop you "
            f"need in order to REPORT the abort. The route out is to close the "
            f"release pull request if one is open, then delete "
            f"{state_file}: with no state file there is no release in flight, "
            "which is exactly true once a release is abandoned. Then tell the "
            "human WHICH gate failed and what must be fixed, and say plainly "
            "that the release is ABORTED.\n\n"
            "Do NOT delete it merely to end the session. First try the cheaper "
            "move: most gate failures are yours to fix — fix, re-run the gate, "
            "and continue (the FAIL-FAST cycle restarts acceptance testing from "
            "the beginning by design). Deleting the file discards the recorded "
            "authorisation, so no later session can resume this release; it is "
            "the abort action, not a pause button.\n\n"
            "See CLAUDE/Plan/Completed/00060-release-blocker-handler/example-context.md "
            "for examples of AI acceptance test avoidance behaviour.\n\n"
            "To disable: handlers.stop.release_blocker (set enabled: false)"
        )
        return HookResult(
            decision=Decision.DENY, reason=f"{RuleFormatter().headline(_RULE)}\n\n{reason}"
        )

    def get_rules(self) -> list[Rule]:
        """The rule behind this handler's one deny."""
        return [_RULE]

    def get_claude_md(self) -> str | None:
        return None

    def get_acceptance_tests(self) -> list:
        """Return acceptance tests for this handler.

        Note: This handler is difficult to test in acceptance testing because:
        1. Stop event tests require Claude to naturally stop (not triggerable on demand)
        2. Handler triggers on the presence of the release state file, which only
           `/release` should create
        3. During actual releases, we WANT the handler to block (that's the point)

        The handler is verified by:
        - Unit tests (state file present/absent/malformed, authorisation gate)
        - Integration tests (response format validation)
        - Daemon load verification (handler registers successfully)
        - Manual testing during actual releases
        """
        from claude_code_hooks_daemon.core import AcceptanceTest, TestType

        return [
            AcceptanceTest(
                title="Release blocker handler - verified by unit tests only",
                test_type=TestType.CONTEXT,
                command='echo "placeholder"',
                description=(
                    "This handler cannot be tested via acceptance testing because:\n"
                    "1. Stop events fire when Claude finishes responding (not triggerable)\n"
                    "2. Handler triggers on untracked/release-state.json, which only\n"
                    "   /release should create — synthesising one would assert an\n"
                    "   authorisation no human gave\n"
                    "3. During releases, handler should block (testing would require "
                    "temporarily faking release state)\n\n"
                    "Verified by: Unit tests + Integration tests + Daemon load"
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="Stop event handler - verified by unit/integration tests",
                requires_event="Stop event",
            ),
        ]
