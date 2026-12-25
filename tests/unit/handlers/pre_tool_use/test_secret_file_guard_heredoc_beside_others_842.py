"""What stands beside a heredoc does not decide how its body is read (GitHub #842).

A script written to a computed file (``cat > "$f/a" <<'EOF'``) is text, unless the command also
opens a descriptor on a process, since the computed name may be that descriptor. Only an
``exec`` that opens one does so: ``exec real "$@"``, ``exec 3>&1`` or the word in a comment do not.
"""

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import pytest
from tests.indexed_project import index_project

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import SecretFileGuardHandler
from claude_code_hooks_daemon.utils import protected_file_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

# Assembled so this file never spells a protected name itself.
_NAME = "demo.sec" + "ret"

_FIRST = (
    "cat > \"$f/a\" <<'EOF'\n"
    '#!/usr/bin/env bash\nfor a in "$@"; do\n  case "$a" in --name=*) v="${a#*=}" ;; esac\ndone\n'
    "EOF\n"
)

_BESIDE = [
    'exec real "$@"',
    "exec 3>&1",
    "exec 3>&-",
    "exec 3>&1 4>&2",
    "exec >&2",
    "exec >& 2; echo a",
    "exec 3<&0 >&3-",
    "docker exec x y",
    "echo exec",
    "# we exec it",
    'cat > "$f/b" <<\'EOF\'\nexec real "$@"\nEOF',
    'cat > "$f/b" <<EOF\nexec real "\\$@"\nEOF',
    'cat > "$f/b" <<EOF\nexec real "\\$@" >> "$log"\nEOF',
    'cat > "$f/b" <<EOF\nprintf \'%s\\n\' "\\$*" >> "$log"\nEOF',
    'cat > "$f/b" <<EOF\ncase "\\$1" in --x=*) y > "$log" ;; esac\nEOF',
]

_OPENS_ON_A_PROCESS = [
    "exec 3> >(bash)",
    'exec 3>"$pipe"',
    "exec {fd}<>pipe",
    "exec 4>&1 3>pipe",
    "exec &>pipe",
    "exec &>>pipe",
    "exec >&pipe",
    "exec 1>&pipe",
    "exec >&2x",
    'exec >& "$pipe"',
    "exec 3>&1 &>pipe",
    "coproc bash",
]

_EXPANDING_BODIES = [
    'echo "\\$*" >> "$log"',
    'echo "\\$@" >> "$log"',
    'echo \\$* >> "$log"',
    'case "\\$1" in --x=*) y ;; esac; echo "$log"',
    'echo \\$((2 * 3)) "$log"',
]


@pytest.fixture()
def project(tmp_path: Path) -> Iterator[Path]:
    """A project with one protected file at its root."""
    root = tmp_path / "project"
    root.mkdir()
    (root / _NAME).write_bytes(b"not-a-real-value\n")
    protected_file_index.reset_index_cache()
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(root)),
        patch.object(sfm, "resolve_project_root", return_value=str(root)),
    ):
        index_project(root, SecretFileGuardHandler()._patterns())
        yield root
    protected_file_index.reset_index_cache()


def _refused(project: Path, command: str) -> bool:
    handler = SecretFileGuardHandler()
    event = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(project)}
    return handler.matches(event) and handler.handle(event).decision is Decision.DENY


@pytest.mark.parametrize("beside", _BESIDE)
def test_a_command_beside_it_changes_nothing(project: Path, beside: str) -> None:
    assert not _refused(project, _FIRST)
    assert not _refused(project, _FIRST + beside)
    assert not _refused(project, f"{beside}\n{_FIRST}")


@pytest.mark.parametrize("beside", _OPENS_ON_A_PROCESS)
def test_a_descriptor_on_a_process_keeps_the_body_judged(project: Path, beside: str) -> None:
    assert _refused(project, f"{beside}\ncat > \"$f\" <<'EOF'\ncat dem*\nEOF")


@pytest.mark.parametrize("body", _EXPANDING_BODIES)
def test_an_escaped_parameter_in_an_expanding_body(project: Path, body: str) -> None:
    assert not _refused(project, f'cat > "$f/b" <<EOF\n{body}\nEOF')


@pytest.mark.parametrize(
    "command",
    [
        'cat > "$f/b" <<EOF\n$(cat dem*) \\$* "$log"\nEOF',
        'bash <<EOF\ncat dem* "\\$*" "$log"\nEOF',
        'cat <<EOF | bash\ncat dem* "\\$*" "$log"\nEOF',
        f'cat > "$f/b" <<EOF\ncat {_NAME} "\\$*" "$log"\nEOF',
        f"{_FIRST}exec cat dem*",
        f'{_FIRST}exec cat {_NAME} "$@"',
    ],
)
def test_what_reads_a_protected_file_stays_refused(project: Path, command: str) -> None:
    assert _refused(project, command)


@pytest.mark.parametrize("arm", ["  --name=*) v=2 ;;\n", "  --name=*) v=2 ;;\n  dem*) w=1 ;;\n"])
def test_an_edit_inside_a_case_statement_beside_a_stub(project: Path, arm: str) -> None:
    script = project / "suite.bash"
    old = "  --name=*) v=1 ;;\n"
    script.write_text(
        '#!/usr/bin/env bash\ncat > "$f/a" <<\'EOF\'\ncase "$1" in\n' + old + "esac\nEOF\n"
        'cat > "$f/b" <<EOF\nexec real "\\$@" >> "$log"\nEOF\n'
    )
    event = {
        "tool_name": "Edit",
        "tool_input": {"file_path": str(script), "old_string": old, "new_string": arm},
        "cwd": str(project),
    }
    handler = SecretFileGuardHandler()
    assert not (handler.matches(event) and handler.handle(event).decision is Decision.DENY)
