"""Plan 00672 case 3 (GitHub #1075 binding conditions): a command the guard could not judge warns.

The rule: a command the secret guard could NOT judge is ALLOWED with a not-judged
warning that names the case that fired (never one combined cause listing several);
a literal protected path anywhere in the command still denies and wins; and a
finding where no protected name matched never carries the "mentions a protected
path" heading. Each test names the binding condition it pins (a to h).

Protected-path fixtures come from ``test_secret_file_guard_certain_roots`` and are
built inside ``tmp_path``. RED tests fail on v3.80.16 for the stated reason; the
``inverse`` tests pass today and keep a literal protected path denied.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import (
    _PROTECTED,
    project,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import evaluation_clock
from claude_code_hooks_daemon.utils import secret_file_matching as sfm
from claude_code_hooks_daemon.utils.resolution_failure import (
    LinkUnresolvedError,
    ResolutionFailedError,
    UncertainReadRootError,
    UnscannedWordError,
)

_ = project

#: The heading a finding that matched no protected name must not carry (condition f).
_MENTION_HEADING = "mentions a protected path"
#: A literal protected path, in a segment of its own.
_LITERAL_READ = f"cat x/sub/{_PROTECTED}"
#: The nested-quote substitution of condition e, `P` naming an ordinary file.
_NESTED_QUOTE = 'P=c/clean.txt; bash -c "$(cat "$P")"'
#: The constant the fix adds to the guard module for the redirected script's own deadline.
_NESTED_DEADLINE_CONSTANT = "REDIRECTED_SCRIPT_DEADLINE_SECONDS"
#: A file fed to an interpreter that the guard cannot read (condition b).
_STDIN_UNREADABLE = "bash -s < c/no-such-script.sh"


def _said(command: str, root: Path) -> tuple[Decision, str]:
    """The decision on one Bash command and everything the guard said about it."""
    handler = SecretFileGuardHandler()
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(root),
    }
    if not handler.matches(hook_input):
        return Decision.ALLOW, ""
    result = handler.handle(hook_input)
    said = [result.reason or "", result.guidance or "", *(result.context or [])]
    return result.decision, "\n".join(said)


def _assert_the_literals_own_deny(said: str) -> None:
    """The deny is the literal's: the mention heading, the protected name, no give-up text.

    With `_evaluate` patched to raise, today's code denies EVERYTHING, so a bare
    ``DENY`` proves nothing. These assertions force the fix to judge a literal
    segment independently of a raising `_evaluate`: a literal deny wins in either order.
    """
    assert _MENTION_HEADING in said, said
    assert _PROTECTED in said, said
    assert "could NOT fully judge" not in said, said
    assert "runs text the guard did not see" not in said, said


def _raising(error: Exception) -> Any:
    def raiser(*_args: object, **_kwargs: object) -> None:
        raise error

    return raiser


#: Each raising site with the text that identifies ITS case (condition a).
_SITES: list[tuple[Exception, str]] = [
    (
        UncertainReadRootError("word", "synthetic eval of generated text"),
        "synthetic eval of generated text",
    ),
    (UnscannedWordError("word", "synthetic unplaced move"), "synthetic unplaced move"),
    (LinkUnresolvedError("word", "synthetic link loop"), "synthetic link loop"),
    (ResolutionFailedError("synthetic resolution error"), "synthetic resolution error"),
]
_SITE_IDS = ["uncertain-root", "unscanned-word", "unresolved-link", "resolution-failed"]


class TestConditionAEveryNotJudgedAdvisoryNamesItsCase:
    """Each raising site passes its own case into the message, and no other site's."""

    @pytest.mark.parametrize(("error", "case"), _SITES, ids=_SITE_IDS)
    def test_the_message_names_the_case_that_fired(
        self,
        project: Path,
        monkeypatch: pytest.MonkeyPatch,
        error: Exception,
        case: str,
    ) -> None:
        """RED now: a deny carrying one combined cause that never says the site's own case."""
        monkeypatch.setattr(SecretFileGuardHandler, "_evaluate", _raising(error))
        decision, said = _said("echo hello", project)
        assert decision == Decision.ALLOW, said
        assert case in said, said

    @pytest.mark.parametrize(("error", "case"), _SITES, ids=_SITE_IDS)
    def test_the_message_does_not_list_the_other_causes(
        self,
        project: Path,
        monkeypatch: pytest.MonkeyPatch,
        error: Exception,
        case: str,
    ) -> None:
        """RED now: the combined cause text lists ANSI-C quoting, extended globs and more."""
        monkeypatch.setattr(SecretFileGuardHandler, "_evaluate", _raising(error))
        _decision, said = _said("echo hello", project)
        assert "ANSI-C" not in said, said
        assert "startup file" not in said, said
        assert "recursive read" not in said, said
        assert case in said, said

    def test_a_variable_root_with_a_plain_path_names_a_variable_root(self, project: Path) -> None:
        """RED now: `diff -r` over `$S/<a> $S/<b>` is blamed on a glob or `..` it does not hold."""
        decision, said = _said("diff -r --exclude=x $UNSET_S/a $UNSET_S/b", project)
        assert decision == Decision.ALLOW, said
        assert "a variable root whose value is unknown" in said, said
        assert "beside a glob or `..`" not in said

    def test_a_tree_read_after_a_variable_cd_is_allowed_with_a_warning(self, project: Path) -> None:
        """`cd $UNSET/x` is a move the guard cannot place, so what `.` holds is unknown."""
        decision, said = _said("cd $UNSET/x && grep -r foo .", project)
        assert decision == Decision.ALLOW, said
        assert "could NOT fully judge" in said, said
        assert _MENTION_HEADING not in said, said


#: Real commands that reach the uncertain-root and unscanned-word sites (condition g, real).
_REAL_GIVE_UPS = [
    pytest.param("diff -r $UNSET_S/a $UNSET_S/b", id="uncertain-root"),
    pytest.param("cd $UNSET/x && grep -r foo .", id="tree-after-a-variable-cd"),
]


class TestAFolderNobodyCanList:
    """A glob over a folder outside the project that the guard's user cannot list."""

    @pytest.fixture
    def closed(self, tmp_path_factory: pytest.TempPathFactory, monkeypatch: Any) -> Path:
        """An existing folder whose listing, and the status of what it holds, is refused."""
        folder = tmp_path_factory.mktemp("spool") / "closed"
        folder.mkdir()
        listing, status = os.scandir, os.stat

        def refused(path: Any) -> bool:
            return isinstance(path, str | Path) and str(path).startswith(str(folder))

        def scandir(path: Any = ".") -> Any:
            if refused(path):
                raise PermissionError(13, "Permission denied", str(path))
            return listing(path)

        def stat(path: Any, *args: Any, **kwargs: Any) -> Any:
            if refused(path) and str(path) != str(folder):
                raise PermissionError(13, "Permission denied", str(path))
            return status(path, *args, **kwargs)

        monkeypatch.setattr(os, "scandir", scandir)
        monkeypatch.setattr(os, "stat", stat)
        return folder

    @pytest.mark.parametrize("options", ["", "-d "])
    def test_listing_what_it_holds_is_allowed(
        self, project: Path, closed: Path, options: str
    ) -> None:
        decision, said = _said(f"ls {options}{closed}/*", project)
        assert decision is Decision.ALLOW, said
        assert "raised an error" not in said, said

    def test_reading_what_it_holds_warns_naming_the_glob(self, project: Path, closed: Path) -> None:
        decision, said = _said(f"cat {closed}/*", project)
        assert decision is Decision.ALLOW, said
        assert f"{closed}/*" in said, said

    def test_a_literal_protected_path_beside_it_still_denies(
        self, project: Path, closed: Path
    ) -> None:
        decision, said = _said(f"ls -d {closed}/*; {_LITERAL_READ}", project)
        assert decision is Decision.DENY, said


class TestConditionGLiteralWinsBesideARealGiveUp:
    """A literal protected read beside a real not-judged command is the literal's own deny.

    Real commands, not injection: both orders, and the deny carries the mention
    heading and the protected name, never the give-up text.
    """

    @pytest.mark.parametrize("give_up", _REAL_GIVE_UPS)
    @pytest.mark.parametrize("order", ["give-up-first", "literal-first"])
    def test_the_literal_denies_in_either_order(
        self, project: Path, give_up: str, order: str
    ) -> None:
        """RED now for the heading or the give-up text: the deny is the give-up's, not the literal's."""
        command = (
            f"{give_up}; {_LITERAL_READ}"
            if order == "give-up-first"
            else f"{_LITERAL_READ}; {give_up}"
        )
        decision, said = _said(command, project)
        assert decision == Decision.DENY, said
        _assert_the_literals_own_deny(said)


class TestConditionBStdinUnreadable:
    """A file fed to an interpreter that cannot be read: allow, and say the text was not seen."""

    def test_an_unreadable_stdin_file_is_allowed_with_a_warning(self, project: Path) -> None:
        """RED now: denied ('Denied because this command feeds a file ... stdin')."""
        decision, said = _said(_STDIN_UNREADABLE, project)
        assert decision == Decision.ALLOW, said
        assert "runs text the guard did not see" in said, said
        assert "c/no-such-script.sh" in said, said

    def test_a_literal_protected_path_beside_it_still_denies(self, project: Path) -> None:
        """Inverse safety (condition g), PASS now: the literal wins over the warning."""
        decision, said = _said(f"{_STDIN_UNREADABLE}; {_LITERAL_READ}", project)
        assert decision == Decision.DENY, said
        _assert_the_literals_own_deny(said)

    def test_a_readable_stdin_file_naming_a_protected_path_still_denies(
        self, project: Path
    ) -> None:
        """Inverse, PASS now: a file that CAN be read stays judged; its protected hit denies."""
        (project / "c" / "reads.sh").write_text(f"cat x/sub/{_PROTECTED}\n")
        decision, said = _said("bash -s < c/reads.sh", project)
        assert decision == Decision.DENY, said


class TestConditionCUnresolvedLink:
    """A word that cannot be resolved through a link: allow, naming what was not read."""

    def test_an_unresolved_link_is_allowed_with_a_warning(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """RED now: `_unresolved_link_finding` denies ('could not be resolved through a link')."""
        monkeypatch.setattr(
            SecretFileGuardHandler,
            "_evaluate",
            _raising(LinkUnresolvedError("a/../w", "a link loop")),
        )
        decision, said = _said("cat a/../w", project)
        assert decision == Decision.ALLOW, said
        assert "a/../w" in said, said
        assert "a link loop" in said, said

    def test_a_literal_protected_path_beside_it_still_denies(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Inverse safety (condition g), PASS now."""
        monkeypatch.setattr(
            SecretFileGuardHandler,
            "_evaluate",
            _raising(LinkUnresolvedError("a/../w", "a link loop")),
        )
        decision, said = _said(f"cat a/../w; {_LITERAL_READ}", project)
        assert decision == Decision.DENY, said
        _assert_the_literals_own_deny(said)


class TestConditionDResolutionFailedBranch:
    """The `except ResolutionFailedError` branch warns, as the timeout branch does."""

    def test_a_resolution_error_is_allowed_with_a_warning(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """RED now: the branch returns `_unresolved_finding`, a deny."""
        monkeypatch.setattr(
            SecretFileGuardHandler, "_evaluate", _raising(ResolutionFailedError("synthetic"))
        )
        decision, said = _said("echo hello", project)
        assert decision == Decision.ALLOW, said
        assert "could NOT fully judge" in said, said

    @pytest.mark.parametrize("order", ["error-first", "literal-first"])
    def test_a_literal_protected_read_in_another_segment_still_denies(
        self, project: Path, monkeypatch: pytest.MonkeyPatch, order: str
    ) -> None:
        """Inverse safety (condition g), PASS now: the warning is raised only when no deny exists."""
        monkeypatch.setattr(
            SecretFileGuardHandler, "_evaluate", _raising(ResolutionFailedError("synthetic"))
        )
        command = (
            f"echo hello; {_LITERAL_READ}"
            if order == "error-first"
            else (f"{_LITERAL_READ}; echo hello")
        )
        decision, said = _said(command, project)
        assert decision == Decision.DENY, said
        _assert_the_literals_own_deny(said)


class TestConditionENestedQuoteSubstitution:
    """`bash -c "$(cat "$P")"`: the body is located from the parsed span; a failure warns."""

    def test_it_is_allowed(self, project: Path) -> None:
        """RED now: denied on the uncertain-root clause, naming `bash -c`."""
        decision, said = _said(_NESTED_QUOTE, project)
        assert decision == Decision.ALLOW, said

    def test_a_warning_if_any_is_not_a_recursive_read(self, project: Path) -> None:
        """RED now: the deny blames a recursive read; nothing here is one."""
        _decision, said = _said(_NESTED_QUOTE, project)
        assert "recursive" not in said, said

    def test_a_literal_protected_path_beside_it_still_denies(self, project: Path) -> None:
        """Inverse safety (condition g), PASS now."""
        decision, said = _said(f"{_NESTED_QUOTE}; {_LITERAL_READ}", project)
        assert decision == Decision.DENY, said
        _assert_the_literals_own_deny(said)

    def test_a_literal_protected_path_before_it_still_denies(self, project: Path) -> None:
        """Inverse safety, other order, PASS or RED as the first order: the literal's own deny."""
        decision, said = _said(f"{_LITERAL_READ}; {_NESTED_QUOTE}", project)
        assert decision == Decision.DENY, said
        _assert_the_literals_own_deny(said)

    def test_the_same_shape_with_a_literal_body_path_is_allowed(self, project: Path) -> None:
        """Regression, PASS now: `bash -c "$(cat c/clean.txt)"` is judged and allowed."""
        decision, said = _said('bash -c "$(cat c/clean.txt)"', project)
        assert decision == Decision.ALLOW, said


class TestConditionFHeadingNeverClaimsAMention:
    """A finding where no protected name matched must not say a protected path was mentioned."""

    @pytest.mark.parametrize("command", [_NESTED_QUOTE, _STDIN_UNREADABLE])
    def test_no_name_matched_so_no_mention_heading(self, project: Path, command: str) -> None:
        """RED now: each is a deny headed 'a Bash command whose text mentions a protected path'."""
        _decision, said = _said(command, project)
        assert _MENTION_HEADING not in said, said

    @pytest.mark.parametrize(("error", "case"), _SITES, ids=_SITE_IDS)
    def test_every_raising_site_avoids_the_heading(
        self,
        project: Path,
        monkeypatch: pytest.MonkeyPatch,
        error: Exception,
        case: str,
    ) -> None:
        """RED now: every give-up route reuses the rule's mention summary."""
        monkeypatch.setattr(SecretFileGuardHandler, "_evaluate", _raising(error))
        _decision, said = _said("echo hello", project)
        assert _MENTION_HEADING not in said, said
        assert case in said, said

    def test_a_real_mention_keeps_its_heading(self, project: Path) -> None:
        """Inverse, PASS now: a literal protected path is a mention and says so."""
        decision, said = _said(_LITERAL_READ, project)
        assert decision == Decision.DENY, said
        assert _MENTION_HEADING in said, said


class TestConditionHRedirectedScriptDeadline:
    """The scan of a redirected script has its own, smaller deadline inside the guard's budget.

    The guard exposes no named constant for it, so the test spies on the one seam every
    scan deadline passes through, ``deadline_within(seconds)``: the redirected script's
    own scan is the call made while the outer scan holds its whole deadline.
    """

    def test_the_redirected_scan_asks_for_less_than_the_whole_deadline(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """RED now: the nested scan asks for the guard's whole ``SCAN_DEADLINE_SECONDS``."""
        asked: list[float] = []
        real = evaluation_clock.deadline_within

        def spy(seconds: float) -> float:
            asked.append(seconds)
            return real(seconds)

        monkeypatch.setattr(guard_module, "deadline_within", spy)
        decision, said = _said("bash -s < c/build.sh", project)
        assert decision == Decision.ALLOW, said
        assert len(asked) >= 2, f"the redirected script was not scanned on its own: {asked}"
        assert asked[0] == sfm.SCAN_DEADLINE_SECONDS
        assert all(seconds < sfm.SCAN_DEADLINE_SECONDS for seconds in asked[1:]), asked

    def test_the_nested_deadline_is_bounded_by_a_named_constant(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """RED until the fix adds `REDIRECTED_SCRIPT_DEADLINE_SECONDS` to the guard module.

        The constant is the contract: the test imports it by name and asserts the
        nested ask is at most that value, and the value is under the whole deadline.
        """
        limit = getattr(guard_module, _NESTED_DEADLINE_CONSTANT)
        asked: list[float] = []
        real = evaluation_clock.deadline_within

        def spy(seconds: float) -> float:
            asked.append(seconds)
            return real(seconds)

        monkeypatch.setattr(guard_module, "deadline_within", spy)
        _said("bash -s < c/build.sh", project)
        assert limit < sfm.SCAN_DEADLINE_SECONDS
        assert len(asked) >= 2, asked
        assert all(seconds <= limit for seconds in asked[1:]), (asked, limit)

    def test_an_expired_nested_deadline_warns_naming_the_script_and_never_denies(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """RED now: the nested scan has no deadline of its own, so it never expires alone.

        The nested ask is answered with an already-expired deadline. The outer scan is
        untouched, so the verdict is the redirected script's not-judged warning.
        """
        real = evaluation_clock.deadline_within
        calls: list[float] = []

        def spy(seconds: float) -> float:
            calls.append(seconds)
            if len(calls) >= 2:
                return time.monotonic() - 1.0
            return real(seconds)

        monkeypatch.setattr(guard_module, "deadline_within", spy)
        decision, said = _said("bash -s < c/build.sh", project)
        assert decision == Decision.ALLOW, said
        assert "c/build.sh" in said, said
        assert "could NOT fully judge" in said or "runs text the guard did not see" in said, said
