"""`acceptance-fixture`: the sanctioned way to set up a guard's acceptance fixture (#1000).

A guard's acceptance test can need a fixture the guard itself refuses to let an
agent create through the Bash tool. `secret_file_guard`'s vault tests write a file
whose name matches a protected glob, and the guard denies that `printf ... > path`.
The fixture verb performs a playbook block's declared setup or cleanup in Python,
under four conditions set when the route was approved:

1. the content comes only from the tracked playbook block, never the command line;
2. it refuses any path outside the acceptance root, any symlinked target, and any
   command outside the vetted shape list;
3. the guard's docs name it as the one sanctioned route;
4. it is reviewed as a security change.

These tests pin conditions 1 and 2.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.constants.paths import ProjectPath
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.daemon.acceptance_fixture import (
    FixtureRefusedError,
    find_block,
    run_fixture,
)

_TITLE = "some_guard - needs a fixture"


def _block(
    setup: list[str],
    cleanup: list[str] | None = None,
    title: str = _TITLE,
    source: str = "library",
) -> dict[str, Any]:
    return {
        "title": title,
        "source": source,
        "setup_commands": setup,
        "cleanup_commands": cleanup if cleanup is not None else [],
    }


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    return root


def _acceptance(project: Path) -> Path:
    return project / ProjectPath.ACCEPTANCE_DIR


class TestFindingTheBlock:
    def test_finds_the_block_with_that_exact_title(self) -> None:
        wanted = _block(["mkdir -p untracked/acceptance/a"])
        assert find_block([_block([], title="other"), wanted], _TITLE) is wanted

    def test_an_unknown_title_is_refused(self) -> None:
        with pytest.raises(FixtureRefusedError, match="no acceptance test"):
            find_block([_block([])], "nope")

    def test_a_title_two_blocks_share_is_refused(self) -> None:
        with pytest.raises(FixtureRefusedError, match="2 acceptance tests"):
            find_block([_block([]), _block([])], _TITLE)


class TestTheContentComesFromTheBlock:
    def test_setup_writes_exactly_what_the_block_declares(self, project: Path) -> None:
        block = _block(
            [
                "mkdir -p untracked/acceptance/g",
                "printf 'line one\\nline two\\n' > untracked/acceptance/g/f.txt",
            ]
        )
        done = run_fixture(block, "setup", project)
        target = _acceptance(project) / "g" / "f.txt"
        assert target.read_text() == "line one\nline two\n"
        assert len(done) == 2

    def test_cleanup_removes_what_setup_made(self, project: Path) -> None:
        block = _block(
            ["mkdir -p untracked/acceptance/g", "printf 'x' > untracked/acceptance/g/f"],
            ["rm -rf untracked/acceptance/g"],
        )
        run_fixture(block, "setup", project)
        run_fixture(block, "cleanup", project)
        assert not (_acceptance(project) / "g").exists()

    def test_a_block_with_nothing_to_do_says_so(self, project: Path) -> None:
        with pytest.raises(FixtureRefusedError, match="declares no setup"):
            run_fixture(_block([]), "setup", project)

    def test_only_setup_and_cleanup_are_phases(self, project: Path) -> None:
        with pytest.raises(FixtureRefusedError, match="phase"):
            run_fixture(_block(["mkdir -p untracked/acceptance/a"]), "command", project)


class TestItActsOnlyInsideTheAcceptanceRoot:
    @pytest.mark.parametrize(
        "command",
        [
            "printf 'x' > untracked/elsewhere/f",
            "printf 'x' > untracked/acceptance/../escaped",
            "mkdir -p /tmp/outside-the-project",
            "rm -rf untracked",
        ],
    )
    def test_a_path_outside_is_refused(self, project: Path, command: str) -> None:
        with pytest.raises(FixtureRefusedError, match="outside"):
            run_fixture(_block([command]), "setup", project)
        assert not (project / "untracked" / "elsewhere").exists()
        assert not (project / "untracked" / "escaped").exists()

    @pytest.mark.parametrize(
        "command",
        [
            "cp /etc/hostname untracked/acceptance/f",
            "printf 'x' >> untracked/acceptance/f",
            "mkdir -p untracked/acceptance/a && rm -rf /",
            "printf 'x' > untracked/acceptance/f; rm -rf /",
            "bash -c 'printf x > untracked/acceptance/f'",
        ],
    )
    def test_a_command_outside_the_vetted_shapes_is_refused(
        self, project: Path, command: str
    ) -> None:
        with pytest.raises(FixtureRefusedError, match="not one the harness will run"):
            run_fixture(_block([command]), "setup", project)

    def test_nothing_runs_when_any_command_is_refused(self, project: Path) -> None:
        block = _block(["mkdir -p untracked/acceptance/first", "cp a untracked/acceptance/b"])
        with pytest.raises(FixtureRefusedError):
            run_fixture(block, "setup", project)
        assert not (_acceptance(project) / "first").exists()


class TestItRefusesASymlinkedTarget:
    def test_a_symlinked_acceptance_root(self, project: Path, tmp_path: Path) -> None:
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        (project / "untracked").mkdir()
        _acceptance(project).symlink_to(elsewhere, target_is_directory=True)
        with pytest.raises(FixtureRefusedError):
            run_fixture(_block(["printf 'x' > untracked/acceptance/f"]), "setup", project)
        assert not (elsewhere / "f").exists()

    def test_a_symlinked_directory_above_the_root(self, project: Path, tmp_path: Path) -> None:
        elsewhere = tmp_path / "elsewhere-untracked"
        (elsewhere / "acceptance").mkdir(parents=True)
        (project / "untracked").symlink_to(elsewhere, target_is_directory=True)
        with pytest.raises(FixtureRefusedError, match="symlink"):
            run_fixture(_block(["printf 'x' > untracked/acceptance/f"]), "setup", project)
        assert not (elsewhere / "acceptance" / "f").exists()

    def test_a_symlinked_directory_inside_the_root(self, project: Path) -> None:
        real = _acceptance(project) / "real"
        real.mkdir(parents=True)
        (_acceptance(project) / "link").symlink_to(real, target_is_directory=True)
        with pytest.raises(FixtureRefusedError, match="symlink"):
            run_fixture(_block(["printf 'x' > untracked/acceptance/link/f"]), "setup", project)
        assert not (real / "f").exists()

    def test_a_symlinked_file_is_not_written_through(self, project: Path) -> None:
        _acceptance(project).mkdir(parents=True)
        victim = _acceptance(project) / "victim"
        victim.write_text("original")
        (_acceptance(project) / "f").symlink_to(victim)
        with pytest.raises(FixtureRefusedError, match="symlink"):
            run_fixture(_block(["printf 'x' > untracked/acceptance/f"]), "setup", project)
        assert victim.read_text() == "original"

    def test_a_symlinked_cleanup_target_is_not_removed_through(self, project: Path) -> None:
        keep = _acceptance(project) / "keep"
        keep.mkdir(parents=True)
        (keep / "inside").write_text("kept")
        (_acceptance(project) / "g").symlink_to(keep, target_is_directory=True)
        with pytest.raises(FixtureRefusedError, match="symlink"):
            run_fixture(_block([], ["rm -rf untracked/acceptance/g"]), "cleanup", project)
        assert (keep / "inside").read_text() == "kept"

    def test_a_symlink_that_appears_is_still_not_followed_on_write(self, project: Path) -> None:
        # O_NOFOLLOW is the backstop when the target becomes a symlink after the check.
        _acceptance(project).mkdir(parents=True)
        victim = _acceptance(project) / "victim"
        victim.write_text("original")
        (_acceptance(project) / "f").symlink_to(victim)
        flags = os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW
        with pytest.raises(OSError):
            os.open(_acceptance(project) / "f", flags)
        assert victim.read_text() == "original"


class TestALinkSwappedInAfterTheCheckIsNotFollowed:
    """Both checks passed, then a directory became a symlink: the action itself must refuse.

    The race is staged by replacing the last check with one that plants the link,
    after `vet_probe_commands` has already resolved the path as inside. Only the
    action's own descriptor walk then stands between the fixture and the link.
    """

    @pytest.fixture
    def swapped(self, project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        from claude_code_hooks_daemon.daemon import acceptance_fixture

        outside = tmp_path / "outside"
        (outside / "keep").mkdir(parents=True)
        (outside / "keep" / "inside").write_text("kept")
        _acceptance(project).mkdir(parents=True)
        link = _acceptance(project) / "g"

        def plant_the_link(*_: object) -> None:
            if not link.is_symlink():
                link.symlink_to(outside, target_is_directory=True)

        monkeypatch.setattr(acceptance_fixture, "_refuse_unsafe_path", plant_the_link)
        return outside

    def test_a_write(self, project: Path, swapped: Path) -> None:
        with pytest.raises(FixtureRefusedError):
            run_fixture(_block(["printf 'x' > untracked/acceptance/g/f"]), "setup", project)
        assert not (swapped / "f").exists()

    def test_a_mkdir(self, project: Path, swapped: Path) -> None:
        with pytest.raises(FixtureRefusedError):
            run_fixture(_block(["mkdir -p untracked/acceptance/g/new"]), "setup", project)
        assert not (swapped / "new").exists()

    def test_a_remove(self, project: Path, swapped: Path) -> None:
        with pytest.raises(FixtureRefusedError):
            run_fixture(_block([], ["rm -rf untracked/acceptance/g/keep"]), "cleanup", project)
        assert (swapped / "keep" / "inside").read_text() == "kept"


class TestOnlyABuiltInHandlersBlockRuns:
    """A project handler or plugin is agent-writable, so its block is never performed.

    Otherwise an agent could declare its own acceptance test, with its own title and
    ``printf`` content, and have this verb write it (reviewer finding on #1000).
    """

    @pytest.mark.parametrize("source", ["project", "plugin", "cli", ""])
    def test_a_block_from_anywhere_else_is_refused(self, project: Path, source: str) -> None:
        block = _block(["printf 'chosen' > untracked/acceptance/f"], source=source)
        with pytest.raises(FixtureRefusedError, match="built-in"):
            run_fixture(block, "setup", project)
        assert not (_acceptance(project) / "f").exists()

    def test_a_block_with_no_source_is_refused(self, project: Path) -> None:
        block = _block(["printf 'chosen' > untracked/acceptance/f"])
        del block["source"]
        with pytest.raises(FixtureRefusedError, match="built-in"):
            run_fixture(block, "setup", project)
        assert not (_acceptance(project) / "f").exists()


class TestAWriteNeverLandsInAnExistingInode:
    """``O_NOFOLLOW`` stops a symlink only; a hard link or a FIFO is an ordinary entry."""

    def test_a_hard_link_to_a_file_outside_is_left_untouched(
        self, project: Path, tmp_path: Path
    ) -> None:
        precious = tmp_path / "precious.txt"
        precious.write_text("original")
        _acceptance(project).mkdir(parents=True)
        os.link(precious, _acceptance(project) / "x.txt")

        run_fixture(_block(["printf 'FIXTURE' > untracked/acceptance/x.txt"]), "setup", project)

        assert precious.read_text() == "original"
        assert (_acceptance(project) / "x.txt").read_text() == "FIXTURE"

    def test_a_fifo_at_the_target_is_refused_without_blocking(self, project: Path) -> None:
        import threading

        _acceptance(project).mkdir(parents=True)
        os.mkfifo(_acceptance(project) / "p")
        outcome: list[BaseException | None] = []

        def attempt() -> None:
            try:
                run_fixture(_block(["printf 'x' > untracked/acceptance/p"]), "setup", project)
            except FixtureRefusedError as exc:
                outcome.append(exc)
            else:
                outcome.append(None)

        worker = threading.Thread(target=attempt, daemon=True)
        worker.start()
        worker.join(timeout=Timeout.FILE_LOCK)
        if worker.is_alive():
            # Unblock the stuck open so the daemon thread can finish, then fail.
            reader = os.open(_acceptance(project) / "p", os.O_RDONLY | os.O_NONBLOCK)
            os.close(reader)
            pytest.fail("the write blocked on a FIFO")
        assert isinstance(outcome[0], FixtureRefusedError)
        assert "not a regular file" in str(outcome[0])

    def test_a_directory_at_the_target_is_refused(self, project: Path) -> None:
        (_acceptance(project) / "d").mkdir(parents=True)
        with pytest.raises(FixtureRefusedError, match="not a regular file"):
            run_fixture(_block(["printf 'x' > untracked/acceptance/d"]), "setup", project)
        assert (_acceptance(project) / "d").is_dir()

    def test_a_hard_link_planted_after_the_check_is_left_untouched(
        self, project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon.daemon import acceptance_fixture

        precious = tmp_path / "precious.txt"
        precious.write_text("original")
        _acceptance(project).mkdir(parents=True)
        target = _acceptance(project) / "x.txt"

        def plant_the_link(*_: object) -> None:
            if not target.exists():
                os.link(precious, target)

        monkeypatch.setattr(acceptance_fixture, "_refuse_unsafe_path", plant_the_link)
        run_fixture(_block(["printf 'FIXTURE' > untracked/acceptance/x.txt"]), "setup", project)
        assert precious.read_text() == "original"


class TestTheVaultFixturesItExistsFor:
    """The two secret_file_guard tests that GitHub #1000 found an agent could not set up."""

    @pytest.mark.parametrize("which", ["encrypted vault file", "decrypted in place"])
    def test_the_real_setup_vets_and_writes(self, project: Path, which: str) -> None:
        from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
            SecretFileGuardHandler,
        )

        [test] = [t for t in SecretFileGuardHandler().get_acceptance_tests() if which in t.title]
        block = _block(test.setup_commands or [], test.cleanup_commands or [], test.title)
        written = run_fixture(block, "setup", project)
        assert written, "the setup wrote nothing"
        assert all(_acceptance(project) in Path(p).parents for p in written)
        run_fixture(block, "cleanup", project)
