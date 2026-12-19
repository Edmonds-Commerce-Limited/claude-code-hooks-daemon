"""`utils.settings_repair` does not import `install` at module level (Plan 00652 Task 2.3b, F4).

`utils` is the lower layer. The relay-direct specs live in `install` and load the
project config, so importing them at module level made `utils` depend on
`install` and put the config load on every import of the repair module. The
import stays inside the function that needs it.
"""

from __future__ import annotations

import ast
from pathlib import Path

from claude_code_hooks_daemon.utils import settings_repair

_INSTALL_PACKAGE = "claude_code_hooks_daemon.install"


def _module_level_imports(source: str) -> list[str]:
    imported: list[str] = []
    for node in ast.parse(source).body:
        if isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.append(node.module)
        elif isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
    return imported


def test_no_module_level_import_of_the_install_package() -> None:
    source = Path(settings_repair.__file__).read_text(encoding="utf-8")
    offenders = [
        name
        for name in _module_level_imports(source)
        if name == _INSTALL_PACKAGE or name.startswith(_INSTALL_PACKAGE + ".")
    ]
    assert offenders == []
