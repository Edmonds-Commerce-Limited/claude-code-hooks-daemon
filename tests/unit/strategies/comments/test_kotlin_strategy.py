"""Tests for Kotlin comment strategy."""

from claude_code_hooks_daemon.strategies.comments.extractor import extract_comment_spans
from claude_code_hooks_daemon.strategies.comments.kotlin_strategy import (
    KotlinCommentStrategy,
)
from claude_code_hooks_daemon.strategies.comments.protocol import CommentStrategy
from claude_code_hooks_daemon.strategies.comments.syntax import KOTLIN_SYNTAX


def test_implements_protocol() -> None:
    assert isinstance(KotlinCommentStrategy(), CommentStrategy)


def test_language_name() -> None:
    assert KotlinCommentStrategy().language_name == "Kotlin"


def test_extensions() -> None:
    assert KotlinCommentStrategy().extensions == (".kt", ".kts")


def test_syntax_is_kotlin_syntax() -> None:
    assert KotlinCommentStrategy().syntax is KOTLIN_SYNTAX


def test_a_backslash_ends_a_raw_string() -> None:
    """A raw string has no escapes, so its closing quotes close it."""
    source = 'val a = """C:\\dir\\"""\nval b = 1 // a comment\nval c = """d"""\n'
    spans = extract_comment_spans(source, KotlinCommentStrategy().syntax)
    assert [span.text for span in spans] == ["// a comment"]


def test_skip_directories_nonempty() -> None:
    assert len(KotlinCommentStrategy().skip_directories) > 0


def test_get_acceptance_tests_returns_at_least_one() -> None:
    assert len(KotlinCommentStrategy().get_acceptance_tests()) >= 1
