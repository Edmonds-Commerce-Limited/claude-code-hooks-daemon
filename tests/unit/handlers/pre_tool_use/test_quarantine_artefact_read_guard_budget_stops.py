"""A scan stopped only by time or size warns; a literal or reached artefact still denies (#994).

Owner rule 41: budget and unknown cases warn, a real protected link denies. The
recursive-read search runs under a wall-clock deadline, so on a loaded host or a tree
slow to scan it can stop before every word is placed. That stop is a doubt about what
the command reaches, never a finding that it reaches an artefact: the command is judged
on the artefact paths its text names literally, and allowed with an advisory when it
names none. The same holds for a link walk that stops on its deadline or cap, and for a
link index that is not available. A placement that fails for any other reason (an
unplaceable root, a /proc/self view) is not a budget stop and still denies.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.evaluation_deadlines import lengthen_deadlines
from tests.link_scan_stops import stop_on_cap
from tests.unit.handlers.pre_tool_use.test_quarantine_artefact_read_guard import (
    _fresh_index_cache,
    _hook_input,
    _host_independent_deadlines,
    _indexed,
    _reset_disclosure_tracker,
    handler,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import quarantine_artefact_read_guard as guard
from claude_code_hooks_daemon.handlers.pre_tool_use.quarantine_artefact_read_guard import (
    QuarantineArtefactReadGuardHandler,
)
from claude_code_hooks_daemon.utils import link_index, link_reach, recursive_search
from claude_code_hooks_daemon.utils.resolution_failure import (
    IncompleteScanWithCauseError,
    ReadRootDeadlineError,
    UncertainReadRootError,
    UnscannedWithCauseError,
)

_ = (_fresh_index_cache, _host_independent_deadlines, _reset_disclosure_tracker, handler)

#: Short enough that every evaluation passes its deadline before it places a word.
_SPENT: float = 1e-9
_PLAN = "CLAUDE/Plan/00001-topic"
_ARTEFACT = f"{_PLAN}/topic-opus-security-DETAIL.md"
_ADVISORY = "could NOT fully judge"

#: Ordinary commands whose words need placing; none names an artefact.
_ORDINARY = [
    "bash scripts/run.sh status",
    "cp a.txt b.txt",
    "bin/hooks-daemon status",
    "git -C sub status",
    "grep -R needle sub",
]


def _tree(root: Path) -> None:
    """The files and folders the ordinary commands name."""
    for relative in ("scripts/run.sh", "bin/hooks-daemon"):
        script = root / relative
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text("#!/bin/sh\necho ok\n")
        script.chmod(0o755)
    (root / "a.txt").write_text("a")
    (root / "sub").mkdir()
    (root / "sub" / "notes.txt").write_text("needle")


@pytest.fixture
def empty_project(
    tmp_path: Path, handler: QuarantineArtefactReadGuardHandler, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """A project holding no quarantined artefact anywhere."""
    _tree(tmp_path)
    _indexed(handler, tmp_path, monkeypatch)
    return tmp_path


@pytest.fixture
def project_with_artefact(
    tmp_path: Path, handler: QuarantineArtefactReadGuardHandler, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """A project whose plan folder holds a DETAIL artefact."""
    _tree(tmp_path)
    (tmp_path / _PLAN).mkdir(parents=True)
    (tmp_path / _ARTEFACT).write_text("raw")
    _indexed(handler, tmp_path, monkeypatch)
    return tmp_path


def _bash(handler: QuarantineArtefactReadGuardHandler, command: str, cwd: Path):
    return handler.handle(_hook_input("Bash", {"command": command}, cwd=cwd))


class TestTheEvaluationDeadline:
    @pytest.mark.parametrize("command", _ORDINARY)
    def test_a_spent_deadline_with_no_artefact_named_warns(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        empty_project: Path,
        monkeypatch: pytest.MonkeyPatch,
        command: str,
    ) -> None:
        lengthen_deadlines(monkeypatch, _SPENT)
        result = _bash(handler, command, empty_project)
        assert result.decision == Decision.ALLOW
        assert result.context, "a scan that stopped is reported, never silently passed"
        assert _ADVISORY in result.context[0]

    @pytest.mark.parametrize("command", _ORDINARY)
    def test_a_spent_deadline_beside_an_unnamed_artefact_still_warns(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        project_with_artefact: Path,
        monkeypatch: pytest.MonkeyPatch,
        command: str,
    ) -> None:
        lengthen_deadlines(monkeypatch, _SPENT)
        assert _bash(handler, command, project_with_artefact).decision == Decision.ALLOW

    @pytest.mark.parametrize("verb", ["cat", "head -n 3", "grep raw"])
    def test_a_literal_artefact_path_is_denied_under_a_spent_deadline(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        project_with_artefact: Path,
        monkeypatch: pytest.MonkeyPatch,
        verb: str,
    ) -> None:
        lengthen_deadlines(monkeypatch, _SPENT)
        result = _bash(handler, f"cp a.txt b.txt && {verb} {_ARTEFACT}", project_with_artefact)
        assert result.decision == Decision.DENY


class TestAKnownReachUnderASpentDeadline:
    """The index answers a reach with no walk, so a spent deadline never excuses one (#994 review)."""

    @pytest.mark.parametrize(
        "command",
        [
            "grep -R raw CLAUDE/Plan",
            "grep -r raw .",
            "cat CLAUDE/Plan/00001-topic/*",
            "rg raw",
            "cd sub && grep -r raw ../CLAUDE",
        ],
    )
    def test_a_directory_or_glob_holding_an_artefact_is_denied(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        project_with_artefact: Path,
        monkeypatch: pytest.MonkeyPatch,
        command: str,
    ) -> None:
        lengthen_deadlines(monkeypatch, _SPENT)
        assert _bash(handler, command, project_with_artefact).decision == Decision.DENY

    @pytest.mark.parametrize(
        "command",
        [
            "python3 -m pytest CLAUDE/Plan",
            "python3 -c 'print(1)' CLAUDE/Plan",
            "bash scripts/run.sh CLAUDE/Plan",
        ],
    )
    def test_what_the_full_evaluation_allows_is_never_denied_after_a_stop(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        project_with_artefact: Path,
        monkeypatch: pytest.MonkeyPatch,
        command: str,
    ) -> None:
        """A module or script run handed a folder is allowed in time, so it is warned when spent."""
        assert _bash(handler, command, project_with_artefact).decision == Decision.ALLOW
        lengthen_deadlines(monkeypatch, _SPENT)
        result = _bash(handler, command, project_with_artefact)
        assert result.decision == Decision.ALLOW
        assert _ADVISORY in result.context[0]

    @pytest.mark.parametrize(
        "command", ["grep -R needle sub", "cat sub/*", "bash scripts/run.sh sub"]
    )
    def test_a_directory_with_no_artefact_warns(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        project_with_artefact: Path,
        monkeypatch: pytest.MonkeyPatch,
        command: str,
    ) -> None:
        lengthen_deadlines(monkeypatch, _SPENT)
        result = _bash(handler, command, project_with_artefact)
        assert result.decision == Decision.ALLOW
        assert _ADVISORY in result.context[0]


class TestEachBudgetStop:
    @pytest.mark.parametrize(
        "stop",
        [
            ReadRootDeadlineError("cp a.txt b.txt", "the command takes too long to judge"),
            IncompleteScanWithCauseError("a link scan stopped", "it passed its deadline"),
            UnscannedWithCauseError("b.txt", "a link scan stopped", "it passed its cap"),
        ],
        ids=["deadline", "incomplete-scan", "unscanned-word"],
    )
    def test_a_budget_stop_warns(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        empty_project: Path,
        monkeypatch: pytest.MonkeyPatch,
        stop: Exception,
    ) -> None:
        def stopped(*_args: object, **_kwargs: object) -> list[recursive_search.Read]:
            raise stop

        monkeypatch.setattr(guard.recursive_search, "search_reads", stopped)
        result = _bash(handler, "cp a.txt b.txt", empty_project)
        assert result.decision == Decision.ALLOW
        assert _ADVISORY in result.context[0]

    def test_an_unplaceable_root_that_is_not_a_budget_stop_still_denies(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        empty_project: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def unplaceable(*_args: object, **_kwargs: object) -> list[recursive_search.Read]:
            raise UncertainReadRootError("@(a|b)", "an extended glob root")

        monkeypatch.setattr(guard.recursive_search, "search_reads", unplaceable)
        assert _bash(handler, "grep -r x @(a|b)", empty_project).decision == Decision.DENY


class TestALinkWalkThatStops:
    def test_a_walk_stopped_by_its_cap_warns(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        empty_project: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(link_index, "link_scan_for", lambda _root: None)
        monkeypatch.setattr(link_reach, "WALK_DIRECTORY_CAP", 0)
        result = _bash(handler, "grep -R needle sub", empty_project)
        assert result.decision == Decision.ALLOW
        assert _ADVISORY in result.context[0]

    @pytest.mark.parametrize(
        "command",
        [
            "bash scripts/run.sh status",
            "HOOKS_DAEMON_UPGRADE_REF=v9.9.9 bash scripts/run.sh v9.9.9",
            "bin/hooks-daemon status",
            "bash scripts/run.sh sub",
        ],
    )
    def test_a_script_run_whose_operand_walk_stops_warns(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        empty_project: Path,
        monkeypatch: pytest.MonkeyPatch,
        command: str,
    ) -> None:
        """The reported shape: a script run in a tree too big for the link index."""
        monkeypatch.setattr(link_index, "link_scan_for", lambda _root: None)
        monkeypatch.setattr(link_reach, "WALK_DIRECTORY_CAP", 0)
        assert _bash(handler, command, empty_project).decision == Decision.ALLOW

    def test_a_read_above_the_project_with_no_link_index_warns(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        empty_project: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """With no index the project is walked instead; a walk that stops on its cap warns."""
        monkeypatch.setattr(link_index, "link_scan_for", lambda _root: None)
        monkeypatch.setattr(link_reach, "WALK_DIRECTORY_CAP", 0)
        result = _bash(handler, f"grep -R needle {empty_project.parent}", empty_project)
        assert result.decision == Decision.ALLOW
        assert _ADVISORY in result.context[0]

    def test_a_read_above_the_project_whose_walk_finishes_is_judged_plainly(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        empty_project: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(link_index, "link_scan_for", lambda _root: None)
        result = _bash(handler, f"grep -R needle {empty_project.parent}", empty_project)
        assert result.decision == Decision.ALLOW
        assert not result.context, "a walk that finished judged every link: nothing to warn on"

    def test_a_read_that_reaches_an_artefact_is_denied_though_the_walk_stopped(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        project_with_artefact: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(link_index, "link_scan_for", lambda _root: None)
        monkeypatch.setattr(link_reach, "WALK_DIRECTORY_CAP", 0)
        result = _bash(handler, "grep -R raw CLAUDE", project_with_artefact)
        assert result.decision == Decision.DENY


class TestTheReCheckStopsToo:
    """The literal re-check shares the first scan's limits: its own budget stop is no finding."""

    #: A folder from ``mktemp -d`` in a variable, filled with ``tar -C`` and then searched.
    _UNPACKED = 'd=$(mktemp -d) && tar xzf pkg.tgz -C "$d" && grep -rn needle "$d/package"'

    @pytest.fixture
    def stopped_project(self, project_with_artefact: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        # The matcher scans links only under a project root of its own.
        monkeypatch.setattr(guard.sfm, "resolve_project_root", lambda: str(project_with_artefact))
        stop_on_cap(monkeypatch)
        return project_with_artefact

    def test_a_search_in_a_computed_folder_warns(
        self, handler: QuarantineArtefactReadGuardHandler, stopped_project: Path
    ) -> None:
        result = _bash(handler, self._UNPACKED, stopped_project)
        assert result.decision == Decision.ALLOW, result.reason
        assert _ADVISORY in result.context[0]

    @pytest.mark.parametrize(
        "command",
        [
            f"cat {_ARTEFACT}; {_UNPACKED}",
            f"{_UNPACKED}; cat {_ARTEFACT}",
            f"{_UNPACKED}; cat {_ARTEFACT[:-3]}*",
        ],
        ids=["before", "after", "glob-after"],
    )
    def test_a_literal_artefact_beside_it_is_denied(
        self, handler: QuarantineArtefactReadGuardHandler, stopped_project: Path, command: str
    ) -> None:
        assert _bash(handler, command, stopped_project).decision == Decision.DENY

    @pytest.mark.parametrize(
        "stop",
        [
            ReadRootDeadlineError("a", "the command takes too long to judge"),
            IncompleteScanWithCauseError("a link scan stopped", "it passed its deadline"),
            UnscannedWithCauseError("b.txt", "a link scan stopped", "it passed its cap"),
        ],
        ids=["deadline", "incomplete-scan", "unscanned-word"],
    )
    def test_the_index_still_answers_after_the_re_check_stopped(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        project_with_artefact: Path,
        monkeypatch: pytest.MonkeyPatch,
        stop: Exception,
    ) -> None:
        def stopped(*_args: object, **_kwargs: object) -> None:
            raise stop

        monkeypatch.setattr(guard.recursive_search, "search_reads", stopped)
        monkeypatch.setattr(guard.sfm, "find_protected_mention_strict", stopped)
        assert _bash(handler, "cp a.txt b.txt", project_with_artefact).decision == Decision.ALLOW
        reached = _bash(handler, "grep -R raw CLAUDE/Plan", project_with_artefact)
        assert reached.decision == Decision.DENY

    def test_a_re_check_that_fails_for_another_reason_still_denies(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        project_with_artefact: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def stopped(*_args: object, **_kwargs: object) -> None:
            raise ReadRootDeadlineError("a", "the command takes too long to judge")

        def unplaceable(*_args: object, **_kwargs: object) -> None:
            raise UncertainReadRootError("@(a|b)", "an extended glob root")

        monkeypatch.setattr(guard.recursive_search, "search_reads", stopped)
        monkeypatch.setattr(guard.sfm, "find_protected_mention_strict", unplaceable)
        assert _bash(handler, "cp a.txt b.txt", project_with_artefact).decision == Decision.DENY
