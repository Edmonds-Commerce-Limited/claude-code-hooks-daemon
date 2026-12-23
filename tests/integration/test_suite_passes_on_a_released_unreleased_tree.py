"""No test depends on ``CLAUDE/UPGRADES/UNRELEASED/`` holding content (N326).

Release prep empties ``UNRELEASED/`` into the versioned guide, leaving only the
README scaffolding. A test whose expectation needs a staged callout, manifest
or task passes for weeks, because between releases the directory is never
empty, and fails only at release time. Two instances were found that way.

This runs every test file that mentions the holding area against a copy of the
tracked tree whose ``UNRELEASED/`` is in its just-released state (README
scaffolding only), so such a dependency fails at the commit that adds it.
Files are found by scanning the test tree, so a new reader of the holding area
is covered without anyone remembering to list it.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import pytest

from tests.load_scaling import scaled_seconds

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[2]
TESTS_DIR: Final[Path] = REPO_ROOT / "tests"
UPGRADES_DIR: Final[str] = "CLAUDE/UPGRADES"
UNRELEASED_DIR: Final[str] = f"{UPGRADES_DIR}/UNRELEASED"
#: Staged manifest kinds release prep MOVES into the flat live directory rather
#: than into the versioned guide, so the released copy must carry them there.
PROMOTED_MANIFEST_KINDS: Final[frozenset[str]] = frozenset({"config-changes", "truth-changes"})
SIMULATED_RELEASE_DATE: Final[str] = "2000-01-01"
_PLACEHOLDER_DATE: Final[re.Pattern[str]] = re.compile(r'^date:\s*"?UNRELEASED"?\s*$', re.MULTILINE)
SCAFFOLDING_NAME: Final[str] = "README.md"
FIXTURE_DIRNAME: Final[str] = "cyber-flag"
#: Idle-host budget per reader FILE in a nested run, so a run's cap grows with the
#: readers it is given instead of staying at a fixed figure the suite outgrows. Release
#: CI measured a group of about nine files at 558 to 901 s (about 100 s a file, the
#: worst at the old 900 s cap); this is twice that. It only stops a hang, so it is
#: multiplied by the host load when used (N344).
READER_FILE_SECONDS: Final[int] = 200
#: The most a nested run may take once scaled by load. test-shards' job limit is 120
#: minutes and the leg's longest measured run was 48 minutes, so a nested run stops at
#: an hour and reports its own time-out before CI kills the whole job silently.
RUN_TIMEOUT_CEILING_SECONDS: Final[float] = 60.0 * 60.0
FAILURE_TAIL_CHARS: Final[int] = 40000
#: The readers run as at most this many concurrent nested pytest runs over the
#: one copy, and never more than the host has cores.
READER_RUN_GROUPS: Final[int] = min(4, os.cpu_count() or 1)

#: Puts the copy's ``src`` first on the runner's own import path only. A
#: PYTHONPATH would leak into every upgrade the tests launch and shadow the
#: code they install; the interpreters they start resolve the package as usual.
_RUN_IN_COPY: Final[str] = (
    "import sys, pytest; sys.path.insert(0, 'src'); sys.exit(pytest.main(sys.argv[1:]))"
)

#: What RELEASING.md Step 6 leaves between the task-index markers once the
#: queued tasks have moved into the versioned guide.
EMPTY_INDEX_PLACEHOLDER: Final[str] = "_No tasks are queued for the next release._"
_TASK_INDEX_BLOCK: Final[re.Pattern[str]] = re.compile(
    r"<!-- BEGIN TASK INDEX[^\n]*-->(?P<body>.*?)<!-- END TASK INDEX -->", re.DOTALL
)
#: An index row names its task file in a leading backticked cell.
_TASK_ROW: Final[re.Pattern[str]] = re.compile(r"^\|\s*`[^`]+\.md`\s*\|", re.MULTILINE)

#: Spellings by which a test reaches the holding area.
_MENTIONS_HOLDING_AREA: Final[re.Pattern[str]] = re.compile(
    r"unreleased|PENDING_RELEASE_NOTES", re.IGNORECASE
)


def holding_area_readers(tests_dir: Path, *, exclude: Path) -> list[Path]:
    """Test files that mention the holding area, relative to ``tests_dir``'s parent."""
    readers: list[Path] = []
    for path in sorted(tests_dir.rglob("test_*.py")):
        if path == exclude or FIXTURE_DIRNAME in path.parts:
            continue
        if _MENTIONS_HOLDING_AREA.search(path.read_text(encoding="utf-8")):
            readers.append(path.relative_to(tests_dir.parent))
    return readers


def promoted_manifest(relative: str) -> str | None:
    """Where release prep moves a staged manifest, or ``None`` for any other path.

    RELEASING.md moves each ``v*.yaml`` in ``UNRELEASED/config-changes`` and
    ``UNRELEASED/truth-changes`` into the flat directory of the same name.
    """
    path = Path(relative)
    if (
        path.parent.parent.as_posix() == UNRELEASED_DIR
        and path.parent.name in PROMOTED_MANIFEST_KINDS
        and path.match("v*.yaml")
    ):
        return f"{UPGRADES_DIR}/{path.parent.name}/{path.name}"
    return None


def release_dated(text: str) -> str:
    """Set a staged manifest's placeholder ``date:`` to a date, as release prep does."""
    return _PLACEHOLDER_DATE.sub(f'date: "{SIMULATED_RELEASE_DATE}"', text)


def is_staged_content(relative: str) -> bool:
    """True for a tracked file inside ``UNRELEASED/`` that is not README scaffolding."""
    return relative.startswith(f"{UNRELEASED_DIR}/") and Path(relative).name != SCAFFOLDING_NAME


def empty_task_index(text: str) -> str:
    """Replace a populated task index with the placeholder, as RELEASING.md Step 6 does.

    An index with no task rows, or a file without the markers, is returned as is.
    """
    match = _TASK_INDEX_BLOCK.search(text)
    if match is None or not _TASK_ROW.search(match.group("body")):
        return text
    head = text[: match.start("body")]
    return f"{head}\n\n{EMPTY_INDEX_PLACEHOLDER}\n\n{text[match.end('body') :]}"


def empty_task_indexes(root: Path) -> None:
    """Empty the task index of every README scaffolding file under ``root``'s holding area."""
    for readme in (root / UNRELEASED_DIR).rglob(SCAFFOLDING_NAME):
        original = readme.read_text(encoding="utf-8")
        emptied = empty_task_index(original)
        if emptied != original:
            readme.write_text(emptied, encoding="utf-8")


def copy_released_tree(destination: Path, source: Path) -> None:
    """Clone ``source`` (keeping its tags), overlay its working tree, empty ``UNRELEASED/``.

    Staged config-changes and truth-changes manifests are moved into their flat
    live directories with a release date, as RELEASING.md does, rather than
    dropped: a release never deletes them, so a test pinning that a manifest
    documents a key must still find it in the released state.

    The clone keeps the release tags the upgrade tests install from. The overlay
    carries uncommitted work, so a test being written is run before it is
    committed. The interpreter's venv is linked in where the QA resolver scans.
    """
    _git(source, "clone", "-q", str(source), str(destination))
    listing = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=source,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    for relative in filter(None, listing.split("\0")):
        origin = source / relative
        if not origin.is_file() or origin.is_symlink():
            continue
        promoted = promoted_manifest(relative)
        if promoted is not None:
            (destination / promoted).write_text(
                release_dated(origin.read_text(encoding="utf-8")), encoding="utf-8"
            )
        if is_staged_content(relative):
            continue
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(origin, target)
    for staged in (destination / UNRELEASED_DIR).rglob("*"):
        if staged.is_file() and staged.name != SCAFFOLDING_NAME:
            staged.unlink()
    empty_task_indexes(destination)
    _git(destination, "add", "-A")
    _git(
        destination,
        "-c",
        "user.name=n326",
        "-c",
        "user.email=n326@example.invalid",
        "-c",
        "core.hooksPath=/dev/null",
        "commit",
        "-q",
        "--no-verify",
        "--allow-empty",
        "-m",
        "released tree",
    )
    venv_link = destination / "untracked" / "venv-released-copy"
    venv_link.parent.mkdir(parents=True, exist_ok=True)
    venv_link.symlink_to(Path(sys.prefix))


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


class TestTheCopyIsTheReleasedState:
    def test_staged_content_is_dropped_and_scaffolding_kept(self) -> None:
        assert is_staged_content(f"{UNRELEASED_DIR}/release-notes/001-x.md")
        assert is_staged_content(f"{UNRELEASED_DIR}/config-changes/v9.9.9.yaml")
        assert not is_staged_content(f"{UNRELEASED_DIR}/release-notes/README.md")
        assert not is_staged_content("CLAUDE/UPGRADES/v3/v3.60.0-to-v3.61.0/x.md")

    def test_staged_manifests_are_promoted_to_their_flat_directory(self) -> None:
        for kind in ("config-changes", "truth-changes"):
            assert promoted_manifest(f"{UNRELEASED_DIR}/{kind}/v9.9.9.yaml") == (
                f"{UPGRADES_DIR}/{kind}/v9.9.9.yaml"
            )
        assert promoted_manifest(f"{UNRELEASED_DIR}/config-changes/README.md") is None
        assert promoted_manifest(f"{UNRELEASED_DIR}/release-notes/v9.9.9.yaml") is None
        assert promoted_manifest(f"{UPGRADES_DIR}/config-changes/v9.9.9.yaml") is None

    def test_a_promoted_manifest_gets_a_release_date(self) -> None:
        dated = release_dated('version: "9.9.9"\ndate: "UNRELEASED"\nbreaking: false\n')
        assert dated == f'version: "9.9.9"\ndate: "{SIMULATED_RELEASE_DATE}"\nbreaking: false\n'

    def test_readers_are_found_by_scanning(self, tmp_path: Path) -> None:
        tests_dir = tmp_path / "tests"
        (tests_dir / FIXTURE_DIRNAME).mkdir(parents=True)
        (tests_dir / "test_reads.py").write_text("p = 'CLAUDE/UPGRADES/UNRELEASED'\n")
        (tests_dir / "test_unrelated.py").write_text("x = 1\n")
        (tests_dir / FIXTURE_DIRNAME / "test_flagged.py").write_text("UNRELEASED\n")
        found = holding_area_readers(tests_dir, exclude=tests_dir / "test_self.py")
        assert found == [Path("tests/test_reads.py")]

    def test_there_are_readers_to_run(self) -> None:
        assert holding_area_readers(TESTS_DIR, exclude=Path(__file__).resolve())


class TestTheReadersAreSplitAcrossRuns:
    @staticmethod
    def _files(root: Path, sizes: dict[str, int]) -> list[Path]:
        for name, size in sizes.items():
            (root / name).write_text("x" * size)
        return [Path(name) for name in sizes]

    def test_every_reader_lands_in_exactly_one_group(self, tmp_path: Path) -> None:
        readers = self._files(
            tmp_path, {"a.py": 50, "b.py": 40, "c.py": 30, "d.py": 20, "e.py": 10}
        )
        groups = partition_readers(readers, 3, root=tmp_path)
        assert sorted(path for group in groups for path in group) == sorted(readers)

    def test_the_largest_file_does_not_share_a_group_with_the_next_largest(
        self, tmp_path: Path
    ) -> None:
        readers = self._files(tmp_path, {"a.py": 100, "b.py": 90, "c.py": 10, "d.py": 10})
        groups = partition_readers(readers, 2, root=tmp_path)
        assert not {Path("a.py"), Path("b.py")} <= set(groups[0])
        assert not {Path("a.py"), Path("b.py")} <= set(groups[1])

    def test_there_are_no_empty_groups_when_readers_are_few(self, tmp_path: Path) -> None:
        readers = self._files(tmp_path, {"a.py": 5, "b.py": 5})
        assert [len(group) for group in partition_readers(readers, 4, root=tmp_path)] == [1, 1]

    def test_no_readers_is_refused_with_a_message_that_says_so(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="no test file mentions the holding area"):
            partition_readers([], 4, root=tmp_path)

    def test_fewer_than_one_group_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="at least 1"):
            partition_readers([], 0, root=tmp_path)


_EXPIRED_CAP_SECONDS: Final[float] = 123.0


class TestATimeoutIsReportedAsATimeout:
    @staticmethod
    def _timed_out(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> ReaderRunFailure:
        def expire(tree: Path, readers: list[Path]) -> subprocess.CompletedProcess[str]:
            raise subprocess.TimeoutExpired(cmd="pytest", timeout=_EXPIRED_CAP_SECONDS)

        monkeypatch.setattr(sys.modules[__name__], "_run_nested_pytest", expire)
        failure = _run_readers(tmp_path, [Path("tests/test_a.py")])
        assert failure is not None
        return failure

    def test_the_report_names_the_timeout_and_its_cap(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        report = failure_report([self._timed_out(monkeypatch, tmp_path)])
        assert "timed out" in report
        assert "123s" in report
        assert "tests/test_a.py" in report

    def test_the_report_does_not_blame_staged_content(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        report = failure_report([self._timed_out(monkeypatch, tmp_path)])
        assert "needs content staged" not in report
        assert "UNRELEASED" not in report

    def test_a_real_failure_keeps_the_staged_content_headline(self) -> None:
        report = failure_report([ReaderRunFailure(timed_out=False, detail="E assert 1 == 2")])
        assert "needs content staged" in report
        assert "E assert 1 == 2" in report

    def test_a_timeout_beside_a_failure_reports_both_causes(self) -> None:
        report = failure_report(
            [
                ReaderRunFailure(timed_out=True, detail="timed out after 9s (cap 9s)"),
                ReaderRunFailure(timed_out=False, detail="E boom"),
            ]
        )
        assert "needs content staged" in report
        assert "timed out after 9s" in report


class TestTheBudgetFollowsTheReaders:
    def test_a_group_gets_a_share_per_file(self) -> None:
        assert run_budget_seconds(10) == 10 * READER_FILE_SECONDS

    def test_a_larger_group_gets_a_larger_budget(self) -> None:
        assert run_budget_seconds(11) > run_budget_seconds(10)

    def test_the_slowest_ci_group_measured_fits_with_headroom(self) -> None:
        # 901 s was the worst of five release CI runs, for a group of about nine files.
        assert run_budget_seconds(9) >= 2 * 901 * 0.9

    def test_no_files_gets_no_budget(self) -> None:
        with pytest.raises(ValueError, match="at least 1"):
            run_budget_seconds(0)


class TestTheTimeoutStaysUnderTheJobLimit:
    def test_an_idle_host_gets_the_per_file_budget(self) -> None:
        assert run_timeout_seconds(3, load_averages=(0.0, 0.0, 0.0), cpu_count=4) == (
            run_budget_seconds(3)
        )

    def test_a_large_group_on_a_loaded_host_gets_the_ceiling(self) -> None:
        assert (
            run_timeout_seconds(40, load_averages=(64.0, 64.0, 64.0), cpu_count=4)
            == RUN_TIMEOUT_CEILING_SECONDS
        )

    def test_the_ceiling_leaves_the_ci_leg_room_for_its_other_work(self) -> None:
        # test-shards' job limit is 120 minutes and the longest leg measured 48 minutes
        # with this test inside it, so a nested run must stop well before the job does.
        assert RUN_TIMEOUT_CEILING_SECONDS <= 60 * 60


_INDEXED = (
    "intro\n\n"
    "<!-- BEGIN TASK INDEX — regenerate when adding/removing tasks -->\n\n"
    "| File | Type |\n| ---- | ---- |\n| `01-x.md` | config-migration |\n\n"
    "<!-- END TASK INDEX -->\n\noutro\n"
)


class TestTheTaskIndexIsEmptiedAsReleasePrepDoes:
    def test_rows_are_replaced_by_the_placeholder_between_the_markers(self) -> None:
        emptied = empty_task_index(_INDEXED)
        assert emptied == (
            "intro\n\n"
            "<!-- BEGIN TASK INDEX — regenerate when adding/removing tasks -->\n\n"
            f"{EMPTY_INDEX_PLACEHOLDER}\n\n"
            "<!-- END TASK INDEX -->\n\noutro\n"
        )

    def test_an_index_without_rows_is_untouched(self) -> None:
        bare = _INDEXED.replace("| `01-x.md` | config-migration |\n", "")
        assert empty_task_index(bare) == bare

    def test_a_readme_without_markers_is_untouched(self) -> None:
        text = "| `01-x.md` | a row outside any index |\n"
        assert empty_task_index(text) == text

    def test_only_readmes_under_the_holding_area_are_rewritten(self, tmp_path: Path) -> None:
        inside = tmp_path / UNRELEASED_DIR / "post-upgrade-tasks" / SCAFFOLDING_NAME
        inside.parent.mkdir(parents=True)
        inside.write_text(_INDEXED, encoding="utf-8")
        outside = tmp_path / "other" / SCAFFOLDING_NAME
        outside.parent.mkdir()
        outside.write_text(_INDEXED, encoding="utf-8")
        empty_task_indexes(tmp_path)
        assert EMPTY_INDEX_PLACEHOLDER in inside.read_text(encoding="utf-8")
        assert outside.read_text(encoding="utf-8") == _INDEXED


def partition_readers(readers: list[Path], groups: int, *, root: Path) -> list[list[Path]]:
    """Split ``readers`` into at most ``groups`` lists of near-equal total size.

    Every reader lands in exactly one list. Largest files are placed first,
    each in the list with the least size so far, because a file's size tracks
    its run time well enough to keep the slowest list close to the average.
    """
    if groups < 1:
        raise ValueError(f"groups must be at least 1, got {groups}")
    if not readers:
        raise ValueError("no test file mentions the holding area, so there is nothing to run")
    sized = sorted(
        readers, key=lambda path: ((root / path).stat().st_size, str(path)), reverse=True
    )
    buckets: list[list[Path]] = [[] for _ in range(min(groups, len(sized)))]
    totals = [0] * len(buckets)
    for path in sized:
        lightest = totals.index(min(totals))
        buckets[lightest].append(path)
        totals[lightest] += (root / path).stat().st_size
    return buckets


@dataclass(frozen=True)
class ReaderRunFailure:
    """What one nested run reports when it did not pass."""

    timed_out: bool
    detail: str


def run_budget_seconds(reader_count: int) -> float:
    """Idle-host cap for a nested run over ``reader_count`` files."""
    if reader_count < 1:
        raise ValueError(f"reader_count must be at least 1, got {reader_count}")
    return float(reader_count * READER_FILE_SECONDS)


def run_timeout_seconds(
    reader_count: int,
    *,
    load_averages: tuple[float, float, float] | None = None,
    cpu_count: int | None = None,
) -> float:
    """The load-scaled cap for a nested run, never above ``RUN_TIMEOUT_CEILING_SECONDS``."""
    scaled = scaled_seconds(
        run_budget_seconds(reader_count), load_averages=load_averages, cpu_count=cpu_count
    )
    return min(scaled, RUN_TIMEOUT_CEILING_SECONDS)


def failure_report(failures: list[ReaderRunFailure]) -> str:
    """The assertion message: each cause under the headline that names it.

    Only a test that ran and failed is blamed on staged content; a time-out says
    it timed out, so the two are never mistaken for one another.
    """
    parts: list[str] = []
    if any(not failure.timed_out for failure in failures):
        parts.append(
            "A test needs content staged in CLAUDE/UPGRADES/UNRELEASED/ and would fail at "
            "release prep, when that directory is emptied. Give it its own fixture."
        )
    if any(failure.timed_out for failure in failures):
        parts.append(
            "A nested run timed out. It did not fail a test, so this says nothing about "
            "the holding area: the run outgrew its cap (READER_FILE_SECONDS) or the host "
            "was overloaded."
        )
    parts.extend(failure.detail for failure in failures)
    return "\n".join(parts)


def _run_readers(released_tree: Path, readers: list[Path]) -> ReaderRunFailure | None:
    """One nested pytest run over ``readers`` in the released-state copy.

    Returns what to report when it failed or timed out, else ``None``, so one
    group's timeout cannot hide another group's failure.
    """
    started = time.monotonic()
    try:
        result = _run_nested_pytest(released_tree, readers)
    except subprocess.TimeoutExpired as expired:
        elapsed = time.monotonic() - started
        return ReaderRunFailure(
            timed_out=True,
            detail=(
                f"timed out after {elapsed:.0f}s elapsed (cap {expired.timeout:.0f}s) "
                f"running: {' '.join(map(str, readers))}"
            ),
        )
    if result.returncode == 0:
        return None
    return ReaderRunFailure(
        timed_out=False,
        detail=f"{result.stdout[-FAILURE_TAIL_CHARS:]}\n{result.stderr[-FAILURE_TAIL_CHARS:]}",
    )


def _run_nested_pytest(
    released_tree: Path, readers: list[Path]
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-c",
            _RUN_IN_COPY,
            "-q",
            "--color=no",
            "-p",
            "no:cacheprovider",
            *map(str, readers),
        ],
        cwd=released_tree,
        # The runner's PYTHONPATH names THIS checkout's src; the copy puts its own first.
        env={name: value for name, value in os.environ.items() if name != "PYTHONPATH"},
        capture_output=True,
        text=True,
        timeout=run_timeout_seconds(len(readers)),
        check=False,
    )


@pytest.fixture(scope="module")
def released_tree(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The tracked tree with ``UNRELEASED/`` in its just-released state."""
    root = tmp_path_factory.mktemp("released")
    copy_released_tree(root, REPO_ROOT)
    return root


@pytest.mark.slow
def test_the_holding_area_readers_pass_with_nothing_staged(released_tree: Path) -> None:
    readers = holding_area_readers(TESTS_DIR, exclude=Path(__file__).resolve())
    staged = [p for p in (released_tree / UNRELEASED_DIR).rglob("*") if p.is_file()]
    assert staged
    assert all(p.name == SCAFFOLDING_NAME for p in staged), staged

    groups = partition_readers(readers, READER_RUN_GROUPS, root=REPO_ROOT)
    with ThreadPoolExecutor(max_workers=len(groups)) as pool:
        results = list(pool.map(lambda group: _run_readers(released_tree, group), groups))
    failures = [result for result in results if result is not None]
    assert not failures, failure_report(failures)
