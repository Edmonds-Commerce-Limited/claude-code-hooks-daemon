"""Tests for the shared binary-file heuristic used by the tree-walking QA checkers."""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils.binary_files import BINARY_SNIFF_BYTES, is_binary_file

#: A PNG signature plus an IHDR chunk header, whose zero length bytes are the NULs
#: a real PNG always carries within its first bytes.
_PNG_LIKE = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01"


class TestIsBinaryFile:
    def test_png_like_bytes_are_binary(self, tmp_path: Path) -> None:
        path = tmp_path / "logo.png"
        path.write_bytes(_PNG_LIKE)

        assert is_binary_file(path) is True

    def test_plain_text_is_not_binary(self, tmp_path: Path) -> None:
        path = tmp_path / "note.md"
        path.write_text("hello\n", encoding="utf-8")

        assert is_binary_file(path) is False

    def test_undecodable_text_without_nul_is_not_binary(self, tmp_path: Path) -> None:
        """Genuinely-text-but-undecodable files must still reach the reader."""
        path = tmp_path / "latin1.txt"
        path.write_bytes(b"caf\xe9\n")

        assert is_binary_file(path) is False

    def test_empty_file_is_not_binary(self, tmp_path: Path) -> None:
        path = tmp_path / "empty"
        path.write_bytes(b"")

        assert is_binary_file(path) is False

    def test_nul_beyond_the_sniffed_prefix_is_ignored(self, tmp_path: Path) -> None:
        path = tmp_path / "late-nul"
        path.write_bytes(b"a" * BINARY_SNIFF_BYTES + b"\x00")

        assert is_binary_file(path) is False

    def test_missing_file_raises(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            is_binary_file(tmp_path / "absent")
