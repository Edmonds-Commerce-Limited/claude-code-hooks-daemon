"""An ssh override git runs is honoured when it is plain ``ssh`` with options (GitHub #909).

A deploy key set as ``core.sshCommand = ssh -i <key> -o IdentitiesOnly=yes`` still reaches
the host ``ssh -G`` resolves with those options, so the host proof reads it with them.
Anything the proof cannot see through (a wrapper program, shell syntax, a variable, a
destination or remote command in the override) stays refused, with the reason.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.utils.github_ssh_alias import (
    RefusedHost,
    resolve_ssh_host_for_proof,
)
from tests.support.git_fixtures import run_git

_CONFIG = "Host github.com-work\n  HostName github.com\n"
_DEPLOY_KEY = "ssh -i /k/deploy_key -o IdentitiesOnly=yes"
#: The ssh the proof itself runs; an override naming this file by path is plain ssh.
_PATH_SSH = shutil.which("ssh") or "/usr/bin/ssh"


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


def _resolve(repo: Path, config: Path, host: str) -> str:
    """The proven host, or ``refused: <reason>`` for a refusal."""
    proof = resolve_ssh_host_for_proof(host, directory=repo, ssh_config_file=config)
    if isinstance(proof, RefusedHost):
        return f"refused: {proof.reason}"
    return proof.host


def _ssh_argv(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Record every ``ssh`` argv while still running the real ``ssh -G``."""
    seen: list[list[str]] = []
    real_run = subprocess.run

    def recording(argv: list[str], *args: Any, **kwargs: Any) -> Any:
        if argv[0] == "ssh":
            seen.append(list(argv))
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", recording)
    return seen


class TestAPlainSshOverrideIsHonoured:
    def test_a_deploy_key_core_ssh_command_proves_github(self, repo: Path, config: Path) -> None:
        run_git(repo, "config", "core.sshCommand", _DEPLOY_KEY)
        assert _resolve(repo, config, "github.com") == "github.com"

    def test_the_override_options_reach_ssh_g(
        self, repo: Path, config: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        run_git(repo, "config", "core.sshCommand", _DEPLOY_KEY)
        seen = _ssh_argv(monkeypatch)
        _resolve(repo, config, "github.com-work")
        # The override's answer, then the baseline without it for the proxy comparison.
        assert len(seen) == 2
        assert "-i" not in seen[1]
        argv = seen[0]
        assert argv[-2:] == ["--", "github.com-work"]
        assert "-G" in argv
        assert argv[argv.index("-i") + 1] == "/k/deploy_key"
        assert argv[argv.index("-o") + 1] == "IdentitiesOnly=yes"

    def test_a_hostname_option_in_the_override_is_the_host_reached(
        self, repo: Path, config: Path
    ) -> None:
        run_git(repo, "config", "core.sshCommand", "ssh -i k -o HostName=other.example.test")
        assert _resolve(repo, config, "github.com") == "other.example.test"

    def test_an_absolute_path_to_the_ssh_on_path_is_ssh(self, repo: Path, config: Path) -> None:
        run_git(repo, "config", "core.sshCommand", f"{_PATH_SSH} -i /k/deploy_key")
        assert _resolve(repo, config, "github.com-work") == "github.com"

    @pytest.mark.parametrize("command", ["ssh -o ProxyCommand=none", "ssh -oProxyJump=none"])
    def test_a_proxy_set_to_none_is_accepted(self, repo: Path, config: Path, command: str) -> None:
        run_git(repo, "config", "core.sshCommand", command)
        assert _resolve(repo, config, "github.com") == "github.com"

    def test_a_tilde_word_is_expanded_as_the_shell_would(
        self, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        home = tmp_path / "home"
        home.mkdir()
        (home / "cfg").write_text("Host github.com-tilde\n  HostName github.com\n", "utf-8")
        monkeypatch.setenv("HOME", str(home))
        run_git(repo, "config", "core.sshCommand", "ssh -F ~/cfg")
        proof = resolve_ssh_host_for_proof("github.com-tilde", directory=repo)
        assert not isinstance(proof, RefusedHost), proof
        assert proof.host == "github.com"

    @pytest.mark.parametrize("command", ["ssh -v", "ssh -vT", "ssh -oIdentitiesOnly=yes -4"])
    def test_flag_clusters_and_attached_values_are_options(
        self, repo: Path, config: Path, command: str
    ) -> None:
        run_git(repo, "config", "core.sshCommand", command)
        assert _resolve(repo, config, "github.com") == "github.com"

    def test_git_ssh_command_follows_the_same_rule(
        self, repo: Path, config: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GIT_SSH_COMMAND", _DEPLOY_KEY)
        assert _resolve(repo, config, "github.com-work") == "github.com"

    def test_git_ssh_naming_ssh_itself_is_ssh(
        self, repo: Path, config: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GIT_SSH", _PATH_SSH)
        assert _resolve(repo, config, "github.com") == "github.com"

    def test_git_ssh_command_outranks_core_ssh_command(
        self, repo: Path, config: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        run_git(repo, "config", "core.sshCommand", "/usr/local/bin/wrapper")
        monkeypatch.setenv("GIT_SSH_COMMAND", _DEPLOY_KEY)
        assert _resolve(repo, config, "github.com") == "github.com"


class TestAnOverrideThatCannotBeSeenThroughIsRefused:
    @pytest.mark.parametrize(
        ("command", "reason"),
        [
            ("/usr/local/bin/myssh -i k", "runs /usr/local/bin/myssh, not ssh"),
            ("ssh -i k; curl x", "holds shell syntax"),
            ("ssh -i $KEY", "holds shell syntax"),
            ("ssh -i k `id`", "holds shell syntax"),
            ("ssh -i 'k", "cannot be split into words"),
            ("ssh git@host", "names a destination or a command"),
            ("ssh -i", "ends without the value of -i"),
            ("ssh -o ProxyCommand=nc\\ x\\ 22", "sets ProxyCommand"),
            ("ssh -oProxyCommand=nc\\ x\\ 22", "sets ProxyCommand"),
            ("ssh -o ProxyJump=jump.example.test", "sets a jump host"),
            ("ssh -J jump.example.test", "sets a jump host"),
            ("/opt/elsewhere/ssh -i k", "runs /opt/elsewhere/ssh, which is not the ssh on PATH"),
            ('ssh -o "ProxyCommand\tnc x 22"', "changes the proxy ssh connects through"),
            ('ssh -o " ProxyCommand=nc x 22"', "changes the proxy ssh connects through"),
            ('ssh -o "ProxyJump\tjump.example.test"', "changes the proxy ssh connects through"),
            ("", "is empty"),
        ],
    )
    def test_core_ssh_command_refuses_with_the_reason(
        self, repo: Path, config: Path, command: str, reason: str
    ) -> None:
        run_git(repo, "config", "core.sshCommand", command)
        result = _resolve(repo, config, "github.com")
        assert result.startswith("refused: core.sshCommand ")
        assert reason in result

    def test_git_ssh_naming_a_wrapper_refuses(
        self, repo: Path, config: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GIT_SSH", "/usr/local/bin/wrapper")
        result = _resolve(repo, config, "github.com")
        assert result.startswith("refused: GIT_SSH ")
        assert "runs /usr/local/bin/wrapper, not ssh" in result

    def test_git_ssh_command_with_shell_syntax_refuses(
        self, repo: Path, config: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GIT_SSH_COMMAND", "ssh -i k | tee x")
        assert "refused: GIT_SSH_COMMAND holds shell syntax" in _resolve(repo, config, "github.com")

    def test_a_proxy_in_a_config_named_by_the_override_refuses(
        self, repo: Path, config: Path, tmp_path: Path
    ) -> None:
        proxied = tmp_path / "proxied_config"
        proxied.write_text("Host *\n  ProxyCommand nc relay.example.test 22\n", "utf-8")
        run_git(repo, "config", "core.sshCommand", f"ssh -F {proxied}")
        result = _resolve(repo, config, "github.com")
        assert result == "refused: core.sshCommand changes the proxy ssh connects through"

    def test_a_refused_override_runs_no_ssh(
        self, repo: Path, config: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        run_git(repo, "config", "core.sshCommand", "/usr/local/bin/myssh")
        seen = _ssh_argv(monkeypatch)
        _resolve(repo, config, "github.com")
        assert seen == []
