"""Run the registered docs QA checks for one stage.

Mirrors :mod:`claude_code_hooks_daemon.plan_qa.runner`: the registry is
declarative data (:mod:`docs_qa.checks`), the checks are pure functions,
and this module is just the filter-and-accumulate loop between them.
"""

from claude_code_hooks_daemon.docs_qa.checks import all_checks
from claude_code_hooks_daemon.docs_qa.types import CheckContext, CheckSpec, CheckStage, Finding
from claude_code_hooks_daemon.utils.evaluation_clock import check_evaluation_deadline


def run_stage(
    stage: CheckStage,
    context: CheckContext,
    registry: tuple[CheckSpec, ...] | None = None,
) -> list[Finding]:
    """Run every check registered for ``stage`` and accumulate findings.

    Args:
        stage: Which enforcement surface is asking.
        context: The facts the checks may consult.
        registry: Override for tests; defaults to the full catalogue.
    """
    specs = all_checks() if registry is None else registry
    findings: list[Finding] = []
    for spec in specs:
        if spec.stage == stage:
            check_evaluation_deadline()
            findings.extend(spec.run(context))
    return findings
