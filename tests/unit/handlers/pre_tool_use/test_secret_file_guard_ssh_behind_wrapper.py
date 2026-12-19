"""secret_file_guard: ssh behind a command wrapper keeps its remote `cd` remote (#848)."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.indexed_project import index_project

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import protected_file_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

# Assembled so this file never spells a protected name itself.
_P = "id_" + "rsa"
_PROJECT = "/tmp/proj"
_REMOTE = "/srv/seats/app1"


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A throwaway project the guard serves."""
    root = tmp_path.resolve()
    (root / "untracked" / "scratch").mkdir(parents=True)
    protected_file_index.reset_index_cache()
    monkeypatch.setattr(guard_module, "resolve_project_root", lambda: str(root))
    index_project(root, SecretFileGuardHandler()._patterns())
    yield root
    protected_file_index.reset_index_cache()


def _decision(command: str, cwd: str | None = None) -> Decision:
    hook_input: dict[str, Any] = {"tool_name": "Bash", "tool_input": {"command": command}}
    if cwd is not None:
        hook_input["cwd"] = cwd
    handler = SecretFileGuardHandler()
    if not handler.matches(hook_input):
        return Decision.ALLOW
    return handler.handle(hook_input).decision


_REMOTE_PART = f"ssh -o BatchMode=yes agent@box1 'cd {_REMOTE} && ls'"

# Each wrapper in shell_segmentation.COMMAND_WRAPPERS that a launch line uses,
# with its own flag grammar (a value flag, a positional operand, an assignment).
_WRAPPED = [
    f"timeout 200 {_REMOTE_PART}",
    f"timeout -k 5 200 {_REMOTE_PART}",
    f"timeout --signal=KILL 200 {_REMOTE_PART}",
    f"env FOO=1 {_REMOTE_PART}",
    f"env -u FOO {_REMOTE_PART}",
    f"nice -n 5 {_REMOTE_PART}",
    f"nohup {_REMOTE_PART}",
    f"stdbuf -oL {_REMOTE_PART}",
    f"timeout 60 nice -n 5 {_REMOTE_PART}",
    f"command {_REMOTE_PART}",
    # The issue's own launch line, with its redirections.
    f"timeout 200 ssh -o BatchMode=yes agent@box1 'cd {_REMOTE} && "
    f'CLAUDE_PROJECT_DIR={_REMOTE} bash -lic "ccy --teams --token prof1"\' '
    "< /dev/null > /tmp/proj/x.log 2>&1",
]


class TestSshBehindAWrapperStaysRemote:
    @pytest.mark.parametrize("command", _WRAPPED)
    def test_the_remote_cd_is_not_a_local_directory(self, command: str) -> None:
        assert list(sfm.effective_cwds(command, _PROJECT)) == [_PROJECT]

    @pytest.mark.parametrize("command", _WRAPPED)
    def test_the_command_is_allowed(self, command: str, project: Path) -> None:
        assert _decision(command.replace("/tmp/proj", str(project)), str(project)) == Decision.ALLOW

    def test_the_unwrapped_line_was_already_allowed(self, project: Path) -> None:
        assert _decision(_REMOTE_PART, str(project)) == Decision.ALLOW


class TestWhatStaysLocal:
    def test_env_chdir_before_ssh_is_still_a_local_move(self) -> None:
        cwds = sfm.effective_cwds(f"env -C /srv/local {_REMOTE_PART}", _PROJECT)
        assert "/srv/local" in cwds
        assert _REMOTE not in cwds

    @pytest.mark.parametrize(
        "command",
        [
            f"timeout 200 ssh box1 true && cd {_REMOTE} && cat x",
            f"timeout 200 ssh box1 true; cd {_REMOTE}",
            f'timeout 200 ssh box1 "$(cd {_REMOTE}; pwd)"',
        ],
    )
    def test_a_local_move_after_or_inside_a_substitution_is_still_a_move(
        self, command: str
    ) -> None:
        assert _REMOTE in sfm.effective_cwds(command, _PROJECT)

    def test_a_wrapper_around_a_local_command_is_unchanged(self) -> None:
        assert _REMOTE in sfm.effective_cwds(f"cd {_REMOTE} && timeout 5 cat x", _PROJECT)


class TestRemoteTextIsStillScanned:
    @pytest.mark.parametrize("wrapper", ["timeout 200", "env FOO=1", "nice -n 5", "nohup"])
    def test_a_protected_name_in_the_remote_text_is_denied(
        self, wrapper: str, project: Path
    ) -> None:
        assert _decision(f"{wrapper} ssh box1 'cat {_P}'", str(project)) == Decision.DENY
