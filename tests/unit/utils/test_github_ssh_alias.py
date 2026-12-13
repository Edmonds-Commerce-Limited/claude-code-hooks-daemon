"""The ssh host alias idiom ``github.com-<suffix>`` names GitHub itself (ledger N772)."""

from __future__ import annotations

import logging
import subprocess

import pytest

from claude_code_hooks_daemon.utils.github_ssh_alias import (
    resolve_ssh_config_host,
    resolve_ssh_host_alias,
    ssh_config_hostname,
)


class TestResolveSshHostAlias:
    @pytest.mark.parametrize(
        "host",
        ["github.com-lts", "github.com-work", "github.com-a.b_c-9", "github.com-X"],
    )
    def test_the_alias_idiom_names_github(self, host: str) -> None:
        assert resolve_ssh_host_alias(host) == "github.com"

    @pytest.mark.parametrize(
        "host",
        [
            "github.com",
            "ghe.example.com",
            "github.com-",
            "github.com-a+b",
            "github.com-a/b",
            "github.com-a:b",
            "github.com-a b",
            "xgithub.com-lts",
            "github.comx-lts",
            "github.org-lts",
            "gitlab.com-lts",
            "x.ssh.github.com",
            "ssh.github.com-lts",
            "github-work",
            "work",
            "",
        ],
    )
    def test_any_other_host_is_unchanged(self, host: str) -> None:
        assert resolve_ssh_host_alias(host) == host

    @pytest.mark.parametrize("host", ["GitHub.com-LTS", "GITHUB.COM-work", "GitHub.com"])
    def test_host_case_is_ignored_as_gh_ignores_it(self, host: str) -> None:
        assert resolve_ssh_host_alias(host) == "github.com"

    @pytest.mark.parametrize(
        ("host", "lowered"),
        [("GHE.Example.com", "ghe.example.com"), ("GitHub.com-", "github.com-")],
    )
    def test_any_other_host_is_only_lowercased(self, host: str, lowered: str) -> None:
        assert resolve_ssh_host_alias(host) == lowered

    @pytest.mark.parametrize("host", ["ssh.github.com", "SSH.GitHub.com"])
    def test_githubs_ssh_over_https_host_names_github(self, host: str) -> None:
        """GitHub documents ``ssh.github.com`` (port 443) as another door to github.com."""
        assert resolve_ssh_host_alias(host) == "github.com"


class TestResolveSshConfigHost:
    """An ssh config ``Host`` alias of any name is read from ``ssh -G`` (config only)."""

    def test_an_alias_whose_hostname_is_github_names_github(self) -> None:
        assert resolve_ssh_config_host("work", hostname_of=lambda _h: "github.com") == "github.com"

    def test_an_alias_whose_hostname_is_the_ssh_over_https_host_names_github(self) -> None:
        resolved = resolve_ssh_config_host("work", hostname_of=lambda _h: "ssh.github.com")
        assert resolved == "github.com"

    def test_an_alias_of_another_server_is_kept_as_written(self) -> None:
        resolved = resolve_ssh_config_host("Work", hostname_of=lambda _h: "git.example.com")
        assert resolved == "work"

    def test_an_unreadable_config_keeps_the_host(self) -> None:
        assert resolve_ssh_config_host("work", hostname_of=lambda _h: None) == "work"

    def test_a_hostname_that_is_itself_an_alias_idiom_is_not_github(self) -> None:
        resolved = resolve_ssh_config_host("work", hostname_of=lambda _h: "github.com-other")
        assert resolved == "work"

    def test_the_idiom_needs_no_lookup(self) -> None:
        def unexpected(_host: str) -> str | None:
            raise AssertionError("ssh -G must not run for the known idiom")

        assert resolve_ssh_config_host("github.com-lts", hostname_of=unexpected) == "github.com"

    def test_github_itself_needs_no_lookup(self) -> None:
        def unexpected(_host: str) -> str | None:
            raise AssertionError("ssh -G must not run for github.com")

        assert resolve_ssh_config_host("github.com", hostname_of=unexpected) == "github.com"


class TestSshConfigHostname:
    def test_a_missing_ssh_binary_reads_as_unknown(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def missing(*_args: object, **_kwargs: object) -> None:
            raise FileNotFoundError("ssh")

        monkeypatch.setattr(subprocess, "run", missing)
        assert ssh_config_hostname("work") is None

    def test_the_hostname_line_is_read_from_ssh_g_output(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fake(args: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            assert args[:2] == ["ssh", "-G"]
            assert args[-1] == "work"
            return subprocess.CompletedProcess(
                args, 0, stdout="user git\nhostname GitHub.com\nport 22\n", stderr=""
            )

        monkeypatch.setattr(subprocess, "run", fake)
        assert ssh_config_hostname("work") == "github.com"

    def test_a_timeout_reads_as_unknown(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def slow(args: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            raise subprocess.TimeoutExpired(args, 5)

        monkeypatch.setattr(subprocess, "run", slow)
        assert ssh_config_hostname("work") is None

    def test_output_with_no_hostname_line_reads_as_unknown(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fake(args: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(args, 0, stdout="user git\nport 22\n", stderr="")

        monkeypatch.setattr(subprocess, "run", fake)
        assert ssh_config_hostname("work") is None

    def test_a_failed_ssh_g_reads_as_unknown(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def fake(args: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(args, 255, stdout="", stderr="bad")

        monkeypatch.setattr(subprocess, "run", fake)
        assert ssh_config_hostname("work") is None

    def test_a_failed_ssh_g_is_logged_with_its_stderr(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        def fake(args: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(args, 255, stdout="", stderr="  Bad configuration\n")

        monkeypatch.setattr(subprocess, "run", fake)
        with caplog.at_level(logging.WARNING):
            assert ssh_config_hostname("work") is None
        assert "exited 255" in caplog.text
        assert "Bad configuration" in caplog.text
