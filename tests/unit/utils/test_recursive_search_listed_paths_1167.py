"""The files a `grep -l` lists for `xargs` lie under the roots it searched (GitHub #1167)."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.unit.utils.test_recursive_search_certain_roots import _roots, tree

__all__ = ["tree"]


@pytest.fixture(autouse=True)
def _folders(tree: Path) -> Iterator[None]:
    for name in ("src", "lib"):
        (tree / name).mkdir(exist_ok=True)
        (tree / name / "a.py").write_text("y\n")
    yield


@pytest.mark.parametrize(
    "command",
    [
        "grep -rl y src | xargs cat",
        "grep -rl y src | xargs grep -n x",
        "grep -rl --include='*.py' y src | xargs wc",
        "grep -rlZ y src | xargs -0 cat",
        "grep -r --files-with-matches y src | xargs cat",
        "grep -rL y src | xargs cat",
        "grep -rl y src | sort -u | xargs cat",
        "grep -rle y src | xargs cat",
        "rg -l y src | xargs cat",
        "git grep -l y -- src | xargs cat",
        "git ls-files src | xargs cat",
        "git ls-files -z -- src | xargs -0 cat",
        "git ls-files -o --exclude-standard src | xargs cat",
    ],
)
def test_the_searched_folder_is_what_is_read(tree: Path, command: str) -> None:
    assert _roots(command, tree) == {str(tree / "src")}


def test_every_folder_searched_is_read(tree: Path) -> None:
    found = _roots("grep -rl y src lib | xargs cat", tree)
    assert found == {str(tree / "src"), str(tree / "lib")}


@pytest.mark.parametrize(
    "command",
    [
        "grep -rl y . | xargs cat",
        "grep -rl y | xargs cat",
        "grep -r y src | xargs cat",
        "grep -rh y src | xargs cat",
        "grep -re l src | xargs cat",
        "grep -rel src | xargs cat",
        "grep -rlh --unknown-option y src | xargs cat",
        "git grep -l y -- '*.py' | xargs cat",
        "git grep -l y -- ':/src' | xargs cat",
        "git -C lib grep -l y -- src | xargs cat",
        "rg -L y src | xargs cat",
        "echo a | xargs cat",
        "ls src | xargs cat",
        "git ls-files | xargs cat",
        "git ls-files . | xargs cat",
        "git ls-files -z | xargs -0 cat",
        "git ls-files '*.py' | xargs cat",
        "git ls-files ':/src' | xargs cat",
        "git ls-files --unknown-option src | xargs cat",
        "git ls-files -s src | xargs cat",
        "git -C lib ls-files src | xargs cat",
    ],
)
def test_a_list_that_cannot_be_placed_is_the_whole_folder(tree: Path, command: str) -> None:
    assert str(tree) in _roots(command, tree)
