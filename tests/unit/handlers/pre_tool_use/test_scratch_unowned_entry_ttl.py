"""The write-time half of scratch by declared time limit (Plan 00665 DESIGN-scratch-ttl.md).

Every entry is ``ttl-<limit>/<unix>-<name>``, made by ``scratch new <name> --ttl <limit>``. A write
that would create a new first-level entry directly in the root, or a new entry in a ttl folder
without a valid stamp, is refused BY DEFAULT: the sweep can only age such a stray by ctime. A write
inside an entry that exists is never judged. A write into a session directory of an earlier UTC day
(a path an agent cached across midnight) is allowed with today's path named.
"""

from __future__ import annotations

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
_SID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
_TODAY = f"{_T0 - 3600}-s-20270115-{_SID}"
_YESTERDAY = f"{_T0 - 86400}-s-20270114-{_SID}"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    scratch = tmp_path / "untracked" / "scratch"
    for folder in ("ttl-1m", "ttl-5m", "ttl-60m", "ttl-24h"):
        (scratch / folder).mkdir(parents=True)
    (scratch / "ttl-5m" / f"{_T0 - 30}-probe").mkdir()
    (scratch / "ttl-24h" / _TODAY).mkdir()
    (scratch / "ttl-24h" / _YESTERDAY).mkdir()
    return scratch


def _handler() -> ScratchUnownedEntryHandler:
    handler = ScratchUnownedEntryHandler()
    handler._now = lambda: float(_T0)  # the clock seam the TTL guard reads
    return handler


def _write(path: Path) -> dict[str, Any]:
    return {
        "tool_name": "Write",
        "tool_input": {"file_path": str(path), "content": "x"},
        "session_id": _SID,
    }


class TestTheDefaultIsToRefuse:
    @pytest.mark.parametrize(
        "relative",
        ["loose.txt", "notes/a.txt", "s-20270115T080000Z-aaaaaaaa/a.txt", "ttl-7d/x/a.txt"],
    )
    def test_a_new_entry_outside_a_ttl_folder_is_denied(self, root: Path, relative: str) -> None:
        result = _handler().handle(_write(root / relative))

        assert result.decision == Decision.DENY
        assert "scratch new <name> --ttl" in (result.reason or "")

    @pytest.mark.parametrize(
        "name", ["notes", "123-short", "1800000000notes", "2800000000-far-future"]
    )
    def test_a_new_unstamped_entry_in_a_ttl_folder_is_denied(self, root: Path, name: str) -> None:
        result = _handler().handle(_write(root / "ttl-60m" / name / "a.txt"))

        assert result.decision == Decision.DENY

    def test_the_refusal_names_the_four_limits(self, root: Path) -> None:
        result = _handler().handle(_write(root / "loose.txt"))

        assert "1m, 5m, 60m, 24h" in (result.reason or "")


class TestWhatIsNeverJudged:
    def test_a_write_inside_an_existing_stamped_entry_is_allowed_silently(self, root: Path) -> None:
        result = _handler().handle(_write(root / "ttl-5m" / f"{_T0 - 30}-probe" / "out.txt"))

        assert result.decision == Decision.ALLOW
        assert result.context == []

    def test_a_new_stamped_entry_made_by_hand_is_allowed(self, root: Path) -> None:
        result = _handler().handle(_write(root / "ttl-60m" / f"{_T0}-by-hand" / "a.txt"))

        assert result.decision == Decision.ALLOW

    def test_a_write_inside_todays_session_directory_is_allowed_silently(self, root: Path) -> None:
        result = _handler().handle(_write(root / "ttl-24h" / _TODAY / "reply.txt"))

        assert result.decision == Decision.ALLOW
        assert result.context == []


class TestAPathCachedAcrossMidnight:
    def test_a_write_into_yesterdays_session_directory_is_allowed_with_todays_path(
        self, root: Path
    ) -> None:
        result = _handler().handle(_write(root / "ttl-24h" / _YESTERDAY / "reply.txt"))

        assert result.decision == Decision.ALLOW
        joined = " ".join(result.context)
        assert "earlier day" in joined
        assert "scratch new" in joined or str(root / "ttl-24h") in joined

    def test_a_re_created_directory_of_a_swept_day_is_denied(self, root: Path) -> None:
        # The sweep took the day before yesterday; writing there again would make a stamped
        # name that is already due, so it would be removed at the next sweep.
        gone = f"{_T0 - 2 * 86400}-s-20270113-{_SID}"

        result = _handler().handle(_write(root / "ttl-24h" / gone / "reply.txt"))

        assert result.decision == Decision.DENY
        assert "already past its limit" in (result.reason or "")


class TestAnEntryPastItsLimit:
    def test_a_write_inside_an_existing_entry_past_its_limit_is_allowed_with_advice(
        self, root: Path
    ) -> None:
        due = root / "ttl-5m" / f"{_T0 - 900}-old-probe"
        due.mkdir()

        result = _handler().handle(_write(due / "more.txt"))

        assert result.decision == Decision.ALLOW
        joined = " ".join(result.context)
        assert "past its limit" in joined
        assert "removed at the next sweep" in joined


def _bash(command: str, cwd: Path) -> dict[str, Any]:
    return {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(cwd),
        "session_id": _SID,
    }


class TestBashMakesEntriesToo:
    @pytest.mark.parametrize(
        "command",
        [
            "mkdir untracked/scratch/notes",
            "echo x > untracked/scratch/loose.txt",
            "mv old untracked/scratch/ttl-60m/old",
            "tee untracked/scratch/ttl-5m/unstamped/out.txt < in.txt",
        ],
    )
    def test_a_bash_command_making_a_stray_is_denied_naming_scratch_new(
        self, root: Path, command: str
    ) -> None:
        project = root.parent.parent

        result = _handler().handle(_bash(command, project))

        assert result.decision == Decision.DENY
        assert "scratch new <name> --ttl" in (result.reason or "")

    def test_a_bash_command_writing_inside_a_stamped_entry_is_allowed(self, root: Path) -> None:
        project = root.parent.parent
        command = f"echo x > untracked/scratch/ttl-5m/{_T0 - 30}-probe/out.txt"

        assert _handler().handle(_bash(command, project)).decision == Decision.ALLOW

    def test_a_command_the_scan_cannot_place_is_advised_never_denied(self, root: Path) -> None:
        project = root.parent.parent
        command = 'eval "$(printf %s mkdir) untracked/scratch/$NAME"'

        result = _handler().handle(_bash(command, project))

        assert result.decision == Decision.ALLOW
        assert any("could not tell where" in line for line in result.context)


class TestAMentionIsNotAWrite:
    """The could-not-tell advice is for a write the scan cannot place, never a mere mention."""

    @pytest.mark.parametrize(
        "command",
        [
            "teamchat reply '$x' <<< 'the file is untracked/scratch/x'",
            "grep -n foo untracked/scratch/x",
            "git log --grep untracked/scratch/x",
            "echo see untracked/scratch/x",
        ],
    )
    def test_a_command_that_only_names_scratch_gets_no_advice(
        self, root: Path, command: str
    ) -> None:
        result = _handler().handle(_bash(command, root.parent.parent))

        assert result.decision == Decision.ALLOW
        assert result.context == []

    def test_an_unresolvable_write_target_beside_a_scratch_path_is_advised(
        self, root: Path
    ) -> None:
        command = 'D=$(mktemp -d untracked/scratch/XXXX) && echo hi > "$D"/x'

        result = _handler().handle(_bash(command, root.parent.parent))

        assert result.decision == Decision.ALLOW
        assert any("could not tell where" in line for line in result.context)


class TestALiveSessionsOldDirectory:
    def test_a_new_file_inside_an_old_format_session_dir_is_allowed_silently(
        self, root: Path
    ) -> None:
        # The migration leaves a live session's own directory where it is until the session ends.
        old = root / "s-20270115T070000Z-aaaaaaaa"
        old.mkdir()

        result = _handler().handle(_write(old / "new-entry" / "a.txt"))

        assert result.decision == Decision.ALLOW
        assert result.context == []


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


@pytest.fixture
def checkouts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for key in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(key, "t")
    for key in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(key, "t@example.invalid")
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    (main / ".gitignore").write_text("untracked/\n", encoding="utf-8")
    _git(main, "add", ".gitignore")
    _git(main, "commit", "-q", "-m", "Initial commit")
    linked = tmp_path / "linked"
    _git(main, "worktree", "add", "-q", "-b", "wt", str(linked))
    return main, linked


class TestAWorktreesOwnScratch:
    def test_a_write_into_a_worktrees_own_scratch_is_denied_naming_the_main_path(
        self, checkouts: tuple[Path, Path]
    ) -> None:
        main, linked = checkouts
        write = _write(linked / "untracked" / "scratch" / "ttl-5m" / f"{_T0}-x" / "a.txt")
        write["cwd"] = str(linked)

        result = _handler().handle(write)

        assert result.decision == Decision.DENY
        assert str(main / "untracked" / "scratch") in (result.reason or "")

    def test_it_is_allowed_when_the_resolution_fell_back_to_that_worktree(
        self, checkouts: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _main, linked = checkouts
        own = linked / "untracked" / "scratch"
        monkeypatch.setattr(
            scratch_unowned_entry,
            "scratch_root_for",
            lambda _cwd, **_kw: (own, "the main tree cannot be written"),
            raising=False,
        )
        write = _write(own / "ttl-5m" / f"{_T0}-x" / "a.txt")
        write["cwd"] = str(linked)

        result = _handler().handle(write)

        assert result.decision == Decision.ALLOW
        assert any("the main tree cannot be written" in line for line in result.context)


class TestAnInternalError:
    def test_a_guard_that_cannot_judge_advises_and_allows(
        self, root: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def broken(_cwd: Path, **_kw: object) -> tuple[Path, str | None]:
            raise OSError("git is missing")

        monkeypatch.setattr(scratch_unowned_entry, "scratch_root_for", broken, raising=False)

        result = _handler().handle(_write(root / "loose.txt"))

        assert result.decision == Decision.ALLOW
        assert any("could not judge" in line for line in result.context)
