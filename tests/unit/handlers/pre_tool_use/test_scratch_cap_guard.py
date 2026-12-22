"""Tests for scratch_cap_guard (Plan 00627 Task 5.4, R-SCRATCH-CAP)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import pytest

from claude_code_hooks_daemon.config.models import ScratchCapsConfig, ScratchThresholdConfig
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.scratch_caps import CapLevel
from claude_code_hooks_daemon.core.scratch_hold_store import HoldLimits, HoldStore
from claude_code_hooks_daemon.core.scratch_inventory import (
    INVENTORY_FILE,
    Inventory,
    InventoryEntry,
    write_inventory,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.scratch_cap_guard import (
    ScratchCapGuardHandler,
)


def _entry(name: str, verdict: str, directories: int, *, due: bool = False) -> InventoryEntry:
    return InventoryEntry(
        name=name,
        verdict=verdict,
        directories=directories,
        files=0,
        bytes=0,
        newest_mtime=0.0,
        due=due,
        filing_command="",
    )


def _write(root: Path, *entries: InventoryEntry) -> None:
    (root / "untracked" / "scratch").mkdir(parents=True, exist_ok=True)
    write_inventory(
        root / "untracked" / INVENTORY_FILE,
        Inventory(
            generated_at=0.0,
            incomplete=False,
            incomplete_reasons=(),
            entries=tuple(entries),
            archives=(),
            cap_level=CapLevel.OK,
        ),
    )


def _handler(
    root: Path, mode: Literal["block", "advise", "off"] = "block"
) -> ScratchCapGuardHandler:
    handler = ScratchCapGuardHandler()
    handler.project_root_override = root
    handler.caps_override = ScratchCapsConfig(
        directories=ScratchThresholdConfig(warn=50, block=100), mode=mode
    )
    return handler


def _bash(command: str, root: Path) -> dict[str, Any]:
    return {
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(root),
    }


MKDIR = "mkdir -p untracked/scratch/new-entry/deep"


def test_denies_directory_creation_at_block(tmp_path: Path) -> None:
    _write(tmp_path, _entry("big-clone", "EXPIRED", 90, due=True), _entry("b", "OPEN", 20))
    handler = _handler(tmp_path)
    assert handler.matches(_bash(MKDIR, tmp_path))
    result = handler.handle(_bash(MKDIR, tmp_path))
    assert result.decision == Decision.DENY
    assert result.reason is not None
    assert f"[{RuleID.SCRATCH_CAP}]" in result.reason
    assert "big-clone" in result.reason
    assert "scratch-sweep-apply" in result.reason


def test_the_deny_names_no_reviewed_route(tmp_path: Path) -> None:
    """The reviewed archiving route is gone: the deny points at the deleting step."""
    _write(tmp_path, _entry("big-clone", "DISPOSABLE", 120, due=True))
    result = _handler(tmp_path).handle(_bash(MKDIR, tmp_path))
    assert result.decision == Decision.DENY
    assert result.reason is not None
    assert "scratch-sweep request" not in result.reason
    assert "scratch-sweep-apply" in result.reason


@pytest.mark.parametrize(
    "command",
    [
        "git clone https://example.invalid/r.git untracked/scratch/r",
        "tar -xf a.tar -C untracked/scratch/x",
        "cp -r src untracked/scratch/copy",
    ],
)
def test_other_directory_creators_denied(tmp_path: Path, command: str) -> None:
    _write(tmp_path, _entry("a", "EXPIRED", 200, due=True))
    assert _handler(tmp_path).handle(_bash(command, tmp_path)).decision == Decision.DENY


#: Valid bash (an ANSI-C quoted string) that Python's shlex cannot lex: its
#: posix single quote ends at the escaped quote, so the rest never closes.
UNLEXABLE_MKDIR = "echo $'it\\'s'; mkdir -p untracked/scratch/new-entry"


def test_an_unlexable_command_that_creates_a_directory_is_denied(tmp_path: Path) -> None:
    """The cap guard fails toward detecting: a command it cannot read may create one."""
    _write(tmp_path, _entry("a", "EXPIRED", 200, due=True))
    handler = _handler(tmp_path)
    assert handler.matches(_bash(UNLEXABLE_MKDIR, tmp_path))
    assert handler.handle(_bash(UNLEXABLE_MKDIR, tmp_path)).decision == Decision.DENY


def test_a_prefix_strip_before_a_multiline_string_is_allowed(tmp_path: Path) -> None:
    """Issue #609: the ``#`` in ``${p#*|}`` is no comment, so nothing is unreadable."""
    _write(tmp_path, _entry("a", "EXPIRED", 200, due=True))
    command = "bash -c 'p=a|b; N=${p#*|}; echo \"line one\n\nline two\"'"
    assert not _handler(tmp_path).matches(_bash(command, tmp_path))


@pytest.mark.parametrize(
    "command",
    [
        "echo body > untracked/scratch/notes.txt",
        "cat > untracked/scratch/journal.md <<'EOF'\nmkdir untracked/scratch/x\nEOF",
        "mkdir -p untracked/elsewhere/x",
    ],
)
def test_file_writes_and_other_paths_never_match(tmp_path: Path, command: str) -> None:
    _write(tmp_path, _entry("a", "EXPIRED", 200, due=True))
    assert not _handler(tmp_path).matches(_bash(command, tmp_path))


def test_write_tool_never_matches(tmp_path: Path) -> None:
    _write(tmp_path, _entry("a", "EXPIRED", 200, due=True))
    hook_input = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Write",
        "tool_input": {"file_path": str(tmp_path / "untracked/scratch/f.md"), "content": "x"},
    }
    assert not _handler(tmp_path).matches(hook_input)


def test_below_block_allows_silently(tmp_path: Path) -> None:
    _write(tmp_path, _entry("a", "EXPIRED", 60, due=True))
    result = _handler(tmp_path).handle(_bash(MKDIR, tmp_path))
    assert result.decision == Decision.ALLOW
    assert not result.context


def test_missing_inventory_allows(tmp_path: Path) -> None:
    result = _handler(tmp_path).handle(_bash(MKDIR, tmp_path))
    assert result.decision == Decision.ALLOW


def test_advise_mode_allows_with_advisory(tmp_path: Path) -> None:
    _write(tmp_path, _entry("a", "EXPIRED", 200, due=True))
    result = _handler(tmp_path, mode="advise").handle(_bash(MKDIR, tmp_path))
    assert result.decision == Decision.ALLOW
    assert any(RuleID.SCRATCH_CAP in line for line in result.context)


def test_never_stranded_downgrades_to_advisory(tmp_path: Path) -> None:
    _write(
        tmp_path,
        _entry("pinned", "KEPT", 60),
        _entry("running", "LIVE", 30),
        _entry("held", "PROTECTED", 15),
        _entry("small", "OPEN", 5),
    )
    result = _handler(tmp_path).handle(_bash(MKDIR, tmp_path))
    assert result.decision == Decision.ALLOW
    text = "\n".join(result.context)
    assert "pinned" in text and "running" in text and "held" in text


_SESSION = "s-20261125T122917Z-897a829a"


def test_a_session_directory_and_its_children_are_counted_once(tmp_path: Path) -> None:
    """Plan 00646: an inventory written before the fix still lists the container row."""
    _write(
        tmp_path,
        _entry(_SESSION, "LIVE", 60),
        _entry(f"{_SESSION}/work", "LIVE", 40),
        _entry(f"{_SESSION}/cache", "OPEN", 20),
    )
    result = _handler(tmp_path).handle(_bash(MKDIR, tmp_path))
    assert result.decision == Decision.ALLOW
    assert not result.context


def test_a_stranded_advisory_never_names_the_session_directory(tmp_path: Path) -> None:
    """The agent can end the process holding a child; it cannot act on the container."""
    _write(
        tmp_path,
        _entry(_SESSION, "LIVE", 110),
        _entry(f"{_SESSION}/work", "LIVE", 100),
        _entry(f"{_SESSION}/cache", "OPEN", 10),
    )
    result = _handler(tmp_path).handle(_bash(MKDIR, tmp_path))
    assert result.decision == Decision.ALLOW
    text = "\n".join(result.context)
    assert f"{_SESSION}/work" in text
    assert f"  {_SESSION} (" not in text
    assert "harvest-background" in text


@pytest.mark.parametrize("verdict", ["UNCERTAIN", "REFERENCED"])
def test_a_cap_held_by_entries_the_sweep_keeps_is_an_advisory(tmp_path: Path, verdict: str) -> None:
    """GitHub #857: the sweep keeps UNCERTAIN and REFERENCED entries, so denying a
    directory and pointing at the sweep would loop: the sweep frees nothing."""
    _write(tmp_path, _entry("drafts", verdict, 110, due=True), _entry("small", "OPEN", 5))
    result = _handler(tmp_path).handle(_bash(MKDIR, tmp_path))
    assert result.decision == Decision.ALLOW
    text = "\n".join(result.context)
    assert "drafts" in text
    assert verdict in text


def test_sweepable_entries_still_over_block_deny(tmp_path: Path) -> None:
    _write(tmp_path, _entry("pinned", "KEPT", 60), _entry("old", "OPEN", 100))
    assert _handler(tmp_path).handle(_bash(MKDIR, tmp_path)).decision == Decision.DENY


def _hold_one(root: Path, limits: HoldLimits) -> None:
    """Hold one 5-byte entry in the project's real store."""
    scratch = root / "untracked" / "scratch"
    (scratch / "parked").mkdir(parents=True)
    (scratch / "parked" / "a.txt").write_text("hello")
    HoldStore(root / "untracked" / "scratch-held", limits).hold(scratch, "parked", now=1.8e9)


_HELD_LINE = "held: 1 ids / 5 bytes (limits 2000 ids / 2147483648 bytes)"


def test_the_deny_shows_the_held_share_beside_the_cap(tmp_path: Path) -> None:
    _write(tmp_path, _entry("old", "OPEN", 150, due=True))
    limits = HoldLimits(2000, 2 * 1024**3)
    _hold_one(tmp_path, limits)
    handler = _handler(tmp_path)
    handler.limits_override = limits
    result = handler.handle(_bash(MKDIR, tmp_path))
    assert result.decision == Decision.DENY
    assert result.reason is not None
    assert _HELD_LINE in result.reason
    assert "not counted in the scratch cap" in result.reason
    assert "over the block cap: directories 150" in result.reason.lower()


def test_the_held_share_never_counts_in_the_cap(tmp_path: Path) -> None:
    """Below the block cap the guard allows silently, whatever the store holds."""
    _write(tmp_path, _entry("a", "OPEN", 60, due=True))
    limits = HoldLimits(2000, 2 * 1024**3)
    _hold_one(tmp_path, limits)
    handler = _handler(tmp_path)
    handler.limits_override = limits
    result = handler.handle(_bash(MKDIR, tmp_path))
    assert result.decision == Decision.ALLOW
    assert not result.context


@pytest.mark.parametrize("mode", ["advise", "stranded"])
def test_the_advisories_show_the_held_share(tmp_path: Path, mode: str) -> None:
    entries = (
        (_entry("a", "EXPIRED", 200, due=True),)
        if mode == "advise"
        else (_entry("p", "KEPT", 150),)
    )
    _write(tmp_path, *entries)
    limits = HoldLimits(2000, 2 * 1024**3)
    _hold_one(tmp_path, limits)
    handler = _handler(tmp_path, mode="advise" if mode == "advise" else "block")
    handler.limits_override = limits
    result = handler.handle(_bash(MKDIR, tmp_path))
    assert result.decision == Decision.ALLOW
    assert _HELD_LINE in "\n".join(result.context)


def test_a_full_store_names_the_route_and_no_message_says_holding_frees_cap(
    tmp_path: Path,
) -> None:
    _write(tmp_path, _entry("old", "OPEN", 150, due=True))
    _hold_one(tmp_path, HoldLimits(2000, 2 * 1024**3))
    handler = _handler(tmp_path)
    handler.limits_override = HoldLimits(1, 2 * 1024**3)
    reason = handler.handle(_bash(MKDIR, tmp_path)).reason or ""
    assert "STORE FULL" in reason
    assert "scratch-sweep restore-held <id>" in reason
    assert "frees" not in reason.lower()


def test_without_a_store_the_deny_has_no_held_line(tmp_path: Path) -> None:
    _write(tmp_path, _entry("old", "OPEN", 150, due=True))
    reason = _handler(tmp_path).handle(_bash(MKDIR, tmp_path)).reason or ""
    assert "Held scratch" not in reason
    assert not (tmp_path / "untracked" / "scratch-held").exists()


def test_rule_and_guidance(tmp_path: Path) -> None:
    handler = _handler(tmp_path)
    assert [rule.rule_id for rule in handler.get_rules()] == [RuleID.SCRATCH_CAP]
    assert "R-SCRATCH-CAP" in (handler.get_claude_md() or "")
    assert handler.get_acceptance_tests()


def test_acceptance_tests_declare_the_deny(tmp_path: Path) -> None:
    """The playbook must record that this handler denies, even though the
    harness cannot put the inventory at the block cap to show it."""
    denies = [
        test
        for test in _handler(tmp_path).get_acceptance_tests()
        if test.expected_decision == Decision.DENY
    ]
    assert len(denies) == 1
    assert denies[0].harness_cannot_produce
    assert any("scratch-sweep" in pattern for pattern in denies[0].expected_message_patterns)
