"""Shell error-hiding strategy - patterns that suppress errors in shell scripts."""

import re
from typing import Any, Final

from claude_code_hooks_daemon.strategies.error_hiding.protocol import ErrorHidingPattern
from claude_code_hooks_daemon.utils.scratch_dir import acceptance_path

_LANGUAGE_NAME = "Shell"
#: Acceptance-test fixture directory, below the gitignored acceptance root.
_FIXTURE_DIR = "acceptance-test-error-hiding-shell"
_EXTENSIONS: tuple[str, ...] = (".sh", ".bash")

_PATTERNS: tuple[ErrorHidingPattern, ...] = (
    ErrorHidingPattern(
        name="|| true",
        regex=r"\|\|\s*true\b",
        example="some_command || true",
        suggestion="Handle failure explicitly with if/else or exit 1",
    ),
    ErrorHidingPattern(
        name="|| :",
        regex=r"\|\|\s*:\s*(?:$|#|\n)",
        example="some_command || :",
        suggestion="Handle failure explicitly with if/else or exit 1",
    ),
    ErrorHidingPattern(
        name="set +e",
        regex=r"\bset\s+\+e\b",
        example="set +e",
        suggestion="Remove set +e; handle individual command failures with if/else",
    ),
    ErrorHidingPattern(
        name="&>/dev/null",
        regex=r"&>\s*/dev/null",
        example="some_command &>/dev/null",
        suggestion="Redirect only what you intend; log errors to a file or stderr",
    ),
    ErrorHidingPattern(
        name=">/dev/null 2>&1",
        regex=r">\s*/dev/null\s+2>&1",
        example="some_command >/dev/null 2>&1",
        suggestion="Redirect only what you intend; log errors to a file or stderr",
    ),
    ErrorHidingPattern(
        name="trap '' ERR",
        regex=r"trap\s+['\"]?\s*['\"]?\s+ERR\b",
        example="trap '' ERR",
        suggestion="Remove the trap or handle errors explicitly",
    ),
)

_BLANK: Final[str] = r"(?:[ \t]|\\\n)"
#: Words that may stand between the redirect and the end of its command. Anything else, a
#: comment included, ends the reading, and the redirect stays judged.
_REST_OF_COMMAND: Final[str] = (
    rf"(?:{_BLANK}+(?:[\w./:=,+@%-]+|\"[^\"`\\\n(]*\"|'[^'\n]*'|\$\w+|<{_BLANK}*[\w./-]+))*"
)
#: The handling that is none, also in a group, quoted or behind ``command``: these stay
#: with the redirect they excuse.
_IGNORED: Final[str] = (
    rf"\|\|(?:{_BLANK}|\n)*(?:[({{]\s*)*(?:(?:command|builtin){_BLANK}+)*"
    r"[\\'\"]?(?:(?:/usr)?(?:/bin/)?true|:)['\"]?(?=[\s;&|)}]|$)"
)
#: A silenced command whose exit status decides what comes next (#1076): the last command of a
#: condition, or one before ``&&`` or ``||``. Its output is thrown away, its failure is not.
_QUIET_TEST: Final[re.Pattern[str]] = re.compile(
    rf"(?P<redirect>&>\s*/dev/null|>\s*/dev/null\s+2>&1){_REST_OF_COMMAND}{_BLANK}*"
    rf"(?!{_IGNORED})(?:&&|\|\||[;\n]\s*(?:then|do)(?=[\s;({{]|$))"
)


class ShellErrorHidingStrategy:
    """Error-hiding strategy for shell scripts (.sh, .bash)."""

    @property
    def language_name(self) -> str:
        return _LANGUAGE_NAME

    @property
    def extensions(self) -> tuple[str, ...]:
        return _EXTENSIONS

    @property
    def patterns(self) -> tuple[ErrorHidingPattern, ...]:
        return _PATTERNS

    def prepare_content(self, content: str, file_path: str | None = None) -> str:
        """``content`` with the redirects of quiet tests blanked, every offset kept."""

        def without_redirect(found: re.Match[str]) -> str:
            redirect = found.group("redirect")
            return " " * len(redirect) + found.group()[len(redirect) :]

        return _QUIET_TEST.sub(without_redirect, content)

    def get_acceptance_tests(self) -> list[Any]:
        """Return acceptance tests for Shell error-hiding strategy."""
        from claude_code_hooks_daemon.constants.tools import ToolName
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            Decision,
            RecommendedModel,
            TestType,
            ToolPayload,
        )

        fixture_root = acceptance_path(_FIXTURE_DIR)

        # Stated once; the prose is rendered from it (Plan 00345 Phase 2).
        # These were `Write(...)` CALL SYNTAX, a sixth grammar the Plan 00243
        # audit's five never named -- so the conversion pass, which keyed on
        # English sentences, walked straight past them. They must carry a
        # WRITE payload: a Bash payload here would probe a command string no
        # file-write handler matches, and the deny test would then read as
        # ALLOW-by-not-matching, which is a pass. It would go green testing
        # nothing.
        bad_probe = ToolPayload(
            tool_name=ToolName.WRITE,
            tool_input={
                "file_path": acceptance_path(_FIXTURE_DIR, "bad.sh"),
                "content": "#!/bin/bash\nsome_command || true\n",
            },
        )
        good_probe = ToolPayload(
            tool_name=ToolName.WRITE,
            tool_input={
                "file_path": acceptance_path(_FIXTURE_DIR, "good.sh"),
                "content": "#!/bin/bash\nset -euo pipefail\ncmd || { echo failed >&2; exit 1; }\n",
            },
        )

        return [
            AcceptanceTest(
                title="Shell: || true hides command failure",
                command=bad_probe.as_instruction(),
                tool_payload=bad_probe,
                description=(
                    "Blocks shell script with '|| true' error-hiding pattern written via Write tool"
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"BLOCKED \[R-ERROR-HIDING\]",
                    r"\|\| true",
                ],
                safety_notes="Inside the gitignored acceptance directory - safe",
                test_type=TestType.BLOCKING,
                setup_commands=[f"mkdir -p {fixture_root}"],
                cleanup_commands=[f"rm -rf {fixture_root}"],
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="Shell: clean script with explicit error handling is allowed",
                command=good_probe.as_instruction(),
                tool_payload=good_probe,
                description=("Allows shell script with proper error handling via Write tool"),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="Inside the gitignored acceptance directory - safe",
                test_type=TestType.ADVISORY,
                setup_commands=[f"mkdir -p {fixture_root}"],
                cleanup_commands=[f"rm -rf {fixture_root}"],
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=False,
            ),
        ]
