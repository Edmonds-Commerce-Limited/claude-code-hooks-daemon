"""Generic agent-asset install subsystem (Plan 00279).

The daemon ships agent definitions into a client project's flat
``.claude/agents/`` namespace. This module is the single registry and
lifecycle engine for those assets: per-agent metadata (namespaced name,
semantic version, the config key that gates deployment), a version/md5 ledger
covering EVERY shipped revision, a classification helper
(absent | current | outdated | customised), and the deploy/remove engine.

Ownership contract (Plan 00279 Decisions 1 and 2):

- A deployed file whose content md5 matches ANY shipped revision is PRISTINE:
  the current revision is kept, an older one is overwritten on upgrade.
- A file matching NO shipped revision is CUSTOMISED and is NEVER touched — a
  loud warning names the file instead. Hacking on daemon-owned agents is
  strongly discouraged: copy the file to a new name of your own and edit that.
- The daemon never silently deletes from ``.claude/agents/``. When an agent's
  gating config is disabled while the file is present, the sync produces a
  removal ADVISORY naming ``hooks-daemon agents remove <name>``; only that
  explicit CLI command removes, and only a pristine file.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

logger = logging.getLogger(__name__)

#: Directory (relative to this package's ``install/`` module) holding the
#: bundled agent definitions — the single source of truth for shipped content.
_AGENTS_TEMPLATE_DIR_PARTS: Final[tuple[str, str]] = ("templates", "agents")

#: Client-project-relative location Claude Code resolves agent definitions
#: from. A FLAT namespace the client owns — daemon-deployed agents are
#: ``hooks-daemon-`` prefixed so they cannot collide with a client's own.
AGENTS_DIR_PARTS: Final[tuple[str, str]] = (".claude", "agents")

#: Marker line embedded in every shipped agent so the deployed file itself
#: names the revision it came from.
AGENT_VERSION_MARKER_PREFIX: Final[str] = "<!-- hooks-daemon-agent-version:"

#: Marker line a project-owned, tuned copy of a shipped agent carries, naming the
#: shipped agent and the version it started from. It replaces the copy's
#: ``hooks-daemon-agent-version`` line: the copy is the project's, so the only
#: version it can honestly claim is the one it was derived from.
DERIVED_FROM_MARKER_PREFIX: Final[str] = "<!-- hooks-daemon-derived-from:"
_DERIVED_FROM_PATTERN: Final[re.Pattern[str]] = re.compile(
    re.escape(DERIVED_FROM_MARKER_PREFIX)
    + r"\s+(?P<origin>[\w-]+)\s+(?P<version>\d+(?:\.\d+)*)\s*-->"
)

#: Owner rw, group/other r — a definition that is read, never executed.
_AGENT_FILE_MODE: Final[int] = 0o644

DEDUPE_AGENT_NAME: Final[str] = "hooks-daemon-plan-dedupe-scout"
OPUS_SECURITY_AGENT_NAME: Final[str] = "hooks-daemon-opus-security"
DOCS_QA_AGENT_NAME: Final[str] = "hooks-daemon-docs-qa"
FACT_CHECKER_AGENT_NAME: Final[str] = "hooks-daemon-plan-fact-checker"
#: Plan 00620's reviewer; equal to ``core.branch_reject.REVIEWER_AGENT_TYPE`` (a test pins it).
BRANCH_REJECT_REVIEWER_AGENT_NAME: Final[str] = "hooks-daemon-branch-reject-reviewer"
#: Plan 00637's vote-3 decider; equal to ``core.branch_reject_markers.DECIDER_AGENT_TYPE``.
BRANCH_REJECT_DECIDER_AGENT_NAME: Final[str] = "hooks-daemon-branch-reject-decider"
#: Issue #608's scratch reviewer; equal to ``core.scratch_review_markers.REVIEWER_AGENT_TYPE``.
SCRATCH_SWEEP_REVIEWER_AGENT_NAME: Final[str] = "hooks-daemon-scratch-sweep-reviewer"

#: Shown where a gating key is expected, for an agent no config key gates.
_UNGATED: Final[str] = "always (no config key gates it)"

#: Handler whose ``enabled`` flag gates the fact-checker agent: the feed is what
#: asks the session to dispatch it.
_FACT_CHECK_FEED_EVENT: Final[str] = "post_tool_use"
_FACT_CHECK_FEED_HANDLER: Final[str] = "plan_fact_check_feed"

_MD_SUFFIX: Final[str] = ".md"

#: How a project removes a deployed agent — quoted in every removal advisory
#: so the reader gets the exact command, never a hunt.
_REMOVE_COMMAND_TEMPLATE: Final[str] = "hooks-daemon agents remove {name}"


class AgentAssetState(Enum):
    """Classification of the deployed copy of one shipped agent."""

    ABSENT = "absent"
    CURRENT = "current"
    OUTDATED = "outdated"
    CUSTOMISED = "customised"


class AgentAction(Enum):
    """What the engine did (or advises) for one agent."""

    DEPLOYED = "deployed"
    UPDATED = "updated"
    KEPT_CURRENT = "kept-current"
    CUSTOMISED_WARNING = "customised-warning"
    REMOVAL_ADVISED = "removal-advised"
    SKIPPED_DISABLED = "skipped-disabled"
    REMOVED = "removed"
    REFUSED_CUSTOMISED = "refused-customised"
    ALREADY_ABSENT = "already-absent"


@dataclass(frozen=True)
class AgentAssetSpec:
    """Metadata for one daemon-shipped agent definition.

    Attributes:
        name: Namespaced (``hooks-daemon-*``) agent name; the bundled and
            deployed filename is ``<name>.md``.
        version: Semantic version of the CURRENT bundled content.
        md5: Content md5 of the CURRENT bundled file, DECLARED here rather than
            computed from it. That distinction is the whole point (Plan 00378):
            while ``ledger()`` derived this value from the same file the test
            compared it against, the check read ``content_md5(file) ==
            content_md5(file)`` and could never fail — and four template
            revisions shipped unledgered because nothing ever objected. A
            declared digest is a witness: change the file without changing it
            here and QA fails.
        gating_config_key: Dotted config key (for messages) that gates
            deployment of this agent.
        is_enabled: Reads the gating key from a loaded :class:`Config`.
        historic_versions: ``(label, md5)`` pairs for every PREVIOUSLY shipped
            revision. Membership makes an on-disk file provably pristine, so
            an upgrade may overwrite it; anything outside the set is
            customised and never touched.
    """

    name: str
    version: str
    md5: str
    gating_config_key: str
    is_enabled: Callable[[Config], bool]
    historic_versions: tuple[tuple[str, str], ...] = ()

    @property
    def historic_md5s(self) -> tuple[str, ...]:
        """The md5 digests of every previously shipped revision."""
        return tuple(md5 for _label, md5 in self.historic_versions)


@dataclass(frozen=True)
class AgentActionResult:
    """Outcome for one agent from a deploy/remove/sync operation."""

    name: str
    action: AgentAction
    message: str


@dataclass
class AgentSyncReport:
    """Aggregate outcome of a config-driven sync across every shipped agent."""

    results: list[AgentActionResult] = field(default_factory=list)

    @property
    def messages(self) -> list[str]:
        """Every per-agent message, in registry order."""
        return [result.message for result in self.results]


def _plan_workflow_enabled(config: Config) -> bool:
    return config.plan_workflow.enabled


def _opus_security_enabled(config: Config) -> bool:
    return config.agents.opus_security.enabled


def _docs_qa_agent_enabled(config: Config) -> bool:
    return config.agents.docs_qa.enabled


def _fact_check_feed_enabled(config: Config) -> bool:
    # The feed ships disabled, but an absent entry resolves to HandlerConfig's
    # default of enabled, so the entry must be present to count as opted in.
    if _FACT_CHECK_FEED_HANDLER not in getattr(config.handlers, _FACT_CHECK_FEED_EVENT):
        return False
    return config.get_handler_config(_FACT_CHECK_FEED_EVENT, _FACT_CHECK_FEED_HANDLER).enabled


def _always_enabled(_config: Config) -> bool:
    # The removal vote and the reviewed scratch clearing are unconditional, so the
    # reviewers they dispatch are deployed everywhere; a flag gating only the agent
    # would just break the route.
    return True


# Historic dedupe-scout revisions, harvested from this repository's git
# history (every blob the template ever shipped as, including the pre-marker
# content current at the time this subsystem was introduced). Without these,
# a pristine existing install would be classified customised and never
# upgraded again.
_DEDUPE_HISTORIC_VERSIONS: Final[tuple[tuple[str, str], ...]] = (
    ("pre-1.1.0", "550b1e034bc8b7d0a3ae1ea8cf12dfa6"),
    ("legacy-4", "8b5f66621c986cb926720ccddabb8fc8"),
    ("legacy-3", "892b875cafe304bb4fd52dd1ab1e6cd3"),
    ("legacy-2", "b65355647e0783576a33c1518307c2f1"),
    ("legacy-1", "a590da6b9f2d03e877856e6b9b56a0bd"),
    # Plan 00378 backfill. Both shipped and neither was recorded, because the
    # guard that should have caught it compared the file with itself. Labelled
    # by the commit that shipped them so the claim stays checkable.
    ("shipped-daa73a3c", "0bff2001a0aa282b98c455db1a33ab0f"),
    ("shipped-06077503", "19551a26c2fdffc2f00bab3b56ecf7bf"),
    ("1.1.0", "cf623ccc04ab29ba47886c73dded893e"),
)

#: Historic opus-security revisions. v1.0.0 enumerated its trigger vocabulary
#: in the frontmatter description, which Claude Code surfaces into the CALLING
#: agent's context — contaminating the very context this agent exists to keep
#: clean. Ledgered so a pristine v1.0.0 deployment upgrades rather than being
#: frozen as customised.
_OPUS_SECURITY_HISTORIC_VERSIONS: Final[tuple[tuple[str, str], ...]] = (
    ("1.0.0", "9724c2afde95dd7f33a2e53a40849c1b"),
    # Plan 00378 backfill: shipped by 86e4ab319, never recorded.
    ("shipped-86e4ab319", "c300a7ed8e89860ee908e1a6d67363d4"),
)

#: Historic docs-qa revisions. v1.0.0 instructed writing a report file to
#: `untracked/reports/` unconditionally, conflicted with report-file harness
#: policy, and lacked the live-vs-historical boundary guidance (Plan 00284
#: Task 3.3 T3/T4). Ledgered so a pristine v1.0.0 deployment upgrades rather
#: than being frozen as customised.
_DOCS_QA_HISTORIC_VERSIONS: Final[tuple[tuple[str, str], ...]] = (
    ("1.0.0", "98d4c311daada8526412c9d30433716f"),
    # Plan 00378 backfill: shipped by 129aee179, never recorded. This is the
    # revision that surfaced the whole defect — the daemon's own repository had
    # it deployed and was told it had been hand-edited.
    ("shipped-129aee179", "5185213319135de58988d4406569a250"),
)

#: Declared md5 of each CURRENT bundled template. Data, not a computation:
#: deriving these from the files they guard is exactly the defect Plan 00378
#: fixes. Update alongside any template edit — QA fails loudly otherwise.
_DEDUPE_MD5: Final[str] = "3b732f40fe276a8d6ac65ebba2d3f615"
_OPUS_SECURITY_MD5: Final[str] = "63f8d6aac7a46a6bbbf2fab643d9df6e"
_DOCS_QA_MD5: Final[str] = "30a36b6ce0ce8bbe856dd3f4966a2b5d"
_FACT_CHECKER_MD5: Final[str] = "c577ce77caa72314df4b6724b673ed46"
_BRANCH_REJECT_REVIEWER_MD5: Final[str] = "348cdf56abd0577b3dae54bace17cfaa"
_BRANCH_REJECT_DECIDER_MD5: Final[str] = "ff0f0df91cabdb2bac536583059856b5"
_SCRATCH_SWEEP_REVIEWER_MD5: Final[str] = "d845cc8d868af4748ee3b55fb3cc39b9"

#: v1.0.0 told the reviewer its verdict came with a recovery bundle the daemon writes
#: and verifies; the bundles were removed (Plan 00637 Phase 4). Ledgered so a pristine
#: v1.0.0 deployment upgrades rather than being frozen as customised.
_BRANCH_REJECT_REVIEWER_HISTORIC_VERSIONS: Final[tuple[tuple[str, str], ...]] = (
    ("1.0.0", "a3705a4bff9b2f5fa00a797e563ac5dd"),
    ("1.0.0", "d7929bf3ed92f704c3d4802cc187ec30"),
    ("1.1.0", "7c1297abf71795ae45b5d6a2d83a0ed4"),
    ("shipped-2c9ad55f6", "fb8858cbcb36b5b799dc858b03318221"),
    ("1.2.1", "7dd8e35d8ae7097b098e095b5360954a"),
)

#: The decider revision shipped before the bundle and two-reviewer wording was removed.
_BRANCH_REJECT_DECIDER_HISTORIC_VERSIONS: Final[tuple[tuple[str, str], ...]] = (
    ("shipped-123c75d05", "4f319067219be507b048c55d8be1061a"),
    ("1.0.1", "d259f49b3ad3f2f6415288482398066b"),
    ("shipped-e77be81c2", "f7a991116dbe027c3e9c20e95c82f713"),
)

#: v1.0.0 told a project to copy the agent to a name of its own, but the feed
#: never dispatched that copy and nothing recorded which version it came from.
_FACT_CHECKER_HISTORIC_VERSIONS: Final[tuple[tuple[str, str], ...]] = (
    ("1.0.0", "67f6a215896282d743f7bc1c937ee5a5"),
)

SHIPPED_AGENTS: Final[tuple[AgentAssetSpec, ...]] = (
    AgentAssetSpec(
        name=DEDUPE_AGENT_NAME,
        version="1.2.0",
        md5=_DEDUPE_MD5,
        gating_config_key="plan_workflow.enabled",
        is_enabled=_plan_workflow_enabled,
        historic_versions=_DEDUPE_HISTORIC_VERSIONS,
    ),
    AgentAssetSpec(
        name=OPUS_SECURITY_AGENT_NAME,
        version="1.1.0",
        md5=_OPUS_SECURITY_MD5,
        gating_config_key="agents.opus_security.enabled",
        is_enabled=_opus_security_enabled,
        historic_versions=_OPUS_SECURITY_HISTORIC_VERSIONS,
    ),
    AgentAssetSpec(
        name=DOCS_QA_AGENT_NAME,
        version="1.1.0",
        md5=_DOCS_QA_MD5,
        gating_config_key="agents.docs_qa.enabled",
        is_enabled=_docs_qa_agent_enabled,
        historic_versions=_DOCS_QA_HISTORIC_VERSIONS,
    ),
    AgentAssetSpec(
        name=FACT_CHECKER_AGENT_NAME,
        version="1.1.0",
        md5=_FACT_CHECKER_MD5,
        gating_config_key="handlers.post_tool_use.plan_fact_check_feed.enabled",
        is_enabled=_fact_check_feed_enabled,
        historic_versions=_FACT_CHECKER_HISTORIC_VERSIONS,
    ),
    AgentAssetSpec(
        name=BRANCH_REJECT_REVIEWER_AGENT_NAME,
        version="1.2.1",
        md5=_BRANCH_REJECT_REVIEWER_MD5,
        gating_config_key=_UNGATED,
        is_enabled=_always_enabled,
        historic_versions=_BRANCH_REJECT_REVIEWER_HISTORIC_VERSIONS,
    ),
    AgentAssetSpec(
        name=BRANCH_REJECT_DECIDER_AGENT_NAME,
        version="1.1.0",
        md5=_BRANCH_REJECT_DECIDER_MD5,
        gating_config_key=_UNGATED,
        is_enabled=_always_enabled,
        historic_versions=_BRANCH_REJECT_DECIDER_HISTORIC_VERSIONS,
    ),
    AgentAssetSpec(
        name=SCRATCH_SWEEP_REVIEWER_AGENT_NAME,
        version="1.0.0",
        md5=_SCRATCH_SWEEP_REVIEWER_MD5,
        gating_config_key=_UNGATED,
        is_enabled=_always_enabled,
    ),
)


def spec_by_name(name: str) -> AgentAssetSpec:
    """Return the shipped spec for ``name``.

    Raises:
        KeyError: If no shipped agent carries that name.
    """
    for spec in SHIPPED_AGENTS:
        if spec.name == name:
            return spec
    raise KeyError(f"No daemon-shipped agent named {name!r}")


def agents_source_dir() -> Path:
    """Absolute path to the bundled agent-definitions directory."""
    return Path(__file__).resolve().parent.joinpath(*_AGENTS_TEMPLATE_DIR_PARTS)


def spec_source_path(spec: AgentAssetSpec) -> Path:
    """Absolute path to the bundled definition file for ``spec``."""
    return agents_source_dir() / f"{spec.name}{_MD_SUFFIX}"


def deployed_agent_path(spec: AgentAssetSpec, project_root: Path) -> Path:
    """Where ``spec`` deploys inside a client project."""
    return project_root.joinpath(*AGENTS_DIR_PARTS) / f"{spec.name}{_MD_SUFFIX}"


def content_md5(text: str) -> str:
    """MD5 of agent content — identity fingerprint only, not cryptographic."""
    # SECURITY: md5 used as a content-identity fingerprint for pristine-vs-
    # customised classification, never for security (usedforsecurity=False).
    return hashlib.md5(text.encode("utf-8"), usedforsecurity=False).hexdigest()


def ledger() -> dict[str, dict[str, str]]:
    """Agent → version → content md5, covering EVERY shipped revision.

    Both the current and historic entries are DECLARED on the spec. The current
    one used to be computed from the bundled file, which made the test guarding
    it compare a value with itself (Plan 00378); a consumer of a self-derived
    ledger can never detect an unrecorded edit, because the ledger silently
    agrees with whatever is on disk.
    """
    book: dict[str, dict[str, str]] = {}
    for spec in SHIPPED_AGENTS:
        entries = {spec.version: spec.md5}
        entries.update(dict(spec.historic_versions))
        book[spec.name] = entries
    return book


def unpinned_agents() -> list[str]:
    """Names of shipped agents whose DECLARED md5 disagrees with their file.

    The real guard behind Plan 00378, extracted as a function so it can be
    watched FAILING rather than only passing. Its predecessor lived inline in a
    test, compared ``content_md5(file)`` with ``content_md5(file)``, and was
    cited as coverage for four releases while four template revisions shipped
    unrecorded.

    Returns:
        Empty when every declaration matches; otherwise the offending names.
        A non-empty result means a template was edited without its md5 being
        updated, so the edit would ship unledgered and freeze every deployment
        made from it.
    """
    return [
        spec.name
        for spec in SHIPPED_AGENTS
        if spec.md5 != content_md5(spec_source_path(spec).read_text())
    ]


def classify_agent(spec: AgentAssetSpec, project_root: Path) -> AgentAssetState:
    """Classify the deployed copy of ``spec`` in ``project_root``."""
    target = deployed_agent_path(spec, project_root)
    if not target.is_file():
        return AgentAssetState.ABSENT
    deployed_md5 = content_md5(target.read_text())
    if deployed_md5 == content_md5(spec_source_path(spec).read_text()):
        return AgentAssetState.CURRENT
    if deployed_md5 in spec.historic_md5s:
        return AgentAssetState.OUTDATED
    return AgentAssetState.CUSTOMISED


@dataclass(frozen=True)
class DerivedAgent:
    """A project-owned copy of a shipped agent, tuned for the project.

    Attributes:
        path: The tuned copy under ``.claude/agents/``.
        origin: The shipped agent the copy started from.
        derived_version: The shipped version the copy records it started from.
    """

    path: Path
    origin: AgentAssetSpec
    derived_version: str

    @property
    def is_stale(self) -> bool:
        """True when the shipped agent has moved past the version the copy started from."""
        return _version_key(self.origin.version) > _version_key(self.derived_version)


def derived_from_marker(spec: AgentAssetSpec) -> str:
    """The marker line a tuned copy of ``spec`` carries, naming the version it started from."""
    return f"{DERIVED_FROM_MARKER_PREFIX} {spec.name} {spec.version} -->"


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def stale_derived_agents(
    project_root: Path, specs: tuple[AgentAssetSpec, ...] = SHIPPED_AGENTS
) -> list[DerivedAgent]:
    """Tuned copies in ``project_root`` whose shipped origin has a newer version.

    Presence is the signal: a file counts only when it carries the
    derived-from marker naming one of ``specs`` with a well-formed version.
    Anything else in ``.claude/agents/`` is the project's own and is ignored.
    """
    agents_dir = project_root.joinpath(*AGENTS_DIR_PARTS)
    if not agents_dir.is_dir():
        return []
    by_name = {spec.name: spec for spec in specs}
    stale: list[DerivedAgent] = []
    for path in sorted(agents_dir.glob(f"*{_MD_SUFFIX}")):
        try:
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            log_and_continue(
                logger,
                exc,
                reason=f"{path} in the project's agents directory is unreadable; "
                "skipping it so one bad entry cannot cost the drift report",
            )
            continue
        match = _DERIVED_FROM_PATTERN.search(text)
        if match is None or match.group("origin") not in by_name:
            continue
        derived = DerivedAgent(
            path=path, origin=by_name[match.group("origin")], derived_version=match.group("version")
        )
        if derived.is_stale:
            stale.append(derived)
    return stale


def _customised_warning(spec: AgentAssetSpec, target: Path) -> str:
    return (
        f"WARNING: {target} does not match any revision the daemon ever shipped "
        f"— it has been CUSTOMISED locally, so the daemon will NOT touch it "
        f"(the current shipped revision is v{spec.version}). Hacking on "
        f"daemon-owned agents is strongly discouraged: your edits are invisible "
        f"to upgrades and prompt fixes will never reach this file. Copy it to a "
        f"name of your own (dropping the 'hooks-daemon-' prefix) and edit that "
        f"copy. To DISCARD the local edits and restore the shipped revision, "
        f"run 'hooks-daemon agents install {spec.name} --force'. A plain "
        f"install refuses on purpose, so a bulk refresh can never clobber your "
        f"work — only naming the agent AND passing --force overwrites it."
    )


def deploy_agent(
    spec: AgentAssetSpec, project_root: Path, *, force: bool = False
) -> AgentActionResult:
    """Deploy/refresh one agent, honouring the never-clobber-customised rule.

    ``force`` is the single, explicit escape from that rule (Plan 00377 N4).
    It defaults to False so every IMPLICIT path — the bulk
    :func:`sync_agents` refresh an upgrade runs — keeps refusing, which is the
    protection worth having. Only a caller that named one agent AND asked to
    overwrite gets to discard local edits, and the result says that it did.

    Without it the refusal had no exit at all: the warning it printed advised
    running ``agents install <name>``, which is the invocation that produced
    the warning.
    """
    state = classify_agent(spec, project_root)
    target = deployed_agent_path(spec, project_root)
    if state is AgentAssetState.CURRENT:
        return AgentActionResult(
            name=spec.name,
            action=AgentAction.KEPT_CURRENT,
            message=f"{spec.name} already at v{spec.version} (kept)",
        )
    if state is AgentAssetState.CUSTOMISED and not force:
        message = _customised_warning(spec, target)
        logger.warning(message)
        return AgentActionResult(
            name=spec.name, action=AgentAction.CUSTOMISED_WARNING, message=message
        )

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(spec_source_path(spec).read_text())
    target.chmod(_AGENT_FILE_MODE)
    if state is AgentAssetState.CUSTOMISED:
        action = AgentAction.UPDATED
        message = (
            f"Restored {spec.name} to v{spec.version} — a CUSTOMISED local copy "
            f"was discarded because --force was given"
        )
    elif state is AgentAssetState.OUTDATED:
        action = AgentAction.UPDATED
        message = f"Updated {spec.name} to v{spec.version} (previous shipped revision replaced)"
    else:
        action = AgentAction.DEPLOYED
        message = f"Deployed {spec.name} v{spec.version} to {target}"
    logger.info(message)
    return AgentActionResult(name=spec.name, action=action, message=message)


def remove_agent(spec: AgentAssetSpec, project_root: Path) -> AgentActionResult:
    """Remove a deployed agent — refuses a customised file, never guesses."""
    state = classify_agent(spec, project_root)
    target = deployed_agent_path(spec, project_root)
    if state is AgentAssetState.ABSENT:
        return AgentActionResult(
            name=spec.name,
            action=AgentAction.ALREADY_ABSENT,
            message=f"{spec.name} is not deployed (nothing to remove)",
        )
    if state is AgentAssetState.CUSTOMISED:
        message = (
            f"REFUSED to remove {target}: its content matches no revision the "
            f"daemon ever shipped, so it holds local customisation the daemon "
            f"must not destroy. Remove the file manually if you are certain."
        )
        logger.warning(message)
        return AgentActionResult(
            name=spec.name, action=AgentAction.REFUSED_CUSTOMISED, message=message
        )
    target.unlink()
    message = f"Removed {target} (pristine shipped revision)"
    logger.info(message)
    return AgentActionResult(name=spec.name, action=AgentAction.REMOVED, message=message)


def sync_agents(project_root: Path, config: Config) -> AgentSyncReport:
    """Config-driven lifecycle pass over every shipped agent.

    Enabled + absent/outdated ⇒ deploy/update; enabled + current ⇒ keep;
    enabled + customised ⇒ loud warning, never clobbered. Disabled + present ⇒
    removal ADVISORY naming the CLI command (never a silent delete); disabled +
    absent ⇒ skipped.
    """
    report = AgentSyncReport()
    for spec in SHIPPED_AGENTS:
        if spec.is_enabled(config):
            report.results.append(deploy_agent(spec, project_root))
            continue
        state = classify_agent(spec, project_root)
        if state is AgentAssetState.ABSENT:
            report.results.append(
                AgentActionResult(
                    name=spec.name,
                    action=AgentAction.SKIPPED_DISABLED,
                    message=(f"{spec.name} not deployed ({spec.gating_config_key} is disabled)"),
                )
            )
            continue
        remove_command = _REMOVE_COMMAND_TEMPLATE.format(name=spec.name)
        message = (
            f"{spec.name} is deployed but its gating config "
            f"({spec.gating_config_key}) is disabled. The daemon never deletes "
            f"agents itself — run '{remove_command}' to remove it, or re-enable "
            f"the config key to keep it maintained."
        )
        logger.warning(message)
        report.results.append(
            AgentActionResult(name=spec.name, action=AgentAction.REMOVAL_ADVISED, message=message)
        )
    return report


def deploy_agents_if_enabled(
    project_root: Path, config_path: Path, config: Config | None = None
) -> AgentSyncReport:
    """Load config (defaults when absent) and run the lifecycle sync.

    The single decision site for daemon-start and CLI-driven agent deployment,
    mirroring ``deploy_plan_workflow_if_enabled``. A caller that already holds
    the config loaded from ``config_path`` passes it, so the file is not read
    a second time.
    """
    if config is None:
        config = Config.load_or_default(config_path)
    return sync_agents(project_root, config)
