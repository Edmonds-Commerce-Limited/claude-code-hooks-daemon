"""What ``xargs`` reads when its list is not, or not only, what the pipe hands on (GitHub #1167)."""

from pathlib import Path

import pytest

from tests.unit.utils.test_recursive_search_certain_roots import _roots, tree

__all__ = ["tree"]

_PRODUCERS = ["echo src/a.py", "ls src/a.py", "find src -name a.py", "find src", "git ls-files src"]


@pytest.mark.parametrize("producer", _PRODUCERS)
@pytest.mark.parametrize(
    "consumer",
    [
        "xargs -a list.txt cat",
        "xargs -alist.txt cat",
        "xargs --arg-file list.txt cat",
        "xargs --arg-file=list.txt cat",
        "xargs -0a list.txt cat",
        "xargs cat < list.txt",
        "xargs cat <list.txt",
        "xargs cat 0<list.txt",
    ],
)
def test_another_list_may_name_any_file(tree: Path, producer: str, consumer: str) -> None:
    (tree / "src").mkdir(exist_ok=True)
    (tree / "src" / "a.py").write_text("y\n")
    assert str(tree) in _roots(f"{producer} | {consumer}", tree)


@pytest.mark.parametrize("producer", ["echo src/a.py", "ls src/a.py"])
@pytest.mark.parametrize(
    "consumer",
    [
        "xargs -I{} cat lib/{}",
        "xargs -I{} cat {}/../../b.py",
        "xargs -I{} sh -c 'cat {}*'",
        "xargs sh -c 'cat $0*'",
        "xargs ./read.sh",
    ],
)
def test_a_typed_path_that_may_be_changed_is_the_whole_folder(
    tree: Path, producer: str, consumer: str
) -> None:
    (tree / "src").mkdir(exist_ok=True)
    (tree / "src" / "a.py").write_text("y\n")
    assert str(tree) in _roots(f"{producer} | {consumer}", tree)


@pytest.mark.parametrize("consumer", ["xargs -r cat", "xargs -I{} cp {} out/{}", "xargs -0 cat"])
def test_the_list_of_a_pipe_stays_below_its_folder(tree: Path, consumer: str) -> None:
    (tree / "src").mkdir(exist_ok=True)
    assert _roots(f"find src | {consumer}", tree) == {str(tree / "src")}


@pytest.mark.parametrize("producer", _PRODUCERS)
@pytest.mark.parametrize(
    "consumer",
    [
        "<list.txt xargs cat",
        "< list.txt xargs cat",
        "0<list.txt xargs cat",
        "2>err <list.txt xargs cat",
        "X=1 <list.txt xargs cat",
        "env <list.txt xargs cat",
        "<<<b.py xargs cat",
        "<&3 xargs cat",
        "<list.txt sort | xargs cat",
        "sort <list.txt | xargs cat",
        "{ xargs cat; } <list.txt",
        "{ sort | xargs cat; } 2>err < list.txt",
        "(xargs cat) <list.txt",
        "if true; then xargs cat; fi <list.txt",
        "while true; do xargs cat; done <list.txt",
        "X=$'\\'' Y=' ' <list.txt xargs cat 'src/a.py'",
        "X=$'a\\\\' <list.txt xargs cat 'src/a.py'",
        "X=$$'\\' <list.txt xargs cat 'src/a.py'",
    ],
)
def test_an_input_named_anywhere_takes_the_place_of_the_pipe(
    tree: Path, producer: str, consumer: str
) -> None:
    (tree / "src").mkdir(exist_ok=True)
    (tree / "src" / "a.py").write_text("y\n")
    assert str(tree) in _roots(f"{producer} | {consumer}", tree)


@pytest.mark.parametrize(
    "consumer",
    [
        "xargs grep '<div'",
        'xargs grep "a < b"',
        "xargs grep a\\<b",
        "xargs grep x 3<other",
        "{ xargs cat; } >out",
        "{ xargs cat; }; wc -l < list.txt",
        "xargs cat; while read x; do echo $x; done < list.txt",
    ],
)
def test_a_text_or_another_command_with_such_a_sign_changes_nothing(
    tree: Path, consumer: str
) -> None:
    (tree / "src").mkdir(exist_ok=True)
    assert _roots(f"find src | {consumer}", tree) == {str(tree / "src")}


@pytest.mark.parametrize(
    "consumer", ["xargs -I{} cat {}", "xargs -I {} cat {}", "xargs -r -I% wc -l %"]
)
def test_a_typed_path_put_in_as_it_is_is_that_path(tree: Path, consumer: str) -> None:
    (tree / "src").mkdir(exist_ok=True)
    (tree / "src" / "a.py").write_text("y\n")
    assert _roots(f"echo src/a.py | {consumer}", tree) == {str(tree / "src" / "a.py")}
