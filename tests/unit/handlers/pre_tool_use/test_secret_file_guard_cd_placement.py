"""A cd the guard cannot place is judged by what follows it, not denied alone (GitHub #406).

`echo "$(cd d/repo-a && pwd)"` and `for r in a b; do (cd d/$r && pwd); done` named
no protected path yet were denied as "could not be worked out" once the project's
link scan could not finish (a large project), while the same literal cd as a plain
statement was allowed. The cd operand and a bare command name are not paths the
shell reads; any other relative word after the move still is.

Synthetic fixtures only: the protected file is a dummy whose name is assembled
so this file never spells one.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.indexed_project import index_project

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import link_index, path_exclusion, protected_file_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm
from claude_code_hooks_daemon.utils import secret_redaction as sr

_PROTECTED = "id_" + "rsa"

# A literal cd inside a quoted substitution is read from an unbalanced segment, whose
# target may be mis-split, so it stays a computed move: allowed only with a finished scan.
SCANNED_ONLY = [
    'echo "$(cd fx/repo-a && pwd)"',
]

ALLOWED = [
    "x=$(cd fx/repo-a && pwd); echo $x",
    "cd fx/repo-a && pwd",
    "for r in $LIST; do (cd fx/$r && pwd); done",
    "for r in $LIST; do cd fx/$r && pwd; done",
    "cd fx/$R && pwd",
]

# The words of a loop's list are what `$r` later names, so they are judged as paths:
# allowed while the link scan is complete, named in a denial once it is not.
LOOP_LISTS = [
    "for r in repo-a repo-b; do (cd fx/$r && pwd); done",
    "for r in repo-a repo-b; do cd fx/$r && pwd; done",
]

DENIED = [
    f"for r in repo-a repo-b; do (cd fx/$r && cat {_PROTECTED}); done",
    f"for r in repo-a repo-b; do (cd fx/$r && cat ../{_PROTECTED}); done",
    f'echo "$(cd fx/repo-a && cat {_PROTECTED})"',
    f'echo "$(cd fx/repo-a && cat ../{_PROTECTED})"',
    f"cd fx/$R && cat {_PROTECTED}",
    f"cd fx/$R && cat ../*/{_PROTECTED}",
    "cd fx/$R && cat *",
    "cd fx/$R && cat ./*",
    "cd fx/$R && cat dl/*",
    "cd fx/$R && cat dl/" + _PROTECTED,
    "cd fx/repo-a && cat ../dl/" + _PROTECTED,
    "cd fx/$R && cat $(echo dl)/" + _PROTECTED,
    "for r in dl; do (cd fx/$r && cat " + _PROTECTED + "); done",
    "cd fx/repo-a; cat ../dl/" + _PROTECTED,
    # PR 417 review: `key` is a link out of the project. A name that is also a command
    # name, a `$key` or a cd operand once is still a read wherever it is read in a
    # spelling the scan judges as `key` (quoted, redirected, glued).
    "cd fx/$R && key; cat key",
    'cd fx/$R && key; cat "key"',
    "cd fx/$R && key; cat 'key'",
    "cd fx/$R && key; cat <key",
    "cd fx/$R && key; cat key>/dev/null",
    'cd fx/$R && echo $key; cat "key"',
    "cd fx/$R && echo $key; wc -c <key",
    'cd fx/$R; cd key || cat "key"',
    "cd fx/$R; cd key || cat <key",
    'for key in 1; do :; done; cd fx/$R && cat "key"',
    'cd fx/$R && key; bash -c "cat key"',
    "cd fx/$R && key; xargs cat <<< key",
    "cd fx/$R && key; cat `echo key`",
    "cd fx/$R && key; cat <(cat key)",
    "cd fx/$R && key; source key",
    'echo "$(cd fx/$R && cat key)"',
    'echo "$(cd fx/$R && key; cat "key")"',
    'echo "$(cd fx/$R && key; cat <key)"',
    # A quoted body split at an operator loses its quotes: the target is mis-split, so
    # the directory it really names (a link inside it) must still be reached.
    "cd 'fx/my && dir' && cat lk",
    "echo \"$(cd 'fx/my && dir' && cat lk)\"",
    "cd 'fx/my && dir'; cat lk",
    # A here-doc body is read by the command, one name per line (`cpio -o -L` copies what
    # each link points to). An odd delimiter is not judged as a path, so a command with
    # a here-doc gets no exemption at all.
    "cd fx/$R && cpio -o -L <<'-'\nkey\n-",
    "cd fx/$R && cpio -o --dereference <<'-'\nkey\n-",
    "cd fx/$R && cpio -o -L <<'.'\nkey\n.",
    "cd fx/$R && cpio -o -L <<'--'\nkey\n--",
    "cd fx/$R && cpio -o -L <<'/'\nkey\n/",
    'cd fx/$R && cpio -o <<"-"\nkey\n-',
    "cd fx/$R && cpio -oL <<'-'\nkey\n-",
    "cd fx/$R && tar -c -h -T - <<'-'\nkey\n-",
    "cd fx/$R && tar --dereference -c -T - <<'-'\nkey\n-",
]

# Words that read nothing protected while the link scan is complete, but that the
# guard cannot place once it is not: only the unfinished scan denies them.
DENIED_UNSCANNED = [
    "cd fx/$R && cat dl",
    "cd fx/$R && cat repo-a",
    "cd fx/$R && source repo-a",
    "cd fx/$R && pwd; cat fx",
    "cd fx/$R && cat fx/repo-a; cd fx/repo-a",
    "cd fx/$R && cpio -o -L <<'-'\nkey\n-",
    "cd fx/$R && cat <<'.'\nrepo-a\n.",
]


@dataclass(frozen=True)
class Project:
    root: Path


@pytest.fixture()
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Project]:
    base = tmp_path.resolve()
    root = base / "proj"
    (root / "fx" / "repo-a").mkdir(parents=True)
    (root / "fx" / "repo-b").mkdir()
    (root / _PROTECTED).write_bytes(b"DUMMY\n")
    outside = base / "outside"
    outside.mkdir()
    (outside / _PROTECTED).write_bytes(b"DUMMY\n")
    (root / "fx" / "dl").symlink_to(outside)
    (root / "fx" / "repo-a" / "key").symlink_to(outside / _PROTECTED)
    (root / "fx" / "my && dir").mkdir()
    (root / "fx" / "my && dir" / "lk").symlink_to(outside / _PROTECTED)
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
        yield Project(root=root)
    link_index.reset_link_indexes()
    protected_file_index.reset_index_cache()


@pytest.fixture(params=["scanned", "unscanned"])
def scanned_or_not(
    request: pytest.FixtureRequest, project: Project, monkeypatch: pytest.MonkeyPatch
) -> Project:
    """The project with its link scan finished, then with one that stops early (a large project)."""
    if request.param == "unscanned":
        monkeypatch.setattr(sfm, "_scan_from_index", lambda _root: None)
        monkeypatch.setattr(sfm, "LINK_SCAN_DIRECTORY_CAP", 1)
    return project


def _denial(project: Project, command: str) -> str | None:
    """The deny reason for ``command``, or None when the guard lets it through."""
    handler = SecretFileGuardHandler()
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(project.root),
    }
    if not handler.matches(hook_input):
        return None
    result = handler.handle(hook_input)
    return result.reason if result.decision is Decision.DENY else None


def _decision(project: Project, command: str) -> Decision:
    return Decision.ALLOW if _denial(project, command) is None else Decision.DENY


@pytest.mark.parametrize("command", ALLOWED)
def test_a_cd_that_reaches_no_protected_path_is_allowed(
    scanned_or_not: Project, command: str
) -> None:
    assert _denial(scanned_or_not, command) is None


def test_a_literal_cd_in_a_quoted_substitution_is_allowed_with_a_finished_scan(
    project: Project,
) -> None:
    for command in SCANNED_ONLY:
        assert _denial(project, command) is None


@pytest.mark.parametrize("command", LOOP_LISTS)
def test_a_loop_list_is_allowed_while_the_link_scan_is_complete(
    project: Project, command: str
) -> None:
    assert _denial(project, command) is None


@pytest.mark.parametrize("command", LOOP_LISTS)
def test_a_loop_list_word_is_named_when_the_link_scan_is_not_complete(
    unscanned: Project, command: str
) -> None:
    reason = _denial(unscanned, command)
    assert reason is not None
    assert "`repo-a`" in reason


@pytest.mark.parametrize("command", DENIED)
def test_a_read_after_any_cd_is_still_denied(scanned_or_not: Project, command: str) -> None:
    assert _decision(scanned_or_not, command) is Decision.DENY


@pytest.fixture()
def unscanned(project: Project, monkeypatch: pytest.MonkeyPatch) -> Project:
    monkeypatch.setattr(sfm, "_scan_from_index", lambda _root: None)
    monkeypatch.setattr(sfm, "LINK_SCAN_DIRECTORY_CAP", 1)
    return project


@pytest.mark.parametrize("command", DENIED_UNSCANNED)
def test_a_relative_word_read_after_an_unplaced_cd_is_denied(
    unscanned: Project, command: str
) -> None:
    assert _decision(unscanned, command) is Decision.DENY


def test_an_unplaced_word_is_named_in_the_denial(unscanned: Project) -> None:
    project = unscanned
    handler = SecretFileGuardHandler()
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": "cd fx/$R && cat repo-a"},
        "cwd": str(project.root),
    }
    assert handler.matches(hook_input)
    reason = handler.handle(hook_input).reason
    assert reason is not None
    assert "`repo-a`" in reason
    assert "could not place" in reason
    assert "could not be worked out" not in reason


# ── The script-author route (GitHub #421) ────────────────────────────────────
# A written script is not judged again when it is run, so a script the guard cannot
# place stays denied. The denial names what it could not place.

SHEBANG = "#!/usr/bin/env bash\nset -euo pipefail\n"

# Each shape the review of PR 422 proved must stay a denial, with the link scan unfinished.
SCRIPT_DENIED = [
    'cd "$R" && cat "key"',
    'cd "$R" && cat <key',
    'cd "$R" && cat k*',
    'cd "$R" && cat ../dl/*',
    'cd "$R" && cat ../repo-a/key',
    'cd "$R" && cat ../dl',
    'cd "$R" && tar -hcf - ../dl',
    'tar -C "$R" -hcf - .',
    'tar --directory="$R" -hcf - .',
    'tar -cf - -C "$R" key',
    'cd "$R" && cat key',
    'pushd "$R" >/dev/null\ncat key',
]


def _script_denial(project: Project, name: str, content: str) -> str | None:
    handler = SecretFileGuardHandler()
    hook_input: dict[str, Any] = {
        "tool_name": "Write",
        "tool_input": {"file_path": str(project.root / name), "content": content},
        "cwd": str(project.root),
    }
    if not handler.matches(hook_input):
        return None
    result = handler.handle(hook_input)
    return result.reason if result.decision is Decision.DENY else None


@pytest.mark.parametrize("body", SCRIPT_DENIED)
@pytest.mark.parametrize("name", ["run.sh", "run", "Makefile", "run.py"])
def test_a_script_that_cannot_be_placed_is_still_denied(
    unscanned: Project, name: str, body: str
) -> None:
    if name == "Makefile":
        content = "all:\n\t" + body.replace("\n", "\n\t") + "\n"
    elif name == "run.py":
        content = f"import os\nos.system({body!r})\n"
    else:
        content = SHEBANG + body + "\n"
    assert _script_denial(unscanned, name, content) is not None


def test_the_denial_names_the_word_its_line_and_the_computed_directory_change(
    unscanned: Project,
) -> None:
    content = SHEBANG + '# collect the evidence\nR=$(mktemp -d)\ntar -cf - -C "${R}" evidence\n'
    reason = _script_denial(unscanned, "run.sh", content)
    assert reason is not None
    assert "`evidence`" in reason
    assert "line 5, column 21" in reason
    assert 'tar -cf - -C "${R}" evidence' in reason
    assert "line 5" in reason
    assert "#!" not in reason
    assert "line 3" not in reason


def test_the_denial_names_a_cd_and_the_first_word_after_it(unscanned: Project) -> None:
    reason = _script_denial(unscanned, "run.sh", SHEBANG + 'cd "$R"\ncat notes\n')
    assert reason is not None
    assert "`notes`" in reason
    assert "line 4, column 5" in reason
    assert 'cd "$R"' in reason
    assert "line 3" in reason
    assert "#!" not in reason


def test_a_directory_option_is_named_as_the_directory_change_it_is(unscanned: Project) -> None:
    reason = _script_denial(unscanned, "run.sh", SHEBANG + 'tar --directory="$R" -cf - evidence\n')
    assert reason is not None
    assert '--directory="$R"' in reason
    assert "`evidence`" in reason


def test_the_denial_explains_that_a_script_is_not_judged_again_when_run(
    unscanned: Project,
) -> None:
    reason = _script_denial(unscanned, "run.sh", SHEBANG + 'cd "$R"\ncat notes\n')
    assert reason is not None
    assert "not judged again" in reason
    assert "literal directories" in reason


def test_a_plain_script_with_a_shebang_and_no_computed_cd_is_allowed(unscanned: Project) -> None:
    assert _script_denial(unscanned, "run.sh", SHEBANG + "echo hello\n") is None


@pytest.mark.parametrize("body", ['cd "$R" && pwd\n', 'for r in $LIST; do cd "$r" && pwd; done\n'])
def test_a_script_of_command_names_after_a_computed_cd_is_allowed(
    unscanned: Project, body: str
) -> None:
    assert _script_denial(unscanned, "run.sh", body) is None


def test_a_shebang_beside_a_computed_cd_keeps_its_verdict_and_is_not_named(
    unscanned: Project,
) -> None:
    reason = _script_denial(unscanned, "run.sh", SHEBANG + 'cd "$R" && pwd\n')
    assert reason is not None
    assert 'cd "$R" && pwd' in reason
    assert "#!" not in reason
    assert "No word after it could be singled out" in reason


# ── A quoted word never carries a secret-list term (GitHub #421) ─────────────
# The denial quotes the caller's own line and word to be useful. A term of the secret
# word list must never reach a reason, so each quote passes the shared redactor first.

_TERM = "quokka-" + "fixture-term"
_REDACTED = sr.REDACTED_PLACEHOLDER

SCRIPT_BODIES_WITH_A_TERM = [
    f'cd "$R/{_TERM}"\ncat notes\n',
    f'cd "$R" && export TOKEN={_TERM}\ncat notes\n',
    f'tar --directory="$R" -cf - evidence # {_TERM}\n',
    f'cd "$R"\ncat {_TERM}\n',
    f'cd "$R"\ncat notes {_TERM}\n',
    f'pushd "$R" # {_TERM}\ncat key\n',
]


@pytest.fixture()
def word_list(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fixture secret word list holding one term, found as the daemon finds the real one."""
    path = tmp_path / ("block-words." + "secret")
    path.write_text(f"{_TERM}\n")
    monkeypatch.setattr(sr, "_resolve_active_path", lambda: path)
    sr.reset_terms_cache()
    return path


@pytest.mark.parametrize("body", SCRIPT_BODIES_WITH_A_TERM)
def test_a_script_denial_never_quotes_a_secret_term(
    unscanned: Project, word_list: Path, body: str
) -> None:
    reason = _script_denial(unscanned, "run.sh", SHEBANG + body)
    assert reason is not None
    assert _TERM not in reason.lower()


def test_a_redacted_quote_keeps_its_line_and_column(unscanned: Project, word_list: Path) -> None:
    reason = _script_denial(unscanned, "run.sh", SHEBANG + f'cd "$R"\ncat {_TERM}\n')
    assert reason is not None
    assert _TERM not in reason
    assert _REDACTED in reason
    assert "line 4, column 5" in reason


def test_a_bash_denial_naming_an_unplaced_word_never_quotes_a_secret_term(
    unscanned: Project, word_list: Path
) -> None:
    reason = _denial(unscanned, f"cd fx/$R && cat {_TERM}")
    assert reason is not None
    assert _TERM not in reason
    assert "could not place" in reason


def test_a_loop_list_word_denial_never_quotes_a_secret_term(
    unscanned: Project, word_list: Path
) -> None:
    reason = _denial(unscanned, f"for r in {_TERM}; do (cd fx/$r && pwd); done")
    assert reason is not None
    assert _TERM not in reason


def test_a_quoted_line_is_one_short_line(unscanned: Project) -> None:
    long_line = 'cd "$R" && ' + "x" * 300
    reason = _script_denial(unscanned, "run.sh", SHEBANG + long_line + "\ncat notes\n")
    assert reason is not None
    assert "x" * 300 not in reason
    assert guard_module._quoted("a\nb") == "a"
    assert len(guard_module._quoted(long_line)) <= (
        guard_module._QUOTE_MAX_CHARS + len(guard_module._QUOTE_ELLIPSIS)
    )


def test_with_no_word_list_the_quote_is_unchanged(
    unscanned: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sr, "_resolve_active_path", lambda: tmp_path / "absent-list")
    sr.reset_terms_cache()
    reason = _script_denial(unscanned, "run.sh", SHEBANG + 'cd "$R"\ncat notes\n')
    assert reason is not None
    assert "`notes`" in reason


def test_an_unreadable_word_list_withholds_the_quote_and_keeps_the_verdict(
    unscanned: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sr, "_resolve_active_path", lambda: tmp_path)
    sr.reset_terms_cache()
    reason = _script_denial(unscanned, "run.sh", SHEBANG + f'cd "$R"\ncat {_TERM}\n')
    assert reason is not None
    assert _TERM not in reason
