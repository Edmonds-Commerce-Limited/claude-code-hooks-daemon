"""After a computed cd whose link scan stopped, only a word that could reach a protected file is suspect.

GitHub #607: past `LINK_SCAN_DIRECTORY_CAP` every later word (numbers and
plain names included) was denied, so the standard `SCRIPT_DIR` line and a
grep pattern holding `cd ` were refused with no protected path in sight.
A word that could still reach one (a path, a protected name, a glob, a known
link) stays suspect.

GitHub #958, the owner's rule: "secret guard dont fail close, fall back to
warning". When the scan stopped on its cap (the ``built`` and ``cold``
projects, budget stops) a suspect word is allowed with an advisory naming it;
a literal protected name is still denied by the literal re-check. When the scan
stopped on a directory it cannot list (``unlisted``), a suspect word is denied.

Synthetic fixtures only; protected names are assembled so this file never spells one.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.indexed_project import index_project
from tests.link_scan_stops import stop_on_unlisted

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import link_index, path_exclusion, protected_file_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm
from claude_code_hooks_daemon.utils.resolution_failure import (
    IncompleteScanError,
    ReadRootDeadlineError,
    ResolutionFailedError,
    UncertainReadRootError,
)

_PROTECTED = "id_" + "rsa"
_SECRET_NAMED = "app.sec" + "ret"
SHEBANG = "#!/usr/bin/env bash\nset -euo pipefail\n"
SCRIPT_DIR_LINE = 'SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"\n'


@dataclass(frozen=True)
class Project:
    root: Path
    built: bool
    #: The scan stopped on something other than time or size: a suspect word is denied.
    unlisted: bool = False


#: The patched caps; the fixture holds more directory links than both.
_CAP = 2
_DIRECTORY_LINKS = 5


@pytest.fixture(params=["built", "cold", "unlisted"])
def project(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Project]:
    """A project whose link scan cannot finish: past the directory-link bound, not yet
    indexed, or (``unlisted``) not indexed and meeting a directory it cannot list."""
    root = tmp_path.resolve() / "proj"
    (root / "scripts").mkdir(parents=True)
    (root / "sub").mkdir()
    (root / _PROTECTED).write_bytes(b"DUMMY\n")
    for number in range(_DIRECTORY_LINKS):
        holder = root / f"w{number}"
        holder.mkdir()
        (holder / "dl").symlink_to(root / "sub")
    (root / "w0" / "up").symlink_to(root / _PROTECTED)
    monkeypatch.setattr(sfm, "LINK_SCAN_DIRECTORY_CAP", _CAP)
    monkeypatch.setattr(sfm, "INDEXED_DIRECTORY_LINK_CAP", _CAP)
    if request.param == "cold":
        monkeypatch.setattr(sfm, "_scan_from_index", lambda _root: None)
    if request.param == "unlisted":
        stop_on_unlisted(monkeypatch)
    monkeypatch.chdir("/")
    protected_file_index.reset_index_cache()
    link_index.reset_link_indexes()
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(root)),
        patch.object(sfm, "resolve_project_root", return_value=str(root)),
        patch.object(path_exclusion, "resolve_project_root", return_value=str(root)),
    ):
        index_project(root, SecretFileGuardHandler()._patterns())
        link_index.prewarm(str(root))
        link_index.wait_for_link_index(60.0)
        yield Project(
            root=root, built=request.param == "built", unlisted=request.param == "unlisted"
        )
    link_index.reset_link_indexes()
    protected_file_index.reset_index_cache()


def _decide(project: Project, tool_input: dict[str, Any], tool: str) -> bool:
    hook_input: dict[str, Any] = {
        "tool_name": tool,
        "tool_input": tool_input,
        "cwd": str(project.root),
    }
    handler = SecretFileGuardHandler()
    if not handler.matches(hook_input):
        return False
    return handler.handle(hook_input).decision is Decision.DENY


def _script_denied(project: Project, content: str) -> bool:
    path = str(project.root / "scripts" / "newtool.bash")
    return _decide(project, {"file_path": path, "content": content}, "Write")


def _script_warning(project: Project, content: str) -> str | None:
    """The warning when a Write is ALLOWED but could not be fully judged, else None."""
    path = str(project.root / "scripts" / "newtool.bash")
    hook_input: dict[str, Any] = {
        "tool_name": "Write",
        "tool_input": {"file_path": path, "content": content},
        "cwd": str(project.root),
    }
    handler = SecretFileGuardHandler()
    if not handler.matches(hook_input):
        return None
    result = handler.handle(hook_input)
    assert result.decision is Decision.ALLOW
    assert result.rule is None
    return " ".join(result.context or []) or None


def _bash_denied(project: Project, command: str) -> bool:
    return _decide(project, {"command": command}, "Bash")


def _bash_advisory(project: Project, command: str) -> str:
    """The advisory on an ALLOWED Bash command, or "" when there is none."""
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(project.root),
    }
    handler = SecretFileGuardHandler()
    if not handler.matches(hook_input):
        return ""
    result = handler.handle(hook_input)
    assert result.decision is Decision.ALLOW, result.reason
    return " ".join(result.context or [])


def _suspect_word_verdict(project: Project, command: str) -> str:
    """Denied ("deny") on an unlisted directory; else allowed with an advisory ("warn")."""
    if _bash_denied(project, command):
        return "deny"
    return "warn" if "could not place" in _bash_advisory(project, command) else "allow"


def test_the_scan_really_stops_in_this_project(project: Project) -> None:
    """The precondition of every test here: a computed cd leaves the walk unscanned."""
    assert sfm.effective_cwds('cd "$dir"', str(project.root)).unscanned


def test_issue_607_symptom_1_the_script_dir_header_is_writable(project: Project) -> None:
    content = (
        SHEBANG
        + SCRIPT_DIR_LINE
        + "readonly SCRIPT_DIR\n"
        + "printf 'running from %s\\n' \"$SCRIPT_DIR\" >&2\n"
        + "exit 0\n"
    )
    assert not _script_denied(project, content)
    # GitHub #739: the header names the written file's own directory and moves
    # nothing, so even a cold project has no unplaced move to warn about.
    assert _script_warning(project, content) is None


def test_issue_607_symptom_2_a_quoted_cd_in_a_grep_pattern_is_no_move(project: Project) -> None:
    root = project.root
    command = (
        f"cd {root}/sub && (timeout 100 somecmd 'arg'; true) ; "
        f"git -C {root} show HEAD:README.md > out.md && grep -nE 'cd |pushd' out.md"
    )
    assert not _bash_denied(project, command)


@pytest.mark.parametrize(
    "line",
    ["sleep 100", "timeout 100 make build", "echo done > log.txt", "make -j 4 all"],
    ids=["number", "timeout-number", "plain-redirect", "flags-and-names"],
)
def test_plain_words_after_a_computed_cd_are_allowed_once_every_link_is_named(
    project: Project, line: str
) -> None:
    """Before the index is built a link may be called anything, so the cold project still
    suspects every word: it warns on a budget stop and denies on an unlisted directory."""
    expected = "allow" if project.built else ("deny" if project.unlisted else "warn")
    assert _suspect_word_verdict(project, f'cd "$dir" && {line}') == expected


@pytest.mark.parametrize(
    "line",
    [f"cat {_PROTECTED}", f"cat {_SECRET_NAMED}", "cat *"],
    ids=["protected-name", "protected-glob-name", "star"],
)
def test_a_literal_protected_read_after_a_computed_cd_is_denied(
    project: Project, line: str
) -> None:
    """The literal re-check still denies a protected name or a glob reaching one, whatever stopped the scan."""
    assert _bash_denied(project, f'cd "$dir" && {line}')


@pytest.mark.parametrize(
    "line",
    [
        "cat sub/notes",
        "cat ./notes",
        "cat ../notes",
        "cat ..",
        "cat no?es",
        "cat {a,b}",
        f"cat {_PROTECTED.upper()}",
        "cat up",
        "grep -r x w0",
        "grep -rn TODO src",
    ],
    ids=[
        "relative-path",
        "dot-slash",
        "parent-path",
        "parent",
        "question",
        "brace",
        "protected-name-other-case",
        "indexed-link-name",
        "directory-holding-a-link",
        "relative-recursive-search-of-an-absent-directory",
    ],
)
def test_a_word_that_may_reach_a_protected_file_after_a_computed_cd_is_suspect(
    project: Project, line: str
) -> None:
    """Warned about on a budget stop (the owner's rule), denied on an unlisted directory."""
    expected = "deny" if project.unlisted else "warn"
    assert _suspect_word_verdict(project, f'cd "$dir" && {line}') == expected


def test_the_verdict_names_the_suspect_word(project: Project) -> None:
    """The advisory names the word and why the scan stopped; the deny names the word."""
    command = 'cd "$dir" && cat sub/notes'
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(project.root),
    }
    handler = SecretFileGuardHandler()
    assert handler.matches(hook_input)
    result = handler.handle(hook_input)
    text = result.reason or " ".join(result.context or [])
    assert "`sub/notes`" in text
    if project.unlisted:
        assert result.decision is Decision.DENY
    else:
        assert result.decision is Decision.ALLOW
        assert "link scan" in text or "link index" in text


def test_a_directory_link_out_of_the_project_keeps_every_word_suspect(
    project: Project, tmp_path: Path
) -> None:
    """A `cd` may land in its target, whose links no indexed name accounts for."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (project.root / "w1" / "out").symlink_to(outside)
    link_index.reset_link_indexes()
    link_index.prewarm(str(project.root))
    link_index.wait_for_link_index(60.0)
    expected = "deny" if project.unlisted else "warn"
    assert _suspect_word_verdict(project, 'cd "$dir" && sleep 100') == expected


def test_a_protected_name_after_the_script_dir_header_is_still_denied(project: Project) -> None:
    assert _script_denied(project, SHEBANG + SCRIPT_DIR_LINE + f"cat {_PROTECTED}\n")


def test_a_path_after_the_script_dir_header_is_judged_without_a_warning(
    project: Project,
) -> None:
    """GitHub #739: the header moves nothing, so a later path is placed and judged plainly."""
    content = SHEBANG + SCRIPT_DIR_LINE + "cat sub/notes\n"
    assert not _script_denied(project, content)
    assert _script_warning(project, content) is None


def test_a_path_after_a_computed_cd_is_still_warned_about(project: Project) -> None:
    """A move to a directory only known at run time still leaves later paths unplaced."""
    content = SHEBANG + 'cd "$dir"\n' + "cat sub/notes\n"
    assert not _script_denied(project, content)
    text = _script_warning(project, content)
    assert text is not None
    assert "a word after a change of directory could not be placed" in text


# ── Unit: which words an unscanned move leaves suspect ───────────────────────

_PATTERNS = (_PROTECTED, "*.sec" + "ret*")


def _unscanned(
    named: sfm.LinkNames | None = sfm.LinkNames(()), scanned: tuple[str, ...] = ()
) -> sfm.CwdSet:
    return sfm.CwdSet(["/p"], [], unscanned=True, scanned=scanned, named=named)


@pytest.mark.parametrize("word", ["100", "SCRIPT_DIR", "out.md", "pwd", "BASH_SOURCE[0]"])
def test_a_word_naming_nothing_known_is_not_suspect(word: str) -> None:
    assert not sfm._unscanned_word_may_reach(word, _unscanned(), _PATTERNS)


def test_without_the_index_names_every_word_is_suspect() -> None:
    assert sfm._unscanned_word_may_reach("100", _unscanned(named=None), _PATTERNS)


def test_an_indexed_link_name_is_suspect() -> None:
    cwds = _unscanned(named=sfm.LinkNames(["/p/deep/up"]))
    assert sfm._unscanned_word_may_reach("up", cwds, _PATTERNS)
    assert sfm._unscanned_word_may_reach("deep", cwds, _PATTERNS)
    assert sfm._unscanned_word_may_reach("u?", cwds, _PATTERNS)
    assert not sfm._unscanned_word_may_reach("down", cwds, _PATTERNS)


def test_a_scanned_link_holding_directory_name_is_suspect() -> None:
    cwds = _unscanned(scanned=("/p/tools",))
    assert sfm._unscanned_word_may_reach("tools", cwds, _PATTERNS)


def test_a_word_spelling_a_directory_of_an_anchored_pattern_is_suspect() -> None:
    patterns = ("vault/keys.txt",)
    assert sfm._unscanned_word_may_reach("vault", _unscanned(), patterns)
    assert sfm._unscanned_word_may_reach("keys.txt", _unscanned(), patterns)
    assert not sfm._unscanned_word_may_reach("notes.txt", _unscanned(), patterns)


def test_an_escaped_glob_is_read_as_the_glob_too() -> None:
    assert sfm._unscanned_word_may_reach("\\*", _unscanned(), _PATTERNS)


# ── Unit: a quoted cd in a grep argument ─────────────────────────────────────


@pytest.mark.parametrize(
    "command",
    [
        "grep -nE 'cd |pushd' out.md",
        "true && grep 'a; cd b' f",
        "x; grep -e 'cd x' -e \"y\" f | wc -l",
    ],
)
def test_a_single_quoted_grep_argument_is_blanked(command: str) -> None:
    blanked = sfm._blank_grep_quoted_operands(command)
    assert "cd" not in blanked
    assert len(blanked) == len(command)


@pytest.mark.parametrize(
    "command",
    [
        "bash -c 'cd x'",
        "grep x f | sh -c 'cd y'",
        "grep x f; eval 'cd y'",
        "alias grep=cd; grep 'x'",
        "grep() { cd \"$1\"; }; grep 'x'",
        "timeout 5 grep 'cd x' f",
        "grep x f|sh 'cd y'",
        "grep \"$(cd y)\" 'cd z' f",
        "grep x f\ncd 'y'",
        "grep x f & cd 'y'",
        "rg --pre 'cd x' y",
    ],
    ids=[
        "bash-c",
        "piped-to-sh",
        "after-separator",
        "alias",
        "function",
        "wrapped",
        "glued-pipe",
        "substitution",
        "next-line",
        "lone-ampersand",
        "rg",
    ],
)
def test_a_quoted_cd_bash_may_run_is_kept(command: str) -> None:
    assert sfm._blank_grep_quoted_operands(command) == command


def test_a_real_cd_after_a_grep_is_still_walked(project: Project) -> None:
    command = "grep 'x' f && cd \"$dir\""
    assert sfm.effective_cwds(command, str(project.root)).unscanned


def test_a_grep_after_a_lone_ampersand_starts_a_new_command_and_is_blanked() -> None:
    command = "grep x f & grep 'cd b' f"
    blanked = sfm._blank_grep_quoted_operands(command)
    assert "cd" not in blanked
    assert len(blanked) == len(command)


def test_a_lone_ampersand_ends_grep_blanking_and_the_cd_is_followed(project: Project) -> None:
    command = f"grep x f & cd 'sub'\ncat {_PROTECTED}"
    assert _bash_denied(project, command)


@pytest.mark.parametrize(
    "error",
    [
        ReadRootDeadlineError("t", "out of time"),
        UncertainReadRootError("t", "unplaceable"),
        IncompleteScanError("a scan stopped"),
        ResolutionFailedError("failed"),
        TimeoutError("slow"),
        RuntimeError("unexpected"),
    ],
    ids=lambda error: type(error).__name__,
)
def test_a_search_that_raises_after_a_budget_stop_warns_and_never_crashes(
    project: Project, error: Exception
) -> None:
    """GitHub #958, the owner's rule: "secret guard dont fail close, fall back to
    warning". The recursive-read search run after a budget stop may raise whatever it
    likes; the guard never raises, and the budget stop's advisory follows."""
    if project.unlisted:
        pytest.skip("an unlistable directory is not a budget stop")
    with patch.object(SecretFileGuardHandler, "_search_reach", side_effect=error):
        verdict = _suspect_word_verdict(project, 'cd "$dir" && cat sub/notes')
    assert verdict == "warn"


def _warning_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [
        record
        for record in caplog.records
        if record.levelno >= logging.WARNING and "after a budget stop" in record.getMessage()
    ]


def test_a_crash_in_the_search_after_a_budget_stop_is_logged_as_a_warning(
    project: Project, caplog: pytest.LogCaptureFixture
) -> None:
    """A real defect (here RuntimeError) is not "found no protected read": it is
    logged at WARNING, and the budget stop's advisory still follows (GitHub #958)."""
    if project.unlisted:
        pytest.skip("an unlistable directory is not a budget stop")
    with (
        caplog.at_level(logging.INFO),
        patch.object(SecretFileGuardHandler, "_search_reach", side_effect=RuntimeError("bug")),
    ):
        verdict = _suspect_word_verdict(project, 'cd "$dir" && cat sub/notes')
    assert verdict == "warn"
    assert any("raised unexpectedly" in r.getMessage() for r in _warning_records(caplog))


def test_a_known_search_error_after_a_budget_stop_stays_at_info(
    project: Project, caplog: pytest.LogCaptureFixture
) -> None:
    """The known search errors are an expected outcome of a stopped scan: INFO only."""
    if project.unlisted:
        pytest.skip("an unlistable directory is not a budget stop")
    with (
        caplog.at_level(logging.INFO),
        patch.object(
            SecretFileGuardHandler, "_search_reach", side_effect=IncompleteScanError("stopped")
        ),
    ):
        verdict = _suspect_word_verdict(project, 'cd "$dir" && cat sub/notes')
    assert verdict == "warn"
    assert not _warning_records(caplog)
