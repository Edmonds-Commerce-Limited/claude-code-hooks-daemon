"""Tests for ProjectContainmentHandler (Plan 00333).

The premise: a write whose target is NAMED outside the repository root is
denied. Every other path rule in this daemon is expressed in repo-relative
coordinates and treats a failed absolute-to-relative conversion as *allow*, so
an out-of-root target escapes them all rather than violating any one of them.
This handler is the one place that owns containment.

Two boundaries are load-bearing and are asserted here rather than assumed:

- **Named targets only.** A PreToolUse hook receives a command string, not
  syscalls, so it cannot see a library's temp file and must not pretend to.
- **Writes only.** Blocking reads would break diagnosis and gain nothing
  durable.
"""

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.support.child_pytest import run_child_pytest

from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.chain import HandlerChain
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.handlers.pre_tool_use.project_containment import (
    ProjectContainmentHandler,
)

_ROOT = Path("/repo")


@pytest.fixture(autouse=True)
def _project_root() -> Any:
    """Pin the repository root so the boundary under test is deterministic.

    A test that needs `ProjectContext.project_root` to behave differently
    (raise, return something else) MUST reconfigure THIS fixture's own
    `mock` (e.g. ``mock.side_effect = ...``) rather than layering a second,
    independent patcher on the same target with `monkeypatch.setattr`
    (Plan 00466 N39): `monkeypatch`'s finalizer runs AFTER this `with
    patch(...)` block has already exited and restored the real classmethod,
    so a second patcher's teardown overwrites it AGAIN -- with whatever it
    captured as "current" at `setattr()` time, which is THIS fixture's own
    `MagicMock`. That leaves `ProjectContext.project_root` permanently
    pointing at a stale mock for the rest of the pytest PROCESS, silently
    corrupting every later test in the same run that calls it.
    """
    with patch("claude_code_hooks_daemon.core.project_context.ProjectContext.project_root") as mock:
        mock.return_value = _ROOT
        yield mock
    # Tripwire (Plan 00466 N39): if some test in this file DID leave a
    # second patcher's teardown behind, `project_root` is no longer the
    # plain classmethod this `with patch(...)` block just restored -- catch
    # it here, at the FIXTURE boundary, rather than as a mystifying failure
    # in some unrelated, later-running test file.
    assert isinstance(ProjectContext.__dict__["project_root"], classmethod), (
        "ProjectContext.project_root leaked past this fixture's teardown "
        "(Plan 00466 N39) -- a test double-patched it instead of "
        "reconfiguring this fixture's own mock"
    )


@pytest.fixture(autouse=True)
def _reset_disclosure_tracker() -> Any:
    reset_data_layer()
    yield
    reset_data_layer()


@pytest.fixture()
def handler() -> ProjectContainmentHandler:
    return ProjectContainmentHandler()


def _write(file_path: str) -> dict[str, Any]:
    return {"tool_name": "Write", "tool_input": {"file_path": file_path, "content": "x"}}


def _bash(command: str, cwd: str | None = None) -> dict[str, Any]:
    hook_input: dict[str, Any] = {"tool_name": "Bash", "tool_input": {"command": command}}
    if cwd is not None:
        hook_input["cwd"] = cwd
    return hook_input


class TestHandlerIdentity:
    def test_display_name(self, handler: ProjectContainmentHandler) -> None:
        assert handler.name == "enforce-project-containment"

    def test_it_runs_before_every_repo_relative_path_rule(
        self, handler: ProjectContainmentHandler
    ) -> None:
        """markdown_organization is 35; for an out-of-root path it has nothing
        to say, so containment must decide first."""
        assert handler.priority < 35

    def test_it_is_terminal(self, handler: ProjectContainmentHandler) -> None:
        assert handler.terminal is True

    def test_it_exposes_its_rule(self, handler: ProjectContainmentHandler) -> None:
        assert [rule.rule_id for rule in handler.get_rules()] == [RuleID.WRITE_OUTSIDE_PROJECT_ROOT]


class TestTheWriteEditSurface:
    def test_an_absolute_path_outside_the_root_matches(
        self, handler: ProjectContainmentHandler
    ) -> None:
        assert handler.matches(_write("/tmp/notes.md")) is True

    def test_a_path_inside_the_root_does_not_match(
        self, handler: ProjectContainmentHandler
    ) -> None:
        assert handler.matches(_write("/repo/untracked/scratch/notes.md")) is False

    def test_the_root_itself_does_not_match(self, handler: ProjectContainmentHandler) -> None:
        assert handler.matches(_write("/repo/README.md")) is False

    def test_a_relative_path_never_matches(self, handler: ProjectContainmentHandler) -> None:
        """A relative path is resolved against the working directory, which the
        daemon cannot know. Guessing would attribute a write to the wrong file,
        and a wrong path is worse than no path."""
        assert handler.matches(_write("untracked/scratch/notes.md")) is False

    def test_a_sibling_checkout_matches(self, handler: ProjectContainmentHandler) -> None:
        """The premise is containment, not a /tmp blocklist."""
        assert handler.matches(_write("/repo-other/notes.md")) is True

    def test_a_path_that_merely_shares_a_prefix_matches(
        self, handler: ProjectContainmentHandler
    ) -> None:
        """``/repo-backup`` starts with ``/repo`` as a STRING but is not under
        it as a PATH. A prefix test rather than a component test would let this
        through, which is how containment checks usually fail."""
        assert handler.matches(_write("/repo-backup/notes.md")) is True

    def test_an_edit_is_covered_too(self, handler: ProjectContainmentHandler) -> None:
        hook_input = {
            "tool_name": "Edit",
            "tool_input": {
                "file_path": "/tmp/notes.md",
                "old_string": "a",
                "new_string": "b",
            },
        }

        assert handler.matches(hook_input) is True

    def test_notebook_edit_is_covered(self, handler: ProjectContainmentHandler) -> None:
        """``get_file_path`` returns None for NotebookEdit, so relying on it
        alone would leave a third write route open."""
        hook_input = {
            "tool_name": "NotebookEdit",
            "tool_input": {"notebook_path": "/tmp/analysis.ipynb", "new_source": "x"},
        }

        assert handler.matches(hook_input) is True


class TestAnInProjectLinkOutOfTheRoot:
    """Plan 00466 N24 review 3 B1: a link inside the root that points outside it.

    Spelled with a run of ``/.`` past PATH_MAX, the path resolved to itself
    rather than through the link, so the Write was allowed.
    """

    @pytest.fixture()
    def linked_root(self, tmp_path: Path, _project_root: Any) -> Path:
        root = tmp_path / "proj"
        root.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        (root / "l_out").symlink_to(outside)
        _project_root.return_value = root
        return root

    @pytest.mark.parametrize("filler", ["", "/." * 2_100, "/" * 4_200])
    def test_a_write_through_the_link_matches(
        self, handler: ProjectContainmentHandler, linked_root: Path, filler: str
    ) -> None:
        assert handler.matches(_write(f"{linked_root}{filler}/l_out/escape.txt")) is True

    def test_a_write_beside_the_link_does_not_match(
        self, handler: ProjectContainmentHandler, linked_root: Path
    ) -> None:
        assert handler.matches(_write(f"{linked_root}{'/.' * 2_100}/inside.txt")) is False


class TestASymlinkLoopFollowedByDotDotOutOfTheRoot:
    """Plan 00466 N24 review 4 R4-B1: a symlink LOOP, then ``..``, then a link out.

    ``utils.realpath`` used to reimplement ``os.path.realpath``'s walk by
    hand. Its symlink-loop handling matched CPython 3.11 but diverged from
    3.13's rewrite of the same algorithm: after hitting the loop, 3.11's own
    ``os.path.realpath`` gives up and appends the rest of the path
    unresolved (so ``..`` cancels lexically and the write never reaches
    ``l_out`` at all), while 3.13 backs out of the loop and keeps resolving,
    reaching ``l_out`` and following it outside the root. A version-dependent
    containment answer is not acceptable for a security check -- review 4
    proved a REAL Write escapes through this shape -- so the handler must
    DENY on every Python version, not merely agree with whichever answer
    ``os.path.realpath`` happens to give. ``_is_within`` achieves this by
    asking ``has_symlink_loop`` directly rather than inferring the loop from
    ``realpath()``'s resolved string.
    """

    @pytest.fixture()
    def looped_root(self, tmp_path: Path, _project_root: Any) -> Path:
        root = tmp_path / "proj"
        root.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        (root / "l_loop").symlink_to(root / "l_loop")  # self-referential loop
        (root / "l_out").symlink_to(outside)
        _project_root.return_value = root
        return root

    def test_it_denies_end_to_end(
        self, handler: ProjectContainmentHandler, looped_root: Path
    ) -> None:
        """Hardcoded DENY -- must hold on every Python version this daemon
        supports, not just whichever one ``os.path.realpath`` currently
        resolves this shape outside the root on."""
        target = f"{looped_root}/l_loop/../l_out/escape.txt"

        assert handler.matches(_write(target)) is True
        assert handler.handle(_write(target)).decision == Decision.DENY

    def test_a_loop_that_never_leaves_the_root_still_denies(
        self, handler: ProjectContainmentHandler, looped_root: Path
    ) -> None:
        """Even when the eventual target stays inside the root, a loop on the
        path is denied outright -- the point is that its resolution cannot be
        trusted, not that this particular target happens to be safe."""
        target = f"{looped_root}/l_loop/../l_loop/inside.txt"

        assert handler.matches(_write(target)) is True
        assert handler.handle(_write(target)).decision == Decision.DENY


class TestTheBashSurface:
    @pytest.mark.parametrize(
        "command",
        [
            "echo hi > /tmp/out.txt",
            "echo hi >> /tmp/out.txt",
            "echo hi | tee /tmp/out.txt",
            "cp /repo/README.md /tmp/copy.md",
        ],
    )
    def test_a_named_out_of_root_write_target_matches(
        self, handler: ProjectContainmentHandler, command: str
    ) -> None:
        assert handler.matches(_bash(command)) is True

    @pytest.mark.parametrize(
        "command",
        [
            "echo hi > /repo/untracked/scratch/out.txt",
            "grep -c pattern /tmp/whatever.log",
            "cat /tmp/whatever.log",
            'OUT=/repo/untracked/o.md; echo hi > "$OUT"',
        ],
    )
    def test_these_do_not_match(self, handler: ProjectContainmentHandler, command: str) -> None:
        """In order: an in-root write, two reads, and a target a literal
        assignment earlier in the call pins inside the root."""
        assert handler.matches(_bash(command)) is False

    @pytest.mark.parametrize(
        "command",
        [
            "D=untracked/scratch/q && python p.py > $D/a.json",
            'D=untracked/scratch/q && python p.py > "$D/a.json"',
            "set -euo pipefail; D=untracked/scratch/q && python p.py > $D/a.json",
        ],
    )
    def test_an_in_root_assignment_joined_by_and_pins_the_target(
        self, handler: ProjectContainmentHandler, command: str
    ) -> None:
        """N320: `&&` after a literal assignment is as good as `;`."""
        assert handler.matches(_bash(command)) is False

    @pytest.mark.parametrize(
        "command",
        [
            "D=/tmp && echo x > $D/a.json",
            'D=/tmp && echo x > "$D/a.json"',
            "D=untracked/scratch/q || echo x > $D/a.json",
        ],
    )
    def test_the_and_join_still_denies_an_out_of_root_or_uncertain_target(
        self, handler: ProjectContainmentHandler, command: str
    ) -> None:
        assert handler.matches(_bash(command)) is True

    def test_a_target_nothing_pins_matches(self, handler: ProjectContainmentHandler) -> None:
        """Plan 00466 N101 round 12, N215: where ``$OUT`` writes is unknown
        until the command runs, so it is judged fail closed."""
        assert handler.matches(_bash('echo hi > "$OUT"')) is True


class TestDestinationFlagsAndPositionalTargets:
    """The shapes `get_bash_write_targets` does not resolve (Plan 00333 T4.5).

    That accessor's premise is "content this command AUTHORED", which is why
    Plan 00260 excluded `cp`/`mv` from the content linters: a copy relocates
    bytes it did not write, so blaming it would report a defect it did not
    introduce. Containment has the opposite premise — any path the command
    WRITES TO loses the file just as thoroughly whether it authored the bytes
    or moved them. Different premise, different target set, so this extraction
    is handler-local rather than a widening of shared infrastructure that 22
    other handlers depend on.
    """

    @pytest.mark.parametrize(
        ("label", "command"),
        [
            ("curl -o", "curl -sSL https://example.com/x -o /tmp/x.sh"),
            ("curl --output", "curl https://example.com/x --output /tmp/x.sh"),
            ("curl --output=", "curl https://example.com/x --output=/tmp/x.sh"),
            ("wget -O", "wget https://example.com/x -O /tmp/x.sh"),
            ("tar -cf", "tar -cf /tmp/a.tar src"),
            ("tar -c -f", "tar -c -f /tmp/a.tar src"),
            ("mkdir", "mkdir -p /tmp/newdir"),
            ("rsync", "rsync -a src/ /tmp/dest/"),
            ("scp", "scp local.txt /tmp/remote.txt"),
        ],
    )
    def test_an_out_of_root_destination_matches(
        self, handler: ProjectContainmentHandler, label: str, command: str
    ) -> None:
        assert handler.matches(_bash(command)) is True, f"{label} reached out-of-root unjudged"

    @pytest.mark.parametrize(
        ("label", "command"),
        [
            ("curl in-repo", "curl https://example.com/x -o /repo/untracked/scratch/x.sh"),
            ("tar in-repo", "tar -cf /repo/untracked/scratch/a.tar src"),
            ("mkdir in-repo", "mkdir -p /repo/untracked/scratch/sub"),
            ("rsync in-repo", "rsync -a src/ /repo/untracked/scratch/"),
        ],
    )
    def test_an_in_repo_destination_does_not_match(
        self, handler: ProjectContainmentHandler, label: str, command: str
    ) -> None:
        assert handler.matches(_bash(command)) is False


class TestRelativeDestinationsResolveAgainstCwd:
    """`_destination_targets` extraction used to skip the cwd join
    `get_bash_write_targets` already performs on its own targets, so two
    commands with identical effect disagreed purely by extraction route: a
    redirect was resolved and denied while an equivalent `curl -o`/`mkdir`/
    `tar -cf`/`rsync` destination stayed relative and walked straight past
    `_is_outside`, which treats every unresolved relative path as
    never-outside.
    """

    @pytest.mark.parametrize(
        ("label", "command"),
        [
            ("curl -o", "curl https://example.com/x -o ../../../tmp/x.sh"),
            ("wget -O", "wget https://example.com/x -O ../../../tmp/x.sh"),
            ("mkdir", "mkdir -p ../../../tmp/newdir"),
            ("tar -cf", "tar -cf ../../../tmp/a.tar src"),
            ("rsync", "rsync -a src/ ../../../tmp/dest/"),
        ],
    )
    def test_a_relative_destination_escaping_the_root_matches(
        self, handler: ProjectContainmentHandler, label: str, command: str
    ) -> None:
        assert (
            handler.matches(_bash(command, cwd="/repo/sub")) is True
        ), f"{label} reached out-of-root unjudged"

    @pytest.mark.parametrize(
        ("label", "command"),
        [
            ("curl -o", "curl https://example.com/x -o ../scratch/x.sh"),
            ("mkdir", "mkdir -p ../scratch/sub"),
        ],
    )
    def test_a_relative_destination_staying_in_the_root_does_not_match(
        self, handler: ProjectContainmentHandler, label: str, command: str
    ) -> None:
        assert handler.matches(_bash(command, cwd="/repo/sub")) is False, label

    def test_with_no_cwd_a_relative_destination_still_never_matches(
        self, handler: ProjectContainmentHandler
    ) -> None:
        """No cwd to resolve against -- guessing would attribute the write to
        the wrong file, so this stays the conservative `allow`, unchanged from
        before the fix."""
        assert handler.matches(_bash("mkdir -p ../../../tmp/newdir")) is False


class TestUnexpandableTokensAreDeclinedNotFabricated:
    """Finding C6 (release review 260907): `_resolve_against_cwd` must decline
    a token needing shell expansion, exactly as the shared accessor
    (`core/utils.py:_resolve_write_target`) already declines it -- not join it
    against cwd into an absolute path that does not exist. Reproduced with cwd
    OUTSIDE the repo root: that is what turns the fabricated path into
    something that reads as out-of-root and gets denied, naming a location the
    shell will never actually write to. With cwd inside the root the same
    fabrication would still be wrong, just invisible (the fabricated path
    happens to land inside and gets allowed).
    """

    @pytest.mark.parametrize(
        ("label", "command"),
        [
            ("dollar-expansion", 'curl https://x -o "$HOME/evil.sh"'),
            ("glob-star", "curl https://x -o out*/evil.sh"),
            ("glob-question", "curl https://x -o out?/evil.sh"),
            ("backtick", 'curl https://x -o "`whoami`/evil.sh"'),
        ],
    )
    def test_an_unexpandable_token_is_declined_not_fabricated(
        self, handler: ProjectContainmentHandler, label: str, command: str
    ) -> None:
        """No path is fabricated, and the token is not denied either (Plan 00483
        A1): where it writes is unknown, so the call is allowed with an advisory
        saying so, never judged as a cwd-joined path."""
        hook_input = _bash(command, cwd="/tmp/work")
        assert handler.matches(hook_input) is True, label
        result = handler.handle(hook_input)
        assert result.decision == Decision.ALLOW, label
        assert result.context, label
        assert "/tmp/work/" not in result.context[0], f"{label} was fabricated into a path"
        assert "unknown until the command runs" in result.context[0], label

    def test_a_leading_tilde_is_EXPANDED_rather_than_declined(
        self, handler: ProjectContainmentHandler, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """`~` was a fifth case here, and it moved out (Plan 00412).

        C6's PRINCIPLE is untouched: a token must never be joined against cwd
        into a path that does not exist. `/tmp/work/~/evil.sh` would be exactly
        that fabrication, and it is still not produced.

        What changed is that declining was not the only alternative. `~/evil.sh`
        expands to `$HOME/evil.sh` deterministically — that is where the shell
        really writes, so naming it is resolution, not fabrication. The other
        four cases have no such expansion available: the daemon cannot know
        what `$HOME` inside quotes, a glob, or a backtick will become.

        `core/utils.py` states the rule and names the cost of the old one: `~`
        is deliberately absent from `_UNEXPANDABLE_CHARACTERS` because Claude's
        memory files live at `~/.claude/projects/*/memory/`, so declining the
        tilde silently unenforces that policy for its most natural spelling.
        Declining here left the same hole in containment — `echo > ~/x` was
        denied while `curl -o ~/x` was allowed.
        """
        monkeypatch.setenv("HOME", "/root")

        assert handler.matches(_bash("curl https://x -o ~/evil.sh", cwd="/tmp/work")) is True

    def test_an_ordinary_relative_token_is_still_resolved_and_denied(
        self, handler: ProjectContainmentHandler
    ) -> None:
        """The decline must not regress the cwd-join this release ships: a
        plain relative token with nothing unexpandable in it is still joined
        against cwd and still denied when that lands outside the root."""
        assert (
            handler.matches(_bash("curl https://x -o ../../tmp/evil.sh", cwd="/repo/sub")) is True
        )


class TestTheNullDeviceIsNotAWriteOutsideTheProject:
    """Plan 00483 Task 3.2 (FP-A): `curl -o /dev/null` writes no file; the
    redirect spelling `> /dev/null` was always allowed."""

    @pytest.mark.parametrize(
        "command",
        [
            "curl -s -o /dev/null -w '%{http_code}' https://example.com",
            "wget -q -O /dev/null https://example.com",
            "curl --output=/dev/null https://example.com",
            "curl --output /dev/null https://example.com",
        ],
    )
    def test_the_null_device_destination_is_allowed(
        self, handler: ProjectContainmentHandler, command: str
    ) -> None:
        assert handler.matches(_bash(command, cwd="/repo")) is False

    @pytest.mark.parametrize(
        "command",
        [
            "curl -o /tmp/x https://example.com",
            "wget -O /tmp/x https://example.com",
            "curl -o /devious/x https://example.com",
        ],
    )
    def test_a_real_outside_destination_still_denies(
        self, handler: ProjectContainmentHandler, command: str
    ) -> None:
        assert handler.matches(_bash(command, cwd="/repo")) is True

    @pytest.mark.parametrize(
        "command",
        [
            "echo x > /dev/shm/out.txt",
            "curl -o /dev/shm/out.txt https://example.com",
            "cp report.md /dev/shm/report.md",
            "tee /dev/shm/x.log < f",
            "echo x > /dev/mqueue/q",
            "echo x > /dev/../tmp/x",
            "cp a /dev/../tmp/x",
            "curl -o /dev/../tmp/x https://example.com",
            "tee /dev/../tmp/x < f",
        ],
    )
    def test_a_real_directory_under_dev_is_an_outside_write(
        self, handler: ProjectContainmentHandler, command: str
    ) -> None:
        """`/dev/shm` is a tmpfs outside the repository, and `/dev/../tmp/x` is
        `/tmp/x` once normalised."""
        assert handler.matches(_bash(command, cwd="/repo")) is True

    @pytest.mark.parametrize(
        "command",
        [
            "echo x > /dev/null",
            "echo x >/dev/stderr",
            "echo x > /dev/stdout",
            "echo x 2>/dev/null",
            "echo x > /dev/tty",
            "echo x > /dev/pts/3",
            "echo x > /dev/fd/2",
            "echo x > /dev/zero",
            "echo x >&2",
            "curl -o /dev/null https://example.com",
        ],
    )
    def test_a_device_node_is_allowed(
        self, handler: ProjectContainmentHandler, command: str
    ) -> None:
        assert handler.matches(_bash(command, cwd="/repo")) is False


class TestTheWorkingDirectoryExpansionsAreResolved:
    """Plan 00483 Task 3.2 (FP-B, in-scope part): `$PWD`, `$(pwd)` and
    `$(git rev-parse --show-toplevel)` are the hook cwd and its repository
    root, so the resolved path is judged like any other."""

    @pytest.fixture()
    def repo(self, tmp_path: Path, _project_root: Any) -> Path:
        root = tmp_path / "repo"
        (root / "sub").mkdir(parents=True)
        (root / ".git").mkdir()
        _project_root.return_value = root
        return root

    @pytest.mark.parametrize(
        "command",
        [
            'echo x > "$PWD/untracked/scratch/x.txt"',
            'echo x > "${PWD}/untracked/scratch/x.txt"',
            'mkdir -p "$(pwd)/untracked/scratch/x"',
            'echo x > "$(git rev-parse --show-toplevel)/untracked/scratch/o.md"',
            'mkdir -p "$(git rev-parse --show-toplevel)/untracked/scratch/x"',
            'curl -o "$PWD/untracked/scratch/x" https://example.com',
        ],
    )
    def test_an_in_project_expansion_is_allowed(
        self, handler: ProjectContainmentHandler, repo: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command, cwd=str(repo / "sub"))) is False

    @pytest.mark.parametrize(
        "command",
        [
            'echo x > "$PWD/../../outside"',
            'echo x > "$(pwd)/../../outside"',
            'echo x > "$(git rev-parse --show-toplevel)/../outside"',
            'curl -o "$PWD/../../outside" https://example.com',
            'mkdir -p "$(git rev-parse --show-toplevel)/../outside"',
        ],
    )
    def test_an_expansion_that_leaves_the_project_denies(
        self, handler: ProjectContainmentHandler, repo: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command, cwd=str(repo / "sub"))) is True

    @pytest.mark.parametrize(
        "command",
        [
            'cd /tmp && echo x > "$PWD/x"',
            'pushd /tmp; echo x > "$(pwd)/x"',
            'PWD=/tmp; echo x > "$PWD/x"',
            'echo x > "$PWDX/x"',
            r"echo hi > ${PWD:-\}/a/b/c}/../../../zz",
            "echo hi > ${PWD:-'}'/a/b/c}/../../../zz",
            'echo x > "$TMPDIR/x"',
            'echo x > "$(git rev-parse --git-dir)/x"',
        ],
    )
    def test_anything_else_stays_unknown_and_denies(
        self, handler: ProjectContainmentHandler, repo: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command, cwd=str(repo / "sub"))) is True

    def test_no_repository_above_the_cwd_leaves_the_toplevel_unresolved(
        self, handler: ProjectContainmentHandler, tmp_path: Path, _project_root: Any
    ) -> None:
        _project_root.return_value = tmp_path
        command = 'echo x > "$(git rev-parse --show-toplevel)/x"'
        assert handler.matches(_bash(command, cwd=str(tmp_path))) is True


class TestATrailingSlashCopyDestination:
    """Finding I2: `cp report.md /tmp/` is the most natural spelling of the
    thing this handler exists to stop, and it used to vanish entirely."""

    def test_a_trailing_slash_destination_matches(self, handler: ProjectContainmentHandler) -> None:
        assert handler.matches(_bash("cp /repo/README.md /tmp/")) is True

    def test_it_names_the_expanded_file_not_the_bare_directory(
        self, handler: ProjectContainmentHandler
    ) -> None:
        """The reported path is `dest/<basename>` -- the file that is actually
        written -- not `/tmp` itself, which nothing writes to directly."""
        result = handler.handle(_bash("cp /repo/README.md /tmp/"))

        assert result.reason is not None
        assert "/tmp/README.md" in result.reason


class TestOutputFlagsAreCommandKeyed:
    """`-o` does not mean "output file" everywhere, and guessing that it does
    is how a containment guard starts denying reads.

    `grep -o` means only-matching and takes NO argument, so a blind "token
    after -o" rule would read the PATTERN as a destination. With a pattern
    like `/tmp/foo` that is a denial of a command that writes nothing at all.
    """

    def test_grep_only_matching_is_not_a_destination(
        self, handler: ProjectContainmentHandler
    ) -> None:
        assert handler.matches(_bash("grep -o /tmp/foo somefile.txt")) is False

    def test_sort_output_flag_is_not_assumed(self, handler: ProjectContainmentHandler) -> None:
        """An unlisted command's `-o` is left alone rather than guessed at."""
        assert handler.matches(_bash("somecmd -o /tmp/out.txt")) is False

    def test_tar_without_a_create_flag_is_reading_not_writing(
        self, handler: ProjectContainmentHandler
    ) -> None:
        """`tar -xf /tmp/a.tar` EXTRACTS FROM that path — it is a read."""
        assert handler.matches(_bash("tar -xf /tmp/a.tar")) is False


class TestNestedShells:
    """A quoted inner command is still a command."""

    @pytest.mark.parametrize(
        "command",
        [
            'sh -c "echo hi > /tmp/x"',
            'bash -c "echo hi > /tmp/x"',
            "sh -c 'curl https://example.com -o /tmp/x'",
        ],
    )
    def test_a_write_inside_a_nested_shell_matches(
        self, handler: ProjectContainmentHandler, command: str
    ) -> None:
        assert handler.matches(_bash(command)) is True

    def test_a_nested_shell_writing_in_repo_does_not_match(
        self, handler: ProjectContainmentHandler
    ) -> None:
        assert handler.matches(_bash('sh -c "echo hi > /repo/untracked/x"')) is False

    def test_an_interpreter_one_liner_is_out_of_scope(
        self, handler: ProjectContainmentHandler
    ) -> None:
        """Deliberately NOT matched, and asserted so the limit is visible.

        Resolving what `python3 -c` writes means running it, which a PreToolUse
        hook must never do. The resident guidance states this rather than
        letting a clean command imply containment.
        """
        assert handler.matches(_bash("python3 -c \"open('/tmp/x','w')\"")) is False


class TestACdInsideACompoundBodyKeepsLaterTargetsInDoubt:
    """A `cd` inside a loop body moves where the later writes land (Plan 00586 Task 1.8, H)."""

    @pytest.mark.parametrize(
        "command",
        [
            "cd sub && for x in a; do cd /tmp; echo hi > x; done",
            "cd sub && while true; do cd /tmp; echo hi > x; done",
            "cd sub && if true; then cd /tmp; echo hi > x; fi",
            "cd sub && { cd /tmp; echo hi > x; }",
        ],
    )
    def test_a_write_after_a_cd_out_of_the_project_inside_a_body_matches(
        self, handler: ProjectContainmentHandler, command: str
    ) -> None:
        assert handler.matches(_bash(command, cwd="/repo")) is True

    @pytest.mark.parametrize(
        "command",
        [
            "cd sub && for x in a; do cd ..; echo hi > x; done",
            "cd sub && while true; do cd ..; echo hi > x; done",
            "cd sub && if true; then cd ..; echo hi > x; fi",
        ],
    )
    def test_a_relative_cd_inside_a_body_leaves_the_write_in_doubt(
        self, handler: ProjectContainmentHandler, command: str
    ) -> None:
        """Where a relative `cd` lands depends on whether the body runs, so the write is denied.

        An absolute `cd /tmp` lands outside the project whichever way the body goes, so the
        pins above cannot tell a followed `cd` from one kept in doubt; a relative one can
        (the independent review of PR 272 found the gap by removing the doubt).
        """
        assert handler.matches(_bash(command, cwd="/repo")) is True

    def test_the_same_body_with_the_cd_kept_inside_the_project_does_not_match(
        self, handler: ProjectContainmentHandler
    ) -> None:
        command = "cd sub && for x in a; do cd /repo/sub; echo hi > x; done"
        assert handler.matches(_bash(command, cwd="/repo")) is False


class TestReadsAreNeverBlocked:
    @pytest.mark.parametrize("tool", ["Read", "Grep", "Glob"])
    def test_a_read_shaped_tool_never_matches(
        self, handler: ProjectContainmentHandler, tool: str
    ) -> None:
        hook_input = {"tool_name": tool, "tool_input": {"file_path": "/tmp/whatever.log"}}

        assert handler.matches(hook_input) is False


class TestTheDenial:
    def test_it_denies(self, handler: ProjectContainmentHandler) -> None:
        assert handler.handle(_write("/tmp/notes.md")).decision == Decision.DENY

    def test_it_names_the_offending_path(self, handler: ProjectContainmentHandler) -> None:
        result = handler.handle(_write("/tmp/notes.md"))

        assert result.reason is not None
        assert "/tmp/notes.md" in result.reason

    def test_it_names_the_sanctioned_location(self, handler: ProjectContainmentHandler) -> None:
        """A guard that blocks without naming the alternative just obstructs."""
        result = handler.handle(_write("/tmp/notes.md"))

        assert result.reason is not None
        assert "untracked/scratch" in result.reason

    def test_it_names_every_offending_bash_target(self, handler: ProjectContainmentHandler) -> None:
        """A command can write two files; reporting one sends the reader back
        for a second denial."""
        result = handler.handle(_bash("echo a > /tmp/one.txt && echo b > /tmp/two.txt"))

        assert result.reason is not None
        assert "/tmp/one.txt" in result.reason
        assert "/tmp/two.txt" in result.reason

    def test_a_non_matching_input_is_allowed(self, handler: ProjectContainmentHandler) -> None:
        """Defensive: handle() must not deny what matches() would not select."""
        assert handler.handle(_write("/repo/README.md")).decision == Decision.ALLOW


class TestEvaluationErrorIsAnAdvisory:
    """Plan 00466 N11 and Plan 00483 A1: `matches()`/`handle()` never propagate an
    exception, and an exception never denies: the call is allowed with an advisory."""

    def test_an_uninitialised_project_root_is_an_advisory(
        self, handler: ProjectContainmentHandler, _project_root: Any
    ) -> None:
        """Reconfigures the class-wide `_project_root` fixture's OWN mock
        rather than layering a second `monkeypatch.setattr` patcher on the
        same target (Plan 00466 N39) -- see that fixture's docstring."""

        def _raise() -> Path:
            raise RuntimeError("ProjectContext not initialized")

        _project_root.side_effect = _raise
        hook_input = _write("/tmp/notes.md")

        assert handler.matches(hook_input) is True
        result = handler.handle(hook_input)
        assert result.decision == Decision.ALLOW
        assert result.context
        assert "could NOT fully judge" in result.context[0]
        assert "RuntimeError" in result.context[0]

    def test_the_advisory_never_echoes_the_exception_message(
        self, handler: ProjectContainmentHandler, _project_root: Any
    ) -> None:
        _project_root.side_effect = RuntimeError("a message that must never be echoed")
        result = handler.handle(_write("/tmp/notes.md"))

        assert result.decision == Decision.ALLOW
        assert "must never be echoed" not in " ".join(result.context or [])
        assert "must never be echoed" not in (result.guidance or "")

    @pytest.mark.parametrize(
        ("command", "judged"),
        [
            ("git merge --no-ff -q topic -F - <<'EOF'\nit's a merge\nEOF", True),
            ("git commit -q -F - <<'EOF'\nit's a merge\nEOF", True),
            ("git mymerge --no-ff -q topic -F - <<'EOF'\nit's a merge\nEOF", False),
        ],
    )
    def test_an_apostrophe_in_a_git_data_heredoc_is_not_an_evaluation_error(
        self, handler: ProjectContainmentHandler, command: str, judged: bool
    ) -> None:
        """N437 (#85): `git merge` reads its heredoc as data, so the tokeniser
        is not asked to read an apostrophe body as shell; an unknown subcommand
        still is."""
        result = handler.handle(_bash(command))

        assert result.decision == Decision.ALLOW
        assert ("could NOT fully judge" not in " ".join(result.context or [])) is judged

    def test_only_the_finding_rule_is_declared(self, handler: ProjectContainmentHandler) -> None:
        assert {rule.rule_id for rule in handler.get_rules()} == {RuleID.WRITE_OUTSIDE_PROJECT_ROOT}


class TestDispatchKeyMalformedToolInput:
    """M-2 (Plan 00466 review 3): a companion pin to
    secret_file_guard's own -- `_dispatch_key` here already tolerates a
    malformed `tool_input` (`json.dumps(..., default=str)` handles `None`/a
    list/a string), so these are expected to pass even before the review 3
    wrap; they pin that fact rather than reproduce a live bug, and guard
    against the SAME `_dispatch_key`-outside-the-wrapper shape being
    reintroduced here later.
    """

    @pytest.mark.parametrize("bad_tool_input", [None, [], "not-a-dict"])
    def test_matches_does_not_raise(
        self, handler: ProjectContainmentHandler, bad_tool_input: object
    ) -> None:
        hook_input = {"tool_name": "Write", "tool_input": bad_tool_input}

        # Never raises -- whatever the verdict, it must be reached safely.
        handler.matches(hook_input)

    @pytest.mark.parametrize("bad_tool_input", [None, [], "not-a-dict"])
    def test_handle_alone_never_raises(
        self, handler: ProjectContainmentHandler, bad_tool_input: object
    ) -> None:
        hook_input = {"tool_name": "Write", "tool_input": bad_tool_input}

        # No preceding matches() call -- exercises _take_cached's own
        # unwrapped _dispatch_key call on a cache miss.
        handler.handle(hook_input)

    def test_dispatch_key_falls_back_to_repr_for_an_unsortable_key(
        self, handler: ProjectContainmentHandler, caplog: pytest.LogCaptureFixture
    ) -> None:
        """n-2 (Plan 00466 review 3): the ``repr()`` fallback path
        (``_dispatch_key``'s own ``except TypeError``) was previously
        untested -- a dict with MIXED key types makes
        ``json.dumps(..., sort_keys=True)`` raise ``TypeError`` trying to
        compare an ``int`` key against a ``str`` one."""
        hook_input = {"tool_name": "Write", "tool_input": {1: "a", "b": "c"}}

        # Never raises -- the repr() fallback is exercised, not a crash.
        handler.matches(hook_input)
        handler.handle(hook_input)
        assert "falling back to repr()" in caplog.text


class TestMatchesAndHandleShareOneEvaluation:
    """m2 (Plan 00466 guard-defects review 2): ``matches()`` and ``handle()``
    each independently called ``_offending_targets_or_error`` -- so a
    TRANSIENT raise seen by ``matches()`` (denied, correctly, via the error
    route) could be silently overwritten by a clean re-evaluation inside
    ``handle()``, turning a correct DENY into an ALLOW for a call
    ``matches()`` itself already flagged.
    """

    def test_a_transient_raise_seen_by_matches_is_not_erased_by_handle(
        self, handler: ProjectContainmentHandler
    ) -> None:
        calls = {"count": 0}

        def _flaky() -> Path:
            calls["count"] += 1
            if calls["count"] == 1:
                raise RuntimeError("transient failure, first call only")
            return _ROOT

        with patch.object(ProjectContainmentHandler, "_resolved_root", staticmethod(_flaky)):
            hook_input = _write("/tmp/notes.md")
            assert handler.matches(hook_input) is True  # advisory route
            result = handler.handle(hook_input)
        assert result.decision == Decision.ALLOW
        assert result.context
        assert "RuntimeError" in result.context[0]


class TestChainLevelFailClosedBehaviour:
    """n4 (Plan 00466 guard-defects review 2): every prior N11/m1/m2 test in
    this file calls ``matches()``/``handle()`` directly, not through
    ``HandlerChain.execute(..., strict_mode=False)`` -- the property
    actually claimed.
    """

    def test_a_handle_tail_exception_still_denies_through_the_chain(
        self, handler: ProjectContainmentHandler, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _raise(self: object, *_args: object, **_kwargs: object) -> None:
            raise RuntimeError("synthetic chain-level failure")

        monkeypatch.setattr("claude_code_hooks_daemon.core.rule.RuleFormatter.verbose", _raise)
        chain = HandlerChain()
        chain.add(handler)
        hook_input = _write("/tmp/notes.md")

        result = chain.execute(hook_input, strict_mode=False)
        assert result.result.decision == Decision.DENY

    def test_an_evaluation_exception_is_an_allow_through_the_chain(
        self, handler: ProjectContainmentHandler, _project_root: Any
    ) -> None:
        """Reconfigures the class-wide `_project_root` fixture's OWN mock
        rather than layering a second `monkeypatch.setattr` patcher on the
        same target (Plan 00466 N39) -- see that fixture's docstring."""

        def _raise() -> Path:
            raise RuntimeError("synthetic chain-level evaluation failure")

        _project_root.side_effect = _raise
        chain = HandlerChain()
        chain.add(handler)
        hook_input = _write("/tmp/notes.md")

        result = chain.execute(hook_input, strict_mode=False)
        assert result.result.decision == Decision.ALLOW


class TestHandleTailFailsClosed:
    """m1 (Plan 00466 guard-defects review 2): ``_offending_targets_or_error``
    only guarantees reaching a VERDICT. Once ``handle()`` has a real match it
    does further work UNWRAPPED -- the disclosure tracker, ``RuleFormatter``,
    string building -- and an exception there used to propagate straight out
    of ``handle()``, which a non-strict chain treats as "no match": ALLOW,
    for a call that had a genuine out-of-root write target.
    """

    def test_data_layer_lookup_exception_still_denies(
        self, handler: ProjectContainmentHandler, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _raise() -> None:
            raise RuntimeError("synthetic get_data_layer failure")

        monkeypatch.setattr(
            "claude_code_hooks_daemon.handlers.pre_tool_use.project_containment.get_data_layer",
            _raise,
        )
        hook_input = _write("/tmp/notes.md")

        assert handler.matches(hook_input) is True
        result = handler.handle(hook_input)
        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert "/tmp/notes.md" in result.reason

    def test_rule_formatter_exception_still_denies(
        self, handler: ProjectContainmentHandler, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _raise(self: object, *_args: object, **_kwargs: object) -> None:
            raise RuntimeError("synthetic RuleFormatter.verbose failure")

        monkeypatch.setattr("claude_code_hooks_daemon.core.rule.RuleFormatter.verbose", _raise)
        hook_input = _write("/tmp/notes.md")

        assert handler.matches(hook_input) is True
        result = handler.handle(hook_input)
        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert "/tmp/notes.md" in result.reason

    def test_unhashable_transcript_path_still_denies(
        self, handler: ProjectContainmentHandler
    ) -> None:
        hook_input = _write("/tmp/notes.md")
        hook_input["transcript_path"] = ["not", "a", "string"]

        assert handler.matches(hook_input) is True
        result = handler.handle(hook_input)
        assert result.decision == Decision.DENY


class TestTheAllowlist:
    def test_it_is_empty_by_default(self, handler: ProjectContainmentHandler) -> None:
        """A declared exemption is a decision; an assumed one is a hole."""
        assert handler.matches(_write("/tmp/notes.md")) is True

    def test_a_configured_path_is_permitted(self, handler: ProjectContainmentHandler) -> None:
        handler._allowed_external_paths = ["/tmp/blessed"]

        assert handler.matches(_write("/tmp/blessed/notes.md")) is False

    def test_an_exemption_does_not_leak_to_siblings(
        self, handler: ProjectContainmentHandler
    ) -> None:
        handler._allowed_external_paths = ["/tmp/blessed"]

        assert handler.matches(_write("/tmp/blessed-not-really/notes.md")) is True

    def test_an_unrelated_path_is_still_denied(self, handler: ProjectContainmentHandler) -> None:
        handler._allowed_external_paths = ["/tmp/blessed"]

        assert handler.matches(_write("/tmp/elsewhere/notes.md")) is True


class TestTheClaudeHomeDirectoryIsAllowed:
    """Claude Code's own state directory is not scratch, and is not ephemeral.

    Owner ruling: writes to the Claude home directory can and should be
    allowed. Under ccy it is mapped back into the bind mount, so it has the
    durability property this guard exists to protect — the reason `/tmp` is
    refused does not apply to it.

    This does NOT re-open Claude auto-memory. `markdown_organization` blocks
    `~/.claude/projects/*/memory/*.md` on its own premise (untracked knowledge
    bypasses review), via a raw-string marker rule evaluated independently of
    this handler. The two rules are deliberately separate: containment asks
    "is it durable?", the memory rule asks "is it reviewable?", and a path can
    fail the second while passing the first.
    """

    def test_the_claude_home_directory_is_permitted(
        self, handler: ProjectContainmentHandler, tmp_path: Path
    ) -> None:
        claude_home = tmp_path / "claude-home"
        with patch.dict("os.environ", {"CLAUDE_CONFIG_DIR": str(claude_home)}):
            assert handler.matches(_write(str(claude_home / "settings.json"))) is False

    def test_a_nested_path_under_it_is_permitted(
        self, handler: ProjectContainmentHandler, tmp_path: Path
    ) -> None:
        claude_home = tmp_path / "claude-home"
        with patch.dict("os.environ", {"CLAUDE_CONFIG_DIR": str(claude_home)}):
            target = claude_home / "projects" / "slug" / "notes.md"
            assert handler.matches(_write(str(target))) is False

    def test_a_sibling_that_merely_shares_the_prefix_is_still_denied(
        self, handler: ProjectContainmentHandler, tmp_path: Path
    ) -> None:
        claude_home = tmp_path / "claude-home"
        with patch.dict("os.environ", {"CLAUDE_CONFIG_DIR": str(claude_home)}):
            assert handler.matches(_write(str(tmp_path / "claude-home-backup" / "x.md"))) is True

    def test_it_falls_back_to_the_default_location(
        self, handler: ProjectContainmentHandler
    ) -> None:
        """With no CLAUDE_CONFIG_DIR set, the documented default applies."""
        with patch.dict("os.environ", {}, clear=False):
            import os

            os.environ.pop("CLAUDE_CONFIG_DIR", None)
            target = Path.home() / ".claude" / "settings.json"

            assert handler.matches(_write(str(target))) is False

    def test_the_allowance_can_be_switched_off(
        self, handler: ProjectContainmentHandler, tmp_path: Path
    ) -> None:
        """An environment that does NOT map the Claude home durably can refuse
        it: there, it is as ephemeral as any other container path."""
        claude_home = tmp_path / "claude-home"
        handler._allow_claude_home = False

        with patch.dict("os.environ", {"CLAUDE_CONFIG_DIR": str(claude_home)}):
            assert handler.matches(_write(str(claude_home / "settings.json"))) is True

    def test_unrelated_out_of_root_paths_are_unaffected(
        self, handler: ProjectContainmentHandler, tmp_path: Path
    ) -> None:
        """Control: the allowance must not become a general amnesty."""
        with patch.dict("os.environ", {"CLAUDE_CONFIG_DIR": str(tmp_path / "claude-home")}):
            assert handler.matches(_write("/tmp/notes.md")) is True

    def test_the_home_comes_from_the_shared_config_dir_resolver(
        self, handler: ProjectContainmentHandler, tmp_path: Path
    ) -> None:
        """Plan 00468 G13: one resolver answers "where is the Claude home?" for
        every handler, so this one cannot drift from the agent resolver."""
        claude_home = tmp_path / "resolved-home"
        with patch(
            "claude_code_hooks_daemon.handlers.pre_tool_use.project_containment.claude_config_dir",
            return_value=claude_home,
        ):
            assert handler.matches(_write(str(claude_home / "plugins" / "data" / "x"))) is False


class TestTheSessionsOwnClaudeHome:
    """Plan 00468 G10: the daemon's environment is fixed at start, so a
    session run with a different ``CLAUDE_CONFIG_DIR`` or ``HOME`` has its own
    Claude home. The payload names that session's transcript, which Claude
    Code keeps at ``<config dir>/projects/<name>/<session>.jsonl``, so the
    session's home is read from it, per call."""

    @staticmethod
    def _in_session(hook_input: dict[str, Any], transcript: Path) -> dict[str, Any]:
        hook_input["transcript_path"] = str(transcript)
        return hook_input

    def test_the_session_home_named_by_its_transcript_is_permitted(
        self, handler: ProjectContainmentHandler, tmp_path: Path
    ) -> None:
        session_home = tmp_path / "session-home"
        transcript = session_home / "projects" / "-repo" / "abc.jsonl"
        target = session_home / "plugins" / "data" / "p" / "NOTE.md"
        with patch.dict("os.environ", {"CLAUDE_CONFIG_DIR": str(tmp_path / "daemon-home")}):
            assert handler.matches(self._in_session(_write(str(target)), transcript)) is False

    def test_a_transcript_of_another_shape_grants_nothing(
        self, handler: ProjectContainmentHandler, tmp_path: Path
    ) -> None:
        """Only the exact ``<home>/projects/<name>/<file>.jsonl`` shape names a
        home; anything else would turn an arbitrary directory into one."""
        elsewhere = tmp_path / "elsewhere"
        transcript = elsewhere / "logs" / "abc.jsonl"
        target = elsewhere / "NOTE.md"
        with patch.dict("os.environ", {"CLAUDE_CONFIG_DIR": str(tmp_path / "daemon-home")}):
            assert handler.matches(self._in_session(_write(str(target)), transcript)) is True

    def test_a_relative_transcript_path_grants_nothing(
        self, handler: ProjectContainmentHandler, tmp_path: Path
    ) -> None:
        transcript = Path("home") / "projects" / "-repo" / "abc.jsonl"
        with patch.dict("os.environ", {"CLAUDE_CONFIG_DIR": str(tmp_path / "daemon-home")}):
            assert handler.matches(self._in_session(_write("/tmp/x.md"), transcript)) is True

    def test_refusing_the_claude_home_refuses_the_sessions_too(
        self, handler: ProjectContainmentHandler, tmp_path: Path
    ) -> None:
        handler._allow_claude_home = False
        session_home = tmp_path / "session-home"
        transcript = session_home / "projects" / "-repo" / "abc.jsonl"
        target = session_home / "settings.json"
        assert handler.matches(self._in_session(_write(str(target)), transcript)) is True


_SCRATCHPAD = "/tmp/claude-0/-workspace/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa/scratchpad"


def _with_scratchpad(
    hook_input: dict[str, Any], scratchpad: str | None = _SCRATCHPAD
) -> dict[str, Any]:
    """The hook payload as Claude Code sends it: ``scratchpad_dir`` alongside
    ``session_id`` and ``cwd`` when the harness provisioned one."""
    if scratchpad is not None:
        hook_input["scratchpad_dir"] = scratchpad
    return hook_input


class TestTheHarnessScratchpadIsAllowed:
    """Claude Code's system prompt tells the agent to put temp files in a
    per-session scratchpad under the system temp directory, and names that
    directory in every hook payload as ``scratchpad_dir``. Denying it made the
    harness and this guard contradict each other on every session (Plan 00362
    Task 1.4). The allowance is exactly the directory the harness names --
    taken from the payload, never inferred from a path shape -- so nothing
    else under the temp directory is re-opened.
    """

    def test_a_write_into_the_scratchpad_is_permitted(
        self, handler: ProjectContainmentHandler
    ) -> None:
        assert handler.matches(_with_scratchpad(_write(f"{_SCRATCHPAD}/notes.md"))) is False

    def test_a_nested_path_under_it_is_permitted(self, handler: ProjectContainmentHandler) -> None:
        assert handler.matches(_with_scratchpad(_write(f"{_SCRATCHPAD}/a/b/notes.md"))) is False

    def test_a_bash_redirect_into_it_is_permitted(self, handler: ProjectContainmentHandler) -> None:
        assert handler.matches(_with_scratchpad(_bash(f"echo hi > {_SCRATCHPAD}/out.txt"))) is False

    def test_the_session_directory_beside_it_is_still_denied(
        self, handler: ProjectContainmentHandler
    ) -> None:
        """The harness names the scratchpad, not its parent: a sibling such as
        the session's ``tasks/`` directory is the harness's own, not ours."""
        session_dir = str(Path(_SCRATCHPAD).parent)

        assert handler.matches(_with_scratchpad(_write(f"{session_dir}/tasks/x.json"))) is True

    def test_another_sessions_scratchpad_is_still_denied(
        self, handler: ProjectContainmentHandler
    ) -> None:
        other = "/tmp/claude-0/-workspace/bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb/scratchpad/x.md"

        assert handler.matches(_with_scratchpad(_write(other))) is True

    def test_a_sibling_that_merely_shares_the_prefix_is_still_denied(
        self, handler: ProjectContainmentHandler
    ) -> None:
        assert handler.matches(_with_scratchpad(_write(f"{_SCRATCHPAD}-backup/x.md"))) is True

    def test_without_the_payload_field_nothing_is_inferred(
        self, handler: ProjectContainmentHandler
    ) -> None:
        """A path that merely LOOKS like a scratchpad is not one. The harness
        names the directory or it does not; the guard never guesses."""
        assert handler.matches(_write(f"{_SCRATCHPAD}/notes.md")) is True

    @pytest.mark.parametrize("scratchpad", ["", "relative/scratchpad"])
    def test_a_malformed_field_grants_nothing(
        self, handler: ProjectContainmentHandler, scratchpad: str
    ) -> None:
        assert handler.matches(_with_scratchpad(_write("/tmp/notes.md"), scratchpad)) is True

    def test_unrelated_out_of_root_paths_are_unaffected(
        self, handler: ProjectContainmentHandler
    ) -> None:
        """Control: the allowance must not become a general amnesty for /tmp."""
        assert handler.matches(_with_scratchpad(_write("/tmp/notes.md"))) is True

    def test_the_denial_names_the_scratchpad_when_one_exists(
        self, handler: ProjectContainmentHandler
    ) -> None:
        """A denied write elsewhere under /tmp is told BOTH sanctioned places,
        and which one is durable."""
        result = handler.handle(_with_scratchpad(_write("/tmp/notes.md")))

        assert result.reason is not None
        assert _SCRATCHPAD in result.reason
        assert "untracked/scratch" in result.reason


class TestClaudeMdGuidance:
    def test_it_publishes_resident_guidance(self, handler: ProjectContainmentHandler) -> None:
        guidance = handler.get_claude_md()

        assert guidance is not None
        assert "untracked/scratch" in guidance

    def test_it_says_the_harness_scratchpad_is_allowed(
        self, handler: ProjectContainmentHandler
    ) -> None:
        """The guidance must not contradict the harness's own system prompt:
        it says the scratchpad is allowed, and that durable work still
        belongs in the repository."""
        guidance = handler.get_claude_md()

        assert guidance is not None
        assert "scratchpad" in guidance
        assert "durable" in guidance


class TestATildeIsADestinationLikeAnyOther:
    """Plan 00412: `~/x` escaped containment via the flag route.

    Two resolvers in this repository turn a write destination into an absolute
    path. `core.utils._resolve_write_target` EXPANDS a leading `~`; this
    handler's `_resolve_against_cwd` declined it and returned the token
    unchanged — and an unresolved, relative-looking token is treated as
    never-outside, so the write was allowed.

    `core/utils.py` does not merely differ, it documents the opposite rule:
    `~` is deliberately absent from `_UNEXPANDABLE_CHARACTERS` because a
    leading tilde is a deterministic expansion of HOME that this process can
    perform exactly, and "must not be declined" — naming Claude's own memory
    files under `~/.claude/projects/*/memory/` as the policy that would
    otherwise go unenforced for its most natural spelling.

    The redirect route already denied `~`. Only the flag route did not, so the
    verdict depended on the spelling rather than on where the bytes land.
    """

    _HOME = "/root"

    @pytest.fixture(autouse=True)
    def _home(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("HOME", self._HOME)

    def test_a_tilde_destination_flag_is_denied(self, handler: ProjectContainmentHandler) -> None:
        assert handler.matches(_bash("curl -s https://x/y -o ~/x.sh", cwd="/workspace")) is True

    def test_the_redirect_spelling_is_denied_too(self, handler: ProjectContainmentHandler) -> None:
        """The route that was already correct must stay correct."""
        assert handler.matches(_bash("echo hi > ~/notes.txt", cwd="/workspace")) is True

    def test_a_bare_tilde_is_denied(self, handler: ProjectContainmentHandler) -> None:
        assert handler.matches(_bash("curl -s https://x/y -o ~", cwd="/workspace")) is True

    def test_another_users_home_is_still_declined(self, handler: ProjectContainmentHandler) -> None:
        """`~otheruser` is not expandable from HOME, so it must stay declined.

        Naming the wrong file is worse than naming none: guessing another
        account's home would report a location the shell will not write to.
        """
        assert handler.matches(_bash("curl -s https://x/y -o ~someone/x.sh", cwd="/workspace")) is (
            False
        )

    def test_a_tilde_path_inside_the_project_is_allowed(
        self, handler: ProjectContainmentHandler, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Expanding is not the same as denying — a HOME inside the repo passes.

        Without this, the fix could have been "treat every `~` as outside",
        which would be right for the wrong reason and wrong as soon as anyone
        set HOME to a project path.
        """
        monkeypatch.setenv("HOME", str(handler._resolved_root()))

        assert handler.matches(_bash("curl -s https://x/y -o ~/in-repo.txt", cwd="/workspace")) is (
            False
        )


class TestAnUnresolvedRootDoesNotLockOutTargetlessCommands:
    """Plan 00466 N90.

    ``matches()`` used to resolve the project root before checking whether the
    command names any write target at all. When the root cannot be resolved
    (three test harnesses route events without initialising ``ProjectContext``
    to prove this), that made EVERY command deny, ahead of every lower-priority
    handler -- including one that writes nothing. The fix returns early when
    ``_named_targets()`` is empty, before the root is ever resolved, and stays
    fail-closed for a command that does name a target.
    """

    def test_a_no_target_command_is_allowed_even_when_the_root_is_unresolved(
        self, handler: ProjectContainmentHandler, _project_root: Any
    ) -> None:
        _project_root.side_effect = RuntimeError(
            "ProjectContext not initialized. "
            "Call ProjectContext.initialize(config_path) during daemon startup."
        )

        assert handler.matches(_bash("git status")) is False
        _project_root.assert_not_called()

    def test_a_targeted_command_is_an_advisory_when_the_root_is_unresolved(
        self, handler: ProjectContainmentHandler, _project_root: Any
    ) -> None:
        _project_root.side_effect = RuntimeError(
            "ProjectContext not initialized. "
            "Call ProjectContext.initialize(config_path) during daemon startup."
        )

        hook_input = _write("/tmp/notes.md")

        assert handler.matches(hook_input) is True
        result = handler.handle(hook_input)
        assert result.decision == Decision.ALLOW
        assert result.context

    def test_a_raise_while_naming_targets_is_an_advisory(
        self, handler: ProjectContainmentHandler
    ) -> None:
        """The early return sits inside the wrapper, so a fault in
        ``_named_targets`` itself is an advisory, never an empty list."""

        def _raise(self: object, _hook_input: object) -> list[str]:
            raise RuntimeError("synthetic target-naming failure")

        with patch.object(ProjectContainmentHandler, "_named_targets", _raise):
            hook_input = _bash("git status")
            assert handler.matches(hook_input) is True
            result = handler.handle(hook_input)
        assert result.decision == Decision.ALLOW
        assert result.context


class TestProjectRootDoublePatchDoesNotLeakAcrossFiles:
    """Plan 00466 N39 regression: the polluter/victim PAIR from the
    bisection, run together in one pytest PROCESS -- the shape the leak
    actually needs to reproduce (the polluter's `monkeypatch` teardown ran
    AFTER this file's `_project_root` fixture had already restored the real
    classmethod, in the SAME process, for a LATER test to inherit). Neither
    test alone shows the defect; this is why the pair, not either file's
    own suite, is what pins it.
    """

    def test_the_polluter_and_a_victim_pass_together_in_one_process(self, tmp_path: Path) -> None:
        polluter = (
            "tests/unit/handlers/pre_tool_use/test_project_containment.py"
            "::TestEvaluationErrorIsAnAdvisory"
            "::test_an_uninitialised_project_root_is_an_advisory"
        )
        victim = (
            "tests/unit/handlers/test_absolute_path.py"
            "::TestAbsolutePathHandler"
            "::test_handle_omits_the_example_rather_than_guessing_a_root"
        )
        completed = run_child_pytest(
            ["-p", "no:xdist", "-q", polluter, victim],
            cwd=Path(__file__).resolve().parents[4],
            tmp_path=tmp_path,
            explain="the polluter/victim pair failed together (Plan 00466 N39 regression)",
        )
        assert "2 passed" in completed.stdout


class TestUnreadableCommandText:
    """Plan 00466 N120: bash runs every complete command before one it cannot
    parse, and text the tokeniser cannot read may write anywhere. Judged
    through ``HandlerChain`` with the client-default non-strict mode.
    """

    _DELIMITERS = (
        ("'my-notes'", "my-notes"),
        ("EOF-1", "EOF-1"),
        ("END.MD", "END.MD"),
        ("\\EOF", "EOF"),
        ('"EOF-1"', "EOF-1"),
        ('E"O"F', "EOF"),
    )

    @staticmethod
    def _decide(handler: ProjectContainmentHandler, command: str) -> Any:
        chain = HandlerChain()
        chain.add(handler)
        return chain.execute(_bash(command, cwd=str(_ROOT)), strict_mode=False).result

    @pytest.mark.parametrize(
        "command",
        [
            'echo x > /opt/o.md\nx="u',
            "cat > /opt/n.md <<<'EOF'\n)\"\nEOF",
            "cat > /opt/n.md <<<'EOF'\necho it's",
            'cat > /opt/o.md <<<hi\nx="u',
        ],
    )
    def test_the_write_before_an_unreadable_line_denies_as_outside(
        self, handler: ProjectContainmentHandler, command: str
    ) -> None:
        result = self._decide(handler, command)
        assert result.decision == Decision.DENY
        assert RuleID.WRITE_OUTSIDE_PROJECT_ROOT in (result.reason or "")

    @pytest.mark.parametrize(("opener", "closer"), _DELIMITERS)
    def test_a_prose_heredoc_outside_the_root_denies(
        self, handler: ProjectContainmentHandler, opener: str, closer: str
    ) -> None:
        result = self._decide(handler, f"cat > /opt/o.md <<{opener}\nit's done\n{closer}")
        assert result.decision == Decision.DENY
        assert RuleID.WRITE_OUTSIDE_PROJECT_ROOT in (result.reason or "")

    @pytest.mark.parametrize(("opener", "closer"), _DELIMITERS)
    def test_the_same_heredoc_inside_the_root_is_allowed(
        self, handler: ProjectContainmentHandler, opener: str, closer: str
    ) -> None:
        result = self._decide(handler, f"cat > /repo/o.md <<{opener}\nit's done\n{closer}")
        assert result.decision == Decision.ALLOW

    def test_an_unterminated_ansi_c_string_is_an_advisory(
        self, handler: ProjectContainmentHandler
    ) -> None:
        result = self._decide(handler, "echo $'it > /opt/x")
        assert result.decision == Decision.ALLOW
        assert result.context
        assert "could not be read" in result.context[0]

    @pytest.mark.parametrize(
        "command",
        [
            "echo $'it\\'s' > /opt/x",
            "echo $'it\\'s' > /opt/x \\'",
            "echo a#b > /opt/o.md",
            "curl http://x/#frag > /opt/f",
            "echo $'it\\'s' && mkdir /opt/newdir",
            "echo $'it\\'s' && curl -o /opt/f http://x",
            "echo x > $'/opt/a\\x41'",
        ],
    )
    def test_text_shlex_misreads_without_raising_is_read_as_bash_reads_it(
        self, handler: ProjectContainmentHandler, command: str
    ) -> None:
        """shlex starts a comment inside a word and does not know ANSI-C
        quoting, and neither raises: on main each of these was allowed while
        bash wrote outside the root."""
        result = self._decide(handler, command)
        assert result.decision == Decision.DENY
        assert RuleID.WRITE_OUTSIDE_PROJECT_ROOT in (result.reason or "")

    @pytest.mark.parametrize(
        "command",
        ["echo x # > /opt/o.md", "echo 'a #b' > /repo/o.md", "echo $'it\\'s' > /repo/o.md"],
    )
    def test_a_comment_or_an_in_root_ansi_c_write_is_allowed(
        self, handler: ProjectContainmentHandler, command: str
    ) -> None:
        assert self._decide(handler, command).decision == Decision.ALLOW

    def test_an_unreadable_tail_after_an_in_root_write_is_an_advisory(
        self, handler: ProjectContainmentHandler
    ) -> None:
        result = self._decide(handler, 'echo x > /repo/in.md\nx="u')
        assert result.decision == Decision.ALLOW
        assert result.context
        assert "could not be read" in result.context[0]

    def test_an_unreadable_heredoc_body_does_not_deny(
        self, handler: ProjectContainmentHandler
    ) -> None:
        result = self._decide(handler, "cat > /repo/a.md <<EOF\nit's > /opt/b\nEOF")
        assert result.decision == Decision.ALLOW

    @pytest.mark.parametrize(
        "command",
        [
            "cat <<$'EOF'\nbody\nEOF\necho hi > /opt/x",
            'cat <<$"EOF"\nbody\nEOF\necho hi > /opt/x',
            "cat <<$(echo)\nbody\n$(echo)\necho hi > /opt/x",
            "cat <<a$(echo x)b\nbody\na$(echo x)b\necho hi > /opt/x",
            "cat > /repo/o.md $'\\' <<'EOF' '\\'\necho hi > /opt/x\nEOF",
        ],
    )
    def test_the_line_after_a_closer_bash_reads_is_judged(
        self, handler: ProjectContainmentHandler, command: str
    ) -> None:
        """Plan 00466 N120 (round 9d): a delimiter spelled with ``$'...'``,
        ``$"..."`` or a substitution, and an ANSI-C string holding a ``<<``,
        made the scanner read a later command as body. Main denied the first
        three; the branch at 79d3104e4 allowed all five."""
        result = self._decide(handler, command)
        assert result.decision == Decision.DENY
        assert RuleID.WRITE_OUTSIDE_PROJECT_ROOT in (result.reason or "")

    @pytest.mark.parametrize(
        "command",
        [
            "cat > /repo/o.md <<$'EOF'\nit's prose\nEOF",
            "cat > /repo/o.md <<$(echo)\nit's prose\n$(echo)",
        ],
    )
    def test_those_heredocs_still_keep_prose_out_of_the_tokeniser(
        self, handler: ProjectContainmentHandler, command: str
    ) -> None:
        assert self._decide(handler, command).decision == Decision.ALLOW

    def test_a_body_that_never_closes_is_an_advisory(
        self, handler: ProjectContainmentHandler
    ) -> None:
        result = self._decide(handler, "cat > /repo/a.md <<EOF\nbody\necho hi > /opt/x")
        assert result.decision == Decision.ALLOW
        assert result.context
        assert "unbalanced quote or heredoc" in result.context[0]


class TestARedirectIsJudgedWhereTheChainsCdLandsIt:
    """Ledger N403: a relative target is joined to the directory the chain's
    ``cd`` moves reach, not to the hook cwd. Every DENY command below is only
    parsed here, never run."""

    @pytest.fixture()
    def repo(self, tmp_path: Path, _project_root: Any) -> Path:
        root = tmp_path / "repo"
        (root / "sub").mkdir(parents=True)
        (root / ".git").mkdir()
        _project_root.return_value = root
        return root

    @pytest.mark.parametrize(
        "command",
        [
            "cd sub && echo x > ../x",
            "cd sub && echo x | tee y",
            "cd sub && echo x | tee ../y",
            "cd sub && curl -o ../z https://example.com",
            "cd sub && cd .. && echo x > out",
            "cd $PWD/sub && echo x > out",
            'cd "$PWD/sub" && echo x > out',
            'cd "$(git rev-parse --show-toplevel)" && echo x > untracked/scratch/x',
            "(cd /tmp) && echo x > x",
            "echo x > x && cd /tmp",
            "cd sub; echo x > y",
            "OUT=../x; cd sub && echo x > $OUT",
        ],
    )
    def test_a_target_that_lands_inside_the_repository_is_allowed(
        self, handler: ProjectContainmentHandler, repo: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command, cwd=str(repo))) is False

    @pytest.mark.parametrize(
        "command",
        [
            "cd sub/deep && echo x > ../../untracked/f",
            "cd sub && cd deep && echo x > ../../untracked/f",
        ],
    )
    def test_a_deep_cd_then_a_relative_redirect_back_into_the_repository_is_allowed(
        self, handler: ProjectContainmentHandler, repo: Path, command: str
    ) -> None:
        """N747: `../..` from two levels down lands back at the repository root."""
        (repo / "sub" / "deep").mkdir()
        assert handler.matches(_bash(command, cwd=str(repo))) is False

    @pytest.mark.parametrize(
        "command",
        [
            # The peer seat's exact shape (daemon v3.76.0, N747).
            "cd src-go && mkdir -p ../untracked/scratch && timeout 300 go test ./x/ -run 'X' "
            "> ../untracked/scratch/t1.txt 2>&1; echo rc=$?; cat ../untracked/scratch/t1.txt",
            "cd src-go && mkdir -p ../untracked/scratch",
            "cd src-go && mkdir -p ../untracked/scratch && echo x > ../untracked/scratch/t1.txt",
            "(cd src-go && mkdir -p ../u && echo x > ../u/t1.txt)",
            "(cd src-go && mkdir -p ../u && echo x > ../u/t1.txt); echo rc=$?",
            "cd src-go && cd .. && mkdir -p u && echo x > u/t1.txt",
            "cd src-go || exit 1; echo x > ../t1.txt",
        ],
    )
    def test_the_peer_shape_and_variants_land_inside_and_are_allowed(
        self, handler: ProjectContainmentHandler, repo: Path, command: str
    ) -> None:
        (repo / "src-go").mkdir()
        hook_input = _bash(command, cwd=str(repo))
        assert handler.matches(hook_input) is False

    @pytest.mark.parametrize(
        "command",
        [
            "cd src-go && mkdir -p ../../x && echo x > ../../x/t1.txt",
            "cd src-go && mkdir -p ../untracked && echo x > ../../t1.txt; echo rc=$?",
            "cd src-go && mkdir -p ../untracked; echo x > ../../t1.txt",
            "cd .. && mkdir -p u && echo x > u/t1.txt",
            "cd link && mkdir -p ../u && echo x > t1.txt",
            "cd link && echo x > t1.txt",
            # A `;` or `||` after a chain means the `cd` may have failed, so the
            # later write is also read from the start directory, where `../` escapes.
            "cd src-go && mkdir -p ../u; echo x > ../u/t1.txt; echo rc=$?",
            "cd src-go; mkdir -p ../u && echo x > ../u/t1.txt",
            "cd src-go && true || echo x > ../u/t1.txt",
            "cd src-go || echo no; echo x > ../t1.txt",
            "cd src-go || exit 1; echo x > ../../t1.txt",
            # The shell that reads or is given its commands still has redirections of its own.
            "cd /srv && bash <<'EOF' > o.txt\nls\nEOF",
            "cd /srv && bash > o.txt <<'EOF'\nls\nEOF",
            "cd /srv && bash <<< 'ls' > o.txt",
            "cd src-go && bash <<'EOF' > ../../o.txt\nls\nEOF",
            "cd /srv && bash -c 'ls' > o.txt",
        ],
    )
    def test_a_relative_write_that_escapes_after_a_cd_stays_denied(
        self, handler: ProjectContainmentHandler, repo: Path, tmp_path: Path, command: str
    ) -> None:
        (repo / "src-go").mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        (repo / "link").symlink_to(outside)
        hook_input = _bash(command, cwd=str(repo))
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).decision == Decision.DENY

    def test_the_peer_shape_with_an_absolute_cd_is_allowed(
        self, handler: ProjectContainmentHandler, repo: Path
    ) -> None:
        """N747: the report's `cd /abs/src-go && mkdir -p ../x && ... > ../x/f; echo; cat`."""
        (repo / "src-go").mkdir()
        command = (
            f"cd {repo}/src-go && mkdir -p ../untracked/scratch && timeout 300 go test ./x/ "
            "-run 'X' > ../untracked/scratch/t1.txt 2>&1; echo rc=$?; "
            "cat ../untracked/scratch/t1.txt"
        )
        assert handler.matches(_bash(command, cwd=str(repo))) is False

    @pytest.mark.parametrize(
        "command",
        [
            'cd "$UNKNOWN_DIR" && mkdir -p ../u && echo x > ../u/t1.txt',
            "cd src-go && cd - && echo x > ../t1.txt",
        ],
    )
    def test_a_cd_that_cannot_be_placed_is_never_guessed_and_says_so(
        self, handler: ProjectContainmentHandler, repo: Path, command: str
    ) -> None:
        (repo / "src-go").mkdir()
        result = handler.handle(_bash(command, cwd=str(repo)))
        assert result.decision == Decision.ALLOW
        assert result.context

    @pytest.mark.parametrize(
        "command",
        [
            "cd /tmp && echo x > x",
            "cd .. && cd .. && echo x > x",
            "cd .. && echo x > x",
            "cd sub && echo x > ../../x",
            "pushd /tmp && echo x > x",
            "(cd /tmp && echo x > x)",
            "cd /tmp; echo x > x",
            "cd /tmp && echo x | tee y",
            "cd /tmp && curl -o y https://example.com",
            "cd ~ && echo x > x",
            "cd sub && echo x > /tmp/x",
            "echo x > /tmp/x",
            'cd "$(git rev-parse --show-toplevel)" && echo x > ../x',
            "cd /tmp || cd sub; echo x > x",
            # `cd sub;` may fail and leave the command where it started, so
            # `../x` is also read from there.
            "cd sub; echo x > ../x",
        ],
    )
    def test_a_target_that_lands_outside_the_repository_is_denied(
        self, handler: ProjectContainmentHandler, repo: Path, command: str
    ) -> None:
        hook_input = _bash(command, cwd=str(repo))
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).decision == Decision.DENY

    @pytest.mark.parametrize("command", ['cd "$UNKNOWN" && echo x > x', "cd dir/* && echo x > x"])
    def test_a_directory_that_cannot_be_placed_is_not_judged_and_says_so(
        self, handler: ProjectContainmentHandler, repo: Path, command: str
    ) -> None:
        hook_input = _bash(command, cwd=str(repo))
        assert handler.matches(hook_input) is True
        result = handler.handle(hook_input)
        assert result.decision == Decision.ALLOW
        assert result.context
        assert "cd" in result.context[0]

    def test_a_cd_that_cannot_be_placed_costs_nothing_when_the_command_writes_nothing(
        self, handler: ProjectContainmentHandler, repo: Path
    ) -> None:
        assert handler.matches(_bash('cd "$UNKNOWN" && ls', cwd=str(repo))) is False

    def test_a_cd_that_cannot_be_placed_costs_nothing_for_an_absolute_target(
        self, handler: ProjectContainmentHandler, repo: Path
    ) -> None:
        command = f'cd "$UNKNOWN" && echo x > {repo}/untracked/scratch/x'
        assert handler.matches(_bash(command, cwd=str(repo))) is False

    def test_with_no_cwd_nothing_is_joined(
        self, handler: ProjectContainmentHandler, repo: Path
    ) -> None:
        assert handler.matches(_bash("cd /tmp && echo x > x")) is False

    @pytest.mark.parametrize(
        "command",
        [
            "D=/tmp; cd $D && echo x > x",
            "D=/tmp && cd $D && echo x > x",
            'D=/tmp; cd "${D}" && echo x > x',
            "D=/tmp; cd $D/sub && echo x | tee y",
        ],
    )
    def test_a_cd_through_a_literal_assignment_is_placed_and_denied(
        self, handler: ProjectContainmentHandler, repo: Path, command: str
    ) -> None:
        hook_input = _bash(command, cwd=str(repo))
        assert handler.matches(hook_input) is True
        result = handler.handle(hook_input)
        assert result.decision == Decision.DENY

    def test_a_cd_through_a_variable_that_lands_inside_is_allowed(
        self, handler: ProjectContainmentHandler, repo: Path
    ) -> None:
        assert handler.matches(_bash("D=sub; cd $D && echo x > ../x", cwd=str(repo))) is False

    def test_a_combined_closer_reads_the_outer_loop_redirect_before_the_loop(
        self, handler: ProjectContainmentHandler, repo: Path
    ) -> None:
        command = "for i in 1; do cd /tmp; { true; } done > x"
        assert handler.matches(_bash(command, cwd=str(repo))) is False

    @pytest.mark.parametrize(
        "command", ["D=/tmp; pushd $D && echo x > x", "D=/tmp; (cd $D && echo x > x)"]
    )
    def test_a_variable_move_is_denied_as_the_literal_move_is(
        self, handler: ProjectContainmentHandler, repo: Path, command: str
    ) -> None:
        # Both are advisories, not denies, on main: the `$D` move cannot be placed there.
        assert handler.handle(_bash(command, cwd=str(repo))).decision == Decision.DENY

    def test_a_cd_through_a_variable_nothing_pins_is_an_advisory_not_a_deny(
        self, handler: ProjectContainmentHandler, repo: Path
    ) -> None:
        hook_input = _bash("D=/tmp; cd $E && echo x > x", cwd=str(repo))
        assert handler.handle(hook_input).decision == Decision.ALLOW

    @pytest.mark.parametrize(
        "command",
        [
            "{ cd /tmp && make; } > x",
            "{ cd /tmp && make; } 2> err.log",
            "if true; then cd /tmp && make; fi > x",
            "while false; do cd /tmp; done > x",
            "for i in 1; do cd /tmp; done > x",
        ],
    )
    def test_a_redirect_on_a_group_is_read_before_the_group_opened(
        self, handler: ProjectContainmentHandler, repo: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command, cwd=str(repo))) is False

    @pytest.mark.parametrize(
        "command",
        [
            "cd /tmp && { make; } > x",
            "{ true; } > /tmp/x",
            "cd /tmp && if true; then make; fi > x",
            "{ cd /tmp; } && echo x > x",
            "{ cd /tmp; }; echo x > x",
        ],
    )
    def test_a_group_redirect_still_lands_where_the_shell_was(
        self, handler: ProjectContainmentHandler, repo: Path, command: str
    ) -> None:
        hook_input = _bash(command, cwd=str(repo))
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).decision == Decision.DENY

    @pytest.mark.parametrize(
        "command",
        [
            "case x in x) cd /tmp;; esac > x",
            "case x in a|b) cd /tmp;; esac > x",
            "case x in a) cd /tmp;; b) true;; esac > x",
            "( cd sub && case x in a) true;; esac > x )",
            "{ cd /tmp; } | cat > x",
            "( cd /tmp ) | cat > x",
            "cd /tmp | cat > x",
            "{ cd /tmp; } | cat; echo x > x",
            "f() { cd /tmp; }; echo x > x",
            "function f { cd /tmp; }; echo x > x",
            "function f() { cd /tmp; }; echo x > x",
        ],
    )
    def test_a_move_the_shell_never_makes_is_not_carried(
        self, handler: ProjectContainmentHandler, repo: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command, cwd=str(repo))) is False

    @pytest.mark.parametrize(
        "command",
        [
            "case x in x) cd /tmp;; esac; echo x > x",
            "case x in x) cd /tmp;; esac && echo x > x",
            "( cd /tmp && case x in a) true;; esac; echo x > x )",
            "cd /tmp && { true; } | cat > x",
            "f() { cd /tmp; }; f; echo x > x",
            "f() { cd /tmp; }; f && echo x > x",
            "function f { cd /tmp; }; f && echo x > x",
            "files=()\n{ cd /tmp; ls; }\necho x > out.txt",
            "arr=()\n{ cd /tmp; }\necho x > x",
            "arr=(); { cd /tmp; }; echo x > x",
            "arr=(); { cd /tmp; }\necho x > x",
            "case x in a) cd /tmp;& b) true;; esac; echo x > x",
            "case x in a) cd /tmp;;& b) true;; esac; echo x > x",
            "cd /tmp && case x in a|b) true;; esac; echo x > x",
            "x=$(cd /tmp && case y in y) true;; esac; echo x > x)",
            "cd /tmp && a |& b > x",
            "ls | { cd /tmp; cat > y; }",
            "true | { cd /tmp; echo x > y; }",
            "true | { cd /tmp && echo x > y; }",
            "true | { cd /tmp\necho x > y\n}",
            "true |(cd /tmp; echo x > y)",
            "true | (cd /tmp; echo x > y)",
            "(cd src && ls | cat)&& echo x > ../y",
            "(cd src && ls | cat) && echo x > ../y",
            "(cd src; git status | cat); echo x > ../y",
            "echo $(cd src && ls | wc -l) > ../y",
            "f() { cd /tmp; }; g=f; $g; echo x > y",
            'f() { cd /tmp; }; "$@"; echo x > y',
        ],
    )
    def test_a_move_the_shell_does_make_still_denies(
        self, handler: ProjectContainmentHandler, repo: Path, command: str
    ) -> None:
        hook_input = _bash(command, cwd=str(repo))
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).decision == Decision.DENY

    @pytest.mark.parametrize(
        "command",
        ["x | cd /tmp && echo x > y", "x | cd /tmp; echo x > y", "x |& cd /tmp; echo x > y"],
    )
    def test_a_cd_in_a_bare_last_stage_ends_with_the_pipeline(
        self, handler: ProjectContainmentHandler, repo: Path, command: str
    ) -> None:
        """Bash runs the last stage in a subshell, so `y` lands in the start directory."""
        hook_input = _bash(command, cwd=str(repo))
        assert not handler.matches(hook_input)


class TestACompoundBodyRunsWhereTheChainsCdLanded:
    """Plan 00587 (GitHub #195): a redirect inside a loop, `if`, group or
    subshell body that follows a `cd` is joined to the `cd` target."""

    @pytest.fixture()
    def repo(self, tmp_path: Path, _project_root: Any) -> Path:
        root = tmp_path / "repo"
        (root / "sub").mkdir(parents=True)
        (root / ".git").mkdir()
        _project_root.return_value = root
        return root

    @pytest.mark.parametrize(
        "command",
        [
            "cd sub && for x in a; do echo hi 2>>../loop.err; done",
            "cd sub && while true; do echo hi > ../x; done",
            "cd sub && until false; do echo hi > ../x; done",
            "cd sub && if true; then echo hi > ../x; fi",
            "cd sub && { echo hi > ../x; }",
            "cd sub && ( echo hi > ../x )",
            "cd sub && for x in a; do echo hi | tee ../x; done",
        ],
    )
    def test_a_body_target_that_stays_inside_is_allowed(
        self, handler: ProjectContainmentHandler, repo: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command, cwd=str(repo))) is False

    @pytest.mark.parametrize(
        "command",
        [
            "cd /tmp && for x in a; do echo hi > x; done",
            "cd /tmp && while true; do echo hi > x; done",
            "cd /tmp && until false; do echo hi > x; done",
            "cd /tmp && if true; then echo hi > x; fi",
            "cd /tmp && { echo hi > x; }",
            "cd /tmp && ( echo hi > x )",
            "cd sub && for x in a; do echo hi > ../../x; done",
            "cd sub && if true; then echo hi > ../../x; fi",
            "cd sub && { echo hi > ../../x; }",
            "cd sub && ( echo hi > ../../x )",
            "for x in a; do echo hi > ../x; done && cd sub",
            # The body runs even when the cd failed, so it may run from the start directory.
            "cd sub ; for x in a; do echo hi > ../x; done",
            "cd sub || echo no; for x in a; do echo hi > ../x; done",
        ],
    )
    def test_a_body_target_that_lands_outside_is_still_denied(
        self, handler: ProjectContainmentHandler, repo: Path, command: str
    ) -> None:
        hook_input = _bash(command, cwd=str(repo))
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).decision == Decision.DENY

    def test_a_target_before_the_cd_is_judged_from_the_start_directory(
        self, handler: ProjectContainmentHandler, repo: Path
    ) -> None:
        command = "for x in a; do echo hi > ../x; done; cd sub"
        hook_input = _bash(command, cwd=str(repo))
        assert handler.handle(hook_input).decision == Decision.DENY


class TestScratchLifecycleGuidance:
    """Plan 00627 Task 7.1: the deny and the guidance carry the scratch lifecycle."""

    def test_guidance_says_session_dir_ttl_and_filing(self) -> None:
        from claude_code_hooks_daemon.utils.scratch_dir import SCRATCH_LIFECYCLE_GUIDANCE

        guidance = ProjectContainmentHandler().get_claude_md()
        assert guidance is not None
        assert SCRATCH_LIFECYCLE_GUIDANCE in guidance


class TestCodeModeCdPrefix:
    """Code Mode runs `cd '<dir>' && <cmd>`: a relative write resolves against <dir>."""

    @pytest.mark.parametrize(
        ("directory", "command", "expected"),
        [
            ("/repo", "echo hi > x.txt", False),
            ("/repo/with space", "echo hi > x.txt", False),
            ("/repo/with space", "echo hi > ../x.txt", False),
            ("/repo", "echo hi > ../x.txt", True),
            ("/repo/with space", "echo hi > ../../x.txt", True),
            ("/tmp/out dir", "echo hi > x.txt", True),
            ("/repo", "echo hi > /tmp/x.txt", True),
        ],
    )
    def test_the_write_is_judged_against_the_cd_target(
        self,
        handler: ProjectContainmentHandler,
        directory: str,
        command: str,
        expected: bool,
    ) -> None:
        prefixed = _bash(f"cd '{directory}' && {command}", cwd="/repo")
        assert handler.matches(prefixed) is expected
        assert handler.matches(_bash(command, cwd=directory)) is expected
