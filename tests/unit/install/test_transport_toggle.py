"""Unit tests for the ``transport on|off|status`` toggle machinery (Plan 00294).

The toggle is the operational finish for the Plan 00290 relay transport: ONE
command each way performing config flip -> forwarder regeneration -> daemon
restart -> verification, with AUTO-REVERT on any verification failure. These
tests drive the orchestration with injected restart/verify callables so no
real daemon is involved; the real-daemon path is covered by
``tests/acceptance/test_transport_toggle_cycle.py``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from claude_code_hooks_daemon.install.forwarder_generator import (
    INIT_SH_ANCHOR,
    apply_init_parse_guard,
    regenerate_deployed_hooks,
)
from claude_code_hooks_daemon.install.transport_toggle import (
    _RESTART_TIMEOUT_SECONDS,
    RelayProvision,
    ToggleOutcome,
    TransportToggleError,
    ensure_relay_binary,
    pending_marker_path,
    read_last_toggle_state,
    read_relay_enabled,
    render_status,
    run_toggle,
    seed_relay_enabled_line,
    set_relay_enabled,
    state_file_path,
    status_snapshot,
)
from claude_code_hooks_daemon.install.transport_verify import ProbeResult

_CONFIG_WITH_COMMENTS = """\
version: '1.0'
daemon:
  self_install_mode: false
  # Transport (Plan 00290) - relay rung (opted out here).
  transport:
    # DOGFOOD SUSPENDED (owner escalation): this comment block must survive
    # every toggle round-trip byte-for-byte.
    relay_enabled: false
    nc_enabled: false
    timeout_seconds: 30
    relay_source: null
handlers:
  pre_tool_use: {}
  post_tool_use: {}
"""

_FORWARDER_BODY = apply_init_parse_guard(
    "#!/bin/bash\n"
    'SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"\n'
    + INIT_SH_ANCHOR
    + 'send_request_stdin "PreToolUse"\n',
    "pre-tool-use",
)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A minimal client-layout project with a commented transport config.

    A fake relay binary sits at the default resolved path so enabling the
    relay short-circuits provisioning (binary already present) — the
    provisioning paths themselves are covered by TestRelayProvisioning.
    """
    claude_dir = tmp_path / ".claude"
    hooks_dir = claude_dir / "hooks"
    hooks_dir.mkdir(parents=True)
    (claude_dir / "hooks-daemon").mkdir()
    (claude_dir / "hooks-daemon.yaml").write_text(_CONFIG_WITH_COMMENTS)
    (hooks_dir / "pre-tool-use").write_text(_FORWARDER_BODY)
    relay_binary = claude_dir / "hooks-daemon" / "untracked" / "bin" / "hooks-relay"
    relay_binary.parent.mkdir(parents=True)
    relay_binary.write_text("#!/bin/bash\ncat >/dev/null\necho '{}'\n")
    relay_binary.chmod(0o755)
    return tmp_path


def _config_path(project: Path) -> Path:
    return project / ".claude" / "hooks-daemon.yaml"


def _hooks_dir(project: Path) -> Path:
    return project / ".claude" / "hooks"


def _passing_probes(expect_relay: bool) -> list[ProbeResult]:
    return [ProbeResult(name="stub-probe", passed=True, detail="ok")]


def _failing_probes(expect_relay: bool) -> list[ProbeResult]:
    return [
        ProbeResult(name="stub-probe", passed=True, detail="ok"),
        ProbeResult(name="pre-tool-use-json", passed=False, detail="not JSON"),
    ]


class TestConfigFlip:
    def test_read_relay_enabled_false(self, project: Path) -> None:
        assert read_relay_enabled(_config_path(project)) is False

    def test_flip_to_true_preserves_comments_and_other_lines(self, project: Path) -> None:
        config_path = _config_path(project)
        before = config_path.read_text()

        changed = set_relay_enabled(config_path, True)

        assert changed is True
        after = config_path.read_text()
        assert read_relay_enabled(config_path) is True
        assert "DOGFOOD SUSPENDED (owner escalation)" in after
        assert "every toggle round-trip byte-for-byte." in after
        # Everything except the flipped value survives byte-for-byte.
        assert after.replace("relay_enabled: true", "relay_enabled: false") == before

    def test_flip_round_trip_is_byte_identical(self, project: Path) -> None:
        config_path = _config_path(project)
        before = config_path.read_text()
        set_relay_enabled(config_path, True)
        set_relay_enabled(config_path, False)
        assert config_path.read_text() == before

    def test_flip_to_current_value_is_a_no_op(self, project: Path) -> None:
        config_path = _config_path(project)
        before = config_path.read_text()
        changed = set_relay_enabled(config_path, False)
        assert changed is False
        assert config_path.read_text() == before

    def test_flip_preserves_trailing_comment_on_the_value_line(self, tmp_path: Path) -> None:
        config_path = tmp_path / "hooks-daemon.yaml"
        config_path.write_text("daemon:\n  transport:\n    relay_enabled: false  # keep me\n")
        set_relay_enabled(config_path, True)
        assert "relay_enabled: true  # keep me" in config_path.read_text()

    def test_missing_relay_enabled_line_raises(self, tmp_path: Path) -> None:
        config_path = tmp_path / "hooks-daemon.yaml"
        config_path.write_text("daemon:\n  transport:\n    nc_enabled: false\n")
        with pytest.raises(TransportToggleError):
            set_relay_enabled(config_path, True)
        with pytest.raises(TransportToggleError):
            read_relay_enabled(config_path)

    def test_multiple_relay_enabled_lines_raise(self, tmp_path: Path) -> None:
        config_path = tmp_path / "hooks-daemon.yaml"
        config_path.write_text("relay_enabled: false\nrelay_enabled: true\n")
        with pytest.raises(TransportToggleError):
            set_relay_enabled(config_path, True)

    def test_missing_config_file_raises(self, tmp_path: Path) -> None:
        with pytest.raises(TransportToggleError):
            read_relay_enabled(tmp_path / "absent.yaml")


class TestRunToggleNoOp:
    def test_off_when_off_is_a_clean_no_op(self, project: Path) -> None:
        calls: list[str] = []

        def restart() -> int:
            calls.append("restart")
            return 0

        outcome = run_toggle(project, enable=False, restart_fn=restart, verify_fn=_passing_probes)

        assert outcome.changed is False
        assert outcome.verified is None
        assert outcome.failures == []
        assert outcome.reverted is False
        assert calls == []
        assert not state_file_path(project).exists()

    def test_on_when_on_leaves_the_config_alone(self, project: Path) -> None:
        """Named for what it actually pins. The fixture's forwarder carries no
        relay guard, so with the config already ON this project is DRIFTED and
        takes the reconcile path — see TestRunToggleReconcilesDeployedDrift.
        What holds either way is that the config is not touched."""
        set_relay_enabled(_config_path(project), True)
        before = _config_path(project).read_text()

        outcome = run_toggle(
            project,
            enable=True,
            restart_fn=lambda: 0,
            verify_fn=_passing_probes,
        )

        assert outcome.changed is False
        assert read_relay_enabled(_config_path(project)) is True
        assert _config_path(project).read_text() == before


def _drift_the_forwarders(project: Path, deployed_state: bool) -> None:
    """Leave the forwarders describing ``deployed_state`` while the config says
    the opposite — the real drift shape, built the way it actually happens.

    Nothing here hand-writes guard text: the generator produces the deployed
    side, so the fixture cannot drift from the format the generator owns.
    """
    config_path = _config_path(project)
    wanted = read_relay_enabled(config_path)
    set_relay_enabled(config_path, deployed_state)
    regenerate_deployed_hooks(project, _hooks_dir(project))
    set_relay_enabled(config_path, wanted)


def _forwarder_text(project: Path) -> str:
    return (_hooks_dir(project) / "pre-tool-use").read_text()


class TestRunToggleReconcilesDeployedDrift:
    """A toggle whose config ALREADY matches must still establish the state it
    reports (Plan 00383).

    The old behaviour decided "nothing to do" from the config alone and never
    read the forwarders, so `transport off` returned 0 saying the relay was
    disabled while every hook still routed through it.
    """

    def test_off_when_config_is_off_but_forwarders_still_route_through_relay(
        self, project: Path
    ) -> None:
        _drift_the_forwarders(project, deployed_state=True)
        assert "relay hot path" in _forwarder_text(project)
        calls: list[str] = []

        outcome = run_toggle(
            project,
            enable=False,
            restart_fn=lambda: calls.append("restart") or 0,
            verify_fn=_passing_probes,
        )

        assert "relay hot path" not in _forwarder_text(project)
        assert calls == ["restart"]
        assert outcome.reconciled is True
        assert outcome.verified is True
        assert outcome.changed is False, "the config never moved; only the deployment did"

    def test_on_when_config_is_on_but_forwarders_lack_the_relay(self, project: Path) -> None:
        set_relay_enabled(_config_path(project), True)
        assert "relay hot path" not in _forwarder_text(project)
        calls: list[str] = []

        outcome = run_toggle(
            project,
            enable=True,
            restart_fn=lambda: calls.append("restart") or 0,
            verify_fn=_passing_probes,
        )

        assert "relay hot path" in _forwarder_text(project)
        assert calls == ["restart"]
        assert outcome.reconciled is True
        assert outcome.verified is True

    def test_a_converged_project_still_writes_restarts_and_probes_nothing(
        self, project: Path
    ) -> None:
        """The fast path must stay free — this is what makes reconciling safe
        to do on every toggle rather than behind a flag."""
        regenerate_deployed_hooks(project, _hooks_dir(project))
        before = _forwarder_text(project)
        calls: list[str] = []

        outcome = run_toggle(
            project,
            enable=False,
            restart_fn=lambda: calls.append("restart") or 0,
            verify_fn=lambda expect: calls.append("verify") or _passing_probes(expect),
        )

        assert calls == []
        assert _forwarder_text(project) == before
        assert outcome.reconciled is False
        assert outcome.verified is None
        assert not state_file_path(project).exists()

    def test_on_refuses_to_reconcile_a_hot_path_with_no_relay_binary_behind_it(
        self, project: Path
    ) -> None:
        """A regenerated hot path NAMES the relay binary, so an enable-direction
        reconcile has to clear provisioning first — otherwise repairing drift
        deploys a forwarder pointing at something that is not there."""
        relay_binary = project / ".claude" / "hooks-daemon" / "untracked" / "bin" / "hooks-relay"
        relay_binary.unlink()
        set_relay_enabled(_config_path(project), True)
        calls: list[str] = []

        outcome = run_toggle(
            project,
            enable=True,
            restart_fn=lambda: calls.append("restart") or 0,
            verify_fn=_passing_probes,
        )

        assert outcome.verified is False
        assert any("relay_source" in failure for failure in outcome.failures)
        assert "relay hot path" not in _forwarder_text(project)
        assert calls == [], "nothing may be restarted when the refusal came first"

    def test_a_reconcile_that_fails_verification_does_not_revert_to_the_drift(
        self, project: Path
    ) -> None:
        """There is no prior state worth restoring: the only thing to revert TO
        is the drift being repaired, so reverting would reinstate the defect."""
        _drift_the_forwarders(project, deployed_state=True)

        outcome = run_toggle(
            project,
            enable=False,
            restart_fn=lambda: 0,
            verify_fn=_failing_probes,
        )

        assert outcome.verified is False
        assert outcome.reverted is False
        assert "relay hot path" not in _forwarder_text(project)
        assert any("pre-tool-use-json" in failure for failure in outcome.failures)


class TestRunToggleSuccess:
    def test_enable_flips_config_regenerates_restarts_and_verifies(self, project: Path) -> None:
        restarts: list[int] = []
        verify_expectations: list[bool] = []

        def restart() -> int:
            restarts.append(1)
            return 0

        def verify(expect_relay: bool) -> list[ProbeResult]:
            verify_expectations.append(expect_relay)
            return _passing_probes(expect_relay)

        outcome = run_toggle(project, enable=True, restart_fn=restart, verify_fn=verify)

        assert outcome.changed is True
        assert outcome.verified is True
        assert outcome.failures == []
        assert outcome.reverted is False
        assert read_relay_enabled(_config_path(project)) is True
        assert len(restarts) == 1
        assert verify_expectations == [True]
        # Forwarder regeneration really ran: the eligible forwarder now
        # carries the relay guard block.
        forwarder = (_hooks_dir(project) / "pre-tool-use").read_text()
        assert "relay hot path" in forwarder

    def test_disable_strips_guard_and_verifies_off_state(self, project: Path) -> None:
        run_toggle(project, enable=True, restart_fn=lambda: 0, verify_fn=_passing_probes)
        expectations: list[bool] = []

        def verify(expect_relay: bool) -> list[ProbeResult]:
            expectations.append(expect_relay)
            return _passing_probes(expect_relay)

        outcome = run_toggle(project, enable=False, restart_fn=lambda: 0, verify_fn=verify)

        assert outcome.verified is True
        assert read_relay_enabled(_config_path(project)) is False
        assert expectations == [False]
        forwarder = (_hooks_dir(project) / "pre-tool-use").read_text()
        assert "relay hot path" not in forwarder

    def test_success_writes_state_file(self, project: Path) -> None:
        run_toggle(project, enable=True, restart_fn=lambda: 0, verify_fn=_passing_probes)
        state = read_last_toggle_state(project)
        assert state is not None
        assert state["action"] == "on"
        assert state["verified"] is True
        assert state["reverted"] is False
        assert state["failures"] == []
        assert "timestamp" in state


class TestRunToggleAutoRevert:
    def test_probe_failure_reverts_config_and_forwarders(self, project: Path) -> None:
        restarts: list[int] = []
        expectations: list[bool] = []

        def restart() -> int:
            restarts.append(1)
            return 0

        def verify(expect_relay: bool) -> list[ProbeResult]:
            expectations.append(expect_relay)
            if expect_relay:
                return _failing_probes(expect_relay)
            return _passing_probes(expect_relay)

        outcome = run_toggle(project, enable=True, restart_fn=restart, verify_fn=verify)

        assert outcome.verified is False
        assert outcome.reverted is True
        assert outcome.revert_verified is True
        assert any("pre-tool-use-json" in failure for failure in outcome.failures)
        # Config and forwarders are back to the prior state.
        assert read_relay_enabled(_config_path(project)) is False
        forwarder = (_hooks_dir(project) / "pre-tool-use").read_text()
        assert "relay hot path" not in forwarder
        # Restarted for the attempt AND for the revert; verified both states.
        assert len(restarts) == 2
        assert expectations == [True, False]

    def test_restart_failure_reverts_and_names_the_failure(self, project: Path) -> None:
        restart_results = iter([1, 0])

        def restart() -> int:
            return next(restart_results)

        outcome = run_toggle(project, enable=True, restart_fn=restart, verify_fn=_passing_probes)

        assert outcome.verified is False
        assert outcome.reverted is True
        assert any("daemon-restart" in failure for failure in outcome.failures)
        assert read_relay_enabled(_config_path(project)) is False

    def test_failed_revert_verification_is_reported(self, project: Path) -> None:
        def verify(expect_relay: bool) -> list[ProbeResult]:
            return _failing_probes(expect_relay)

        outcome = run_toggle(project, enable=True, restart_fn=lambda: 0, verify_fn=verify)

        assert outcome.verified is False
        assert outcome.reverted is True
        assert outcome.revert_verified is False

    def test_revert_writes_state_file_with_failures(self, project: Path) -> None:
        def verify(expect_relay: bool) -> list[ProbeResult]:
            if expect_relay:
                return _failing_probes(expect_relay)
            return _passing_probes(expect_relay)

        run_toggle(project, enable=True, restart_fn=lambda: 0, verify_fn=verify)

        state = read_last_toggle_state(project)
        assert state is not None
        assert state["verified"] is False
        assert state["reverted"] is True
        assert state["revert_verified"] is True
        assert any("pre-tool-use-json" in failure for failure in state["failures"])


class TestFailedToggleNeverLeavesRelayOn:
    """Issue 383: a failed switch-off must not revert itself to relay-on."""

    def test_off_with_daemon_down_stays_off(self, project: Path) -> None:
        set_relay_enabled(_config_path(project), True)

        outcome = run_toggle(project, enable=False, restart_fn=lambda: 1, verify_fn=_failing_probes)

        assert outcome.verified is False
        assert outcome.reverted is False
        assert any("daemon-restart" in failure for failure in outcome.failures)
        assert read_relay_enabled(_config_path(project)) is False
        assert "relay hot path" not in (_hooks_dir(project) / "pre-tool-use").read_text()

    def test_failed_on_is_rolled_back_to_off(self, project: Path) -> None:
        outcome = run_toggle(project, enable=True, restart_fn=lambda: 1, verify_fn=_failing_probes)

        assert outcome.reverted is True
        assert read_relay_enabled(_config_path(project)) is False
        assert "relay hot path" not in (_hooks_dir(project) / "pre-tool-use").read_text()


class TestPendingMarker:
    def test_marker_present_while_toggle_runs_and_cleared_on_success(self, project: Path) -> None:
        seen: list[bool] = []

        def restart() -> int:
            seen.append(pending_marker_path(project).is_file())
            return 0

        run_toggle(project, enable=True, restart_fn=restart, verify_fn=_passing_probes)

        assert seen == [True]
        assert not pending_marker_path(project).exists()

    def test_marker_cleared_after_verified_revert(self, project: Path) -> None:
        def verify(expect_relay: bool) -> list[ProbeResult]:
            return _failing_probes(expect_relay) if expect_relay else _passing_probes(expect_relay)

        run_toggle(project, enable=True, restart_fn=lambda: 0, verify_fn=verify)

        assert not pending_marker_path(project).exists()

    def test_marker_kept_and_reported_when_nothing_verifies(self, project: Path) -> None:
        run_toggle(project, enable=True, restart_fn=lambda: 1, verify_fn=_failing_probes)

        assert pending_marker_path(project).is_file()
        snapshot = status_snapshot(project)
        assert snapshot["pending_toggle"]["action"] == "on"
        assert "never reached a verified state" in render_status(snapshot)

    def test_marker_kept_when_failed_off_is_unverified(self, project: Path) -> None:
        set_relay_enabled(_config_path(project), True)

        run_toggle(project, enable=False, restart_fn=lambda: 1, verify_fn=_failing_probes)

        assert pending_marker_path(project).is_file()

    def test_rerun_clears_marker_when_forwarders_already_converged(self, project: Path) -> None:
        run_toggle(project, enable=False, restart_fn=lambda: 0, verify_fn=_passing_probes)
        pending_marker_path(project).write_text('{"action": "off", "timestamp": "t"}')

        outcome = run_toggle(project, enable=False, restart_fn=lambda: 0, verify_fn=_passing_probes)

        assert outcome.verified is None
        assert not pending_marker_path(project).exists()

    def test_rerun_clears_marker_after_verified_reconcile(self, project: Path) -> None:
        _drift_the_forwarders(project, deployed_state=True)
        pending_marker_path(project).write_text('{"action": "off", "timestamp": "t"}')

        outcome = run_toggle(project, enable=False, restart_fn=lambda: 0, verify_fn=_passing_probes)

        assert outcome.reconciled is True
        assert outcome.verified is True
        assert not pending_marker_path(project).exists()

    def test_failed_reconcile_keeps_marker(self, project: Path) -> None:
        _drift_the_forwarders(project, deployed_state=True)
        pending_marker_path(project).write_text('{"action": "off", "timestamp": "t"}')

        run_toggle(project, enable=False, restart_fn=lambda: 1, verify_fn=_passing_probes)

        assert pending_marker_path(project).is_file()

    def test_clean_status_has_no_pending_toggle(self, project: Path) -> None:
        assert status_snapshot(project)["pending_toggle"] is None
        assert "WARNING" not in render_status(status_snapshot(project))


class TestRunToggleRaisingRestartOrRegenerate:
    """A raised exception between the config flip and verification must not
    skip the revert — only a return-value-driven revert leaves a hung
    restart or an unreadable forwarder file stranding the toggle."""

    def test_restart_fn_raising_timeout_triggers_revert(self, project: Path) -> None:
        import subprocess as subprocess_module

        call_count = {"n": 0}

        def restart() -> int:
            call_count["n"] += 1
            if call_count["n"] == 1:
                raise subprocess_module.TimeoutExpired(
                    cmd=["restart"], timeout=_RESTART_TIMEOUT_SECONDS
                )
            return 0

        outcome = run_toggle(project, enable=True, restart_fn=restart, verify_fn=_passing_probes)

        assert outcome.verified is False
        assert outcome.reverted is True
        assert any("timeout" in failure.lower() for failure in outcome.failures)
        assert read_relay_enabled(_config_path(project)) is False

    def test_regenerate_raising_oserror_triggers_revert(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon.install.forwarder_generator import (
            regenerate_deployed_hooks as real_regenerate,
        )

        call_count = {"n": 0}

        def fake_regenerate(project_root: Path, hooks_dir: Path) -> list[str]:
            call_count["n"] += 1
            if call_count["n"] == 1:
                raise OSError("simulated unreadable forwarder file")
            return real_regenerate(project_root, hooks_dir)

        monkeypatch.setattr(
            "claude_code_hooks_daemon.install.transport_toggle.regenerate_deployed_hooks",
            fake_regenerate,
        )

        outcome = run_toggle(project, enable=True, restart_fn=lambda: 0, verify_fn=_passing_probes)

        assert outcome.verified is False
        assert outcome.reverted is True
        assert any("simulated unreadable forwarder file" in failure for failure in outcome.failures)
        assert read_relay_enabled(_config_path(project)) is False


class TestSeedRelayEnabled:
    """D3 (canary run 4): a fresh client config has no ``relay_enabled:``
    line — seed it (comment-preserving) instead of refusing."""

    def test_seed_into_existing_transport_block(self, tmp_path: Path) -> None:
        config_path = tmp_path / "hooks-daemon.yaml"
        config_path.write_text(
            "daemon:\n"
            "  # a comment that must survive\n"
            "  transport:\n"
            "    nc_enabled: false\n"
            "handlers: {}\n"
        )

        seeded = seed_relay_enabled_line(config_path)

        assert seeded is True
        content = config_path.read_text()
        assert read_relay_enabled(config_path) is True
        assert "# a comment that must survive" in content
        assert "nc_enabled: false" in content
        # The seeded line is indented as a child of transport:.
        assert "\n    relay_enabled: true\n" in content

    def test_seed_creates_transport_block_under_daemon(self, tmp_path: Path) -> None:
        config_path = tmp_path / "hooks-daemon.yaml"
        config_path.write_text("daemon:\n  log_level: INFO\nhandlers: {}\n")

        seeded = seed_relay_enabled_line(config_path)

        assert seeded is True
        assert read_relay_enabled(config_path) is True
        assert "  transport:\n    relay_enabled: true\n" in config_path.read_text()

    def test_seed_is_a_no_op_when_the_line_exists(self, tmp_path: Path) -> None:
        config_path = tmp_path / "hooks-daemon.yaml"
        config_path.write_text("daemon:\n  transport:\n    relay_enabled: true\n")
        before = config_path.read_text()

        assert seed_relay_enabled_line(config_path) is False
        assert config_path.read_text() == before

    def test_seed_without_daemon_section_raises_with_the_yaml_to_add(self, tmp_path: Path) -> None:
        config_path = tmp_path / "hooks-daemon.yaml"
        config_path.write_text("handlers: {}\n")

        with pytest.raises(TransportToggleError) as exc_info:
            seed_relay_enabled_line(config_path)

        assert "relay_enabled" in str(exc_info.value)

    def test_run_toggle_on_a_fresh_config_is_a_seeded_no_op(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """On a relay-capable host the default is on, so a config with no key is already enabled."""
        monkeypatch.setattr("sys.platform", "linux")
        monkeypatch.setattr("platform.machine", lambda: "x86_64")
        config_path = _config_path(project)
        config_path.write_text("daemon:\n  transport:\n    nc_enabled: false\nhandlers: {}\n")

        outcome = run_toggle(project, enable=True, restart_fn=lambda: 0, verify_fn=_passing_probes)

        assert outcome.changed is False
        assert outcome.seeded is True
        assert read_relay_enabled(config_path) is True
        again = run_toggle(project, enable=True, restart_fn=lambda: 0, verify_fn=_passing_probes)
        assert again.seeded is False

    @pytest.mark.parametrize(
        ("platform_name", "machine", "expected"),
        [
            ("linux", "x86_64", "true"),
            ("linux", "aarch64", "true"),
            ("darwin", "arm64", "false"),
        ],
    )
    def test_seed_value_follows_the_host(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        platform_name: str,
        machine: str,
        expected: str,
    ) -> None:
        monkeypatch.setattr("sys.platform", platform_name)
        monkeypatch.setattr("platform.machine", lambda: machine)
        for text, marker in (
            ("daemon:\n  transport:\n    nc_enabled: false\n", "\n    relay_enabled: "),
            ("daemon:\n  log_level: INFO\n", "  transport:\n    relay_enabled: "),
        ):
            config_path = tmp_path / "hooks-daemon.yaml"
            config_path.write_text(text)

            seed_relay_enabled_line(config_path)

            assert f"{marker}{expected}\n" in config_path.read_text()

    def test_run_toggle_off_on_a_fresh_config_seeds_then_opts_out(self, project: Path) -> None:
        config_path = _config_path(project)
        config_path.write_text("daemon:\n  transport:\n    nc_enabled: false\nhandlers: {}\n")

        outcome = run_toggle(project, enable=False, restart_fn=lambda: 0, verify_fn=_passing_probes)

        assert outcome.changed is True
        assert read_relay_enabled(config_path) is False


class TestRelayProvisioning:
    """D2 (canary run 4): enabling must ensure the relay binary EXISTS —
    otherwise the guards silently fall through to legacy while probes pass."""

    def _remove_fixture_binary(self, project: Path) -> Path:
        binary = project / ".claude" / "hooks-daemon" / "untracked" / "bin" / "hooks-relay"
        binary.unlink()
        return binary

    def test_absent_binary_with_null_relay_source_fails_before_any_change(
        self, project: Path
    ) -> None:
        self._remove_fixture_binary(project)
        restarts: list[int] = []

        def restart() -> int:
            restarts.append(1)
            return 0

        outcome = run_toggle(project, enable=True, restart_fn=restart, verify_fn=_passing_probes)

        assert outcome.verified is False
        assert any("relay-binary" in failure for failure in outcome.failures)
        assert any("relay_source" in failure for failure in outcome.failures)
        assert outcome.reverted is False
        # Nothing was changed: config untouched, no restart, no guard.
        assert read_relay_enabled(_config_path(project)) is False
        assert restarts == []
        assert "relay hot path" not in (_hooks_dir(project) / "pre-tool-use").read_text()

    def test_injected_provision_failure_fails_before_any_change(self, project: Path) -> None:
        outcome = run_toggle(
            project,
            enable=True,
            restart_fn=lambda: 0,
            verify_fn=_passing_probes,
            provision_fn=lambda: RelayProvision(
                failure="relay-binary: build exited 1: rustc not found"
            ),
        )

        assert outcome.verified is False
        assert any("build exited 1" in failure for failure in outcome.failures)
        assert read_relay_enabled(_config_path(project)) is False

    def test_provisioning_is_skipped_when_disabling(self, project: Path) -> None:
        set_relay_enabled(_config_path(project), True)
        self._remove_fixture_binary(project)

        outcome = run_toggle(project, enable=False, restart_fn=lambda: 0, verify_fn=_passing_probes)

        assert outcome.verified is True

    def test_ensure_relay_binary_short_circuits_on_present_binary(self, project: Path) -> None:
        assert ensure_relay_binary(project) == RelayProvision()

    def test_ensure_relay_binary_reports_null_source(self, project: Path) -> None:
        self._remove_fixture_binary(project)
        provision = ensure_relay_binary(project)
        assert provision.failure is not None
        assert "relay_source" in provision.failure
        assert provision.route is None

    def test_ensure_relay_binary_delegates_to_configured_route(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon.install.relay_deploy import RelayDeployResult

        binary = self._remove_fixture_binary(project)
        config_path = _config_path(project)
        config_path.write_text(
            config_path.read_text().replace("relay_source: null", "relay_source: build")
        )
        calls: list[str] = []

        def fake_deploy(*_a: object, **_k: object) -> RelayDeployResult:
            calls.append("deploy")
            binary.parent.mkdir(parents=True, exist_ok=True)
            binary.write_text("#!/bin/bash\necho '{}'\n")
            binary.chmod(0o755)
            return RelayDeployResult(True, "build", ("built",))

        monkeypatch.setattr(
            "claude_code_hooks_daemon.install.transport_toggle.deploy_relay_if_configured",
            fake_deploy,
        )

        assert ensure_relay_binary(project) == RelayProvision(route="build", binary=str(binary))
        assert calls == ["deploy"]

    def test_ensure_relay_binary_replaces_a_binary_that_cannot_run(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Plan 00529: the fix the warning names must actually repair a corrupt file."""
        from claude_code_hooks_daemon.install.relay_deploy import RelayDeployResult

        binary = project / ".claude" / "hooks-daemon" / "untracked" / "bin" / "hooks-relay"
        binary.write_bytes(b"garbage, no shebang\n")
        binary.chmod(0o755)
        config_path = _config_path(project)
        config_path.write_text(
            config_path.read_text().replace("relay_source: null", "relay_source: build")
        )
        calls: list[str] = []

        def fake_deploy(*_a: object, **_k: object) -> RelayDeployResult:
            calls.append("deploy")
            binary.write_text("#!/bin/bash\necho '{}'\n")
            return RelayDeployResult(True, "build", ("built",))

        monkeypatch.setattr(
            "claude_code_hooks_daemon.install.transport_toggle.deploy_relay_if_configured",
            fake_deploy,
        )

        assert ensure_relay_binary(project) == RelayProvision(route="build", binary=str(binary))
        assert calls == ["deploy"]

    def test_ensure_relay_binary_null_source_names_the_defect(self, project: Path) -> None:
        binary = project / ".claude" / "hooks-daemon" / "untracked" / "bin" / "hooks-relay"
        binary.write_bytes(b"garbage, no shebang\n")
        provision = ensure_relay_binary(project)
        assert provision.failure is not None
        assert "neither an ELF executable nor a #! script" in provision.failure

    def test_ensure_relay_binary_reports_route_failure(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon.install.relay_deploy import RelayDeployResult

        self._remove_fixture_binary(project)
        config_path = _config_path(project)
        config_path.write_text(
            config_path.read_text().replace("relay_source: null", "relay_source: build")
        )
        monkeypatch.setattr(
            "claude_code_hooks_daemon.install.transport_toggle.deploy_relay_if_configured",
            lambda *_a, **_k: RelayDeployResult(False, "build", ("no musl toolchain",)),
        )

        provision = ensure_relay_binary(project)

        assert provision.failure is not None
        assert "no musl toolchain" in provision.failure
        assert provision.route is None

    def test_ensure_relay_binary_auto_source_failed_download_leaves_no_binary(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Plan 00554: the default ``auto`` source falls back to the download when
        no musl toolchain exists; a failed fetch fails the enable and deploys
        nothing. The fetch is stubbed, so the test never touches the network."""
        from claude_code_hooks_daemon.install import relay_deploy

        binary = self._remove_fixture_binary(project)
        config_path = _config_path(project)
        config_path.write_text(
            config_path.read_text().replace("relay_source: null", "relay_source: auto")
        )
        fetched: list[str] = []

        def failing_fetch(url: str) -> bytes:
            fetched.append(url)
            raise OSError("network stubbed out")

        monkeypatch.setattr(relay_deploy, "host_relay_target", lambda: relay_deploy.RELAY_TARGET)
        monkeypatch.setattr(relay_deploy, "check_musl_toolchain", lambda **_k: False)
        monkeypatch.setattr(relay_deploy, "_default_fetch", failing_fetch)

        provision = ensure_relay_binary(project)

        assert fetched, "the download route must have been attempted via the stub"
        assert provision.failure is not None
        assert "relay_source=auto" in provision.failure
        assert provision.route is None
        assert not binary.exists()


class TestProvisioningIsReported:
    """N525: a binary provisioned by ``transport on`` is a change and is carried
    on the outcome, so the CLI can never call the repair "nothing to do"."""

    _BINARY = "/opt/relay/hooks-relay"

    def _enabled_and_converged(self, project: Path) -> None:
        set_relay_enabled(_config_path(project), True)
        regenerate_deployed_hooks(project, _hooks_dir(project))

    def test_converged_project_carries_the_provisioned_route_and_is_verified(
        self, project: Path
    ) -> None:
        self._enabled_and_converged(project)
        restarts: list[int] = []
        verified: list[bool] = []

        def restart() -> int:
            restarts.append(1)
            return 0

        def verify(expect_relay: bool) -> list[ProbeResult]:
            verified.append(expect_relay)
            return _passing_probes(expect_relay)

        outcome = run_toggle(
            project,
            enable=True,
            restart_fn=restart,
            verify_fn=verify,
            provision_fn=lambda: RelayProvision(route="build", binary=self._BINARY),
        )

        assert outcome.provisioned_route == "build"
        assert outcome.provisioned_binary == self._BINARY
        assert outcome.changed is False
        assert outcome.reconciled is False
        # The forwarders already named the binary, so no restart is needed —
        # but the relay rung it engages is verified rather than assumed.
        assert restarts == []
        assert verified == [True]
        assert outcome.verified is True
        assert read_last_toggle_state(project) is not None

    def test_converged_project_reports_a_failed_verification_after_provisioning(
        self, project: Path
    ) -> None:
        self._enabled_and_converged(project)

        outcome = run_toggle(
            project,
            enable=True,
            restart_fn=lambda: 0,
            verify_fn=_failing_probes,
            provision_fn=lambda: RelayProvision(route="download", binary=self._BINARY),
        )

        assert outcome.verified is False
        assert outcome.provisioned_route == "download"
        assert any("pre-tool-use-json" in failure for failure in outcome.failures)
        assert outcome.reverted is False

    def test_converged_project_with_a_present_binary_stays_a_no_op(self, project: Path) -> None:
        self._enabled_and_converged(project)

        outcome = run_toggle(
            project,
            enable=True,
            restart_fn=lambda: 0,
            verify_fn=_passing_probes,
            provision_fn=RelayProvision,
        )

        assert outcome == ToggleOutcome(action="on", changed=False, verified=None)

    def test_flip_carries_the_provisioned_route(self, project: Path) -> None:
        outcome = run_toggle(
            project,
            enable=True,
            restart_fn=lambda: 0,
            verify_fn=_passing_probes,
            provision_fn=lambda: RelayProvision(route="build", binary=self._BINARY),
        )

        assert outcome.changed is True
        assert outcome.verified is True
        assert outcome.provisioned_route == "build"
        assert outcome.provisioned_binary == self._BINARY

    def test_reconcile_carries_the_provisioned_route(self, project: Path) -> None:
        # Config says enabled; the forwarders were deployed while it said
        # disabled, so the reconcile rewrites them.
        set_relay_enabled(_config_path(project), True)

        outcome = run_toggle(
            project,
            enable=True,
            restart_fn=lambda: 0,
            verify_fn=_passing_probes,
            provision_fn=lambda: RelayProvision(route="build", binary=self._BINARY),
        )

        assert outcome.reconciled is True
        assert outcome.provisioned_route == "build"

    def test_as_dict_records_the_provisioning(self) -> None:
        outcome = ToggleOutcome(
            action="on",
            changed=False,
            verified=True,
            provisioned_route="build",
            provisioned_binary=self._BINARY,
        )
        record = outcome.as_dict()
        assert record["provisioned_route"] == "build"
        assert record["provisioned_binary"] == self._BINARY


class TestStatusSnapshot:
    def test_status_reports_disabled_state(self, project: Path) -> None:
        snapshot = status_snapshot(project)
        assert snapshot["relay_enabled"] is False
        assert snapshot["nc_enabled"] is False
        # The fixture ships a fake binary; the rung is still the fallback
        # because relay_enabled is false.
        assert snapshot["rung"] == "bash+python3"
        assert snapshot["listener_count"] == 0
        assert snapshot["relay_binary"]["present"] is True
        assert snapshot["last_toggle"] is None

    def test_status_reports_enabled_state_and_binary_facts(self, project: Path) -> None:
        set_relay_enabled(_config_path(project), True)
        binary = project / ".claude" / "hooks-daemon" / "untracked" / "bin" / "hooks-relay"
        binary.parent.mkdir(parents=True, exist_ok=True)
        binary.write_text("#!/bin/bash\nexit 0\n")
        binary.chmod(0o755)

        snapshot = status_snapshot(project)

        assert snapshot["relay_enabled"] is True
        assert snapshot["rung"] == "relay"
        assert snapshot["relay_binary"]["present"] is True
        assert snapshot["relay_binary"]["executable"] is True
        assert snapshot["relay_binary"]["path"] == str(binary)
        assert len(snapshot["relay_binary"]["sha256"]) == 64

    def test_status_relay_enabled_without_binary_reports_fallback_rung(self, project: Path) -> None:
        set_relay_enabled(_config_path(project), True)
        (project / ".claude" / "hooks-daemon" / "untracked" / "bin" / "hooks-relay").unlink()
        snapshot = status_snapshot(project)
        assert snapshot["rung"] == "bash+python3"

    def test_status_includes_last_toggle_result(self, project: Path) -> None:
        run_toggle(project, enable=True, restart_fn=lambda: 0, verify_fn=_passing_probes)
        snapshot = status_snapshot(project)
        assert snapshot["last_toggle"] is not None
        assert snapshot["last_toggle"]["action"] == "on"
        assert snapshot["last_toggle"]["verified"] is True


class TestStateFile:
    def test_state_file_lives_in_the_daemon_untracked_dir(self, project: Path) -> None:
        path = state_file_path(project)
        assert path == (
            project / ".claude" / "hooks-daemon" / "untracked" / "transport-toggle-state.json"
        )

    def test_corrupt_state_file_reads_as_none(self, project: Path) -> None:
        path = state_file_path(project)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{not json")
        assert read_last_toggle_state(project) is None

    def test_outcome_dataclass_round_trips_through_json(self, project: Path) -> None:
        outcome = ToggleOutcome(
            action="on",
            changed=True,
            verified=False,
            failures=["pre-tool-use-json: not JSON"],
            reverted=True,
            revert_verified=True,
        )
        encoded = json.dumps(outcome.as_dict())
        assert json.loads(encoded)["action"] == "on"
