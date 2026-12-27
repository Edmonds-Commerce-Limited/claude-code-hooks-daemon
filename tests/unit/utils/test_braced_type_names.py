"""Which type names with empty braces of a shell text name no file (GitHub #1212)."""

import time

import pytest

from claude_code_hooks_daemon.utils.braced_type_names import braced_names_blanked
from tests.load_scaling import scaled_cpu_seconds

_NAME = "tokField{}"


@pytest.mark.parametrize(
    "text",
    [
        "awk '{ print \"tokField{}\" }' a.go > b.go",
        "awk -F, '/x/ { row = \"&pkg.tokField{},\"; print row; next } { print }' a.go > b.go",
        "awk -v row='tokField{}' '{ print row }' a.go > b.go",
        "awk -vrow='tokField{}' '{ print row }' a.go > b.go",
        'awk \'NR > 3 { print "tokField{}" > "/dev/stderr" }\' a.go',
        "gawk 'a >= 2 || b { s = \"tokField{}\" }\nEND { print s }' a.go",
        "if [ -f a.go ]; then\n  awk '{ print \"tokField{}\" }' a.go > b.go\nfi",
        "printf '%s\\n' 'tokField{}' >> a.go",
        "printf 'var x = tokField{}\\n' >> a.go",
        'printf "%s\\n" "tokField{}" >> a.go',
        "echo 'tokField{}'",
    ],
)
def test_a_name_that_is_only_printed_is_text(text: str) -> None:
    assert braced_names_blanked(text) == text.replace("pkg.", "____").replace(
        _NAME, "_" * len(_NAME)
    )


@pytest.mark.parametrize(
    "text",
    [
        "awk '{ print }' 'tokField{}'",
        "awk '{ print }' tokField{}",
        "awk -f 'tokField{}' a.go",
        "awk 'BEGIN { while ((getline line < \"tokField{}\") > 0) print line }'",
        "awk 'BEGIN { f = \"tokField{}\"; getline x < f }'",
        "awk -v f='tokField{}' 'BEGIN { getline x < f; print x }'",
        "awk '{ print > \"tokField{}\" }' a.go",
        "awk '{ print >> \"tokField{}\" }' a.go",
        "awk '{ print > (\"tokField{}\") }' a.go",
        "awk '{ f = \"tokField{}\"; print > f }' a.go",
        'awk \'{ print > "d/" "tokField{}" }\' a.go',
        "awk 'BEGIN { ARGV[1] = \"tokField{}\"; ARGC = 2 } { print }'",
        "awk 'BEGIN { system(\"cat tokField{}\") }'",
        "awk 'BEGIN { \"cat tokField{}\" | getline x }'",
        'awk \'BEGIN { print "tokField{}" | "xargs cat" }\'',
        "awk 'BEGIN { print \"tokField{}\" }' | xargs cat",
        "awk '@include \"tokField{}\"'",
        'awk "BEGIN { print \\"tokField{}\\" }"',
        "printf 'tokField{}' | xargs cat",
        "printf '%s' 'tokField{}' | sh",
        "printf x > 'tokField{}'",
        "printf x >> 'tokField{}'",
        "printf x 2> 'tokField{}'",
        "cat < 'tokField{}'",
        "printf x < 'tokField{}'",
        "printf -v f 'tokField{}'; cat \"$f\"",
        "cat $(printf 'tokField{}')",
        "cat 'tokField{}'",
        "cat tokField{}",
        "echo tokField{}",
        "ls | xargs -I{} cat 'tokField{}'; echo 'tokField{}'",
        "printf() { cat \"$1\"; }\nprintf 'tokField{}'",
        "eval \"$(printf 'cat tokField{}')\"",
        "{ printf '%s' 'tokField{}'; } | sh",
        "printf 'cat tokField{}' > " + ">(sh)",
        "printf 'cat tokField.txt'",
        "sudo awk '{ print }' 'tokField{}'",
    ],
)
def test_a_name_that_may_be_a_file_stays(text: str) -> None:
    assert braced_names_blanked(text) == text


@pytest.mark.perf_sweep
@pytest.mark.parametrize(
    "piece",
    ["'tokField{}' ", "tokField", "tokField.", '"', ">", "> ", '> "a" ', "{}", "printf 'a{}'; "],
)
@pytest.mark.parametrize("opening", ["printf ", "awk '"], ids=["printf", "awk"])
def test_a_long_text_is_read_in_linear_time(opening: str, piece: str) -> None:
    started = time.process_time()
    braced_names_blanked(opening + piece * 8_000 + "{}'")
    assert time.process_time() - started < scaled_cpu_seconds(3)
