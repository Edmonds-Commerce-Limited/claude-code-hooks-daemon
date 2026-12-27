"""Paths typed for ``echo`` and files listed by ``ls`` are all that ``xargs`` reads (GitHub #1167)."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils.recursive_search import Read, search_reads
from tests.unit.utils.test_recursive_search_certain_roots import _roots, tree

__all__ = ["tree"]


@pytest.fixture(autouse=True)
def _folders(tree: Path) -> Iterator[None]:
    for name in ("src", "lib", "src/deep"):
        (tree / name).mkdir(exist_ok=True)
        (tree / name / "a.py").write_text("y\n")
        (tree / name / "b.txt").write_text("y\n")
    yield


@pytest.mark.parametrize(
    ("command", "read"),
    [
        ("echo src/a.py | xargs cat", {"src/a.py"}),
        ("echo src/a.py lib/a.py | xargs grep -n x", {"src/a.py", "lib/a.py"}),
        ("echo src | xargs grep -n x", {"src"}),
        ("echo src/a.py | sort -u | xargs wc -l", {"src/a.py"}),
        ("printf '%s\\n' src/a.py lib/a.py | xargs cat", {"src/a.py", "lib/a.py"}),
        ("cd src && echo a.py | xargs cat", {"src/a.py"}),
    ],
)
def test_the_typed_paths_are_what_is_read(tree: Path, command: str, read: set[str]) -> None:
    assert _roots(command, tree) == {str(tree / path) for path in read}


@pytest.mark.parametrize(
    "command",
    [
        "echo a.py* | xargs cat",
        "echo $F | xargs cat",
        "echo ~/a.py | xargs cat",
        "echo {src,.}/a.py | xargs cat",
        "echo 'src/a.py .' | xargs cat",
        "echo src/a\\ . | xargs cat",
        "echo -e src/a.py | xargs cat",
        "echo src/a.py | tr s . | xargs cat",
        "echo src/a.py | cut -c 1-3 | xargs cat",
        "echo src/a.py | tr s . | sort | xargs cat",
        "echo src/a.py $(ls) | xargs cat",
        "printf '%s/..\\n' src | xargs cat",
        "printf src/a.py | xargs cat",
    ],
)
def test_a_text_that_may_name_another_file_is_the_whole_folder(tree: Path, command: str) -> None:
    assert str(tree) in _roots(command, tree)


def _read_files(command: str, tree: Path) -> set[str]:
    """The files of the project that the reads of ``command`` cover."""

    def covers(read: Read, path: Path) -> bool:
        root = Path(read.root)
        if path != root and root not in path.parents:
            return False
        parts = [path, *path.parents]
        below = [part for part in parts if part == root or root in part.parents]
        return read.skip is None or not any(read.skip(str(p), p.is_dir()) for p in below[:1])

    found = list(search_reads(command, str(tree)))
    return {
        path.relative_to(tree).as_posix()
        for path in tree.rglob("*")
        if path.is_file() and any(covers(read, path) for read in found)
    }


@pytest.mark.parametrize(
    "command",
    [
        "ls src/*.py | xargs cat",
        "ls -1 src/*.py | xargs wc -l",
        "ls -t src/*.py | head -n 3 | xargs cat",
        "ls src/a.py | xargs cat",
        "ls -d src/*.py | xargs cat",
    ],
)
def test_the_files_ls_names_are_what_is_read(tree: Path, command: str) -> None:
    found = _read_files(command, tree)
    assert "src/a.py" in found
    assert not {"src/b.txt", "lib/a.py", "lib/b.txt"} & found


@pytest.mark.parametrize(
    "command",
    [
        "ls | xargs cat",
        "ls src | xargs cat",
        "ls src/* | xargs cat",
        "ls -l src/*.py | xargs cat",
        "ls -R src/*.py | xargs cat",
        "ls --unknown src/*.py | xargs cat",
        "ls src/{a,b}.* | xargs cat",
        "ls $D/*.py | xargs cat",
        "ls ~/*.py | xargs cat",
        "ls ../*.py | xargs cat",
        "ls src/*.nothing | xargs cat",
    ],
)
def test_a_listing_that_may_name_another_file_is_the_whole_folder(tree: Path, command: str) -> None:
    assert {"src/b.txt", "lib/a.py"} <= _read_files(command, tree)


def test_a_file_name_with_a_blank_is_the_whole_folder(tree: Path) -> None:
    """``xargs`` cuts the name at the blank, and either half may be another file."""
    (tree / "src" / "x lib.py").write_text("y\n")
    assert "lib/b.txt" in _read_files("ls src/*.py | xargs cat", tree)
