"""Tests for MarkdownTableFormatterHandler - auto-format markdown tables via mdformat."""

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.constants.handlers import HandlerIDMeta
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.post_tool_use.markdown_table_formatter import (
    _LABEL_ASTERISKS,
    _LABEL_ORDERED_LISTS,
    _LABEL_TABLE_PIPES,
    _LABEL_THEMATIC_BREAKS,
    _OTHER_CHANGES,
    _WHOLE_FILE_HEADLINE,
    MarkdownTableFormatterHandler,
    _build_reformat_message,
    classify_markdown_changes,
)
from claude_code_hooks_daemon.utils.markdown_format import format_markdown_text

_UNALIGNED_TABLE = (
    "# Test\n"
    "\n"
    "| Field | Key | Zoho Type |\n"
    "|-------|-----|-----------|\n"
    "| Snapshot Taken At | `cf_stat_snapshot_taken_at` | DateTime |\n"
    "| Total Orders | `cf_stat_total_orders` | Number |\n"
)

_ALIGNED_TABLE = (
    "# Test\n"
    "\n"
    "| Field             | Key                         | Zoho Type |\n"
    "| ----------------- | --------------------------- | --------- |\n"
    "| Snapshot Taken At | `cf_stat_snapshot_taken_at` | DateTime  |\n"
    "| Total Orders      | `cf_stat_total_orders`      | Number    |\n"
)


@pytest.fixture()
def handler() -> MarkdownTableFormatterHandler:
    return MarkdownTableFormatterHandler()


class TestInit:
    def test_handler_id_config_key(self, handler: MarkdownTableFormatterHandler) -> None:
        assert isinstance(handler.handler_id, HandlerIDMeta)
        assert handler.handler_id.config_key == "markdown_table_formatter"

    def test_priority(self, handler: MarkdownTableFormatterHandler) -> None:
        from claude_code_hooks_daemon.constants import Priority

        assert handler.priority == Priority.MARKDOWN_TABLE_FORMATTER

    def test_terminal_is_false(self, handler: MarkdownTableFormatterHandler) -> None:
        assert handler.terminal is False

    def test_has_markdown_tag(self, handler: MarkdownTableFormatterHandler) -> None:
        from claude_code_hooks_daemon.constants import HandlerTag

        assert HandlerTag.MARKDOWN in handler.tags


class TestMatches:
    def test_matches_write_md_file(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        test_file = tmp_path / "doc.md"
        test_file.write_text("# Doc\n")
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {"file_path": str(test_file)},
        }
        assert handler.matches(hook_input) is True

    def test_matches_edit_md_file(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        test_file = tmp_path / "doc.md"
        test_file.write_text("# Doc\n")
        hook_input: dict[str, Any] = {
            "tool_name": "Edit",
            "tool_input": {"file_path": str(test_file)},
        }
        assert handler.matches(hook_input) is True

    def test_matches_markdown_extension(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        test_file = tmp_path / "doc.markdown"
        test_file.write_text("# Doc\n")
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {"file_path": str(test_file)},
        }
        assert handler.matches(hook_input) is True

    def test_matches_uppercase_md_extension(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        test_file = tmp_path / "README.MD"
        test_file.write_text("# Doc\n")
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {"file_path": str(test_file)},
        }
        assert handler.matches(hook_input) is True

    def test_does_not_match_bash_tool(self, handler: MarkdownTableFormatterHandler) -> None:
        hook_input: dict[str, Any] = {
            "tool_name": "Bash",
            "tool_input": {"command": "echo hello"},
        }
        assert handler.matches(hook_input) is False

    def test_does_not_match_read_tool(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        test_file = tmp_path / "doc.md"
        test_file.write_text("# Doc\n")
        hook_input: dict[str, Any] = {
            "tool_name": "Read",
            "tool_input": {"file_path": str(test_file)},
        }
        assert handler.matches(hook_input) is False

    def test_does_not_match_python_file(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        test_file = tmp_path / "app.py"
        test_file.write_text("x = 1\n")
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {"file_path": str(test_file)},
        }
        assert handler.matches(hook_input) is False

    def test_does_not_match_journal_dayfile(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        # Plan 00163: journal day-files are append-only and byte-stable; the
        # formatter must NOT rewrite them (would trip the append-only check).
        journal = tmp_path / "00163-x" / "JOURNAL"
        journal.mkdir(parents=True)
        test_file = journal / "00163-Journal-26-07-14.md"
        test_file.write_text("# Journal\n\n## 09:00 · action · —\n\nx\n")
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {"file_path": str(test_file)},
        }
        assert handler.matches(hook_input) is False

    def test_still_matches_plan_md_beside_journal(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        # A normal PLAN.md is still formatted — only the journal grammar is exempt.
        test_file = tmp_path / "00163-x" / "PLAN.md"
        test_file.parent.mkdir(parents=True)
        test_file.write_text("# Plan 00163: x\n")
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {"file_path": str(test_file)},
        }
        assert handler.matches(hook_input) is True

    def test_does_not_match_missing_file_path(self, handler: MarkdownTableFormatterHandler) -> None:
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {},
        }
        assert handler.matches(hook_input) is False

    def test_does_not_match_when_file_missing_from_disk(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        missing = tmp_path / "not_there.md"
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {"file_path": str(missing)},
        }
        assert handler.matches(hook_input) is False


class TestHandle:
    def test_reformats_unaligned_table(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        test_file = tmp_path / "doc.md"
        test_file.write_text(_UNALIGNED_TABLE)
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {"file_path": str(test_file)},
        }
        result = handler.handle(hook_input)
        assert result.decision == Decision.ALLOW
        content_after = test_file.read_text()
        # Pipes should now be vertically aligned
        assert "| Field             |" in content_after
        assert "| Snapshot Taken At |" in content_after
        # Delimiter row should match cell widths
        assert "| ----------------- |" in content_after

    def test_idempotent_on_already_aligned_file(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        test_file = tmp_path / "doc.md"
        test_file.write_text(_ALIGNED_TABLE)
        content_before = test_file.read_text()
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {"file_path": str(test_file)},
        }
        handler.handle(hook_input)
        content_after = test_file.read_text()
        assert content_before == content_after

    def test_preserves_consecutive_ordered_list_numbering(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        test_file = tmp_path / "doc.md"
        test_file.write_text(
            "# List\n\n1. First\n2. Second\n3. Third\n\n| a | b |\n|-|-|\n| 1 | 2 |\n"
        )
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {"file_path": str(test_file)},
        }
        handler.handle(hook_input)
        content_after = test_file.read_text()
        # Consecutive numbering preserved (not renumbered to 1. 1. 1.)
        assert "1. First" in content_after
        assert "2. Second" in content_after
        assert "3. Third" in content_after

    def test_restores_dashed_thematic_break(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        test_file = tmp_path / "doc.md"
        test_file.write_text("# Top\n\n---\n\n## Section\n\n| a | b |\n|-|-|\n| 1 | 2 |\n")
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {"file_path": str(test_file)},
        }
        handler.handle(hook_input)
        content_after = test_file.read_text()
        # --- preserved, not converted to 70 underscores
        assert "\n---\n" in content_after
        assert "_" * 70 not in content_after

    def test_returns_allow_decision(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        test_file = tmp_path / "doc.md"
        test_file.write_text(_UNALIGNED_TABLE)
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {"file_path": str(test_file)},
        }
        result = handler.handle(hook_input)
        assert result.decision == Decision.ALLOW

    def test_advisory_names_the_table_pipe_transformation(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        test_file = tmp_path / "doc.md"
        test_file.write_text(_UNALIGNED_TABLE)
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {"file_path": str(test_file)},
        }
        result = handler.handle(hook_input)
        assert result.context == ["Reformatted markdown in doc.md: aligned table pipes"]

    def test_advisory_falls_back_to_generic_message_when_no_category_matches(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        # Setext heading -> ATX + blank-line collapsing: a real, non-empty
        # diff that matches none of the four tracked categories.
        test_file = tmp_path / "doc.md"
        test_file.write_text(
            "Heading\n=======\n\nSome text.\n\n\n\nMore text with trailing spaces.   \n"
        )
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {"file_path": str(test_file)},
        }
        result = handler.handle(hook_input)
        assert result.context == [f"{_WHOLE_FILE_HEADLINE} doc.md: {_OTHER_CHANGES}"]

    def test_skips_missing_file_race_condition(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        missing = tmp_path / "vanished.md"
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {"file_path": str(missing)},
        }
        result = handler.handle(hook_input)
        # Should not crash; should return ALLOW
        assert result.decision == Decision.ALLOW

    def test_graceful_on_mdformat_exception(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        test_file = tmp_path / "doc.md"
        test_file.write_text(_UNALIGNED_TABLE)
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {"file_path": str(test_file)},
        }
        with patch(
            "claude_code_hooks_daemon.handlers.post_tool_use."
            "markdown_table_formatter.format_markdown_document",
            side_effect=RuntimeError("boom"),
        ):
            result = handler.handle(hook_input)
        # Should not crash dispatch; should return ALLOW
        assert result.decision == Decision.ALLOW

    def test_no_file_path_returns_allow(self, handler: MarkdownTableFormatterHandler) -> None:
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {},
        }
        result = handler.handle(hook_input)
        assert result.decision == Decision.ALLOW

    def test_preserves_yaml_frontmatter_byte_for_byte(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        """YAML frontmatter (e.g. in SKILL.md) must be preserved exactly.

        Regression test for mdformat mangling `---`-delimited frontmatter into
        a thematic break followed by collapsed heading text.
        """
        test_file = tmp_path / "SKILL.md"
        original = (
            "---\n"
            "name: hooks-daemon\n"
            'description: "A daemon"\n'
            'argument-hint: "[command]"\n'
            "allowed-tools: Bash, Read, Edit\n"
            "---\n"
            "\n"
            "# Heading\n"
            "\n"
            "| a | b |\n"
            "|-|-|\n"
            "| 1 | 2 |\n"
        )
        test_file.write_text(original)
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {"file_path": str(test_file)},
        }
        handler.handle(hook_input)
        content_after = test_file.read_text()
        # Frontmatter block must be preserved exactly as written, with a
        # blank line separating it from the body (mdformat strips leading
        # whitespace, so the handler must re-insert the separator).
        assert content_after.startswith(
            "---\n"
            "name: hooks-daemon\n"
            'description: "A daemon"\n'
            'argument-hint: "[command]"\n'
            "allowed-tools: Bash, Read, Edit\n"
            "---\n"
            "\n"
        )
        # mdformat must not have turned `---` into a thematic break
        assert "_" * 70 not in content_after
        assert "## name:" not in content_after
        # Body tables still get aligned
        assert "| a | b |" in content_after or "| a   | b   |" in content_after

    def test_preserves_frontmatter_with_tripled_dashes_in_body(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        """Only the leading frontmatter is stripped; `---` in body still gets thematic-break treatment."""
        test_file = tmp_path / "doc.md"
        test_file.write_text("---\ntitle: Test\n---\n\n# Top\n\n---\n\n## Section\n")
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {"file_path": str(test_file)},
        }
        handler.handle(hook_input)
        content_after = test_file.read_text()
        # Frontmatter preserved
        assert content_after.startswith("---\ntitle: Test\n---\n")
        # Body thematic break stays as --- (not 70 underscores)
        assert "_" * 70 not in content_after

    def test_no_frontmatter_still_formats_normally(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        """Files without frontmatter behave exactly as before."""
        test_file = tmp_path / "doc.md"
        test_file.write_text(_UNALIGNED_TABLE)
        hook_input: dict[str, Any] = {
            "tool_name": "Write",
            "tool_input": {"file_path": str(test_file)},
        }
        handler.handle(hook_input)
        content_after = test_file.read_text()
        assert "| Field             |" in content_after


class TestClassifyMarkdownChanges:
    """Tests for the pure ``classify_markdown_changes`` diff classifier.

    Each test drives the REAL ``format_markdown_text`` transform on a
    minimal document engineered to trip exactly one category, so a passing
    test proves the classifier reports that category and no other.
    """

    def test_table_pipes_only(self) -> None:
        formatted = format_markdown_text(_UNALIGNED_TABLE)
        assert classify_markdown_changes(_UNALIGNED_TABLE, formatted) == [_LABEL_TABLE_PIPES]

    def test_ordered_list_renumbering_only(self) -> None:
        before = "1. First\n1. Second\n1. Third\n"
        formatted = format_markdown_text(before)
        assert formatted == "1. First\n2. Second\n3. Third\n"
        assert classify_markdown_changes(before, formatted) == [_LABEL_ORDERED_LISTS]

    def test_thematic_break_restoration_only(self) -> None:
        before = "Top\n\n***\n\nBottom\n"
        formatted = format_markdown_text(before)
        assert formatted == "Top\n\n---\n\nBottom\n"
        assert classify_markdown_changes(before, formatted) == [_LABEL_THEMATIC_BREAKS]

    def test_stray_asterisk_escaping_only(self) -> None:
        before = "Some text with a stray c*d asterisk in a paragraph.\n"
        formatted = format_markdown_text(before)
        assert formatted == "Some text with a stray c\\*d asterisk in a paragraph.\n"
        assert classify_markdown_changes(before, formatted) == [_LABEL_ASTERISKS]

    def test_paired_emphasis_asterisks_are_not_reported_as_escaped(self) -> None:
        # `*x*` is valid emphasis markup, not a stray asterisk - mdformat
        # leaves it alone, so no category should fire for this alone.
        before = "Some *emphasised* text with no other change needed.\n"
        formatted = format_markdown_text(before)
        assert formatted == before
        assert classify_markdown_changes(before, formatted) == []

    def test_multiple_categories_reported_in_fixed_order(self) -> None:
        before = "1. First\n1. Second\n\n| a | b |\n|---|---|\n| 1 | 2 |\n"
        formatted = format_markdown_text(before)
        labels = classify_markdown_changes(before, formatted)
        # Fixed order (table pipes, then ordered lists) regardless of which
        # change appears first in the document.
        assert labels == [_LABEL_TABLE_PIPES, _LABEL_ORDERED_LISTS]

    def test_frontmatter_is_never_reported_as_changed(self) -> None:
        before = "---\ntitle: Test\n---\n\n" + _UNALIGNED_TABLE
        formatted = format_markdown_text(before)
        # Frontmatter is preserved byte-for-byte by format_markdown_text.
        assert formatted.startswith("---\ntitle: Test\n---\n")
        # Only the body table change is reported - nothing frontmatter-shaped.
        assert classify_markdown_changes(before, formatted) == [_LABEL_TABLE_PIPES]

    def test_fallback_when_no_tracked_category_explains_a_real_diff(self) -> None:
        # Setext heading -> ATX + blank-line collapsing + trailing-whitespace
        # trim: a genuine, non-empty diff that matches none of the four
        # tracked categories.
        before = "Heading\n=======\n\nSome text.\n\n\n\nMore text with trailing spaces.   \n"
        formatted = format_markdown_text(before)
        assert formatted != before
        assert classify_markdown_changes(before, formatted) == []

    def test_no_diff_returns_empty_list(self) -> None:
        assert classify_markdown_changes(_ALIGNED_TABLE, _ALIGNED_TABLE) == []


class TestBuildReformatMessage:
    """Tests for the pure ``_build_reformat_message`` advisory-text builder."""

    def test_single_label(self) -> None:
        message = _build_reformat_message("doc.md", [_LABEL_TABLE_PIPES])
        assert message == "Reformatted markdown in doc.md: aligned table pipes"

    def test_multiple_labels_joined_in_order(self) -> None:
        message = _build_reformat_message("doc.md", [_LABEL_TABLE_PIPES, _LABEL_ORDERED_LISTS])
        assert message == (
            "Reformatted markdown in doc.md: aligned table pipes, renumbered ordered lists"
        )

    def test_whole_file_message_when_no_labels(self) -> None:
        message = _build_reformat_message("doc.md", [], fully_named=False)
        assert message == f"{_WHOLE_FILE_HEADLINE} doc.md: {_OTHER_CHANGES}"

    def test_whole_file_message_keeps_the_labels_that_did_fire(self) -> None:
        message = _build_reformat_message("doc.md", [_LABEL_TABLE_PIPES], fully_named=False)
        assert message == (
            f"{_WHOLE_FILE_HEADLINE} doc.md: aligned table pipes, plus {_OTHER_CHANGES}"
        )


class TestGuidance:
    def test_get_claude_md_returns_non_empty_guidance(
        self, handler: MarkdownTableFormatterHandler
    ) -> None:
        guidance = handler.get_claude_md()
        assert guidance is not None
        assert "markdown_table_formatter" in guidance
        assert "mdformat" in guidance

    def test_get_acceptance_tests_returns_list(
        self, handler: MarkdownTableFormatterHandler
    ) -> None:
        tests = handler.get_acceptance_tests()
        assert isinstance(tests, list)


class TestConcurrentWriteIsNotDiscarded:
    """Reformatting must never cost content the handler did not write.

    ``handle`` reads the file, runs mdformat, then writes the result back. Under
    load a PostToolUse dispatch can lag well behind the edit that triggered it,
    so by the time the write lands the file may already hold NEWER content. A
    whole-file write from the stale snapshot silently reverts it.

    This is not theoretical: CLAUDE.md in this repository was written
    byte-identical to a snapshot taken three minutes earlier, dropping a line
    added in between, by a writer that left no backup.

    Skipping the write is the right response rather than reformatting the newer
    content — that newer write triggers its own PostToolUse event and will be
    formatted by it.
    """

    def test_write_landing_during_formatting_is_not_reverted(self, tmp_path: Path) -> None:
        """A newer write must survive a slow reformat of the older content."""
        path = tmp_path / "doc.md"
        path.write_text(_UNALIGNED_TABLE, encoding="utf-8")
        newer = "# Someone else got here first\n"

        def _format_then_someone_else_writes(text: str) -> str:
            path.write_text(newer, encoding="utf-8")
            return _ALIGNED_TABLE

        handler = MarkdownTableFormatterHandler()
        with patch(
            "claude_code_hooks_daemon.handlers.post_tool_use."
            "markdown_table_formatter.format_markdown_document",
            side_effect=_format_then_someone_else_writes,
        ):
            result = handler.handle({"tool_name": "Write", "tool_input": {"file_path": str(path)}})

        assert (
            path.read_text(encoding="utf-8") == newer
        ), "the formatter silently reverted a write it did not make"
        assert result.decision == Decision.ALLOW


# Built, never typed at the start of a line, so this file carries no marker.
_OPEN = "<" * 7
_SEP = "=" * 7
_CLOSE = ">" * 7


class TestAConflictedFileIsNeverReformatted:
    """Plan 00466 N211: formatting a conflicted file disguises its markers.

    mdformat escapes the opener into a heading and turns the closer into a
    seven-deep blockquote, and nothing reads either as a marker afterwards.
    That is how two closers reached ledger 00466's NIGGLES.md: an Edit on the
    conflicted file ran this handler before the merge was committed.
    """

    def test_a_raw_conflict_is_left_byte_for_byte_and_reported(self, tmp_path: Path) -> None:
        path = tmp_path / "NIGGLES.md"
        conflicted = (
            "| a | b |\n|---|---|\n| 1 | 2 |\n\n"
            f"{_OPEN} HEAD\nours\n{_SEP}\ntheirs\n{_CLOSE} main\n"
        )
        path.write_text(conflicted, encoding="utf-8")

        result = MarkdownTableFormatterHandler().handle(
            {"tool_name": "Edit", "tool_input": {"file_path": str(path)}}
        )

        assert path.read_text(encoding="utf-8") == conflicted
        assert result.decision == Decision.ALLOW
        context = "\n".join(result.context)
        assert "NIGGLES.md" in context
        assert "conflict" in context.lower()
        for line_number in (5, 7, 9):
            assert f"line {line_number}" in context

    def test_an_already_disguised_marker_is_reported_too(self, tmp_path: Path) -> None:
        path = tmp_path / "doc.md"
        disguised = "entry\n\n" + " ".join(">" * 7) + " main\n\n| a | b |\n|---|---|\n"
        path.write_text(disguised, encoding="utf-8")

        result = MarkdownTableFormatterHandler().handle(
            {"tool_name": "Write", "tool_input": {"file_path": str(path)}}
        )

        assert path.read_text(encoding="utf-8") == disguised
        assert "line 3" in "\n".join(result.context)


_MODULE = "claude_code_hooks_daemon.handlers.post_tool_use.markdown_table_formatter"


def _write_event(path: Path) -> dict[str, Any]:
    return {"tool_name": "Write", "tool_input": {"file_path": str(path)}}


class TestExcludePaths:
    """Issue #79: the handler honours its own and the project-wide exclusions."""

    def test_handler_option_excludes_a_path(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        generated = tmp_path / "generated" / "doc.md"
        generated.parent.mkdir()
        generated.write_text(_UNALIGNED_TABLE)
        handler._exclude_paths = ["**/generated/**"]

        assert handler.matches(_write_event(generated)) is False
        handler.handle(_write_event(generated))
        assert generated.read_text() == _UNALIGNED_TABLE

    def test_project_wide_exclusion_excludes_a_path(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        generated = tmp_path / "generated" / "doc.md"
        generated.parent.mkdir()
        generated.write_text(_UNALIGNED_TABLE)
        handler._project_exclude_paths = ["**/generated/**"]

        assert handler.matches(_write_event(generated)) is False
        handler.handle(_write_event(generated))
        assert generated.read_text() == _UNALIGNED_TABLE

    def test_a_path_outside_the_exclusions_is_still_formatted(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        kept = tmp_path / "docs" / "doc.md"
        kept.parent.mkdir()
        kept.write_text(_UNALIGNED_TABLE)
        handler._exclude_paths = ["**/generated/**"]
        handler._project_exclude_paths = ["vendor/**"]

        assert handler.matches(_write_event(kept)) is True
        handler.handle(_write_event(kept))
        assert kept.read_text() == _ALIGNED_TABLE

    def test_exclude_paths_is_a_settable_handler_option(
        self, handler: MarkdownTableFormatterHandler
    ) -> None:
        # Options are injected by setattr after construction; the attribute
        # must exist on the instance for config validation to accept the key.
        assert handler._exclude_paths is None


class TestNestedCheckouts:
    """Issue #79: a file in another repository's checkout is not rewritten."""

    @pytest.fixture()
    def project(self, tmp_path: Path) -> Path:
        project = tmp_path / "project"
        project.mkdir()
        return project

    def _doc_in(self, directory: Path) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        doc = directory / "doc.md"
        doc.write_text(_UNALIGNED_TABLE)
        return doc

    def test_nested_git_clone_is_untouched(
        self, handler: MarkdownTableFormatterHandler, project: Path
    ) -> None:
        clone = project / "vendor" / "other"
        (clone / ".git").mkdir(parents=True)
        doc = self._doc_in(clone / "docs")

        with patch(f"{_MODULE}.resolve_project_root", return_value=str(project)):
            assert handler.matches(_write_event(doc)) is False
            handler.handle(_write_event(doc))

        assert doc.read_text() == _UNALIGNED_TABLE

    def test_submodule_checkout_is_untouched(
        self, handler: MarkdownTableFormatterHandler, project: Path
    ) -> None:
        submodule = project / "sub"
        submodule.mkdir()
        (submodule / ".git").write_text("gitdir: ../.git/modules/sub\n")
        doc = self._doc_in(submodule)

        with patch(f"{_MODULE}.resolve_project_root", return_value=str(project)):
            assert handler.matches(_write_event(doc)) is False

        assert doc.read_text() == _UNALIGNED_TABLE

    def test_linked_worktree_is_still_formatted(
        self, handler: MarkdownTableFormatterHandler, project: Path
    ) -> None:
        (project / ".git").mkdir()
        worktree = project / "untracked" / "worktrees" / "wt"
        worktree.mkdir(parents=True)
        (worktree / ".git").write_text(f"gitdir: {project}/.git/worktrees/wt\n")
        doc = self._doc_in(worktree / "docs")

        with patch(f"{_MODULE}.resolve_project_root", return_value=str(project)):
            assert handler.matches(_write_event(doc)) is True
            handler.handle(_write_event(doc))

        assert doc.read_text() == _ALIGNED_TABLE

    def test_linked_worktree_of_another_repository_is_untouched(
        self, handler: MarkdownTableFormatterHandler, project: Path, tmp_path: Path
    ) -> None:
        (project / ".git").mkdir()
        other = tmp_path / "other"
        (other / ".git" / "worktrees").mkdir(parents=True)
        worktree = project / "untracked" / "scratch" / "foreign"
        worktree.mkdir(parents=True)
        (worktree / ".git").write_text(f"gitdir: {other}/.git/worktrees/foreign\n")
        doc = self._doc_in(worktree)

        with patch(f"{_MODULE}.resolve_project_root", return_value=str(project)):
            assert handler.matches(_write_event(doc)) is False
            handler.handle(_write_event(doc))

        assert doc.read_text() == _UNALIGNED_TABLE

    def test_file_in_the_project_itself_is_still_formatted(
        self, handler: MarkdownTableFormatterHandler, project: Path
    ) -> None:
        (project / ".git").mkdir()
        doc = self._doc_in(project / "docs")

        with patch(f"{_MODULE}.resolve_project_root", return_value=str(project)):
            assert handler.matches(_write_event(doc)) is True

    def test_without_a_project_root_the_boundary_is_not_applied(
        self, handler: MarkdownTableFormatterHandler, project: Path
    ) -> None:
        clone = project / "other"
        (clone / ".git").mkdir(parents=True)
        doc = self._doc_in(clone)

        with patch(f"{_MODULE}.resolve_project_root", return_value=None):
            assert handler.matches(_write_event(doc)) is True


class TestAdvisoryNamesEveryChange:
    """Issue #79: the advisory never claims a narrower change than the one made."""

    @staticmethod
    def _advisory(handler: MarkdownTableFormatterHandler, path: Path, text: str) -> str:
        path.write_text(text)
        result = handler.handle(_write_event(path))
        assert len(result.context) == 1
        return result.context[0]

    def test_bullet_marker_change_says_whole_file(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        message = self._advisory(handler, tmp_path / "doc.md", "* one\n* two\n")
        assert message.startswith(_WHOLE_FILE_HEADLINE)
        assert "aligned table pipes" not in message

    def test_blank_line_change_says_whole_file(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        message = self._advisory(handler, tmp_path / "doc.md", "One.\n\n\n\nTwo.\n")
        assert message.startswith(_WHOLE_FILE_HEADLINE)

    def test_table_plus_bullets_never_claims_only_table_pipes(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        message = self._advisory(
            handler, tmp_path / "doc.md", "* one\n* two\n\n" + _UNALIGNED_TABLE
        )
        assert message.startswith(_WHOLE_FILE_HEADLINE)
        assert "aligned table pipes" in message
        assert _OTHER_CHANGES in message

    def test_table_row_with_another_change_is_not_called_table_pipes(self) -> None:
        # Trailing text after the closing pipe changes beyond whitespace.
        before = "| a | b |\n|---|---|\n| 1 | 2 |  \n"
        formatted = "| a   | b   |\n| --- | --- |\n| 1   | 2   |\n"
        assert classify_markdown_changes(before, formatted) == [_LABEL_TABLE_PIPES]
        changed = "| a   | b   |\n| --- | --- |\n| 1   | 3   |\n"
        assert classify_markdown_changes(before, changed) == []

    def test_a_fully_named_change_keeps_the_narrow_message(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        message = self._advisory(handler, tmp_path / "doc.md", _UNALIGNED_TABLE)
        assert message == "Reformatted markdown in doc.md: aligned table pipes"

    def test_renumbered_list_with_a_bullet_change_is_not_fully_named(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        message = self._advisory(handler, tmp_path / "doc.md", "1. a\n1. b\n\n* x\n* y\n")
        assert message.startswith(_WHOLE_FILE_HEADLINE)
        assert "renumbered ordered lists" in message


class TestForeignGeneratedBlockSurvivesAnEdit:
    """GitHub #920: an edit to CLAUDE.md must not reflow another tool's generated block."""

    def test_the_block_is_byte_for_byte_and_the_edit_is_formatted(
        self, handler: MarkdownTableFormatterHandler, tmp_path: Path
    ) -> None:
        block = (
            "<!-- kotlin-qa:begin -->\nSummary:\n- one\n- two\n\n"
            "| a | bee |\n|---|---|\n| 1 | 2 |\n<!-- kotlin-qa:end -->\n"
        )
        claude_md = tmp_path / "CLAUDE.md"
        claude_md.write_text(f"# Project\n\n{block}\n{_UNALIGNED_TABLE}")

        handler.handle(_write_event(claude_md))

        written = claude_md.read_text()
        assert block in written
        assert format_markdown_text(_UNALIGNED_TABLE) in written
