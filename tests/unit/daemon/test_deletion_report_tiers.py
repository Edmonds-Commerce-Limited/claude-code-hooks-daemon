"""Which deletes report a holder line and which keep a restore line.

Only a MERGED delete (every commit reachable from the protected ref) drops the restore
command. Every other proof tier keeps the ``git branch <name> <sha>`` line, because the
content is held by a copy, a patch or a net change rather than by ancestry.
"""

import pytest

from claude_code_hooks_daemon.daemon import branch_safety
from claude_code_hooks_daemon.daemon.branch_safety import BranchClassification, DeletionReport

_TIP = "abcdef0123456789abcdef0123456789abcdef01"
_MERGED = (
    branch_safety.TIER_MERGED,
    branch_safety.TIER_MERGED_UNPUSHED,
    branch_safety.TIER_MERGED_NOT_IN_HEAD,
)
_NOT_MERGED = (
    branch_safety.TIER_PATCH_EQUIVALENT,
    branch_safety.TIER_CONTENT_PRESERVED,
    branch_safety.TIER_PARK_CARRIED,
    branch_safety.TIER_EMPTY_COMMITS_ONLY,
    branch_safety.TIER_REMOTE_HELD,
)


def _report(tier: str, **fields: str) -> DeletionReport:
    return DeletionReport(
        classifications=(BranchClassification(name="feat", tier=tier, tip=_TIP, **fields),),
        deleted=("feat",),
    )


@pytest.mark.parametrize("tier", _MERGED)
def test_a_merged_delete_reports_the_holder_and_prints_no_restore(tier: str) -> None:
    report = _report(tier, proven_against="refs/heads/main")
    assert report.restore_commands == ()
    assert report.report_lines == (f"feat at {_TIP[:12]}, held by main",)


@pytest.mark.parametrize("tier", _NOT_MERGED)
def test_every_other_tier_keeps_its_restore_line(tier: str) -> None:
    report = _report(tier, proven_against="refs/heads/main")
    assert report.restore_commands == (f"git branch feat {_TIP}",)
    assert report.report_lines == ()


def test_a_content_preserved_delete_never_claims_a_holder_it_does_not_have() -> None:
    report = _report(branch_safety.TIER_CONTENT_PRESERVED)
    assert report.restore_commands == (f"git branch feat {_TIP}",)
    assert report.report_lines == ()
    assert (
        "held by the default branch"
        not in BranchClassification(
            name="feat", tier=branch_safety.TIER_CONTENT_PRESERVED, tip=_TIP
        ).delete_report_line
    )


def test_a_remote_held_holder_keeps_the_remote_and_the_ref_apart() -> None:
    line = BranchClassification(
        name="feat",
        tier=branch_safety.TIER_MERGED,
        tip=_TIP,
        held_by="origin: refs/heads/x",
    ).delete_report_line
    assert line == f"feat at {_TIP[:12]}, held by origin: refs/heads/x"
