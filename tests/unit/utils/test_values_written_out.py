"""The paths of a commit with their plain variables written out, as two gates read it (#1231)."""

from __future__ import annotations

import time
from dataclasses import replace

import pytest

from claude_code_hooks_daemon.utils.git_commit_parsing import CommitReading, read_commit_form
from claude_code_hooks_daemon.utils.values_written_out import (
    with_paths_written_out,
    with_values_written_out,
)
from tests.load_scaling import scaled_cpu_seconds


def _reading(command: str) -> CommitReading:
    return with_paths_written_out(read_commit_form(command), command)


@pytest.mark.parametrize(
    "command",
    [
        'P=a/b.md; git commit -m "one two" -- $P',
        'P=a/b.md; git commit -m "one two" -- "$P"',
        'P=a/b.md; git commit -m "one two" -- ${P}',
        'P=a; git commit -m "one two" -- $P/b.md',
        'P=a/b.md && git commit -m "one two" -- "$P"',
        'P="a/b.md"\ngit commit -m "one two" -- $P',
        'P=a; Q=b.md; git commit -m "one two" -- "$P/$Q"',
        'export P=a/b.md; git commit -m "one two" -- $P',
        'Q=a/b.md; P=$Q; git commit -m "one two" -- $P',
        "P=a/b.md; git commit -m 'read the source, unset; case=1' -- $P",
        'P=a/b.md; git commit -m "it\'s one" -- $P',
        'P=a/b.md; git add "$P" && git commit -m "one two" -- "$P"',
        "P=a/b.md; cd sub && git commit -m x -- $P",
    ],
)
def test_a_plain_value_set_in_front_is_written_out(command: str) -> None:
    reading = _reading(command)
    assert list(reading.form.pathspecs) == ["a/b.md"]
    assert [list(run.form.pathspecs) for run in reading.runs] == [["a/b.md"]]


def test_two_values_behind_one_export_are_written_out() -> None:
    reading = _reading("export P=a.md Q=b.md; git commit -m x -- $P $Q")
    assert list(reading.form.pathspecs) == ["a.md", "b.md"]


@pytest.mark.parametrize(
    "command",
    [
        "P=a.md git commit -m x -- $P",
        "if true; then P=a.md; fi; git commit -m x -- $P",
        "for i in 1 2; do P=a.md; done; git commit -m x -- $P",
        "f() { P=a.md; }; f; git commit -m x -- $P",
        "(P=a.md); git commit -m x -- $P",
        "P=a.md | cat; git commit -m x -- $P",
        "false || P=a.md; git commit -m x -- $P",
        "P=a.md; P=b.md; git commit -m x -- $P",
        "P=a.md; read P; git commit -m x -- $P",
        "P=a.md; unset P; git commit -m x -- $P",
        'P=a.md; eval "$(cat n.sh)"; git commit -m x -- $P',
        "P=a.md; . ./n.sh; git commit -m x -- $P",
        "P=a.md; source n.sh; git commit -m x -- $P",
        "P=a.md; P+=x; git commit -m x -- $P",
        "for P in a.md b.md; do git commit -m x -- $P; done",
        'P="a.md b.md"; git commit -m x -- $P',
        "P='*.md'; git commit -m x -- $P",
        "P=$(cat n.txt); git commit -m x -- $P",
        "P=a.md; git commit -m x -- '$P'",
        "git commit -m x -- $P",
        "test -f x && P=a.md; git commit -m x -- $P",
        "P=a.md & git commit -m x -- $P",
        "git commit -m x -- $P; P=a.md",
        "IFS=/; P=a/b.md; git commit -m x -- $P",
        "declare P=a.md; git commit -m x -- $P",
        "local P=a.md; git commit -m x -- $P",
        "readonly P=a.md; git commit -m x -- $P",
        "printf -v P a.md; git commit -m x -- $P",
        "P=a.md; git commit -m x -- \\$P",
        'P=a.md; git commit -m x -- "\\$P"',
        "P=a.md; git commit -m x -- ${P:-x}",
        "P=a.md; git commit -m x -- ${P#a}",
        "P=a.md; git commit -m x -- ${P%.md}",
        "P=$Q; git commit -m x -- $P",
        "P=$((1+2)); git commit -m x -- $P",
        "P=`cat n.txt`; git commit -m x -- $P",
        "P='a;b.md'; git commit -m x -- $P",
        "P='a&b.md'; git commit -m x -- $P",
        "P=~/a.md; git commit -m x -- $P",
        "P=a.md ls; git commit -m x -- $P",
        # Known limits: a value set behind another command, and a here-document.
        "cd sub && P=a.md; git commit -m x -- $P",
        "P=a.md; git commit -m \"$(cat <<'E'\none\nE\n)\" -- $P",
        "P=a.md; git commit -F - -- $P <<'E'\none\nE",
        # One path that stays unknown keeps the others as they are.
        "P=a.md; Q=$(cat n.txt); git commit -m x -- $P $Q",
        "P=a.md; git commit -m x -- $P $Q",
        "P=a.md; git commit -m x -- $P ~/b.md",
        "P=a.md; git commit -m x -- $P {b,c}.md",
        "P=a.md; git commit -m x -- $P && git commit -m y -- $Q",
        # A value that is an option is none of the paths.
        "P=-a; git commit -m x $P",
        "P=--include; git commit -m x $P c.md",
        "P=-mx; git commit $P c.md",
    ],
)
def test_any_other_value_leaves_the_reading_as_it_was(command: str) -> None:
    assert _reading(command) == read_commit_form(command)


@pytest.mark.parametrize(
    "command",
    [
        "P=a.md; git add $P && git commit -m x -- $P",
        "P=a.md; D=sub; cd $D && git commit -m x -- $P",
        "P=a.md; D=sub; git -C $D commit -m x -- $P",
        "P=a.md; git commit -m x -- $P && git commit -m y -- c.md",
        "P=a.md; git commit --include -m x -- $P",
    ],
)
def test_only_the_paths_change(command: str) -> None:
    before = read_commit_form(command)
    after = _reading(command)

    assert "a.md" in after.form.pathspecs
    assert "$P" not in after.form.pathspecs
    assert (after.stagings, after.moves, after.moves_certain, after.certain) == (
        before.stagings,
        before.moves,
        before.moves_certain,
        before.certain,
    )
    assert after.form.include == before.form.include
    assert [replace(run, form=before.form) for run in after.runs] == [
        replace(run, form=before.form) for run in before.runs
    ]


@pytest.mark.parametrize(
    "command",
    ["git commit -m 'a $b' -- c.md", "ls 'a b' \"c d\"", "P='a b'; ls", "echo 'q 0' \"$P\" 'x y'"],
)
def test_a_command_without_such_a_value_comes_back_as_it_is(command: str) -> None:
    assert with_values_written_out(command) == command


@pytest.mark.parametrize(
    "command",
    ["P=a.md; echo \"$P '\ue000 0'\"; git commit -m x -- $P", 'P=a.md; git commit -m x -- $P "a b'],
    ids=["sign-of-a-stand-in", "quote-that-never-closes"],
)
def test_a_command_that_cannot_be_read_so_comes_back_as_it_is(command: str) -> None:
    assert with_values_written_out(command) == command


def test_quoted_texts_come_back_as_they_were() -> None:
    command = 'P=a.md; git commit -m \'q 1\' -m "two $P" -m "it\'s 3" -- $P'
    expected = 'P=a.md; git commit -m \'q 1\' -m "two a.md" -m "it\'s 3" -- a.md'
    assert with_values_written_out(command) == expected


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        (
            "P=a.md; echo \"$P 'q 7'\"; git commit -m x -- $P",
            "P=a.md; echo \"a.md 'q 7'\"; git commit -m x -- a.md",
        ),
        (
            "P=a.md; echo \"$P 'q 0'\" 'x y'; git commit -m x -- $P",
            "P=a.md; echo \"a.md 'q 0'\" 'x y'; git commit -m x -- a.md",
        ),
        (
            "P=q; echo \"'$P 0'\" 'x y'; git commit -m x -- $P",
            "P=q; echo \"'q 0'\" 'x y'; git commit -m x -- q",
        ),
    ],
)
def test_a_text_like_a_stand_in_is_not_taken_for_one(command: str, expected: str) -> None:
    assert with_values_written_out(command) == expected


@pytest.mark.perf_sweep
def test_a_quote_that_never_closes_is_read_quickly() -> None:
    command = 'P=a.md; git commit -m x -- $P "' + '\\"' * 20_000
    began = time.process_time()
    assert with_values_written_out(command) == command
    assert time.process_time() - began < scaled_cpu_seconds(1.0)
