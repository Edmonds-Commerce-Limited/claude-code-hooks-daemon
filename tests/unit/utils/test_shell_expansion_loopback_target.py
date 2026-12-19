"""Tests for ``is_loopback_ssh_target``: which ssh destinations run a command on this machine."""

from __future__ import annotations

import socket

import pytest

from claude_code_hooks_daemon.utils.shell_expansion import is_loopback_ssh_target


class TestIsLoopbackSshTarget:
    """A destination naming this machine is loopback; any other host is not."""

    @pytest.mark.parametrize(
        "target",
        [
            "localhost",
            "LOCALHOST",
            "user@localhost",
            "localhost:22",
            "127.0.0.1",
            "127.1.2.3",
            "root@127.0.0.1",
            "127.0.0.1:2222",
            "::1",
            "[::1]",
            "[::1]:22",
            "user@[::1]",
            "user@::1",
        ],
    )
    def test_loopback_names(self, target: str) -> None:
        assert is_loopback_ssh_target(target) is True

    @pytest.mark.parametrize(
        "target",
        ["example.com", "10.0.0.1", "box", "deploy@box", "128.0.0.1", "[2001:db8::1]:22", ""],
    )
    def test_other_hosts(self, target: str) -> None:
        assert is_loopback_ssh_target(target) is False

    def test_own_hostname_full_and_short(self) -> None:
        own = socket.gethostname()
        assert is_loopback_ssh_target(own) is True
        assert is_loopback_ssh_target(f"user@{own.upper()}") is True
        assert is_loopback_ssh_target(own.split(".", 1)[0]) is True
