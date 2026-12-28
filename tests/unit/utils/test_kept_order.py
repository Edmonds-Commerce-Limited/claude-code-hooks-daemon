"""Whether each line that may read keeps what ran in front of it (GitHub #1227)."""

from collections import Counter
from time import process_time

import pytest

from claude_code_hooks_daemon.utils.kept_order import checks_moved_in_front
from claude_code_hooks_daemon.utils.printing_functions import Line
from tests.load_scaling import scaled_cpu_seconds


def _lines(text: str) -> list[Line]:
    return [(line.strip(), line.strip()) for line in text.split("\n") if line.strip()]


def _moved(before: str, edited: str) -> list[str] | None:
    old, new = _lines(before), _lines(edited)
    found = checks_moved_in_front(old, new)
    return None if found is None else sorted(text for text, _ in found.elements())


_CHECK = "[[ -n $n ]] || return 1\n"
_LONG_LINE = 20_000
_LONG_LINE_SECONDS = 2.0


@pytest.mark.parametrize(
    ("before", "edited", "moved"),
    [
        ("a\nb\n", "b\na\n", []),
        ("a\ncd x\n", "a\n", []),
        ("a\nn=1\nm=2\n", "a\nm=2\nn=1\n", []),
        ("n=1\nm=2\na\n", "m=2\nn=1\na\n", []),
        ("n=1\nm=$k/b\nl='x y'\na\n", "l='x y'\nm=$k/b\nn=1\na\n", []),
        ("n=1\necho b\nm=2\na\n", "m=2\necho b\nn=1\na\n", []),
        ("IFS=,\nn=1\na\n", "n=1\nIFS=,\na\n", []),
        ("n=${k}\nm=2\na\n", "m=2\nn=${k}\na\n", []),
        ("local -r k\nn=1\nm=2\na\n", "local -r k\nm=2\nn=1\na\n", []),
        ("f() {\nn=1\nm=2\na\n}\nf\n", "f() {\nm=2\nn=1\na\n}\nf\n", []),
        ("n=1\nb\nm=2\na $n $m\n", "m=2\nb\nn=1\na $n $m\n", []),
        ("n=1\nm=$(b)\na $n $m\n", "m=$(b)\nn=1\na $n $m\n", []),
        ("n=1\nm=2 b\na $n $m\n", "m=2 b\nn=1\na $n $m\n", []),
        ("n=1\nm=2;\na $n $m\n", "m=2;\nn=1\na $n $m\n", []),
        ("n=1\nm=2 &\na $n $m\n", "m=2 &\nn=1\na $n $m\n", []),
        ("n=1\necho b > k\nm=2\na $n $m\n", "m=2\necho b > k\nn=1\na $n $m\n", []),
        ("source k\nn=1\nm=2\na\n", "source k\nm=2\nn=1\na\n", []),
        ("source k\nn=1\necho b\nm=$l\na\n", "source k\nm=$l\necho b\nn=1\na\n", []),
        ("[[ $k =~ b ]]\na $BASH_REMATCH\n", "[[ $l =~ c ]]\n[[ $k =~ b ]]\na $BASH_REMATCH\n", []),
        (
            "[[ $k =~ b ]]\na $BASH_REMATCH\nb\n",
            "[[ $k =~ b ]]\na $BASH_REMATCH\n[[ $l =~ c ]]\nb\n",
            [],
        ),
        ("n=1\na\n", "a\n", []),
        ("n=1\na\nb $n\n", "a\nn=1\nb $n\n", []),
        ("if [ $n ]; then echo b; fi\na\n", "a\n", []),
        ("if [ $n ]; then\nif [ $m ]; then\necho b\nfi\nfi\na\n", "a\n", []),
        (f"a\n{_CHECK}", f"{_CHECK}a\n", [_CHECK.strip()]),
        ("a\n", f"{_CHECK}a\n", [_CHECK.strip()]),
        ("f() {\na\n}\ncd x\nf\n", "cd x\nf() {\na\n}\nf\n", []),
        ("f() {\na\n}\nf() {\nb\n}\n", "f() {\na\n}\nf() {\nb\n}\n\n", []),
        ("cd x\na\n", "cd x\nif t; then\nreturn 1\nfi\na\n", ["fi", "if t; then", "return 1"]),
        ("while t; do\na\nb\ndone\n", "while t; do\nb\na\ndone\n", []),
        ("# cd x\na\n", "a\n# cd x\n", []),
        ("cat a |\ngrep b\nc\n", "c\ncat a |\ngrep b\n", []),
        ("case $n in\nx) a ;;\nesac\nb\nc\n", "case $n in\nx) a ;;\nesac\nc\nb\n", []),
    ],
)
def test_what_stands_in_front_of_a_read_now_is_named(
    before: str, edited: str, moved: list[str]
) -> None:
    assert _moved(before, edited) == moved


@pytest.mark.parametrize(
    ("before", "edited"),
    [
        ("cd x\na\n", "a\ncd x\n"),
        ("cd x\na\n", "a\n"),
        ("n=1\na $n\n", "a $n\nn=1\n"),
        ("read -r n\na\n", "a\nread -r n\n"),
        ("n=1\nm=2\na $n\n", "m=2\na $n\n"),
        ("n=1\nn=2\na $n\n", "n=2\nn=1\na $n\n"),
        ("[[ $k =~ b ]]\na $BASH_REMATCH\n", "[[ $k =~ b ]]\n[[ $l =~ c ]]\na $BASH_REMATCH\n"),
        ("[[ $k =~ b ]]\na $BASH_REMATCH\n", "a $BASH_REMATCH\n[[ $k =~ b ]]\n"),
        ("source k\nn=1\nn=2\na\n", "source k\nn=2\nn=1\na\n"),
        ("source k\nn=1\nm=$n\na\n", "source k\nm=$n\nn=1\na\n"),
        ("source k\nn=1\na\n", "source k\na\nn=1\n"),
        ("n=1\nm=$n\na $n $m\n", "m=$n\nn=1\na $n $m\n"),
        ('n=1\nm="${n}/b"\na $n $m\n', 'm="${n}/b"\nn=1\na $n $m\n'),
        ("source k\nn=1\nb\nm=2\na\n", "source k\nm=2\nb\nn=1\na\n"),
        ("n=1\ncd $n\nm=2\na $n $m\n", "m=2\ncd $n\nn=1\na $n $m\n"),
        ("source k\nn=1\nm=$(b)\na\n", "source k\nm=$(b)\nn=1\na\n"),
        ("source k\nn=1\nm+=2\na\n", "source k\nm+=2\nn=1\na\n"),
        ("source k\nn=1\nm=2 b\na\n", "source k\nm=2 b\nn=1\na\n"),
        ("HOME=k\nn=~/b\na\n", "n=~/b\nHOME=k\na\n"),
        ("n=${k:=b}\nm=$k\na\n", "m=$k\nn=${k:=b}\na\n"),
        ("k=b\nn=${!m}\na\n", "n=${!m}\nk=b\na\n"),
        ("declare -n n=m\nn=1\nm=2\na $n $m\n", "declare -n n=m\nm=2\nn=1\na $n $m\n"),
        ("declare -g -i n\nn=m\nm=2\na $n $m\n", "declare -g -i n\nm=2\nn=m\na $n $m\n"),
        ("source k\nn=1\nm=2;\na\n", "source k\nm=2;\nn=1\na\n"),
        ("source k\nn=1\nm=2 &\na\n", "source k\nm=2 &\nn=1\na\n"),
        ("n=1\nm=2\\\n3\na $n $m\n", "m=2\\\nn=1\n3\na $n $m\n"),
        ("echo b \\\nn=1\nm=2\na $n $m\n", "echo b \\\nm=2\nn=1\na $n $m\n"),
        ("n=1\necho $n | b\nm=2\na $n $m\n", "m=2\necho $n | b\nn=1\na $n $m\n"),
        ("source k\nn=1\necho b > k\nm=2\na\n", "source k\nm=2\necho b > k\nn=1\na\n"),
        ("n=1\nif t; then\nm=2\nfi\na $n $m\n", "m=2\nif t; then\nn=1\nfi\na $n $m\n"),
        ("n=1\n(\nm=2\n)\na $n $m\n", "m=2\n(\nn=1\n)\na $n $m\n"),
        ("n=1\nsource b\nm=2\na $n $m\n", "m=2\nsource b\nn=1\na $n $m\n"),
        ("n=1\n. ./b\nm=2\na $n $m\n", "m=2\n. ./b\nn=1\na $n $m\n"),
        ('n=1\neval "$b"\nm=2\na $n $m\n', 'm=2\neval "$b"\nn=1\na $n $m\n'),
        ("if [ $n ]; then\ncd x\nfi\na\n", "a\nif [ $n ]; then\ncd x\nfi\n"),
        ("if [ $n ]; then\nb\nfi\na\n", "a\nif [ $n ]; then\nb\nfi\n"),
        ("n=1\neval $k\na\n", "eval $k\nn=1\na\n"),
        ("trap b DEBUG\nn=1\nm=2\na\n", "trap b DEBUG\nm=2\nn=1\na\n"),
        (f"{_CHECK}a\n", f"a\n{_CHECK}"),
        ("if t; then\na\nfi\nb\n", "if t; then\nfi\na\nb\n"),
        ("if t; then\na\nelse\nb\nfi\n", "if t; then\nb\nelse\na\nfi\n"),
        ("f() {\ncd x\n}\nf\na\n", "f() {\ncd x\n}\na\nf\n"),
        ("f() {\ncd x\ncd y\n}\nf\na\n", "f() {\ncd y\ncd x\n}\nf\na\n"),
        ("f() {\ncd x\n}\ng() {\nf\n}\ng\na\n", "f() {\ncd x\n}\ng() {\nf\n}\na\ng\n"),
        ("f() {\na\n}\nf\n", "f\nf() {\na\n}\n"),
        ("f() {\na\n}\nf() {\nb\n}\n", "f() {\nb\n}\nf() {\na\n}\n"),
        ("trap a EXIT\ncd x\ncd y\n", "trap a EXIT\ncd y\ncd x\n"),
        (f"f() {{\na\ncd x\n{_CHECK}}}\nf\nb\n", f"f() {{\n{_CHECK}a\ncd x\n}}\nf\nb\n"),
        ("case $n in\nx) a ;;\ny) b ;;\nesac\n", "case $n in\ny) b ;;\nx) a ;;\nesac\n"),
        ("cd x |\na\nb\n", "b\ncd x |\na\n"),
        ("if t; then\na\nelse\nn=1\nfi\n", "if t; then\nelse\nn=1\na\nfi\n"),
    ],
)
def test_a_read_that_lost_its_place_is_not_vouched_for(before: str, edited: str) -> None:
    assert _moved(before, edited) is None


def _with_text(opens: str, *inside: str) -> list[Line]:
    return [(opens, opens), *((line, "") for line in inside), ("EOF", "")]


@pytest.mark.parametrize(
    "opens", ["bash <<EOF", "sudo sh -s <<EOF", "ssh n <<EOF", ". /dev/stdin <<EOF"]
)
def test_the_lines_of_a_text_that_is_run_keep_their_order(opens: str) -> None:
    before, edited = _with_text(opens, "cd x", "a"), _with_text(opens, "a", "cd x")
    assert checks_moved_in_front(before, edited) is None


def test_the_lines_of_a_text_that_is_only_printed_may_change_places() -> None:
    before, edited = _with_text("cat <<EOF", "b", "a"), _with_text("cat <<EOF", "a", "b")
    assert checks_moved_in_front(before, edited) == Counter()


@pytest.mark.perf_sweep
@pytest.mark.parametrize(
    "part", ["${", "a[", "declare ", "declare -", "x=$", '"${n}', "set ", '$_"']
)
def test_a_long_line_is_read_in_time(part: str) -> None:
    line = part * _LONG_LINE
    before, edited = _lines(f"n=1\na\n{line}\n"), _lines(f"a\nn=1\n{line}\n")
    begun = process_time()
    checks_moved_in_front(before, edited)
    assert process_time() - begun < scaled_cpu_seconds(_LONG_LINE_SECONDS)


def _time_for_sets(times: int) -> float:
    """What one line with that many times the same word takes."""
    before, edited = _lines(f"n=1\na\n{'set ' * times}\n"), _lines(f"a\nn=1\n{'set ' * times}\n")
    taken = []
    for _ in range(3):
        begun = process_time()
        checks_moved_in_front(before, edited)
        taken.append(process_time() - begun)
    return min(taken)


@pytest.mark.perf_sweep
def test_the_time_grows_with_a_line_and_not_with_its_square() -> None:
    assert _time_for_sets(8_000) < 9 * _time_for_sets(2_000)


@pytest.mark.parametrize(
    "line",
    [
        *('cd "$_"', "cd $?", 'cd "${_}"', 'n="${?}"', "if [[ $? -ne 0 ]]; then", "b $_"),
        *("echo $? *", "echo $? b?", "echo $?*", "echo $??", "b file$?"),
        *("echo $? | b", "echo <(b $?)", "echo `b $?`", "echo $[n = $?]"),
        *("else echo $? | b", 'echo "$_"\nb "$_"', "[[ $? -eq 0 ]]\nn=$?"),
        *("b '$k' \"$_\"", "b \\\\$_"),
    ],
)
def test_a_line_keeps_the_result_it_uses(line: str) -> None:
    end = "\nfi" if line.startswith("if ") else ""
    before, edited = f"a\n{line}{end}\n", f"a\necho c\n{line}{end}\n"
    assert _moved(before, edited) is None
    assert _moved(before, f"echo c\na\n{line}{end}\n") == []


@pytest.mark.parametrize(
    "line",
    [
        *(
            'echo "$?"',
            "echo $?",
            "echo ${?}",
            "echo n=$? >&2",
            "echo $(($? + 1))",
            "b '$_'",
            "b \\$?",
            'b "\\$?"',
            "b $_x",
            "b; cd $?",
            "b && n=$?",
        ),
        *('b "${_x}"', "# $?", "! echo $? >&2", 'echo "$_"\nb', "echo $?; b $_"),
    ],
)
def test_a_line_that_uses_none_may_get_another_in_front(line: str) -> None:
    assert _moved(f"a\n{line}\n", f"a\necho c\n{line}\n") == []


@pytest.mark.parametrize(
    "line", ["n=$?", "local n=$?", "[[ $? -eq 0 ]] || b", "return $?", "case $? in\n0) b ;;\nesac"]
)
def test_a_status_is_taken_from_the_command_that_stands_there_instead(line: str) -> None:
    assert _moved(f"echo c\n{line}\n", f"echo d\n{line}\n") == []
    assert _moved(f"echo c\n{line}\n", f"echo c\necho d\n{line}\n") is None


@pytest.mark.parametrize("line", ["n=$_", "cd $?", "b $?", "n=$(b $?)", "[[ $_ == 0 ]] || b"])
def test_any_other_result_is_not(line: str) -> None:
    assert _moved(f"echo c\n{line}\n", f"echo d\n{line}\n") is None


def test_the_last_status_of_a_script_is_free() -> None:
    assert _moved("a\nexit $?\n", "a\necho c\nexit $?\n") == []


def _time_for_pairs(pairs: int) -> float:
    """What a script of values and reads takes, with a block put in front of them."""
    script = "".join(f"cd d{at}\na{at}\n" for at in range(pairs))
    before, edited = _lines(script), _lines(f"if t; then\nb\nfi\n{script}")
    taken = []
    for _ in range(3):
        begun = process_time()
        assert checks_moved_in_front(before, edited) is not None
        taken.append(process_time() - begun)
    return min(taken)


@pytest.mark.perf_sweep
def test_the_time_grows_with_the_script_and_not_with_its_square() -> None:
    assert _time_for_pairs(2_000) < 9 * _time_for_pairs(500)


def test_a_line_put_in_front_of_a_read_in_a_loop_is_named() -> None:
    before, edited = "while t; do\na\ncd x\ndone\n", "while t; do\ncd x\na\ndone\n"
    assert _moved(before, edited) == ["cd x"]
