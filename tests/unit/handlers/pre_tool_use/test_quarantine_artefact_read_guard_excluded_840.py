"""A ``git grep`` that leaves the quarantined artefacts out reads none of them (GitHub #840)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from tests.indexed_project import index_project
from tests.unit.handlers.pre_tool_use.test_quarantine_artefact_read_guard import (
    _host_independent_deadlines,
)

from claude_code_hooks_daemon.handlers.pre_tool_use import quarantine_artefact_read_guard as guard
from claude_code_hooks_daemon.handlers.pre_tool_use.quarantine_artefact_read_guard import (
    QuarantineArtefactReadGuardHandler,
)
from claude_code_hooks_daemon.utils import protected_file_index

_ = _host_independent_deadlines
_GLOB = "*-opus-security-DETAIL*"
_FLAGS = ("-l", "-c", "-n", "-o -h")
_TAILS = ("", " | sort", " | sort | uniq -c && echo done", " > out.txt", " 2>&1", " 2>&1 | cat")
_EXCLUDING = (
    f"':!{_GLOB}'",
    f'":!{_GLOB}"',
    f"':^{_GLOB}'",
    f"':(exclude){_GLOB}'",
    f"':(exclude,glob)**/{_GLOB}'",
    f". ':!{_GLOB}'",
    f"':!{_GLOB}' src",
    "':!reports'",
    "':!reports/'",
)
_NOT_EXCLUDING = (
    "",
    ".",
    "':!src'",
    "reports ':!src'",
    "':!*.py'",
    f"'{_GLOB}'",
    f"':(glob)**/{_GLOB}'",
    f"':!src/{_GLOB}'",
)


@pytest.fixture
def judge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    (tmp_path / "reports").mkdir()
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("word\n", encoding="utf-8")
    (tmp_path / "reports" / "x-opus-security-DETAIL.md").write_text("word\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    protected_file_index.reset_index_cache()
    handler = QuarantineArtefactReadGuardHandler()
    monkeypatch.setattr(guard, "resolve_project_root", lambda: tmp_path)
    index_project(tmp_path, handler._effective_globs())

    def judged(command: str, cwd: Path = tmp_path) -> str:
        result = handler.handle(
            {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}
        )
        return "warned" if result.context else str(result.decision.value)

    yield judged
    protected_file_index.reset_index_cache()


@pytest.mark.parametrize("tail", _TAILS)
@pytest.mark.parametrize("flags", _FLAGS)
def test_a_search_that_leaves_them_out_is_allowed_in_every_shape(judge, flags, tail) -> None:
    found = {spec: judge(f"git grep {flags} word -- {spec}{tail}") for spec in _EXCLUDING}
    assert set(found.values()) == {"allow"}, found


@pytest.mark.parametrize("tail", _TAILS)
@pytest.mark.parametrize("flags", _FLAGS)
def test_a_search_that_does_not_is_refused_in_every_shape(judge, flags, tail) -> None:
    found = {spec: judge(f"git grep {flags} word -- {spec}{tail}") for spec in _NOT_EXCLUDING}
    assert set(found.values()) == {"deny"}, found


@pytest.mark.parametrize(
    "command",
    [
        f"git --literal-pathspecs grep word -- . ':!{_GLOB}'",
        f"GIT_LITERAL_PATHSPECS=1 git grep word -- . ':!{_GLOB}'",
        f"export GIT_LITERAL_PATHSPECS=1; git grep word -- . ':!{_GLOB}'",
        f"export A=1 GIT_GLOB_PATHSPECS=1 && git grep word -- . ':!{_GLOB}'",
        f"grep -r word . ':!{_GLOB}'",
        f"git grep word -- ':!{_GLOB}'; cat reports/{_GLOB}",
        f"git grep word -- ':!{_GLOB}' && git grep word",
        f"git grep --no-index word -- . ':!src/{_GLOB}'",
    ],
)
def test_what_only_looks_like_an_exclusion_is_refused(judge, command) -> None:
    assert judge(command) == "deny"


def test_the_exclusion_counts_from_where_git_runs(judge, tmp_path: Path) -> None:
    """``:!reports`` below ``src`` names ``src/reports``."""
    assert judge("git -C src grep word -- .. ':!reports'") == "deny"
    assert judge("git -C src grep word -- .. ':!../reports'") == "allow"
    assert judge("git -C reports grep word -- ':!x-opus*'") == "allow"


@pytest.mark.parametrize("verb", ["diff", "log -p", "show HEAD"])
def test_an_exclusion_is_no_mention_for_the_other_git_commands(judge, verb) -> None:
    assert judge(f"git {verb} -- . ':!{_GLOB}'") == judge(f"git {verb} -- .")


@pytest.mark.parametrize("tail", _TAILS)
@pytest.mark.parametrize("flags", _FLAGS)
def test_git_takes_the_exclusion_without_the_separator(judge, flags, tail) -> None:
    """With no ``--`` git reads a word with a wildcard, or one that exists, as a pathspec."""
    found = {spec: judge(f"git grep {flags} word {spec}{tail}") for spec in _EXCLUDING}
    assert set(found.values()) == {"allow"}, found


@pytest.mark.parametrize(
    "command",
    [
        f"git grep word 'reports/{_GLOB}' ':!src'",
        f"git grep -f ':!{_GLOB}' src",
        f"git grep -lf ':!{_GLOB}' src",
        f"git show ':!{_GLOB}'",
        "git grep word ':!src'",
    ],
)
def test_without_the_separator_only_a_pathspec_of_a_search_counts(judge, command) -> None:
    assert judge(command) == "deny"
