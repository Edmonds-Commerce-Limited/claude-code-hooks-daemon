"""The open-pull-request record the hygiene runner writes and the stop guard reads (Plan 00665 A3)."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_handover import HandoverRemoval
from claude_code_hooks_daemon.core.branch_hygiene_runner import HygieneRunner
from claude_code_hooks_daemon.core.branch_open_pr_record import (
    OPEN_PR_RECORD_FILENAME,
    OPEN_PR_RECORD_MAX_AGE_SECONDS,
    HandedPr,
    open_pr_heads,
    read_open_pr_record,
    record_open_prs,
)
from claude_code_hooks_daemon.utils.github_issue_validity import GhError

NOW = 10_000.0
SHA = "a" * 40


def _gh(rows: object) -> Callable[[Sequence[str]], str]:
    def run(args: Sequence[str]) -> str:
        assert args[:2] == ["pr", "list"]
        return json.dumps(rows)

    return run


class TestOpenPrHeads:
    def test_maps_each_head_to_its_number_and_base(self, tmp_path: Path) -> None:
        rows = [
            {
                "number": 7,
                "headRefName": "feat",
                "baseRefName": "main",
                "headRefOid": SHA,
                "isCrossRepository": False,
            }
        ]
        assert open_pr_heads(tmp_path, _gh(rows)) == {"feat": HandedPr(7, "main", SHA)}

    def test_a_fork_head_is_not_a_branch_of_this_repository(self, tmp_path: Path) -> None:
        rows = [
            {
                "number": 7,
                "headRefName": "feat",
                "baseRefName": "main",
                "headRefOid": SHA,
                "isCrossRepository": True,
            }
        ]
        assert open_pr_heads(tmp_path, _gh(rows)) == {}

    def test_a_malformed_row_is_skipped(self, tmp_path: Path) -> None:
        rows = [
            {"number": "x", "headRefName": "a", "baseRefName": "main", "headRefOid": SHA},
            "junk",
        ]
        assert open_pr_heads(tmp_path, _gh(rows)) == {}

    def test_a_row_without_a_head_commit_is_skipped(self, tmp_path: Path) -> None:
        rows = [{"number": 7, "headRefName": "feat", "baseRefName": "main"}]
        assert open_pr_heads(tmp_path, _gh(rows)) == {}

    def test_the_record_step_reuses_the_read_a_removal_caller_just_made(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon.core import branch_open_pr_record as module
        from claude_code_hooks_daemon.core.branch_handover import open_pr_branches

        calls: list[Sequence[str]] = []
        row = {"number": 7, "headRefName": "feat", "baseRefName": "main", "headRefOid": SHA}

        def fake_runner(*, timeout: float = 0.0, cwd: Path | None = None) -> Callable[..., str]:
            def run(args: Sequence[str]) -> str:
                calls.append(args)
                return json.dumps([row])

            return run

        monkeypatch.setattr(module, "make_gh_runner", fake_runner)
        module.clear_open_pr_rows_cache()
        assert open_pr_branches(tmp_path) == {"feat", "main"}
        module.record_open_prs_for(tmp_path, tmp_path)
        assert len(calls) == 1
        module.clear_open_pr_rows_cache()

    def test_a_removal_caller_always_reads_afresh(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon.core import branch_open_pr_record as module
        from claude_code_hooks_daemon.core.branch_handover import open_pr_branches

        answers = [[], [{"headRefName": "new", "baseRefName": "main"}]]
        calls: list[Sequence[str]] = []

        def fake_runner(*, timeout: float = 0.0, cwd: Path | None = None) -> Callable[..., str]:
            def run(args: Sequence[str]) -> str:
                calls.append(args)
                return json.dumps(answers[len(calls) - 1])

            return run

        monkeypatch.setattr(module, "make_gh_runner", fake_runner)
        module.clear_open_pr_rows_cache()
        assert open_pr_branches(tmp_path) == frozenset()
        module.record_open_prs_for(tmp_path, tmp_path)
        assert open_pr_branches(tmp_path) == {"new", "main"}
        assert len(calls) == 2
        module.clear_open_pr_rows_cache()

    def test_the_record_is_stamped_with_the_time_of_the_read(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from types import SimpleNamespace

        from claude_code_hooks_daemon.core import branch_open_pr_record as module

        wall = [5000.0]
        monkeypatch.setattr(
            module, "time", SimpleNamespace(time=lambda: wall[0], monotonic=lambda: wall[0])
        )
        row = {"number": 7, "headRefName": "feat", "baseRefName": "main", "headRefOid": SHA}
        monkeypatch.setattr(module, "make_gh_runner", lambda **_kw: lambda _args: json.dumps([row]))
        module.clear_open_pr_rows_cache()
        module.open_pr_rows(tmp_path)  # a removal caller's read, at 5000
        wall[0] = 5030.0
        module.record_open_prs_for(tmp_path, tmp_path)  # reuses it, 30 seconds later
        document = json.loads((tmp_path / OPEN_PR_RECORD_FILENAME).read_text(encoding="utf-8"))
        assert document["recorded_at"] == 5000.0
        module.clear_open_pr_rows_cache()

    def test_an_unreadable_answer_raises(self, tmp_path: Path) -> None:
        with pytest.raises(GhError):
            open_pr_heads(tmp_path, lambda args: "not json")

    def test_a_list_that_may_be_incomplete_raises(self, tmp_path: Path) -> None:
        rows = [{"number": n, "headRefName": f"b{n}", "baseRefName": "main"} for n in range(1000)]
        with pytest.raises(GhError):
            open_pr_heads(tmp_path, _gh(rows))


class TestRecordRoundTrip:
    def test_a_fresh_record_reads_back(self, tmp_path: Path) -> None:
        record_open_prs(tmp_path, {"feat": HandedPr(7, "main", SHA)}, now=NOW)
        found = read_open_pr_record(tmp_path / OPEN_PR_RECORD_FILENAME, now=NOW + 5)
        assert found == {"feat": HandedPr(7, "main", SHA)}

    def test_a_missing_record_reads_as_nothing(self, tmp_path: Path) -> None:
        assert read_open_pr_record(tmp_path / OPEN_PR_RECORD_FILENAME, now=NOW) == {}

    def test_a_stale_record_reads_as_nothing(self, tmp_path: Path) -> None:
        record_open_prs(tmp_path, {"feat": HandedPr(7, "main", SHA)}, now=NOW)
        late = NOW + OPEN_PR_RECORD_MAX_AGE_SECONDS + 1
        assert read_open_pr_record(tmp_path / OPEN_PR_RECORD_FILENAME, now=late) == {}

    def test_a_record_dated_in_the_future_reads_as_nothing(self, tmp_path: Path) -> None:
        record_open_prs(tmp_path, {"feat": HandedPr(7, "main", SHA)}, now=NOW)
        assert read_open_pr_record(tmp_path / OPEN_PR_RECORD_FILENAME, now=NOW - 60) == {}

    @pytest.mark.parametrize(
        "text",
        ["not json", "[]", '{"recorded_at": "x", "prs": {}}', '{"recorded_at": 10000.0}'],
    )
    def test_an_unreadable_record_reads_as_nothing(self, tmp_path: Path, text: str) -> None:
        path = tmp_path / OPEN_PR_RECORD_FILENAME
        path.write_text(text, encoding="utf-8")
        assert read_open_pr_record(path, now=NOW) == {}

    def test_a_malformed_entry_is_dropped_and_the_rest_kept(self, tmp_path: Path) -> None:
        path = tmp_path / OPEN_PR_RECORD_FILENAME
        doc = {
            "recorded_at": NOW,
            "prs": {"ok": {"number": 3, "base": "main", "head": SHA}, "bad": {"number": "x"}},
        }
        path.write_text(json.dumps(doc), encoding="utf-8")
        assert read_open_pr_record(path, now=NOW) == {"ok": HandedPr(3, "main", SHA)}


class TestRunnerWritesTheRecord:
    def _runner(self, record: Callable[[Path], None]) -> HygieneRunner:
        return HygieneRunner(
            sweep=lambda repo, config: HandoverRemoval(),
            record=record,
            start=lambda job: job(),
            clock=lambda: 0.0,
            interval=600.0,
        )

    def test_the_run_calls_the_record_step_with_the_repo(self, tmp_path: Path) -> None:
        seen: list[Path] = []
        self._runner(seen.append).kick(tmp_path, BranchesConfig())
        assert seen == [tmp_path]

    def test_a_failing_record_step_does_not_stop_the_run(self, tmp_path: Path) -> None:
        def boom(repo: Path) -> None:
            raise GhError("no gh")

        runner = self._runner(boom)
        runner.kick(tmp_path, BranchesConfig())
        assert runner.take_report(tmp_path) is None

    def test_an_unreadable_listing_writes_no_record(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon.core import branch_open_pr_record as module

        def failing(repo: Path, run_gh: object = None, *, reuse: bool = False) -> object:
            raise GhError("down")

        monkeypatch.setattr(module, "open_pr_rows", failing)
        module.record_open_prs_for(tmp_path, tmp_path)
        assert not (tmp_path / OPEN_PR_RECORD_FILENAME).exists()
