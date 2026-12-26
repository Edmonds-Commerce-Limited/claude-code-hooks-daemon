"""The shared message-file reader — Plan 00412 D-PUB-2.

Two handlers had near-identical copies of this: `github_auto_close_keywords`
read `git commit -F <file>`, and `sensitive_content` read a `gh --body-file`.
Same flags, same 64 KiB bound, same encoding, same stdin skip — and the second
copy was wired only into its `gh` branch, so a term in a git message FILE was
never scanned while the same term inline was denied.

Two spellings of one concept is what let them drift, so the concept gets one
home and both callers reach it.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.utils import message_files
from claude_code_hooks_daemon.utils.message_files import (
    MAX_MESSAGE_FILE_BYTES,
    MessageFile,
    message_file_writers,
    read_message_files,
)
from tests.load_scaling import scaled_seconds


def test_a_long_list_that_is_no_case_item_is_read_quickly() -> None:
    listed = "|".join(["ab"] * 200)
    recording = "git commit -F m.txt"
    command = f"case $x in a) b;; {listed} esac; echo hi > m.txt; {recording}"
    started = time.monotonic()
    message_file_writers(command, [recording], None)
    assert time.monotonic() - started < scaled_seconds(2.0)


@pytest.mark.parametrize(
    ("masked", "read"),
    [
        ("case x in a) b;; esac", "case x in a  b;; esac"),
        ("case x in (a) b;; esac", "case x in  a  b;; esac"),
        ("case x in ( a | b ) c;; esac", "case x in   a | b   c;; esac"),
        (
            "case x in a|b) c;;d) e;& f) g;;& h) i;; esac",
            "case x in a|b  c;;d  e;& f  g;;& h  i;; esac",
        ),
        ("(case x in a) b;;esac)", "(case x in a  b;;esac)"),
        (
            "for i in 1 2; do case x in a) b;; esac; done",
            "for i in 1 2; do case x in a  b;; esac; done",
        ),
        ("case x in x in|in a) b;; esac", "case x in x in|in a  b;; esac"),
        ("case x in a b) c", "case x in a b) c"),
        ("case x in a||b) c", "case x in a||b) c"),
        ("case x in a (b) c", "case x in a (b) c"),
        ("case x in a\n| b\n) c;; esac", "case x in a\n| b\n  c;; esac"),
        ("case x in a\\|b) c;; esac", "case x in a\\|b  c;; esac"),
        ("case x in", "case x in"),
    ],
)
def test_the_parentheses_of_a_case_list_are_blanked(masked: str, read: str) -> None:
    assert message_files._without_case_list_parentheses(masked) == read


@pytest.mark.parametrize("piece", ["!\x00|", " a |", ";;a|", "in|", "in ", ";", ";;(", " "])
def test_a_case_list_is_read_in_a_time_that_grows_with_its_length(piece: str) -> None:
    text = "case x in " + piece * (60_000 // len(piece))
    started = time.monotonic()
    message_files._without_case_list_parentheses(text)
    assert time.monotonic() - started < scaled_seconds(2.0)


class TestWhichFlagsNameAFile:
    def test_it_reads_every_flag_both_handlers_recognised(self, tmp_path: Path) -> None:
        body = tmp_path / "msg.txt"
        body.write_text("the payload\n")

        for flag in ("-F", "--file", "--body-file"):
            for joiner in (" ", "="):
                found = read_message_files(f"git commit {flag}{joiner}{body}", None)
                assert [f.text for f in found] == ["the payload\n"], f"{flag}{joiner}"

    def test_a_quoted_path_is_read(self, tmp_path: Path) -> None:
        body = tmp_path / "with space.txt"
        body.write_text("quoted\n")

        assert read_message_files(f'git commit -F "{body}"', None)[0].text == "quoted\n"
        assert read_message_files(f"git commit -F '{body}'", None)[0].text == "quoted\n"

    def test_every_named_file_is_returned_not_just_the_first(self, tmp_path: Path) -> None:
        first = tmp_path / "a.txt"
        first.write_text("one\n")
        second = tmp_path / "b.txt"
        second.write_text("two\n")

        found = read_message_files(f"gh issue create -F {first} --body-file {second}", None)
        assert [f.text for f in found] == ["one\n", "two\n"]

    def test_a_command_naming_no_file_yields_nothing(self) -> None:
        assert read_message_files("git commit -m 'inline'", None) == []


class TestWhatIsSkipped:
    def test_stdin_is_skipped_because_it_names_no_file(self, tmp_path: Path) -> None:
        """`-F -` is a heredoc or a pipe; there is no path to open."""
        assert read_message_files("git commit -F -", str(tmp_path)) == []

    def test_a_missing_file_is_skipped_rather_than_raising(self, tmp_path: Path) -> None:
        """git fails on it itself; that failure is not this reader's to report."""
        assert read_message_files(f"git commit -F {tmp_path / 'gone.txt'}", None) == []

    def test_an_oversized_file_is_skipped(self, tmp_path: Path) -> None:
        big = tmp_path / "big.txt"
        big.write_text("x" * (MAX_MESSAGE_FILE_BYTES + 1))

        assert read_message_files(f"git commit -F {big}", None) == []

    def test_a_file_at_the_bound_is_still_read(self, tmp_path: Path) -> None:
        """The bound is a limit, not an off-by-one trap."""
        edge = tmp_path / "edge.txt"
        edge.write_text("x" * MAX_MESSAGE_FILE_BYTES)

        assert len(read_message_files(f"git commit -F {edge}", None)) == 1

    def test_a_directory_is_not_a_message_file(self, tmp_path: Path) -> None:
        assert read_message_files(f"git commit -F {tmp_path}", None) == []


class TestHowThePathIsResolved:
    def test_a_relative_path_resolves_against_the_given_cwd(self, tmp_path: Path) -> None:
        (tmp_path / "msg.txt").write_text("relative\n")

        found = read_message_files("git commit -F msg.txt", str(tmp_path))
        assert [f.text for f in found] == ["relative\n"]

    def test_a_relative_path_with_no_cwd_is_left_alone(self, tmp_path: Path) -> None:
        """No cwd means no way to resolve it, and inventing one would be a guess."""
        (tmp_path / "msg.txt").write_text("relative\n")

        assert read_message_files("git commit -F msg.txt", None) == []

    def test_the_absolute_path_is_reported_so_a_caller_can_name_it(self, tmp_path: Path) -> None:
        """`sensitive_content` names the file in its deny, never the line."""
        (tmp_path / "msg.txt").write_text("relative\n")

        found = read_message_files("git commit -F msg.txt", str(tmp_path))
        assert found == [MessageFile(path=tmp_path / "msg.txt", text="relative\n")]


class TestAReadThatFailsAfterTheCheck:
    """Statting a file is not reading it, and the gap raises.

    `sensitive_content` had learned this and caught the failure; the sibling
    copy pre-checked with `os.access` and did not. Both checks stat, and a
    file whose mode denies read — or one unlinked between the check and the
    read — stats perfectly well. Letting that escape takes the calling guard
    down with it.
    """

    @pytest.mark.parametrize("failure", [PermissionError, FileNotFoundError])
    def test_the_read_failure_is_skipped_and_logged_not_raised(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
        failure: type[OSError],
    ) -> None:
        body = tmp_path / "msg.txt"
        body.write_text("the payload\n")

        with caplog.at_level(logging.DEBUG, logger=message_files.__name__):
            with patch.object(Path, "read_bytes", side_effect=failure(13, "denied")):
                assert read_message_files(f"git commit -F {body}", None) == []

        assert str(body) in caplog.text

    def test_a_stat_failure_after_the_existence_check_is_skipped_not_raised(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """The size-check ``stat()`` sits in the same race as the read that follows it.

        A file can vanish between the existence check and this line just as
        easily as between it and ``read_bytes`` -- both must be skipped, not
        raised.
        """
        body = tmp_path / "msg.txt"
        body.write_text("the payload\n")

        with caplog.at_level(logging.DEBUG, logger=message_files.__name__):
            with (
                patch.object(Path, "is_file", return_value=True),
                patch("os.access", return_value=True),
                patch.object(Path, "stat", side_effect=FileNotFoundError(2, "no such file")),
            ):
                assert read_message_files(f"git commit -F {body}", None) == []

    def test_one_unreadable_file_does_not_hide_a_readable_one(self, tmp_path: Path) -> None:
        """The caller still needs every file it CAN judge."""
        readable = tmp_path / "ok.txt"
        readable.write_text("judged\n")
        vanished = tmp_path / "gone.txt"
        vanished.write_text("never read\n")
        vanished.unlink()

        found = read_message_files(f"git commit -F {vanished} --body-file {readable}", None)
        assert [f.text for f in found] == ["judged\n"]


class TestUndecodableBytes:
    def test_invalid_utf8_is_replaced_rather_than_raising(self, tmp_path: Path) -> None:
        """A guard that crashes on a binary file is a guard that is removed."""
        body = tmp_path / "msg.txt"
        body.write_bytes(b"before \xff\xfe after")

        text = read_message_files(f"git commit -F {body}", None)[0].text
        assert text.startswith("before ")
        assert text.endswith(" after")


class TestMessageFileWriters:
    @pytest.mark.parametrize(
        ("command", "recordings", "expected"),
        [
            (
                "echo T | tee m.txt && git commit -F m.txt",
                ["git commit -F m.txt"],
                ["echo T | tee m.txt"],
            ),
            (
                "{ echo T; } > m.txt && git commit -F m.txt",
                ["git commit -F m.txt"],
                ["{ echo T; } > m.txt"],
            ),
            ("echo T | git commit -F -", ["git commit -F -"], ["echo T"]),
            ("echo T | cat | git commit -F -", ["git commit -F -"], ["echo T | cat"]),
            ("cd /tmp/T && git commit -F m.txt", ["git commit -F m.txt"], []),
            ("echo T | grep x; git commit -m c", ["git commit -m c"], []),
        ],
    )
    def test_the_producer_travels_with_the_writer(
        self, command: str, recordings: list[str], expected: list[str]
    ) -> None:
        assert message_files.message_file_writers(command, recordings, "/w") == expected

    @pytest.mark.parametrize(
        ("command", "recordings", "expected"),
        [
            # The write sits INSIDE the group: its other statements are not the message.
            (
                "( cd /tmp/T && echo msg > m.txt && git commit -F m.txt )",
                ["git commit -F m.txt"],
                ["echo msg > m.txt"],
            ),
            (
                "{ cd /tmp/T; echo msg > m.txt; } && git commit -F m.txt",
                ["git commit -F m.txt"],
                ["echo msg > m.txt"],
            ),
            (
                "( cd /tmp/T && echo msg | git commit -F - )",
                ["git commit -F -"],
                ["echo msg"],
            ),
            (
                "( cd /tmp/T; { echo msg; } > m.txt ); git commit -F m.txt",
                ["git commit -F m.txt"],
                ["{ echo msg; } > m.txt"],
            ),
            (
                "if true; then cd /tmp/T; echo msg > m.txt; fi; git commit -F m.txt",
                ["git commit -F m.txt"],
                ["echo msg > m.txt"],
            ),
            # The redirect applies to the whole compound: it stays whole.
            (
                "( cd /tmp/T; echo T ) > m.txt; git commit -F m.txt",
                ["git commit -F m.txt"],
                ["( cd /tmp/T; echo T ) > m.txt"],
            ),
            (
                "{ echo T; } | tee m.txt; git commit -F m.txt",
                ["git commit -F m.txt"],
                ["{ echo T; } | tee m.txt"],
            ),
            (
                "if true; then echo T; fi > m.txt; git commit -F m.txt",
                ["git commit -F m.txt"],
                ["if true; then echo T; fi > m.txt"],
            ),
            (
                "for i in 1 2; do echo T; done > m.txt; git commit -F m.txt",
                ["git commit -F m.txt"],
                ["for i in 1 2; do echo T; done > m.txt"],
            ),
            (
                "while true; do echo T; done > m.txt; git commit -F m.txt",
                ["git commit -F m.txt"],
                ["while true; do echo T; done > m.txt"],
            ),
            (
                "until false; do echo T; done > m.txt; git commit -F m.txt",
                ["git commit -F m.txt"],
                ["until false; do echo T; done > m.txt"],
            ),
            (
                "case $x in a) echo T;; esac > m.txt; git commit -F m.txt",
                ["git commit -F m.txt"],
                ["case $x in a) echo T;; esac > m.txt"],
            ),
            (
                "{ echo T; } | git commit -F -",
                ["git commit -F -"],
                ["{ echo T; }"],
            ),
        ],
    )
    def test_a_group_is_whole_only_when_the_redirect_applies_to_it(
        self, command: str, recordings: list[str], expected: list[str]
    ) -> None:
        assert message_files.message_file_writers(command, recordings, "/w") == expected

    def test_a_word_that_merely_looks_like_a_compound_is_not_one(self) -> None:
        command = "echo if for; echo msg > m.txt; ls /tmp/T; git commit -F m.txt"

        writers = message_files.message_file_writers(command, ["git commit -F m.txt"], "/w")

        assert writers == ["echo msg > m.txt"]

    def test_an_unclosed_group_runs_to_the_end_of_the_command(self) -> None:
        command = "{ echo T; > m.txt && git commit -F m.txt"

        writers = message_files.message_file_writers(command, ["git commit -F m.txt"], "/w")

        assert writers
        assert "echo T" in writers[0]


class TestAMessageFromStandardInput:
    @pytest.mark.parametrize(
        "command",
        [
            "git commit -F - < {name}",
            "git commit -F - <{name}",
            "git commit -F - < '{name}'",
            "cat {name} | git commit -F -",
            "cat -- '{name}' | git commit --file=-",
            "cat {name} | tr a b | git commit -F -",
            "git add x && cat {name} | git commit -F -",
        ],
    )
    def test_the_file_that_feeds_it_is_read(self, tmp_path: Path, command: str) -> None:
        body = tmp_path / "m.txt"
        body.write_text("text", encoding="utf-8")
        for name, cwd in (("m.txt", str(tmp_path)), (str(body), None)):
            found = message_files.read_message_input_files(
                command.format(name=name), ["git commit -F -", "git commit --file=-"], cwd
            )
            assert [file.path for file in found] == [body]

    @pytest.mark.parametrize(
        "command",
        [
            "cat m.txt && git commit -F -",
            "git commit -m x < m.txt",
            "git commit -F - <<< m.txt",
            "git commit -F - <<m.txt",
            "grep x m.txt | git commit -F -",
            "cat m.txt | wc -l; git commit -F -",
        ],
    )
    def test_no_other_file_is(self, tmp_path: Path, command: str) -> None:
        (tmp_path / "m.txt").write_text("text", encoding="utf-8")
        recordings = [part for part in ("git commit -F -", "git commit -m x") if part in command]
        assert message_files.read_message_input_files(command, recordings, str(tmp_path)) == []

    def test_the_name_may_stand_against_the_short_option(self, tmp_path: Path) -> None:
        (tmp_path / "m.txt").write_text("text", encoding="utf-8")
        assert len(read_message_files("git commit -Fm.txt", str(tmp_path))) == 1
        assert read_message_files("git commit -m x-Fm.txt", str(tmp_path)) == []

    @pytest.mark.parametrize(
        "command",
        ["git commit -qF m.txt", "git commit -aFm.txt", "git commit -asF 'm.txt'"],
    )
    def test_the_short_option_may_stand_in_a_cluster(self, tmp_path: Path, command: str) -> None:
        (tmp_path / "m.txt").write_text("text", encoding="utf-8")
        assert len(read_message_files(command, str(tmp_path))) == 1

    @pytest.mark.parametrize(("sign", "count"), [("0<", 1), ("0< ", 1), ("3< ", 0)])
    def test_only_the_standard_input_counts(self, tmp_path: Path, sign: str, count: int) -> None:
        (tmp_path / "m.txt").write_text("text", encoding="utf-8")
        command = f"git commit -F - {sign}m.txt"
        found = message_files.read_message_input_files(command, [command], str(tmp_path))
        assert len(found) == count


class TestTheFolderAMessageFileIsReadIn:
    @pytest.mark.parametrize(
        ("command", "names", "inputs"),
        [
            ("git commit -F m", ["."], ["."]),
            ("cd sub && git commit -F m", ["sub"], ["sub"]),
            ("git add x && cd sub && git commit -F m", ["sub"], ["sub"]),
            ("cd sub && gh pr create --body-file m", ["sub"], ["sub"]),
            ("(cd sub && ls); git commit -F m", ["."], ["."]),
            ("git -C sub commit -F m", ["sub"], ["."]),
            ("cd sub && git -C deep commit -F m", ["sub/deep"], ["sub"]),
            # The move may have failed, so the commit may run where the command began.
            ("cd sub; git commit -F m", ["sub", "."], ["sub", "."]),
            # A folder nothing here can name: the one the command starts in.
            ('cd "$X" && git commit -F m', ["."], ["."]),
            ('cd sub && git reset --soft "$(git commit-tree T -F m)"', ["sub"], ["sub"]),
        ],
    )
    def test_it_is_where_the_command_runs(
        self, command: str, names: list[str], inputs: list[str]
    ) -> None:
        def placed(folders: list[str]) -> list[str]:
            return [str(Path("/w") / folder) for folder in folders]

        assert message_files.message_places(command, "/w") == placed(names)
        assert message_files.message_places(command, "/w", inputs=True) == placed(inputs)

    def test_without_a_start_nothing_is_placed(self) -> None:
        assert message_files.message_places("cd sub && git commit -F m", None) == [None]
