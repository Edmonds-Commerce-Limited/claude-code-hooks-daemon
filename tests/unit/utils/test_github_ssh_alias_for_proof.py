"""The host an ssh remote really reaches, for the gh delete-route proof (fail closed)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.utils.github_ssh_alias import (
    RefusedHost,
    resolve_ssh_host_for_proof,
)
from tests.support.git_fixtures import run_git

_CONFIG = (
    "Host github.com-work\n  HostName github.com\n"
    "Host github.com-evil\n  HostName evil.example.test\n"
    "Host ghe-alias\n  HostName ghe.example.test\n"
    "Host over443\n  HostName ssh.github.com\n  Port 443\n"
    "Host ssh.github.com\n  HostName other.example.test\n"
)


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GIT_SSH_COMMAND", raising=False)
    monkeypatch.delenv("GIT_SSH", raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    run_git(root, "init", "--initial-branch=main")
    return root


@pytest.fixture
def config(tmp_path: Path) -> Path:
    path = tmp_path / "ssh_config"
    path.write_text(_CONFIG, encoding="utf-8")
    return path


def _resolve(repo: Path | None, config: Path, host: str) -> str:
    """The proven host, or ``refused: <reason>`` for a refusal."""
    proof = resolve_ssh_host_for_proof(host, directory=repo, ssh_config_file=config)
    if isinstance(proof, RefusedHost):
        return f"refused: {proof.reason}"
    return proof.host


class TestResolvesFromTheSshConfig:
    def test_an_alias_whose_hostname_is_github_is_github(self, repo: Path, config: Path) -> None:
        assert _resolve(repo, config, "github.com-work") == "github.com"

    def test_an_alias_whose_hostname_differs_is_that_host(self, repo: Path, config: Path) -> None:
        assert _resolve(repo, config, "github.com-evil") == "evil.example.test"

    def test_an_enterprise_alias_is_the_enterprise_host(self, repo: Path, config: Path) -> None:
        assert _resolve(repo, config, "ghe-alias") == "ghe.example.test"

    def test_the_https_port_address_of_github_is_github(self, repo: Path, config: Path) -> None:
        assert _resolve(repo, config, "over443") == "github.com"

    def test_the_host_name_alone_is_not_trusted(self, repo: Path, config: Path) -> None:
        assert _resolve(repo, config, "ssh.github.com") == "other.example.test"

    def test_a_host_with_no_config_entry_is_itself(self, repo: Path, config: Path) -> None:
        assert _resolve(repo, config, "GitHub.com") == "github.com"


class TestRefusesWhatItCannotJudge:
    def test_a_core_ssh_command_wrapper_refuses(self, repo: Path, config: Path) -> None:
        run_git(repo, "config", "core.sshCommand", "/opt/bin/wrapper -v")
        assert _resolve(repo, config, "github.com") == (
            "refused: core.sshCommand runs /opt/bin/wrapper, not ssh"
        )

    @pytest.mark.parametrize("variable", ["GIT_SSH_COMMAND", "GIT_SSH"])
    def test_an_ssh_wrapper_in_the_environment_refuses(
        self, repo: Path, config: Path, monkeypatch: pytest.MonkeyPatch, variable: str
    ) -> None:
        monkeypatch.setenv(variable, "/opt/bin/wrapper")
        assert _resolve(repo, config, "github.com") == (
            f"refused: {variable} runs /opt/bin/wrapper, not ssh"
        )

    def test_an_unknown_repository_refuses(self, config: Path) -> None:
        assert "repository is unknown" in _resolve(None, config, "github.com")

    def test_a_missing_ssh_refuses(
        self, repo: Path, config: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real_run = subprocess.run

        def fake(argv: list[str], *args: Any, **kwargs: Any) -> Any:
            if argv[0] == "ssh":
                raise FileNotFoundError("ssh")
            return real_run(argv, *args, **kwargs)

        monkeypatch.setattr(subprocess, "run", fake)
        assert _resolve(repo, config, "github.com") == (
            "refused: ssh could not be run (FileNotFoundError)"
        )

    def test_a_timed_out_ssh_refuses(
        self, repo: Path, config: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real_run = subprocess.run

        def fake(argv: list[str], *args: Any, **kwargs: Any) -> Any:
            if argv[0] == "ssh":
                raise subprocess.TimeoutExpired(argv, 5)
            return real_run(argv, *args, **kwargs)

        monkeypatch.setattr(subprocess, "run", fake)
        assert _resolve(repo, config, "github.com") == "refused: ssh -G timed out"

    @pytest.mark.parametrize("stdout", ["", "hostname \nport 22\n", "hostname a\nport x\n"])
    def test_an_unparseable_answer_refuses(
        self, repo: Path, config: Path, monkeypatch: pytest.MonkeyPatch, stdout: str
    ) -> None:
        real_run = subprocess.run

        def fake(argv: list[str], *args: Any, **kwargs: Any) -> Any:
            if argv[0] == "ssh":
                return subprocess.CompletedProcess(argv, 0, stdout=stdout, stderr="")
            return real_run(argv, *args, **kwargs)

        monkeypatch.setattr(subprocess, "run", fake)
        assert _resolve(repo, config, "github.com") == (
            "refused: ssh -G gave no readable hostname and port"
        )

    def test_a_failing_ssh_refuses(
        self, repo: Path, config: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real_run = subprocess.run

        def fake(argv: list[str], *args: Any, **kwargs: Any) -> Any:
            if argv[0] == "ssh":
                return subprocess.CompletedProcess(argv, 255, stdout="", stderr="bad")
            return real_run(argv, *args, **kwargs)

        monkeypatch.setattr(subprocess, "run", fake)
        assert _resolve(repo, config, "github.com") == "refused: ssh -G exited 255"

    @pytest.mark.parametrize("host", ["", "-oProxyCommand=x"])
    def test_a_host_that_is_not_a_plain_name_refuses(
        self, repo: Path, config: Path, host: str
    ) -> None:
        assert _resolve(repo, config, host) == "refused: not a plain host name"
