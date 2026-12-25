"""A file pattern in a Python, Ruby or Node program is matched against the files (GitHub #1160)."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.indexed_project import index_project

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import SecretFileGuardHandler
from claude_code_hooks_daemon.utils import protected_file_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

# Assembled so this file never spells a protected name itself.
_SUFFIX = "sec" + "ret"

_REACHES_A_PROTECTED_FILE = [
    "python3 -c \"import glob; print(glob.glob('dem*'))\"",
    'python3 -c "import glob; print(glob.glob(\\"dem*\\"))"',
    "python3 -c 'import glob; print(glob.glob(\"dem*\"))'",
    "python3 -c \"import glob; print(open(glob.glob('dem*')[0]).read())\"",
    'python3 -c "import glob; print(glob.glob(\\"*.sec*\\"))"',
    "python3 -c \"import glob; print(glob.glob('deep/k*'))\"",
    "python3 -c \"import glob; print(glob.glob('**/k*', recursive=True))\"",
    "python3 -c \"from pathlib import Path; print(*Path('deep').glob('k*'))\"",
    "python3 -c \"from pathlib import Path; print(*Path('.').rglob('k*'))\"",
    "python3 - <<'E'\nimport glob\nprint(glob.glob('dem*'))\nE",
    "cat > a.py <<'E'\nimport glob\nprint(glob.glob('dem*'))\nE\npython3 a.py",
    'bash -c "python3 -c \'import glob; print(glob.glob(\\"dem*\\"))\'"',
    "ruby -e 'puts Dir.glob(\"dem*\")'",
    "ruby -e 'puts Dir[\"dem*\"]'",
    "node -e \"console.log(require('fs').globSync('dem*'))\"",
    "(python3 -c \"import glob; print(glob.glob('dem*'))\")",
    "x=$(python3 - <<'E'\nimport glob; print(glob.glob('dem*'))\nE\n)",
    "docker exec -i c python3 - <<'E'\nimport glob; print(glob.glob('dem*'))\nE",
    "echo \"import glob; print(glob.glob('dem*'))\" > t.py; python3 t.py",
    'P="import glob; print(glob.glob(\'dem*\'))"; python3 -c "$P"',
    "{ echo \"import glob; print(glob.glob('dem*'))\"; } | python3",
]

_REACHES_NONE = [
    "python3 -c \"import glob; print(glob.glob('src/*.py'))\"",
    "python3 -c \"import glob; print(glob.glob('**/*.py', recursive=True))\"",
    "python3 -c \"import glob; print(glob.glob('src/a*'))\"",
    "python3 -c \"import glob; print(glob.glob('*'))\"",
    "python3 -c \"from pathlib import Path; print(*Path('.').rglob('*'))\"",
    "ruby -e 'puts Dir.glob(\"src/*.py\")'",
    "grep -rn \"glob('dem*')\" src",
    "cat > note.md <<'E'\nIn python glob.glob('dem*') reaches it.\nE",
    # The word python beside a glob call that is only text.
    "git grep -n \"glob.glob('dem*')\" -- python",
    "grep -rn \"glob('dem*')\" src/python",
    "python3 -m pytest -q; grep -n \"glob('dem*')\" x.py",
    "echo \"python glob('dem*')\"",
    "cat > t.py <<'E'\n# python\nprint(glob.glob('dem*'))\nE",
    "git commit -m \"$(cat <<'E'\nFix: python glob.glob('dem*') is judged\nE\n)\"",
]


@pytest.fixture()
def project(tmp_path: Path) -> Iterator[Path]:
    """A project with a protected file at its root and one in ``deep``."""
    root = tmp_path / "project"
    for name in (f"demo.{_SUFFIX}", f"deep/key.{_SUFFIX}", "src/a.py"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(b"not-a-real-secret\n")
    protected_file_index.reset_index_cache()
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(root)),
        patch.object(sfm, "resolve_project_root", return_value=str(root)),
    ):
        index_project(root, SecretFileGuardHandler()._patterns())
        yield root
    protected_file_index.reset_index_cache()


def _verdict(root: Path, command: str) -> Decision:
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(root),
    }
    handler = SecretFileGuardHandler()
    if not handler.matches(hook_input):
        return Decision.ALLOW
    return handler.handle(hook_input).decision


@pytest.mark.parametrize("command", _REACHES_A_PROTECTED_FILE)
def test_a_pattern_that_reaches_a_protected_file_is_denied(project: Path, command: str) -> None:
    assert _verdict(project, command) is Decision.DENY


@pytest.mark.parametrize("command", _REACHES_NONE)
def test_a_pattern_that_reaches_none_or_only_lists_is_allowed(project: Path, command: str) -> None:
    assert _verdict(project, command) is Decision.ALLOW
