"""``mkplan.bash`` must not decide silently from a fallback (GitHub #987).

Two fallbacks remained after #981:

* ``resolve_meta_dir`` kept the directory it was given when the common git dir
  did not end in ``.git`` (a linked worktree of a submodule, or of a bare repo).
* ``scaffold_lock_dir`` took a lock in the plan dir without a message when its
  own common-dir lookup failed.
"""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout

_SHELL_TIMEOUT = Timeout.QA_TEST_TIMEOUT

_REPO_ROOT = Path(__file__).resolve().parents[3]
_TEMPLATE = (
    _REPO_ROOT / "src" / "claude_code_hooks_daemon" / "install" / "templates" / "mkplan.bash"
)
_PLAN_ASSETS = _REPO_ROOT / "CLAUDE" / "Plan"

_HYBRID_CONFIG = "version: '2.0'\nplan_workflow:\n  enabled: true\n  storage: hybrid\n"
# A hybrid config sends mkplan looking for the daemon CLI, which these fixtures lack.
_HYBRID_MARKER = "hooks-daemon CLI"

_LOCK_SHIM_MESSAGE = "fatal: shim refuses the second common-dir lookup"
# Fails only the SECOND --git-common-dir call: the first is resolve_meta_dir's,
# the second is scaffold_lock_dir's.
_SECOND_LOOKUP_SHIM = f"""#!/usr/bin/env bash
for arg in "$@"; do
    if [[ "$arg" == "--git-common-dir" ]]; then
        count=0
        [[ -f "$SHIM_COUNTER" ]] && count="$(<"$SHIM_COUNTER")"
        count=$((count + 1))
        echo "$count" > "$SHIM_COUNTER"
        if (( count >= 2 )); then
            echo "{_LOCK_SHIM_MESSAGE}" >&2
            exit 128
        fi
    fi
done
exec "$REAL_GIT" "$@"
"""


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-c", "protocol.file.allow=always", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=_SHELL_TIMEOUT,
    )
    return result.stdout.strip()


def _identify(repo: Path) -> None:
    _git(repo, "config", "user.email", "mkplan-tester@test.invalid")
    _git(repo, "config", "user.name", "Mkplan Tester")


def _install_scaffolder(checkout: Path) -> None:
    plan_dir = checkout / "CLAUDE" / "Plan"
    plan_dir.mkdir(parents=True, exist_ok=True)
    script = plan_dir / "mkplan.bash"
    script.write_bytes(_TEMPLATE.read_bytes())
    script.chmod(0o755)
    for asset in _PLAN_ASSETS.glob("_*"):
        if asset.is_file():
            (plan_dir / asset.name).write_bytes(asset.read_bytes())


def _write_config(checkout: Path, text: str) -> None:
    config = checkout / ".claude" / "hooks-daemon.yaml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(text)


def _run(checkout: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(checkout / "CLAUDE" / "Plan" / "mkplan.bash"), "fallback-check"],
        capture_output=True,
        text=True,
        check=False,
        cwd=checkout,
        env=env,
        timeout=_SHELL_TIMEOUT,
    )


@pytest.fixture
def submodule_pair(tmp_path: Path) -> tuple[Path, Path]:
    """A submodule checkout (hybrid config) and a linked worktree of it (no config)."""
    upstream = tmp_path / "upstream"
    upstream.mkdir()
    _git(upstream, "init", "--quiet")
    _identify(upstream)
    (upstream / "README").write_text("sub\n")
    _git(upstream, "add", "-A")
    _git(upstream, "commit", "--quiet", "-m", "seed")

    parent = tmp_path / "parent"
    parent.mkdir()
    _git(parent, "init", "--quiet")
    _identify(parent)
    (parent / "README").write_text("parent\n")
    _git(parent, "add", "-A")
    _git(parent, "commit", "--quiet", "-m", "seed")
    _git(parent, "submodule", "add", "--quiet", str(upstream), "sub")

    main_sub = parent / "sub"
    _identify(main_sub)
    _install_scaffolder(main_sub)
    _write_config(main_sub, _HYBRID_CONFIG)

    linked = tmp_path / "sublinked"
    _git(main_sub, "worktree", "add", "--quiet", str(linked), "-b", "side")
    _install_scaffolder(linked)
    return main_sub, linked


@pytest.fixture
def bare_linked(tmp_path: Path) -> Path:
    """A linked worktree of a bare repository (no config of its own, no core.worktree)."""
    seed = tmp_path / "seed"
    seed.mkdir()
    _git(seed, "init", "--quiet")
    _identify(seed)
    (seed / "README").write_text("seed\n")
    _git(seed, "add", "-A")
    _git(seed, "commit", "--quiet", "-m", "seed")

    bare = tmp_path / "bare.git"
    subprocess.run(
        ["git", "clone", "--quiet", "--bare", str(seed), str(bare)],
        check=True,
        capture_output=True,
        timeout=_SHELL_TIMEOUT,
    )
    linked = tmp_path / "barelinked"
    _git(bare, "worktree", "add", "--quiet", str(linked), "-b", "side")
    _install_scaffolder(linked)
    return linked


@pytest.fixture
def separate_linked(tmp_path: Path) -> tuple[Path, Path]:
    """A linked worktree of a ``--separate-git-dir`` checkout: returns (git dir, worktree)."""
    repo = tmp_path / "work"
    gitdir = tmp_path / "elsewhere"
    repo.mkdir()
    subprocess.run(
        ["git", "init", "--quiet", "--separate-git-dir", str(gitdir), str(repo)],
        check=True,
        capture_output=True,
        timeout=_SHELL_TIMEOUT,
    )
    _identify(repo)
    (repo / "README").write_text("work\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "--quiet", "-m", "seed")
    linked = tmp_path / "seplinked"
    _git(repo, "worktree", "add", "--quiet", str(linked), "-b", "side")
    _install_scaffolder(linked)
    return gitdir, linked


class TestNonDotGitCommonDir:
    def test_submodule_linked_worktree_reads_the_main_checkouts_config(
        self, submodule_pair: tuple[Path, Path]
    ) -> None:
        _main_sub, linked = submodule_pair
        assert _git(linked, "rev-parse", "--path-format=absolute", "--git-common-dir").endswith(
            "/.git/modules/sub"
        )

        result = _run(linked)

        # The main checkout asks for the plans branch; the linked one has no config.
        assert result.returncode != 0
        assert _HYBRID_MARKER in result.stderr

    def test_separate_git_dir_checkout_is_its_own_main_checkout(self, tmp_path: Path) -> None:
        """Control: git dir equals common dir, so the directory given is the main checkout."""
        repo = tmp_path / "work"
        gitdir = tmp_path / "elsewhere"
        repo.mkdir()
        subprocess.run(
            ["git", "init", "--quiet", "--separate-git-dir", str(gitdir), str(repo)],
            check=True,
            capture_output=True,
            timeout=_SHELL_TIMEOUT,
        )
        _identify(repo)
        _install_scaffolder(repo)
        _write_config(repo, _HYBRID_CONFIG)

        result = _run(repo)

        assert result.returncode != 0
        assert _HYBRID_MARKER in result.stderr


_NO_MAIN_WARNING = "no main checkout"


class TestUnmappableCommonDirWarnsAndUsesTheWorktreeConfig:
    """No SILENT fallback, but no fail-closed either: warn, then read the worktree's config."""

    def test_bare_repo_tree_mode_succeeds_with_a_warning(self, bare_linked: Path) -> None:
        result = _run(bare_linked)

        assert result.returncode == 0, result.stderr
        assert _NO_MAIN_WARNING in result.stderr
        assert "bare.git" in result.stderr
        assert list((bare_linked / "CLAUDE" / "Plan").glob("00*-fallback-check"))

    def test_bare_repo_hybrid_config_in_the_worktree_decides(self, bare_linked: Path) -> None:
        _write_config(bare_linked, _HYBRID_CONFIG)

        result = _run(bare_linked)

        assert _NO_MAIN_WARNING in result.stderr
        assert result.returncode != 0
        assert _HYBRID_MARKER in result.stderr

    def test_separate_git_dir_worktree_tree_mode_succeeds_with_a_warning(
        self, separate_linked: tuple[Path, Path]
    ) -> None:
        gitdir, linked = separate_linked

        result = _run(linked)

        assert result.returncode == 0, result.stderr
        assert _NO_MAIN_WARNING in result.stderr
        assert str(gitdir) in result.stderr
        assert list((linked / "CLAUDE" / "Plan").glob("00*-fallback-check"))

    def test_relative_core_worktree_is_resolved_against_the_common_dir(
        self, tmp_path: Path, separate_linked: tuple[Path, Path]
    ) -> None:
        gitdir, linked = separate_linked
        main = tmp_path / "work"
        _write_config(main, _HYBRID_CONFIG)
        _git(gitdir, "config", "--file", str(gitdir / "config"), "core.worktree", "../work")

        result = _run(linked)

        assert _NO_MAIN_WARNING not in result.stderr
        assert result.returncode != 0
        assert _HYBRID_MARKER in result.stderr

    def test_core_worktree_that_is_not_a_directory_warns_and_falls_back(
        self, separate_linked: tuple[Path, Path]
    ) -> None:
        gitdir, linked = separate_linked
        _git(gitdir, "config", "--file", str(gitdir / "config"), "core.worktree", "../missing")

        result = _run(linked)

        assert result.returncode == 0, result.stderr
        assert "not a directory" in result.stderr
        assert "missing" in result.stderr
        assert list((linked / "CLAUDE" / "Plan").glob("00*-fallback-check"))

    def test_unreadable_common_config_is_never_silent(
        self, bare_linked: Path, tmp_path: Path
    ) -> None:
        """git itself refuses a repository whose config it cannot parse: its message shows."""
        config = tmp_path / "bare.git" / "config"
        config.write_text("[core\n")

        result = _run(bare_linked)

        assert "bad config" in result.stderr
        assert not list((bare_linked / "CLAUDE" / "Plan").glob("00*-fallback-check"))


class TestScaffoldLockFallbackIsNamed:
    def test_failed_lock_lookup_warns_and_keeps_the_plan_dir_lock(self, tmp_path: Path) -> None:
        repo = tmp_path / "repo"
        _install_scaffolder(repo)
        _git(repo, "init", "--quiet")
        _identify(repo)
        _git(repo, "add", "-A")
        _git(repo, "commit", "--quiet", "-m", "seed")
        _git(repo, "config", "--local", "hooksdaemon.latestPlanNumber", "208")

        real_git = subprocess.run(
            ["bash", "-c", "command -v git"], capture_output=True, text=True, check=True
        ).stdout.strip()
        shim_dir = tmp_path / "shim"
        shim_dir.mkdir()
        shim = shim_dir / "git"
        shim.write_text(_SECOND_LOOKUP_SHIM)
        shim.chmod(shim.stat().st_mode | stat.S_IXUSR)
        env = {
            **os.environ,
            "REAL_GIT": real_git,
            "SHIM_COUNTER": str(tmp_path / "counter"),
            "PATH": f"{shim_dir}:{os.environ['PATH']}",
        }

        result = _run(repo, env)

        assert _LOCK_SHIM_MESSAGE in result.stderr
        assert "plan-dir lock" in result.stderr
        assert "other worktrees" in result.stderr
        assert result.returncode == 0
        assert list((repo / "CLAUDE" / "Plan").glob("00209-*"))
