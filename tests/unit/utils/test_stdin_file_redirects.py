"""Which command a file is redirected into (`cmd < file`), read from the command text."""

import pytest

from claude_code_hooks_daemon.utils.stdin_file_redirects import (
    StdinFileRedirect,
    escape_interpreted_texts,
    interpret_escapes,
    stdin_file_redirects,
)


def _pairs(command: str) -> list[tuple[str, str | None]]:
    return [(item.receiver, item.path) for item in stdin_file_redirects(command)]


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
        assert stdin_file_redirects("sh < f") == [StdinFileRedirect("sh", "f")]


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
