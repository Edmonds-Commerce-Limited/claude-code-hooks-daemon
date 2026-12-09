"""A flaggable glob with no literal directory can be excluded (issue #598).

A glob such as ``**/x-opus-security-DETAIL*`` names quarantine artefacts in any
checkout, so it has no directory a search could be kept out of. A recursive search
is let through when it carries an exclusion that covers that glob everywhere it
reads, written the way the deny message prints it:

- ``rg``: ``-g '!<glob>'`` (or ``--glob``/``--iglob``), or its ``**/``-prefixed form;
  a glob holding an inner ``/`` only in the ``**/`` form, since ripgrep anchors
  any other slashed glob at its working directory;
- the Grep tool: ``glob: "!<glob>"``, read as that ``rg -g``;
- ``grep -r``: ``--exclude=<basename>`` when the glob is a basename pattern;
- ``git grep``: ``':(exclude,glob)**/<glob>'``. Without ``glob`` magic git's
  ``*`` crosses ``/`` and ``**/`` needs at least one directory, so
  ``':!**/x*'`` leaves a top-level ``x1`` in the search (probed on git 2.x);
  and a pathspec is relative to the cwd, so every root must lie below it.

Every flagged glob must still be covered, and anything unparsed fails closed.
"""

from __future__ import annotations

from typing import Any

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.handlers.pre_tool_use import (
    flaggable_content_channel_guard as guard_module,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.flaggable_content_channel_guard import (
    FlaggableContentChannelGuardHandler,
)

_ROOT = "/repo"
_DETAIL = "**/x-opus-security-DETAIL*"
_BASENAME = "x-opus-security-DETAIL*"
_ROOTED = "tests/fixtures/cyber-flag/**"
_SECOND = "**/*.flagged"


@pytest.fixture(autouse=True)
def _reset_disclosure_tracker() -> Any:
    reset_data_layer()
    yield
    reset_data_layer()


@pytest.fixture(autouse=True)
def _project_root(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(guard_module, "resolve_project_root", lambda: _ROOT)


def _handler(*globs: str) -> FlaggableContentChannelGuardHandler:
    instance = FlaggableContentChannelGuardHandler()
    instance._flaggable_path_globs = list(globs)
    return instance


def _bash(command: str, cwd: str = _ROOT) -> dict[str, Any]:
    return {
        "hook_event_name": "PreToolUse",
        "session_id": "s1",
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": cwd,
    }


def _grep_tool(tool_input: dict[str, Any], cwd: str = _ROOT) -> dict[str, Any]:
    return {
        "hook_event_name": "PreToolUse",
        "session_id": "s1",
        "tool_name": "Grep",
        "tool_input": tool_input,
        "cwd": cwd,
    }


def _denied(handler: FlaggableContentChannelGuardHandler, hook_input: dict[str, Any]) -> str:
    assert handler.matches(hook_input) is True
    result = handler.handle(hook_input)
    assert result.decision == Decision.DENY
    return result.reason or ""


class TestRipgrep:
    @pytest.mark.parametrize(
        ("command", "cwd"),
        [
            (f"rg foo -g '!{_DETAIL}'", _ROOT),
            (f"rg foo --glob '!{_DETAIL}'", _ROOT),
            (f"rg foo --glob='!{_DETAIL}' src", _ROOT),
            (f"rg foo --iglob '!{_DETAIL}' .", _ROOT),
            (f"rg foo -g '!{_DETAIL}'", f"{_ROOT}/src"),
            (f"rg foo -g '!{_DETAIL}' ..", f"{_ROOT}/src"),
            (f"rg foo -g '!**/{_DETAIL}'", _ROOT),
        ],
    )
    def test_covering_exclusion_is_allowed(self, command: str, cwd: str) -> None:
        assert _handler(_DETAIL).matches(_bash(command, cwd)) is False

    @pytest.mark.parametrize(
        "command",
        [
            "rg foo",
            "rg foo -g '!**/y-opus-security-DETAIL*'",
            "rg foo -g '!**/x-opus-security-DETAIL'",
            f"rg foo -g '{_DETAIL}'",
            f"rg foo -g '!{_DETAIL}' -g '*.py'",
            f"rg foo -g '!src/{_BASENAME}'",
        ],
    )
    def test_missing_or_wrong_exclusion_is_denied(self, command: str) -> None:
        _denied(_handler(_DETAIL), _bash(command))

    def test_bare_name_glob_is_covered_by_itself_or_its_prefixed_form(self) -> None:
        handler = _handler("*.rules")
        assert handler.matches(_bash("rg foo -g '!*.rules'")) is False
        assert handler.matches(_bash("rg foo -g '!**/*.rules'")) is False
        _denied(handler, _bash("rg foo -g '!*.rule'"))

    def test_slashed_glob_is_covered_only_by_its_unanchored_form(self) -> None:
        handler = _handler("*/sec/*")
        # ripgrep anchors a slashed glob at its working directory; the flaggable one is not.
        _denied(handler, _bash("rg foo -g '!*/sec/*'"))
        assert handler.matches(_bash("rg foo -g '!**/*/sec/*'")) is False

    def test_deny_names_the_exact_flag(self) -> None:
        reason = _denied(_handler(_DETAIL), _bash("rg foo"))
        assert f"-g '!{_DETAIL}'" in reason
        assert "no fixed directory" in reason

    def test_deny_for_a_bare_name_prints_the_prefixed_flag(self) -> None:
        reason = _denied(_handler("*.rules"), _bash("rg foo"))
        assert "-g '!**/*.rules'" in reason


class TestGrepRecursive:
    @pytest.mark.parametrize(
        "command",
        [
            f"grep -rn foo . --exclude='{_BASENAME}'",
            f"grep -rn foo --exclude '{_BASENAME}' src",
            f"grep -r --exclude='{_BASENAME}' foo",
        ],
    )
    def test_basename_exclusion_is_allowed(self, command: str) -> None:
        assert _handler(_DETAIL).matches(_bash(command)) is False

    @pytest.mark.parametrize(
        "command",
        [
            "grep -rn foo .",
            f"grep -rn foo . --exclude-dir='{_BASENAME}'",
            "grep -rn foo . --exclude='y-opus-security-DETAIL*'",
            f"grep -rn foo . --exclude='{_DETAIL}'",
            "grep -rn foo . --exclude='x-opus-security-DETAIL'",
        ],
    )
    def test_missing_or_wrong_exclusion_is_denied(self, command: str) -> None:
        _denied(_handler(_DETAIL), _bash(command))

    def test_bare_name_glob_is_covered(self) -> None:
        assert _handler("*.rules").matches(_bash("grep -rn foo . --exclude='*.rules'")) is False

    def test_slashed_glob_cannot_be_excluded_by_basename(self) -> None:
        handler = _handler("**/sec/*.txt")
        _denied(handler, _bash("grep -rn foo . --exclude='*.txt'"))
        reason = _denied(handler, _bash("grep -rn foo ."))
        assert "--exclude" not in reason
        assert "-g '!**/sec/*.txt'" in reason

    def test_deny_names_the_exact_flag(self) -> None:
        reason = _denied(_handler(_DETAIL), _bash("grep -rn foo ."))
        assert f"--exclude='{_BASENAME}'" in reason


class TestGitGrep:
    @pytest.mark.parametrize(
        ("command", "cwd"),
        [
            (f"git grep foo -- ':(exclude,glob){_DETAIL}'", _ROOT),
            (f"git grep foo -- ':(glob,exclude){_DETAIL}'", _ROOT),
            (f"git grep foo -- src ':(exclude,glob){_DETAIL}'", _ROOT),
            (f"git grep foo -- ':(exclude,glob){_DETAIL}'", f"{_ROOT}/src"),
            (f"git grep foo -- ':(exclude,glob)**/{_DETAIL}'", _ROOT),
        ],
    )
    def test_glob_magic_exclusion_is_allowed(self, command: str, cwd: str) -> None:
        assert _handler(_DETAIL).matches(_bash(command, cwd)) is False

    @pytest.mark.parametrize(
        ("command", "cwd"),
        [
            ("git grep foo", _ROOT),
            # Without glob magic '**/' needs a directory: a top-level match stays searched.
            (f"git grep foo -- ':!{_DETAIL}'", _ROOT),
            (f"git grep foo -- ':^{_DETAIL}'", _ROOT),
            (f"git grep foo -- ':(exclude){_DETAIL}'", _ROOT),
            # Glob magic anchors a bare name at the cwd.
            (f"git grep foo -- ':(exclude,glob){_BASENAME}'", _ROOT),
            ("git grep foo -- ':(exclude,glob)**/y-opus-security-DETAIL*'", _ROOT),
            # A pathspec is relative to the cwd: a root above it is not covered.
            (f"git grep foo -- .. ':(exclude,glob){_DETAIL}'", f"{_ROOT}/src"),
            (f"git grep foo -- {_ROOT} ':(exclude,glob){_DETAIL}'", f"{_ROOT}/src"),
            # Literal pathspecs turn the magic into a path name.
            (f"git --literal-pathspecs grep foo -- src ':(exclude,glob){_DETAIL}'", _ROOT),
            (f"GIT_LITERAL_PATHSPECS=1 git grep foo -- src ':(exclude,glob){_DETAIL}'", _ROOT),
        ],
    )
    def test_missing_or_wrong_exclusion_is_denied(self, command: str, cwd: str) -> None:
        _denied(_handler(_DETAIL), _bash(command, cwd))

    def test_short_top_magic_is_not_read_as_cwd_relative(self) -> None:
        # ':!/x' is exclude + top: root-relative, so from tests/ it misses tests/fixtures/...
        handler = _handler(_ROOTED)
        command = "git grep foo -- . ':!/fixtures/cyber-flag'"
        _denied(handler, _bash(command, f"{_ROOT}/tests"))
        assert (
            handler.matches(_bash("git grep foo -- ':!fixtures/cyber-flag'", f"{_ROOT}/tests"))
            is False
        )

    def test_unknown_magic_is_not_trusted(self) -> None:
        command = f"git grep foo -- src ':(exclude,glob,top){_DETAIL}'"
        _denied(_handler(_DETAIL), _bash(command))

    def test_deny_names_the_exact_flag(self) -> None:
        reason = _denied(_handler(_DETAIL), _bash("git grep foo"))
        assert f"':(exclude,glob){_DETAIL}'" in reason


class TestGrepTool:
    @pytest.mark.parametrize(
        "tool_input",
        [
            {"pattern": "x", "glob": f"!{_DETAIL}"},
            {"pattern": "x", "glob": f"!{_DETAIL}", "path": "src"},
            {"pattern": "x", "glob": f"!{_DETAIL}", "path": _ROOT},
            {"pattern": "x", "glob": f"!**/{_DETAIL}", "output_mode": "content"},
        ],
    )
    def test_covering_glob_is_allowed(self, tool_input: dict[str, Any]) -> None:
        assert _handler(_DETAIL).matches(_grep_tool(tool_input)) is False

    @pytest.mark.parametrize(
        "tool_input",
        [
            {"pattern": "x"},
            {"pattern": "x", "glob": "!**/y-opus-security-DETAIL*"},
            {"pattern": "x", "glob": _DETAIL},
            {"pattern": "x", "glob": f"!{_DETAIL}", "path": "src/x-opus-security-DETAIL-a.md"},
        ],
    )
    def test_missing_or_wrong_glob_is_denied(self, tool_input: dict[str, Any]) -> None:
        _denied(_handler(_DETAIL), _grep_tool(tool_input))

    def test_deny_names_the_exact_glob(self) -> None:
        reason = _denied(_handler(_DETAIL), _grep_tool({"pattern": "x"}))
        assert f'glob: "!{_DETAIL}"' in reason


class TestTheExclusionExcusesOnlyItsFilterPosition:
    """The cover value spells the flaggable glob, so the mention scan drops it only as a filter."""

    @pytest.mark.parametrize(
        "command",
        [
            f"rg foo -g '!{_DETAIL}' src/x-opus-security-DETAIL-a.md",
            f"grep -rn --exclude='{_BASENAME}' foo src/x-opus-security-DETAIL-a.md",
            f"git grep foo -- src/x-opus-security-DETAIL-a.md ':(exclude,glob){_DETAIL}'",
            # Unquoted, the shell expands the value into real file names first.
            f"grep -rn --exclude {_BASENAME} foo .",
            f"rg foo -g !{_DETAIL}",
            # A quoted cover value as a searched operand is not in filter position.
            f"rg foo -g '!{_DETAIL}' '{_BASENAME}'",
        ],
    )
    def test_a_named_flagged_file_is_still_denied(self, command: str) -> None:
        _denied(_handler(_DETAIL), _bash(command))


class TestEveryFlaggedGlobMustBeCovered:
    def test_partial_cover_of_two_unrooted_globs_is_denied(self) -> None:
        handler = _handler(_DETAIL, _SECOND)
        reason = _denied(handler, _bash(f"rg foo -g '!{_DETAIL}'"))
        assert f"-g '!{_SECOND}'" in reason
        assert handler.matches(_bash(f"rg foo -g '!{_DETAIL}' -g '!{_SECOND}'")) is False

    def test_unrooted_cover_does_not_excuse_a_rooted_glob(self) -> None:
        handler = _handler(_ROOTED, _DETAIL)
        _denied(handler, _bash(f"rg foo -g '!{_DETAIL}'"))
        both = f"rg foo -g '!{_DETAIL}' -g '!tests/fixtures/cyber-flag/**'"
        assert handler.matches(_bash(both)) is False

    def test_partial_cover_on_grep_and_git_is_denied(self) -> None:
        handler = _handler(_DETAIL, _SECOND)
        _denied(handler, _bash(f"grep -rn foo . --exclude='{_BASENAME}'"))
        _denied(handler, _bash(f"git grep foo -- ':(exclude,glob){_DETAIL}'"))
        both = f"grep -rn foo . --exclude='{_BASENAME}' --exclude='*.flagged'"
        assert handler.matches(_bash(both)) is False
        both_git = f"git grep foo -- ':(exclude,glob){_DETAIL}' ':(exclude,glob){_SECOND}'"
        assert handler.matches(_bash(both_git)) is False


class TestReviewFindingsPr600:
    """A cover is void when another filter or a named path can put the artefact back."""

    @pytest.mark.parametrize(
        "command",
        [
            # GNU grep: the last matching --include/--exclude wins.
            f"grep -r --exclude='{_BASENAME}' --include='*' foo .",
            f"grep -r --include='*' --exclude='{_BASENAME}' foo .",
            f"grep -r --include='*.md' --exclude='{_BASENAME}' foo .",
            f"grep -r --include '*' --exclude='{_BASENAME}' foo .",
            f"grep -r --incl='*' --exclude='{_BASENAME}' foo .",
            f"grep -r --exclude='{_BASENAME}' --exclude-from=f foo .",
            f"grep -r --exclude='{_BASENAME}' --exclude-from f foo .",
        ],
    )
    def test_grep_include_or_exclude_from_voids_the_cover(self, command: str) -> None:
        _denied(_handler(_DETAIL), _bash(command))

    @pytest.mark.parametrize(
        "command",
        [
            # A later positive glob takes precedence in rg.
            f"rg foo -g '!{_DETAIL}' -g '*'",
            f"rg foo -g '!{_DETAIL}' --iglob '*'",
            f"rg foo -g '!{_DETAIL}' --no-ignore",
            f"rg foo -g '!{_DETAIL}' --no-ignore-vcs",
            f"rg foo -g '!{_DETAIL}' --hidden",
            f"rg foo -g '!{_DETAIL}' -uu",
            f"rg foo -g '!{_DETAIL}' --unrestricted",
        ],
    )
    def test_rg_override_flags_void_the_cover(self, command: str) -> None:
        _denied(_handler(_DETAIL), _bash(command))

    @pytest.mark.parametrize(
        "command",
        [
            # A path named on the command line is searched whatever -g says.
            f"rg foo -g '!{_DETAIL}' src/*",
            f"rg foo -g '!{_DETAIL}' docs/x-opus-security-DETAIL",
            f"rg foo -g '!{_DETAIL}' docs/X-OPUS-SECURITY-DETAIL.md",
            f"grep -r --exclude='{_BASENAME}' foo src/*",
            f"grep -r --exclude='{_BASENAME}' foo docs/x-opus-security-DETAIL",
            f"git grep foo -- 'src/*' ':(exclude,glob){_DETAIL}'",
            f"git grep foo -- docs/x-opus-security-DETAIL ':(exclude,glob){_DETAIL}'",
        ],
    )
    def test_a_path_the_glob_could_match_voids_the_cover(self, command: str) -> None:
        _denied(_handler(_DETAIL), _bash(command))

    @pytest.mark.parametrize(
        "command",
        [
            f"rg foo -g '!{_DETAIL}' src docs",
            f"rg foo -g '!{_DETAIL}' -t md",
            f"rg foo -g '!{_DETAIL}' README.md",
            f"grep -r --exclude='{_BASENAME}' --exclude-dir=.git foo src",
            f"git grep foo -- src docs ':(exclude,glob){_DETAIL}'",
        ],
    )
    def test_directory_roots_and_narrowing_filters_stay_allowed(self, command: str) -> None:
        assert _handler(_DETAIL).matches(_bash(command)) is False
