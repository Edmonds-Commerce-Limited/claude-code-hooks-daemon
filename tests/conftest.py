"""Pytest configuration and shared fixtures for hooks daemon tests.

This module provides test fixtures and utilities used across all test files.
"""

import atexit
import os
import shutil
import tempfile
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import LayoutConfig
from claude_code_hooks_daemon.constants.layout import CORE_VENDORED_BUILD_DIR_NAMES
from claude_code_hooks_daemon.core import data_layer
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.project_layout import ProjectLayout
from claude_code_hooks_daemon.core.response_schemas import (
    get_response_schema,
    is_valid_response,
    validate_response,
)
from claude_code_hooks_daemon.core.workspace import DeclaredProject, ProjectRegistry
from claude_code_hooks_daemon.daemon.paths import get_pid_path

# Plan 00463 round 9: the sink-side backstop. Every route to a whole-suite-sized
# pytest run ends up HERE regardless of what launched it, so this is where the
# host-wide full-QA lock (claude_code_hooks_daemon.qa.full_qa_lock) is
# actually enforced — the Bash handler (subagent_full_qa_blocker) is the fast,
# friendly first line, not the guarantee. See qa/full_qa_gate.py's docstring.
from claude_code_hooks_daemon.qa.full_qa_gate import pytest_collection_modifyitems
from claude_code_hooks_daemon.utils import protected_file_index, recursive_search

# Re-exported so pytest collects it as a hook implementation from this
# conftest. It sits at `tests/` root rather than in a subdirectory because the
# relay-dependent gates it covers straddle `acceptance/` and `integration/`.
# Outside CI it does nothing at all — see the module docstring.
from tests.jail_site import doc_write_jail
from tests.relay_gate_guard import fresh_relay_build, pytest_runtest_makereport
from tests.signal_safety_net import install as install_signal_safety_net
from tests.signal_safety_net import uninstall as uninstall_signal_safety_net
from tests.source_tree_guard import assert_package_is_this_checkout
from tests.support.git_fixtures import git_setup_timeout
from tests.support.real_repo_fence import RealRepoFence, join_hygiene_threads, tmp_roots
from tests.support.real_repo_fence import install as install_real_repo_fence

__all__ = ["fresh_relay_build", "pytest_collection_modifyitems", "pytest_runtest_makereport"]

#: How long a test's teardown waits for a background hygiene run it started.
_HYGIENE_JOIN_SECONDS = 60.0

# Loaded here, not with `-p`: a `-p` plugin is imported while pytest parses its
# arguments, before pytest-cov starts, so the package it imports goes
# unmeasured (00466 N110 round 3). It records only when --first-error-lines is
# given. Named as a string, not imported, so pytest imports it and rewrites its
# asserts; tests/unit/qa/test_run_test_matrix.py checks the name resolves.
pytest_plugins = [
    "claude_code_hooks_daemon.qa.first_error_lines",
    "tests.plugins.deny_carries_rule_id",
]


@pytest.fixture(autouse=True, scope="session")
def signal_safety_net() -> Generator[None, None, None]:
    """Plan 00466 N59: no signal from the test run may reach init, us or our callers.

    A ``MagicMock`` pid coerces to 1, and ``killpg(getpgid(1), SIGKILL)`` from a
    unit test killed the container's init twice. For the whole session
    ``os.kill`` and ``os.killpg`` refuse, without delivering, a nonzero signal
    to pid 1, group 1, this process, its group, any ancestor or Claude Code.
    See ``tests/signal_safety_net.py``.
    """
    net = install_signal_safety_net()
    try:
        yield
    finally:
        uninstall_signal_safety_net(net)


@pytest.fixture(autouse=True)
def fresh_shared_seat_resolvers() -> Generator[None, None, None]:
    """Give every test its own shared teamchat resolvers (cache and D3 memory)."""
    from claude_code_hooks_daemon.utils.teamchat_seat import reset_shared_resolvers

    reset_shared_resolvers()
    yield
    reset_shared_resolvers()


@pytest.fixture(autouse=True)
def no_refused_signal_left_behind(signal_safety_net: None) -> Generator[None, None, None]:
    """Fail a test whose code swallowed a refused signal instead of surfacing it."""
    from tests.signal_safety_net import installed_net

    yield
    net = installed_net()
    if net is None:
        raise AssertionError("signal safety net was uninstalled during the test")
    violations = net.drain_violations()
    if violations:
        raise AssertionError(
            "This test tried to signal a protected process and the refusal was "
            "caught instead of failing the test:\n" + "\n".join(violations)
        )


@pytest.fixture(autouse=True, scope="session")
def real_repo_fence(
    tmp_path_factory: pytest.TempPathFactory,
) -> Generator[RealRepoFence, None, None]:
    """Refuse, for the whole session, any daemon action on a repository outside the tmp area.

    A background hygiene run once deleted a real remote branch because a test left the
    project root on the checkout pytest ran in. See ``tests/support/real_repo_fence.py``.
    """
    fence = RealRepoFence(tmp_roots(tmp_path_factory.getbasetemp()))
    patch = pytest.MonkeyPatch()
    install_real_repo_fence(patch, fence)
    try:
        yield fence
    finally:
        patch.undo()


@pytest.fixture(autouse=True)
def no_action_on_a_real_repository(real_repo_fence: RealRepoFence) -> Generator[None, None, None]:
    """Fail a test in which the daemon, on any thread, tried to act on a real repository."""
    real_repo_fence.drain()
    yield
    stuck = join_hygiene_threads(timeout=_HYGIENE_JOIN_SECONDS)
    real_repo_fence.raise_if_violated()
    if stuck:
        raise AssertionError(
            f"A background hygiene run outlived its test ({len(stuck)} still running): it "
            "would run into the next test. Give the handler under test a HygieneRunner "
            "whose steps return, or stop the run before the test ends."
        )


def pytest_sessionstart(session: pytest.Session) -> None:
    """Plan 00358: refuse to test another checkout's source.

    A worktree whose venv is a symlink to the main checkout's imports the
    package from main's ``src/``; every result would then describe main's
    code. Fails the session up front, naming both paths and the remedy.
    """
    assert_package_is_this_checkout(repo_root=Path(__file__).resolve().parents[1])


@pytest.fixture
def response_validator():
    """Fixture providing response validation utilities.

    Usage:
        def test_handler_response(response_validator):
            response = {"hookSpecificOutput": {...}}
            response_validator.assert_valid("PreToolUse", response)
    """

    class ResponseValidator:
        """Helper class for validating hook responses in tests."""

        @staticmethod
        def assert_valid(event_name: str, response: dict[str, Any]) -> None:
            """Assert that a response is valid for the given event.

            Args:
                event_name: Hook event name
                response: Response dictionary to validate

            Raises:
                AssertionError: If response is invalid
            """
            errors = validate_response(event_name, response)
            if errors:
                error_msg = f"Invalid {event_name} response:\n" + "\n".join(
                    f"  - {err}" for err in errors
                )
                raise AssertionError(error_msg)

        @staticmethod
        def assert_invalid(event_name: str, response: dict[str, Any]) -> None:
            """Assert that a response is INVALID for the given event.

            Useful for testing that validation catches bad responses.

            Args:
                event_name: Hook event name
                response: Response dictionary to validate

            Raises:
                AssertionError: If response is unexpectedly valid
            """
            if is_valid_response(event_name, response):
                raise AssertionError(
                    f"Expected invalid {event_name} response, but validation passed"
                )

        @staticmethod
        def get_errors(event_name: str, response: dict[str, Any]) -> list[str]:
            """Get validation errors for a response.

            Args:
                event_name: Hook event name
                response: Response dictionary to validate

            Returns:
                List of validation error messages
            """
            return validate_response(event_name, response)

        @staticmethod
        def get_schema(event_name: str) -> dict[str, Any]:
            """Get the JSON schema for an event.

            Args:
                event_name: Hook event name

            Returns:
                JSON schema dictionary
            """
            return get_response_schema(event_name)

    return ResponseValidator()


@pytest.fixture
def hook_result_validator(response_validator):
    """Fixture for validating HookResult.to_json() output.

    Usage:
        def test_hook_result(hook_result_validator):
            result = HookResult(decision=Decision.DENY, reason="Test")
            hook_result_validator.assert_valid("PreToolUse", result)
    """

    class HookResultValidator:
        """Helper class for validating HookResult instances."""

        def __init__(self, response_validator):
            self.response_validator = response_validator

        def assert_valid(self, event_name: str, hook_result) -> None:
            """Assert that a HookResult produces valid JSON for the event.

            Args:
                event_name: Hook event name
                hook_result: HookResult instance

            Raises:
                AssertionError: If response is invalid
            """
            response = hook_result.to_json(event_name)
            self.response_validator.assert_valid(event_name, response)

        def get_errors(self, event_name: str, hook_result) -> list[str]:
            """Get validation errors for a HookResult's JSON output.

            Args:
                event_name: Hook event name
                hook_result: HookResult instance

            Returns:
                List of validation error messages
            """
            response = hook_result.to_json(event_name)
            return self.response_validator.get_errors(event_name, response)

    return HookResultValidator(response_validator)


class GitIndexWatch:
    """Assert whether a block of code made git rewrite ``.git/index`` (Plan 00246).

    Rewriting the index means the command took ``.git/index.lock``. The daemon
    shares a working tree with the agent, so a lock it takes is a lock the agent
    can collide with — and `git status` takes one unless told otherwise, which is
    how a pure read ends up contending.

    The trap this exists to close: if the index is already up to date, git skips
    the refresh of its own accord and "was not rewritten" is true of ANY
    implementation — the assertion passes while proving nothing. Both context
    managers below make the cached stat info stale first, so a test cannot
    silently become vacuous. Pair every ``expect_none`` with an ``expect_one``
    control on bare git.
    """

    @staticmethod
    def _identity(repo: Path) -> tuple[int, int]:
        """Inode + mtime of ``.git/index``, which changes iff git rewrote it.

        A repo with no index yet has nothing to watch, and a bare
        ``FileNotFoundError`` from a fixture helper reads as a bug in the test
        rather than a mis-set-up repo — so say which is which.
        """
        index = repo / ".git" / "index"
        if not index.exists():
            raise AssertionError(
                f"{repo} has no .git/index, so there is no index rewrite to "
                f"observe. Commit something first — an empty repo makes every "
                f"assertion here vacuous."
            )
        stat = index.stat()
        return (stat.st_ino, stat.st_mtime_ns)

    @staticmethod
    def _make_stale(repo: Path) -> None:
        """Touch every TRACKED file so git wants to refresh the index next read.

        Driven by ``git ls-files`` rather than by listing the directory (Plan
        00248 F6). The first version iterated ``repo.iterdir()`` non-recursively
        and touched whatever files it found without checking they were tracked —
        so for any repo whose tracked files live in subdirectories it touched
        NOTHING, git had no refresh to skip, and ``expect_none`` passed while
        proving nothing. That is precisely the vacuity this class exists to
        prevent, reintroduced one directory deep, and it would have surfaced the
        first time someone used the fixture with a realistic tree.
        """
        import subprocess

        listing = subprocess.run(
            ["git", "-C", str(repo), "ls-files", "-z"],
            capture_output=True,
            text=True,
            check=True,
            timeout=git_setup_timeout(),
        ).stdout
        tracked = [name for name in listing.split("\0") if name]
        if not tracked:
            raise AssertionError(
                f"{repo} has no tracked files, so the index cannot be made "
                f"stale and any 'was not rewritten' assertion is vacuous."
            )
        for name in tracked:
            path = repo / name
            if path.is_file():
                path.touch()

    @contextmanager
    def expect_none(self, repo: Path, what: str) -> Generator[None, None, None]:
        """Assert the enclosed block did NOT make git rewrite the index."""
        self._make_stale(repo)
        before = self._identity(repo)
        yield
        assert self._identity(repo) == before, (
            f"{what} rewrote .git/index, so it took .git/index.lock and can "
            f"collide with the agent's own git commands in the same tree"
        )

    @contextmanager
    def expect_one(self, repo: Path, what: str) -> Generator[None, None, None]:
        """Assert the enclosed block DID rewrite the index — the control.

        Proves the scenario genuinely provokes a refresh, without which a
        sibling ``expect_none`` assertion would pass vacuously.
        """
        self._make_stale(repo)
        before = self._identity(repo)
        yield
        assert self._identity(repo) != before, (
            f"{what} did not provoke an index refresh, so any sibling "
            f"'takes no lock' assertion passes vacuously — fix the fixture"
        )


@pytest.fixture
def git_index_watch() -> GitIndexWatch:
    """Watch whether code under test takes git's index lock. See GitIndexWatch."""
    return GitIndexWatch()


def layout_declaring_vendor_dirs(*names: str) -> ProjectLayout:
    """A `ProjectLayout` whose `vendor_dirs` is the canonical set plus `names`.

    Shared because several handlers need the same "a project declared this
    directory vendored" setup (Plan 00331), and each was otherwise going to
    grow its own copy of an eight-field construction.

    Additive, matching `layout:`'s default `mode` -- so a test using it also
    proves the built-ins were not displaced, which is the failure a
    replace-shaped helper would hide.
    """
    return ProjectLayout(
        source_dirs=(),
        test_dirs=("tests",),
        config_dirs=("config",),
        vendor_dirs=frozenset(CORE_VENDORED_BUILD_DIR_NAMES | set(names)),
        agent_docs_dir="CLAUDE",
        human_docs_dir="docs",
        plan_dir="CLAUDE/Plan",
        plan_archive_dirs=("Completed",),
    )


def registry_declaring_vendor_dirs(
    project_root: str, sub_project_root: str, *names: str
) -> ProjectRegistry:
    """A registry where ONE declared sub-project treats `names` as vendored.

    The monorepo counterpart to :func:`layout_declaring_vendor_dirs`, which
    only ever produces a ROOT layout and so cannot tell a correct per-file
    resolution from a handler that reads the root and ignores the registry.
    Both answers are identical in a single-project repo -- which is why Plan
    00331's Task 1.1 wiring looked right while violating
    `WorkspaceScope.PROJECT`'s "resolve via the injected registry" contract.

    Deliberately declares ONE project and leaves its siblings undeclared, so
    a test can pair "the declaring project skips it" with "a sibling of the
    same shape does not" -- the discriminating half.
    """
    return ProjectRegistry(
        project_root=Path(project_root),
        projects=(
            DeclaredProject(
                name="declaring",
                root=Path(sub_project_root),
                layout=LayoutConfig(vendor_dirs=list(names)),
            ),
        ),
        root_layout=ProjectLayout.built_in_default(),
    )


@pytest.fixture
def tmp_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[Path, None, None]:
    """pytest's own ``tmp_path``, with the test's replacements undone before it is removed.

    An autouse fixture here asks for ``monkeypatch`` first, so on its own pytest
    would remove the folder while ``os.scandir`` or ``os.open`` is still replaced.
    """
    yield tmp_path
    monkeypatch.undo()


@pytest.fixture
def tmp_git_repo(tmp_path: Path) -> Path:
    """A throwaway git repo with an identity and one committed file.

    Paired with :class:`GitIndexWatch`: proving that code does or does not take
    the index lock needs a REAL repo with a real index, which a mocked
    ``subprocess`` cannot provide.

    Every git call is BOUNDED and every ambient influence is neutralised (Plan
    00248). The local identity is set, but identity is not the only thing git
    reads from the environment: a developer with ``commit.gpgsign=true`` globally
    would have this fixture block on a signing prompt, and an unbounded
    ``check=True`` commit turns that into a hung suite in a file that has nothing
    to do with signing. This is the same defect class as Plan 00245's CI
    failures — a test taking its premise from the environment instead of stating
    it — so the premise is stated here.
    """
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir()
    commands = (
        ["git", "init"],
        ["git", "config", "--local", "user.email", "t@t"],
        ["git", "config", "--local", "user.name", "t"],
        ["git", "config", "--local", "commit.gpgsign", "false"],
        ["git", "config", "--local", "tag.gpgsign", "false"],
    )
    for command in commands:
        subprocess.run(
            command, cwd=repo, capture_output=True, check=True, timeout=git_setup_timeout()
        )
    (repo / "tracked.txt").write_text("one\n", encoding="utf-8")
    subprocess.run(
        ["git", "add", "tracked.txt"],
        cwd=repo,
        capture_output=True,
        check=True,
        timeout=git_setup_timeout(),
    )
    subprocess.run(
        ["git", "commit", "-m", "init"],
        cwd=repo,
        capture_output=True,
        check=True,
        timeout=git_setup_timeout(),
    )
    return repo


#: The one identity every test process commits as (Plan 00252 finding A).
#: Deliberately not a real person: a commit carrying it is a test artefact.
HERMETIC_GIT_NAME = "Hooks Daemon Test"
HERMETIC_GIT_EMAIL = "test@hooks-daemon.invalid"

#: Ambient git variables that would make a test's outcome depend on the shell
#: that ran it. Cleared before the fixed identity is set, so a developer's
#: exported override cannot survive into the suite.
_AMBIENT_GIT_VARS = (
    "GIT_AUTHOR_NAME",
    "GIT_AUTHOR_EMAIL",
    "GIT_AUTHOR_DATE",
    "GIT_COMMITTER_NAME",
    "GIT_COMMITTER_EMAIL",
    "GIT_COMMITTER_DATE",
    "GIT_CONFIG_GLOBAL",
    "GIT_CONFIG_SYSTEM",
    "GIT_CONFIG_NOSYSTEM",
    "GIT_CONFIG_PARAMETERS",
    "GIT_CONFIG_COUNT",
)


@pytest.fixture(autouse=True, scope="session")
def hermetic_git_environment(
    tmp_path_factory: pytest.TempPathFactory,
) -> Generator[None, None, None]:
    """Give every test process the bare git environment a CI runner has.

    A test that needs a git repo has to establish its own identity premise;
    seven did not (Plans 00245 and 00248), passed on the developer's machine
    because a global ``user.name``/``user.email`` supplied one, and failed on a
    fresh runner where nothing did. Each was fixed by hand and nothing stopped
    the next. This fixture stops the next: the global and system config git
    reads are files of its own under a session temp dir, so nothing under ``HOME``
    is visible, and the identity is pinned as ``GIT_AUTHOR_*`` /
    ``GIT_COMMITTER_*`` so a commit still succeeds — with the same author on
    every machine. Ambient signing, hooks paths, default-branch names and
    credential helpers all disappear with the config files.

    Session-scoped and applied through :class:`pytest.MonkeyPatch` directly
    (the ``monkeypatch`` fixture is function-scoped). A test that wants a
    specific identity still sets its own ``env`` or ``--local`` config; this
    only removes what the shell brought in. ``tests/unit/test_hermetic_git_environment.py``
    is the proof that the developer's real identity cannot be observed.
    """
    config_dir = tmp_path_factory.mktemp("hermetic-git")
    global_config = config_dir / "gitconfig-global"
    system_config = config_dir / "gitconfig-system"
    # Git's upkeep goes on behind the commit or fetch that started it, and would change a
    # repository while a test compares it (#1287).
    global_config.write_text("[maintenance]\n\tauto = false\n", encoding="utf-8")
    system_config.write_text("", encoding="utf-8")

    patch = pytest.MonkeyPatch()
    for var in _AMBIENT_GIT_VARS:
        patch.delenv(var, raising=False)
    patch.setenv("GIT_CONFIG_GLOBAL", str(global_config))
    patch.setenv("GIT_CONFIG_SYSTEM", str(system_config))
    patch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    patch.setenv("GIT_AUTHOR_NAME", HERMETIC_GIT_NAME)
    patch.setenv("GIT_AUTHOR_EMAIL", HERMETIC_GIT_EMAIL)
    patch.setenv("GIT_COMMITTER_NAME", HERMETIC_GIT_NAME)
    patch.setenv("GIT_COMMITTER_EMAIL", HERMETIC_GIT_EMAIL)
    try:
        yield
    finally:
        patch.undo()


#: Runtime-path overrides that take precedence over every computed daemon path
#: (see CLAUDE.md, "Environment Overrides"). Because they win unconditionally,
#: a developer or CI runner that happens to export one silently changes what
#: the path-generation tests compute.
#:
#: The venv-resolution pair belongs here for the same reason (Plan 00250).
#: ``resolve_venv.sh`` and ``paths.py`` both consult them BEFORE the
#: fingerprint-keyed ``untracked/venv-*/`` glob, so an exported value makes a
#: venv appear where a test has deliberately arranged for none to exist —
#: ``test_legacy_path_used_only_as_final_fallback`` builds an empty project and
#: asserts validation FAILS, which it cannot do if the environment supplies an
#: interpreter. The unset is inherited by every subprocess a test spawns,
#: which is why CI builds its venv AT the fingerprint path rather than
#: exporting this variable: a spawned ``bin/hooks-daemon`` that cannot see the
#: venv bootstraps one of its own, with whatever python3 the runner has.
_DAEMON_PATH_OVERRIDE_VARS = (
    "CLAUDE_HOOKS_SOCKET_PATH",
    "CLAUDE_HOOKS_PID_PATH",
    "CLAUDE_HOOKS_LOG_PATH",
    "HOOKS_DAEMON_VENV_PATH",
    "HOOKS_DAEMON_PYTHON",
)


@pytest.fixture(autouse=True)
def isolate_daemon_path_overrides(monkeypatch):
    """Unset the daemon path-override env vars for every test.

    These three variables override the computed socket/PID/log paths, so a
    shell that exports any of them makes 17 tests in ``tests/daemon/test_paths.py``
    fail with assertions about a path the test never chose. That is an
    environment leak, not a defect in the code under test — and it would be
    diagnosed as CI flake precisely because it depends on who is running it.

    Tests that WANT an override still set it explicitly (``patch.dict`` /
    ``monkeypatch.setenv``); this only removes ambient values, so it cannot
    mask a test's own intent.
    """
    for var in _DAEMON_PATH_OVERRIDE_VARS:
        monkeypatch.delenv(var, raising=False)


#: Tracked files at the repository root that NO test may write. A test that
#: rewrites one of these is editing the developer's working tree from inside
#: the suite: it can be committed by accident, it makes an unrelated later run
#: look dirty, and — because the damage is a plausible-looking regeneration
#: rather than a crash — nothing about it reads as a failure.
_TRACKED_FILES_NO_TEST_MAY_WRITE = doc_write_jail.PROTECTED_RELATIVE_PATHS

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _arm_doc_write_jail() -> tuple[Path, frozenset[str]]:
    """Refuse writes to the generated docs of EVERY checkout, for this run and its children.

    Plan 00474 N280: the guard below restores after the fact and only for this
    checkout. This stops the write at the source, in every checkout of the
    repository (so a run in a linked worktree cannot touch the main checkout),
    in this process and, through the environment, in every Python it spawns.
    Armed at import so collection-time code is covered too.

    Returns:
        The refusal log the autouse fixture below reads, and the paths armed.
        The checkouts are read once, here: one added or removed later in the
        run is not seen, so a wiring check compares against this set.
    """
    log_dir = Path(tempfile.mkdtemp(prefix="doc-write-jail-"))
    atexit.register(shutil.rmtree, log_dir, ignore_errors=True)
    log = log_dir / "refusals.log"
    protected = doc_write_jail.protected_paths(doc_write_jail.checkout_roots(_REPO_ROOT))
    doc_write_jail.install(protected, log)
    os.environ.update(doc_write_jail.environment_for_children(protected, log))
    return log, protected


_DOC_WRITE_JAIL_LOG, _DOC_WRITE_JAIL_PROTECTED = _arm_doc_write_jail()


@pytest.fixture(autouse=True)
def no_test_writes_a_generated_doc_of_any_checkout():
    """Fail the test whose code (or whose spawned Python) tried to write a protected doc.

    The jail raises inside the writer, but a writer may catch it (the injector
    treats an unwritable CLAUDE.md as advisory), which would leave a green test
    whose code had just tried to damage the repository. The refusal log is the
    record that cannot be swallowed.
    """
    offset = doc_write_jail.log_offset(_DOC_WRITE_JAIL_LOG)
    yield
    refusals = doc_write_jail.refusals_since(_DOC_WRITE_JAIL_LOG, offset)
    if refusals:
        raise AssertionError(
            "This test (or a Python it spawned) tried to write a tracked generated "
            "doc of a checkout of this repository; the jail refused every attempt "
            "(pid, event, path):\n  "
            + "\n  ".join(refusals)
            + "\nPoint the code at a tmp_path project. See tests/jail_site/doc_write_jail.py."
        )


#: Where content is preserved before the guard overwrites it. Gitignored, so it
#: never reaches a commit. A diagnostic must not be the only copy of the work it
#: is about to discard.
_REJECTED_WRITE_DIR_PARTS = ("untracked", "rejected-writes")

#: Suffix for a preserved copy, so it never looks like a source file.
_REJECTED_WRITE_SUFFIX = ".rejected"


def _daemon_pid_file_mtime(pid_path: Path) -> float | None:
    """mtime of a daemon pid file, or None if it does not exist right now.

    Plan 00466 N39 widened: a mid-run rewrite of a tracked generated doc was
    traced to an EXTERNAL ``./bin/hooks-daemon restart`` during a live test
    run, not to any test — ``DaemonController.initialise()`` re-runs
    ``ClaudeMdInjector`` on every restart. A restart always touches this
    project's own pid file (removed then recreated, or rewritten in place),
    so comparing its mtime across the fixture's window is a one-stat way to
    name that specific external cause instead of the generic "suspect an
    external edit" text below.
    """
    try:
        return pid_path.stat().st_mtime
    except OSError:
        return None


def _tracked_file_fingerprints() -> dict[str, tuple[int, int]]:
    """Cheap (size, mtime_ns) per protected file. One stat each, per test."""
    fingerprints: dict[str, tuple[int, int]] = {}
    for relative in _TRACKED_FILES_NO_TEST_MAY_WRITE:
        path = _REPO_ROOT / relative
        try:
            stat = path.stat()
        except OSError:
            continue
        fingerprints[relative] = (stat.st_size, stat.st_mtime_ns)
    return fingerprints


def _tracked_file_bytes() -> dict[str, bytes]:
    """Byte baseline for the protected files, captured PER TEST.

    Per test, deliberately. A session-scoped baseline restores the file to what
    it held when pytest STARTED, which silently reverts every edit a developer
    or agent made while the suite ran — the suite runs for minutes, and an edit
    landing anywhere in that span is attributed to whichever test happened to be
    executing. Capturing at test setup shrinks that window from the whole
    session to one test.

    The files are small and already in page cache, so the extra read per test is
    not measurable against a suite that runs thousands of them.
    """
    captured: dict[str, bytes] = {}
    for relative in _TRACKED_FILES_NO_TEST_MAY_WRITE:
        try:
            captured[relative] = (_REPO_ROOT / relative).read_bytes()
        except OSError:
            continue
    return captured


def _preserve_rejected_write(
    relative: str, path: Path, target_dir: Path | None = None
) -> Path | None:
    """Copy what is about to be overwritten somewhere recoverable.

    Even with a per-test baseline the guard cannot distinguish a test's write
    from an external edit that landed inside the same window — it sees only that
    the bytes changed. So it must never be the sole copy: whatever it is about
    to discard is written out first, and the failure message names the file.

    Returns:
        The preserved path, or None when there was nothing to preserve. Never
        raises: this runs in a fixture teardown, where an exception would
        replace a useful assertion failure with an unrelated one.
    """
    destination_dir = (
        target_dir if target_dir is not None else _REPO_ROOT.joinpath(*_REJECTED_WRITE_DIR_PARTS)
    )
    try:
        content = path.read_bytes()
    except OSError:
        return None
    try:
        destination_dir.mkdir(parents=True, exist_ok=True)
        preserved = destination_dir / (relative.replace("/", "_") + _REJECTED_WRITE_SUFFIX)
        preserved.write_bytes(content)
    except OSError:
        return None
    return preserved


@pytest.fixture(autouse=True)
def no_test_writes_tracked_generated_docs():
    """Fail the test that rewrites a tracked generated doc, and undo it.

    ``DaemonController.initialise()`` runs ``ClaudeMdInjector`` as a SIDE
    EFFECT, so any test that initialises a controller with the real repository
    as ``workspace_root`` silently rewrites this repo's ``CLAUDE.md`` — and
    with a handler set built from whatever that test happened to configure. A
    test that omits ``pseudo_events_config`` therefore DELETES every
    pseudo-event handler's guidance from the developer's tracked file, passes
    green, and leaves a 42-line deletion staged for whoever commits next. The
    injector even auto-commits.

    That went unnoticed twice: the file still looks like a normal
    regeneration, the daemon reports healthy, and the only surface that
    objects is an unrelated coverage test on a LATER run — by which point the
    cause looks like the daemon rather than the suite.

    A stat per protected file per test is the cost of never diagnosing that
    from scratch again. Tests that legitimately exercise the injector point it
    at ``tmp_path``; nothing has a reason to write the real files.

    The baseline is captured HERE, per test, and never session-wide. A
    session-scoped baseline restores the file to what it held when pytest
    started, so an edit made by a developer or agent minutes into the run is
    reverted wholesale — which is exactly what happened, twice, to a hand edit
    made while this suite was running. The window cannot be closed entirely
    (this fixture still cannot distinguish a test's write from an external edit
    inside the same test), so whatever is about to be overwritten is preserved
    first and named in the failure. A diagnostic must never be the only copy of
    the work it discards.

    Do not restart this project's own daemon while a test run is in progress:
    a restart re-runs the injector against the real repository exactly like a
    misconfigured test would, and lands inside whichever test's window the
    restart happened to overlap (Plan 00466 N39 widened).
    """
    pid_path = get_pid_path(_REPO_ROOT)
    pid_mtime_before = _daemon_pid_file_mtime(pid_path)
    baseline = _tracked_file_bytes()
    before = _tracked_file_fingerprints()
    yield
    after = _tracked_file_fingerprints()
    pid_mtime_after = _daemon_pid_file_mtime(pid_path)

    mutated = [name for name, fingerprint in after.items() if before.get(name) != fingerprint]
    if not mutated:
        return

    # Preserve first, restore second. The guard cannot tell a test's write from
    # an external edit that landed in the same window, so it must never be the
    # only copy of what it discards.
    restored = []
    preserved_paths = []
    for name in mutated:
        original = baseline.get(name)
        if original is None:
            continue
        preserved = _preserve_rejected_write(name, _REPO_ROOT / name)
        if preserved is not None:
            preserved_paths.append(str(preserved))
        with doc_write_jail.allowed():
            (_REPO_ROOT / name).write_bytes(original)
        restored.append(name)

    culprit_note = ""
    if pid_mtime_before != pid_mtime_after:
        culprit_note = (
            f" This project's own daemon pid file ({pid_path}) changed mtime "
            f"during this test's window ({pid_mtime_before!r} -> "
            f"{pid_mtime_after!r}) — that means an external daemon "
            "restart/start/stop happened WHILE THIS TEST RAN and is LIKELY "
            "the real cause, not this test (though the daemon also touches "
            "its own pid file on an hourly background cadence, unrelated to "
            "a restart, so this is a lead, not a certainty). Do not restart "
            "this project's daemon during a test run."
        )

    raise AssertionError(
        "This test rewrote tracked generated doc(s): "
        + ", ".join(mutated)
        + culprit_note
        + ". Almost always this is DaemonController.initialise() being called "
        "with workspace_root pointing at the real repository — initialise() "
        "runs ClaudeMdInjector as a side effect and will rewrite CLAUDE.md "
        "with whatever handler set the test configured, deleting the guidance "
        "of every handler it did not wire up. Point workspace_root at "
        "tmp_path, or patch ClaudeMdInjector.inject for the duration if the "
        "test genuinely needs this project's own config. "
        "IF NO TEST TOUCHES THESE FILES, suspect an EXTERNAL edit: an editor or "
        "agent that modified a protected file while the suite was running lands "
        "inside some test's window and is attributed to it. This fixture cannot "
        "tell the two apart — it sees only that the bytes changed — so the fix "
        "there is to recover your edit from the preserved copy below and re-run, "
        "not to hunt a test. "
        "Restored to its content at the START OF THIS TEST (not of the session, "
        "which would revert every edit made while the suite ran): "
        + (", ".join(restored) if restored else "nothing to restore")
        + ". The overwritten content was preserved first at: "
        + (", ".join(preserved_paths) if preserved_paths else "nothing preserved")
        + "."
    )


@pytest.fixture(autouse=True)
def recursive_read_limit_out_of_reach(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let no test depend on the host judging a command within half a second.

    Past that limit on the real clock a judgement ends with an error or the cautious
    answer, so a runner that stalls for a moment fails a test about something else. The
    limit is finite, so a judgement that never ends still fails its test. A test about the
    limit sets it, or asks for ``tests.evaluation_deadlines.restore_production_deadlines``.
    """
    monkeypatch.setattr(recursive_search, "EVALUATION_DEADLINE_SECONDS", 60.0)


@pytest.fixture(autouse=True)
def no_protected_file_index_builds_outlive_a_test():
    """Wait for, then forget, any protected-file index build a test started.

    ``index_for`` builds in a background thread that runs ``git`` through
    ``subprocess.run``. A build left running into the next test consumes the
    ``side_effect`` list of a ``subprocess.run`` mock that test patched, and the
    test's own call then raises ``StopIteration``.
    """
    yield
    protected_file_index.reset_index_cache()


@pytest.fixture(autouse=True)
def no_relay_repair_builds(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep ``relay_binary_checker`` from starting a real detached relay build.

    A checkout with the relay enabled and no binary (this repository's default)
    would otherwise start ``relay_repair`` for every test that runs the
    SessionStart handlers against the real project. A test that needs the spawn
    sets ``handler.spawn_repair`` itself.
    """

    def refuse(argv: list[str], log: Path) -> int:
        raise OSError(f"relay repair spawn disabled under pytest: {argv[:3]}")

    monkeypatch.setattr(
        "claude_code_hooks_daemon.handlers.session_start.relay_binary_checker.spawn_detached",
        refuse,
    )


@pytest.fixture(autouse=True)
def no_session_modes_registry_outlives_a_test(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every test with no session-modes registry on the data-layer singleton.

    The registry is built once, bound to whatever ``daemon_untracked_dir`` the
    first caller saw. Without this a registry built in one test stays bound to
    that test's tmp dir, and a later test reads and writes modes there.
    """
    monkeypatch.setattr(data_layer.get_data_layer(), "_session_modes", None)


@pytest.fixture(autouse=True)
def reset_project_context():
    """Reset ProjectContext singleton after each test.

    ProjectContext is a singleton that can only be initialized once per process.
    This fixture ensures it's reset between tests so each test starts fresh.

    This is an autouse fixture, so it runs automatically for every test.
    """
    yield  # Let the test run
    # After test completes, reset ProjectContext
    ProjectContext.reset()


@pytest.fixture
def listed_paths_exist(monkeypatch: pytest.MonkeyPatch) -> None:
    """Read every worktree path a canned listing names as present on this side.

    The canned listings of the reap tests name paths that are not on disk, and the
    side classification (Plan 00646) reads a missing path as made on the other side.
    Opt in with ``pytest.mark.usefixtures("listed_paths_exist")`` when that is not
    the subject under test.
    """
    from claude_code_hooks_daemon.core import worktree_side

    monkeypatch.setattr(worktree_side, "_path_is_missing", lambda _path: False)
