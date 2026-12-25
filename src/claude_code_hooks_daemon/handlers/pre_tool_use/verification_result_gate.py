"""Flag a verifier whose result nothing consumes before a mutator runs.

A field report recorded an `ansible-lint` that exited 2, had its exit code
CAPTURED AND PRINTED, had its full diagnosis PRINTED — and was then followed by
`git add`, `git commit` and `git push` in the same Bash invocation. An
unloadable play sat on the default branch for one commit. The failure was not
that nobody ran the check; it is that **nothing consumed the check's result**.

**The separator in that incident was a NEWLINE, not a `;`.** The lint was on
line 1 and the commit on line 3. A handler scanning for `;` between commands
inspects line 1, finds its internal `;`s, and never connects them to the commit
two lines down — so the obvious implementation misses the very bug that
prompted it. `split_unquoted` already accepts a separator tuple and both
existing callers already include ``"\\n"``; this handler uses the same shared
scanner rather than growing a third private one.

**This is NOT `;` → `&&` enforcement, which was considered and REJECTED.** That
rule is simultaneously leaky (it misses this incident) and noisy: `grep -q p f;
echo done` exits 1 on a legitimate no-match, `cmd > f 2>&1; echo "exit=$?"`
exists precisely to observe a failure, and a diagnostic sweep wants every
section even when a probe fails. A handler that fired on those would be mostly
wrong, and a handler that is mostly wrong gets switched off — leaving the
project worse off than with no gate at all.

Precision therefore comes from the TAXONOMY, not from separator analysis. Every
false-positive shape above contains no mutator at all, so it cannot fire
however its segments are separated.

See ``CLAUDE/Plan/00268-*/DESIGN-verifier-mutator.md``.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Final

from claude_code_hooks_daemon.constants import (
    HandlerID,
    HandlerTag,
    HookInputField,
    Priority,
    ToolName,
)
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import AcceptanceTest, Decision, GatingResult, get_data_layer
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.utils import get_bash_command
from claude_code_hooks_daemon.utils.bash_flags import (
    SPAN_SEPARATORS as _SPAN_SEPARATORS,
)
from claude_code_hooks_daemon.utils.bash_flags import (
    has_errexit,
    split_statements,
)
from claude_code_hooks_daemon.utils.command_evasion import (
    COMMAND_POSITION,
    GIT_INVOCATION,
    compile_command_name_pattern,
)
from claude_code_hooks_daemon.utils.shell_segmentation import (
    iter_shell_words,
    split_unquoted,
)

_MODE_WARN: Final = "warn"
_MODE_BLOCK: Final = "block"

# A statement whose head opens one of these consumes whatever came before it.
# This is what covers `rc=$?` followed by a branch, WITHOUT having to track the
# variable: if a conditional is present at all, the result reached a decision.
_CHAIN_BREAKING_HEADS: Final[tuple[str, ...]] = (
    "if",
    "elif",
    "case",
    "while",
    "until",
    "exit",
    "return",
)
_CHAIN_BREAKING_PATTERN: Final[re.Pattern[str]] = re.compile(
    rf"^\s*(?:{'|'.join(_CHAIN_BREAKING_HEADS)})\b"
)

# The flags that turn `ansible-playbook` from a machine-changing MUTATOR into a
# read-only VERIFIER. The same binary sits on both tables, separated by these.
_ANSIBLE_DRY_RUN_FLAGS: Final[tuple[str, ...]] = ("--syntax-check", "--check")


@dataclass(frozen=True)
class CommandSignature:
    """One entry in the verifier or mutator taxonomy.

    Attributes:
        name: A LITERAL command name, possibly several words (``go vet``).
            Never a regex -- a project can extend these tables from config, and
            a config entry must not be able to smuggle a pattern in.
        required_any_flags: At least ONE of these must appear in the command
            span. ANY rather than ALL because the flags that make a command
            read-only are alternatives, not a set: ``--syntax-check`` and
            ``--check`` each independently make ``ansible-playbook`` a verifier.
        forbidden_flags: If ANY of these appears, the signature does not match.
            Used for the mutator half of the same binary. One that takes a value
            also counts with it in the same word (``--contains=HEAD``).
        needs_operand: The signature matches only with a word behind the name that is
            neither an option nor a redirect: without one, `git tag` lists.
    """

    name: str
    required_any_flags: tuple[str, ...] = ()
    forbidden_flags: tuple[str, ...] = ()
    needs_operand: bool = False


# Verifiers: a non-zero exit means "do not proceed".
_VERIFIERS: Final[tuple[CommandSignature, ...]] = (
    CommandSignature("ansible-lint"),
    CommandSignature("ansible-playbook", required_any_flags=_ANSIBLE_DRY_RUN_FLAGS),
    CommandSignature("shellcheck"),
    CommandSignature("bash", required_any_flags=("-n",)),
    CommandSignature("pytest"),
    CommandSignature("ruff"),
    CommandSignature("mypy"),
    CommandSignature("golangci-lint"),
    CommandSignature("go vet"),
    CommandSignature("php", required_any_flags=("-l",)),
    CommandSignature("npm test"),
    CommandSignature("yamllint"),
    CommandSignature("hooks-daemon plan-qa"),
)

# The options with which `git tag` lists or verifies, whatever names stand beside them.
_TAG_READING_FLAGS: Final[tuple[str, ...]] = (
    "-l",
    "--list",
    "-v",
    "--verify",
    "--contains",
    "--no-contains",
    "--points-at",
    "--merged",
    "--no-merged",
)

_REDIRECT: Final[re.Pattern[str]] = re.compile(r"\d*[<>]")

# Mutators: state-changing, outward-facing, or hard to reverse.
_MUTATORS: Final[tuple[CommandSignature, ...]] = (
    CommandSignature("git add"),
    CommandSignature("git commit"),
    CommandSignature("git push"),
    CommandSignature("git tag", forbidden_flags=_TAG_READING_FLAGS, needs_operand=True),
    CommandSignature("gh pr create"),
    CommandSignature("gh issue create"),
    CommandSignature("gh pr merge"),
    CommandSignature("ansible-playbook", forbidden_flags=_ANSIBLE_DRY_RUN_FLAGS),
)

# Cheap pre-filter for `matches`: the first word of every mutator name. A Bash
# command containing none of these cannot possibly be a finding, which is most
# of them.
_MUTATOR_HEAD_WORDS: Final[frozenset[str]] = frozenset(
    signature.name.split()[0] for signature in _MUTATORS
)

_GIT: Final = "git"

# A span's start up to a git subcommand: reserved words, `env`, assignments,
# then `git` and its global options.
_GIT_SPAN_HEAD: Final = rf"{COMMAND_POSITION}{GIT_INVOCATION}"


#: N328: why a top-level `set -e` is not offered as a remedy. Worded around the
#: CURRENT harness behaviour, which could change upstream.
_PRELUDE_NOT_A_GATE: Final = (
    "A top-level `set -e` / `set -euo pipefail` is NOT a remedy: under the current "
    "Claude Code Bash tool the command runs inside an `&&` list, where bash ignores "
    "errexit, so the mutator still runs after the verifier fails."
)

_NOT_A_STYLE_RULE: Final = (
    "This is NOT a rule about `;` versus `&&`. Chaining every command is "
    "explicitly rejected — `grep -q` exits 1 on a legitimate no-match, and a "
    "diagnostic sweep wants every section. Only this specific pair is flagged."
)


def _remedy_block(verifier: str, mutator: str) -> str:
    """The list of forms that really consume a verifier's result."""
    return (
        "ANY of these consumes the result:\n"
        f"  {verifier} … && {mutator} …\n"
        f"  {verifier} … || {{ echo 'failed'; exit 1; }}\n"
        f'  {verifier} …; rc=$?; if [ "$rc" -ne 0 ]; then exit 1; fi\n'
        f"  bash -c 'set -euo pipefail; {verifier} …; {mutator} …'   "
        "# a fresh process, outside the harness's && list"
    )


def _compile_signature(name: str) -> re.Pattern[str]:
    """Anchor ``name`` at the start of a command span.

    ``git`` is special-cased because it accepts GLOBAL OPTIONS before its
    subcommand, and `git -C /path commit` reading "/path" as the subcommand is
    how a real guard in this codebase was walked past. Everything else goes
    through the shared helper.
    """
    words = name.split()
    if words[0] != _GIT or len(words) < 2:
        return compile_command_name_pattern(name)
    subcommand = r"\s+".join(re.escape(word) for word in words[1:])
    return re.compile(rf"{_GIT_SPAN_HEAD}{subcommand}(?=\s|$)")


def _compile_table(
    signatures: tuple[CommandSignature, ...],
) -> tuple[tuple[CommandSignature, re.Pattern[str]], ...]:
    return tuple((signature, _compile_signature(signature.name)) for signature in signatures)


_COMPILED_VERIFIERS: Final = _compile_table(_VERIFIERS)
_COMPILED_MUTATORS: Final = _compile_table(_MUTATORS)


def _words_until_comment(text: str) -> list[str]:
    """The words of ``text`` as the shell splits them, quotes kept, up to a comment.

    A quoted message stays one word, so an option named inside it is no option. A word
    whose extent a substitution hides is given as an empty one and ends the list.
    """
    words: list[str] = []
    for word in iter_shell_words(text):
        if word is None:
            return [*words, ""]
        if word.startswith("#"):
            break
        words.append(word)
    return words


def _signature_matches(signature: CommandSignature, pattern: re.Pattern[str], span: str) -> bool:
    found = pattern.search(span)
    if found is None:
        return False
    if signature.needs_operand and not any(
        not word.startswith("-") and _REDIRECT.match(word) is None
        for word in _words_until_comment(span[found.end() :])
    ):
        return False
    if signature.required_any_flags and not any(
        flag in span.split() for flag in signature.required_any_flags
    ):
        return False
    return not any(
        word.partition("=")[0] in signature.forbidden_flags for word in _words_until_comment(span)
    )


def _first_match(
    table: tuple[tuple[CommandSignature, re.Pattern[str]], ...], span: str
) -> CommandSignature | None:
    for signature, pattern in table:
        if _signature_matches(signature, pattern, span):
            return signature
    return None


def statements_contain_mutator(statements: Iterable[str]) -> bool:
    """True when any statement carries a built-in mutator signature.

    Public for ``bash_safe_mode`` (Plan 00270), whose ``only_with_mutator``
    scope filter must agree with THIS handler's mutator taxonomy — a second
    copy of the table would drift. Verifier signatures beat mutator ones per
    span, so ``ansible-playbook --syntax-check`` never counts as a mutator.
    A project's ``extra_mutators`` config deliberately does NOT widen
    ``only_with_mutator``'s scope — only the built-in table is consulted here.
    """
    return any(
        VerificationResultGateHandler._classify(statement, _COMPILED_MUTATORS, _COMPILED_VERIFIERS)
        is not None
        for statement in statements
    )


@dataclass(frozen=True)
class _Finding:
    """A verifier and the later mutator its result never gated."""

    verifier: str
    mutator: str


class VerificationResultGateHandler(PreToolUseHandlerBase):
    """Advise when a verifier's exit status is never consumed before a mutator.

    Configuration options (set via config YAML):
        mode: "warn" (default) or "block".
        extra_verifiers: list[str] - additional literal verifier command names.
        extra_mutators: list[str] - additional literal mutator command names.

    Both extension options are ADDITIVE only, deliberately. A project that
    could REPLACE the mutator table could silently empty it, and a gate nobody
    can tell is off is worse than one that is loud.
    """

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.VERIFICATION_RESULT_GATE,
            priority=Priority.VERIFICATION_RESULT_GATE,
            terminal=False,
            # Plan 00466 n24 security review, M3: a heuristic pattern
            # detector that, by its own docstring, is expected to be
            # imperfect -- an explicit, deliberate opt-out from structural
            # fail-closed, not an oversight.
            tags=[
                HandlerTag.VALIDATION,
                HandlerTag.QA_ENFORCEMENT,
                HandlerTag.NON_TERMINAL,
                HandlerTag.ADVISORY,
            ],
        )
        # Config options: set via setattr AFTER __init__.
        self._mode: str = _MODE_WARN
        self._extra_verifiers: Any = None
        self._extra_mutators: Any = None
        # Single deny concept (Plan 00116): the block-mode path only. The
        # warn-mode advisory (context/guidance) is UNCHANGED — Decision C
        # rules apply to the deny path, and this handler's advisory content
        # is already dynamic per-finding, matching pre-migration behaviour.
        self._rule = Rule(
            rule_id=RuleID.VERIFICATION_RESULT_NOT_CONSUMED,
            blocked="a verifier followed by a mutator with nothing consuming the result",
            why="The verifier can fail and the mutator would still run",
            fix=(
                "Gate with `&&`, `|| exit 1`, an explicit exit-code check, or run the "
                "statements in `bash -c 'set -euo pipefail; …'`"
            ),
            verbose=(
                "Note a NEWLINE separates commands exactly as `;` does — the two "
                "halves being on different lines does not gate anything.\n\n"
                f"{_remedy_block('verifier', 'mutator')}\n\n"
                f"{_PRELUDE_NOT_A_GATE}\n\n"
                f"{_NOT_A_STYLE_RULE}"
            ),
        )
        self._formatter = RuleFormatter()

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Cheap pre-filter: a Bash command that could contain a mutator."""
        if hook_input.get(HookInputField.TOOL_NAME) != ToolName.BASH:
            return False
        command = get_bash_command(hook_input)
        if not command:
            return False
        return any(word in command for word in self._mutator_head_words())

    def get_rules(self) -> list[Rule]:
        """Return the single Rule backing this handler's block-mode deny path."""
        return [self._rule]

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Report a verifier whose result nothing consumed before a mutator.

        The block-mode DENY path is verbose-first/terse-after per
        (transcript_path, rule_id) via the shared DisclosureTracker
        (Plan 00116, Decision G/C: rules apply to the deny path only). The
        warn-mode advisory (context/guidance) is UNCHANGED.
        """
        command = get_bash_command(hook_input)
        finding = self._find(command) if command else None
        if finding is None:
            return GatingResult(decision=Decision.ALLOW)

        if self._mode == _MODE_BLOCK:
            transcript_path = hook_input.get(HookInputField.TRANSCRIPT_PATH)
            tracker = get_data_layer().disclosure
            rule_id = RuleID.VERIFICATION_RESULT_NOT_CONSUMED

            if transcript_path and tracker.was_disclosed(transcript_path, rule_id):
                reason = (
                    f"{self._formatter.terse(self._rule)}\n\n"
                    f"`{finding.verifier}` → `{finding.mutator}`"
                )
            else:
                if transcript_path:
                    tracker.mark_disclosed(transcript_path, rule_id)
                reason = self._block_message(finding)
            return GatingResult(decision=Decision.DENY, reason=reason)
        return GatingResult(
            decision=Decision.ALLOW,
            context=[
                f"`{finding.verifier}` can fail here and `{finding.mutator}` "
                "would still run — nothing consumes the result.",
            ],
            guidance=self._message(finding),
        )

    def _find(self, command: str) -> _Finding | None:
        """Locate a verifier followed by an ungated mutator, or None."""
        if not command:
            return None

        statements = split_statements(command, heredoc_bodies_executable=True)

        if self._fresh_process_sets_errexit(command, statements):
            return None

        verifiers = _COMPILED_VERIFIERS + _compile_table(self._extra("_extra_verifiers"))
        mutators = _COMPILED_MUTATORS + _compile_table(self._extra("_extra_mutators"))

        pending: str | None = None
        for statement in statements:
            if pending is not None:
                if _CHAIN_BREAKING_PATTERN.match(statement):
                    pending = None
                    continue
                mutator = self._classify(statement, mutators, verifiers)
                if mutator is not None:
                    return _Finding(verifier=pending, mutator=mutator)

            found = self._classify(statement, verifiers, ())
            if found is not None:
                pending = found

        return None

    @staticmethod
    def _fresh_process_sets_errexit(command: str, statements: list[str]) -> bool:
        """True when errexit is declared by a script a FRESH bash process runs.

        N328: the Claude Code Bash tool runs the whole command inside an `&&`
        list, where bash ignores errexit, so a top-level `set -e` (or one in a
        `{ }` group or subshell) stops nothing and consumes no result. Only a
        script run by a new process -- a heredoc body fed to an interpreter --
        is outside that list. Those body statements are exactly the ones the
        executable-body view has that the outer view does not.
        """
        outer = Counter(split_statements(command))
        body_statements = list((Counter(statements) - outer).elements())
        return has_errexit(body_statements)

    @staticmethod
    def _classify(
        statement: str,
        table: tuple[tuple[CommandSignature, re.Pattern[str]], ...],
        beaten_by: tuple[tuple[CommandSignature, re.Pattern[str]], ...],
    ) -> str | None:
        """Name of the first ``table`` signature matching a span of ``statement``.

        ``beaten_by`` is consulted FIRST for each span. That ordering is what
        keeps `ansible-playbook --syntax-check` off the mutator table: the same
        binary appears on both, separated only by a flag, and the read-only
        reading must win.
        """
        for span in split_unquoted(statement, _SPAN_SEPARATORS):
            if _first_match(beaten_by, span) is not None:
                continue
            signature = _first_match(table, span)
            if signature is not None:
                return signature.name
        return None

    def _extra(self, attribute: str) -> tuple[CommandSignature, ...]:
        """Parse an additive config list, ignoring anything malformed.

        Options arrive by blind ``setattr`` from YAML, so the type is not
        trusted. A bad entry is skipped rather than raised on: this handler is
        advisory, and a typo in one project's config must not take the daemon
        down.
        """
        value = getattr(self, attribute, None)
        if not isinstance(value, list):
            return ()
        return tuple(
            CommandSignature(entry.strip())
            for entry in value
            if isinstance(entry, str) and entry.strip()
        )

    def _mutator_head_words(self) -> frozenset[str]:
        extra = self._extra("_extra_mutators")
        if not extra:
            return _MUTATOR_HEAD_WORDS
        return _MUTATOR_HEAD_WORDS | {signature.name.split()[0] for signature in extra}

    @staticmethod
    def _message(finding: _Finding) -> str:
        return (
            f"VERIFICATION RESULT NOT CONSUMED: `{finding.verifier}` → `{finding.mutator}`\n\n"
            f"`{finding.verifier}` can fail in this command and `{finding.mutator}` "
            "would still run. A check whose outcome nothing acts on is not a check.\n\n"
            "Note a NEWLINE separates commands exactly as `;` does — the two halves "
            "being on different lines does not gate anything.\n\n"
            f"{_remedy_block(finding.verifier, finding.mutator)}\n\n"
            f"{_PRELUDE_NOT_A_GATE}\n\n"
            f"{_NOT_A_STYLE_RULE}"
        )

    @staticmethod
    def _block_message(finding: _Finding) -> str:
        """First-fire (verbose) block-mode message, leading with the rule ID.

        Reuses ``_message``'s rich, per-finding-specific prose (the verifier
        and mutator names are dynamic per call, which a static
        ``Rule.verbose`` cannot carry — Migration Pattern) with the rule_id
        prefix the Plan 00116 parity contract requires.
        """
        return (
            f"BLOCKED [{RuleID.VERIFICATION_RESULT_NOT_CONSUMED}]: "
            f"`{finding.verifier}` → `{finding.mutator}`\n\n"
            f"`{finding.verifier}` can fail in this command and `{finding.mutator}` "
            "would still run. A check whose outcome nothing acts on is not a check.\n\n"
            "Note a NEWLINE separates commands exactly as `;` does — the two halves "
            "being on different lines does not gate anything.\n\n"
            f"{_remedy_block(finding.verifier, finding.mutator)}\n\n"
            f"{_PRELUDE_NOT_A_GATE}\n\n"
            f"{_NOT_A_STYLE_RULE}"
        )

    def get_claude_md(self) -> str | None:
        return (
            "## verification_result_gate — a check's result must be consumed\n\n"
            "Flagged: a **verifier** (`ansible-lint`, `shellcheck`, `pytest`, `ruff`, "
            "`mypy`, `yamllint`, `go vet`, `bash -n`, `php -l`, `golangci-lint`, "
            "`npm test`, `ansible-playbook --syntax-check`) followed by a **mutator** "
            "(`git add`/`commit`/`push`/`tag`, `gh pr create`/`gh issue create`/"
            "`gh pr merge`, a real `ansible-playbook` run) in the SAME Bash "
            "invocation, with nothing consuming the verifier's exit status.\n\n"
            "**A NEWLINE separates commands exactly as `;` does.** Putting the lint on "
            "one line and the commit on the next gates nothing — that is precisely how "
            "an unloadable file reached a default branch: the lint failed, its exit "
            "code was printed, and the commit ran anyway.\n\n"
            '**Printing `$?` is not consuming it.** `echo "exit=$?"` reports the '
            "result; it does not act on it.\n\n"
            "**Any of these is accepted** — use whichever fits:\n\n"
            "- `verifier … && mutator …`\n"
            "- `verifier … || { echo failed; exit 1; }`\n"
            "- `verifier …; rc=$?` then an `if`/`case` that branches on it\n"
            "- the statements run in a fresh process whose own script sets errexit: "
            "`bash -c 'set -euo pipefail; verifier …; mutator …'` or "
            "`bash <<'EOF'` with `set -euo pipefail` inside the body\n\n"
            "**A top-level `set -e` / `set -euo pipefail` is NOT accepted.** Under the "
            "current Claude Code Bash tool the command runs inside an `&&` list, where "
            "bash ignores errexit, so a failing verifier does not stop the mutator. "
            "`{ set -e; …; }` and `( set -e; … )` are no different.\n\n"
            "**This is NOT a style rule about `;` versus `&&`.** Blanket chaining was "
            "considered and rejected: `grep -q p f; echo done` exits 1 on a legitimate "
            'no-match, `cmd > f 2>&1; echo "exit=$?"` exists to observe a failure, and '
            "a labelled diagnostic sweep wants every section even when a probe fails. "
            "None of those contains a mutator, so none of them fires here.\n\n"
            "Ships advisory (`mode: warn`). Set "
            "`handlers.pre_tool_use.verification_result_gate.options.mode: block` to "
            "deny instead; extend the tables additively with `extra_verifiers` / "
            "`extra_mutators`."
        )

    def get_acceptance_tests(self) -> list[Any]:
        """Return acceptance tests for the verification result gate.

        Both use a real verifier name with ``--help``, which runs nothing and
        changes nothing, paired with a ``git add --dry-run README.md`` that is equally
        read-only. The handler judges the SHAPE of the invocation, so a safe
        pair exercises it exactly as a dangerous one would.
        """
        from claude_code_hooks_daemon.core import RecommendedModel, TestType

        return [
            AcceptanceTest(
                title="Verification result gate - newline-separated verifier then mutator",
                command=(
                    'MUST_SKIP_SAFE_MODE_BECAUSE="acceptance probe"; '
                    "yamllint --version\ngit add --dry-run README.md"
                ),
                dispatch_as_bash=True,
                description=(
                    "The motivating shape, with a newline as the separator. Advisory "
                    "by default: the command runs and the context names the pair. "
                    "bash_safe_mode (strict by default) denies an unguarded sequence "
                    "before this gate speaks, so the probe declares the skip."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[r"yamllint", r"git add"],
                safety_notes="--version and --dry-run change nothing.",
                test_type=TestType.ADVISORY,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="Verification result gate - a set -e prelude does not gate the pair",
                command="set -euo pipefail; yamllint --version; git add --dry-run README.md",
                dispatch_as_bash=True,
                description=(
                    "Under the current Claude Code Bash tool a top-level `set -e` "
                    "does not stop the command, so it must not count as consuming "
                    "the verifier's result (N328). The prelude satisfies "
                    "bash_safe_mode, so only this gate speaks. Advisory by default: "
                    "the command runs and the context names the pair; a project in "
                    "`mode: block` denies it."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[r"yamllint", r"git add"],
                safety_notes="--version and --dry-run change nothing.",
                test_type=TestType.ADVISORY,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="Verification result gate - a gated pair is silent",
                command="yamllint --version && git add --dry-run README.md",
                dispatch_as_bash=True,
                description="`&&` consumes the result, so nothing is reported.",
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="--version and --dry-run change nothing.",
                test_type=TestType.ADVISORY,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
        ]
