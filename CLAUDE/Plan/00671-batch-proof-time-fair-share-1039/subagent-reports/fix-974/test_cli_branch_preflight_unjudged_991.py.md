Origin: worktree fix-974, tests/unit/daemon/test_cli_branch_preflight_unjudged_991.py

```python
"""branch-preflight exits with its own code when it could not judge a creation (#991).

When git cannot be read the creation report holds only a "could not judge" note,
and preflight used to exit 0, the code for "may create". A caller that reads the
exit code alone then created the branch on a verdict nobody reached. Preflight now
exits EXIT_CREATION_UNJUDGED, distinct from 0 (may create) and from
EXIT_CREATION_REFUSED (a pool refuses). The guard itself is unchanged: it refuses
nothing on the same failure.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import branch_creation
from claude_code_hooks_daemon.core.branch_creation import (
    EXIT_CREATION_REFUSED,
    EXIT_CREATION_UNJUDGED,
    creation_report,
)
from tests.unit.daemon.test_cli_branch_preflight import _project, _run

_GIT_ERROR = "for-each-ref timed out"


@pytest.fixture
def unreadable_refs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(branch_creation, "_read_refs", lambda repo, config: _GIT_ERROR)


def test_the_code_is_its_own() -> None:
    assert EXIT_CREATION_UNJUDGED not in (0, 1, 2, 3, EXIT_CREATION_REFUSED)


@pytest.mark.usefixtures("unreadable_refs")
def test_an_unreadable_pool_exits_unjudged(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _project(tmp_path, "  wip:\n    cap: 5\n")
    assert _run(project, "fresh") == EXIT_CREATION_UNJUDGED
    out = capsys.readouterr().out
    assert "could not judge" in out
    assert "A branch may be created" not in out


@pytest.mark.usefixtures("unreadable_refs")
def test_json_says_the_creation_was_not_judged(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _project(tmp_path, "  wip:\n    cap: 5\n")
    assert _run(project, "--json", "fresh") == EXIT_CREATION_UNJUDGED
    document = json.loads(capsys.readouterr().out)
    assert document["judged"] is False
    assert _GIT_ERROR in document["unjudged_reason"]


def test_a_readable_pool_is_judged_in_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _project(tmp_path, "  wip:\n    cap: 5\n")
    assert _run(project, "--json", "fresh") == 0
    document = json.loads(capsys.readouterr().out)
    assert document["judged"] is True
    assert document["unjudged_reason"] is None


def test_a_reset_of_an_existing_branch_still_exits_zero(tmp_path: Path) -> None:
    project = _project(tmp_path, "  wip:\n    cap: 1\n    mode: block\n    creation_grace: 0\n")
    report = creation_report(project, _config(project), "open", name_is_branch=True)
    assert report.unjudged is None
    assert report.may_create


@pytest.mark.usefixtures("unreadable_refs")
def test_the_report_carries_the_git_error(tmp_path: Path) -> None:
    project = _project(tmp_path, "  wip:\n    cap: 5\n")
    report = creation_report(project, _config(project), "fresh")
    assert report.unjudged == _GIT_ERROR
    # The guard reads the same report and refuses nothing on it.
    assert report.may_create


def _config(project: Path) -> branch_creation.BranchesConfig:
    from claude_code_hooks_daemon.daemon.cli import _branches_config

    return _branches_config(project)

```
