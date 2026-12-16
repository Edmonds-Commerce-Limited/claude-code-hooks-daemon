"""An unresolvable path or variable in script content is not a protected mention (v3.77.1).

Reports (GitHub #460, client issues 563 and 571, N908): scripts naming no
protected path were denied because a `</dev/null` redirect, a `${output}`
expansion, a `cd "$dir"` or the standard `SCRIPT_DIR` header could not be
placed. Content that really names a protected path must still be denied.

Synthetic fixtures only; protected and proc names are assembled so this file
never spells one.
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
from claude_code_hooks_daemon.utils.resolution_failure import (
    ProcessViewRefusedError,
    refuse_process_view,
)

_PROTECTED = "id_" + "rsa"
_PROC_SELF = "/pro" + "c/self"
_MAPS = [f"{_PROC_SELF}/{name}" for name in ("uid_map", "gid_map", "setgroups")]
SHEBANG = "#!/usr/bin/env bash\nset -euo pipefail\n"


@dataclass(frozen=True)
class Project:
    root: Path
    variant: str


@pytest.fixture(params=["scanned", "unscanned", "many-directories"])
def project(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Project]:
    root = tmp_path.resolve() / "proj"
    (root / "scripts").mkdir(parents=True)
    (root / _PROTECTED).write_bytes(b"DUMMY\n")
    if request.param == "many-directories":
        for number in range(40):
            (root / "scripts" / f"d{number}").mkdir()
            (root / f"top{number}").mkdir()
    if request.param == "unscanned":
        monkeypatch.setattr(sfm, "_scan_from_index", lambda _root: None)
        monkeypatch.setattr(sfm, "LINK_SCAN_DIRECTORY_CAP", 1)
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
        yield Project(root=root, variant=str(request.param))
    link_index.reset_link_indexes()
    protected_file_index.reset_index_cache()


def _denied(project: Project, tool: str, name: str, content: str) -> bool:
    field = "content" if tool == "Write" else "new_string"
    hook_input: dict[str, Any] = {
        "tool_name": tool,
        "tool_input": {"file_path": str(project.root / name), field: content},
        "cwd": str(project.root),
    }
    handler = SecretFileGuardHandler()
    if not handler.matches(hook_input):
        return False
    return handler.handle(hook_input).decision is Decision.DENY


def _warned(project: Project, name: str, content: str) -> bool:
    """True when a Write is ALLOWED with the not-fully-judged warning (never a deny)."""
    hook_input: dict[str, Any] = {
        "tool_name": "Write",
        "tool_input": {"file_path": str(project.root / name), "content": content},
        "cwd": str(project.root),
    }
    handler = SecretFileGuardHandler()
    if not handler.matches(hook_input):
        return False
    result = handler.handle(hook_input)
    assert result.decision is Decision.ALLOW
    assert result.rule is None
    text = " ".join(result.context or [])
    assert "could NOT fully judge" in text
    assert "a word after a change of directory could not be placed" in text
    assert "not judged again when it runs" in text
    return True


def _unplaced_only_when_the_link_scan_is_unfinished(
    project: Project, name: str, content: str
) -> None:
    """Never denied; warned about exactly when the link scan could not finish."""
    assert not _denied(project, "Write", name, content)
    assert _warned(project, name, content) is (project.variant == "unscanned")


ALLOWED_CONTENT = [
    ("Edit", "lib/run.inc.bash", 'tool_run </dev/null >"${output}" 2>&1\n'),
    ("Write", "scripts/test-a.bash", SHEBANG + 'cd "$dir"\ngit -C "$dir" status\n'),
    (
        "Write",
        "scripts/test-b.bash",
        SHEBANG + "".join(f'cd "$dir{i}"\ngit -C "$dir{i}" log\n' for i in range(40)),
    ),
    (
        "Write",
        "scripts/run.bash",
        SHEBANG
        + 'SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"\ncd "$SCRIPT_DIR"\nmake\n',
    ),
    (
        "Write",
        "scripts/test-c.bash",
        SHEBANG + 'f="$(mktemp)"\ncat "$f"\ncat "${f}.out" </dev/null\n',
    ),
    (
        "Write",
        "scripts/test-e.bash",
        'f() { local n; n="$(git -C "${ROOT}" show "${SHA}:x")"; printf \'%s\\n\' "${n}"; }\n',
    ),
    (
        "Write",
        "scripts/test-g.bash",
        SHEBANG + 'ROOT="$(git rev-parse --show-toplevel)"\ncd "${ROOT}"\ngit -C "$ROOT" status\n',
    ),
    (
        "Write",
        "scripts/test-h.bash",
        SHEBANG + 'scriptDir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"\ncd "$scriptDir"\n',
    ),
    (
        "Write",
        "scripts/test-d.bash",
        SHEBANG + f'printf "0 1000 1" >{_MAPS[0]}\nprintf "0 1000 1" >{_MAPS[1]}\n'
        f"echo deny >{_MAPS[2]}\n",
    ),
]


@pytest.mark.parametrize(("tool", "name", "content"), ALLOWED_CONTENT)
def test_unresolvable_paths_in_script_content_are_allowed(
    project: Project, tool: str, name: str, content: str
) -> None:
    assert not _denied(project, tool, name, content)


DENIED_CONTENT = [
    SHEBANG + f"cat {_PROTECTED}\n",
    SHEBANG + f'cd "$dir"\ncat {_PROTECTED}\n',
    SHEBANG + f'out="${{x}}"\ncat ./{_PROTECTED} </dev/null >"$out"\n',
    SHEBANG + f'SCRIPT_DIR="$(cd "$(dirname "${{BASH_SOURCE[0]}}")" && pwd)"\ncat {_PROTECTED}\n',
]


@pytest.mark.parametrize("content", DENIED_CONTENT)
def test_a_real_protected_path_in_script_content_is_still_denied(
    project: Project, content: str
) -> None:
    assert _denied(project, "Write", "scripts/test-x.bash", content)


@pytest.mark.parametrize("name", ["uid_map", "gid_map", "setgroups"])
def test_the_id_map_files_are_plain_process_files(name: str) -> None:
    refuse_process_view(f"{_PROC_SELF}/{name}")


@pytest.mark.parametrize("tail", ["cwd/x", "root/x", "fd/3", "cwd", "uid_map/x"])
def test_other_process_view_paths_are_still_refused(tail: str) -> None:
    with pytest.raises(ProcessViewRefusedError):
        refuse_process_view(f"{_PROC_SELF}/{tail}")


def test_a_word_read_after_a_computed_cd_warns_when_it_is_also_a_name(
    project: Project,
) -> None:
    """`status` is a git subcommand in one place and a path read in another: the read counts."""
    content = SHEBANG + 'cd "$dir"\ngit -C "$dir" status\ncat status\n'
    # Only the unfinished link scan cannot tell where `status` leads: it warns, the others place it.
    _unplaced_only_when_the_link_scan_is_unfinished(project, "scripts/test-y.bash", content)


def test_a_redirect_target_after_a_computed_cd_is_still_a_read_of_an_unplaced_word(
    project: Project,
) -> None:
    """`printf` opens no argument, but its redirect target is opened (and may be a link)."""
    content = SHEBANG + 'cd "$dir"\nprintf "%s" "$x" > out.txt\n'
    _unplaced_only_when_the_link_scan_is_unfinished(project, "scripts/test-z.bash", content)


def test_a_substituted_command_name_is_not_a_read_but_its_arguments_still_are(
    project: Project,
) -> None:
    content = SHEBANG + 'cd "$dir"\nn="$(cat notes.txt)"\n'
    _unplaced_only_when_the_link_scan_is_unfinished(project, "scripts/test-w.bash", content)


@pytest.mark.parametrize(
    "line",
    [
        'echo "$(< notes)"',
        "echo `cat notes`",
        "echo x >& notes",
        "echo x >| notes",
        "git diff --no-index a:b c:d",
    ],
    ids=["substitution-read", "backtick", "redirect-amp", "redirect-clobber", "diff-no-index"],
)
def test_a_word_that_opens_a_file_after_a_computed_cd_is_still_unplaced(
    project: Project, line: str
) -> None:
    """A substituted command's argument, a `>&`/`>|` target and a `--no-index` path are reads."""
    content = SHEBANG + 'cd "$dir"\n' + line + "\n"
    _unplaced_only_when_the_link_scan_is_unfinished(project, "scripts/test-v.bash", content)


@pytest.mark.parametrize(
    "line",
    ["echo ./notes | sh", "printf './notes' | bash", "echo notes/x | xargs cat"],
    ids=["echo-to-sh", "printf-to-bash", "echo-to-xargs"],
)
def test_printed_words_piped_into_a_runner_after_a_computed_cd_are_still_unplaced(
    project: Project, line: str
) -> None:
    """A shell or `xargs` reading the printed text opens it, so its words are reads again."""
    content = SHEBANG + 'cd "$dir"\n' + line + "\n"
    _unplaced_only_when_the_link_scan_is_unfinished(project, "scripts/test-u.bash", content)


def test_printed_words_reaching_no_runner_after_a_computed_cd_are_allowed(
    project: Project,
) -> None:
    content = SHEBANG + 'cd "$dir"\necho notes\necho ./notes | wc -l\n'
    assert _denied(project, "Write", "scripts/test-t.bash", content) is False
