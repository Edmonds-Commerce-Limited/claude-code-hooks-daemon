"""The rescue record: written to git config and the ledger, read back, expired by age (#821)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchRescueConfig
from claude_code_hooks_daemon.core.branch_rescue_record import (
    RescueKind,
    RescueProof,
    expired,
    read_rescue_records,
    record_rescue,
)
from tests.support.git_fixtures import git_setup_timeout

_SHA = "a" * 40


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    )
    return done.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    return root


def _proof() -> RescueProof:
    return RescueProof(RescueKind.COMMIT, _SHA, ("A: no ref holds it", "B: reflog", "C: unlanded"))


def test_a_record_reads_back_with_its_proof(repo: Path) -> None:
    record_rescue(repo, "feat/saved", _proof(), BranchesConfig(), now=1000.0)
    record = read_rescue_records(repo)["feat/saved"]
    assert (record.sha, record.at, record.kind) == (_SHA, 1000.0, RescueKind.COMMIT)
    assert record.proof == "A: no ref holds it | B: reflog | C: unlanded"


def test_the_proof_is_appended_to_the_ledger_as_a_rescued_line(repo: Path) -> None:
    config = BranchesConfig()
    record_rescue(repo, "saved", _proof(), config, now=1000.0)
    line = json.loads((repo / config.reject.ledger_path).read_text().splitlines()[0])
    assert line["outcome"] == "rescued"
    assert line["branch"] == "saved"
    assert line["proof"] == _proof().summary


def test_an_incomplete_record_is_not_a_rescue(repo: Path) -> None:
    git(repo, "config", "branch.half.hooksDaemonRescued", _SHA)
    assert read_rescue_records(repo) == {}


def test_no_records_reads_as_empty(repo: Path) -> None:
    assert read_rescue_records(repo) == {}


def test_a_record_expires_after_the_configured_hours(repo: Path) -> None:
    record_rescue(repo, "saved", _proof(), BranchesConfig(), now=0.0)
    record = read_rescue_records(repo)["saved"]
    config = BranchesConfig(rescue=BranchRescueConfig(max_age_hours=2))
    assert not expired(record, config, 2 * 3600 - 1)
    assert expired(record, config, 2 * 3600)
