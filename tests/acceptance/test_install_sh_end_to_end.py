r"""Plan 00105 Phase 1 — H-1 acceptance gate that runs ``install.sh`` end-to-end.

The v3.10.0 SEV-1 (``print_info`` writing to stdout, corrupting every
``VAR=$(ensure_venv ...)`` capture in ``scripts/install_version.sh``) escaped
because the v3.10.0 H-1 gate synthesised state via ``write-venv-metadata``
directly instead of running the production ``install.sh`` →
``install_version.sh`` → ``ensure_venv`` chain. v3.10.1 was a hotfix.

This file closes that gap. It builds a fresh fixture project with no prior
``.claude/`` and no venv, then drives ``scripts/install_version.sh`` against a
git worktree of the repo. After the install completes it asserts:

  (a) ``install_version.sh`` exits 0 — proves no helper corrupted the
      ``VAR=$(...)`` capture mid-script.
  (b) ``${VENV_PATH}/.daemon-metadata.json`` exists with ``python_path``
      pointing at the venv's own ``bin/python`` (the v3.9.x field bug).
  (c) The freshly-installed daemon reports ``Daemon: RUNNING`` — proves the
      whole install path produced a working daemon.

Any future bug class in the install chain — print-before-echo, missing
dependency, broken helper — fails this gate before tagging.

The test is marked ``slow`` because ``ensure_venv`` runs ``uv sync`` and the
install starts a daemon. It must remain in the H-1 release-time playbook
(see ``CLAUDE/development/RELEASING.md`` Step 12.0).
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import time
from pathlib import Path

import psutil
import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.daemon.paths import read_pid_file
from claude_code_hooks_daemon.install.plan_workflow import MKPLAN_SCRIPT_NAME
from claude_code_hooks_daemon.utils.hook_registration import HOOK_EVENTS_IN_SETTINGS
from tests.daemon_teardown import stop_daemons_of

REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALL_VERSION_SH = REPO_ROOT / "scripts" / "install_version.sh"
UPGRADE_VERSION_SH = REPO_ROOT / "scripts" / "upgrade_version.sh"
BASH = shutil.which("bash") or "/bin/bash"

# Match the dogfood daemon's process-name pattern so we can verify our test
# daemon by PID without confusing it with the dogfood instance. The
# enforce_single_daemon_process knob is OFF in the example config (which we
# copy in via install_version.sh Step 7), so the dogfood daemon is safe.
_TEST_HOSTNAME_PREFIX = "hooks-daemon-test-"
_INSTALL_TIMEOUT_SECONDS = 180
#: What install and upgrade print, and exit 4 with, when only the relay binary step failed.
_RELAY_STEP_FAILED_EXIT = 4
_RELAY_STEP_FAILED_LINE = "because the relay binary step failed"


def _completed(result: subprocess.CompletedProcess[str]) -> bool:
    """Whether an install or upgrade run completed: exit 0, or 4 with a failed relay step.

    An unreleased tree has no published relay binary, so its relay step fails and the run
    exits 4 having done everything else (GitHub #977); everything else is what these tests
    judge.
    """
    if result.returncode == 0:
        return True
    return result.returncode == _RELAY_STEP_FAILED_EXIT and _RELAY_STEP_FAILED_LINE in result.stdout


def _make_test_hostname() -> str:
    """Generate a unique hostname for daemon path isolation.

    The daemon paths are HOSTNAME-keyed:
    ``{project}/.claude/hooks-daemon/untracked/daemon-{hostname}.{sock,pid,log}``.
    Using a unique hostname per test prevents collision with the dogfood
    daemon and with concurrent test runs.
    """
    return f"{_TEST_HOSTNAME_PREFIX}{os.getpid()}-{int(time.time())}"


def _create_daemon_worktree(daemon_dir: Path) -> None:
    """Create a git worktree of the repo at HEAD as ``daemon_dir``.

    Layer 1 (``install.sh``) clones into ``$PROJECT_ROOT/.claude/hooks-daemon``;
    the post-install validator (``ClientInstallValidator._verify_daemon_directory``)
    hard-codes that path when checking ``src/`` and ``untracked/``. Anything
    else fails Step 12. The fixture therefore mirrors the real layout: the
    worktree IS the daemon dir, located inside ``.claude/`` of the fresh project.

    Worktrees share the .git/objects directory with the source repo, so
    creation is fast — the disk-heavy work is just checking out the working
    tree. The worktree contains every file ``install_version.sh`` needs
    (``pyproject.toml``, ``uv.lock``, ``src/``, ``scripts/``, ``.claude/``).
    """
    subprocess.run(
        ["git", "-C", str(REPO_ROOT), "worktree", "add", "--detach", str(daemon_dir), "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    )


def _remove_daemon_worktree(worktree_path: Path) -> None:
    """Best-effort worktree teardown — never raise from cleanup."""
    if not worktree_path.exists():
        return
    subprocess.run(
        ["git", "-C", str(REPO_ROOT), "worktree", "remove", "--force", str(worktree_path)],
        check=False,
        capture_output=True,
        text=True,
    )


def _create_daemon_clone(daemon_dir: Path) -> None:
    """Create a real ``git clone`` of the repo at HEAD as ``daemon_dir``.

    Used by the upgrade-path test instead of a worktree because
    ``upgrade_version.sh`` Step 1 requires ``.git/`` to be a real
    directory (its check is ``[ ! -d "$DAEMON_DIR/.git" ]``). Worktrees
    have ``.git`` as a file pointer, which fails that check.

    ``--no-hardlinks`` keeps the clone safe across filesystems (e.g.
    ``/tmp`` mounted on a different filesystem from ``/workspace``).
    ``--local`` keeps the clone fast (no network, no pack negotiation).
    ``protocol.file.allow=always`` lets the upgrade script's
    ``git fetch --tags`` (Step 6) succeed against the local origin path
    on Git versions that block file:// remotes by default — even though
    the idempotent fast path the test uses does not reach Step 6, this
    keeps the fixture compatible with any future test that does.
    """
    subprocess.run(
        [
            "git",
            "-c",
            "protocol.file.allow=always",
            "clone",
            "--no-hardlinks",
            "--local",
            "--quiet",
            str(REPO_ROOT),
            str(daemon_dir),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["git", "-C", str(daemon_dir), "config", "protocol.file.allow", "always"],
        check=True,
        capture_output=True,
        text=True,
    )


def _remove_daemon_clone(clone_path: Path) -> None:
    """Best-effort clone teardown — never raise from cleanup."""
    if not clone_path.exists():
        return
    shutil.rmtree(clone_path, ignore_errors=True)


def _stop_test_daemon(venv_python: Path, project_root: Path, env: dict[str, str]) -> None:
    """Best-effort daemon shutdown — never raise from cleanup.

    The ``env`` MUST include the same ``HOSTNAME`` the install ran under,
    otherwise the CLI computes a different socket/pid path and "stops"
    the wrong (non-existent) daemon while the test daemon keeps running.
    """
    if not venv_python.is_file():
        return
    subprocess.run(
        [str(venv_python), "-m", "claude_code_hooks_daemon.daemon.cli", "stop"],
        cwd=project_root,
        check=False,
        capture_output=True,
        text=True,
        timeout=Timeout.DAEMON_RESTART_VERIFY_TIMEOUT_SEC,
        env=env,
    )


def _wait_for_daemon_status(
    venv_python: Path,
    project_root: Path,
    env: dict[str, str],
    target: str,
    timeout: float,
) -> tuple[bool, str]:
    """Poll the daemon CLI until ``target`` appears in stdout or timeout.

    The ``env`` MUST include the same ``HOSTNAME`` the install ran under,
    because daemon socket/pid/log paths are HOSTNAME-keyed. Without this,
    the status query targets a different daemon path and always reports
    "Daemon not running" even when our isolated daemon IS running.

    Returns (matched, last_stdout).
    """
    deadline = time.monotonic() + timeout
    last_stdout = ""
    last_stderr = ""
    last_returncode: int | None = None
    while time.monotonic() < deadline:
        result = subprocess.run(
            [str(venv_python), "-m", "claude_code_hooks_daemon.daemon.cli", "status"],
            cwd=project_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=Timeout.DAEMON_SHUTDOWN,
            env=env,
        )
        last_stdout = result.stdout
        last_stderr = result.stderr
        last_returncode = result.returncode
        if target in result.stdout:
            return True, result.stdout
        time.sleep(0.5)
    return False, (
        f"returncode={last_returncode}\n" f"stdout:\n{last_stdout}\n" f"stderr:\n{last_stderr}\n"
    )


def _seed_opt_in_plan_config(project_root: Path, daemon_dir: Path) -> None:
    """Pre-seed the project with an opted-in plan_workflow config.

    Plan 00137 (F-PLANDEF) made the plan workflow opt-in: a stock install no
    longer deploys mkplan because plan_workflow.enabled defaults False. To keep
    the Plan 00136 regression coverage (the install/upgrade SCRIPT must call
    deploy_plan_workflow_if_enabled on both paths), this writes a valid
    opted-in config BEFORE install runs. install_version.sh preserves an
    existing target config ("Config already exists, keeping existing
    configuration"), so the deploy step reads enabled: true and must produce
    mkplan.bash. The config is the known-valid shipped example plus an active
    top-level plan_workflow block.
    """
    example = daemon_dir / ".claude" / "hooks-daemon.yaml.example"
    target = project_root / ".claude" / "hooks-daemon.yaml"
    opt_in_block = (
        "\n# Plan 00137 test opt-in (overrides the commented example block above)\n"
        "plan_workflow:\n"
        "  enabled: true\n"
        '  directory: "CLAUDE/Plan"\n'
    )
    target.write_text(example.read_text(encoding="utf-8") + opt_in_block, encoding="utf-8")


def _assert_mkplan_deployed(project_root: Path, phase: str) -> None:
    """Plan 00136 acceptance gate — the deploy step must deliver mkplan.bash.

    The fixture is pre-seeded with an opted-in plan_workflow (see
    ``_seed_opt_in_plan_config``) because Plan 00137 made the workflow opt-in.
    With ``plan_workflow.enabled: true`` the config-driven deploy step MUST
    write an executable ``CLAUDE/Plan/mkplan.bash`` into the project. This is
    the regression gate for the v3.24.0 field bug where the upgrade path never
    deployed the script that ``plan_number_helper`` guidance tells agents to
    run (Plan 00136).
    """
    mkplan = project_root / "CLAUDE" / "Plan" / MKPLAN_SCRIPT_NAME
    assert mkplan.is_file(), (
        f"{phase}: plan_workflow.enabled is true (seeded), so the deploy "
        f"step must produce {mkplan}. The plan dir contents: "
        f"{list((project_root / 'CLAUDE' / 'Plan').iterdir()) if (project_root / 'CLAUDE' / 'Plan').exists() else '(no CLAUDE/Plan dir)'}. "
        "If absent, the install/upgrade script did not call "
        "deploy_plan_workflow_if_enabled — the v3.24.0 bug class recurring."
    )
    mode = stat.S_IMODE(mkplan.stat().st_mode)
    assert mode == 0o755, f"{phase}: deployed mkplan.bash must be mode 0o755, got {mode:o}"


#: A deny rule no daemon default contains, so finding it after an upgrade can
#: only mean it was carried through rather than coincidentally re-shipped.
_CLIENT_DENY = "Bash(rm:-rf /client-marker)"
_CLIENT_HOOK_COMMAND = "./ci/client-only-gate.sh"


def _customise_settings(project_root: Path) -> None:
    """Make the installed settings.json look like a client has lived in it.

    Three shapes, because they exercise three different ownership rules: a
    top-level key of the client's own, a value inside a block the daemon also
    writes to, and a hook sharing an event array with a daemon forwarder.
    """
    settings_file = project_root / ".claude" / "settings.json"
    settings = json.loads(settings_file.read_text(encoding="utf-8"))

    settings["permissions"] = {"deny": [_CLIENT_DENY]}
    settings["clientOwnKey"] = {"kept": True}

    event = next(iter(HOOK_EVENTS_IN_SETTINGS))
    entries = settings.setdefault("hooks", {}).setdefault(event, [])
    entries.append({"hooks": [{"type": "command", "command": _CLIENT_HOOK_COMMAND}]})

    settings_file.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")


def _assert_settings_survived_the_upgrade(project_root: Path, upgrade_output: str) -> None:
    """The whole point of Plan 00176: refreshed AND preserved, not one or other.

    ``upgrade_output`` must be stdout AND stderr combined — every ``print_*``
    helper writes to stderr so a ``VAR=$(helper ...)`` capture cannot be
    corrupted by progress text, which is the v3.10.0 SEV-1 this whole file was
    written for.

    It is checked FIRST and deliberately. Preservation alone is
    indistinguishable from the deploy never running: a step that skips the file
    entirely leaves every client key exactly where it was and passes every
    assertion below. Proving the merge RAN is what makes the rest evidence.
    """
    assert "Merged settings.json" in upgrade_output, (
        "The upgrade did not merge settings.json at all. Every assertion below "
        "would still pass — an untouched file preserves customisations "
        "perfectly — so this gate would be green while the merge never ran.\n"
        f"--- upgrade output (tail) ---\n{upgrade_output[-3000:]}"
    )

    settings_file = project_root / ".claude" / "settings.json"
    settings = json.loads(settings_file.read_text(encoding="utf-8"))

    assert settings.get("permissions") == {"deny": [_CLIENT_DENY]}, (
        "The upgrade dropped the client's permissions block. Two of the shipped "
        "top-level keys are security controls, so this is the regression that "
        "matters most."
    )
    assert settings.get("clientOwnKey") == {"kept": True}, (
        "A top-level key the daemon has never heard of did not survive, so the "
        "merge is building a daemon document rather than editing the client's."
    )

    hooks = settings.get("hooks", {})
    missing = sorted(set(HOOK_EVENTS_IN_SETTINGS) - set(hooks))
    assert not missing, f"The upgrade left the wired-hook set incomplete: {missing}"

    event = next(iter(HOOK_EVENTS_IN_SETTINGS))
    commands = [
        inner.get("command") for group in hooks.get(event, []) for inner in group.get("hooks", [])
    ]
    assert _CLIENT_HOOK_COMMAND in commands, (
        f"A client hook sharing the {event} array with our forwarder was "
        f"dropped. Got: {commands}"
    )
    assert any(
        isinstance(command, str) and f".claude/hooks/{HOOK_EVENTS_IN_SETTINGS[event]}" in command
        for command in commands
    ), f"The daemon's own {event} forwarder is missing after the upgrade: {commands}"


def test_install_sh_end_to_end_produces_running_daemon(tmp_path: Path) -> None:
    """Plan 00105 Phase 1 Task 1.1 — the canonical install end-to-end gate.

    Builds a fresh fixture project (no ``.claude/``, no venv), runs
    ``install_version.sh`` against it under controlled environment variables
    (``HOSTNAME`` isolated, ``CI`` unset so ``ensure_venv`` does not skip),
    and asserts:

      (a) exit code 0
      (b) ``.daemon-metadata.json`` exists with ``python_path`` pointing at
          the venv's own ``bin/python`` (NOT a system ``/usr/bin/python3``)
      (c) ``daemon-cli status`` reports ``Daemon: RUNNING``

    Any future regression in the install chain — including the v3.10.0
    print-before-echo class — fails this gate before tag time.
    """
    if not INSTALL_VERSION_SH.is_file():
        pytest.skip(f"install_version.sh missing at {INSTALL_VERSION_SH}")
    if shutil.which("uv") is None:
        pytest.skip("uv not installed in this environment")

    project_root = tmp_path / "fresh-project"
    project_root.mkdir()
    # install_version.sh's Step 1 requires .claude/ and .git/ at PROJECT_ROOT.
    # Both must exist BEFORE the install runs — the installer populates the
    # contents (settings.json, hooks-daemon.yaml, hooks/, skills/) but does
    # not bootstrap these top-level dirs. A fresh install in real usage has
    # them because Layer 1 (install.sh) runs from a project that already has
    # `.claude/` and is a git repo.
    (project_root / ".claude").mkdir()
    subprocess.run(["git", "init", "-q"], cwd=project_root, check=True, capture_output=True)
    # Daemon config validation requires a git remote 'origin'. Layer 1 in
    # real life clones into an existing project that already has one. The
    # remote URL is never contacted — only its presence is checked — so a
    # placeholder URL satisfies validation without network dependency.
    subprocess.run(
        ["git", "remote", "add", "origin", "https://example.invalid/fake.git"],
        cwd=project_root,
        check=True,
        capture_output=True,
    )

    # DAEMON_DIR must mirror the real install layout: Layer 1 clones into
    # PROJECT_ROOT/.claude/hooks-daemon, and ClientInstallValidator hard-codes
    # that path when checking src/ and untracked/. Anything else fails Step 12.
    daemon_dir = project_root / ".claude" / "hooks-daemon"
    _create_daemon_worktree(daemon_dir)
    venv_python: Path | None = None
    env = os.environ.copy()

    try:
        # Daemon path isolation — keeps the test daemon distinct from the
        # dogfood daemon's socket/pid/log files even if they share project
        # root paths in untracked/.
        env["HOSTNAME"] = _make_test_hostname()
        # CI=true would short-circuit ensure_venv into the no-op return,
        # which produces an empty VAR capture and aborts the install. We
        # explicitly drop CI so the install runs the real venv-bootstrap path.
        env.pop("CI", None)
        env.pop("HOOKS_DAEMON_SKIP_VENV_BOOTSTRAP", None)
        # The installer prints user-facing instructions in colour; pin a
        # plain locale so colour codes do not corrupt our assertions.
        env["NO_COLOR"] = "1"
        # PROJECT_ROOT must NOT trigger the self-install-mode guard. Empty
        # tmp dir has no src/ and no pyproject.toml — that is what we want.

        # Plan 00137: opt in to the plan workflow before install so the deploy
        # step actually runs (the workflow is opt-in by default now). install
        # preserves this pre-seeded config.
        _seed_opt_in_plan_config(project_root, daemon_dir)

        # cwd=project_root is critical: the daemon-cli that install_version.sh
        # launches at Step 11 resolves project_dir from CWD when computing
        # socket/pid/log paths. If we left CWD at /workspace (the pytest
        # invocation directory), the test daemon would collide with the
        # dogfood daemon's paths and the post-install status query would
        # report "NOT RUNNING" against the wrong daemon.
        result = subprocess.run(
            [BASH, str(INSTALL_VERSION_SH), str(project_root), str(daemon_dir)],
            capture_output=True,
            text=True,
            env=env,
            check=False,
            timeout=_INSTALL_TIMEOUT_SECONDS,
            cwd=project_root,
        )

        # Assertion (a): the run completed — no helper corrupted any VAR=$(...) capture.
        if not _completed(result):
            pytest.fail(
                "install_version.sh must complete against a fresh fixture. "
                f"returncode={result.returncode}\n"
                f"--- stdout ---\n{result.stdout}\n"
                f"--- stderr ---\n{result.stderr}\n"
                "If you see 'ensure_venv returned empty path' or any "
                "unexpected text intermixed in a captured value, this is "
                "the v3.10.0 print-before-echo bug class recurring."
            )

        # Locate the venv install_version.sh just created. The fingerprint
        # is computed from the system Python's (version|base_prefix|machine)
        # tuple — we do not need to recompute it; we just glob for the
        # single venv-* directory under the worktree's untracked/.
        # Plan 00124: the venv is keyed WITH the project-path slug
        # (venv-{slug}-py{MM}-{hash}), so glob for the embedded py3 fingerprint
        # marker rather than a leading 'venv-py' — the slug now precedes it.
        venv_candidates = sorted((daemon_dir / "untracked").glob("venv-*py3*"))
        assert venv_candidates, (
            f"install_version.sh must produce a fingerprint-keyed venv under "
            f"{daemon_dir}/untracked/. Found nothing matching 'venv-*py3*'. "
            f"Worktree untracked/ contents: "
            f"{list((daemon_dir / 'untracked').iterdir()) if (daemon_dir / 'untracked').exists() else '(missing)'}"
        )
        venv_path = venv_candidates[0]
        venv_python = venv_path / "bin" / "python"

        # Assertion (b): metadata file exists with venv-resident python_path.
        metadata_path = venv_path / ".daemon-metadata.json"
        assert metadata_path.is_file(), (
            f"install_version.sh must produce {metadata_path}. "
            f"Found venv contents: {list(venv_path.iterdir())}"
        )
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        expected_python_path = str(venv_python)
        assert metadata["python_path"] == expected_python_path, (
            f"python_path must point at the venv's own bin/python, not the "
            f"system interpreter that invoked the CLI (the v3.9.x field bug). "
            f"expected={expected_python_path!r}, got={metadata['python_path']!r}"
        )
        assert "/usr/bin/" not in metadata["python_path"], (
            f"python_path must NEVER be a system /usr/bin/ path. "
            f"Got: {metadata['python_path']!r}"
        )

        # Assertion (c): daemon RUNNING. install_version.sh's Step 11
        # (restart_daemon_verified) already checks this, but we re-check
        # explicitly here so the contract is visible at this layer too —
        # a future install_version.sh that skips Step 11 must still pass
        # this acceptance gate.
        assert venv_python.is_file(), f"venv Python must exist after install: {venv_python}"
        running, last_stdout = _wait_for_daemon_status(
            venv_python, project_root, env, "Daemon: RUNNING", timeout=Timeout.DAEMON_SHUTDOWN
        )
        assert running, (
            "daemon-cli status must report 'Daemon: RUNNING' after install. "
            f"Last status output:\n{last_stdout}\n"
            f"--- install stdout (tail) ---\n{result.stdout[-2000:]}\n"
            f"--- install stderr (tail) ---\n{result.stderr[-2000:]}"
        )

        # Plan 00136: the install must have deployed mkplan.bash (config SSoT).
        _assert_mkplan_deployed(project_root, "install")

    finally:
        if venv_python is not None:
            _stop_test_daemon(venv_python, project_root, env)
        _remove_daemon_worktree(daemon_dir)


@pytest.mark.slow
def test_upgrade_version_sh_end_to_end_produces_running_daemon(tmp_path: Path) -> None:
    """Plan 00105 Phase 1 Task 1.3 — upgrade-path end-to-end gate.

    Task 1.1 covers the install chain. Upgrades go through a different
    entrypoint (``scripts/upgrade_version.sh``) and exercise upgrade-only
    code paths that install never runs:

      - ``stop_daemon_safe`` against an already-running daemon
      - ``ensure_venv`` from the upgrade context (vs the fresh-install context)
      - ``deploy_all_hooks`` / ``setup_all_gitignores`` / ``deploy_slash_commands``
        / ``deploy_skills`` / ``run_post_install_checks`` re-run on a populated
        project tree (different code path from a green-field install)
      - ``restart_daemon_verified`` in upgrade-redeploy mode

    Any of these helpers can ship a print-before-echo regression that
    install_version.sh alone wouldn't surface.

    Strategy: install first via Task 1.1's chain, then run upgrade_version.sh
    against the same fixture with ``TARGET_VERSION`` equal to the daemon dir's
    current short SHA. That hits ``upgrade_version.sh``'s idempotent fast
    path (line 197 ``ROLLBACK_REF == TARGET_VERSION``), which exercises every
    upgrade-only helper above WITHOUT hitting Step 6's ``git fetch --tags``
    (which would need network). The fast path still ends with
    ``restart_daemon_verified`` — so a corrupted upgrade chain produces a
    NOT-RUNNING daemon and fails this gate, exactly like the install gate.
    """
    if not INSTALL_VERSION_SH.is_file():
        pytest.skip(f"install_version.sh missing at {INSTALL_VERSION_SH}")
    if not UPGRADE_VERSION_SH.is_file():
        pytest.skip(f"upgrade_version.sh missing at {UPGRADE_VERSION_SH}")
    if shutil.which("uv") is None:
        pytest.skip("uv not installed in this environment")

    project_root = tmp_path / "fresh-project"
    project_root.mkdir()
    (project_root / ".claude").mkdir()
    subprocess.run(["git", "init", "-q"], cwd=project_root, check=True, capture_output=True)
    subprocess.run(
        ["git", "remote", "add", "origin", "https://example.invalid/fake.git"],
        cwd=project_root,
        check=True,
        capture_output=True,
    )

    daemon_dir = project_root / ".claude" / "hooks-daemon"
    _create_daemon_clone(daemon_dir)
    venv_python: Path | None = None
    env = os.environ.copy()

    try:
        env["HOSTNAME"] = _make_test_hostname()
        env.pop("CI", None)
        env.pop("HOOKS_DAEMON_SKIP_VENV_BOOTSTRAP", None)
        env["NO_COLOR"] = "1"

        # Plan 00137: opt in to the plan workflow before install so the deploy
        # step runs on both the install and the later upgrade (opt-in default).
        _seed_opt_in_plan_config(project_root, daemon_dir)

        # Step A: fresh install via Task 1.1's chain to land a working
        # baseline. This is the prerequisite state for any upgrade — a
        # populated daemon dir with venv, settings.json, hooks/, skills/,
        # and a running daemon. Equivalent to "user is on v3.10.0" in
        # the field.
        install_result = subprocess.run(
            [BASH, str(INSTALL_VERSION_SH), str(project_root), str(daemon_dir)],
            capture_output=True,
            text=True,
            env=env,
            check=False,
            timeout=_INSTALL_TIMEOUT_SECONDS,
            cwd=project_root,
        )
        if not _completed(install_result):
            pytest.fail(
                "Pre-upgrade install_version.sh must complete to set up the "
                "fixture. (If this fails, the install gate would catch it "
                "first; this test only adds value when install passes.)\n"
                f"returncode={install_result.returncode}\n"
                f"--- stdout ---\n{install_result.stdout}\n"
                f"--- stderr ---\n{install_result.stderr}"
            )

        # Plan 00124: the venv is keyed WITH the project-path slug
        # (venv-{slug}-py{MM}-{hash}), so glob for the embedded py3 fingerprint
        # marker rather than a leading 'venv-py' — the slug now precedes it.
        venv_candidates = sorted((daemon_dir / "untracked").glob("venv-*py3*"))
        assert venv_candidates, (
            f"Pre-upgrade install must produce a fingerprint-keyed venv under "
            f"{daemon_dir}/untracked/. Got nothing matching 'venv-*py3*'."
        )
        venv_path = venv_candidates[0]
        venv_python = venv_path / "bin" / "python"
        assert venv_python.is_file(), f"venv Python must exist post-install: {venv_python}"

        # Plan 00176 Task 3.1: make the project look lived-in BEFORE the
        # upgrade. Every deploy route used to overwrite settings.json
        # verbatim, so this is the state the merge exists to protect and the
        # only place the whole chain — shell helper, CLI, merge — is proved
        # together against a real install.
        _customise_settings(project_root)

        # Compute the daemon dir's short SHA. upgrade_version.sh sets
        # ROLLBACK_REF via `git describe --tags --exact-match` then
        # `git rev-parse --short HEAD`. The worktree is at HEAD with no
        # tag pinned, so ROLLBACK_REF == short SHA. Passing the same
        # value as TARGET_VERSION triggers the idempotent fast path
        # without a network-bound fetch.
        sha_proc = subprocess.run(
            ["git", "-C", str(daemon_dir), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        )
        short_sha = sha_proc.stdout.strip()
        assert short_sha, "Could not resolve daemon dir short SHA"

        # Step B: invoke upgrade_version.sh with TARGET_VERSION = short SHA.
        # This re-runs every redeploy helper and ends with
        # restart_daemon_verified — the canonical upgrade-only chain.
        upgrade_result = subprocess.run(
            [BASH, str(UPGRADE_VERSION_SH), str(project_root), str(daemon_dir), short_sha],
            capture_output=True,
            text=True,
            env=env,
            check=False,
            timeout=_INSTALL_TIMEOUT_SECONDS,
            cwd=project_root,
        )

        # Assertion (a): the run completed — no upgrade-only helper corrupted
        # any VAR=$(...) capture. Any future print-before-echo bug in
        # ensure_venv / deploy_all_hooks / restart_daemon_verified
        # surfaces here.
        if not _completed(upgrade_result):
            pytest.fail(
                "upgrade_version.sh idempotent fast path must complete. "
                f"returncode={upgrade_result.returncode}\n"
                f"--- stdout ---\n{upgrade_result.stdout}\n"
                f"--- stderr ---\n{upgrade_result.stderr}\n"
                "If you see 'ensure_venv returned empty path' or any "
                "unexpected text intermixed in a captured value, this is "
                "the v3.10.0 print-before-echo bug class recurring on the "
                "upgrade path."
            )

        # Assertion (b): metadata still intact and venv-resident.
        # Idempotent path keeps the existing venv; metadata file stays.
        metadata_path = venv_path / ".daemon-metadata.json"
        assert metadata_path.is_file(), (
            f"Post-upgrade metadata must still exist at {metadata_path}. "
            f"venv contents: {list(venv_path.iterdir())}"
        )
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        expected_python_path = str(venv_python)
        assert metadata["python_path"] == expected_python_path, (
            f"Post-upgrade python_path must point at the venv's own bin/python. "
            f"expected={expected_python_path!r}, got={metadata['python_path']!r}"
        )

        # Assertion (c): daemon RUNNING after the upgrade chain.
        # restart_daemon_verified at the tail of upgrade_version.sh's
        # idempotent path is the canonical upgrade success signal.
        running, last_stdout = _wait_for_daemon_status(
            venv_python, project_root, env, "Daemon: RUNNING", timeout=Timeout.DAEMON_SHUTDOWN
        )
        assert running, (
            "daemon-cli status must report 'Daemon: RUNNING' after upgrade. "
            f"Last status output:\n{last_stdout}\n"
            f"--- upgrade stdout (tail) ---\n{upgrade_result.stdout[-2000:]}\n"
            f"--- upgrade stderr (tail) ---\n{upgrade_result.stderr[-2000:]}"
        )

        # Plan 00136 regression gate: the upgrade fast path MUST deploy
        # mkplan.bash. This is the exact v3.24.0 field bug — the upgrade path
        # previously never delivered the script plan_number_helper references.
        _assert_mkplan_deployed(project_root, "upgrade")

        # Plan 00176 regression gate: the upgrade must refresh the daemon's
        # wired-hook block AND keep everything else the client put here. Either
        # one alone is a bug — an overwrite delivers the first by destroying
        # the second, which is exactly what this replaced.
        _assert_settings_survived_the_upgrade(
            project_root, upgrade_result.stdout + upgrade_result.stderr
        )

    finally:
        if venv_python is not None:
            _stop_test_daemon(venv_python, project_root, env)
        _remove_daemon_clone(daemon_dir)


def _run_layer2(
    script: Path, args: list[str], env: dict[str, str], cwd: Path
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [BASH, str(script), *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
        timeout=_INSTALL_TIMEOUT_SECONDS,
        cwd=cwd,
    )


def _root_named(pid: int) -> str:
    cmdline = psutil.Process(pid).cmdline()
    return cmdline[cmdline.index("--project-root") + 1]


def test_upgrade_through_a_link_replaces_a_daemon_naming_the_link(tmp_path: Path) -> None:
    """Plan 00466 lifecycle round 9b: the upgrade hand-off for a project
    reached through a symlink.

    A daemon an older ``init.sh`` started names its root through the link,
    and a daemon's root text is never resolved, so the upgrade's stop
    refused it: ``stop_daemon_safe`` swallowed the refusal, the start found
    the old daemon serving, and the upgrade reported success with the OLD
    daemon still running. Installed and upgraded through the link, as a
    client whose project path is a link runs both.
    """
    if not INSTALL_VERSION_SH.is_file() or not UPGRADE_VERSION_SH.is_file():
        pytest.skip("install_version.sh or upgrade_version.sh missing")
    if shutil.which("uv") is None:
        pytest.skip("uv not installed in this environment")

    real = tmp_path / "r" / "proj"
    (real / ".claude").mkdir(parents=True)
    (tmp_path / "l").symlink_to(tmp_path / "r")
    linked = tmp_path / "l" / "proj"
    subprocess.run(["git", "init", "-q"], cwd=real, check=True, capture_output=True)
    subprocess.run(
        ["git", "remote", "add", "origin", "https://example.invalid/fake.git"],
        cwd=real,
        check=True,
        capture_output=True,
    )
    daemon_dir = real / ".claude" / "hooks-daemon"
    _create_daemon_clone(daemon_dir)
    linked_daemon_dir = linked / ".claude" / "hooks-daemon"
    venv_python: Path | None = None
    env = os.environ.copy()

    try:
        env["HOSTNAME"] = _make_test_hostname()
        env.pop("CI", None)
        env.pop("HOOKS_DAEMON_SKIP_VENV_BOOTSTRAP", None)
        env["NO_COLOR"] = "1"
        _seed_opt_in_plan_config(real, daemon_dir)

        install = _run_layer2(
            INSTALL_VERSION_SH, [str(linked), str(linked_daemon_dir)], env, linked
        )
        assert _completed(install), install.stdout + install.stderr
        venv_candidates = sorted((daemon_dir / "untracked").glob("venv-*py3*"))
        assert venv_candidates, "the install produced no venv"
        venv_python = venv_candidates[0] / "bin" / "python"
        running, status = _wait_for_daemon_status(
            venv_python, real, env, "Daemon: RUNNING", timeout=Timeout.DAEMON_SHUTDOWN
        )
        assert running, status
        pid_path = Path(status.split("PID file: ", 1)[1].splitlines()[0])

        # The old daemon: started as an older init.sh did, naming the link.
        _stop_test_daemon(venv_python, real, env)
        started = subprocess.run(
            [
                str(venv_python),
                "-m",
                "claude_code_hooks_daemon.daemon.cli",
                "--project-root",
                str(linked),
                "start",
            ],
            capture_output=True,
            text=True,
            env=env,
            check=False,
            timeout=Timeout.DAEMON_RESTART_VERIFY_TIMEOUT_SEC * 2,
            cwd=tmp_path,
        )
        assert started.returncode == 0, started.stdout + started.stderr
        old_pid = read_pid_file(str(pid_path))
        assert old_pid is not None
        assert _root_named(old_pid) == str(linked)

        short_sha = subprocess.run(
            ["git", "-C", str(daemon_dir), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        upgrade = _run_layer2(
            UPGRADE_VERSION_SH, [str(linked), str(linked_daemon_dir), short_sha], env, linked
        )
        assert _completed(upgrade), upgrade.stdout + upgrade.stderr

        assert not psutil.pid_exists(old_pid) or (
            psutil.Process(old_pid).status() == psutil.STATUS_ZOMBIE
        ), f"the upgrade left the old daemon (PID {old_pid}) running"
        running, last_stdout = _wait_for_daemon_status(
            venv_python, real, env, "Daemon: RUNNING", timeout=Timeout.DAEMON_SHUTDOWN
        )
        assert running, last_stdout
        new_pid = read_pid_file(str(pid_path))
        assert new_pid is not None and new_pid != old_pid
        assert _root_named(new_pid) == str(real)
    finally:
        if venv_python is not None:
            _stop_test_daemon(venv_python, real, env)
        stop_daemons_of(linked, grace_seconds=Timeout.DAEMON_SHUTDOWN)
        _remove_daemon_clone(daemon_dir)
