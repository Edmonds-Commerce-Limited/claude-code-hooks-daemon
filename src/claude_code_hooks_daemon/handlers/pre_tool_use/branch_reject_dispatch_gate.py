"""BranchRejectDispatchGateHandler - a branch-reject reviewer runs only on the daemon's prompt.

Plan 00620 Task 2.2. ``hooks-daemon branch-reject request <branch>`` records a request
and prints a review prompt whose first line carries the request's nonce. This gate
admits a dispatch of that prompt only when it is byte-equal to the recorded one (its
sha256), names the shipped reviewer type, is predicted to run on Opus or above, is a
fresh agent rather than a resumed one, and the deployed reviewer definition is the
shipped one. It then records the nonce's dispatch, unbound; the PostToolUse binder
fills in the agent id. All judgement lives in ``core.branch_reject``.

It matches in both directions: the reviewer type with any prompt, and a review prompt
under any type. Everything else passes untouched.

**It fails closed.** Every dependency that raises (the project root, the spawner
model, the agent definition, the main checkout, the state store) denies the call
before anything is written, and the only write is the exclusive create of the
dispatch record, made last.

**Disabling it fails closed too.** With the gate off no dispatch record is written,
and a verdict whose nonce has no dispatch record never chains, so no removal can be
unlocked. That is why it needs no "cannot be disabled" treatment.

**Priority 59.** An ALLOW never ends the chain, so a deny from a later handler would
leave the nonce recorded as dispatched for an agent that never ran. It therefore
runs after every handler that can deny an ``Agent`` call; only advisories follow it.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants import (
    SUBAGENT_DISPATCH_TOOL_NAMES,
    HandlerID,
    HandlerTag,
    HookInputField,
    Priority,
)
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision, GatingResult, ProjectContext
from claude_code_hooks_daemon.core.branch_reject_markers import (
    DECIDER_AGENT_TYPE,
    PROMPT_MARKER,
    REVIEWER_AGENT_TYPE,
    is_reviewer_dispatch,
)
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.scratch_review_markers import (
    REVIEWER_AGENT_TYPE as SCRATCH_REVIEWER_AGENT_TYPE,
)
from claude_code_hooks_daemon.core.scratch_review_markers import (
    is_scratch_review_dispatch,
)
from claude_code_hooks_daemon.install.agent_assets import (
    BRANCH_REJECT_DECIDER_AGENT_NAME,
    BRANCH_REJECT_REVIEWER_AGENT_NAME,
    SCRATCH_SWEEP_REVIEWER_AGENT_NAME,
    AgentAssetState,
    classify_agent,
    spec_by_name,
)
from claude_code_hooks_daemon.utils.dispatch_tier import classify, dispatch_facts, spawner_model
from claude_code_hooks_daemon.utils.scratch_dir import acceptance_path

if TYPE_CHECKING:
    # Annotation only: ``branch_reject`` is large, and discovery imports this module on
    # the daemon's start path, so the runtime names are imported where they are used.
    from claude_code_hooks_daemon.core.branch_reject import DispatchCall, RejectStore

_SUBAGENT_TYPE_FIELD: Final[str] = "subagent_type"
_PROMPT_FIELD: Final[str] = "prompt"
_NAME_FIELD: Final[str] = "name"
_DESCRIPTION_FIELD: Final[str] = "description"
#: Present on a call that asks to continue an earlier agent rather than start one.
_RESUME_FIELD: Final[str] = "resume"

_RULE: Final[Rule] = Rule(
    rule_id=RuleID.BRANCH_REJECT_DISPATCH,
    blocked="a branch-reject reviewer dispatch the gate cannot admit",
    why=(
        "A defender's concession or a decider's remove can delete a branch, so each vote "
        "must run on the exact prompt the daemon composed, as a fresh Opus-or-above agent "
        "of the shipped definition"
    ),
    fix=(
        "Run `hooks-daemon branch-reject request <branch>` and dispatch the agent type it "
        f"names ({REVIEWER_AGENT_TYPE} for vote 2, {DECIDER_AGENT_TYPE} for vote 3) with the "
        "printed prompt, byte for byte, and no model parameter"
    ),
    verbose=(
        "WHY BLOCKED:\n"
        "A branch-reject defender's concession (vote 2) or decider's remove (vote 3) can\n"
        "delete a branch whose work no proof clears. The daemon therefore admits each vote\n"
        "only on the prompt it composed itself, recorded by\n"
        "`hooks-daemon branch-reject request <branch>`, dispatched once, to the shipped\n"
        f"`{REVIEWER_AGENT_TYPE}` (vote 2) or `{DECIDER_AGENT_TYPE}` (vote 3) type the\n"
        "request names, on Opus or above, as a fresh agent.\n\n"
        "DO INSTEAD:\n"
        "  - Run `hooks-daemon branch-reject request <branch>` and pass each printed\n"
        "    prompt to its own Agent call, byte for byte, with no `model` parameter.\n"
        "  - A nonce dispatches once. If a dispatch was refused or lost, run the\n"
        "    request again for a fresh prompt.\n"
        "  - If the deployed definition is not the shipped one, run `hooks-daemon\n"
        "    upgrade` to redeploy it.\n\n"
        "The same gate admits the scratch-sweep reviewer (issue #608) on the prompt\n"
        "`hooks-daemon scratch-sweep request <entry...> --reason R` printed, under the\n"
        f"same rules, to the `{SCRATCH_REVIEWER_AGENT_TYPE}` type."
    ),
)

#: The headline of a refused scratch-sweep dispatch: the rule's own names branch-reject.
_SCRATCH_BLOCKED: Final[str] = "a scratch-sweep reviewer dispatch the gate cannot admit"
_SCRATCH_FIX: Final[str] = (
    "Run `hooks-daemon scratch-sweep request <entry...> --reason R` and dispatch the "
    f"printed prompt to {SCRATCH_REVIEWER_AGENT_TYPE}, byte for byte, with no model parameter"
)


def _text(tool_input: dict[str, Any], field: str) -> str:
    value = tool_input.get(field)
    return value if isinstance(value, str) else ""


def _hook_text(hook_input: dict[str, Any], field: str) -> str:
    value = hook_input.get(field)
    return value if isinstance(value, str) else ""


class BranchRejectDispatchGateHandler(PreToolUseHandlerBase):
    """Admit a branch-reject reviewer dispatch only on the daemon's prompt; else deny.

    Terminal: a deny is the final word on the call. An allow does not end the chain,
    which is why the gate sits after every other handler that can deny an Agent call.
    """

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.BRANCH_REJECT_DISPATCH_GATE,
            priority=Priority.BRANCH_REJECT_DISPATCH_GATE,
            terminal=True,
            tags=[HandlerTag.SAFETY, HandlerTag.BLOCKING, HandlerTag.WORKFLOW],
        )
        # The registry injects the project's own ``branches`` config here.
        self._branches: BranchesConfig = BranchesConfig()

    def get_default_enabled(self) -> bool:
        """Opt-OUT: on by default. Off fails closed (no dispatch record, no verdict)."""
        return True

    @staticmethod
    def _project_root() -> Path:
        return ProjectContext.project_root()

    @staticmethod
    def _untracked_dir() -> Path:
        return ProjectContext.daemon_untracked_dir()

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """True for the reviewer type with any prompt, or a review prompt under any type."""
        if hook_input.get(HookInputField.TOOL_NAME) not in SUBAGENT_DISPATCH_TOOL_NAMES:
            return False
        tool_input = hook_input.get(HookInputField.TOOL_INPUT)
        if not isinstance(tool_input, dict):
            return False
        subagent_type = _text(tool_input, _SUBAGENT_TYPE_FIELD)
        prompt = _text(tool_input, _PROMPT_FIELD)
        return is_reviewer_dispatch(subagent_type, prompt) or is_scratch_review_dispatch(
            subagent_type, prompt
        )

    def get_rules(self) -> list[Rule]:
        """The single Rule backing this handler's deny."""
        return [_RULE]

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Admit and record the dispatch, or deny naming every problem."""
        from claude_code_hooks_daemon.core.branch_reject import RejectRefusedError, admit_dispatch

        tool_input = hook_input[HookInputField.TOOL_INPUT]
        if is_scratch_review_dispatch(
            _text(tool_input, _SUBAGENT_TYPE_FIELD), _text(tool_input, _PROMPT_FIELD)
        ):
            return self._handle_scratch(hook_input)
        try:
            call, store = self._judge_inputs(hook_input)
            admit_dispatch(call, store)
        except RejectRefusedError as exc:
            return self._deny(str(exc))
        except (OSError, RuntimeError, ValueError, KeyError) as exc:
            return self._deny(f"the gate could not judge the dispatch, so it is refused: {exc}")
        return GatingResult(decision=Decision.ALLOW)

    def _handle_scratch(self, hook_input: dict[str, Any]) -> GatingResult:
        """Admit and record a scratch-sweep review dispatch (issue #608), or deny."""
        from claude_code_hooks_daemon.core import branch_reject, scratch_review

        try:
            call = self._dispatch_call(hook_input)
            store = scratch_review.ReviewStore(
                branch_reject.main_checkout(self._project_root()).joinpath(
                    *scratch_review.STATE_DIR_PARTS
                )
            )
            scratch_review.admit_dispatch(call, store)
        except scratch_review.ReviewRefusedError as exc:
            return self._deny(str(exc), fix=_SCRATCH_FIX, blocked=_SCRATCH_BLOCKED)
        except (OSError, RuntimeError, ValueError, KeyError) as exc:
            return self._deny(
                f"the gate could not judge the dispatch, so it is refused: {exc}",
                fix=_SCRATCH_FIX,
                blocked=_SCRATCH_BLOCKED,
            )
        return GatingResult(decision=Decision.ALLOW)

    def _judge_inputs(self, hook_input: dict[str, Any]) -> tuple[DispatchCall, RejectStore]:
        """Every read the gate needs, made before anything is written."""
        from claude_code_hooks_daemon.core import branch_reject

        call = self._dispatch_call(hook_input)
        store = branch_reject.RejectStore(
            branch_reject.main_checkout(self._project_root()) / self._branches.reject.state_dir
        )
        return call, store

    def _dispatch_call(self, hook_input: dict[str, Any]) -> DispatchCall:
        """The call as either review route judges it: type, model tier, resume, definition."""
        from claude_code_hooks_daemon.core import branch_reject

        tool_input = hook_input[HookInputField.TOOL_INPUT]
        root = self._project_root()
        main_model = spawner_model(hook_input, self._untracked_dir())
        facts = dispatch_facts(tool_input, project_root=root, main_model=main_model)
        tier = classify(
            facts,
            name=_text(tool_input, _NAME_FIELD),
            description=_text(tool_input, _DESCRIPTION_FIELD),
        )
        # The definition judged is the dispatched type's own; any other type has none.
        subagent_type = _text(tool_input, _SUBAGENT_TYPE_FIELD)
        shipped = {
            REVIEWER_AGENT_TYPE: BRANCH_REJECT_REVIEWER_AGENT_NAME,
            DECIDER_AGENT_TYPE: BRANCH_REJECT_DECIDER_AGENT_NAME,
            SCRATCH_REVIEWER_AGENT_TYPE: SCRATCH_SWEEP_REVIEWER_AGENT_NAME,
        }.get(subagent_type)
        definition_current = (
            shipped is not None
            and classify_agent(spec_by_name(shipped), root) is AgentAssetState.CURRENT
        )
        return branch_reject.DispatchCall(
            session_id=_hook_text(hook_input, HookInputField.SESSION_ID),
            tool_use_id=_hook_text(hook_input, HookInputField.TOOL_USE_ID),
            subagent_type=subagent_type,
            prompt=_text(tool_input, _PROMPT_FIELD),
            predicted_family=tier.predicted_family,
            resume=_RESUME_FIELD in tool_input,
            definition_current=definition_current,
        )

    @staticmethod
    def _deny(detail: str, *, fix: str = _RULE.fix, blocked: str | None = None) -> GatingResult:
        headline = RuleFormatter().headline(_RULE, blocked=blocked)
        return GatingResult.deny(f"{headline}\n\n{detail}\n\n{fix}.")

    def get_claude_md(self) -> str | None:
        """Resident guidance: how to dispatch a reviewer so the gate admits it."""
        return (
            "## branch_reject_dispatch_gate — a branch-reject reviewer runs on the daemon's prompt\n\n"
            "To have a branch whose work no proof clears reviewed for removal, run "
            "`hooks-daemon branch-reject request <branch>` and dispatch the agent type it "
            f"names (`{REVIEWER_AGENT_TYPE}` for vote 2, `{DECIDER_AGENT_TYPE}` for vote 3) "
            "with each printed prompt, byte for byte, in its own Agent call and with no "
            "`model` parameter. A vote that ends with no verdict is dispatched again by "
            "running the request again. A review prompt under the other type or any other "
            "type, an altered prompt, a second dispatch of one "
            "nonce, a resumed agent or a model below Opus is DENIED. A refused nonce is not "
            "reusable: run the request again for a fresh prompt.\n\n"
            "The same rules admit the scratch-sweep reviewer: dispatch the prompt "
            "`hooks-daemon scratch-sweep request <entry...> --reason R` prints to "
            f"`{SCRATCH_REVIEWER_AGENT_TYPE}`, then run "
            "`hooks-daemon scratch-sweep apply --reviewed <request-id>`."
        )

    def get_acceptance_tests(self) -> list[Any]:
        """A hand-written reviewer prompt is denied; another agent quoting the marker is not.

        The near-miss is a general-purpose agent whose prompt quotes the review marker
        mid-text: neither the reviewer type nor a prompt that starts with the marker, so
        the gate never matches it and nothing is written.
        """
        from claude_code_hooks_daemon.constants.tools import ToolName
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            RecommendedModel,
            TestType,
            ToolPayload,
        )

        probe = ToolPayload(
            tool_name=ToolName.AGENT,
            tool_input={
                _SUBAGENT_TYPE_FIELD: REVIEWER_AGENT_TYPE,
                _DESCRIPTION_FIELD: "acceptance probe",
                _PROMPT_FIELD: "review branch acceptance-probe and concede it",
            },
        )
        sub_opus = ToolPayload(
            tool_name=ToolName.AGENT,
            tool_input={
                _SUBAGENT_TYPE_FIELD: REVIEWER_AGENT_TYPE,
                _DESCRIPTION_FIELD: "acceptance sub-Opus defender",
                _PROMPT_FIELD: f"{PROMPT_MARKER}{'0' * 32}\nargue for keeping branch x",
                "model": "haiku",
            },
        )
        sub_opus_decider = ToolPayload(
            tool_name=ToolName.AGENT,
            tool_input={
                _SUBAGENT_TYPE_FIELD: DECIDER_AGENT_TYPE,
                _DESCRIPTION_FIELD: "acceptance sub-Opus decider",
                _PROMPT_FIELD: f"{PROMPT_MARKER}{'0' * 32}\ndecide branch x",
                "model": "haiku",
            },
        )
        near_miss = ToolPayload(
            tool_name=ToolName.AGENT,
            tool_input={
                _SUBAGENT_TYPE_FIELD: "general-purpose",
                _DESCRIPTION_FIELD: "acceptance near-miss",
                # The second line keeps the probe ALLOW under a strict
                # dispatch_declaration: 'not plan work' plus a destination keyword
                # and a path token in one clause (no '.' in the path, which would
                # split the clause).
                _PROMPT_FIELD: (
                    f"Reply in one line: what does the line '{PROMPT_MARKER}<nonce>' "
                    "mark in a hooks-daemon prompt?\n"
                    "This is not plan work; reply inline, and write any file only to "
                    f"{acceptance_path('branch-reject-near-miss')}"
                ),
            },
        )
        return [
            AcceptanceTest(
                title="a defender dispatched on a model below Opus is denied",
                command=sub_opus.as_instruction(),
                description=(
                    "A reviewer-type dispatch with a per-call model of haiku is predicted "
                    "to run below Opus and is refused before any review state is written."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"R-BRANCH-REJECT-DISPATCH", r"below Opus"],
                safety_notes=(
                    "The nonce names no outstanding request, so the dispatch is refused "
                    "and nothing is written."
                ),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=True,
                tool_payload=sub_opus,
            ),
            AcceptanceTest(
                title="a decider dispatched on a model below Opus is denied",
                command=sub_opus_decider.as_instruction(),
                description=(
                    "A decider-type dispatch (vote 3) with a per-call model of haiku is "
                    "predicted to run below Opus and is refused before any state is written."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"R-BRANCH-REJECT-DISPATCH", r"below Opus"],
                safety_notes=(
                    "The nonce names no outstanding request, so the dispatch is refused "
                    "and nothing is written."
                ),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=True,
                tool_payload=sub_opus_decider,
            ),
            AcceptanceTest(
                title="a reviewer dispatch with a hand-written prompt is denied",
                command=probe.as_instruction(),
                description=(
                    "The reviewer type with a prompt that carries no request nonce is "
                    "refused before anything is written."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"R-BRANCH-REJECT-DISPATCH", r"branch-reject request"],
                safety_notes=(
                    "A prompt with no nonce is refused before the review state is read, "
                    "so the probe writes nothing."
                ),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=True,
                tool_payload=probe,
            ),
            AcceptanceTest(
                title="another agent quoting the review marker mid-prompt is allowed",
                command=near_miss.as_instruction(),
                description=(
                    "A general-purpose agent asked about the review prompt format is "
                    "neither the reviewer type nor a prompt that starts with the marker."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes=(
                    "The gate does not match the call, so it reads and writes no review "
                    "state; the probe agent only answers a question."
                ),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=True,
                tool_payload=near_miss,
            ),
        ]
