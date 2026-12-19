"""Tests for the shared markdown formatting transform.

``format_markdown_text`` is the single source of truth for the canonical
mdformat+gfm reformat used by the markdown_table_formatter handler, the
format-markdown CLI command, and the CLAUDE.md injector. These tests pin
its behaviour so all three call sites stay identical.
"""

from collections.abc import Iterator

import pytest

from claude_code_hooks_daemon.utils import markdown_format
from claude_code_hooks_daemon.utils.markdown_format import (
    UnresolvedConflictError,
    format_markdown_document,
    format_markdown_text,
    parse_frontmatter_lenient,
    parse_frontmatter_yaml,
)
from tests.logger_records import records_from


class TestFormatMarkdownText:
    """Behaviour of the shared format_markdown_text transform."""

    def test_aligns_table_pipes(self) -> None:
        """Unaligned GFM table pipes are aligned to consistent column widths."""
        unaligned = "# T\n\n| Name | Value |\n|---|---|\n| Short | x |\n| Very Long Name | y |\n"
        result = format_markdown_text(unaligned)
        # Every body/divider row should share the same pipe positions.
        rows = [line for line in result.splitlines() if line.startswith("|")]
        assert len(rows) >= 4
        pipe_positions = {tuple(i for i, c in enumerate(r) if c == "|") for r in rows}
        assert len(pipe_positions) == 1, f"pipes not aligned: {rows}"

    def test_idempotent(self) -> None:
        """Formatting already-formatted text is a no-op (stable output)."""
        unaligned = "# T\n\n| A | B |\n|---|---|\n| 1 | 2 |\n"
        once = format_markdown_text(unaligned)
        twice = format_markdown_text(once)
        assert once == twice

    def test_preserves_yaml_frontmatter_byte_for_byte(self) -> None:
        """Leading YAML frontmatter is preserved exactly, not mangled."""
        doc = "---\nname: thing\ndescription: a test\n---\n\n# Body\n\ntext here\n"
        result = format_markdown_text(doc)
        assert result.startswith("---\nname: thing\ndescription: a test\n---\n")

    def test_restores_dash_thematic_breaks(self) -> None:
        """``---`` thematic breaks survive (not converted to 70 underscores)."""
        doc = "# A\n\ntext\n\n---\n\n# B\n\nmore\n"
        result = format_markdown_text(doc)
        assert "\n---\n" in result
        assert "_" * 70 not in result

    def test_preserves_consecutive_ordered_list_numbering(self) -> None:
        """Ordered lists keep 1. 2. 3. rather than collapsing to 1. 1. 1."""
        doc = "# L\n\n1. first\n2. second\n3. third\n"
        result = format_markdown_text(doc)
        assert "1. first" in result
        assert "2. second" in result
        assert "3. third" in result

    def test_footnote_reference_and_definition_unchanged(self) -> None:
        """A GFM footnote reference and its definition are not escaped (GitHub #122)."""
        doc = "A claim.[^one]\n\n[^one]: The source.\n"
        assert format_markdown_text(doc) == doc

    def test_footnote_reference_at_line_start_after_soft_wrap_unchanged(self) -> None:
        """A reference that starts a wrapped line is not escaped."""
        doc = "A long claim that wraps\n[^one] onto the next line.\n\n[^one]: The source.\n"
        assert format_markdown_text(doc) == doc

    def test_multiple_footnotes_round_trip_idempotent(self) -> None:
        """Several named and numbered footnotes survive repeated formatting."""
        doc = "Text.[^1] More.[^note]\n\n[^1]: First.\n\n[^note]: Second.\n"
        once = format_markdown_text(doc)
        assert once == doc
        assert format_markdown_text(once) == once


class TestFootnotePluginAbsent:
    """A venv that lacks mdformat-footnote still formats everything else."""

    @pytest.fixture
    def no_footnote_plugin(self, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
        """Make the registered parser extensions list only ``gfm``."""
        monkeypatch.setattr(
            markdown_format,
            "_registered_parser_extensions",
            lambda: frozenset({"gfm"}),
        )
        markdown_format._mdformat_extensions.cache_clear()
        yield
        markdown_format._mdformat_extensions.cache_clear()

    def test_tables_still_format(self, no_footnote_plugin: None) -> None:
        """GFM table alignment keeps working without the plugin."""
        doc = "# T\n\n| A | B |\n|---|---|\n| 1 | 22 |\n"
        result = format_markdown_text(doc)
        assert "| A   | B   |" in result

    def test_footnote_escaped_as_before(self, no_footnote_plugin: None) -> None:
        """Without the plugin footnote definitions fall back to the old escaping."""
        result = format_markdown_text("A claim.[^one]\n\n[^one]: The source.\n")
        assert "\\[^one\\]: The source." in result

    def test_warns_once(self, no_footnote_plugin: None, caplog: pytest.LogCaptureFixture) -> None:
        """The missing plugin is logged at WARNING exactly once."""
        with caplog.at_level("WARNING", logger=markdown_format.logger.name):
            format_markdown_text("a\n")
            format_markdown_text("b\n")
        warnings = [r for r in caplog.records if "mdformat-footnote" in r.getMessage()]
        assert len(warnings) == 1
        assert warnings[0].levelname == "WARNING"


class TestFootnotePluginPresent:
    """With the plugin installed no warning is logged."""

    def test_no_warning(self, caplog: pytest.LogCaptureFixture) -> None:
        """The footnote extension is enabled silently."""
        markdown_format._mdformat_extensions.cache_clear()
        with caplog.at_level("WARNING", logger=markdown_format.logger.name):
            assert "footnote" in markdown_format._mdformat_extensions()
        assert not records_from(caplog, markdown_format.logger.name)


class TestParseFrontmatterYaml:
    """``parse_frontmatter_yaml`` — the project's single frontmatter-to-dict
    parser (Plan 00460), reusing ``split_frontmatter`` rather than a second,
    subtly different splitter."""

    def test_parses_a_simple_mapping(self) -> None:
        doc = "---\nname: code-reviewer\ntools: Read, Grep\n---\n\nBody text.\n"
        assert parse_frontmatter_yaml(doc) == {"name": "code-reviewer", "tools": "Read, Grep"}

    def test_returns_none_when_no_frontmatter(self) -> None:
        assert parse_frontmatter_yaml("# Just a heading\n\nNo frontmatter here.\n") is None

    def test_returns_none_on_invalid_yaml(self) -> None:
        doc = "---\nname: [unclosed\n---\n\nBody.\n"
        assert parse_frontmatter_yaml(doc) is None

    def test_returns_none_when_frontmatter_is_not_a_mapping(self) -> None:
        doc = "---\n- just\n- a\n- list\n---\n\nBody.\n"
        assert parse_frontmatter_yaml(doc) is None


class TestParseFrontmatterLenient:
    """``parse_frontmatter_lenient`` (Plan 00468, audit P6): strict YAML
    first, then a top-level ``key: rest-of-line`` fallback.

    Claude Code loads agent files that ``yaml.safe_load`` rejects — this
    repository's own ``code-reviewer.md`` has ``: `` inside its description —
    so a strict-only parse made the daemon blind to agents Claude Code runs.
    """

    def test_valid_yaml_parses_exactly_as_strict_yaml_does(self) -> None:
        doc = "---\nname: x\ntools:\n  - Read\n  - Grep\nmaxTurns: 3\n---\n\nBody.\n"
        assert parse_frontmatter_lenient(doc) == parse_frontmatter_yaml(doc)

    def test_a_colon_in_a_description_no_longer_loses_the_file(self) -> None:
        doc = (
            "---\nname: code-reviewer\n"
            "description: Expert review. Analyzes real quality issues: dead code, confusion\n"
            "tools: Read, Glob, Grep, Bash\n---\n\nBody.\n"
        )
        assert parse_frontmatter_yaml(doc) is None
        parsed = parse_frontmatter_lenient(doc)
        assert parsed is not None
        assert parsed["name"] == "code-reviewer"
        assert parsed["tools"] == "Read, Glob, Grep, Bash"
        assert parsed["description"] == (
            "Expert review. Analyzes real quality issues: dead code, confusion"
        )

    def test_a_block_list_is_collected_in_the_fallback(self) -> None:
        doc = "---\nname: x\ndescription: a: b\ntools:\n  - Read\n  - Grep\n---\n"
        parsed = parse_frontmatter_lenient(doc)
        assert parsed is not None
        assert parsed["tools"] == ["Read", "Grep"]

    def test_quotes_around_a_scalar_are_removed(self) -> None:
        doc = "---\nname: \"quoted\"\ndescription: a: b\nisolation: 'worktree'\n---\n"
        parsed = parse_frontmatter_lenient(doc)
        assert parsed is not None
        assert parsed["name"] == "quoted"
        assert parsed["isolation"] == "worktree"

    def test_an_indented_continuation_folds_into_the_value(self) -> None:
        doc = "---\nname: x\ndescription: first: part\n  second part\n---\n"
        parsed = parse_frontmatter_lenient(doc)
        assert parsed is not None
        assert parsed["description"] == "first: part second part"

    def test_an_empty_value_is_none(self) -> None:
        doc = "---\nname: x\ndescription: a: b\ntools:\n---\n"
        parsed = parse_frontmatter_lenient(doc)
        assert parsed is not None
        assert parsed["tools"] is None

    def test_comments_and_blank_lines_are_skipped(self) -> None:
        doc = "---\n# a comment\n\nname: x\ndescription: a: b\n---\n"
        parsed = parse_frontmatter_lenient(doc)
        assert parsed == {"name": "x", "description": "a: b"}

    def test_no_frontmatter_is_still_none(self) -> None:
        assert parse_frontmatter_lenient("# Heading\n\nBody.\n") is None

    def test_a_block_with_no_key_lines_is_none(self) -> None:
        doc = "---\n- just\n- a\n- list\n---\n\nBody.\n"
        assert parse_frontmatter_lenient(doc) is None


# Built, never typed at the start of a line, so this file carries no marker.
_OPEN = "<" * 7
_SEP = "=" * 7
_CLOSE = ">" * 7
_CONFLICTED = f"para\n\n{_OPEN} HEAD\nours line\n{_SEP}\ntheirs line\n{_CLOSE} main\n\nnext\n"


class TestFormatMarkdownDocument:
    """Plan 00466 N211: a document holding conflict markers is never reformatted.

    mdformat turns an opener into an escaped heading and a closer into a
    seven-deep blockquote, after which no check recognises either.
    """

    def test_a_raw_conflict_raises_naming_every_marker_line(self) -> None:
        with pytest.raises(UnresolvedConflictError) as caught:
            format_markdown_document(_CONFLICTED)
        assert [m.line_number for m in caught.value.markers] == [3, 5, 7]
        message = str(caught.value)
        assert "line 3" in message
        assert "line 7" in message

    def test_a_formatter_disguised_leftover_closer_raises(self) -> None:
        disguised = "entry\n\n" + " ".join(">" * 7) + " main\n\n### N99\n"
        with pytest.raises(UnresolvedConflictError):
            format_markdown_document(disguised)

    def test_the_transform_itself_would_disguise_the_markers(self) -> None:
        """Why the refusal exists: formatting leaves no raw marker behind."""
        formatted = format_markdown_text(_CONFLICTED)
        assert _OPEN not in formatted
        assert "\n" + _CLOSE not in formatted

    def test_a_clean_document_formats_exactly_like_the_transform(self) -> None:
        doc = "# T\n\n| A | B |\n|---|---|\n| 1 | 2 |\n"
        assert format_markdown_document(doc) == format_markdown_text(doc)

    def test_a_setext_heading_underline_is_not_a_conflict(self) -> None:
        doc = f"Heading\n{_SEP}\n\nprose\n"
        assert format_markdown_document(doc) == format_markdown_text(doc)

    def test_a_fenced_example_is_still_refused_and_the_ways_through_are_named(self) -> None:
        """Review 1 M3: a fence can hold a real conflict, so it is not exempt."""
        fenced = f"# Doc\n\n```text\n{_OPEN} ours\n{_SEP}\n{_CLOSE} theirs\n```\n"
        with pytest.raises(UnresolvedConflictError) as caught:
            format_markdown_document(fenced)
        message = str(caught.value)
        assert "fenced code block" in message
        assert "shorten the marker run" in message
        assert "conflict_marker_commit_gate.options.exclude_paths" in message


#: Content mdformat rewrites: a list straight after a paragraph line, and an
#: unaligned table. Inside another tool's generated block it must stay as is.
_REFLOWABLE = "Summary:\n- one\n- two\n\n| a | bee |\n|---|---|\n| 1 | 2 |\n"


class TestForeignGeneratedBlocksAreKeptByteForByte:
    """GitHub #920: another generator's comment-delimited block is never reformatted.

    Its owner checks the block for staleness byte for byte, so a reflow by
    this formatter makes that check fail until the block is regenerated, and
    the next format breaks it again. The rest of the document is formatted.
    """

    @pytest.mark.parametrize(
        ("outer_open", "inner_open", "inner_close", "outer_close"),
        [
            ("<!-- BEGIN_A -->", "<!-- BEGIN_B -->", "<!-- END_B -->", "<!-- END_A -->"),
            ("<!-- x:start -->", "<!-- y:start -->", "<!-- y:end -->", "<!-- x:end -->"),
            ("<!-- BEGIN -->", "<!-- BEGIN -->", "<!-- END -->", "<!-- END -->"),
            ("<!-- outer -->", "<!-- outer -->", "<!-- /outer -->", "<!-- /outer -->"),
        ],
    )
    def test_a_nested_block_keeps_the_outer_block_whole(
        self, outer_open: str, inner_open: str, inner_close: str, outer_close: str
    ) -> None:
        block = (
            f"{outer_open}\n{_REFLOWABLE}{inner_open}\n{_REFLOWABLE}{inner_close}\n"
            f"{_REFLOWABLE}{outer_close}\n"
        )
        document = f"# Doc\n\n{block}\nTail *text*\n"

        assert block in format_markdown_document(document)

    @pytest.mark.parametrize(
        ("opener", "closer"),
        [
            ("<!-- kotlin-qa:begin -->", "<!-- kotlin-qa:end -->"),
            ("<!-- BEGIN_TF_DOCS -->", "<!-- END_TF_DOCS -->"),
            ("<!-- START doctoc generated TOC -->", "<!-- END doctoc generated TOC -->"),
            ("<!-- ALL-CONTRIBUTORS-LIST:START -->", "<!-- ALL-CONTRIBUTORS-LIST:END -->"),
            ("<!-- kotlin-qa -->", "<!-- /kotlin-qa -->"),
        ],
    )
    def test_the_block_is_unchanged_and_the_rest_is_formatted(
        self, opener: str, closer: str
    ) -> None:
        block = f"{opener}\n{_REFLOWABLE}{closer}\n"
        document = f"# Doc\n\n| x | why |\n|---|---|\n| 1 | 2 |\n\n{block}\nTail *text*\n"

        result = format_markdown_document(document)

        assert block in result
        assert "| x   | why |" in result

    def test_two_blocks_are_each_kept(self) -> None:
        first = f"<!-- a:begin -->\n{_REFLOWABLE}<!-- a:end -->\n"
        second = f"<!-- BEGIN b -->\n{_REFLOWABLE}<!-- END b -->\n"

        result = format_markdown_document(f"# Doc\n\n{first}\nMiddle\n\n{second}")

        assert first in result
        assert second in result

    def test_a_block_marker_inside_a_code_fence_protects_nothing(self) -> None:
        document = (
            "# Doc\n\n```text\n<!-- a:begin -->\n```\n\n| x | why |\n|---|---|\n| 1 | 2 |\n\n"
            "```text\n<!-- a:end -->\n```\n"
        )

        assert "| x   | why |" in format_markdown_document(document)

    def test_an_opener_with_no_closer_protects_nothing(self) -> None:
        document = "# Doc\n\n<!-- a:begin -->\n\n| x | why |\n|---|---|\n| 1 | 2 |\n"

        assert "| x   | why |" in format_markdown_document(document)

    def test_a_document_with_no_block_formats_as_before(self) -> None:
        document = f"# Doc\n\n{_REFLOWABLE}"

        assert format_markdown_document(document) == format_markdown_text(document)

    def test_frontmatter_and_a_block_together(self) -> None:
        block = f"<!-- a:begin -->\n{_REFLOWABLE}<!-- a:end -->\n"
        document = f"---\ntitle: x\n---\n\n# Doc\n\n{block}"

        result = format_markdown_document(document)

        assert result.startswith("---\ntitle: x\n---\n")
        assert block in result
