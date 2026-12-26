"""Which command a file is redirected into (`cmd < file`), read from the command text."""

import pytest

from claude_code_hooks_daemon.utils.stdin_file_redirects import (
    StdinFileRedirect,
    escape_interpreted_texts,
    interpret_escapes,
    is_shell_script,
    run_scripts,
    stdin_file_redirects,
    stdin_is_judged,
)


def _pairs(command: str) -> list[tuple[str, str | None]]:
    return [(item.receiver, item.path) for item in stdin_file_redirects(command)]


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("bash a.sh one", [("a.sh", True, False)]),
        ("bash -eu -o pipefail a.sh", [("a.sh", True, False)]),
        ("bash -euo pipefail a.sh", [("a.sh", True, False)]),
        ("bash --norc -- a.sh", [("a.sh", True, False)]),
        ("FOO=1 timeout 5 sh a.sh && ./b.sh", [("a.sh", True, False), ("./b.sh", False, False)]),
        ("source x/env; . y/env", [("x/env", True, True), ("y/env", True, True)]),
        ("bash -c 'x' a.sh", []),
        ("bash -s < a.sh", []),
        ("bash -n a.sh", []),
        ("bash", []),
        ("cat a.sh | wc -l", []),
        ("a.sh", []),
        ("", []),
    ],
)
def test_run_scripts(command: str, expected: list[tuple[str, bool, bool]]) -> None:
    assert [tuple(script) for script in run_scripts(command)] == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("#!/bin/bash\n", True),
        ("#!/usr/bin/env bash", True),
        ("#! /bin/sh -e\n", True),
        ("#!/usr/bin/env python3\n# bash\n", False),
        ("echo bash\n", False),
        ("", False),
    ],
)
def test_a_shebang_names_a_shell(text: str, expected: bool) -> None:
    assert is_shell_script(text) is expected


class TestStdinFileRedirects:
    @pytest.mark.parametrize(
        ("command", "expected"),
        [
            ("ssh box1 bash -s < /some/file", [("ssh", "/some/file")]),
            ("ssh box1 < /some/file", [("ssh", "/some/file")]),
            ("bash -s < file", [("bash", "file")]),
            ("sh<file", [("sh", "file")]),
            ("python3 - < f.py", [("python3", "f.py")]),
            ("sort < data.txt", [("sort", "data.txt")]),
            ("/usr/bin/bash < f", [("bash", "f")]),
            ("env FOO=1 bash < f", [("bash", "f")]),
            ("FOO=1 sudo -u root bash < f", [("bash", "f")]),
            ("0< f bash", [("bash", "f")]),
            ('bash < "/a b"', [("bash", "/a b")]),
            ("bash < /a\\ b", [("bash", "/a b")]),
            ("bash < $F", [("bash", None)]),
            ("bash < $(pick)", [("bash", None)]),
            ("true; bash < f2 && sort < f3", [("bash", "f2"), ("sort", "f3")]),
            ("bash > out < in 2>&1", [("bash", "in")]),
            ("bash &> log < in", [("bash", "in")]),
        ],
    )
    def test_the_redirected_file_and_its_receiver(
        self, command: str, expected: list[tuple[str, str | None]]
    ) -> None:
        assert _pairs(command) == expected

    @pytest.mark.parametrize(
        "command",
        [
            "bash -s",
            "bash 2< f",
            "bash <<< text",
            "bash <<'EOF'",
            "cat file | bash",
            "bash <(cat f)",
            "echo '< f' | bash",
            "bash # < f",
            "< /dev/null",
        ],
    )
    def test_no_stdin_file(self, command: str) -> None:
        assert [i for i in stdin_file_redirects(command) if i.receiver] == []

    def test_redirect_is_a_named_tuple(self) -> None:
        assert stdin_file_redirects("sh < f") == [StdinFileRedirect("sh", "f", ("sh",))]

    def test_the_receiver_words_are_kept(self) -> None:
        found = stdin_file_redirects("FOO=1 env X=2 ssh -p 22 box1 'bash -s' < f")
        assert found[0].argv == ("ssh", "-p", "22", "box1", "bash -s")


class TestReadsProgramFromStdin:
    @pytest.mark.parametrize(
        "argv",
        [
            ["bash"],
            ["sh", "-s"],
            ["bash", "-l"],
            ["bash", "-s", "arg1"],
            ["/bin/zsh"],
            ["python3", "-"],
            ["python3"],
            ["python3", "-u", "-"],
            ["node"],
            ["node", "-"],
            ["ruby", "-"],
            ["perl"],
            ["php"],
            ["ssh", "box1"],
            ["ssh", "-p", "22", "box1"],
            ["ssh", "box1", "bash -s"],
            ["ssh", "box1", "bash", "-s"],
            ["ssh", "box1", "sh"],
            ["ssh", "box1", "python3", "-"],
            ["ssh", "box1", "env X=1 bash"],
            ["ssh", "box1", "echo 'unterminated"],
            ["ssh", "box1", "cd /srv && bash -s"],
            ["ssh", "box1", "exec bash"],
            ["ssh", "box1", "bash", "-"],
            ["bash", "-"],
            ["sh", "-"],
            ["bash", "-c", "cd /x; bash"],
            ["sh", "-c", "exec bash"],
            ["ssh", "h", "-t"],
            ["ssh", "h", "-p", "22"],
            ["ssh", "h", "-l", "user"],
            ["ssh", "h", ""],
            ["ssh", "h", "sudo -i"],
            ["ssh", "h", "sudo su -"],
            ["ssh", "h", "su - app"],
            ["ssh", "h", "sudo -s"],
            ["ssh", "h", "doas -s"],
            ["bash", "-c", "sudo -i"],
            ["sh", "-c", "doas -s"],
            ["bash", "-c", ""],
            ["bash", "--"],
            ["python3", "-W", "ignore", "-c", "x"],
            ["python3", "-c"],
            ["node", "-r", "m", "app.js"],
            ["ssh", "h", "bash script.sh"],
            ["ssh", "h", "bash -c 'x'"],
            ["ssh", "h", "cat > x && chmod +x x"],
            ["xargs", "sh"],
            ["xargs", "bash", "-c", "x"],
            ["su", "-", "app"],
        ],
    )
    def test_stdin_is_judged(self, argv: list[str]) -> None:
        assert stdin_is_judged(tuple(argv)) is True

    @pytest.mark.parametrize(
        "argv",
        [
            ["bash", "script.sh"],
            ["bash", "-l", "script.sh"],
            ["bash", "--", "script.sh"],
            ["bash", "-c", "cat"],
            ["bash", "-lc", "cat"],
            ["bash", "-c", "cat > out"],
            ["python3", "script.py"],
            ["python3", "-c", "x"],
            ["python3", "-m", "json.tool"],
            ["node", "app.js"],
            ["node", "-e", "x"],
            ["ruby", "run.rb"],
            ["perl", "-e", "x"],
            ["php", "-r", "x"],
            ["ssh", "box1", "cat > /tmp/r"],
            ["ssh", "box1", "tar", "xf", "-"],
            ["ssh", "-p", "22", "box1", "psql", "db"],
            ["sort"],
            ["grep", "x"],
            [],
        ],
    )
    def test_stdin_is_data(self, argv: list[str]) -> None:
        assert stdin_is_judged(tuple(argv)) is False

    @pytest.mark.parametrize(
        "argv", [["bash", "script.sh"], ["python3", "x.py"], ["ssh", "h", "cat"]]
    )
    def test_a_wrapped_receiver_is_always_judged(self, argv: list[str]) -> None:
        assert stdin_is_judged(tuple(argv), wrapped=True) is True

    def test_the_redirect_records_a_wrapper(self) -> None:
        assert stdin_file_redirects("env bash x.sh < f")[0].wrapped is True
        assert stdin_file_redirects("A=1 bash x.sh < f")[0].wrapped is False


class TestInterpretEscapes:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("a\\nb", "a\nb"),
            ("a\\tb", "a\tb"),
            ("a\\\\b", "a\\b"),
            ("\\162", "r"),
            ("\\0162", "r"),
            ("\\x72", "r"),
            ("\\u0072", "r"),
            ("\\q", "\\q"),
            ("plain", "plain"),
        ],
    )
    def test_decodes_printf_escapes(self, text: str, expected: str) -> None:
        assert interpret_escapes(text) == expected


class TestEscapeInterpretedTexts:
    def test_a_piped_printf_is_decoded(self) -> None:
        assert "cat id_rsa\n" in escape_interpreted_texts("printf 'cat id_\\162sa\\n' | ssh h")

    def test_echo_needs_the_e_flag(self) -> None:
        assert escape_interpreted_texts("echo 'a\\nb' | ssh h") == []
        assert "a\nb" in escape_interpreted_texts("echo -e 'a\\nb' | ssh h")

    def test_a_printf_not_piped_on_is_not_read(self) -> None:
        assert escape_interpreted_texts("printf 'a\\n' > f") == []
        assert escape_interpreted_texts("true || printf 'a\\n'") == []

    def test_other_commands_are_not_read(self) -> None:
        assert escape_interpreted_texts("cat 'a\\n' | ssh h") == []
