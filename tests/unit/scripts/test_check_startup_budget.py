"""Plan 00495 Task 3.1: the start-up budget check's decision logic and its wiring.

``scripts/release/check_startup_budget.py`` measures the CPU a daemon start spends
before its socket is bound and fails when the median is over the budget recorded in
``CLAUDE/Performance/startup-budget.json``. These tests pin the decision logic with
injected samples (no daemon is started) and pin that the budget, the performance
README and the release procedure agree.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "release" / "check_startup_budget.py"
BUDGET_FILE = REPO_ROOT / "CLAUDE" / "Performance" / "startup-budget.json"
README = REPO_ROOT / "CLAUDE" / "Performance" / "README.md"
RELEASING = REPO_ROOT / "CLAUDE" / "development" / "RELEASING.md"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_startup_budget", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def mod() -> ModuleType:
    return _load()


def _write_budget(path: Path, **overrides: object) -> Path:
    data: dict[str, object] = {
        "cpu_seconds": 1.5,
        "samples": 3,
        "attempts": 2,
        "baseline_margin_seconds": 0.05,
        "absolute_blocking": False,
        "max_load_per_core": 0.5,
    }
    data.update(overrides)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _budget(mod: ModuleType, tmp_path: Path, **overrides: object) -> Any:
    return mod.load_budget(_write_budget(tmp_path / "b.json", **overrides))


class TestLoadBudget:
    def test_reads_every_field(self, mod: ModuleType, tmp_path: Path) -> None:
        budget = _budget(mod, tmp_path)
        assert (budget.cpu_seconds, budget.samples, budget.attempts) == (1.5, 3, 2)
        assert budget.baseline_margin_seconds == 0.05
        assert budget.absolute_blocking is False
        assert budget.max_load_per_core == 0.5

    @pytest.mark.parametrize(
        "overrides",
        [
            {"cpu_seconds": 0},
            {"cpu_seconds": -1.0},
            {"samples": 0},
            {"attempts": 0},
            {"max_load_per_core": 0},
        ],
    )
    def test_a_non_positive_value_is_refused(
        self, mod: ModuleType, tmp_path: Path, overrides: dict[str, object]
    ) -> None:
        with pytest.raises(ValueError, match="must be positive"):
            _budget(mod, tmp_path, **overrides)

    def test_a_negative_margin_is_refused(self, mod: ModuleType, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="baseline_margin_seconds"):
            _budget(mod, tmp_path, baseline_margin_seconds=-0.1)

    def test_a_non_boolean_absolute_blocking_is_refused(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        with pytest.raises(ValueError, match="absolute_blocking"):
            _budget(mod, tmp_path, absolute_blocking="no")

    @pytest.mark.parametrize(
        "field", ["samples", "baseline_margin_seconds", "absolute_blocking", "max_load_per_core"]
    )
    def test_a_missing_field_is_refused(self, mod: ModuleType, tmp_path: Path, field: str) -> None:
        path = _write_budget(tmp_path / "b.json")
        data = json.loads(path.read_text(encoding="utf-8"))
        del data[field]
        path.write_text(json.dumps(data), encoding="utf-8")
        with pytest.raises(ValueError, match=field):
            mod.load_budget(path)

    def test_a_missing_file_is_refused(self, mod: ModuleType, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            mod.load_budget(tmp_path / "absent.json")


class TestEvaluate:
    """The candidate's median against the baseline's median, plus the absolute budget."""

    def test_a_candidate_equal_to_the_baseline_passes(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        verdict = mod.evaluate([2.2, 2.2, 2.2], [2.2, 2.2, 2.2], _budget(mod, tmp_path))
        assert verdict.passed is True

    def test_a_candidate_within_the_margin_passes(self, mod: ModuleType, tmp_path: Path) -> None:
        verdict = mod.evaluate([2.0, 2.0, 2.0], [2.04, 2.04, 2.04], _budget(mod, tmp_path))
        assert verdict.passed is True

    def test_a_candidate_slower_than_the_margin_fails(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        verdict = mod.evaluate([2.0, 2.0, 2.0], [2.1, 2.1, 2.1], _budget(mod, tmp_path))
        assert verdict.passed is False
        assert verdict.baseline_median == pytest.approx(2.0)
        assert verdict.candidate_median == pytest.approx(2.1)

    def test_a_faster_candidate_passes(self, mod: ModuleType, tmp_path: Path) -> None:
        verdict = mod.evaluate([2.2, 2.2, 2.2], [1.0, 1.0, 1.0], _budget(mod, tmp_path))
        assert verdict.passed is True

    def test_one_slow_outlier_does_not_fail_the_median(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        verdict = mod.evaluate([2.0, 2.0, 2.0], [2.0, 9.0, 2.0], _budget(mod, tmp_path))
        assert verdict.passed is True

    def test_over_the_absolute_budget_does_not_fail_while_advisory(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        verdict = mod.evaluate([2.2, 2.2, 2.2], [2.2, 2.2, 2.2], _budget(mod, tmp_path))
        assert verdict.passed is True
        assert verdict.over_absolute is True

    def test_over_the_absolute_budget_fails_when_blocking(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        budget = _budget(mod, tmp_path, absolute_blocking=True)
        verdict = mod.evaluate([2.2, 2.2, 2.2], [2.2, 2.2, 2.2], budget)
        assert verdict.passed is False
        assert verdict.over_absolute is True

    def test_within_the_absolute_budget_is_not_over(self, mod: ModuleType, tmp_path: Path) -> None:
        verdict = mod.evaluate([1.0, 1.0, 1.0], [1.5, 1.5, 1.5], _budget(mod, tmp_path))
        assert verdict.over_absolute is False

    def test_no_samples_is_an_error_not_a_pass(self, mod: ModuleType, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="no samples"):
            mod.evaluate([], [1.0], _budget(mod, tmp_path))
        with pytest.raises(ValueError, match="no samples"):
            mod.evaluate([1.0], [], _budget(mod, tmp_path))


class TestCheck:
    """``check`` interleaves the two sides and retries a failing round."""

    def test_the_sides_are_measured_interleaved(self, mod: ModuleType, tmp_path: Path) -> None:
        order: list[str] = []

        def baseline() -> float:
            order.append("B")
            return 1.0

        def candidate() -> float:
            order.append("C")
            return 1.0

        verdict = mod.check(_budget(mod, tmp_path), baseline, candidate)
        assert verdict.passed is True
        assert order == ["B", "C", "B", "C", "B", "C"]

    def test_a_noisy_first_round_passes_on_the_retry(self, mod: ModuleType, tmp_path: Path) -> None:
        candidate_readings = iter([3.0, 3.0, 3.0, 1.0, 1.0, 1.0])
        verdict = mod.check(_budget(mod, tmp_path), lambda: 1.0, lambda: next(candidate_readings))
        assert verdict.passed is True

    def test_a_planted_slowdown_fails_every_round(self, mod: ModuleType, tmp_path: Path) -> None:
        calls: list[int] = []

        def candidate() -> float:
            calls.append(1)
            return 3.0

        verdict = mod.check(_budget(mod, tmp_path), lambda: 1.0, candidate)
        assert verdict.passed is False
        assert len(calls) == 6  # `attempts` rounds of `samples`

    def test_a_measurement_failure_propagates(self, mod: ModuleType, tmp_path: Path) -> None:
        def baseline() -> float:
            raise mod.MeasurementError("probe exited 1")

        with pytest.raises(mod.MeasurementError, match="probe exited 1"):
            mod.check(_budget(mod, tmp_path), baseline, lambda: 1.0)


class TestLoadPerCore:
    def test_is_the_one_minute_load_over_the_cores(self, mod: ModuleType) -> None:
        assert mod.load_per_core(lambda: (4.0, 9.0, 9.0), lambda: 8) == pytest.approx(0.5)

    def test_an_unknown_core_count_is_an_error(self, mod: ModuleType) -> None:
        with pytest.raises(mod.MeasurementError, match="CPU count"):
            mod.load_per_core(lambda: (1.0, 1.0, 1.0), lambda: None)


class TestGate:
    """``gate`` is the whole decision with the measuring injected (the load check is main's)."""

    def _run(
        self, mod: ModuleType, tmp_path: Path, *, candidate: float, **overrides: object
    ) -> tuple[int, str]:
        return mod.gate(
            _budget(mod, tmp_path, **overrides),
            measure_baseline=lambda: 2.2,
            measure_candidate=lambda: candidate,
            baseline_label="v3.80.5",
        )

    def test_a_candidate_as_slow_as_the_baseline_passes_and_warns_about_867(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        code, text = self._run(mod, tmp_path, load=0.1, candidate=2.2)
        assert code == mod.EXIT_PASS
        assert "PASS" in text
        assert "v3.80.5" in text
        assert "WARNING" in text and "#867" in text
        assert "becomes blocking again when #867 lands" in text

    def test_a_slower_candidate_fails_naming_both_medians(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        code, text = self._run(mod, tmp_path, load=0.1, candidate=2.6)
        assert code == mod.EXIT_FAIL
        assert "FAIL" in text
        assert "2.60" in text and "2.20" in text

    def test_an_absolute_over_budget_fails_when_blocking(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        code, text = self._run(mod, tmp_path, load=0.1, candidate=2.2, absolute_blocking=True)
        assert code == mod.EXIT_FAIL
        assert "absolute" in text

    def test_a_candidate_within_the_absolute_budget_has_no_warning(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        code, text = self._run(mod, tmp_path, load=0.1, candidate=1.0)
        assert code == mod.EXIT_PASS
        assert "WARNING" not in text

    def test_a_measurement_failure_has_its_own_exit_code(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        def broken() -> float:
            raise mod.MeasurementError("probe exited 1")

        code, text = mod.gate(
            _budget(mod, tmp_path),
            measure_baseline=broken,
            measure_candidate=lambda: 1.0,
            baseline_label="v3.80.5",
        )
        assert code == mod.EXIT_MEASUREMENT_FAILED
        assert "MEASUREMENT FAILED" in text


class TestMainRefusals:
    """``main`` exits 2 or 3 before measuring anything when it cannot or should not."""

    def test_a_missing_budget_file_exits_2_with_a_message(
        self, mod: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert mod.main(["--budget-file", str(tmp_path / "absent.json")]) == 2
        assert "MEASUREMENT FAILED" in capsys.readouterr().err

    def test_a_malformed_budget_file_exits_2(
        self, mod: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = tmp_path / "b.json"
        path.write_text("{not json", encoding="utf-8")
        assert mod.main(["--budget-file", str(path)]) == 2
        assert "MEASUREMENT FAILED" in capsys.readouterr().err

    def test_a_non_number_budget_value_exits_2(
        self, mod: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = _write_budget(tmp_path / "b.json", cpu_seconds="two")
        assert mod.main(["--budget-file", str(path)]) == 2
        assert "MEASUREMENT FAILED" in capsys.readouterr().err

    def test_a_loaded_host_exits_3_and_measures_nothing(
        self,
        mod: ModuleType,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        def explode(*args: object, **kwargs: object) -> None:
            raise AssertionError("provisioned or measured on a loaded host")

        monkeypatch.setattr(mod, "load_per_core", lambda: 0.9)
        monkeypatch.setattr(mod, "baseline_checkout", explode)
        monkeypatch.setattr(mod, "measure_start_cpu", explode)
        path = _write_budget(tmp_path / "b.json")
        assert mod.main(["--budget-file", str(path)]) == mod.EXIT_TOO_LOADED
        captured = capsys.readouterr()
        assert "too loaded" in captured.err and "0.90" in captured.err
        assert "PASS" not in captured.out + captured.err
        assert "FAIL" not in captured.out + captured.err

    def test_the_load_limit_can_be_overridden(
        self,
        mod: ModuleType,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.setattr(mod, "load_per_core", lambda: 0.9)
        path = _write_budget(tmp_path / "b.json")
        code = mod.main(
            [
                "--budget-file",
                str(path),
                "--max-load-per-core",
                "1.0",
                "--baseline-source",
                str(tmp_path / "no-such-source"),
            ]
        )
        assert code != mod.EXIT_TOO_LOADED
        assert "too loaded" not in capsys.readouterr().err


class TestMainBaselineCleanup:
    """A baseline checkout that cannot be removed is a measurement failure (exit 2).

    The removal runs when the checkout's context exits, after the measurement
    itself, so a failure there must still reach ``main``'s own exit code and never
    escape as a traceback, whose exit code 1 is the documented "slower" verdict.
    """

    def _stub_run(
        self,
        mod: ModuleType,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        *,
        gate_raises: bool,
    ) -> list[str]:
        import contextlib

        @contextlib.contextmanager
        def leaky_checkout(label: str) -> Any:
            source = tmp_path / "baseline-src"
            source.mkdir(exist_ok=True)
            yield source
            raise mod.MeasurementError("could not remove the baseline worktree /x: refused")

        def fake_gate(*args: object, **kwargs: object) -> tuple[int, str]:
            if gate_raises:
                raise mod.MeasurementError("the probe died")
            return 0, "startup-budget: PASS"

        monkeypatch.setattr(mod, "load_per_core", lambda: 0.1)
        monkeypatch.setattr(mod, "resolve_baseline_ref", lambda repo, ref: "v0.0.1")
        monkeypatch.setattr(mod, "baseline_checkout", leaky_checkout)
        monkeypatch.setattr(mod, "make_project", lambda path, config: path)
        monkeypatch.setattr(mod, "_measure", lambda python, project, source: lambda: 0.1)
        monkeypatch.setattr(mod, "gate", fake_gate)
        return ["--budget-file", str(_write_budget(tmp_path / "b.json"))]

    def test_a_removal_failure_after_a_pass_exits_2(
        self,
        mod: ModuleType,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        argv = self._stub_run(mod, tmp_path, monkeypatch, gate_raises=False)
        assert mod.main(argv) == mod.EXIT_MEASUREMENT_FAILED
        captured = capsys.readouterr()
        assert "MEASUREMENT FAILED" in captured.err
        assert "could not remove the baseline worktree" in captured.err

    def test_a_removal_failure_after_a_failed_measurement_exits_2(
        self,
        mod: ModuleType,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        argv = self._stub_run(mod, tmp_path, monkeypatch, gate_raises=True)
        assert mod.main(argv) == mod.EXIT_MEASUREMENT_FAILED
        assert "MEASUREMENT FAILED" in capsys.readouterr().err


def _git(repo: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
    }
    result = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True, env=env
    )
    return result.stdout.strip()


def _commit(repo: Path, version: str, *, tag: str | None = None) -> str:
    """Commit a pyproject version and a package marker; optionally tag the commit."""
    (repo / "pyproject.toml").write_text(f'[project]\nversion = "{version}"\n', encoding="utf-8")
    package = repo / "src" / "claude_code_hooks_daemon"
    package.mkdir(parents=True, exist_ok=True)
    (package / "__init__.py").write_text(f'MARKER = "{version}"\n', encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--allow-empty", "-m", f"v{version}")
    if tag:
        _git(repo, "tag", tag)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    return path


class TestBaselineSelection:
    """The baseline is the latest release merged into HEAD, never the candidate itself."""

    def test_picks_the_latest_merged_release(self, mod: ModuleType, repo: Path) -> None:
        _commit(repo, "1.0.0", tag="v1.0.0")
        _commit(repo, "1.1.0", tag="v1.1.0")
        _commit(repo, "1.2.0")
        assert mod.select_baseline_tag(repo) == "v1.1.0"

    def test_the_candidates_own_tag_at_head_is_not_the_baseline(
        self, mod: ModuleType, repo: Path
    ) -> None:
        _commit(repo, "1.0.0", tag="v1.0.0")
        _commit(repo, "1.1.0", tag="v1.1.0")
        assert mod.select_baseline_tag(repo) == "v1.0.0"

    def test_a_tag_of_the_pyproject_version_is_not_the_baseline(
        self, mod: ModuleType, repo: Path
    ) -> None:
        _commit(repo, "1.0.0", tag="v1.0.0")
        _commit(repo, "1.1.0", tag="v1.1.0")
        _commit(repo, "1.1.0")  # the candidate keeps the version; the old tag is stale
        assert mod.select_baseline_tag(repo) == "v1.0.0"

    def test_a_release_on_another_line_is_not_the_baseline(
        self, mod: ModuleType, repo: Path
    ) -> None:
        _commit(repo, "1.0.0", tag="v1.0.0")
        _git(repo, "switch", "-q", "-c", "next")
        _commit(repo, "2.0.0", tag="v2.0.0")
        _git(repo, "switch", "-q", "main")
        _commit(repo, "1.0.1")  # the hotfix line
        assert mod.select_baseline_tag(repo) == "v1.0.0"

    def test_no_merged_release_is_an_error(self, mod: ModuleType, repo: Path) -> None:
        _commit(repo, "1.0.0")
        with pytest.raises(mod.MeasurementError, match="no release tag"):
            mod.select_baseline_tag(repo)

    def test_an_explicit_ref_that_is_head_is_refused(self, mod: ModuleType, repo: Path) -> None:
        _commit(repo, "1.0.0", tag="v1.0.0")
        with pytest.raises(mod.MeasurementError, match="is the candidate"):
            mod.resolve_baseline_ref(repo, "v1.0.0")

    def test_an_explicit_ref_that_is_older_is_used(self, mod: ModuleType, repo: Path) -> None:
        _commit(repo, "1.0.0", tag="v1.0.0")
        _commit(repo, "1.1.0")
        assert mod.resolve_baseline_ref(repo, "v1.0.0") == "v1.0.0"

    def test_the_default_is_selected_when_no_ref_is_given(
        self, mod: ModuleType, repo: Path
    ) -> None:
        _commit(repo, "1.0.0", tag="v1.0.0")
        _commit(repo, "1.1.0")
        assert mod.resolve_baseline_ref(repo, None) == "v1.0.0"


class TestBaselineCheckout:
    """The baseline source is a detached worktree of the tag, removed afterwards."""

    def _worktrees(self, repo: Path) -> list[str]:
        return [
            line
            for line in _git(repo, "worktree", "list").splitlines()
            if "startup-baseline" in line
        ]

    def test_the_checkout_holds_the_tags_source(
        self, mod: ModuleType, repo: Path, tmp_path: Path
    ) -> None:
        _commit(repo, "1.0.0", tag="v1.0.0")
        _commit(repo, "1.1.0")
        scratch = tmp_path / "scratch"
        with mod.baseline_checkout("v1.0.0", repo=repo, scratch_root=scratch) as checkout:
            assert self._worktrees(repo)
            code = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    "-c",
                    "import sys; sys.path.insert(0, sys.argv[1]);"
                    "import claude_code_hooks_daemon as p; print(p.__file__, p.MARKER)",
                    str(checkout / "src"),
                ],
                capture_output=True,
                text=True,
                check=True,
            ).stdout.split()
            assert Path(code[0]).resolve().is_relative_to(checkout.resolve())
            assert code[1] == "1.0.0"

    def test_the_worktree_and_directory_are_removed_afterwards(
        self, mod: ModuleType, repo: Path, tmp_path: Path
    ) -> None:
        _commit(repo, "1.0.0", tag="v1.0.0")
        scratch = tmp_path / "scratch"
        with mod.baseline_checkout("v1.0.0", repo=repo, scratch_root=scratch):
            pass
        assert self._worktrees(repo) == []
        assert list(scratch.iterdir()) == []

    def test_a_failing_worktree_add_leaves_nothing_behind(
        self, mod: ModuleType, repo: Path, tmp_path: Path
    ) -> None:
        _commit(repo, "1.0.0", tag="v1.0.0")
        scratch = tmp_path / "scratch"
        with (
            pytest.raises(mod.MeasurementError, match="worktree add"),
            mod.baseline_checkout("v9.9.9", repo=repo, scratch_root=scratch),
        ):
            raise AssertionError("not reached")
        assert list(scratch.iterdir()) == []
        assert self._worktrees(repo) == []

    def _fail_remove(self, mod: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
        real_git = mod._git

        def fail_remove(*args: str, repo: Path = mod.REPO_ROOT) -> str:
            if args[:2] == ("worktree", "remove"):
                raise mod.MeasurementError("remove refused")
            return str(real_git(*args, repo=repo))

        monkeypatch.setattr(mod, "_git", fail_remove)

    def test_a_removal_failure_is_a_note_on_the_original_error(
        self,
        mod: ModuleType,
        repo: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _commit(repo, "1.0.0", tag="v1.0.0")
        self._fail_remove(mod, monkeypatch)
        with (
            pytest.raises(ValueError, match="the body failed") as caught,
            mod.baseline_checkout("v1.0.0", repo=repo, scratch_root=tmp_path / "scratch"),
        ):
            raise ValueError("the body failed")
        notes = "\n".join(getattr(caught.value, "__notes__", []))
        assert "remove refused" in notes
        assert "startup-baseline" in notes

    def test_a_removal_failure_after_a_clean_body_raises_naming_the_leftover(
        self,
        mod: ModuleType,
        repo: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _commit(repo, "1.0.0", tag="v1.0.0")
        self._fail_remove(mod, monkeypatch)
        with (
            pytest.raises(mod.MeasurementError, match="remove refused") as caught,
            mod.baseline_checkout("v1.0.0", repo=repo, scratch_root=tmp_path / "scratch"),
        ):
            pass
        assert "startup-baseline" in str(caught.value)


_VERSION = "3.13.18 (main) [GCC]"


def _told(probe_import: int) -> str:
    return (
        "import time: self [us] | cumulative | imported package\n"
        "import time:       250 |        250 |   json\n"
        f"import time: {probe_import:9} |      90000 | claude_code_hooks_daemon.daemon.cli\n"
    )


class TestDiagnosis:
    """What is printed below a failed verdict; it never changes the verdict."""

    @staticmethod
    def _main(
        mod: ModuleType,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        *,
        candidate: float = 3.0,
        load: float = 0.1,
        breaks: bool = False,
    ) -> int:
        source = tmp_path / "source"
        (source / ".claude").mkdir(parents=True, exist_ok=True)
        (source / mod.EXAMPLE_CONFIG_RELATIVE).write_text("version: '1.0'\n", encoding="utf-8")
        starts: list[Path] = []

        def measured(python: str, project: Path, side: Path) -> float:
            starts.append(side)
            if breaks and len(starts) > 2:  # behind the two that only warm the cache
                raise mod.MeasurementError("probe exited 1")
            return 1.0 if side == source else candidate

        monkeypatch.setattr(mod, "load_per_core", lambda: load)
        monkeypatch.setattr(mod, "measure_start_cpu", measured)
        budget = _write_budget(tmp_path / "b.json")
        return int(mod.main(["--budget-file", str(budget), "--baseline-source", str(source)]))

    def _failed_without_it(
        self,
        mod: ModuleType,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> str:
        """What a failed check prints when the diagnosis does nothing."""
        with monkeypatch.context() as patched:
            patched.setattr(mod, "diagnosis", lambda *args: "")
            assert self._main(mod, patched, tmp_path) == mod.EXIT_FAIL
        out = capsys.readouterr().out
        assert out.startswith("startup-budget: FAIL")
        return out.rstrip("\n")

    def test_it_names_phases_collections_and_imports_of_each_side(
        self, mod: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        old, new = tmp_path / "old", tmp_path / "new"

        def probe(
            python: str, project: Path, source: Path, probe: str = "", options: tuple[str, ...] = ()
        ) -> tuple[str, str]:
            if options:
                return "1.0", _told(5000 if source == old else 65000)
            if probe != mod._DIAGNOSIS_PROBE:
                assert probe.startswith(mod._PROBE)
                return "0.9", f"a warning\n[121, 11, {1 if source == old else 2}]\n"
            full = [] if source == old else [[3, 2, 0.06]]
            ends = [0.02, 0.52, 0.55, 0.85 if source == old else 0.91]
            reading = {"python": _VERSION, "ends": ends, "collections": [[1, 0, 0.001], *full]}
            return json.dumps(reading), ""

        monkeypatch.setattr(mod, "_run_probe", probe)
        text = mod.diagnosis(
            "python", mod.Side("baseline v1", old, old), mod.Side("candidate", new, new), 3
        )

        lines = text.splitlines()
        assert all(line.startswith("startup-budget: diagnosis: ") for line in lines)
        assert _VERSION in lines[0]
        phases = "interpreter 0.020, import 0.500, config 0.030, controller"
        assert f"baseline v1: CPU by phase: {phases} 0.300, total 0.850 s" in text
        assert f"candidate: CPU by phase: {phases} 0.360, total 0.910 s" in text
        assert "generations 0/1/2: 0.900 s with 121/11/1; 0.900 s with 121/11/1;" in text
        assert "generations 0/1/2: 0.900 s with 121/11/2; 0.900 s with 121/11/2;" in text
        assert (
            "candidate: collections of generation 2: import 0, config 0, controller 1; "
            "their CPU: import 0.000, config 0.000, controller 0.060 s"
        ) in text
        assert "baseline v1: collections of generation 2: import 0, config 0, controller 0" in text
        assert (
            "candidate: imports that cost more than before: "
            "claude_code_hooks_daemon.daemon.cli 60.0 ms"
        ) in text

    def test_a_failed_check_prints_it_below_the_same_verdict(
        self,
        mod: ModuleType,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        verdict = self._failed_without_it(mod, monkeypatch, tmp_path, capsys)
        monkeypatch.setattr(mod, "_diagnose", lambda *args: ["where the time went"])

        assert self._main(mod, monkeypatch, tmp_path) == mod.EXIT_FAIL
        told = "startup-budget: diagnosis: where the time went"
        assert capsys.readouterr().out == f"{verdict}\n{told}\n"

    @pytest.mark.parametrize(
        "error", [subprocess.TimeoutExpired("python", 1), OSError("no python"), KeyError("ends")]
    )
    def test_its_own_failure_is_told_below_the_same_verdict(
        self,
        mod: ModuleType,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        error: Exception,
    ) -> None:
        def broken(*args: object) -> list[str]:
            raise error

        verdict = self._failed_without_it(mod, monkeypatch, tmp_path, capsys)
        monkeypatch.setattr(mod, "_diagnose", broken)

        assert self._main(mod, monkeypatch, tmp_path) == mod.EXIT_FAIL
        told = f"FAILED, the verdict above stands: {type(error).__name__}: {error}"
        assert capsys.readouterr().out == f"{verdict}\nstartup-budget: diagnosis: {told}\n"

    @pytest.fixture()
    def never(self, mod: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
        def explode(*args: object) -> str:
            raise AssertionError("diagnosed a check that did not fail")

        monkeypatch.setattr(mod, "diagnosis", explode)

    @pytest.mark.usefixtures("never")
    def test_a_passed_check_prints_the_verdict_alone(
        self,
        mod: ModuleType,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        assert self._main(mod, monkeypatch, tmp_path, candidate=1.0) == mod.EXIT_PASS
        _, verdict = mod.gate(
            _budget(mod, tmp_path),
            measure_baseline=lambda: 1.0,
            measure_candidate=lambda: 1.0,
            baseline_label=str(tmp_path / "source"),
        )
        assert capsys.readouterr().out == f"{verdict}\n"

    @pytest.mark.usefixtures("never")
    def test_a_check_that_could_not_measure_does_not_run_it(
        self,
        mod: ModuleType,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        code = self._main(mod, monkeypatch, tmp_path, breaks=True)
        assert code == mod.EXIT_MEASUREMENT_FAILED
        told = "startup-budget: MEASUREMENT FAILED: probe exited 1\n"
        assert capsys.readouterr().err == told

    @pytest.mark.usefixtures("never")
    def test_a_check_on_a_loaded_host_does_not_run_it(
        self,
        mod: ModuleType,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        assert self._main(mod, monkeypatch, tmp_path, load=0.9) == mod.EXIT_TOO_LOADED
        assert capsys.readouterr().out == ""

    def test_a_reading_that_cannot_be_read_is_told(
        self, mod: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setattr(mod, "_run_probe", lambda *args, **options: ("no json", ""))
        side = mod.Side("candidate", tmp_path, tmp_path)
        assert "diagnosis: FAILED" in mod.diagnosis("python", side, side, 1)


class _Completed:
    def __init__(self, stdout: str, returncode: int = 0) -> None:
        self.stdout = stdout
        self.stderr = ""
        self.returncode = returncode


class TestProbeSource:
    """The probe must have imported the package from the side's own source."""

    def _measure(
        self, mod: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, printed: str
    ) -> float:
        monkeypatch.setattr(mod.subprocess, "run", lambda *a, **k: _Completed(printed))
        source = tmp_path / "source"
        (source / "src" / "claude_code_hooks_daemon").mkdir(parents=True)
        return float(mod.measure_start_cpu("python", tmp_path, source))

    def test_an_import_from_the_expected_source_is_read(
        self, mod: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        init = tmp_path / "source" / "src" / "claude_code_hooks_daemon" / "__init__.py"
        assert self._measure(mod, monkeypatch, tmp_path, f"{init}\n1.5\n") == 1.5

    def test_an_import_from_elsewhere_is_a_measurement_error(
        self, mod: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        elsewhere = "/workspace/src/claude_code_hooks_daemon/__init__.py"
        with pytest.raises(mod.MeasurementError, match="not from"):
            self._measure(mod, monkeypatch, tmp_path, f"{elsewhere}\n1.5\n")

    def test_a_missing_source_line_is_a_measurement_error(
        self, mod: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        with pytest.raises(mod.MeasurementError):
            self._measure(mod, monkeypatch, tmp_path, "1.5\n")


class TestLatestReleaseTag:
    def test_picks_the_highest_version_not_the_newest_string(self, mod: ModuleType) -> None:
        tags = ["v3.80.5", "v3.9.0", "v3.80.10", "not-a-release", "v3.80.4"]
        assert mod.latest_release_tag(tags) == "v3.80.10"

    def test_no_release_tag_is_an_error(self, mod: ModuleType) -> None:
        with pytest.raises(mod.MeasurementError, match="no release tag"):
            mod.latest_release_tag(["nightly"])


class TestTheShippedBudget:
    def test_the_budget_file_loads(self, mod: ModuleType) -> None:
        budget = mod.load_budget(BUDGET_FILE)
        assert budget.cpu_seconds > 0

    def test_the_absolute_budget_is_advisory_until_867_lands(self, mod: ModuleType) -> None:
        budget = mod.load_budget(BUDGET_FILE)
        assert budget.absolute_blocking is False
        assert budget.baseline_margin_seconds == 0.05

    def test_the_readme_records_the_budget_value(self, mod: ModuleType) -> None:
        budget = mod.load_budget(BUDGET_FILE)
        assert f"{budget.cpu_seconds:g} s CPU" in README.read_text(encoding="utf-8")


class TestTheReleaseProcedureRunsIt:
    def test_the_check_runs_before_the_tag_is_created(self) -> None:
        text = RELEASING.read_text(encoding="utf-8")
        check = text.find("scripts/release/check_startup_budget.py")
        tag = text.find("git tag -a vX.Y.Z -m")
        assert check != -1, "RELEASING.md must run check_startup_budget.py"
        assert tag != -1
        assert check < tag, "the start-up budget check must run BEFORE the tag is created"

    def test_step_8b_says_the_absolute_is_advisory_until_867(self) -> None:
        text = RELEASING.read_text(encoding="utf-8")
        assert "the 2 s absolute becomes blocking again when #867 lands," in text

    def test_it_is_a_blocking_gate_in_the_pipeline_overview(self) -> None:
        text = RELEASING.read_text(encoding="utf-8")
        assert "Start-up Budget Gate" in text
