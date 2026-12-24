"""Whatever stops the project link scan, the guard warns; what it does know is denied (#965).

The owner's rule for the secret guard is to warn, and never fail closed, on what it could
not judge. A directory nobody may list, a link that cannot be followed, a CDPATH entry only
the shell can expand and a broken index are as unknown as a scan that ran out of time. A
literal protected name, a link a listed directory shows to reach a protected file, and a
recursive read whose root is written out are known, so they stay denied.

Synthetic fixtures only; protected names are assembled so this file never spells one.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.evaluation_deadlines import lengthen_deadlines
from tests.indexed_project import index_project
from tests.not_judged import warning_for

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import (
    bounded_walk,
    link_index,
    path_exclusion,
    protected_file_index,
)
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

_PROTECTED = "id_" + "rsa"
#: More directories that hold a link than are resolved one by one.
_HOLDERS = sfm.LINK_DIRECTORY_CAP + 9
_MOVE = 'cd "$R"'
_REFUSED = "locked"

_CAUSES = [
    sfm._SCAN_UNLISTED,
    sfm._SCAN_UNCLASSIFIED,
    link_index._UNREADABLE,
    link_index._CORRUPT,
    link_index._UNLISTED,
    link_index._UNCLASSIFIED,
]


@pytest.fixture()
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A project with many link-holding directories; one link reaches a protected file."""
    project = tmp_path.resolve() / "proj"
    outside = tmp_path.resolve() / "outside"
    outside.mkdir()
    (outside / _PROTECTED).write_text("DUMMY\n")
    (project / "sub").mkdir(parents=True)
    (project / "sub" / "notes").write_text("plain\n")
    (project / "notes").write_text("plain\n")
    (project / "keys").mkdir()
    (project / "keys" / _PROTECTED).write_text("DUMMY\n")
    for number in range(_HOLDERS):
        holder = project / f"w{number:02}"
        holder.mkdir()
        (holder / "dl").symlink_to(project / "sub")
    (project / f"w{_HOLDERS - 1:02}" / "up").symlink_to(outside / _PROTECTED)
    (project / _REFUSED).mkdir()
    lengthen_deadlines(monkeypatch)
    monkeypatch.setattr(sfm, "_scan_from_index", lambda _root: None)
    protected_file_index.reset_index_cache()
    link_index.reset_link_indexes()
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(project)),
        patch.object(sfm, "resolve_project_root", return_value=str(project)),
        patch.object(path_exclusion, "resolve_project_root", return_value=str(project)),
    ):
        index_project(project, SecretFileGuardHandler()._patterns())
        yield project
    link_index.reset_link_indexes()
    protected_file_index.reset_index_cache()


def _judge(root: Path, command: str) -> tuple[Decision, str]:
    """The decision, and the reason of a deny or the advisory of an allow."""
    handler = SecretFileGuardHandler()
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(root),
    }
    if not handler.matches(hook_input):
        return Decision.ALLOW, ""
    result = handler.handle(hook_input)
    return result.decision, result.reason or " ".join(result.context or [])


def _stop_with(monkeypatch: pytest.MonkeyPatch, cause: str) -> None:
    walk = sfm._walk_project_links

    def stopped(root: str) -> bounded_walk.Bounded[sfm.LinkScan]:
        return bounded_walk.stopped(walk(root).value, cause)

    monkeypatch.setattr(sfm, "_walk_project_links", stopped)


@pytest.fixture()
def locked(root: Path) -> Iterator[Path]:
    """The project while one of its directories refuses to be listed."""
    real_scandir = os.scandir
    refused = str(root / _REFUSED)

    def scandir(path: Any = ".") -> Any:
        if str(path) == refused:
            raise PermissionError(13, "Permission denied", refused)
        return real_scandir(path)

    with patch.object(os, "scandir", side_effect=scandir):
        yield root


class TestEveryCauseWarns:
    @pytest.mark.parametrize("cause", _CAUSES)
    def test_a_word_after_the_move_is_allowed_and_the_cause_is_named(
        self, root: Path, monkeypatch: pytest.MonkeyPatch, cause: str
    ) -> None:
        _stop_with(monkeypatch, cause)
        decision, said = _judge(root, f"{_MOVE} && cat sub/notes")
        assert decision is Decision.ALLOW, said
        assert "`sub/notes`" in said
        assert cause in said

    @pytest.mark.parametrize("cause", _CAUSES)
    def test_a_recursive_read_after_the_move_is_allowed_and_the_cause_is_named(
        self, root: Path, monkeypatch: pytest.MonkeyPatch, cause: str
    ) -> None:
        _stop_with(monkeypatch, cause)
        decision, said = _judge(root, f"{_MOVE} && grep -r x .")
        assert decision is Decision.ALLOW, said
        assert cause in said

    @pytest.mark.parametrize("cause", _CAUSES)
    @pytest.mark.parametrize(
        "command",
        [
            f"{_MOVE} && cat {_PROTECTED}",
            f"{_MOVE} && cat sub/notes keys/{_PROTECTED}",
            _MOVE + " && grep -r x {root}",
            _MOVE + " && cat sub/notes; grep -r x {root}/keys",
        ],
    )
    def test_what_the_guard_does_know_is_still_denied(
        self, root: Path, monkeypatch: pytest.MonkeyPatch, cause: str, command: str
    ) -> None:
        _stop_with(monkeypatch, cause)
        assert _judge(root, command.format(root=root))[0] is Decision.DENY

    def test_a_cdpath_entry_only_the_shell_can_expand_warns(self, root: Path) -> None:
        decision, said = _judge(root, 'CDPATH="$P" cd w00 && cat sub/notes')
        assert decision is Decision.ALLOW, said
        assert sfm._CDPATH_UNEXPANDED in said


class TestADirectoryThatCannotBeListed:
    def test_the_command_is_allowed_and_the_directory_is_named(self, locked: Path) -> None:
        decision, said = _judge(locked, f"{_MOVE} && cat sub/notes")
        assert decision is Decision.ALLOW, said
        assert f"`{locked / _REFUSED}`" in said

    @pytest.mark.parametrize(
        "command",
        [
            'cd {root} && {{ date; echo "$(git -C "$X" rev-parse HEAD)"; bash w00/v.sh; }} > run.log',
            'git -C "$X" status',
            "cd ~/work && make",
            'cd "$PWD/sub" && date',
        ],
    )
    def test_a_command_with_a_computed_move_is_allowed(self, locked: Path, command: str) -> None:
        decision, said = _judge(locked, command.format(root=locked))
        assert decision is Decision.ALLOW, said

    def test_the_name_of_a_command_is_no_word_to_warn_about(self, locked: Path) -> None:
        _, said = _judge(locked, 'cd "$R" && date')
        assert "`cd`" not in said
        assert "`date`" not in said

    @pytest.mark.parametrize("word", ["up", "u*"])
    def test_a_link_another_directory_shows_is_still_denied(self, root: Path, word: str) -> None:
        """The directory refuses its listing after the scan: the others are judged in full."""
        cwds = sfm.effective_cwds(f"{_MOVE} && cat {word}", str(root))
        assert cwds.overflowed
        cwds._listings[cwds._existing[0]] = None
        assert cwds.unlisted == cwds._existing[0]
        found = sfm._overflow_mention(word, cwds, SecretFileGuardHandler()._patterns(), str(root))
        assert found is not None

    def test_a_word_the_other_directories_clear_names_the_refusing_one(self, root: Path) -> None:
        cwds = sfm.effective_cwds(f"{_MOVE} && cat sub/other", str(root))
        cwds._listings[cwds._existing[0]] = None
        with pytest.raises(sfm.UnscannedWithCauseError) as raised:
            sfm._overflow_mention(
                "sub/other", cwds, SecretFileGuardHandler()._patterns(), str(root)
            )
        assert cwds._existing[0] in raised.value.why


class TestARecursiveReadOfAVariable:
    """The value is resolved when the command shows it, and warned about when nothing can."""

    @pytest.mark.parametrize(
        "command",
        [
            'd=$(npm root -g); grep -rn Word "$d"',
            'd="$(go list -m example.org/mod)"; grep -rn Word "$d/pkg"',
            "bash -c 'set -euo pipefail; d=$(npm root -g); grep -rn Word \"$d\"'",
        ],
    )
    def test_the_output_of_another_command_warns_and_names_the_variable(
        self, root: Path, command: str
    ) -> None:
        decision, said = _judge(root, command)
        assert decision is Decision.ALLOW, said
        assert "`$d" in said

    @pytest.mark.parametrize(
        "command",
        [
            "bash -c 'set -euo pipefail; d={root}/sub; grep -rn Word \"$d\"'",
            "bash -c 'for d in sub w00; do grep -rn Word \"$d\"; done'",
        ],
    )
    def test_a_known_harmless_value_in_a_nested_program_is_allowed(
        self, root: Path, command: str
    ) -> None:
        assert _judge(root, command.format(root=root)) == (Decision.ALLOW, "")

    @pytest.mark.parametrize(
        "command",
        [
            "bash -c 'd={root}/keys; grep -rn Word \"$d\"'",
            "bash -c 'for d in sub keys; do grep -rn Word \"$d\"; done'",
            'd=$(npm root -g); grep -rn Word "$d" keys',
            f'd=$(npm root -g); grep -rn Word "$d"; cat keys/{_PROTECTED}',
            'd=$(npm root -g); cat "$d/x"; grep -rn Word',
        ],
    )
    def test_a_read_that_is_known_is_still_denied(self, root: Path, command: str) -> None:
        assert _judge(root, command.replace("{root}", str(root)))[0] is Decision.DENY

    @pytest.mark.parametrize(
        "command",
        [
            'd=$(echo keys); grep -rn Word "$d"',
            'd=$(npm root -g); d=keys; grep -rn Word "$d"',
            'd=$(npm root -g); grep -rn Word "$d/../keys"',
            'd=$(git rev-parse --show-toplevel); grep -rn Word "$d"',
            'd=$(npm root); grep -rn Word "$d"',
            'd=$(npm root -g)"/.."; grep -rn Word "$d"',
            'export GOPATH=$PWD/keys; d=$(go env GOPATH); grep -rn Word "$d"',
            "d=$(go env GOROOT); grep -rn Word $d",
            'd=$(go env GOROOT); grep -rn Word "$d{root}"',
            'd=$(go env GOROOT); grep -rn Word "${d}{root}/keys"',
            'd=$(go env GOROOT); grep -rn Word "$d/."',
        ],
    )
    def test_a_read_only_the_shell_can_place_warns(self, root: Path, command: str) -> None:
        """GitHub #1075: whatever command gives the value, it is the same doubt."""
        warning_for(
            SecretFileGuardHandler(),
            {
                "tool_name": "Bash",
                "tool_input": {"command": command.replace("{root}", str(root))},
                "cwd": str(root),
            },
        )
