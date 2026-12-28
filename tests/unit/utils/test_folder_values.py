"""Which folders a variable in front of a star may hold in a script (GitHub #1228)."""

import time
from collections import Counter

import pytest

from claude_code_hooks_daemon.utils.folder_values import (
    MAX_VALUES,
    folders_named,
    folders_read,
    spelled_out,
)
from claude_code_hooks_daemon.utils.shell_segmentation import mask_quoted
from tests.load_scaling import scaled_cpu_seconds

_READ = 'cat "$d"/*\n'
_SECONDS = 1.0


def _code(script: str) -> str:
    return mask_quoted(script, keep_double=False)


def _folders(script: str) -> list[tuple[str, ...]]:
    return [folders for _, folders in folders_read(script, _code(script))]


@pytest.mark.parametrize(
    ("script", "folders"),
    [
        ("d=.\n" + _READ, (".",)),
        ('d="tests"\ncat "${d}"/*\n', ("tests",)),
        ("d=.\ncat $d/a/*.md\n", (".",)),
        ("d=.\nd=tests\n" + _READ, ("tests",)),
        ("d=.\nd=$(mktemp -d)\n" + _READ, ()),
        ("d=$1\n" + _READ, ()),
        ("d=$HOME/x\n" + _READ, ()),
        ("d=${1}docs\n" + _READ, ()),
        ("d=`pwd`/a\n" + _READ, ()),
        ('d=""\n' + _READ, ()),
        ("for d in a $x/b; do\n" + _READ + "done\n", ("a",)),
        ("read -r d\n" + _READ, ()),
        (_READ, ()),
        ("if t; then\n  d=tests\nelse\n  d=docs\nfi\n" + _READ, ("docs", "tests")),
        ("d=.\nif t; then\n  d=tests\nelse\n  d=docs\nfi\n" + _READ, ("docs", "tests")),
        ("d=.\nif t; then\n  d=tests\nfi\n" + _READ, (".", "tests")),
        ("d=.\nif t; then d=a; elif u; then d=b; else d=c; fi\n" + _READ, ("a", "b", "c")),
        ("d=.\nif t; then d=a; elif u; then d=b; fi\n" + _READ, (".", "a", "b")),
        ("d=.\ncase $1 in\na) d=x ;;\n*) d=y ;;\nesac\n" + _READ, ("x", "y")),
        ("d=.\ncase $1 in\na) d=x ;;\nb) d=y ;;\nesac\n" + _READ, (".", "x", "y")),
        ("d=. some\n" + _READ, ()),
        ("(\nd=.\n)\n" + _READ, ()),
        ("(\nd=.\n" + _READ + ")\n", (".",)),
        ("for d in . tests; do\n" + _READ + "done\n", (".", "tests")),
        ("for d in $x; do\n" + _READ + "done\n", ()),
        ("d=a\nwhile t; do\n" + _READ + "d=.\ndone\n", (".", "a")),
        ("while t; do\nd=a\n" + _READ + "d=.\ndone\n", ("a",)),
        ('declare d="."\n' + _READ, (".",)),
        ("export d=.\n" + _READ, (".",)),
        ("readonly d='.'\n" + _READ, (".",)),
        ("f() {\n  local d=.\n  " + _READ + "}\nf\n", (".",)),
        ("d=.\nf() {\n  " + _READ + "}\nf\n", (".",)),
        ("d=.\nf() {\n  local d\n  " + _READ + "}\nf\n", ()),
        ("d=.\nf() {\n  " + _READ + "}\n", (".",)),
        ("f() {\n  " + _READ + "}\nf\nd=.\n", ()),
        (
            "f() {\n  local d=.\n  d=$1\n}\ng() {\n  local d=tests\n  f\n  " + _READ + "}\ng\n",
            ("tests",),
        ),
        ("f() {\n  d=.\n}\nd=tests\nf\n" + _READ, (".",)),
        ("d=.\n# d=tests\n" + _READ, (".",)),
        ("d=.; " + _READ, (".",)),
        ("d=.\nif t; then d=tests; fi; " + _READ, (".", "tests")),
        ("d=.\nx=${#d}\n" + _READ, (".",)),
        ('d=.\n[[ "$n" =~ ^(a|b)$ ]] || exit 1\n' + _READ, (".",)),
        ("d=a\nif t; then\n  d=b\n  exit 1\nfi\n" + _READ, ("a",)),
        ("d=a\nif t; then\n  d=b\n  exit\nelse\n  d=c\nfi\n" + _READ, ("c",)),
        ("d=a\nif t; then\n  d=b\n  exit $?\nfi\n" + _READ, ("a",)),
        ('d=a\nif t; then\n  d=b\n  exit "$n" # it ends\nfi\n' + _READ, ("a",)),
        ("d=a\nif t; then\n  d=b\n  exit 1 2\nfi\n" + _READ, ("a", "b")),
        ("d=a\nif t; then\n  d=b\n  exit 1 &\nfi\n" + _READ, ("a", "b")),
        ("d=a\nif t; then\n  d=b\n  t | exit 1\nfi\n" + _READ, ("a", "b")),
        ("d=a\nif t; then\n  d=b\n  t |& exit 1\nfi\n" + _READ, ("a", "b")),
        ("d=a\nif t; then\n  d=b\n  t && exit 1\nfi\n" + _READ, ("a", "b")),
        ("d=a\nif t; then\n  d=b\n  t ||\n    exit 1\nfi\n" + _READ, ("a", "b")),
        ("d=a\nif t; then\n  d=b\n  { exit 1; } 2>&1 | u\nfi\n" + _READ, ("a", "b")),
        ("d=a\nif t; then\n  d=b\n  { exit 1; }\nfi\n" + _READ, ("a",)),
        ("d=a\nif t; then\n  d=b\n  if u; then exit 1; fi | v\nfi\n" + _READ, ("a", "b")),
        ("d=a\nt && d=b\n" + _READ, ("a", "b")),
        ("d=a\nt && { d=b; }\n" + _READ, ("a", "b")),
        ("d=a\nt || if u; then d=b; else d=c; fi\n" + _READ, ("a", "b", "c")),
        ("d=a\nfor n in 1 2; do\n  d=b\n  exit\ndone\n" + _READ, ("a",)),
        ("d=a\ncase $1 in\nx) d=b; exit 1 ;;\n*) d=c ;;\nesac\n" + _READ, ("c",)),
        ("f() {\n  if t; then d=b; return; fi\n  d=a\n}\nf\n" + _READ, ("a", "b")),
        ("f() {\n  d=b\n  return\n  d=a\n}\nf\n" + _READ, ("b",)),
        ("f() {\n  exit 1\n}\nd=a\nif t; then d=b; f; fi\n" + _READ, ("a",)),
        ("f() {\n  exit 1\n}\nd=a\nif t; then d=b; f | u; fi\n" + _READ, ("a", "b")),
        ("exit() {\n  u\n}\nd=a\nexit 1\n" + _READ, ("a",)),
        ("d=a\nexit 1\n" + _READ, ()),
        ("d=a # not d=b; if (this)\n" + _READ, ("a",)),
        ("d=a\ncase in in\nin) d=b ;;\n*) d=c ;;\nesac\n" + _READ, ("b", "c")),
    ],
)
def test_the_folders_at_the_read_are_named(script: str, folders: tuple[str, ...]) -> None:
    assert _folders(script) == [folders]


@pytest.mark.parametrize(
    "word", ['"$d"', '"$d/*"', "'$d'/*", '"$d"/a', '"$d"*', '${f#"$d"/}', '"${d:-.}"/*']
)
def test_a_word_without_a_folder_and_a_star_is_no_read(word: str) -> None:
    assert _folders(f"d=.\ncat {word}\n") == []


@pytest.mark.parametrize(
    "script",
    [
        "d=.\nif t; then\n" + _READ,
        "d=.\n" + _READ + "fi\n",
        "".join(f"if t; then d=a{n}; fi\n" for n in range(MAX_VALUES + 1)) + _READ,
        "f() {\nd=.\n}\nf() {\nd=.\n}\nf\n" + _READ,
    ],
    ids=["open-block", "closed-twice", "many-values", "defined-twice"],
)
def test_what_cannot_be_placed_gives_no_folder(script: str) -> None:
    assert not any(_folders(script))


def test_each_copy_holds_the_next_folder_of_every_word() -> None:
    script = "for d in . a; do\n" + _READ + "done\nd=b\nwc $d/*.md\n"
    copies = spelled_out(script, _code(script), folders_named("", ""))
    assert [copy.script for copy in copies] == [
        "for d in . a; do\ncat ./*\ndone\nd=b\nwc b/*.md\n",
        "for d in . a; do\ncat a/*\ndone\nd=b\nwc $d/*.md\n",
    ]
    assert [copy.lines for copy in copies] == ["cat ./*\nwc b/*.md", "cat a/*"]


def test_only_a_folder_that_is_new_to_the_line_is_written_out() -> None:
    before, edited = "d=tests\n" + _READ, "d=.\n" + _READ
    stood = folders_named(before, _code(before))
    assert spelled_out(edited, _code(edited), stood) == [("d=.\ncat ./*\n", "cat ./*")]
    other = "echo a\n" + before
    assert spelled_out(other, _code(other), stood) == []


@pytest.mark.perf_sweep
def test_a_long_script_is_read_in_little_time() -> None:
    block = "for d in a b c d e f g h; do\n  if t; then\n    " + _READ + "  fi\ndone\n"
    script = block * 400
    began = time.process_time()
    assert len(spelled_out(script, _code(script), folders_named("", ""))) <= MAX_VALUES
    assert time.process_time() - began < scaled_cpu_seconds(1.0)


@pytest.mark.parametrize(
    "script",
    [
        "d=.\ncase" + " " * 2000 + "\n" + _READ,
        "d=.\ncase '" + "a" * 60_000 + "' on\n" + _READ,
        "d=.\nfunction f" + " " * 20_000 + "\n" + _READ,
        "".join(f"v{at}=a\nif t; then u; fi\n" for at in range(4000)) + "d=.\n" + _READ,
        "".join(f'v{at}=a\nif t; then u; fi\ncat "$v{at}"/*\n' for at in range(1500)),
        "d=.\ncat " + '"$d"/* ' * 4000 + "\n",
    ],
    ids=["blanks", "quoted-word", "name", "values-nobody-reads", "values-read", "one-line"],
)
@pytest.mark.perf_sweep
def test_the_time_grows_with_the_length_only(script: str) -> None:
    code = _code(script)
    before = time.process_time()
    copies = spelled_out(script, code, Counter())
    assert time.process_time() - before < scaled_cpu_seconds(_SECONDS)
    # A copy holds each line once, however many folders are written into it.
    assert all(len(copy.lines) <= len(copy.script) for copy in copies)
