"""The stray-entry guard reads a Bash write where the command's own ``cd`` leaves it (Plan 00665).

A relative target lands in the directory the shell is in, not in the one the session started in. A
guard that ignored the ``cd`` refused a write into a valid entry for every session working in a
subfolder or a worktree, and missed a stray made after moving into scratch.
"""

from __future__ import annotations

import dataclasses
import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import scratch_unowned_entry
from claude_code_hooks_daemon.handlers.pre_tool_use.scratch_unowned_entry import (
    ScratchUnownedEntryHandler,
)

_T0 = 1_800_000_000  # 2027-01-15T08:00:00Z
_ENTRY = f"untracked/scratch/ttl-60m/{_T0 - 30}-work"
_VALID = f"{_ENTRY}/out.txt"
_STRAY = "untracked/scratch/loose.txt"
_TOPLEVEL = '"$(git rev-parse --show-toplevel)"'


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A git checkout with a subfolder and one valid scratch entry."""
    root = tmp_path / "project"
    (root / "src" / "deep").mkdir(parents=True)
    (root / _ENTRY).mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    return root


def _bash_input(command: str, cwd: Path) -> dict[str, Any]:
    return {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(cwd),
        "session_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
    }


def _judge(command: str, cwd: Path, root: Path) -> tuple[Decision, str, list[str]]:
    handler = ScratchUnownedEntryHandler()
    handler._now = lambda: float(_T0)
    result = handler.handle(_bash_input(command.replace("{ROOT}", str(root)), cwd))
    return result.decision, result.reason or "", list(result.context)


class TestAValidEntryReachedThroughACd:
    @pytest.mark.parametrize(
        "command",
        [
            f"cd {{ROOT}} && echo x > {_VALID}",
            f"cd {_TOPLEVEL} && echo x > {_VALID}",
            f"cd .. && echo x > {_VALID}",
            f"cd .. && cp README.md {_VALID}",
            f"cd .. && echo x | tee {_VALID}",
            f'D={{ROOT}}; cd "$D" && echo x > {_VALID}',
            f"pushd .. && echo x > {_VALID}",
            f"(cd .. && echo x > {_VALID})",
            f"cd .. && cat > {_VALID} <<'EOF'\nx\nEOF",
            f"cd deep && echo x > ../../{_VALID}",
        ],
    )
    def test_it_is_allowed_silently_from_a_subfolder(self, project: Path, command: str) -> None:
        decision, reason, context = _judge(command, project / "src", project)

        assert (decision, reason, context) == (Decision.ALLOW, "", [])


class TestAStrayReachedThroughACd:
    @pytest.mark.parametrize(
        "command",
        [
            f"cd {{ROOT}} && echo x > {_STRAY}",
            f"cd {_TOPLEVEL} && echo x > {_STRAY}",
            f"cd .. && cp README.md {_STRAY}",
            f"cd deep && echo x > ../../{_STRAY}",
            "cd ../untracked/scratch && echo x > loose.txt",
            f"cd .. && cat > {_STRAY} <<'EOF'\nx\nEOF",
        ],
    )
    def test_it_is_denied(self, project: Path, command: str) -> None:
        decision, reason, _context = _judge(command, project / "src", project)

        assert decision == Decision.DENY
        assert str(project / _STRAY) in reason

    def test_a_write_before_the_cd_is_read_where_the_session_is(self, project: Path) -> None:
        decision, reason, _context = _judge(f"echo x > {_STRAY} && cd src", project, project)

        assert decision == Decision.DENY
        assert str(project / _STRAY) in reason

    def test_an_absolute_target_does_not_depend_on_the_cd(self, project: Path) -> None:
        command = f'cd "$SOMEWHERE" && echo x > {{ROOT}}/{_STRAY}'

        assert _judge(command, project / "src", project)[0] == Decision.DENY


class TestACdThatDoesNotSettleThePlace:
    def test_a_cd_nobody_can_place_is_advised_never_denied(self, project: Path) -> None:
        decision, _reason, context = _judge(
            f'cd "$SOMEWHERE" && echo x > {_STRAY}', project, project
        )

        assert decision == Decision.ALLOW
        assert any("could not tell where" in line for line in context)

    def test_it_is_advised_when_only_one_of_the_places_makes_a_stray(self, project: Path) -> None:
        decision, _reason, context = _judge(
            f"cd nowhere || cd ..; echo x > {_VALID}", project / "src", project
        )

        assert decision == Decision.ALLOW
        assert any("could not tell where" in line for line in context)

    def test_it_is_denied_when_every_place_makes_a_stray(self, project: Path) -> None:
        command = f"cd ..; echo x > {_STRAY}"

        assert _judge(command, project / "src", project)[0] == Decision.DENY

    def test_an_unplaceable_cd_without_a_scratch_write_gets_no_advice(self, project: Path) -> None:
        decision, _reason, context = _judge('cd "$SOMEWHERE" && echo x > out.txt', project, project)

        assert (decision, context) == (Decision.ALLOW, [])


class TestAGroupsRedirectIsOpenedBeforeItsCd:
    @pytest.mark.parametrize(
        "command",
        [
            f"{{ cd /tmp && true; }} > {_STRAY}",
            f"if true; then cd /tmp && true; fi > {_STRAY}",
            f"case x in x) cd /tmp;; esac > {_STRAY}",
            f"{{ cd /tmp; }} | cat > {_STRAY}",
            f"( cd /tmp ) | cat > {_STRAY}",
            f"f() {{ cd /tmp; }}; echo x > {_STRAY}",
            f"echo hi | cd /tmp && echo x > {_STRAY}",
        ],
    )
    def test_the_stray_is_denied_where_the_group_began(self, project: Path, command: str) -> None:
        decision, reason, _context = _judge(command, project, project)

        assert decision == Decision.DENY
        assert str(project / _STRAY) in reason

    def test_a_valid_entry_is_allowed_there(self, project: Path) -> None:
        command = f"{{ cd /tmp && true; }} > {_VALID}"

        assert _judge(command, project, project) == (Decision.ALLOW, "", [])


class TestADirectoryMadeAfterACd:
    @pytest.mark.parametrize("target", ["{ROOT}", _TOPLEVEL, ".."])
    def test_a_valid_entry_is_allowed_silently(self, project: Path, target: str) -> None:
        command = f"cd {target} && mkdir -p untracked/scratch/ttl-60m/{_T0 - 10}-new/deep"

        assert _judge(command, project / "src", project) == (Decision.ALLOW, "", [])

    @pytest.mark.parametrize("target", ["{ROOT}", _TOPLEVEL, ".."])
    def test_a_stray_is_denied(self, project: Path, target: str) -> None:
        command = f"cd {target} && mkdir -p untracked/scratch/made"

        assert _judge(command, project / "src", project)[0] == Decision.DENY


class TestMovingIntoScratch:
    def test_a_write_inside_an_existing_entry_is_allowed(self, project: Path) -> None:
        (project / "untracked" / "scratch" / "old").mkdir()

        for entry in ("untracked/scratch/old", _ENTRY):
            command = f"cd {entry} && echo x > f.txt"
            assert _judge(command, project, project) == (Decision.ALLOW, "", [])

    @pytest.mark.parametrize("joined", [" && ", "; "])
    def test_an_entry_the_same_command_makes_is_allowed(self, project: Path, joined: str) -> None:
        entry = f"untracked/scratch/ttl-5m/{_T0 - 5}-now"
        command = joined.join([f"mkdir -p {entry}", f"cd {entry}", "echo x > f.txt"])

        assert _judge(command, project, project) == (Decision.ALLOW, "", [])


class TestAScratchBelowASubfolder:
    def test_it_is_denied_even_with_a_valid_stamp(self, project: Path) -> None:
        command = f"cd src && echo x > {_VALID}"

        assert _judge(command, project, project)[0] == Decision.DENY

    def test_the_advice_says_the_sweep_never_cleans_it(self, project: Path) -> None:
        _decision, _reason, context = _judge(
            f'cd "$SOMEWHERE" && echo x > {_VALID}', project, project
        )

        assert any("never one made below a subfolder" in line for line in context)


class TestASettledMove:
    @pytest.mark.parametrize("after", ["; ", "\n", " || exit 1; "])
    def test_a_valid_entry_after_a_cd_to_a_real_folder_is_allowed_silently(
        self, project: Path, after: str
    ) -> None:
        command = f"cd {{ROOT}}{after}echo x > {_VALID}"

        assert _judge(command, project / "src", project) == (Decision.ALLOW, "", [])

    def test_a_folder_that_cannot_be_looked_at_is_not_settled(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real = Path.is_dir

        def closed(path: Path, **kwargs: Any) -> bool:
            if path == project:
                raise PermissionError(13, "Permission denied", str(path))
            return real(path, **kwargs)

        monkeypatch.setattr(Path, "is_dir", closed)

        decision, _reason, context = _judge(
            f"cd {{ROOT}}; echo x > {_VALID}", project / "src", project
        )

        assert decision == Decision.ALLOW
        assert any("could not tell where" in line for line in context)


class TestNothingDisappears:
    def test_a_nested_shell_is_read_after_the_cd(self, project: Path) -> None:
        stray = f"cd .. && bash -c 'echo x > {_STRAY}'"
        valid = f"cd .. && bash -c 'echo x > {_VALID}'"

        assert _judge(stray, project / "src", project)[0] == Decision.DENY
        assert _judge(valid, project / "src", project) == (Decision.ALLOW, "", [])

    def test_a_write_no_step_accounts_for_is_advised(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real = scratch_unowned_entry.simple_commands

        def without_redirects(command: str, *, bodies_follow_cd: bool = False) -> list[Any]:
            steps = real(command, bodies_follow_cd=bodies_follow_cd)
            return [dataclasses.replace(step, redirects=()) for step in steps]

        monkeypatch.setattr(scratch_unowned_entry, "simple_commands", without_redirects)

        decision, _reason, context = _judge(f"cd src && echo x > {_STRAY}", project, project)

        assert decision == Decision.ALLOW
        assert any("could not tell where" in line for line in context)

    def test_a_command_the_scan_cannot_read_is_advised(self, project: Path) -> None:
        command = f"cd src && echo 'open > {_STRAY}"

        decision, _reason, context = _judge(command, project, project)

        assert decision == Decision.ALLOW
        assert any("could not tell where" in line for line in context)


class TestOneCallIsJudgedOnce:
    def test_handle_uses_the_verdict_matches_reached(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        handler = ScratchUnownedEntryHandler()
        calls: list[object] = []
        real = handler._verdict

        def counted(hook_input: dict[str, Any]) -> Any:
            calls.append(hook_input)
            return real(hook_input)

        monkeypatch.setattr(handler, "_verdict", counted)
        handler._now = lambda: float(_T0)
        first = _bash_input(f"echo x > {_STRAY}", project)
        second = _bash_input(f"echo x > {_VALID}", project)

        assert handler.matches(first)
        assert handler.handle(first).decision == Decision.DENY
        assert len(calls) == 1
        assert handler.matches(first)
        assert handler.handle(second).decision == Decision.ALLOW
        assert len(calls) == 3
