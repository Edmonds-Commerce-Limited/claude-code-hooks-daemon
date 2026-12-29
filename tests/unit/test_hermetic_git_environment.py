"""The suite must not be able to see the developer's git identity (Plan 00252 A).

Seven tests across Plans 00245 and 00248 took their git premise from ambient
configuration — a global ``user.name``/``user.email`` on the developer's machine
that a CI runner does not have — and so went red on a fresh runner and green
locally. Each was fixed by hand; nothing stopped the eighth. The guard in
``tests/conftest.py`` (``hermetic_git_environment``) removes the premise from
every test process instead, and this file is that guard's own test: it asserts
what a test can observe of git's ambient configuration, which must be nothing.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from tests.conftest import (
    HERMETIC_GIT_EMAIL,
    HERMETIC_GIT_NAME,
)
from tests.support.git_trace import git_version, upkeep_in


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
        timeout=Timeout.GIT_COMMIT,
    )


class TestNoAmbientConfigIsRead:
    def test_global_config_is_a_file_under_a_temp_dir_with_the_one_setting(
        self, tmp_path: Path
    ) -> None:
        global_config = Path(os.environ["GIT_CONFIG_GLOBAL"])
        assert global_config.is_file()
        assert not global_config.is_relative_to(Path.home())
        assert _git(tmp_path, "config", "--global", "--list").stdout == "maintenance.auto=false\n"

    def test_system_config_is_not_consulted(self, tmp_path: Path) -> None:
        assert os.environ["GIT_CONFIG_NOSYSTEM"] == "1"
        system_config = Path(os.environ["GIT_CONFIG_SYSTEM"])
        assert system_config.is_file()
        assert system_config.read_text(encoding="utf-8") == ""
        assert _git(tmp_path, "config", "--system", "--list").stdout == ""


class TestDeveloperIdentityIsInvisible:
    """``user.name`` is what the seven failures read; it must resolve to nothing."""

    def test_no_user_name_outside_a_repo(self, tmp_path: Path) -> None:
        result = _git(tmp_path, "config", "--get", "user.name")
        assert result.returncode == 1, result.stderr
        assert result.stdout == ""

    def test_no_user_name_or_email_in_a_fresh_repo(self, tmp_path: Path) -> None:
        assert _git(tmp_path, "init", "-q").returncode == 0
        for key in ("user.name", "user.email"):
            result = _git(tmp_path, "config", "--get", key)
            assert result.returncode == 1, (key, result.stderr)
            assert result.stdout == ""

    def test_home_gitconfig_is_not_what_git_reads(self, tmp_path: Path) -> None:
        # ``--show-origin`` names the file each value came from; nothing may
        # come from anywhere under HOME, whatever the developer keeps there.
        result = _git(tmp_path, "config", "--list", "--show-origin")
        home = str(Path.home())
        origins = [line.split("\t", 1)[0] for line in result.stdout.splitlines()]
        assert not [o for o in origins if o.startswith(f"file:{home}")], origins


class TestFixedIdentityIsSupplied:
    """Neutralising the premise must not replace one silent dependency with a crash.

    ``tmp_git_repo`` and the hand-rolled helpers all set a local identity, but
    the guard's job is to make the environment agree with CI, and a CI runner
    with no identity at all cannot commit. The fixed identity is pinned as
    ``GIT_AUTHOR_*``/``GIT_COMMITTER_*`` so every process agrees on it.
    """

    def test_env_carries_the_fixed_identity(self) -> None:
        assert os.environ["GIT_AUTHOR_NAME"] == HERMETIC_GIT_NAME
        assert os.environ["GIT_AUTHOR_EMAIL"] == HERMETIC_GIT_EMAIL
        assert os.environ["GIT_COMMITTER_NAME"] == HERMETIC_GIT_NAME
        assert os.environ["GIT_COMMITTER_EMAIL"] == HERMETIC_GIT_EMAIL

    def test_commit_in_fresh_repo_is_authored_by_the_fixed_identity(self, tmp_path: Path) -> None:
        assert _git(tmp_path, "init", "-q").returncode == 0
        (tmp_path / "f.txt").write_text("x\n", encoding="utf-8")
        assert _git(tmp_path, "add", "f.txt").returncode == 0
        commit = _git(tmp_path, "commit", "-q", "-m", "init")
        assert commit.returncode == 0, commit.stderr
        shown = _git(tmp_path, "log", "-1", "--format=%an <%ae>|%cn <%ce>").stdout.strip()
        ident = f"{HERMETIC_GIT_NAME} <{HERMETIC_GIT_EMAIL}>"
        assert shown == f"{ident}|{ident}"

    def test_ambient_dates_are_not_inherited(self) -> None:
        assert "GIT_AUTHOR_DATE" not in os.environ
        assert "GIT_COMMITTER_DATE" not in os.environ


class TestGitsOwnUpkeepIsOff:
    """Upkeep goes on behind the command that started it, so a picture of a clone can catch it."""

    @pytest.mark.parametrize("step", ["commit", "fetch"])
    @pytest.mark.parametrize("switched_on", [False, True], ids=["as-the-tests-run", "switched-on"])
    def test_a_commit_and_a_fetch_start_it_only_where_it_is_switched_on(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str, switched_on: bool
    ) -> None:
        source, clone, trace = tmp_path / "source", tmp_path / "clone", tmp_path / "trace"
        for repository in (source, clone):
            assert _git(tmp_path, "init", "-q", "-b", "main", str(repository)).returncode == 0
        assert _git(source, "commit", "-q", "--allow-empty", "-m", "one").returncode == 0
        asked = source if step == "commit" else clone
        if switched_on:
            for setting in ("maintenance.auto=true", "maintenance.autoDetach=false"):
                assert _git(asked, "config", *setting.split("=")).returncode == 0
        words = {
            "commit": ("commit", "-q", "--allow-empty", "-m", "two"),
            "fetch": ("fetch", "-q", str(source), "main"),
        }[step]
        monkeypatch.setenv("GIT_TRACE", str(trace))

        assert _git(asked, *words).returncode == 0

        started = upkeep_in(trace, step)
        assert bool(started) is switched_on, (started, git_version())
