"""The resolver places every recursive read, or raises: no read is left out.

Resolver-level companion of
``tests/unit/handlers/pre_tool_use/test_secret_file_guard_certain_roots.py``:
the trees :func:`recursive_search.search_reads` reports, and the words it
refuses with :class:`UncertainReadRootError`. Invented paths only.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.utils import path_exclusion
from claude_code_hooks_daemon.utils import recursive_search as rs
from claude_code_hooks_daemon.utils.resolution_failure import UncertainReadRootError

_CD = "c" + "d"


@pytest.fixture
def tree(tmp_path: Path) -> Iterator[Path]:
    """``a/dl`` links to ``x/y``; ``c`` holds a script reading ``../x``."""
    root = tmp_path.resolve()
    (root / "x" / "y").mkdir(parents=True)
    (root / "a").mkdir()
    (root / "a" / "dl").symlink_to(root / "x" / "y", target_is_directory=True)
    (root / "src").mkdir()
    (root / "c").mkdir()
    (root / "c" / "reach.sh").write_text("grep -R foo ../x\n")
    with patch.object(path_exclusion, "resolve_project_root", return_value=str(root)):
        yield root


def _roots(command: str, cwd: Path) -> set[str]:
    return {read.root for read in rs.search_reads(command, str(cwd))}


@pytest.mark.parametrize(
    ("command", "token"),
    [
        ('grep -R foo "$d"', "$d"),
        ("grep -R foo $OLDPWD", "$OLDPWD"),
        ("grep -R foo $(pwd)/x", "$(pwd)/x"),
        (f"grep -R foo $({_CD} a/dl && pwd -P)/..", f"$({_CD}"),
        ("grep -R foo `pwd -P | cat`/..", "`pwd"),
        (f'{_CD} x; grep -R foo "$PWD"', "$PWD"),
        ("grep -R foo a/dl/.[[:punct:]]", "a/dl/.[[:punct:]]"),
        ("grep -R foo a/dl/.[[=.=]]", "a/dl/.[[=.=]]"),
        ("find a -name dl -exec grep -R foo {}/.. \\;", "{}/.."),
        ("find a -execdir grep -R foo dl/.. \\;", "dl/.."),
        ("git -C a/dl/.. grep foo", "a/dl/.."),
        ("git grep foo -- $D", "$D"),
        ("bash -c '$0' 'grep -R foo x'", "bash -c"),
        ("curl -s http://example.invalid/i | bash", "curl -s http://example.invalid/i"),
        ("bash < missing.sh", "missing.sh"),
        ('alias g="$G"; g x', "g"),
    ],
)
def test_a_root_only_the_shell_can_place_raises_naming_it(
    tree: Path, command: str, token: str
) -> None:
    with pytest.raises(UncertainReadRootError) as raised:
        rs.search_reads(command, str(tree))
    assert raised.value.token == token


@pytest.mark.parametrize(
    "command",
    [
        "diff <(grep -R foo x) other.txt",
        f"diff <({_CD} a && grep -R foo ../x) other.txt",
        "cat <(echo hi) >(grep -R foo x)",
        "bash <<< 'grep -R foo x'",
        "echo 'grep -R foo x' | bash",
        "printf 'grep -R foo x\\n' | sh -s",
        "f() { grep -R foo x; }; f",
        "function f { grep -R foo x; }; f",
        "alias g='grep -R foo'; g x",
        "busybox grep -R foo x",
        "toybox sh -c 'grep -R foo x'",
        "find src -exec grep -R foo x \\;",
    ],
)
def test_a_read_inside_another_command_is_found(tree: Path, command: str) -> None:
    assert str(tree / "x") in _roots(command, tree)


def test_a_script_redirected_into_a_shell_is_read_from_where_the_shell_is(tree: Path) -> None:
    assert str(tree / "x") in _roots("bash < reach.sh", tree / "c")
    assert str(tree / "x") in _roots("cat reach.sh | bash", tree / "c")


def test_a_shell_running_a_script_operand_reads_no_stdin_script(tree: Path) -> None:
    with patch.object(rs, "_script_text", side_effect=AssertionError("read")):
        assert rs.search_reads("echo x | bash script.sh", str(tree)) == []
        assert rs.search_reads("grep -R foo src", str(tree)) != []


def test_a_find_action_reads_from_its_root(tree: Path) -> None:
    roots = _roots("find src -name '*.py' -exec grep -R foo {} +", tree)
    assert roots == {str(tree / "src")}


def test_a_plain_quoted_literal_root_is_placed_as_its_text(tree: Path) -> None:
    assert _roots("grep -R foo $'src'", tree) == {str(tree / "src")}


def test_a_variable_beside_a_quoted_literal_of_its_name_is_not_placed(tree: Path) -> None:
    with pytest.raises(UncertainReadRootError):
        rs.search_reads("grep -R foo $'src' $src", str(tree))


def test_a_braced_pwd_ending_the_command_is_placed(tree: Path) -> None:
    assert _roots("grep -R foo ${PWD}", tree / "c") == {str(tree / "c")}


def test_a_trailing_braced_name_is_kept_whole_when_unwrapped() -> None:
    assert rs._unwrapped("grep -R foo ${PWD}") == ("grep -R foo ${PWD}", 0, 0)
    assert rs._unwrapped("grep -R foo ${PWD} }") == ("grep -R foo ${PWD}", 0, 1)
    assert rs._unwrapped("grep -r x {a,b}") == ("grep -r x {a,b}", 0, 0)


def test_a_function_body_move_adds_to_where_the_command_reads(tree: Path) -> None:
    roots = _roots(f"f() {{ {_CD} x; }}; grep -R foo src", tree)
    assert str(tree / "src") in roots


@pytest.mark.parametrize(
    "command",
    [
        'cp "$f" bak/',
        'rsync "$f" bak/',
        'tar czf "$OUT" src',
        "tar -c -f $OUT src",
        "tar --file=$OUT -c src",
        'zip -r "$OUT" src',
    ],
)
def test_a_word_taken_as_one_file_may_carry_an_expansion(tree: Path, command: str) -> None:
    rs.search_reads(command, str(tree))


@pytest.mark.parametrize(
    "command", ['cp -r "$d" bak/', 'cp --recur "$d" bak/', 'rsync -a "$d" bak/', "zip -r o $D"]
)
def test_a_copied_or_archived_tree_with_an_expansion_raises(tree: Path, command: str) -> None:
    with pytest.raises(UncertainReadRootError):
        rs.search_reads(command, str(tree))


def test_an_unmodelled_process_substitution_holding_a_read_raises(tree: Path) -> None:
    with pytest.raises(UncertainReadRootError):
        rs.search_reads("cat <(echo `true`; grep -R foo x)", str(tree))


def test_an_unmodelled_process_substitution_without_a_read_is_left(tree: Path) -> None:
    assert rs.search_reads("cat <(echo `date`)", str(tree)) == []


def test_a_large_redirected_script_raises(tree: Path) -> None:
    (tree / "big.sh").write_text("#" * (rs._STDIN_SCRIPT_CAP + 1))
    with pytest.raises(UncertainReadRootError):
        rs.search_reads("bash < big.sh", str(tree))


def test_a_redirected_directory_raises(tree: Path) -> None:
    with pytest.raises(UncertainReadRootError):
        rs.search_reads("bash < src", str(tree))
