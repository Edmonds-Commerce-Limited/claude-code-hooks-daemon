"""Deploy the daemon's core documents, and seed a project's overrides (Plan 00334).

The daemon can be configured to enforce a workflow whose documentation it never
creates. ``plan_workflow.enabled: true`` makes ``workflow_docs`` default to
``CLAUDE/PlanWorkflow.md``, the handler tells the agent to read that file, and
until this module existed no install path produced it. A fresh client project
enforced a workflow against a document that did not exist. The same shape left
``worktree_file_copy``'s BLOCKING rule text pointing at ``CLAUDE/Worktree.md``,
equally absent.

Two documents per subject, and the split is the whole design
------------------------------------------------------------

``CLAUDE/core/<Name>.core.md``
    DAEMON-owned. Replaced wholesale on every deploy, exactly like
    ``mkplan.bash``, so an upstream improvement reaches every existing install
    on upgrade. Must never be hand-edited: the next deploy discards the edit.

``CLAUDE/<Name>.md``
    CLIENT-owned. Written once and never touched again, exactly like
    ``_TEMPLATE_.md``. Opens by referencing its core document, then carries
    whatever the project wants to add.

Collapsing these into one file fails whichever way it is done, which is why
there are two. A single client-owned document strands every existing client on
the version it was seeded with, because a deploy must never clobber a
customised file -- upstream fixes could then never reach anyone. A single
daemon-owned document destroys the client's customisation on every upgrade.
Separating them stops the refresh path and the customisation path competing for
the same file.

The vocabulary is not invented here: ``install/plan_workflow.py`` already
distinguishes DAEMON-owned from CLIENT-owned assets and states the rule for
each. This module applies it to documentation.

Why the core document is COPIED rather than referenced in place
---------------------------------------------------------------

A client install already contains this whole repository at
``.claude/hooks-daemon/``, so a reference could point there instead. That path
differs between client mode and self-install mode, where the daemon root IS the
project root -- and ``utils/cli_command`` documents at length what that
difference costs: it shipped a documented command that expanded to
``-m: command not found``, and agents concluded the package was broken and
tried to "repair" working installations. One copy makes one path correct in
both modes.

The consequence worth stating: this repository receives the same deployment a
client does. That is what makes the dogfooding real rather than a parallel copy
that drifts -- and drift here is not hypothetical. Plan 00211 found a concept
that lived in this project's own ``CLAUDE/PlanWorkflow.md`` for a long time and
never reached the client-facing deployed guidance, and its parity guard
explicitly records that a general drift checker was out of scope. Sharing one
document is that general fix.
"""

from __future__ import annotations

import logging
import shutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Final

from claude_code_hooks_daemon.config.models import Config

logger = logging.getLogger(__name__)

_TEMPLATES_DIR_NAME: Final[str] = "templates"
_CORE_TEMPLATES_DIR_NAME: Final[str] = "core"

#: Default agent-facing docs directory -- the value every caller gets unless it
#: passes the project's configured one. It is a DEFAULT, not a fixed location:
#: see :func:`deploy_core_docs` for why hardcoding it was a defect.
PROJECT_DOCS_DIR: Final[str] = "CLAUDE"

#: Core documents live in a sibling directory rather than behind a filename
#: convention, so ``ls`` on the docs tree visibly separates "ours to edit" from
#: "the daemon's, do not touch".
_CORE_DIR_BASENAME: Final[str] = _CORE_TEMPLATES_DIR_NAME

#: Where core documents land under the DEFAULT docs directory. A convenience
#: for the common case only -- code that honours a project's configuration must
#: compose the path from the docs dir it was given, not read this.
CORE_DOCS_DIR: Final[str] = f"{PROJECT_DOCS_DIR}/{_CORE_DIR_BASENAME}"

#: Suffix marking a daemon-owned core document.
CORE_SUFFIX: Final[str] = ".core.md"

#: Regular file, no execute bit -- matches the project's 644 guidance for
#: non-executable deployed assets (contrast ``mkplan.bash``'s 755).
_DOC_MODE: Final[int] = 0o644

#: Directory mode, set EXPLICITLY rather than left to ``mkdir``.
#:
#: ``mkdir`` lands on ``0o777 & ~umask``, which is the installing process's
#: umask -- not a decision anyone made about these documents. Under a 077 umask
#: that is 0o700, and a 644 file inside a 700 directory is still unreadable to
#: everyone but the owner. A daemon installing as one user while a developer
#: works as another is the ordinary case, and the resulting symptom ("the
#: documents are not there") points away from the actual cause.
_DIR_MODE: Final[int] = 0o755


@dataclass(frozen=True)
class CoreDoc:
    """A core document and the switch that decides whether it is deployed.

    The gate is the subsystem whose guidance NAMES the document, which is the
    only gate that means anything here: the promise is made by the surface
    that quotes the path, so that surface decides whether it has to be kept.

    Getting this wrong is not hypothetical — hanging every document off the
    plan-workflow bootstrap fixed the reported client, who had enabled it, and
    left a stock install exactly as broken, because ``plan_workflow.enabled``
    defaults to FALSE.

    Attributes:
        name: Base name, e.g. ``"PlanWorkflow"``.
        is_named_by_active_guidance: Whether this project has the subsystem
            that quotes this document's path switched on.
    """

    name: str
    is_named_by_active_guidance: Callable[[Config], bool]


#: The core documents this daemon ships. Each entry produces a daemon-owned
#: ``<docs>/core/<name>.core.md`` and, when absent, a client-owned
#: ``<docs>/<name>.md`` that references it.
#:
#: A name belongs here when daemon guidance NAMES the client document: a path
#: quoted to a reader is a promise the daemon makes, so it must be one the
#: daemon also keeps. ``test_core_doc_deployment.py`` pins that correspondence
#: for the documents listed here, and ``test_shipped_asset_citations.py``
#: scans for the ones nobody thought to list.
CORE_DOCS: Final[tuple[CoreDoc, ...]] = (
    # plan_workflow.py and config/models.py both name CLAUDE/PlanWorkflow.md,
    # and both are inert while the workflow is off.
    CoreDoc("PlanWorkflow", lambda config: config.plan_workflow.enabled),
    # worktree_file_copy names CLAUDE/Worktree.md in its BLOCKING rule text,
    # built once in __init__ with no config in hand -- so the reference is
    # emitted unconditionally wherever that safety handler is loaded, and the
    # document has to be unconditional to match it.
    CoreDoc("Worktree", lambda _config: True),
    # docs_qa/checks/rules_file_shape.py names CLAUDE/DocumentationStrategy.md
    # in a runtime FINDING, and docs_qa runs on `documentation.enabled` --
    # independent of the plan workflow entirely.
    CoreDoc("DocumentationStrategy", lambda config: config.documentation.enabled),
    # focus_mode_trigger's guidance and session_mode_indicator's segment
    # explanation name CLAUDE/SessionModes.md, and both handlers are on by
    # default with no config in hand -- so, like Worktree, unconditional.
    CoreDoc("SessionModes", lambda _config: True),
)

#: Every shipped core document, gates ignored. The manifest for packaging
#: checks and for callers with no config to consult.
CORE_DOC_NAMES: Final[tuple[str, ...]] = tuple(doc.name for doc in CORE_DOCS)

#: The one core document with a config key of its own
#: (``plan_workflow.workflow_docs``), and so the only one a project can
#: knowingly rename. The others keep canonical names in the same directory.
_PLAN_WORKFLOW_DOC_NAME: Final[str] = "PlanWorkflow"


@dataclass
class CoreDocsResult:
    """Outcome of a core-docs deploy."""

    success: bool = True
    refreshed_core: list[str] = field(default_factory=list)
    seeded_overrides: list[str] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)


def core_template_path(name: str) -> Path:
    """Absolute path to a bundled core document template.

    Args:
        name: Base name, e.g. ``"PlanWorkflow"``.
    """
    return (
        Path(__file__).resolve().parent
        / _TEMPLATES_DIR_NAME
        / _CORE_TEMPLATES_DIR_NAME
        / f"{name}{CORE_SUFFIX}"
    )


def core_reference_line(name: str, docs_dir: str = PROJECT_DOCS_DIR) -> str:
    """The line a project's override document uses to point at its core.

    A plain markdown link, NOT an ``@``-import, and the distinction was
    contested rather than assumed. ``@path`` is Claude Code's CLAUDE.md import
    syntax and it is the obvious spelling for "read this first", but this
    project's R6 prohibits it outside the resident set because ``@``-imports
    re-inline eagerly and defeat progressive disclosure. The ``at-import-census``
    check offers an allowlist escape hatch expressly limited to "a deliberately
    always-loaded file" -- which a core document is not: it is read on demand,
    when an agent is told to. Taking the hatch would have declared these files
    resident to silence a check that was right.

    Nothing is lost by the link. The ``@`` would not have been a mechanism
    here either: it auto-resolves only inside a CLAUDE.md chain, and these
    documents sit outside one, so in both spellings the forced read is a
    convention an agent follows. What actually enforces it is
    ``test_core_doc_deployment.py``, which fails if an override stops
    referencing its core -- an unverified convention being indistinguishable
    from a broken one until someone reads the file.

    The link TARGET is relative to the override document's own location
    (``<docs>/X.md`` -> ``core/X.core.md``), which R6 permits as a
    verified-relative link and which resolves in a client project regardless
    of where its repository sits, and regardless of which directory the
    project's docs tree is. Only the human-readable LABEL spells the tree out,
    which is why ``docs_dir`` is threaded here rather than read from the
    default: a label naming ``CLAUDE/`` in a project that uses ``docs/agent/``
    sends the reader to a directory that does not exist.
    """
    return (
        f"[{docs_dir}/{_CORE_DIR_BASENAME}/{name}{CORE_SUFFIX}]"
        f"({_CORE_DIR_BASENAME}/{name}{CORE_SUFFIX})"
    )


def override_seed_content(name: str, docs_dir: str = PROJECT_DOCS_DIR) -> str:
    """Initial body for a project's own (client-owned) document.

    Deliberately almost empty. It exists to make the core document reachable
    and to give project-specific guidance somewhere to go; anything more would
    be daemon content sitting in a file the daemon must never touch again.
    """
    return (
        f"# {name}\n"
        "\n"
        f"**Read first:** {core_reference_line(name, docs_dir)} — the daemon's core\n"
        "guidance for this subject, and the baseline everything below extends.\n"
        "\n"
        f"That file is DAEMON-owned: it is overwritten wholesale on every\n"
        "daemon upgrade, so never edit it and never copy its content here. A\n"
        "second copy is how the two drift apart, which is the failure this\n"
        "split exists to prevent.\n"
        "\n"
        "## Project-specific additions\n"
        "\n"
        "This file is yours. The daemon seeds it once and never modifies it\n"
        "again, so anything you add below survives every upgrade.\n"
    )


def deploy_core_docs(
    project_root: Path,
    docs_dir: str = PROJECT_DOCS_DIR,
    override_filenames: Mapping[str, str] | None = None,
    names: tuple[str, ...] = CORE_DOC_NAMES,
) -> CoreDocsResult:
    """Refresh daemon-owned core documents and seed client-owned overrides.

    Idempotent, and safe on every install and upgrade: core documents are
    overwritten unconditionally, override documents are created only when
    absent.

    ``docs_dir`` and ``override_filenames`` both exist for one reason: the
    document must land where the project's configuration POINTS. Deploying to a
    fixed ``CLAUDE/PlanWorkflow.md`` while ``plan_workflow.workflow_docs`` names
    something else recreates the defect this module was written to fix, with an
    extra step -- the file exists, just never where the reader was sent. It also
    scatters markdown into a directory ``markdown_organization`` would refuse a
    write to, since that handler derives the allowed agent tree from the same
    configuration.

    The precedent is ``bootstrap_plan_workflow``'s ``plan_dir_name``, whose
    docstring says it MUST be passed the configured value "so the bootstrap
    honours a project that tracks plans elsewhere (single source of truth)". A
    second hardcoded directory is how the two drift apart.

    Args:
        project_root: Absolute path to the project root.
        docs_dir: Agent-facing docs directory, relative to ``project_root``.
            Callers that have the project's config MUST pass the configured
            value; the default is for callers that genuinely have none.
        override_filenames: Per-document override filename, keyed by core-doc
            name, for a project that has renamed one. Only documents with a
            config key of their own can be renamed knowingly, so an absent
            entry means the canonical ``<name>.md``.
        names: Which core documents to deploy. Defaults to all of them;
            :func:`deploy_core_docs_if_enabled` narrows it to the ones whose
            guidance this project actually has switched on.

    Returns:
        CoreDocsResult naming what was refreshed and what was seeded.
    """
    result = CoreDocsResult()

    docs_path = project_root / docs_dir
    core_path = docs_path / _CORE_DIR_BASENAME

    # Whether the docs tree already existed decides whether we may set its
    # mode, so it has to be answered BEFORE the mkdir that would create it.
    # A directory the project already had is the project's business -- one that
    # deliberately locked its docs tree down should not find it quietly widened
    # by an upgrade.
    docs_existed = docs_path.is_dir()

    core_path.mkdir(parents=True, exist_ok=True)
    core_path.chmod(_DIR_MODE)
    if not docs_existed:
        # `CLAUDE/` is created as a SIDE EFFECT of `parents=True` above, so it
        # silently takes the umask while its child gets an explicit mode. The
        # documents a client actually reads and edits are the overrides living
        # here, so leaving this at 0700 makes exactly the wrong half
        # unreadable -- and the symptom ("the documents are not there") points
        # away from the cause.
        docs_path.chmod(_DIR_MODE)

    for name in names:
        template = core_template_path(name)
        if not template.is_file():
            # A packaging defect, not a client problem: the bundle shipped
            # without a template its own manifest names. Reported at ERROR and
            # in the messages, but it does NOT fail the deploy -- aborting here
            # would take the remaining documents down with it, trading working
            # deployment for one missing file.
            #
            # Nothing is being hidden by that choice: the case is caught at
            # BUILD time by test_core_docs.py's manifest-completeness check,
            # which is where a packaging defect belongs rather than in a
            # client's install output.
            result.messages.append(f"Core template missing from the bundle: {template.name}")
            logger.error("Core doc template not found: %s", template)
            continue

        _refresh_core_doc(template, core_path, name, docs_dir, result)
        _seed_override_doc(
            docs_path,
            name,
            docs_dir,
            (override_filenames or {}).get(name, f"{name}.md"),
            result,
        )
        _report_left_behind(project_root, name, docs_dir, result)

    return result


def _report_left_behind(
    project_root: Path, name: str, docs_dir: str, result: CoreDocsResult
) -> None:
    """Name a core document at the default place when the project deploys to another one.

    No deploy refreshes it any more, so it goes stale and says so nowhere (GitHub #892).
    It is a tracked file of the project, so it is named here and removed by the project.
    """
    if PurePosixPath(docs_dir) == PurePosixPath(PROJECT_DOCS_DIR):
        return
    left = f"{CORE_DOCS_DIR}/{name}{CORE_SUFFIX}"
    if (project_root / left).is_file():
        result.messages.append(
            f"{left} is left behind by an earlier deploy and is not refreshed: remove it, and "
            f"point any document that names it at {docs_dir}/{_CORE_DIR_BASENAME}/{name}{CORE_SUFFIX}"
        )


def deploy_core_docs_if_enabled(project_root: Path, config_path: Path) -> CoreDocsResult:
    """Deploy each core document iff the guidance naming it is active (SSoT).

    The single deployment decision site, mirroring
    ``deploy_plan_workflow_if_enabled`` — so what lands on disk can never drift
    from the config the daemon actually reads.

    Deliberately NOT hung off the plan-workflow bootstrap, which is where this
    started and where it was wrong: ``plan_workflow.enabled`` is opt-in and
    defaults to False, so a stock install deployed nothing at all while
    ``worktree_file_copy`` — a safety handler in the default profile — went on
    naming ``CLAUDE/Worktree.md`` in its rule text. That fixed one client and
    left the class untouched.

    Both halves of the path come from config for the same reason (see
    :func:`deploy_core_docs`): the document must land where the reader is sent.

    Args:
        project_root: Absolute path to the project root.
        config_path: Path to the project's ``hooks-daemon.yaml``. A missing
            file yields the model defaults rather than an error, so a first
            install works.

    Returns:
        CoreDocsResult naming what was refreshed and what was seeded.
    """
    config = Config.load_or_default(config_path)
    names = tuple(doc.name for doc in CORE_DOCS if doc.is_named_by_active_guidance(config))
    if not names:
        result = CoreDocsResult()
        result.messages.append("No core documents enabled in config (deployment skipped)")
        return result

    workflow_docs = PurePosixPath(config.plan_workflow.workflow_docs)
    return deploy_core_docs(
        project_root,
        str(workflow_docs.parent),
        {_PLAN_WORKFLOW_DOC_NAME: workflow_docs.name},
        names,
    )


def _refresh_core_doc(
    template: Path, core_dir: Path, name: str, docs_dir: str, result: CoreDocsResult
) -> None:
    """Copy the bundled core document over any existing one.

    Daemon-owned, so this overwrites without asking -- the same contract as
    ``mkplan.bash``. It is what lets an upstream correction reach an install
    that was set up long ago.
    """
    target = core_dir / f"{name}{CORE_SUFFIX}"
    shutil.copy2(template, target)
    target.chmod(_DOC_MODE)
    result.refreshed_core.append(target.name)
    result.messages.append(
        f"Refreshed {docs_dir}/{_CORE_DIR_BASENAME}/{target.name} (daemon-owned)"
    )


def _seed_override_doc(
    docs_path: Path, name: str, docs_dir: str, filename: str, result: CoreDocsResult
) -> None:
    """Create the project's own document, only when it does not exist.

    Client-owned. An existing file is left completely alone -- including one a
    project wrote itself before the daemon ever shipped a core version, which
    is the case that makes an unconditional write unacceptable.
    """
    target = docs_path / filename
    if target.exists():
        result.messages.append(f"{docs_dir}/{target.name} already exists (kept)")
        return

    target.write_text(override_seed_content(name, docs_dir), encoding="utf-8")
    target.chmod(_DOC_MODE)
    result.seeded_overrides.append(target.name)
    result.messages.append(f"Created {docs_dir}/{target.name} (yours -- customise freely)")
