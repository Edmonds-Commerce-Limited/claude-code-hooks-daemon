"""Which quoted values hold a group nobody expands, and what is known of its text (GitHub #1133)."""

import pytest

from claude_code_hooks_daemon.utils.quoted_groups import (
    letters_around,
    quoted_groups,
    with_known_values,
)


def _values(text: str) -> list[str]:
    return [text[start:end] for _name, start, end in quoted_groups(text)]


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ('P="(x)?($y)"', "(x)?($y)"),
        ('P="a?($(date))b"; echo "$P"', "a?($(date))b"),
        ("P='a?($(f))b'", "a?($(f))b"),
        ('if x; then\n  P="(x)?($y)"\nfi', "(x)?($y)"),
        ('P="(x)?($y)"\n[[ $z =~ $P ]] && echo yes', "(x)?($y)"),
    ],
)
def test_a_value_only_used_in_quotes_is_reported(text: str, value: str) -> None:
    assert _values(text) == [value]


@pytest.mark.parametrize(
    "text",
    [
        'P="a?(b)"',
        'P="?($y)*"; cat $P',
        'P="?($y)*"; cat ${P}',
        'P="?($y)*"; Q=$P; cat $Q',
        'P="?($y)*"; Q="$P"; cat $Q',
        'P="?($y)*"; for f in $P; do cat "$f"; done',
        'P="?($y)*" cat x',
        "echo 'P=\"?($y)*\"' > x.sh",
        'cat > x.sh <<E\nP="?($y)"\nE',
        "cat ?($y)",
    ],
)
def test_any_other_value_is_not_reported(text: str) -> None:
    assert _values(text) == []


@pytest.mark.parametrize(
    ("text", "word", "filled"),
    [
        ('y=foo; P="?($y)"', "?($y)", ["?(foo)"]),
        ('y=foo; P="?(${y})"', "?(${y})", ["?(foo)"]),
        ('for y in a b; do P="?($y)"; done', "?($y)", ["?()", "?(a)", "?(b)"]),
        ('P="?($y)"', "?($y)", None),
        ('y=$(date); P="?($y)"', "?($y)", None),
        ('P="?($(date))"', "?($(date))", None),
        ('P="?(${y:-z})"', "?(${y:-z})", None),
        ('P="?($1)"', "?($1)", None),
    ],
)
def test_a_group_is_filled_only_with_what_the_text_shows(
    text: str, word: str, filled: list[str] | None
) -> None:
    assert with_known_values(word, text) == filled


@pytest.mark.parametrize(
    ("word", "letters"),
    [
        ("?($y)", ""),
        ("?($y)*", ""),
        ("a?($(date))b", "a*b"),
        ("id?($y)", "id*"),
        ("a?(b(c)$y)/d", "a*/d"),
        ("a?($y", "a?($y"),
    ],
)
def test_the_letters_around_the_groups(word: str, letters: str) -> None:
    assert letters_around(word) == letters
