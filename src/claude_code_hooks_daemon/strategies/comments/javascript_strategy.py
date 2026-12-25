"""JavaScript/TypeScript comment strategy implementation."""

from typing import Any

from claude_code_hooks_daemon.strategies.comments.common import (
    DEFAULT_SKIP_DIRECTORIES,
)
from claude_code_hooks_daemon.strategies.comments.syntax import (
    TEMPLATE_LITERAL_SYNTAX,
    CommentSyntax,
)
from claude_code_hooks_daemon.utils.scratch_dir import acceptance_path

_LANGUAGE_NAME = "JavaScript/TypeScript"
#: Acceptance-test fixture directory, below the gitignored acceptance root.
_FIXTURE_DIR = "acceptance-test-comment-changelog-js"
_EXTENSIONS: tuple[str, ...] = (".js", ".jsx", ".ts", ".tsx")


class JavaScriptCommentStrategy:
    """Comment syntax strategy for JS/TS (``//``, ``/* */``, JSDoc ``/** */``)."""

    @property
    def language_name(self) -> str:
        return _LANGUAGE_NAME

    @property
    def extensions(self) -> tuple[str, ...]:
        return _EXTENSIONS

    @property
    def syntax(self) -> CommentSyntax:
        return TEMPLATE_LITERAL_SYNTAX

    @property
    def skip_directories(self) -> tuple[str, ...]:
        return DEFAULT_SKIP_DIRECTORIES

    def get_acceptance_tests(self) -> list[Any]:
        """Return acceptance tests for JS/TS comment-changelog detection."""
        from claude_code_hooks_daemon.constants import ToolName
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            Decision,
            RecommendedModel,
            TestType,
            ToolPayload,
        )

        fixture_root = acceptance_path(_FIXTURE_DIR)
        probe = ToolPayload(
            tool_name=ToolName.WRITE,
            tool_input={
                "file_path": acceptance_path(_FIXTURE_DIR, "example.ts"),
                "content": (
                    'const VERSION = "1.4.3"; // Prior 1.4.2: fixed a race. Prior '
                    "1.4.1: original broken behaviour.\n"
                ),
            },
        )

        return [
            AcceptanceTest(
                title="JavaScript/TypeScript: changelog narrative in a comment is blocked",
                command=probe.as_instruction(),
                tool_payload=probe,
                description=(
                    "Blocks a JS/TS trailing comment carrying multiple "
                    "'Prior <version>:' dated/versioned entries"
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=["changelog", "comment", "BLOCKED"],
                safety_notes=(
                    "Inside the gitignored acceptance directory - safe. Handler "
                    "blocks Write before file is created."
                ),
                test_type=TestType.BLOCKING,
                setup_commands=[f"mkdir -p {fixture_root}"],
                cleanup_commands=[f"rm -rf {fixture_root}"],
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
        ]
