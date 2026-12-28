"""Which quoted texts of a script are only handed to a function of it (GitHub #1229)."""

import time
from fnmatch import fnmatchcase

import pytest

from claude_code_hooks_daemon.utils.handed_texts import MAX_WORDS, handed_texts_blanked
from claude_code_hooks_daemon.utils.shell_segmentation import mask_quoted
from tests.load_scaling import scaled_cpu_seconds

_CHECK = 'check() {\n  grep -q "$1" out.txt\n}\n'


def _blanked(
    script: str, *, files: tuple[str, ...] = ("k.zz",), functions: tuple[str, ...] = ("check",)
) -> str:
    def fits(pattern: str) -> bool:
        return any(fnmatchcase(name, pattern) for name in files)

    code = mask_quoted(script, keep_double=False)

    def is_protected(name: str) -> bool:
        return name.endswith(".zz")

    return handed_texts_blanked(script, code, functions, fits, is_protected)


@pytest.mark.parametrize(
    ("call", "after"),
    [
        ("check 'a.*b'\n", "check '    '\n"),
        ('check "a.*b"\n', 'check "    "\n'),
        ("check x 'a.*b' 'c?'\n", "check x '    ' '  '\n"),
        ('check "$n" "${m}" \'a.*b\'\n', 'check "$n" "${m}" \'    \'\n'),
        ("check x \\\n  'a.*b'\n", "check x \\\n  '    '\n"),
        ("if check 'a.*b'; then\n  echo a\nfi\n", "if check '    '; then\n  echo a\nfi\n"),
        ("true && check 'a.*b'\n", "true && check '    '\n"),
        ("check 'say a.*b now'\n", "check 'say      now'\n"),
        ("check 'a\\.*b'\n", "check '     '\n"),
        ("set -euo pipefail\ncheck 'a.*b'\n", "set -euo pipefail\ncheck '    '\n"),
        ("set -u\ncheck 'a.*b'\n", "set -u\ncheck '    '\n"),
        (
            "while IFS= read -r n; do\ncheck 'a.*b'\ndone\n",
            "while IFS= read -r n; do\ncheck '    '\ndone\n",
        ),
        ("IFS=',' read -r n\ncheck 'a.*b'\n", "IFS=',' read -r n\ncheck '    '\n"),
        ("(cd x && ls)\ncheck 'a.*b'\n", "(cd x && ls)\ncheck '    '\n"),
        (
            'r="$(cd "$(dirname "$0")/.." && pwd)"\ncheck \'a.*b\'\n',
            'r="$(cd "$(dirname "$0")/.." && pwd)"\ncheck \'    \'\n',
        ),
    ],
)
def test_a_text_that_no_file_fits_is_taken_out(call: str, after: str) -> None:
    assert _blanked(_CHECK + call) == _CHECK + after


@pytest.mark.parametrize(
    "call",
    [
        "check a.*b\n",
        "check '(cat *)'\n",
        "IFS=', '\ncheck 'a.*b'\n",
        "IFS=', ' check 'a.*b'\n",
        "IFS=',' n=read\ncheck 'a.*b'\n",
        "check x/'a.*b'\n",
        "check 'a.*b'c\n",
        "check 'a/.*b'\n",
        "check '~a.*b'\n",
        'check "$n.*b"\n',
        'check "`n`.*b"\n',
        "check name\n",
        "other 'a.*b'\n",
        "cat 'a.*b' check\n",
        "echo check 'a.*b'\n",
        "check x < 'a.*b'\n",
        "check() { cat 'a.*b'; }\n",
        "cd x\ncheck 'a.*b'\n",
        "go() {\n  cd x\n}\ncheck 'a.*b'\n",
        "if t; then cd x; fi\ncheck 'a.*b'\n",
        "{ cd x; }\ncheck 'a.*b'\n",
        "(cd x && check 'a.*b')\n",
        "(cd x; case $n in a) check 'a.*b' ;; esac)\n",
        "set -- a\ncheck 'a.*b'\n",
        "set a\ncheck 'a.*b'\n",
        "set -u -- a\ncheck 'a.*b'\n",
        "shopt -s nullglob\ncheck 'a.*b'\n",
        ". ./x\ncheck 'a.*b'\n",
        "source x\ncheck 'a.*b'\n",
        "eval \"$n\"\ncheck 'a.*b'\n",
        "alias check=cat\ncheck 'a.*b'\n",
        "IFS=x\ncheck 'a.*b'\n",
        "IFS=\nread -r n\ncheck 'a.*b'\n",
        "IFS=x; read -r n\ncheck 'a.*b'\n",
        "IFS= read -r IFS\ncheck 'a.*b'\n",
        "IFS= readarray n\ncheck 'a.*b'\n",
        "read -r IFS\ncheck 'a.*b'\n",
        "check '+(a|b)*'\n",
        "check 'a?(b)'\n",
        "trap 'cd x' DEBUG\ncheck 'a.*b'\n",
    ],
)
def test_any_other_text_stays(call: str) -> None:
    assert _blanked(_CHECK + call) == _CHECK + call


@pytest.mark.parametrize(
    ("text", "file"),
    [
        ("a.*b", "a.b"),
        ("say .*word now", "x.word"),
        ("a\\.*b", "a.b"),
        ("a\\.*b", "a\\.b"),
        ("[a]", "a.zz"),
        ("k*", "xk.zz"),
        ("(cat k*)", "k.zz"),
        ("n=k*", "k.zz"),
        ("{k*,b}", "k.zz"),
        ('cat "k*"', "k.zz"),
        ("a;k*", "k.zz"),
        ("a=k*", "a=k.zz"),
    ],
)
def test_a_text_that_may_name_a_file_stays(text: str, file: str) -> None:
    script = f"{_CHECK}check '{text}'\n"
    assert _blanked(script, files=(file,)) == script
    assert _blanked(script, files=("q.qq",)) != script


@pytest.mark.parametrize(
    "text",
    [
        *("q*.zz", "q?.zz", "q[ab].zz", "[q].zz", "*.zz", "q.z*z", "q.*\\.zz", "q[.zz"),
        *("cat q*.zz", "n=q*.zz", "a,q*.zz", "a.*b;q*.zz", "(cat q*.zz)", "{q*.zz,b}"),
    ],
)
def test_a_text_that_names_a_protected_file_by_itself_stays(text: str) -> None:
    script = f"{_CHECK}check '{text}'\n"
    assert _blanked(script, files=("q.qq",)) == script
    plain = script.replace("zz", "yy").replace("z*z", "y*y")
    assert _blanked(plain, files=("q.qq",)) != plain


@pytest.mark.parametrize(
    "text",
    [
        *("q.[z]z", "q.[yz]z", "q.[x-z]z", "q.[!a]z", "q.[^a]z", "q.z[z]", "[qr].[az]z"),
        *("q.[z,]z", "q.[z;]z", "q.[[:alpha:]]z", "q.[[.z.]]z", "q.[]z]z", "q.[[z]z"),
        # More names than are asked for.
        *("[a-z][a-z]k", "[0-9][0-9][0-9]", "[\u0100-\u0500]k"),
    ],
)
def test_a_group_stands_for_each_letter_it_holds(text: str) -> None:
    script = f"{_CHECK}check '{text}'\n"
    assert _blanked(script, files=("q.qq",)) == script


@pytest.mark.parametrize("text", ["a[bc]d", "q.[xy]z", "q.[!z]z.b", "v[0-9]+.[0-9]+", "[a-z]*k"])
def test_a_group_without_such_a_letter_is_taken_out(text: str) -> None:
    script = f"{_CHECK}check '{text}'\n"
    after = f"{_CHECK}check '{' ' * len(text)}'\n"
    assert _blanked(script, files=("q.qq",)) == after


@pytest.mark.parametrize("between", [";", "|", ",", " "])
def test_a_name_written_in_full_beside_such_a_part_stays(between: str) -> None:
    script = f"{_CHECK}check 'k.zz{between}a.*b'\n"
    after = f"{_CHECK}check 'k.zz{between}    '\n"
    assert _blanked(script) == after


@pytest.mark.parametrize("between", [";", "|", ","])
def test_a_text_that_is_a_name_from_end_to_end_stays_whole(between: str) -> None:
    script = f"{_CHECK}check 'k.zz{between}a.*b{between}k.zz'\n"
    assert _blanked(script) == script


@pytest.mark.parametrize(("texts", "is_taken_out"), [(4, True), (5, False), (60, False)])
def test_the_names_of_a_whole_script_have_one_limit(texts: int, is_taken_out: bool) -> None:
    asked: list[str] = []

    def is_protected(name: str) -> bool:
        asked.append(name)
        return False

    # Each text stands for 11 * 11 * 2 names.
    calls = "".join(f"check 'a{at}[0-9][0-9].*b'\n" for at in range(texts))
    script = _CHECK + calls
    code = mask_quoted(script, keep_double=False)
    after = handed_texts_blanked(script, code, ("check",), lambda _: False, is_protected)
    assert (after != script) is is_taken_out
    assert 0 < len(asked) <= 1024


def test_a_very_long_word_stays() -> None:
    longest = "a.*" + "b" * 253
    script = f"{_CHECK}check '{longest}'\n"
    assert _blanked(script) == f"{_CHECK}check '{' ' * len(longest)}'\n"
    script = f"{_CHECK}check '{longest}b'\n"
    assert _blanked(script) == script


def test_a_function_that_is_not_known_in_full_keeps_its_texts() -> None:
    script = _CHECK + "check 'a.*b'\n"
    assert _blanked(script, functions=()) == script


def test_a_script_with_very_many_patterns_is_left_as_it_is() -> None:
    calls = "".join(f"check 'a{at}.*'\n" for at in range(MAX_WORDS))
    assert _blanked(_CHECK + calls) != _CHECK + calls
    assert _blanked(_CHECK + calls + "check 'b.*'\n") == _CHECK + calls + "check 'b.*'\n"


@pytest.mark.parametrize(
    "between",
    ["\n" * 20_000, "echo " + "trap " * 8000 + "\n", "echo " + "read " * 8000 + "\n"],
    ids=["empty-lines", "trap", "read"],
)
@pytest.mark.perf_sweep
def test_the_time_grows_with_the_length_only(between: str) -> None:
    script = _CHECK + between + "check 'a.*b'\n"
    before = time.process_time()
    assert _blanked(script) == _CHECK + between + "check '    '\n"
    assert time.process_time() - before < scaled_cpu_seconds(1.0)


@pytest.mark.parametrize("word", ["IFS=", "IFS=''", "IFS=+", "IFS=a ", "IFS=(", "IFS={"])
@pytest.mark.perf_sweep
def test_a_long_assignment_is_read_once(word: str) -> None:
    script = f"{_CHECK}{word * 8000} read -r n\ncheck 'a.*b'\n"
    before = time.process_time()
    _blanked(script)
    assert time.process_time() - before < scaled_cpu_seconds(1.0)


@pytest.mark.parametrize(
    "text", ["[" * 20_000, "[a" * 10_000, "[a]" * 8000, "[:a" * 8000, "a.*b " * 8000]
)
@pytest.mark.perf_sweep
def test_a_long_text_is_read_once(text: str) -> None:
    before = time.process_time()
    _blanked(f"{_CHECK}check '{text}'\n")
    assert time.process_time() - before < scaled_cpu_seconds(1.0)
