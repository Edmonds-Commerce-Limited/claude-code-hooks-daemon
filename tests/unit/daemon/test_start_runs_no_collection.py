"""The daemon's start runs no garbage collection while it builds the controller.

A full collection in the start reads every object made so far and costs the caller that waits
for the daemon.
"""

import gc
import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.support.git_fixtures import git_setup_timeout

from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.daemon import cli
from claude_code_hooks_daemon.daemon.controller import DaemonController

_CONFIG = "version: '2.0'\ndaemon:\n  idle_timeout_seconds: 600\n  log_level: INFO\nhandlers: {}\n"

#: A build in a process of its own. Nothing is collected before it, and its limits are so low
#: that a full collection comes after a few hundred new objects. A young one may still run
#: right behind the build, so only the full ones are judged.
_BUILD = """
import gc
gc.disable()
import json, os, sys
from pathlib import Path
from claude_code_hooks_daemon.daemon import cli
project = Path(sys.argv[1])
os.chdir(project)
config = cli.Config.find_and_load(project)
counts = lambda: [generation["collections"] for generation in gc.get_stats()]
before = counts()
gc.set_threshold(50, 1, 1)
gc.enable()
cli._build_initialised_controller(config, project, defer_nonessential_startup=True)
on = gc.isenabled()
gc.disable()
print(json.dumps({
    "collections": [now - then for now, then in zip(counts(), before)],
    "on afterwards": on,
}))
"""


@pytest.fixture(autouse=True)
def _collector_on_again() -> Iterator[None]:
    yield
    gc.enable()


@pytest.fixture
def config(tmp_path: Path) -> Config:
    path = tmp_path / ".claude" / "hooks-daemon.yaml"
    path.parent.mkdir()
    path.write_text(_CONFIG, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "remote", "add", "origin", "git@github.com:example/example.git"],
        cwd=tmp_path,
        check=True,
    )
    return Config.find_and_load(tmp_path)


@pytest.mark.usefixtures("config")
def test_a_build_runs_no_full_collection(tmp_path: Path) -> None:
    """Counted in a process of its own, from a state made here in which a build that does not
    pause the collector runs a full collection for certain.
    """
    source = str(Path(cli.__file__).resolve().parents[2])
    done = subprocess.run(
        [sys.executable, "-c", _BUILD, str(tmp_path)],
        env={**os.environ, "PYTHONPATH": source},
        capture_output=True,
        text=True,
        check=False,
        timeout=git_setup_timeout(),
    )
    assert done.returncode == 0, done.stderr
    build = json.loads(done.stdout.splitlines()[-1])
    assert build["collections"][2] == 0, f"full collections during the build: {build}"
    assert build["on afterwards"], build


def test_the_collector_is_on_again_after_a_build_that_fails(
    config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    during: list[bool] = []

    def fails(*_args: Any, **_kwargs: Any) -> None:
        during.append(gc.isenabled())
        raise RuntimeError("no controller")

    monkeypatch.setattr(DaemonController, "initialise", fails)
    with pytest.raises(RuntimeError, match="no controller"):
        cli._build_initialised_controller(config, tmp_path)
    assert during == [False]
    assert gc.isenabled()
