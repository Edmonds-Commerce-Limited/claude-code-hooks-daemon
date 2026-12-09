"""Tests for LinearShlex: stdlib shlex's tokens at a cost linear in token length."""

from __future__ import annotations

import random
import shlex
from collections.abc import Callable

import pytest

from claude_code_hooks_daemon.utils.linear_shlex import LinearShlex, split
from tests.scaling import SIZE_FACTOR, SUPERLINEAR_RATIO, scaling_ratio

# Every character class the state machine branches on: word characters,
# whitespace and newlines, both quotes, the escape, a commenter, and each
# punctuation character the project's callers configure.
_ALPHABET = "ab_./-~*=$` \t\n'\"\\#(){}!<>;|&"
_PUNCTUATION_CHARS = "(){}!<>"
_CORPUS = (
    "",
    "   ",
    "echo hello world",
    "echo 'single quoted' \"double quoted\"",
    'echo "a \\" b" \'c \\ d\'',
    "echo a\\ b c\\\\d",
    "echo \"\\x\" '\\x' \\x",
    "(./run_all.sh)",
    "{a,b}!x<in>out",
    "a((b))c",
    "CI=1 ./scripts/qa/run_all.sh >out.txt",
    "echo a # a comment\necho b",
    "echo ''",
    'echo ""',
    "echo a''b",
    'echo "unterminated',
    "echo 'unterminated",
    "echo trailing\\",
)


def _bash_and_stdlib_agree_on_comments(text: str) -> bool:
    """True when every ``#`` in ``text`` is one both lexers read alike.

    The stdlib starts a comment at a ``#`` anywhere outside quotes; bash, and
    so :class:`LinearShlex`, only where a word begins (issue #609). The two
    agree on a ``#`` that opens the text or follows unescaped whitespace.
    """
    for index, char in enumerate(text):
        if char != "#" or index == 0:
            continue
        before = text[index - 1]
        if before not in " \t\n" or (index >= 2 and text[index - 2] == "\\"):
            return False
    return True


def _tokens(
    lexer_cls: type[shlex.shlex], text: str, configuration: tuple[bool, bool, bool]
) -> list[str] | str:
    """Every token ``lexer_cls`` yields for ``text``, or the error it raised.

    ``configuration`` is ``(posix, punctuation_chars set, whitespace_split)``.
    """
    posix, punctuation, whitespace_split = configuration
    if punctuation:
        lexer = lexer_cls(text, posix=posix, punctuation_chars=_PUNCTUATION_CHARS)
    else:
        lexer = lexer_cls(text, posix=posix)
    lexer.whitespace_split = whitespace_split
    try:
        return list(lexer)
    except ValueError as exc:
        return f"ValueError: {exc}"


_CONFIGURATIONS = [
    pytest.param(
        (posix, punctuation, split),
        id=f"posix={posix},punctuation={punctuation},whitespace_split={split}",
    )
    for posix in (True, False)
    for punctuation in (True, False)
    for split in (True, False)
]


class TestTokensMatchTheStdlib:
    """LinearShlex changes the cost of a token, never the token."""

    @pytest.mark.parametrize("configuration", _CONFIGURATIONS)
    @pytest.mark.parametrize("text", _CORPUS)
    def test_the_corpus_tokenises_identically(
        self, text: str, configuration: tuple[bool, bool, bool]
    ) -> None:
        assert _tokens(LinearShlex, text, configuration) == _tokens(
            shlex.shlex, text, configuration
        )

    @pytest.mark.parametrize("configuration", _CONFIGURATIONS)
    def test_random_text_tokenises_identically(
        self, configuration: tuple[bool, bool, bool]
    ) -> None:
        generator = random.Random(466196)
        mismatches = []
        for _ in range(3000):
            text = "".join(generator.choice(_ALPHABET) for _ in range(generator.randint(0, 24)))
            if not _bash_and_stdlib_agree_on_comments(text):
                continue
            ours = _tokens(LinearShlex, text, configuration)
            theirs = _tokens(shlex.shlex, text, configuration)
            if ours != theirs:
                mismatches.append(f"{text!r}: {ours!r} != {theirs!r}")
        assert not mismatches, "\n".join(mismatches[:10])

    @pytest.mark.parametrize("comments", [True, False])
    @pytest.mark.parametrize("text", _CORPUS)
    def test_split_matches_the_stdlib_split(self, text: str, comments: bool) -> None:
        def outcome(function: Callable[..., list[str]]) -> list[str] | str:
            try:
                return function(text, comments=comments)
            except ValueError as exc:
                return f"ValueError: {exc}"

        assert outcome(split) == outcome(shlex.split)

    def test_random_text_splits_identically(self) -> None:
        generator = random.Random(483197)
        for _ in range(3000):
            text = "".join(generator.choice(_ALPHABET) for _ in range(generator.randint(0, 24)))
            if not _bash_and_stdlib_agree_on_comments(text):
                continue
            try:
                expected: list[str] | str = shlex.split(text)
            except ValueError as exc:
                expected = f"ValueError: {exc}"
            try:
                actual: list[str] | str = split(text)
            except ValueError as exc:
                actual = f"ValueError: {exc}"
            assert actual == expected, repr(text)

    def test_the_token_attribute_is_reset_after_each_token(self) -> None:
        lexer = LinearShlex("alpha beta", posix=True)
        lexer.whitespace_split = True
        assert lexer.get_token() == "alpha"
        assert lexer.token == ""


class TestACommentStartsOnlyWhereAWordBegins:
    """Bash's rule, not the stdlib's: a mid-word ``#`` is text (issue #609)."""

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            pytest.param("echo ${p#*x} done", ["echo", "${p#*x}", "done"], id="prefix-strip"),
            pytest.param("echo ${x##y} ${#arr}", ["echo", "${x##y}", "${#arr}"], id="expansions"),
            pytest.param("echo a#b", ["echo", "a#b"], id="mid-word"),
            pytest.param('echo "a#b"', ["echo", "a#b"], id="quoted"),
            pytest.param('echo "a"#b', ["echo", "a#b"], id="after-a-closing-quote"),
            pytest.param("echo a\\ #b", ["echo", "a #b"], id="after-an-escaped-space"),
            pytest.param("echo a # c\necho b", ["echo", "a", "echo", "b"], id="trailing-comment"),
            pytest.param("#c\necho b", ["echo", "b"], id="leading-comment"),
            pytest.param("echo a\t#c", ["echo", "a"], id="after-a-tab"),
        ],
    )
    def test_split_with_comments(self, text: str, expected: list[str]) -> None:
        assert split(text, comments=True) == expected

    def test_a_metacharacter_ends_a_word_so_a_hash_after_it_is_a_comment(self) -> None:
        lexer = LinearShlex("a;#c\nb", posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        assert list(lexer) == ["a", ";", "b"]

    def test_a_brace_is_no_word_boundary_even_as_punctuation(self) -> None:
        lexer = LinearShlex("{#x} y", posix=True, punctuation_chars="(){}")
        lexer.whitespace_split = True
        assert list(lexer) == ["{", "#x", "}", "y"]

    def test_without_whitespace_split_an_expansion_keeps_its_hash(self) -> None:
        lexer = LinearShlex("${#arr} # c", posix=True)
        assert "#" in list(lexer)


class TestCostIsLinearInTokenLength:
    """A long word is the input the stdlib's per-character copy is quadratic in."""

    @pytest.mark.parametrize(
        "shape",
        [
            pytest.param("a", id="bare word"),
            pytest.param("'", id="single-quoted"),
            pytest.param('"', id="double-quoted"),
        ],
    )
    def test_a_long_token_costs_linear_time(self, shape: str) -> None:
        small_n = 50 * 1024

        def text_at(size: int) -> str:
            if shape == "a":
                return "echo " + "a" * size
            return f"echo {shape}{'a' * size}{shape}"

        def work_at(size: int) -> None:
            lexer = LinearShlex(text_at(size), posix=True, punctuation_chars=_PUNCTUATION_CHARS)
            lexer.whitespace_split = True
            list(lexer)

        ratio = scaling_ratio(work_at, small_n, text_at(SIZE_FACTOR * small_n))
        assert ratio <= SUPERLINEAR_RATIO, f"cost grew {ratio:.0f}x for {SIZE_FACTOR}x input"
