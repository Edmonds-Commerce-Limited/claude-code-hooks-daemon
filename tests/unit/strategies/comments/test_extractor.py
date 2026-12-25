"""Tests for extract_comment_spans() - the shared comment-extraction engine.

Every CommentStrategy supplies only DATA (CommentSyntax); this module's
algorithm is the ONE place that walks source text and turns it into
CommentSpan objects, for both comment_size and comment_changelog to scan.
"""

import pytest

from claude_code_hooks_daemon.strategies.comments.extractor import (
    CommentSpan,
    extract_comment_spans,
)
from claude_code_hooks_daemon.strategies.comments.syntax import (
    GO_SYNTAX,
    PHP_SYNTAX,
    PYTHON_SYNTAX,
    SLASH_DOC_SYNTAX,
    SLASH_SYNTAX,
    TEMPLATE_LITERAL_SYNTAX,
    CommentSyntax,
)

HASH = CommentSyntax(line_prefixes=("#",))


class TestCommentSpanProperties:
    """CommentSpan derives line_count / max_line_length from its text."""

    def test_single_line_span(self) -> None:
        span = CommentSpan(text="# hello", start_line=0, end_line=0, is_doc=False)
        assert span.line_count == 1
        assert span.max_line_length == len("# hello")

    def test_multi_line_span(self) -> None:
        span = CommentSpan(text="# one\n# two-longer", start_line=0, end_line=1, is_doc=False)
        assert span.line_count == 2
        assert span.max_line_length == len("# two-longer")


class TestEmptyAndNoComments:
    def test_empty_content_returns_no_spans(self) -> None:
        assert extract_comment_spans("", HASH) == []

    def test_content_with_no_comments_returns_no_spans(self) -> None:
        content = "x = 1\ny = 2\n"
        assert extract_comment_spans(content, HASH) == []


class TestLineCommentRuns:
    def test_single_full_line_comment(self) -> None:
        spans = extract_comment_spans("# a comment\nx = 1\n", HASH)
        assert len(spans) == 1
        assert spans[0].text == "# a comment"
        assert spans[0].start_line == 0
        assert spans[0].end_line == 0
        assert spans[0].is_doc is False

    def test_contiguous_comment_lines_merge_into_one_span(self) -> None:
        content = "# line one\n# line two\n# line three\nx = 1\n"
        spans = extract_comment_spans(content, HASH)
        assert len(spans) == 1
        assert spans[0].start_line == 0
        assert spans[0].end_line == 2
        assert spans[0].text == "# line one\n# line two\n# line three"

    def test_blank_line_breaks_the_run(self) -> None:
        content = "# first\n\n# second\n"
        spans = extract_comment_spans(content, HASH)
        assert len(spans) == 2
        assert spans[0].text == "# first"
        assert spans[1].text == "# second"

    def test_code_line_breaks_the_run(self) -> None:
        content = "# first\nx = 1\n# second\n"
        spans = extract_comment_spans(content, HASH)
        assert len(spans) == 2

    def test_indented_comment_only_line_still_counts_as_comment_only(self) -> None:
        content = "    # indented\n    # also indented\n"
        spans = extract_comment_spans(content, HASH)
        assert len(spans) == 1
        assert spans[0].start_line == 0
        assert spans[0].end_line == 1


class TestTrailingInlineComments:
    """The field report's real shape: CODE followed by a trailing comment."""

    def test_trailing_comment_is_its_own_single_line_span(self) -> None:
        content = 'CCY_VERSION="3.27.1"  # Patch: released\n'
        spans = extract_comment_spans(content, HASH)
        assert len(spans) == 1
        assert spans[0].text == "# Patch: released"
        assert spans[0].line_count == 1

    def test_trailing_comment_does_not_include_the_code_prefix(self) -> None:
        content = "x = compute_something(1, 2, 3)  # explain the magic numbers\n"
        spans = extract_comment_spans(content, HASH)
        assert len(spans) == 1
        assert "compute_something" not in spans[0].text
        assert spans[0].text.startswith("#")

    def test_trailing_comment_followed_by_full_line_comment_is_two_spans(self) -> None:
        content = "x = 1  # trailing\n# standalone\n"
        spans = extract_comment_spans(content, HASH)
        assert len(spans) == 2
        assert spans[0].text == "# trailing"
        assert spans[1].text == "# standalone"


class TestBlockComments:
    def test_single_line_block_comment(self) -> None:
        content = "x = 1; /* explain */\n"
        spans = extract_comment_spans(content, SLASH_SYNTAX)
        assert len(spans) == 1
        assert spans[0].text == "/* explain */"
        assert spans[0].is_doc is False

    def test_multi_line_block_comment(self) -> None:
        content = "/*\n * line one\n * line two\n */\ncode();\n"
        spans = extract_comment_spans(content, SLASH_SYNTAX)
        assert len(spans) == 1
        assert spans[0].start_line == 0
        assert spans[0].end_line == 3
        assert spans[0].line_count == 4

    def test_line_comment_after_block_comment_is_separate(self) -> None:
        content = "/* block */\n// line\n"
        spans = extract_comment_spans(content, SLASH_SYNTAX)
        assert len(spans) == 2
        assert spans[0].is_doc is False
        assert spans[1].text == "// line"


class TestUnterminatedOpeners:
    """An opener with no closer later in the content is not a comment span (GitHub #75)."""

    def test_unterminated_block_opener_yields_no_span(self) -> None:
        assert extract_comment_spans("/* never closes\nmore text\n", SLASH_SYNTAX) == []

    def test_unterminated_doc_opener_yields_no_span(self) -> None:
        assert extract_comment_spans("/** never closes\nmore text\n", SLASH_DOC_SYNTAX) == []

    def test_unterminated_python_docstring_opener_yields_no_span(self) -> None:
        assert extract_comment_spans('"""never closes\nx = 1\n', PYTHON_SYNTAX) == []

    def test_opener_inside_a_string_does_not_swallow_the_following_code(self) -> None:
        glob_literal = 'let p = "src' + "/" + '*.rs";'
        lines = ["fn main() {", f"    {glob_literal}", "}"]
        lines += [f"fn f{n}() {{}}" for n in range(40)]
        assert extract_comment_spans("\n".join(lines) + "\n", SLASH_SYNTAX) == []

    def test_scanning_resumes_on_the_next_line_as_code(self) -> None:
        opener = 'let p = "a' + "/" + '*b";'
        content = f"{opener}\n// real comment\nx = 1\n"
        spans = extract_comment_spans(content, SLASH_SYNTAX)
        assert [span.text for span in spans] == ["// real comment"]
        assert spans[0].start_line == 1

    def test_terminated_comment_later_is_still_extracted(self) -> None:
        opener = 'let p = "a' + "/" + '*b";'
        content = f"{opener}\n// line comment\n"
        spans = extract_comment_spans(content, SLASH_SYNTAX)
        assert len(spans) == 1
        assert spans[0].text == "// line comment"

    def test_a_closer_on_a_later_line_does_not_make_a_string_a_comment(self) -> None:
        content = 'let p = "a' + "/" + '*b";\nlet q = 1;\n*/\n'
        assert extract_comment_spans(content, SLASH_SYNTAX) == []

    def test_fragment_mode_reads_unterminated_block_opener_to_the_end(self) -> None:
        content = "code();\n/*\n * one\n * two\n"
        spans = extract_comment_spans(content, SLASH_SYNTAX, unterminated_is_comment=True)
        assert len(spans) == 1
        assert spans[0].text == "/*\n * one\n * two"
        assert (spans[0].start_line, spans[0].end_line) == (1, 3)
        assert spans[0].is_doc is False

    def test_fragment_mode_marks_unterminated_doc_opener_as_doc(self) -> None:
        spans = extract_comment_spans(
            "/**\n * doc\n", SLASH_DOC_SYNTAX, unterminated_is_comment=True
        )
        assert len(spans) == 1
        assert spans[0].is_doc is True

    def test_fragment_mode_reads_unterminated_python_docstring(self) -> None:
        spans = extract_comment_spans('"""\nnote\n', PYTHON_SYNTAX, unterminated_is_comment=True)
        assert [span.text for span in spans] == ['"""\nnote']

    def test_fragment_mode_leaves_terminated_comments_unchanged(self) -> None:
        content = "/* a */\n// b\n"
        assert extract_comment_spans(
            content, SLASH_SYNTAX, unterminated_is_comment=True
        ) == extract_comment_spans(content, SLASH_SYNTAX)

    @pytest.mark.parametrize(
        "code_line",
        [
            'const files = glob("dist/*.js");',
            'headers = {"Accept": "*/*", "X": "src/*.rs"}',
            "let p = 'src/*.rs';",
            "p := `dist/*.go`",
            'let c = \'"\'; let p = "a/*b";',
            'let s = "say \\"hi\\" a/*b";',
            'call(x, "a/*b")',
        ],
    )
    def test_fragment_mode_ignores_unterminated_opener_inside_a_string(
        self, code_line: str
    ) -> None:
        content = code_line + "\n" + "\n".join(f"fn f{n}() {{}}" for n in range(45)) + "\n"
        assert extract_comment_spans(content, SLASH_DOC_SYNTAX, unterminated_is_comment=True) == []

    def test_fragment_mode_string_opener_does_not_hide_a_later_real_comment(self) -> None:
        content = 'let p = "a/*b";\n// real\n/*\n * open\n'
        spans = extract_comment_spans(content, SLASH_SYNTAX, unterminated_is_comment=True)
        assert [(s.text, s.start_line) for s in spans] == [("// real", 1), ("/*\n * open", 2)]

    @pytest.mark.parametrize(
        ("content", "start_line"),
        [
            ("  /* opens here\n more\n", 0),
            ("call(); /* opens after code\n more\n", 0),
            ("fn f<'a>(x: &'a str) { /* opens after lifetimes\n more\n", 0),
            ('let s = "done"; /* opens after a closed string\n more\n', 0),
            ("let c = '\"'; /* opens after a quote char\n more\n", 0),
            ("fn f(x: &'a str) { /* Prior v1.2: it's\n more\n", 0),
            ("impl<'a> X { /* don't\n more\n", 0),
            ('const r = /"/; /* Prior v1.2: a\n more\n', 0),
            ("x = it's; /* can't\n more\n", 0),
            ("fn f<'a, 'b>(x: &'a T) { /* it's\n more\n", 0),
        ],
    )
    def test_fragment_mode_still_reads_unterminated_opener_outside_a_string(
        self, content: str, start_line: int
    ) -> None:
        spans = extract_comment_spans(content, SLASH_SYNTAX, unterminated_is_comment=True)
        assert len(spans) == 1
        assert spans[0].start_line == start_line
        assert spans[0].text.endswith(" more")

    def test_terminated_multi_line_block_comment_is_unchanged(self) -> None:
        content = "/*\n * one\n * two\n */\ncode();\n"
        spans = extract_comment_spans(content, SLASH_SYNTAX)
        assert [(s.start_line, s.end_line) for s in spans] == [(0, 3)]
        assert spans[0].text == "/*\n * one\n * two\n */"


#: The syntaxes whose literal may span lines, with the quote that does it.
_SPANNING = [
    pytest.param(GO_SYNTAX, "`", id="go-raw"),
    pytest.param(TEMPLATE_LITERAL_SYNTAX, "`", id="js-template"),
    pytest.param(SLASH_DOC_SYNTAX, '"""', id="java-text-block"),
    pytest.param(SLASH_SYNTAX, '"""', id="swift-multi-line"),
]


class TestOpenersInsideAString:
    """A block opener in a string opens no comment, whatever follows it (GitHub #1159)."""

    @pytest.mark.parametrize("fragment", [False, True], ids=["whole-file", "fragment"])
    @pytest.mark.parametrize(
        "content",
        [
            'a := "ls src/*"\nfoo()\nb := "*/ done"\n',
            'a := "/* x */"\n',
            "a := `src/*`\nfoo()\nb := `*/`\n",
            'a := "it is \\"quoted\\" src/*"\nfoo()\n',
        ],
        ids=["closer-in-a-later-string", "both-in-one-string", "backticks", "escaped-quote"],
    )
    def test_a_quoted_opener_yields_no_span(self, content: str, fragment: bool) -> None:
        assert extract_comment_spans(content, GO_SYNTAX, unterminated_is_comment=fragment) == []

    def test_a_real_comment_behind_the_string_on_its_line_is_read(self) -> None:
        spans = extract_comment_spans('a("src/*"); /* real\n more */\nb()\n', SLASH_SYNTAX)
        assert [(s.text, s.start_line, s.end_line) for s in spans] == [("/* real\n more */", 0, 1)]

    @pytest.mark.parametrize("fragment", [False, True], ids=["whole-file", "fragment"])
    @pytest.mark.parametrize(("syntax", "quote"), _SPANNING)
    @pytest.mark.parametrize("closer", ["", 'x = "*/"\n'], ids=["no-closer", "later-closer"])
    def test_an_opener_on_an_inner_line_of_a_string_yields_no_span(
        self, syntax: CommentSyntax, quote: str, closer: str, fragment: bool
    ) -> None:
        content = f"s = {quote}first\nls src/*\nhttp://x\nlast{quote}\nfoo()\n{closer}"
        assert extract_comment_spans(content, syntax, unterminated_is_comment=fragment) == []

    @pytest.mark.parametrize(("syntax", "quote"), _SPANNING)
    def test_comments_after_a_string_over_lines_are_read(
        self, syntax: CommentSyntax, quote: str
    ) -> None:
        content = f"s = {quote}a/*\nb{quote} // tail\n/* own\n block */\n"
        spans = extract_comment_spans(content, syntax)
        assert [(s.text, s.start_line) for s in spans] == [("// tail", 1), ("/* own\n block */", 2)]

    @pytest.mark.parametrize(
        "content",
        [
            "// a lone ` in a comment\n/* real */\n// another ` here\n",
            "/* a lone ` in a block */\n/* real */\n// another ` here\n",
        ],
    )
    def test_a_quote_in_a_comment_opens_no_string(self, content: str) -> None:
        texts = [s.text for s in extract_comment_spans(content, GO_SYNTAX)]
        assert "/* real */" in texts
        assert len(texts) == 3

    def test_a_quote_that_never_closes_opens_no_string(self) -> None:
        spans = extract_comment_spans("a ` b\n/* real */\n", GO_SYNTAX)
        assert [s.text for s in spans] == ["/* real */"]

    def test_a_backslash_ends_no_raw_string_early_and_escapes_in_a_template(self) -> None:
        raw = "s := `a\nb\\`\n/* real */\nt := `c`\n"
        assert [s.text for s in extract_comment_spans(raw, GO_SYNTAX)] == ["/* real */"]
        template = "s = `a\nb\\` src/*\nc`\n/* real */\n"
        spans = extract_comment_spans(template, TEMPLATE_LITERAL_SYNTAX)
        assert [s.text for s in spans] == ["/* real */"]


class TestDocComments:
    def test_jsdoc_block_is_marked_is_doc(self) -> None:
        content = "/**\n * Documented function.\n */\nfunction f() {}\n"
        spans = extract_comment_spans(content, SLASH_DOC_SYNTAX)
        assert len(spans) == 1
        assert spans[0].is_doc is True

    def test_ordinary_block_comment_is_not_doc(self) -> None:
        content = "/* not a doc comment */\n"
        spans = extract_comment_spans(content, SLASH_DOC_SYNTAX)
        assert len(spans) == 1
        assert spans[0].is_doc is False

    def test_python_docstring_at_line_start_is_doc(self) -> None:
        content = '"""Module docstring."""\nimport os\n'
        spans = extract_comment_spans(content, PYTHON_SYNTAX)
        assert len(spans) == 1
        assert spans[0].is_doc is True

    def test_python_multiline_docstring_is_doc(self) -> None:
        content = '"""\nLine one.\nLine two.\n"""\nimport os\n'
        spans = extract_comment_spans(content, PYTHON_SYNTAX)
        assert len(spans) == 1
        assert spans[0].is_doc is True
        assert spans[0].start_line == 0
        assert spans[0].end_line == 3

    def test_python_inline_triple_quote_string_is_not_doc(self) -> None:
        # doc_requires_line_start=True: an assignment is NOT a docstring.
        content = 'query = """SELECT * FROM t"""\n'
        spans = extract_comment_spans(content, PYTHON_SYNTAX)
        assert spans == []

    def test_python_hash_comment_and_docstring_both_extracted(self) -> None:
        content = '# module note\n"""Docstring."""\n'
        spans = extract_comment_spans(content, PYTHON_SYNTAX)
        assert len(spans) == 2
        assert spans[0].is_doc is False
        assert spans[1].is_doc is True


class TestPhpDualLinePrefixes:
    def test_php_hash_and_slash_merge_into_one_contiguous_run(self) -> None:
        # Both markers are comment-only lines with nothing between them, so
        # they form ONE contiguous block regardless of which marker each
        # line uses -- matching plan-doc-size's "contiguous block" semantics.
        content = "# hash comment\n// slash comment\n"
        spans = extract_comment_spans(content, PHP_SYNTAX)
        assert len(spans) == 1
        assert spans[0].text == "# hash comment\n// slash comment"

    def test_php_hash_and_slash_separated_by_blank_line_stay_separate(self) -> None:
        content = "# hash comment\n\n// slash comment\n"
        spans = extract_comment_spans(content, PHP_SYNTAX)
        assert len(spans) == 2
        assert spans[0].text == "# hash comment"
        assert spans[1].text == "// slash comment"

    def test_php_phpdoc_block_is_doc(self) -> None:
        content = "/**\n * @param int $x\n */\n"
        spans = extract_comment_spans(content, PHP_SYNTAX)
        assert len(spans) == 1
        assert spans[0].is_doc is True


class TestMultipleSpansInOneFile:
    def test_realistic_mixed_file(self) -> None:
        content = (
            "#!/bin/bash\n"
            "# Header comment line one\n"
            "# Header comment line two\n"
            "\n"
            'VERSION="1.0.0"  # trailing note\n'
            "\n"
            "run_thing\n"
        )
        spans = extract_comment_spans(content, HASH)
        # The shebang is itself a comment-only line contiguous with the
        # header lines below it, so all three merge into one run.
        assert len(spans) == 2
        assert spans[0].text == "#!/bin/bash\n# Header comment line one\n# Header comment line two"
        assert spans[1].text == "# trailing note"
