"""A trimmed variable (``${wt##*/}``) is judged as the variable is, past the link limit too."""

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import pytest
from tests.indexed_project import index_project

from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import SecretFileGuardHandler
from claude_code_hooks_daemon.utils import link_index, protected_file_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

# Assembled so this file never spells a protected name itself.
_NAME = "demo.sec" + "ret"

_MOVE = 'cd "$1"\n'

_NO_READ = {
    "the variable itself": "name=$wt\n",
    "the last part": "name=${wt##*/}\n",
    "the last part, quoted": 'name="${wt##*/}"\n',
    "the folder": "local name=${wt%/*}\n",
    "without an ending": "name=${wt%.md}\n",
    "an argument": 'echo "${wt##*/}"\n',
}
_STILL_JUDGED = {
    "a default": "cat ${wt:-to/x}\n",
    "a replacement": "cat ${wt/a/to}\n",
    "a trimmed variable with a path after it": "cat ${wt%/*}/to/x\n",
    "a path through a link": "cat to/x\n",
    "an ending that is a protected name": f"cat ${{wt%.{_NAME}}}\n",
}


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """A project whose links are more than the scan resolves one by one."""
    root = tmp_path_factory.mktemp("linked") / "project"
    (root / "vault").mkdir(parents=True)
    (root / "vault" / _NAME).write_bytes(b"not-a-real-value\n")
    for number in range(sfm.LINK_SCAN_DIRECTORY_CAP + 8):
        (root / f"d{number}").mkdir()
        (root / f"d{number}" / "to").symlink_to(root / "vault")
    protected_file_index.reset_index_cache()
    link_index.reset_link_indexes()
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(root)),
        patch.object(sfm, "resolve_project_root", return_value=str(root)),
    ):
        index_project(root, SecretFileGuardHandler()._patterns())
        # Until the names of the links are known, any word after the move may be one.
        link_index.prewarm(str(root))
        link_index.wait_for_link_index(60.0)
        yield root
    protected_file_index.reset_index_cache()
    link_index.reset_link_indexes()


def _is_silent(project: Path, script: str) -> bool:
    handler = SecretFileGuardHandler()
    tool_input = {"file_path": str(project / "run.sh"), "content": f"#!/usr/bin/env bash\n{script}"}
    event = {"tool_name": "Write", "tool_input": tool_input, "cwd": str(project)}
    if not handler.matches(event):
        return True
    result = handler.handle(event)
    return not (result.reason or result.context)


@pytest.mark.parametrize("line", _NO_READ.values(), ids=_NO_READ.keys())
def test_a_trimmed_variable_brings_no_warning(project: Path, line: str) -> None:
    assert _is_silent(project, _MOVE + line)


@pytest.mark.parametrize("line", _STILL_JUDGED.values(), ids=_STILL_JUDGED.keys())
def test_text_that_may_name_a_file_is_still_judged(project: Path, line: str) -> None:
    assert not _is_silent(project, _MOVE + line)
