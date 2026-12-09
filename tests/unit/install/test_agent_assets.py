"""Tests for the generic agent-asset install subsystem (Plan 00279).

TDD RED phase for ``install/agent_assets.py``: the registry of daemon-shipped
agents, the version/md5 ledger, the classification helper
(absent | current | outdated | customised), the deploy/remove engine, and the
config-driven sync entry point.
"""

from dataclasses import replace
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.core.branch_reject import (
    REVIEWER_AGENT_TYPE,
    VERDICT_BLOCK_END,
    VERDICT_BLOCK_START,
)
from claude_code_hooks_daemon.install import agent_assets
from claude_code_hooks_daemon.install.agent_assets import (
    AGENT_VERSION_MARKER_PREFIX,
    AGENTS_DIR_PARTS,
    BRANCH_REJECT_DECIDER_AGENT_NAME,
    BRANCH_REJECT_REVIEWER_AGENT_NAME,
    DEDUPE_AGENT_NAME,
    DOCS_QA_AGENT_NAME,
    FACT_CHECKER_AGENT_NAME,
    OPUS_SECURITY_AGENT_NAME,
    SCRATCH_SWEEP_REVIEWER_AGENT_NAME,
    SHIPPED_AGENTS,
    AgentAction,
    AgentAssetSpec,
    AgentAssetState,
    classify_agent,
    content_md5,
    deploy_agent,
    deploy_agents_if_enabled,
    deployed_agent_path,
    ledger,
    remove_agent,
    spec_by_name,
    spec_source_path,
    sync_agents,
)

#: Content md5 of the first shipped opus-security revision. Pinned here so the
#: ledger entry that keeps such a deployment upgradeable cannot be dropped.
_OPUS_SECURITY_V1_MD5 = "9724c2afde95dd7f33a2e53a40849c1b"


def _spec(name: str) -> AgentAssetSpec:
    return spec_by_name(name)


def _enabled_config(**kwargs: object) -> Config:
    """Config with plan_workflow + opus-security + docs-qa agents + fact-check feed enabled."""
    return Config.model_validate(
        {
            "plan_workflow": {"enabled": True},
            "handlers": {"post_tool_use": {"plan_fact_check_feed": {"enabled": True}}},
            "agents": {"opus_security": {"enabled": True}, "docs_qa": {"enabled": True}},
        }
    )


class TestRegistry:
    def test_registry_contains_both_first_payloads(self) -> None:
        names = {spec.name for spec in SHIPPED_AGENTS}
        assert DEDUPE_AGENT_NAME in names
        assert OPUS_SECURITY_AGENT_NAME in names
        assert DOCS_QA_AGENT_NAME in names

    def test_every_agent_name_is_namespaced(self) -> None:
        for spec in SHIPPED_AGENTS:
            assert spec.name.startswith("hooks-daemon-")

    def test_every_source_file_exists(self) -> None:
        for spec in SHIPPED_AGENTS:
            assert spec_source_path(spec).is_file()

    def test_spec_by_name_unknown_raises(self) -> None:
        with pytest.raises(KeyError):
            spec_by_name("no-such-agent")

    def test_every_source_carries_its_version_marker(self) -> None:
        for spec in SHIPPED_AGENTS:
            text = spec_source_path(spec).read_text()
            assert f"{AGENT_VERSION_MARKER_PREFIX} {spec.version} -->" in text

    def test_dedupe_agent_gated_on_plan_workflow(self) -> None:
        spec = _spec(DEDUPE_AGENT_NAME)
        assert spec.gating_config_key == "plan_workflow.enabled"
        assert spec.is_enabled(Config.model_validate({"plan_workflow": {"enabled": True}}))
        assert not spec.is_enabled(Config())

    def test_opus_security_disabled_by_default(self) -> None:
        spec = _spec(OPUS_SECURITY_AGENT_NAME)
        assert spec.gating_config_key == "agents.opus_security.enabled"
        assert not spec.is_enabled(Config())
        assert spec.is_enabled(_enabled_config())

    def test_docs_qa_agent_disabled_by_default(self) -> None:
        spec = _spec(DOCS_QA_AGENT_NAME)
        assert spec.gating_config_key == "agents.docs_qa.enabled"
        assert not spec.is_enabled(Config())
        assert spec.is_enabled(_enabled_config())

    def test_fact_checker_registered_with_declared_md5(self) -> None:
        spec = _spec(FACT_CHECKER_AGENT_NAME)
        assert FACT_CHECKER_AGENT_NAME == "hooks-daemon-plan-fact-checker"
        assert spec_source_path(spec).is_file()
        assert spec.md5 == content_md5(spec_source_path(spec).read_text())

    def test_fact_checker_gated_on_the_feed_flag(self) -> None:
        spec = _spec(FACT_CHECKER_AGENT_NAME)
        assert spec.gating_config_key == "handlers.post_tool_use.plan_fact_check_feed.enabled"
        on = Config.model_validate(
            {"handlers": {"post_tool_use": {"plan_fact_check_feed": {"enabled": True}}}}
        )
        off = Config.model_validate(
            {"handlers": {"post_tool_use": {"plan_fact_check_feed": {"enabled": False}}}}
        )
        assert spec.is_enabled(on)
        assert not spec.is_enabled(off)
        # The feed ships disabled, so an absent entry must not deploy the agent.
        assert not spec.is_enabled(Config())

    def test_fact_checker_deployed_only_when_the_feed_is_on(self, tmp_path: Path) -> None:
        spec = _spec(FACT_CHECKER_AGENT_NAME)
        off = tmp_path / "off"
        sync_agents(off, Config())
        assert not deployed_agent_path(spec, off).exists()
        on = tmp_path / "on"
        config = Config.model_validate(
            {"handlers": {"post_tool_use": {"plan_fact_check_feed": {"enabled": True}}}}
        )
        sync_agents(on, config)
        assert deployed_agent_path(spec, on).is_file()


def _frontmatter(text: str) -> dict[str, str]:
    """The ``key: value`` lines between the leading ``---`` fences."""
    lines = text.split("\n")
    assert lines[0] == "---"
    end = lines.index("---", 1)
    fields: dict[str, str] = {}
    for line in lines[1:end]:
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()
    return fields


class TestBranchRejectReviewer:
    """Plan 00620: the reviewer the no-value removal route dispatches."""

    def test_named_as_the_route_dispatches_it(self) -> None:
        assert BRANCH_REJECT_REVIEWER_AGENT_NAME == REVIEWER_AGENT_TYPE
        spec = _spec(BRANCH_REJECT_REVIEWER_AGENT_NAME)
        assert spec.md5 == content_md5(spec_source_path(spec).read_text())

    def test_frontmatter_runs_on_opus_and_cannot_write(self) -> None:
        spec = _spec(BRANCH_REJECT_REVIEWER_AGENT_NAME)
        fields = _frontmatter(spec_source_path(spec).read_text())
        assert fields["name"] == BRANCH_REJECT_REVIEWER_AGENT_NAME
        assert fields["model"] == "opus"
        tools = {tool.strip() for tool in fields["tools"].split(",")}
        assert {"Read", "Bash"} <= tools
        assert not tools & {"Write", "Edit", "NotebookEdit", "Agent", "Task"}

    def test_reply_format_lives_in_the_prompt_only(self) -> None:
        # The daemon composes the reply format into each prompt; a second copy in the
        # definition could drift from the parser and contradict it.
        text = spec_source_path(_spec(BRANCH_REJECT_REVIEWER_AGENT_NAME)).read_text()
        assert VERDICT_BLOCK_START not in text
        assert VERDICT_BLOCK_END not in text

    def test_deployed_whatever_the_config(self, tmp_path: Path) -> None:
        # The route is unconditional, so its reviewer has no flag of its own.
        spec = _spec(BRANCH_REJECT_REVIEWER_AGENT_NAME)
        assert spec.is_enabled(Config())
        sync_agents(tmp_path, Config())
        assert classify_agent(spec, tmp_path) is AgentAssetState.CURRENT


class TestLedger:
    def test_ledger_maps_agent_to_version_to_md5(self) -> None:
        book = ledger()
        for spec in SHIPPED_AGENTS:
            assert spec.name in book
            assert spec.version in book[spec.name]

    def test_declared_md5_matches_the_bundled_file(self) -> None:
        """DBF guard: editing a bundled agent without re-recording its md5 must
        fail loudly here, never ship silently.

        The md5 is DECLARED on the spec and compared against the file. Plan
        00378: the previous form read ``content_md5(file)`` on both sides of
        the ``==``, so it compared a value with itself and could not fail —
        which is how four template revisions shipped unledgered.
        """
        for spec in SHIPPED_AGENTS:
            assert spec.md5 == content_md5(
                spec_source_path(spec).read_text()
            ), f"{spec.name}: bundled content does not match the declared md5 for v{spec.version}"

    def test_the_ledger_reports_the_declared_md5_not_the_file(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``ledger()`` must not re-derive the current entry from the file.

        If it does, every consumer inherits the tautology — the declaration
        stops being load-bearing and can rot without anything noticing. Proved
        by declaring an md5 that is deliberately WRONG and asserting the ledger
        reports it: a ledger reading the file would report the file's digest.
        """
        spec = _spec(DEDUPE_AGENT_NAME)
        wrong = replace(spec, md5="0" * 32)
        monkeypatch.setattr(agent_assets, "SHIPPED_AGENTS", (wrong,))
        assert agent_assets.ledger()[spec.name][spec.version] == "0" * 32

    def test_no_shipped_agent_is_unpinned(self) -> None:
        assert agent_assets.unpinned_agents() == []

    def test_the_guard_is_observed_failing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Watch the REAL check report a wrong declaration.

        A guard nobody has seen fail is not known to work — this plan exists
        because one was cited as coverage for four releases while asserting a
        tautology. So the failure path is exercised through the same function
        QA calls, not re-stated as an inline comparison that could drift from
        it.
        """
        spec = _spec(DEDUPE_AGENT_NAME)
        monkeypatch.setattr(agent_assets, "SHIPPED_AGENTS", (replace(spec, md5="0" * 32),))
        assert agent_assets.unpinned_agents() == [spec.name]

    def test_every_shipped_agent_declares_an_md5(self) -> None:
        for spec in SHIPPED_AGENTS:
            assert len(spec.md5) == 32, f"{spec.name}: md5 must be a 32-char digest"

    def test_opus_security_agent_ledgers_its_first_shipped_revision(self) -> None:
        """The v1.0.0 content md5 must stay in the ledger after the v1.1.0
        rewrite, so an already-deployed pristine copy classifies OUTDATED
        (upgradeable) rather than CUSTOMISED (frozen forever)."""
        spec = _spec(OPUS_SECURITY_AGENT_NAME)
        assert spec.version == "1.1.0"
        assert _OPUS_SECURITY_V1_MD5 in spec.historic_md5s


class TestClassification:
    def test_absent(self, tmp_path: Path) -> None:
        spec = _spec(DEDUPE_AGENT_NAME)
        assert classify_agent(spec, tmp_path) is AgentAssetState.ABSENT

    def test_current(self, tmp_path: Path) -> None:
        spec = _spec(DEDUPE_AGENT_NAME)
        target = deployed_agent_path(spec, tmp_path)
        target.parent.mkdir(parents=True)
        target.write_text(spec_source_path(spec).read_text())
        assert classify_agent(spec, tmp_path) is AgentAssetState.CURRENT

    def test_outdated(self, tmp_path: Path) -> None:
        spec = _spec(DEDUPE_AGENT_NAME)
        target = deployed_agent_path(spec, tmp_path)
        target.parent.mkdir(parents=True)
        # Synthesise a file whose md5 equals a historic entry is impossible;
        # instead classification must key on the md5 SET, so patch a spec with
        # a known historic md5 for a controlled body.
        body = "old shipped content\n"
        patched = AgentAssetSpec(
            name=spec.name,
            version=spec.version,
            md5=spec.md5,
            gating_config_key=spec.gating_config_key,
            is_enabled=spec.is_enabled,
            historic_versions=(("legacy-1", content_md5(body)),),
        )
        target.write_text(body)
        assert classify_agent(patched, tmp_path) is AgentAssetState.OUTDATED

    def test_customised(self, tmp_path: Path) -> None:
        spec = _spec(DEDUPE_AGENT_NAME)
        target = deployed_agent_path(spec, tmp_path)
        target.parent.mkdir(parents=True)
        target.write_text("my own hacked-up agent\n")
        assert classify_agent(spec, tmp_path) is AgentAssetState.CUSTOMISED


class TestDeployAndRemove:
    def test_deploy_absent_writes_current_content(self, tmp_path: Path) -> None:
        spec = _spec(OPUS_SECURITY_AGENT_NAME)
        result = deploy_agent(spec, tmp_path)
        assert result.action is AgentAction.DEPLOYED
        assert classify_agent(spec, tmp_path) is AgentAssetState.CURRENT

    def test_deploy_current_is_kept(self, tmp_path: Path) -> None:
        spec = _spec(OPUS_SECURITY_AGENT_NAME)
        deploy_agent(spec, tmp_path)
        result = deploy_agent(spec, tmp_path)
        assert result.action is AgentAction.KEPT_CURRENT

    def test_deploy_outdated_overwrites(self, tmp_path: Path) -> None:
        body = "old shipped content\n"
        spec = _spec(OPUS_SECURITY_AGENT_NAME)
        patched = AgentAssetSpec(
            name=spec.name,
            version=spec.version,
            md5=spec.md5,
            gating_config_key=spec.gating_config_key,
            is_enabled=spec.is_enabled,
            historic_versions=(("legacy-1", content_md5(body)),),
        )
        target = deployed_agent_path(spec, tmp_path)
        target.parent.mkdir(parents=True)
        target.write_text(body)
        result = deploy_agent(patched, tmp_path)
        assert result.action is AgentAction.UPDATED
        assert classify_agent(spec, tmp_path) is AgentAssetState.CURRENT

    def test_deploy_never_clobbers_customised(self, tmp_path: Path) -> None:
        spec = _spec(OPUS_SECURITY_AGENT_NAME)
        target = deployed_agent_path(spec, tmp_path)
        target.parent.mkdir(parents=True)
        custom_body = "my own hacked-up agent\n"
        target.write_text(custom_body)
        result = deploy_agent(spec, tmp_path)
        assert result.action is AgentAction.CUSTOMISED_WARNING
        assert target.read_text() == custom_body
        assert spec.name in result.message
        assert "customis" in result.message.lower()
        assert "discouraged" in result.message.lower()

    def test_the_warning_names_an_escape_that_actually_works(self, tmp_path: Path) -> None:
        """Plan 00377 N4: it used to recommend the command that just refused.

        The advice was "restore this file with `agents install <name>`" — which
        is the invocation that produced the warning, so following it verbatim
        fails again. A remediation that loops is worse than none: it reads as
        actionable and costs a retry to disprove.
        """
        spec = _spec(OPUS_SECURITY_AGENT_NAME)
        target = deployed_agent_path(spec, tmp_path)
        target.parent.mkdir(parents=True)
        target.write_text("my own hacked-up agent\n")
        message = deploy_agent(spec, tmp_path).message
        assert "--force" in message

    def test_force_overwrites_a_customised_file(self, tmp_path: Path) -> None:
        """Explicit opt-in is the one thing that may clobber local edits."""
        spec = _spec(OPUS_SECURITY_AGENT_NAME)
        target = deployed_agent_path(spec, tmp_path)
        target.parent.mkdir(parents=True)
        target.write_text("my own hacked-up agent\n")
        result = deploy_agent(spec, tmp_path, force=True)
        assert result.action is AgentAction.UPDATED
        assert classify_agent(spec, tmp_path) is AgentAssetState.CURRENT

    def test_force_says_it_replaced_a_customised_file(self, tmp_path: Path) -> None:
        """Clobbering local edits is never silent, even when asked for."""
        spec = _spec(OPUS_SECURITY_AGENT_NAME)
        target = deployed_agent_path(spec, tmp_path)
        target.parent.mkdir(parents=True)
        target.write_text("my own hacked-up agent\n")
        message = deploy_agent(spec, tmp_path, force=True).message
        assert "customis" in message.lower()

    def test_force_is_not_needed_for_an_absent_agent(self, tmp_path: Path) -> None:
        spec = _spec(OPUS_SECURITY_AGENT_NAME)
        assert deploy_agent(spec, tmp_path, force=True).action is AgentAction.DEPLOYED

    def test_remove_pristine(self, tmp_path: Path) -> None:
        spec = _spec(OPUS_SECURITY_AGENT_NAME)
        deploy_agent(spec, tmp_path)
        result = remove_agent(spec, tmp_path)
        assert result.action is AgentAction.REMOVED
        assert classify_agent(spec, tmp_path) is AgentAssetState.ABSENT

    def test_remove_refuses_customised(self, tmp_path: Path) -> None:
        spec = _spec(OPUS_SECURITY_AGENT_NAME)
        target = deployed_agent_path(spec, tmp_path)
        target.parent.mkdir(parents=True)
        target.write_text("my own hacked-up agent\n")
        result = remove_agent(spec, tmp_path)
        assert result.action is AgentAction.REFUSED_CUSTOMISED
        assert target.exists()

    def test_remove_absent_is_noop(self, tmp_path: Path) -> None:
        spec = _spec(OPUS_SECURITY_AGENT_NAME)
        result = remove_agent(spec, tmp_path)
        assert result.action is AgentAction.ALREADY_ABSENT


class TestSync:
    def test_sync_deploys_enabled_missing_agents(self, tmp_path: Path) -> None:
        report = sync_agents(tmp_path, _enabled_config())
        for spec in SHIPPED_AGENTS:
            assert deployed_agent_path(spec, tmp_path).is_file()
        actions = {r.name: r.action for r in report.results}
        assert actions[OPUS_SECURITY_AGENT_NAME] is AgentAction.DEPLOYED

    def test_sync_skips_disabled_absent_agents(self, tmp_path: Path) -> None:
        report = sync_agents(tmp_path, Config())
        gated = [spec for spec in SHIPPED_AGENTS if not spec.is_enabled(Config())]
        assert gated, "every shipped agent is unconditional; this test checks nothing"
        for spec in gated:
            assert not deployed_agent_path(spec, tmp_path).exists()
        actions = {r.name: r.action for r in report.results}
        assert all(actions[spec.name] is AgentAction.SKIPPED_DISABLED for spec in gated)

    def test_sync_disabled_present_advises_removal_never_deletes(self, tmp_path: Path) -> None:
        spec = _spec(OPUS_SECURITY_AGENT_NAME)
        deploy_agent(spec, tmp_path)
        report = sync_agents(tmp_path, Config())
        assert deployed_agent_path(spec, tmp_path).is_file()
        result = next(r for r in report.results if r.name == spec.name)
        assert result.action is AgentAction.REMOVAL_ADVISED
        assert f"agents remove {spec.name}" in result.message

    def test_sync_warns_on_customised_enabled(self, tmp_path: Path) -> None:
        spec = _spec(OPUS_SECURITY_AGENT_NAME)
        target = deployed_agent_path(spec, tmp_path)
        target.parent.mkdir(parents=True)
        target.write_text("my own hacked-up agent\n")
        report = sync_agents(tmp_path, _enabled_config())
        result = next(r for r in report.results if r.name == spec.name)
        assert result.action is AgentAction.CUSTOMISED_WARNING
        assert target.read_text() == "my own hacked-up agent\n"

    def test_deploy_agents_if_enabled_loads_config(self, tmp_path: Path) -> None:
        config_dir = tmp_path / ".claude"
        config_dir.mkdir()
        (config_dir / "hooks-daemon.yaml").write_text(
            "agents:\n  opus_security:\n    enabled: true\n"
        )
        report = deploy_agents_if_enabled(tmp_path, config_dir / "hooks-daemon.yaml")
        assert deployed_agent_path(_spec(OPUS_SECURITY_AGENT_NAME), tmp_path).is_file()
        assert report.results

    def test_deploy_agents_if_enabled_missing_config_is_noop_deploy(self, tmp_path: Path) -> None:
        report = deploy_agents_if_enabled(tmp_path, tmp_path / ".claude" / "hooks-daemon.yaml")
        actions = {r.name: r.action for r in report.results}
        # Only the unconditional reviewer agents deploy; every gated agent stays off.
        assert actions.pop(BRANCH_REJECT_REVIEWER_AGENT_NAME) is AgentAction.DEPLOYED
        assert actions.pop(BRANCH_REJECT_DECIDER_AGENT_NAME) is AgentAction.DEPLOYED
        assert actions.pop(SCRATCH_SWEEP_REVIEWER_AGENT_NAME) is AgentAction.DEPLOYED
        assert all(a is AgentAction.SKIPPED_DISABLED for a in actions.values())


class TestDeployedLocation:
    def test_agents_dir_parts_is_claude_agents(self) -> None:
        assert AGENTS_DIR_PARTS == (".claude", "agents")

    def test_deployed_path_shape(self, tmp_path: Path) -> None:
        spec = _spec(DEDUPE_AGENT_NAME)
        assert deployed_agent_path(spec, tmp_path) == (
            tmp_path / ".claude" / "agents" / f"{spec.name}.md"
        )


class TestOpusSecurityContent:
    def test_generalised_no_estate_specifics(self) -> None:
        text = spec_source_path(_spec(OPUS_SECURITY_AGENT_NAME)).read_text()
        for banned in ("fable-safeguard-delegation", "shellscripts/", "nftables", "Fable 5"):
            assert banned not in text

    def test_contract_markers_present(self) -> None:
        text = spec_source_path(_spec(OPUS_SECURITY_AGENT_NAME)).read_text()
        assert "-opus-security-SUMMARY" in text
        assert "-opus-security-DETAIL" in text
        assert "model: opus" in text

    def test_ownership_marker_present(self) -> None:
        marker = "DAEMON-OWNED FILE - do not edit"
        for spec in SHIPPED_AGENTS:
            assert marker in spec_source_path(spec).read_text()


def _declared_tools(text: str) -> frozenset[str]:
    """The frontmatter ``tools:`` line, split into tool names.

    Deliberately literal: the frontmatter is a fixed four-line header on every
    shipped agent, and a YAML parse here would accept shapes Claude Code does
    not.
    """
    for line in text.splitlines():
        if line.startswith("tools:"):
            return frozenset(
                part.strip() for part in line[len("tools:") :].split(",") if part.strip()
            )
    return frozenset()


def _shell_fence_lines(text: str) -> tuple[int, ...]:
    """1-indexed line numbers of every ```bash / ```sh fence opener."""
    return tuple(
        number
        for number, line in enumerate(text.splitlines(), start=1)
        if line.strip() in ("```bash", "```sh", "```shell")
    )


class TestInstructionsMatchDeclaredTools:
    """An agent must not be told to run a command it has no tool to run.

    Plan 00434, from ledger 00422 N13. The dedupe scout's step 3b instructed
    `grep -ril ... Completed/*/PLAN.md` while its frontmatter declared
    `tools: Read, Glob, Grep` — no Bash — and the section that idiom produces
    is compulsory. An instruction the agent cannot follow is answered by
    improvising or by silently dropping the section, and both are invisible in
    the report.
    """

    def test_no_shell_fence_without_bash_declared(self) -> None:
        offenders: list[str] = []
        for spec in SHIPPED_AGENTS:
            text = spec_source_path(spec).read_text()
            if "Bash" in _declared_tools(text):
                continue
            for line_number in _shell_fence_lines(text):
                offenders.append(f"{spec.name}:{line_number}")
        assert not offenders, (
            "shell fence in an agent whose frontmatter does not declare Bash: "
            f"{offenders}. Write the instruction in terms of a tool it has."
        )

    def test_the_check_sees_a_fence_it_is_allowed_to_find(self) -> None:
        """Control: an agent that DOES declare Bash and DOES carry a fence.

        Without this, the check above passes just as happily when the fence
        detector matches nothing at all.
        """
        text = spec_source_path(_spec(DOCS_QA_AGENT_NAME)).read_text()
        assert "Bash" in _declared_tools(text)
        assert _shell_fence_lines(text), "docs-qa no longer carries a shell fence"

    def test_every_shipped_agent_declares_some_tools(self) -> None:
        """Control: an empty `tools:` parse would exempt every agent silently."""
        for spec in SHIPPED_AGENTS:
            assert _declared_tools(spec_source_path(spec).read_text())


def test_module_has_no_mutable_registry() -> None:
    assert isinstance(agent_assets.SHIPPED_AGENTS, tuple)


class TestDerivedAgents:
    """A tuned copy records the shipped version it started from (Plan 00531)."""

    @staticmethod
    def _tuned(root: Path, name: str, marker: str | None) -> Path:
        target = root.joinpath(*AGENTS_DIR_PARTS) / f"{name}.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        body = "# my tuned checker\n"
        target.write_text(body if marker is None else f"{marker}\n{body}")
        return target

    def test_marker_names_the_origin_and_its_current_version(self) -> None:
        spec = _spec(FACT_CHECKER_AGENT_NAME)
        assert (
            agent_assets.derived_from_marker(spec)
            == f"<!-- hooks-daemon-derived-from: {spec.name} {spec.version} -->"
        )

    def test_an_older_derived_version_is_reported_stale(self, tmp_path: Path) -> None:
        spec = _spec(FACT_CHECKER_AGENT_NAME)
        path = self._tuned(
            tmp_path, "my-checker", f"<!-- hooks-daemon-derived-from: {spec.name} 0.9.0 -->"
        )
        stale = agent_assets.stale_derived_agents(tmp_path)
        assert [(d.path, d.origin.name, d.derived_version) for d in stale] == [
            (path, spec.name, "0.9.0")
        ]

    def test_the_current_derived_version_is_not_stale(self, tmp_path: Path) -> None:
        spec = _spec(FACT_CHECKER_AGENT_NAME)
        self._tuned(tmp_path, "my-checker", agent_assets.derived_from_marker(spec))
        assert agent_assets.stale_derived_agents(tmp_path) == []

    def test_versions_compare_numerically_not_as_text(self, tmp_path: Path) -> None:
        spec = replace(_spec(FACT_CHECKER_AGENT_NAME), version="1.10.0")
        self._tuned(
            tmp_path, "my-checker", f"<!-- hooks-daemon-derived-from: {spec.name} 1.9.0 -->"
        )
        stale = agent_assets.stale_derived_agents(tmp_path, specs=(spec,))
        assert [d.derived_version for d in stale] == ["1.9.0"]

    def test_a_file_without_the_marker_is_ignored(self, tmp_path: Path) -> None:
        self._tuned(tmp_path, "unrelated", None)
        assert agent_assets.stale_derived_agents(tmp_path) == []

    def test_an_unknown_origin_is_ignored(self, tmp_path: Path) -> None:
        self._tuned(tmp_path, "x", "<!-- hooks-daemon-derived-from: hooks-daemon-nope 1.0.0 -->")
        assert agent_assets.stale_derived_agents(tmp_path) == []

    def test_a_malformed_version_is_ignored(self, tmp_path: Path) -> None:
        spec = _spec(FACT_CHECKER_AGENT_NAME)
        self._tuned(tmp_path, "x", f"<!-- hooks-daemon-derived-from: {spec.name} not-a-version -->")
        assert agent_assets.stale_derived_agents(tmp_path) == []

    def test_a_project_with_no_agents_directory_has_none(self, tmp_path: Path) -> None:
        assert agent_assets.stale_derived_agents(tmp_path) == []

    def test_a_directory_named_like_an_agent_is_skipped(self, tmp_path: Path) -> None:
        spec = _spec(FACT_CHECKER_AGENT_NAME)
        (tmp_path.joinpath(*AGENTS_DIR_PARTS) / "folder.md").mkdir(parents=True)
        path = self._tuned(
            tmp_path, "my-checker", f"<!-- hooks-daemon-derived-from: {spec.name} 0.9.0 -->"
        )
        assert [d.path for d in agent_assets.stale_derived_agents(tmp_path)] == [path]

    def test_a_dangling_symlink_costs_only_that_entry(self, tmp_path: Path) -> None:
        spec = _spec(FACT_CHECKER_AGENT_NAME)
        path = self._tuned(
            tmp_path, "my-checker", f"<!-- hooks-daemon-derived-from: {spec.name} 0.9.0 -->"
        )
        (path.parent / "dangling.md").symlink_to(tmp_path / "nowhere.md")
        assert [d.path for d in agent_assets.stale_derived_agents(tmp_path)] == [path]

    def test_an_unreadable_file_is_logged_and_skipped(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        spec = _spec(FACT_CHECKER_AGENT_NAME)
        good = self._tuned(
            tmp_path, "good", f"<!-- hooks-daemon-derived-from: {spec.name} 0.9.0 -->"
        )
        bad = self._tuned(tmp_path, "bad", "x")
        real_read_text = Path.read_text

        def read_text(self: Path, encoding: str | None = None, errors: str | None = None) -> str:
            if self == bad:
                raise PermissionError(13, "denied", str(self))
            return real_read_text(self, encoding=encoding, errors=errors)

        monkeypatch.setattr(Path, "read_text", read_text)
        with caplog.at_level("WARNING"):
            stale = agent_assets.stale_derived_agents(tmp_path)
        assert [d.path for d in stale] == [good]
        assert "bad.md" in caplog.text
