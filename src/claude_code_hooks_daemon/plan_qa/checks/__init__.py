"""Plan QA check catalogue — one module per check, registered declaratively.

Each check module exposes a ``CHECK: CheckSpec`` constant, or ``CHECKS`` (a
COMMIT + SWEEP pair sharing one run function) for the cross-file tree checks
— that dual registration is how the plan's ``full-tree-consistency`` is
realised: the sweep evaluates the same invariants the commit gate enforces.
``index_row_length`` extends the same idea to three surfaces, adding an EDIT
registration so the rule also has a fast loop (Plan 00218).
:func:`all_checks` assembles the registry consumed by
:func:`plan_qa.runner.run_stage`; the catalogue is therefore greppable and
documentation can be generated from it.
"""

from claude_code_hooks_daemon.plan_qa.checks import (
    archival_links_resolve,
    archive_immutability,
    archived_status_coherence,
    claim_spotcheck_queue,
    counter_sanity,
    dormant_honesty,
    header_body_coherence,
    index_at_birth,
    index_no_log,
    index_retention_window,
    index_row_length,
    journal_append_only,
    journal_completion_entry,
    journal_dayfile_is_today,
    journal_dayfile_naming,
    journal_entry_future_dated,
    journal_entry_ordering,
    journal_entry_with_progress,
    journal_folder_present,
    journal_freshness,
    location_status_coherence,
    niggle_number_unique,
    no_new_collisions,
    path_existence,
    plan_doc_size,
    plan_link_resolves,
    plan_ref_format,
    plan_shrink_without_journal,
    release_blocked_plan,
    row_folder_bijection,
    same_commit_plan_doc,
    staleness_nag,
    stats_arithmetic,
    stats_recount,
    status_enum_and_date,
    status_line_present,
    structure_archive_dirs,
    task_grammar,
    template_metadata,
    terminal_placement_hint,
    terminal_state_atomic,
)
from claude_code_hooks_daemon.plan_qa.types import CheckSpec


def all_checks() -> tuple[CheckSpec, ...]:
    """The full registered check catalogue (Plan 00144)."""
    return (
        # Document-level rules — dual EDIT + SWEEP registration (Plan 00230).
        # The sweep half is what examines plans already on disk; without it a
        # violation predating the rule is never looked at again.
        *status_line_present.CHECKS,
        *status_enum_and_date.CHECKS,
        *header_body_coherence.CHECKS,
        *task_grammar.CHECKS,
        *path_existence.CHECKS,
        *journal_dayfile_naming.CHECKS,
        *journal_entry_ordering.CHECKS,
        *journal_entry_future_dated.CHECKS,
        *release_blocked_plan.CHECKS,
        # Stage 1 — checks about the ACT OF WRITING, with no batch equivalent
        # by design (see common.WRITE_ACT_ONLY_RULES for the reason each).
        template_metadata.CHECK,
        terminal_placement_hint.CHECK,
        archive_immutability.CHECK,
        plan_doc_size.CHECK,
        # EDIT + COMMIT: the commit half sees a Bash write the EDIT hook cannot.
        *journal_dayfile_is_today.CHECKS,
        journal_append_only.CHECK,
        # Cross-file tree checks — dual COMMIT + SWEEP registration
        *no_new_collisions.CHECKS,
        *niggle_number_unique.CHECKS,
        *row_folder_bijection.CHECKS,
        *stats_recount.CHECKS,
        *structure_archive_dirs.CHECKS,
        *location_status_coherence.CHECKS,
        # Plan-index shape — EDIT + COMMIT + SWEEP (Plan 00218)
        *index_row_length.CHECKS,
        *index_no_log.CHECKS,
        # Plan-index retention window — COMMIT + SWEEP, no EDIT: a mid-archival
        # write is legitimately over the window (Plan 00379 N1).
        *index_retention_window.CHECKS,
        # Plan-index statistics self-check — EDIT advises, COMMIT + SWEEP
        # block: a mid-update write is legitimately inconsistent (Plan 00466 N13).
        *stats_arithmetic.CHECKS,
        # Stage 2 — commit-gate-only checks
        index_at_birth.CHECK,
        counter_sanity.CHECK,
        terminal_state_atomic.CHECK,
        archived_status_coherence.CHECK,
        same_commit_plan_doc.CHECK,
        plan_ref_format.CHECK,
        journal_entry_with_progress.CHECK,
        journal_completion_entry.CHECK,
        plan_shrink_without_journal.CHECK,
        # The archival commit is the only moment an archived plan's links are
        # checked: the sweep exempts the record by design (Plan 00408).
        archival_links_resolve.CHECK,
        # Stage 3 — sweep-only checks
        # plan-link-resolves is SWEEP-only by design (Plan 00419 N2): docs QA's
        # `pointer-resolves` already blocks a NEW dead link at edit and commit.
        *plan_link_resolves.CHECKS,
        staleness_nag.CHECK,
        dormant_honesty.CHECK,
        claim_spotcheck_queue.CHECK,
        journal_folder_present.CHECK,
        journal_freshness.CHECK,
    )
