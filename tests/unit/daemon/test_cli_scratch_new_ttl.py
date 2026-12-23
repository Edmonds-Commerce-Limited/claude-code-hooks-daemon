"""``scratch new <name> --ttl <limit>``: the only way in (Plan 00665 DESIGN-scratch-ttl.md section 2).

The limit is required, there is no default, and the entry is made in the MAIN checkout's scratch
whichever checkout the command runs in.
"""

from __future__ import annotations

import argparse
import datetime
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.daemon.cli import build_parser, cmd_scratch_new

_T0 = 1_800_000_000
_SID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"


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


def _run(root: Path, cwd: Path, **values: object) -> int:
    args = argparse.Namespace(
        name="notes",
        ttl=None,
        ttl_hours=None,
        purpose=None,
        plan=None,
        project_root=root,
    )
    for key, value in values.items():
        setattr(args, key, value)
    return cmd_scratch_new(
        args,
        environ={"CLAUDE_CODE_SESSION_ID": _SID},
        cwd=cwd,
        now=lambda: datetime.datetime.fromtimestamp(_T0, datetime.UTC),
    )


class TestTheLimitIsRequired:
    def test_without_a_limit_it_is_refused_and_the_refusal_lists_the_four(
        self, checkouts: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
    ) -> None:
        main, _linked = checkouts

        assert _run(main, main) == 1

        err = capsys.readouterr().err
        assert "--ttl" in err
        assert "1m, 5m, 60m, 24h" in err
        assert not (main / "untracked" / "scratch" / "ttl-24h").exists()

    def test_an_unknown_limit_is_refused(
        self, checkouts: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
    ) -> None:
        main, _linked = checkouts

        assert _run(main, main, ttl="7d") == 1
        assert "1m, 5m, 60m, 24h" in capsys.readouterr().err


class TestTheEntry:
    def test_it_prints_the_absolute_stamped_path_in_the_folder_of_its_limit(
        self, checkouts: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
    ) -> None:
        main, _linked = checkouts

        assert _run(main, main, ttl="60m") == 0

        printed = Path(capsys.readouterr().out.strip())
        assert printed == main / "untracked" / "scratch" / "ttl-60m" / f"{_T0}-notes"
        assert printed.is_dir()

    def test_from_a_linked_worktree_it_is_made_in_the_main_checkouts_scratch(
        self, checkouts: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
    ) -> None:
        main, linked = checkouts

        assert _run(linked, linked, ttl="5m") == 0

        printed = Path(capsys.readouterr().out.strip())
        assert printed == main / "untracked" / "scratch" / "ttl-5m" / f"{_T0}-notes"
        assert not (linked / "untracked" / "scratch").exists()

    def test_from_a_subdirectory_of_a_linked_worktree_it_is_still_the_main_scratch(
        self, checkouts: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
    ) -> None:
        main, linked = checkouts
        deep = linked / "src" / "pkg"
        deep.mkdir(parents=True)

        assert _run(linked, deep, ttl="5m") == 0

        printed = Path(capsys.readouterr().out.strip())
        assert printed == main / "untracked" / "scratch" / "ttl-5m" / f"{_T0}-notes"

    def test_from_outside_any_checkout_it_is_the_project_roots_scratch(
        self, checkouts: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        # Never untracked/scratch under whatever directory the command was run from.
        main, _linked = checkouts
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()

        assert _run(main, elsewhere, ttl="5m") == 0

        printed = Path(capsys.readouterr().out.strip())
        assert printed == main / "untracked" / "scratch" / "ttl-5m" / f"{_T0}-notes"
        assert not (elsewhere / "untracked").exists()

    def test_with_neither_cwd_nor_project_root_in_a_checkout_nothing_is_made(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        nowhere = tmp_path / "nowhere"
        nowhere.mkdir()
        loose = tmp_path / "loose-root"
        loose.mkdir()

        assert _run(loose, nowhere, ttl="5m") != 0

        err = capsys.readouterr().err
        assert str(nowhere) in err
        assert str(loose) in err
        assert not (nowhere / "untracked").exists()
        assert not (loose / "untracked").exists()


class TestTheRetiredOptions:
    @pytest.mark.parametrize("option", [{"purpose": "a note"}, {"plan": "00665"}])
    def test_purpose_and_plan_are_said_to_be_unrecorded(
        self,
        checkouts: tuple[Path, Path],
        capsys: pytest.CaptureFixture[str],
        option: dict[str, str],
    ) -> None:
        main, _linked = checkouts

        assert _run(main, main, ttl="5m", **option) == 0

        assert (
            "--purpose/--plan are no longer recorded and will be refused in the next release"
            in capsys.readouterr().err
        )

    def test_without_them_nothing_is_said(
        self, checkouts: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
    ) -> None:
        main, _linked = checkouts

        assert _run(main, main, ttl="5m") == 0

        assert capsys.readouterr().err == ""


class TestTheParser:
    @pytest.mark.parametrize(
        "argv",
        [
            ["scratch", "new", "notes", "--ttl", "5m"],
            ["scratch", "new", "notes", "--ttl=5m"],
        ],
    )
    def test_both_spellings_of_the_limit_parse(self, argv: list[str]) -> None:
        assert build_parser().parse_args(argv).ttl == "5m"

    def test_a_repeated_limit_is_refused(self, capsys: pytest.CaptureFixture[str]) -> None:
        with pytest.raises(SystemExit):
            build_parser().parse_args(["scratch", "new", "notes", "--ttl", "5m", "--ttl", "24h"])

        # Refused for being given twice, not for being an unknown option.
        err = capsys.readouterr().err
        assert "unrecognized" not in err
        assert "--ttl is given more than once" in err

    def test_the_old_hours_option_is_gone(self) -> None:
        with pytest.raises(SystemExit):
            build_parser().parse_args(["scratch", "new", "notes", "--ttl-hours", "48"])
