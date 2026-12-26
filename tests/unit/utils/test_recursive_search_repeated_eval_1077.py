"""Repeated ``eval`` prefixes are looked into once, not once a prefix (GitHub #1077)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.utils import recursive_search


def _splits(command: str) -> int:
    """How many texts the look into ``command`` splits into statements."""
    with patch.object(
        recursive_search, "command_segments", wraps=recursive_search.command_segments
    ) as split:
        assert recursive_search._could_read(command) is False
    return split.call_count


def test_the_work_does_not_grow_with_the_prefixes() -> None:
    assert _splits("eval " * 80 + "true") == _splits("eval " * 10 + "true")


def test_nor_does_the_walk_that_follows_a_move(tmp_path: Path) -> None:
    def splits(count: int) -> int:
        with patch.object(
            recursive_search, "command_segments", wraps=recursive_search.command_segments
        ) as split:
            recursive_search.search_reads("eval " * count + "true; grep -r x .", str(tmp_path))
        return split.call_count

    assert splits(80) == splits(20)


@pytest.mark.parametrize("count", [1, 3, 20])
def test_a_move_behind_any_number_of_prefixes_is_followed(count: int, tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    reads = recursive_search.search_reads("eval " * count + "cd sub; grep -r x .", str(tmp_path))
    assert reads == recursive_search.search_reads("cd sub; grep -r x .", str(tmp_path))


@pytest.mark.parametrize("count", [1, 2, 3, 20])
@pytest.mark.parametrize(
    "tail",
    [
        "grep -r x .",
        "'grep -r x .'",
        "true; grep -r x .",
        "bash -c 'grep -r x .'",
        "'eval \"grep -r x .\"'",
    ],
)
def test_a_reader_behind_any_number_of_prefixes_is_seen(count: int, tail: str) -> None:
    assert recursive_search._could_read("eval " * count + tail) is True


@pytest.mark.parametrize("command", ["eval", "eval eval", "eval eval true", "eval eval 'echo $x'"])
def test_a_harmless_body_stays_harmless(command: str) -> None:
    assert recursive_search._could_read(command) is False


def test_the_read_itself_is_still_found(tmp_path: Path) -> None:
    assert recursive_search.search_reads("eval eval grep -r x .", str(tmp_path))
