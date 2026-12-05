"""Assembling an upstream issue report that cannot carry the client's material.

This repository's issue tracker is PUBLIC, and a public issue cannot be
retracted by editing or deleting it. A client project filing a daemon defect
therefore bears a permanent cost for anything it discloses, while the cost of
over-redacting is one round trip asking for more detail. The two are not
comparable, and this package is written to that asymmetry (Plan 00403).

The generator, the verification gates and the filing handler all import from
here, so that they cannot drift in what they consider a valid report — a gate
judging a report by a different rule from the one that built it would either
refuse valid reports or pass leaking ones.

The names are re-exported lazily (PEP 562). The filing handler imports one
submodule at daemon start, and an eager package body would load the report
builder, assembler and scrubber into every running daemon with it (Plan 00648).
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from claude_code_hooks_daemon.issue_report.assemble import (
        AssembledReport,
        ConfigConsideration,
        ReportFields,
        ReportProblem,
        assemble_report,
    )
    from claude_code_hooks_daemon.issue_report.block_words import (
        describe_blocked_term,
        first_blocked_term_problem,
    )
    from claude_code_hooks_daemon.issue_report.build import build_report
    from claude_code_hooks_daemon.issue_report.citation import (
        CitationVerdict,
        check_source_citation,
    )
    from claude_code_hooks_daemon.issue_report.currency import CurrencyVerdict, assess_currency
    from claude_code_hooks_daemon.issue_report.provenance import (
        GENERATOR_COMMAND,
        PROVENANCE_MARKER,
        ProvenanceProblem,
        body_digest,
        render_document,
        split_document,
        verify_document,
    )
    from claude_code_hooks_daemon.issue_report.reproduction import (
        CANNOT_REPRODUCE_SENTINEL,
        SCRATCH_PREFIX,
        ReproductionProblem,
        check_reproduction,
    )
    from claude_code_hooks_daemon.issue_report.subsystem import (
        HandlerVerdict,
        check_handler_name,
        known_handler_keys,
    )
    from claude_code_hooks_daemon.issue_report.upstream import (
        UPSTREAM_REPO_DISPLAY,
        UPSTREAM_REPO_SLUG,
        filing_command,
    )

_PACKAGE = "claude_code_hooks_daemon.issue_report"

#: Exported name -> the submodule that defines it.
_SUBMODULE_OF: dict[str, str] = {
    "AssembledReport": "assemble",
    "ConfigConsideration": "assemble",
    "ReportFields": "assemble",
    "ReportProblem": "assemble",
    "assemble_report": "assemble",
    "describe_blocked_term": "block_words",
    "first_blocked_term_problem": "block_words",
    "build_report": "build",
    "CitationVerdict": "citation",
    "check_source_citation": "citation",
    "CurrencyVerdict": "currency",
    "assess_currency": "currency",
    "GENERATOR_COMMAND": "provenance",
    "PROVENANCE_MARKER": "provenance",
    "ProvenanceProblem": "provenance",
    "body_digest": "provenance",
    "render_document": "provenance",
    "split_document": "provenance",
    "verify_document": "provenance",
    "CANNOT_REPRODUCE_SENTINEL": "reproduction",
    "SCRATCH_PREFIX": "reproduction",
    "ReproductionProblem": "reproduction",
    "check_reproduction": "reproduction",
    "HandlerVerdict": "subsystem",
    "check_handler_name": "subsystem",
    "known_handler_keys": "subsystem",
    "UPSTREAM_REPO_DISPLAY": "upstream",
    "UPSTREAM_REPO_SLUG": "upstream",
    "filing_command": "upstream",
}


def __getattr__(name: str) -> Any:  # Any: the exports are classes, functions and constants
    """Import the defining submodule on first access to a re-exported name."""
    submodule = _SUBMODULE_OF.get(name)
    if submodule is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(f"{_PACKAGE}.{submodule}"), name)
    globals()[name] = value
    return value


__all__ = [
    "CANNOT_REPRODUCE_SENTINEL",
    "GENERATOR_COMMAND",
    "PROVENANCE_MARKER",
    "SCRATCH_PREFIX",
    "UPSTREAM_REPO_DISPLAY",
    "UPSTREAM_REPO_SLUG",
    "AssembledReport",
    "CitationVerdict",
    "ConfigConsideration",
    "CurrencyVerdict",
    "HandlerVerdict",
    "ProvenanceProblem",
    "ReportFields",
    "ReportProblem",
    "ReproductionProblem",
    "assemble_report",
    "assess_currency",
    "body_digest",
    "build_report",
    "check_handler_name",
    "check_reproduction",
    "check_source_citation",
    "describe_blocked_term",
    "filing_command",
    "first_blocked_term_problem",
    "known_handler_keys",
    "render_document",
    "split_document",
    "verify_document",
]
