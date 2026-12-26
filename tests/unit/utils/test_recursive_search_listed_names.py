"""Files ``find -name`` lists for a reader are judged by those names."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.unit.utils.test_recursive_search import PROTECTED_GLOB, PROTECTED_NAME, _reach, tree

__all__ = ["tree"]


@pytest.fixture(autouse=True)
def _folders(tree: Path) -> Iterator[None]:
    (tree / "plain.py").write_text("x\n")
    yield


@pytest.mark.parametrize(
    "command",
    [
        "find . -name '*.py' | xargs wc -l",
        "find . -type f -name '*.py' -print0 | xargs -0 grep -n x",
        "find . -name '*.py' | xargs -r -n 1 cat",
        "find . -name '*.py' | sort | head -5 | xargs cat",
        "find . \\( -name '*.py' -o -name '*.md' \\) | xargs cat",
        "find . -name '*.py' -exec wc -l {} +",
        "find . -name '*.py' -exec grep -n x {} \\;",
        "find -name '*.py' | xargs cat",
        "(find . \\( -name '*.py' \\) | xargs cat)",
        "find . -name '*.txt' -exec grep x {} +",
        "n=$(find . -name '*.py' | xargs cat)",
        "echo $(find . -name '*.py' -exec cat {} +)",
        "(find clean; find clean) | xargs cat",
    ],
)
def test_no_protected_file_is_among_the_listed(tree: Path, command: str) -> None:
    assert _reach(command, tree) is None


@pytest.mark.parametrize(
    "command",
    [
        "find . -name '*.p483vault' | xargs cat",
        "find . -name '*' | xargs cat",
        "find . -name 's*' | xargs grep -r x",
        "find sub -name 's*' | xargs grep -r x",
        "find sub -name '*b' -exec grep -r x {} +",
        "find . -name '*.py' -o -type f | xargs cat",
        "find . -not -name '*.py' | xargs cat",
        "find . -name '*.py' | xargs -n1 dirname | xargs grep -r x",
        "find . -name '*.py' | awk '{print $1 x}' | xargs cat",
        "find . -name '*.py' | sort other | xargs cat",
        "find . -name '*.py' | xargs -I{} cat {}.p483vault",
        "find . -name '*.py' | xargs -I{} sh -c 'cat *'",
        "find . -name '*.py' | xargs python3 run.py",
        "find . -name '*.py' -exec sh -c 'cat *' {} +",
        "find . -name '*.py' -exec cat {}.p483vault +",
        "find . -name '*.py' | xargs grep -r x .",
        "{ find . -type f; find . -name '*.py'; } | xargs cat",
        "(find . -type f; find . -name '*.py') | xargs cat",
        "(find . -type f; find . -name '*.py') | sort | xargs cat",
        "for a in 1 2; do find . -type f; find . -name '*.py'; done | xargs cat",
        "if true; then find . -type f; find . -name '*.py'; fi | xargs cat",
        "(find sub; find clean) | xargs cat",
        "{ find sub; find clean; } | sort | xargs cat",
        "find . -name '*.py' | xargs cat < list.txt",
        "find . -name '*.py' | xargs -a list.txt cat",
        "find . -name '*.py' | sort < list.txt | xargs cat",
        "find . -name '*.py' $MORE | xargs cat",
        "find . -name '*.py' | cat - list.txt | xargs cat",
    ],
)
def test_a_list_that_may_lead_to_a_protected_file_is_judged_whole(tree: Path, command: str) -> None:
    assert _reach(command, tree) == PROTECTED_GLOB


@pytest.mark.parametrize(
    "command",
    [
        "find . -name '*.py' | xargs cat",
        "find . -name '*.py' -exec cat {} +",
        "grep -R --include='*.py' x .",
    ],
)
def test_a_listed_link_to_a_protected_file_is_still_reported(tree: Path, command: str) -> None:
    (tree / "led.py").symlink_to(tree / "sub" / PROTECTED_NAME)
    assert _reach(command, tree) == PROTECTED_GLOB
