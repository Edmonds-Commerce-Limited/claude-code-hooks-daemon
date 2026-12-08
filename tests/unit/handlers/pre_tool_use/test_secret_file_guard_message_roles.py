"""Plan 00651 Phase 2, fault A of #478: a protected name only in MESSAGE data.

A protected name that appears only as text posted to a teamchat message verb on
stdin, or as a git commit/tag message or a gh issue/pr body, is not a mention.
Everything else stays judged. A false allow here leaks a secret, so the bypass
shapes are pinned first and the allowed shapes second.

Synthetic fixtures only; names are assembled so this file never spells one.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.indexed_project import index_project

from claude_code_hooks_daemon.constants.tools import ToolName
from claude_code_hooks_daemon.core import Decision, GatingResult
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import link_index, path_exclusion, protected_file_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm
from claude_code_hooks_daemon.utils.shell_snapshot import reset_snapshot_cache

_PROTECTED_NAME = "app" + ".sec" + "ret"
_NAME = "vault/" + _PROTECTED_NAME


@dataclass(frozen=True)
class Project:
    root: Path
    vault: Path


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Project]:
    base = tmp_path.resolve()
    (base / "home").mkdir()
    config = base / "claude-config"
    config.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    root = base / "proj"
    vault = root / "vault"
    vault.mkdir(parents=True)
    (vault / _PROTECTED_NAME).write_bytes(b"DUMMY\n")
    monkeypatch.chdir("/")
    monkeypatch.setenv("HOME", str(base / "home"))
    reset_snapshot_cache()
    protected_file_index.reset_index_cache()
    link_index.reset_link_indexes()
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(root)),
        patch.object(sfm, "resolve_project_root", return_value=str(root)),
        patch.object(path_exclusion, "resolve_project_root", return_value=str(root)),
    ):
        index_project(root, SecretFileGuardHandler()._patterns())
        link_index.prewarm(str(root))
        link_index.wait_for_link_index(60.0)
        yield Project(root=root, vault=vault)
    link_index.reset_link_indexes()
    protected_file_index.reset_index_cache()
    reset_snapshot_cache()


def _bash(command: str, cwd: Path) -> GatingResult:
    handler = SecretFileGuardHandler()
    hook_input: dict[str, Any] = {
        "tool_name": ToolName.BASH,
        "tool_input": {"command": command},
        "cwd": str(cwd),
    }
    if not handler.matches(hook_input):
        return GatingResult(decision=Decision.ALLOW)
    return handler.handle(hook_input)


_DENIED: tuple[str, ...] = (
    # A teamchat named by path, or behind a wrapper that is not timeout/nice/nohup.
    f"printf 'see {_NAME}' | /tmp/teamchat say --to lead",
    f"printf 'see {_NAME}' | ./teamchat say --to lead",
    f"printf 'see {_NAME}' | /tmp/nice teamchat say --to lead",
    f"printf 'see {_NAME}' | env teamchat say --to lead",
    f"printf 'see {_NAME}' | sudo teamchat say --to lead",
    f"printf 'see {_NAME}' | command teamchat say --to lead",
    # A redirect is a read; a producer that reads the file reads it.
    f"teamchat say --to lead < {_NAME}",
    f"cat {_NAME} | teamchat say --to lead",
    f"cat {_NAME} | timeout 30 teamchat say --to lead",
    # An expansion inside the message runs.
    f'printf "$(cat {_NAME})" | teamchat say --to lead',
    f'printf "`cat {_NAME}`" | teamchat say --to lead',
    f'git commit -m "$(cat {_NAME})"',
    f'gh issue comment 1 --body "$(cat {_NAME})"',
    # The text is run: shell, eval, xargs, or a later stage.
    f"printf 'cat {_NAME}' | teamchat say --to lead | bash",
    f"printf 'cat {_NAME}' | teamchat say --to lead | xargs sh -c",
    f"printf 'cat {_NAME}' | bash",
    f"bash -c \"printf 'x' | teamchat say; cat {_NAME}\"",
    f"bash -c 'cat {_NAME}'",
    f"eval 'cat {_NAME}'; printf 'x' | teamchat say",
    f"printf 'cat {_NAME}' | xargs -I{{}} sh -c {{}}",
    f"printf 'x' | teamchat say --to lead; cat {_NAME}",
    f"printf 'x' | teamchat say --to lead && cat {_NAME}",
    # A file redirect on the producer or the sink.
    f"printf 'cat {_NAME}' > run.sh; printf 'x' | teamchat say; bash run.sh",
    f"printf 'see {_NAME}' | teamchat say > out.txt",
    f"printf 'see {_NAME}' > {_NAME}",
    # Unquoted heredoc whose body substitutes.
    f"teamchat say <<EOF\n$(cat {_NAME})\nEOF",
    f"teamchat say <<EOF\n`cat {_NAME}`\nEOF",
    # A teamchat word that is a path stays a file operand.
    f"printf 'x' | teamchat say --ref path:o/r@a:{_NAME}",
    f"printf 'x' | teamchat say --to {_NAME}",
    # A verb that is not a message verb.
    f"printf 'see {_NAME}' | teamchat run --plain",
    # git/gh: the file flags read, operands are files, other flags are not messages.
    f"git commit -F {_NAME}",
    f"git commit -m x {_NAME}",
    f"git add {_NAME}",
    f"git -C vault commit -m x && cat {_NAME}",
    f"git commit --template {_NAME}",
    f"gh issue comment 1 --body-file {_NAME}",
    f"gh issue comment 1 -F {_NAME}",
    f"gh issue comment 1 --body x {_NAME}",
    f"gh api repos/o/r --field body=@{_NAME}",
    # A stored message read back and run.
    f"git commit -m 'cat {_NAME}' && git log -1 --format=%B | python3",
    f"git commit -m 'cat {_NAME}' && git log -1 --format=%B | sh",
    f"gh issue comment 1 --body 'cat {_NAME}' && git log -1 --format=%B | bash",
    # A flag's value is not a flag; a title or notes text is not a body.
    f"gh release create -n -n '{_NAME}'",
    f"gh issue create -t -t '{_NAME}'",
    f"gh issue create --title x --title '{_NAME}'",
    f"gh release create v1 {_NAME}",
    # `-m` consumed as another option's value: the quoted word is a pathspec.
    f"git commit -Fm '{_NAME}'",
    f"git commit -tm '{_NAME}'",
    f"git commit --template -m '{_NAME}'",
    f"git commit --author -m '{_NAME}'",
    f"git commit -C -m '{_NAME}'",
    f"git commit --cleanup -m '{_NAME}'",
    # `--squash` takes a commit on `git commit` (only `git merge --squash` has no value).
    f"git commit --squash -m '{_NAME}'",
    f"git commit -c -m '{_NAME}'",
    f"git commit --reuse-message -m '{_NAME}'",
    f"git commit -S -m '{_NAME}'",
    f"git tag -u -m '{_NAME}' v1",
    f"git tag -F -m '{_NAME}' v1",
    f"git tag -fm -m '{_NAME}' v1",
    f"git merge -s -m '{_NAME}' topic",
    f"git merge -X -m '{_NAME}' topic",
    f"git commit --frobnicate -m '{_NAME}'",
    # Nothing after `--` is an option.
    f"git commit -- -m '{_NAME}'",
    f"git tag -- -m '{_NAME}'",
    # A gh flag that takes a value takes `-b` / `--body` as that value.
    f"gh issue comment 1 --repo -b '{_NAME}'",
    f"gh issue comment 1 -R --body '{_NAME}'",
    f"gh issue create -t -b '{_NAME}'",
    f"gh issue create --title --body '{_NAME}'",
    f"gh issue create -F -b '{_NAME}'",
    f"gh issue create --label -b '{_NAME}'",
    f"gh issue create --frobnicate -b '{_NAME}'",
    f"gh issue create -- -b '{_NAME}'",
    # Unparseable input is judged as written.
    f"git commit -m 'see {_NAME}' 'unterminated",
    # Printed text is still a mention (Plan 00651 Decision 1).
    f"echo '{_NAME}'",
    f"printf '{_NAME}'",
    f"printf '{_NAME}' | cat",
    # A message verb that is part of a longer pipeline is not relaxed.
    f"printf 'see {_NAME}' | teamchat say | cat",
    # Plain reads, as before.
    f"cat {_NAME}",
    f"grep x {_NAME}",
)

_ALLOWED: tuple[str, ...] = (
    f"printf 'see {_NAME} for the reason' | teamchat say --to lead",
    f"printf '%s\\n' 'headline' 'see {_NAME}' | timeout 30 teamchat reply ev1 2>&1",
    f"printf 'see {_NAME}' | nice teamchat report && echo sent",
    f"printf 'see {_NAME}' | nohup teamchat thread Q3 >/dev/null 2>&1",
    f'printf "see {_NAME}" | teamchat ask-human --for owner',
    f"git commit -m 'Do not read {_NAME}'",
    f'git commit -m "Do not read {_NAME}"',
    f"git commit -am 'Do not read {_NAME}'",
    f"git tag -m 'see {_NAME}' v1",
    f"gh issue comment 1 --body 'the file {_NAME} is protected'",
    f"gh pr create --title t -b 'the file {_NAME} is protected'",
)


class TestMessageDataIsNotAMention:
    @pytest.mark.parametrize("command", _DENIED)
    def test_bypass_shape_is_denied(self, project: Project, command: str) -> None:
        assert _bash(command, project.root).decision == Decision.DENY

    @pytest.mark.parametrize("command", _ALLOWED)
    def test_message_only_shape_is_allowed(self, project: Project, command: str) -> None:
        assert _bash(command, project.root).decision == Decision.ALLOW
