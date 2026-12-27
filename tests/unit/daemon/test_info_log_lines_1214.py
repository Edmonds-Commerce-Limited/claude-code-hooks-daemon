"""``hooks-daemon logs`` keeps the lines from INFO upwards, and follows them (GitHub #1214)."""

import argparse
import logging
import threading
from collections import deque
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from claude_code_hooks_daemon.daemon import server
from claude_code_hooks_daemon.daemon.cli import cmd_logs
from claude_code_hooks_daemon.daemon.memory_log_handler import MemoryLogHandler
from claude_code_hooks_daemon.utils.shell_expansion import python_program_streams
from tests.load_scaling import scaled_seconds


def _record(level: int, message: str) -> logging.LogRecord:
    return logging.LogRecord("test", level, "test.py", 1, message, (), None)


def _handler(records: list[tuple[int, str]], size: int = 1000) -> MemoryLogHandler:
    handler = MemoryLogHandler(max_records=size)
    handler.setFormatter(logging.Formatter("%(message)s"))
    for level, message in records:
        handler.emit(_record(level, message))
    return handler


def _debug_lines(number: int) -> list[tuple[int, str]]:
    return [(logging.DEBUG, f"debug {index}") for index in range(number)]


class TestTheBuffer:
    """Debug lines push out debug lines only."""

    _RECORDS = [(logging.INFO, "index built"), (logging.WARNING, "slow"), *_debug_lines(20)]

    @pytest.mark.parametrize(
        ("threshold", "lines", "total"),
        [
            (logging.NOTSET, [f"debug {index}" for index in range(15, 20)], 22),
            (logging.DEBUG, [f"debug {index}" for index in range(15, 20)], 22),
            (logging.INFO, ["index built", "slow"], 2),
            (logging.WARNING, ["slow"], 1),
            (logging.ERROR, [], 0),
        ],
    )
    def test_lines_and_total_of_a_level(
        self, threshold: int, lines: list[str], total: int
    ) -> None:
        assert _handler(self._RECORDS, 5).read(threshold=threshold) == (lines, total)

    def test_an_info_line_outlives_more_debug_lines_than_the_default_size(self) -> None:
        handler = _handler([(logging.INFO, "index built"), *_debug_lines(1500)])
        assert handler.read(threshold=logging.INFO)[0] == ["index built"]
        assert handler.get_record_count() == 1000

    def test_the_second_buffer_is_bounded_too(self) -> None:
        handler = _handler([(logging.INFO, f"line {index}") for index in range(9)], 3)
        assert handler.read(threshold=logging.INFO) == (["line 6", "line 7", "line 8"], 9)

    def test_clear_empties_both(self) -> None:
        handler = _handler(self._RECORDS)
        handler.clear()
        assert handler.read()[0] == []
        assert handler.read(threshold=logging.INFO)[0] == []

    @pytest.mark.parametrize(
        ("count", "lines"), [(0, []), (1, ["slow"]), (9, ["index built", "slow"])]
    )
    def test_the_count_applies_to_the_lines_of_the_level(
        self, count: int, lines: list[str]
    ) -> None:
        handler = _handler(self._RECORDS)
        assert handler.read(count, threshold=logging.INFO)[0] == lines

    def test_no_line_is_shown_for_a_count_of_none_at_all(self) -> None:
        assert _handler(self._RECORDS).get_logs(count=0) == []


class TestOtherThreads:
    """Records are written by other threads while the lines are read."""

    @staticmethod
    def _write_from_another_thread(handler: MemoryLogHandler, wait: float) -> threading.Thread:
        writer = threading.Thread(target=handler.handle, args=(_record(logging.INFO, "late"),))
        writer.start()
        writer.join(timeout=wait)
        return writer

    def test_lines_and_total_are_of_one_moment(self) -> None:
        handler = _handler([(logging.INFO, "early")])
        writers: list[threading.Thread] = []
        waited: list[bool] = []
        write = self._write_from_another_thread

        class Probe(deque[logging.LogRecord]):
            def __iter__(self) -> Iterator[logging.LogRecord]:
                if not writers:
                    writers.append(write(handler, 0.2))
                    waited.append(writers[0].is_alive())
                return super().__iter__()

        handler._notable = Probe(handler._notable, maxlen=1000)
        assert handler.read(threshold=logging.INFO) == (["early"], 1)
        writers[0].join()
        assert waited == [True]
        assert handler.read(threshold=logging.INFO) == (["early", "late"], 2)

    def test_no_thread_waits_while_the_lines_are_formatted(self) -> None:
        handler = _handler([(logging.INFO, "early")])
        write = self._write_from_another_thread
        waited: list[bool] = []

        class Probe(logging.Formatter):
            def format(self, record: logging.LogRecord) -> str:
                waited.append(write(handler, scaled_seconds(5)).is_alive())
                return super().format(record)

        handler.setFormatter(Probe("%(message)s"))
        assert handler.read(threshold=logging.INFO) == (["early"], 1)
        assert waited == [False]


class TestTheAnswerOfTheDaemon:
    """What ``get_logs`` answers over the socket."""

    @staticmethod
    def _answer(handler: MemoryLogHandler | None, **request: Any) -> dict[str, Any]:
        with patch.object(server, "_memory_log_handler", handler):
            response = server.HooksDaemon._handle_system_request(
                MagicMock(), {"action": "get_logs", **request}, None
            )
        result: dict[str, Any] = response["result"]
        return result

    def test_lines_total_and_run(self) -> None:
        handler = _handler([(logging.INFO, "a"), (logging.INFO, "b"), *_debug_lines(1500)])
        assert self._answer(handler, level="info", count=1) == {
            "logs": ["b"],
            "count": 1000,
            "total": 2,
            "run": handler.run_id,
        }

    def test_every_handler_names_a_run_of_its_own(self) -> None:
        assert MemoryLogHandler().run_id != MemoryLogHandler().run_id

    def test_a_message_in_place_of_lines_counts_as_one_line(self) -> None:
        unknown = self._answer(_handler([]), level="TRACE")
        assert "TRACE" in unknown["logs"][0]
        assert unknown["total"] == 1
        assert self._answer(None)["total"] == 1


def test_the_heading_tells_how_many_lines_follow(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``logs -l INFO`` names the lines shown, not the records of every level."""
    (tmp_path / ".claude" / "hooks-daemon").mkdir(parents=True)
    (tmp_path / ".claude" / "hooks-daemon.yaml").write_text("version: '1.0'\n")
    args = argparse.Namespace(project_root=tmp_path, count=None, level="INFO", follow=False)
    answer = {"result": {"logs": ["a", "b"], "count": 1000, "total": 7, "run": "one"}}
    cli = "claude_code_hooks_daemon.daemon.cli"
    with (
        patch(f"{cli}.read_pid_file", return_value=12345),
        patch(f"{cli}.send_daemon_request", return_value=answer),
    ):
        assert cmd_logs(args) == 0
    assert "(2 records)" in capsys.readouterr().out


def _held(lines: str, total: int, run: str = "one") -> dict[str, Any]:
    return {"logs": list(lines), "count": len(lines), "total": total, "run": run}


class TestFollow:
    """``logs --follow`` shows every new line once, and says when it could not."""

    @staticmethod
    def _follow(
        tmp_path: Path, answers: list[dict[str, Any]], count: int | None = None
    ) -> list[dict[str, Any]]:
        (tmp_path / ".claude" / "hooks-daemon").mkdir(parents=True)
        (tmp_path / ".claude" / "hooks-daemon.yaml").write_text("version: '1.0'\n")
        args = argparse.Namespace(project_root=tmp_path, count=count, level=None, follow=True)
        asked: list[dict[str, Any]] = []
        left = iter(answers)

        def send(_socket_path: object, request: dict[str, Any]) -> dict[str, Any]:
            asked.append(dict(request["hook_input"]))
            answer = next(left, None)
            if answer is None:
                raise KeyboardInterrupt
            return {"result": answer}

        cli = "claude_code_hooks_daemon.daemon.cli"
        with (
            patch(f"{cli}.read_pid_file", return_value=12345),
            patch(f"{cli}.send_daemon_request", side_effect=send),
            patch("time.sleep"),
        ):
            assert cmd_logs(args) == 0
        return asked

    @pytest.mark.parametrize(
        ("answers", "printed"),
        [
            pytest.param(
                [_held("ab", 7), _held("bc", 8), _held("bc", 8)],
                ["a", "b", "c"],
                id="a-full-buffer",
            ),
            pytest.param(
                [_held("ab", 7), _held("ef", 11)],
                ["a", "b", "(2 lines were dropped before they could be shown)", "e", "f"],
                id="more-new-lines-than-the-buffer-holds",
            ),
            pytest.param(
                [_held("ab", 2), _held("x", 1, "two")],
                ["a", "b", "x"],
                id="a-restarted-daemon",
            ),
            pytest.param(
                [_held("ab", 2), _held("xyz", 3, "two")],
                ["a", "b", "x", "y", "z"],
                id="a-restarted-daemon-with-a-higher-total",
            ),
            pytest.param(
                [{"logs": ["a"], "count": 1}, {"logs": ["a", "b"], "count": 2}],
                ["a", "b"],
                id="an-older-daemon-sends-no-total",
            ),
            pytest.param(
                [_held("m", 1), _held("m", 1), _held("m", 1)],
                ["m"],
                id="a-message-in-place-of-lines",
            ),
        ],
    )
    def test_the_lines_printed(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        answers: list[dict[str, Any]],
        printed: list[str],
    ) -> None:
        self._follow(tmp_path, answers)
        shown = capsys.readouterr().out.splitlines()
        assert [line for line in shown if len(line) == 1 or "dropped" in line] == printed

    def test_the_count_is_for_the_first_answer_only(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        asked = self._follow(tmp_path, [_held("b", 9), _held("abcdef", 13)], count=1)
        assert [request["count"] for request in asked] == [1, None, None]
        shown = capsys.readouterr().out.splitlines()
        assert [line for line in shown if len(line) == 1] == list("bcdef")


def test_a_text_that_is_no_python_fills_no_info_line(caplog: pytest.LogCaptureFixture) -> None:
    """A program of another Python, or a cut one, is an everyday case nobody has to act on."""
    with caplog.at_level(logging.DEBUG):
        assert python_program_streams("print 'x' (") is None
    assert [record.levelno for record in caplog.records] == [logging.DEBUG]
