"""The release CI check: the tagged commit must be the commit CI passed (Plan 00476 Design 7).

``untracked/release-state.json`` records the release pull request's CI run.
Resuming ``/release`` runs the checker, which refuses (non-zero exit, one named
reason) unless the record exists, is well formed, concluded ``success``, tested
exactly the commit about to be tagged, and still reads the same on GitHub.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SCRIPT = _REPO_ROOT / "scripts" / "release" / "check_release_ci.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_release_ci", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_release_ci"] = module
    spec.loader.exec_module(module)
    return module


check = _load()

SHA = "a" * 40
OTHER_SHA = "b" * 40


def _record(**overrides: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        "pr_number": 12,
        "run_id": 987654,
        "head_sha": SHA,
        "conclusion": "success",
    }
    record.update(overrides)
    return record


def _state(ci: Any = None, **extra: Any) -> dict[str, Any]:
    state: dict[str, Any] = {
        "version": "3.60.0",
        "authorised_by_human_at": "2026-10-22T10:00:00Z",
        "last_completed_step": 8,
        "notes": "scope confirmed",
        "authorised_by": "terminal",
    }
    if ci is not None:
        state["ci"] = ci
    state.update(extra)
    return state


def _live(conclusion: str = "success", head_sha: str = SHA) -> Any:
    def fetch(run_id: int) -> dict[str, str]:
        return {"conclusion": conclusion, "headSha": head_sha}

    return fetch


class TestParseCiRecord:
    def test_accepts_a_complete_record(self) -> None:
        record = check.parse_ci_record(_state(_record()))
        assert (record.pr_number, record.run_id, record.head_sha) == (12, 987654, SHA)
        assert record.conclusion == "success"

    def test_state_without_ci_is_an_error(self) -> None:
        with pytest.raises(check.ReleaseCiError, match="no-ci-record"):
            check.parse_ci_record(_state())

    def test_ci_must_be_an_object(self) -> None:
        with pytest.raises(check.ReleaseCiError, match="malformed-ci-record"):
            check.parse_ci_record(_state(ci="green"))

    @pytest.mark.parametrize("missing", ["pr_number", "run_id", "head_sha", "conclusion"])
    def test_missing_field_is_an_error(self, missing: str) -> None:
        record = _record()
        del record[missing]
        with pytest.raises(check.ReleaseCiError, match="malformed-ci-record.*" + missing):
            check.parse_ci_record(_state(record))

    def test_unknown_field_is_an_error_not_ignored(self) -> None:
        with pytest.raises(check.ReleaseCiError, match="malformed-ci-record.*surprise"):
            check.parse_ci_record(_state(_record(surprise=1)))

    @pytest.mark.parametrize(
        "field,value",
        [
            ("pr_number", "12"),
            ("pr_number", 0),
            ("pr_number", True),
            ("run_id", -1),
            ("run_id", 1.5),
            ("head_sha", "abc123"),
            ("head_sha", "G" * 40),
            ("head_sha", 5),
            ("conclusion", ""),
            ("conclusion", None),
        ],
    )
    def test_wrongly_typed_field_is_an_error(self, field: str, value: Any) -> None:
        with pytest.raises(check.ReleaseCiError, match="malformed-ci-record.*" + field):
            check.parse_ci_record(_state(_record(**{field: value})))


class TestVerify:
    def test_passes_when_recorded_live_and_head_all_agree(self) -> None:
        check.verify(_state(_record()), head_sha=SHA, fetch_run=_live())

    def test_recorded_conclusion_not_success(self) -> None:
        with pytest.raises(check.ReleaseCiError, match="ci-not-green"):
            check.verify(
                _state(_record(conclusion="failure")), head_sha=SHA, fetch_run=_live("failure")
            )

    def test_head_moved_since_ci_passed(self) -> None:
        with pytest.raises(check.ReleaseCiError, match="head-not-tested") as caught:
            check.verify(_state(_record()), head_sha=OTHER_SHA, fetch_run=_live())
        assert SHA in str(caught.value) and OTHER_SHA in str(caught.value)

    def test_live_run_conclusion_differs_from_record(self) -> None:
        with pytest.raises(check.ReleaseCiError, match="live-run-mismatch.*conclusion"):
            check.verify(_state(_record()), head_sha=SHA, fetch_run=_live("cancelled"))

    def test_live_run_tested_a_different_commit(self) -> None:
        with pytest.raises(check.ReleaseCiError, match="live-run-mismatch.*headSha"):
            check.verify(_state(_record()), head_sha=SHA, fetch_run=_live(head_sha=OTHER_SHA))

    def test_live_lookup_failure_is_loud_not_a_pass(self) -> None:
        def broken(run_id: int) -> dict[str, str]:
            raise check.ReleaseCiError("live-run-unavailable: gh exited 1")

        with pytest.raises(check.ReleaseCiError, match="live-run-unavailable"):
            check.verify(_state(_record()), head_sha=SHA, fetch_run=broken)

    def test_live_payload_missing_fields_is_an_error(self) -> None:
        def partial(run_id: int) -> dict[str, str]:
            return {"conclusion": "success"}

        with pytest.raises(check.ReleaseCiError, match="live-run-mismatch.*headSha"):
            check.verify(_state(_record()), head_sha=SHA, fetch_run=partial)


class TestLoadState:
    def test_missing_file_is_an_error(self, tmp_path: Path) -> None:
        with pytest.raises(check.ReleaseCiError, match="no-state-file"):
            check.load_state(tmp_path / "release-state.json")

    def test_invalid_json_is_an_error(self, tmp_path: Path) -> None:
        path = tmp_path / "release-state.json"
        path.write_text("{not json")
        with pytest.raises(check.ReleaseCiError, match="unreadable-state-file"):
            check.load_state(path)

    def test_non_object_is_an_error(self, tmp_path: Path) -> None:
        path = tmp_path / "release-state.json"
        path.write_text("[]")
        with pytest.raises(check.ReleaseCiError, match="unreadable-state-file"):
            check.load_state(path)

    def test_reads_an_object(self, tmp_path: Path) -> None:
        path = tmp_path / "release-state.json"
        path.write_text(json.dumps(_state(_record())))
        assert check.load_state(path)["version"] == "3.60.0"


class TestFetchLiveRun:
    def test_parses_gh_run_view_json(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[list[str]] = []

        class Done:
            returncode = 0
            stdout = json.dumps({"conclusion": "success", "headSha": SHA})
            stderr = ""

        def fake_run(cmd: list[str], **_: Any) -> Done:
            calls.append(cmd)
            return Done()

        monkeypatch.setattr(check.subprocess, "run", fake_run)
        assert check.fetch_live_run(55) == {"conclusion": "success", "headSha": SHA}
        assert calls == [["gh", "run", "view", "55", "--json", "conclusion,headSha"]]

    def test_gh_failure_is_an_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        class Failed:
            returncode = 1
            stdout = ""
            stderr = "HTTP 404"

        monkeypatch.setattr(check.subprocess, "run", lambda *a, **k: Failed())
        with pytest.raises(check.ReleaseCiError, match="live-run-unavailable.*HTTP 404"):
            check.fetch_live_run(55)

    def test_gh_non_json_is_an_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        class Garbled:
            returncode = 0
            stdout = "oops"
            stderr = ""

        monkeypatch.setattr(check.subprocess, "run", lambda *a, **k: Garbled())
        with pytest.raises(check.ReleaseCiError, match="live-run-unavailable"):
            check.fetch_live_run(55)


def _surfaces(
    root: Path, version: str = "3.60.0", released: str | None = "{}", current: str = "{}"
) -> Path:
    surfaces = root / "config_surfaces"
    surfaces.mkdir(parents=True, exist_ok=True)
    (surfaces / "current.json").write_text(current, encoding="utf-8")
    if released is not None:
        (surfaces / f"v{version}.json").write_text(released, encoding="utf-8")
    return surfaces


class TestReleaseSurface:
    """The release's config surface is the tree's current one when it is tagged.

    After a release, main keeps the version while current.json moves on, so only
    the pre-tag gate can demand the two agree: merges are frozen then.
    """

    def test_a_snapshot_equal_to_current_passes(self, tmp_path: Path) -> None:
        check.check_release_surface(_state(), _surfaces(tmp_path))

    def test_a_snapshot_behind_current_refuses(self, tmp_path: Path) -> None:
        surfaces = _surfaces(tmp_path, released='{"a": 1}', current='{"a": 1, "b": 2}')
        with pytest.raises(check.ReleaseCiError, match="surface-stale: v3.60.0.json"):
            check.check_release_surface(_state(), surfaces)

    def test_a_missing_snapshot_refuses(self, tmp_path: Path) -> None:
        surfaces = _surfaces(tmp_path, released=None)
        with pytest.raises(check.ReleaseCiError, match="surface-missing: v3.60.0.json"):
            check.check_release_surface(_state(), surfaces)

    def test_a_state_without_a_version_refuses(self, tmp_path: Path) -> None:
        state = _state()
        del state["version"]
        with pytest.raises(check.ReleaseCiError, match="surface-unchecked"):
            check.check_release_surface(state, _surfaces(tmp_path))

    def test_a_missing_current_surface_refuses_without_a_traceback(self, tmp_path: Path) -> None:
        surfaces = _surfaces(tmp_path)
        (surfaces / "current.json").unlink()
        with pytest.raises(check.ReleaseCiError, match="surface-unreadable: current.json"):
            check.check_release_surface(_state(), surfaces)

    def test_an_unreadable_snapshot_refuses_without_a_traceback(self, tmp_path: Path) -> None:
        surfaces = _surfaces(tmp_path)
        (surfaces / "v3.60.0.json").unlink()
        (surfaces / "v3.60.0.json").mkdir()
        with pytest.raises(
            check.ReleaseCiError, match="surface-(unreadable|missing): v3.60.0.json"
        ):
            check.check_release_surface(_state(), surfaces)

    def test_a_snapshot_differing_only_in_line_endings_is_stale(self, tmp_path: Path) -> None:
        surfaces = _surfaces(tmp_path, released='{\r\n"a": 1\r\n}', current='{\n"a": 1\n}')
        with pytest.raises(check.ReleaseCiError, match="surface-stale"):
            check.check_release_surface(_state(), surfaces)


class TestMain:
    def _write(self, tmp_path: Path, state: dict[str, Any], route: str = "terminal") -> Path:
        path = tmp_path / "untracked" / "release-state.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state))
        (tmp_path / check.ROUTE_FILE).write_text(route + "\n", encoding="utf-8")
        _surfaces(tmp_path)
        return path

    def test_a_route_mismatch_exits_nonzero(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = self._write(tmp_path, _state(_record()), route="teamchat:$evt1")
        code = check.main(["--state-file", str(path)], head_resolver=lambda: SHA, fetch_run=_live())
        assert code == 1
        assert "route-mismatch" in capsys.readouterr().err

    def test_green_exits_zero(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        path = self._write(tmp_path, _state(_record()))
        code = check.main(
            ["--state-file", str(path)],
            head_resolver=lambda: SHA,
            fetch_run=_live(),
            surfaces_dir=tmp_path / "config_surfaces",
        )
        assert code == 0
        assert "release-ci: ok" in capsys.readouterr().out

    def test_a_stale_surface_exits_nonzero(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = self._write(tmp_path, _state(_record()))
        _surfaces(tmp_path, released="{}", current='{"b": 2}')
        code = check.main(
            ["--state-file", str(path)],
            head_resolver=lambda: SHA,
            fetch_run=_live(),
            surfaces_dir=tmp_path / "config_surfaces",
        )
        assert code == 1
        assert "release-ci: surface-stale" in capsys.readouterr().err

    def test_mismatch_exits_nonzero_with_one_line_reason(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = self._write(tmp_path, _state(_record()))
        code = check.main(
            ["--state-file", str(path)],
            head_resolver=lambda: OTHER_SHA,
            fetch_run=_live(),
            surfaces_dir=tmp_path / "config_surfaces",
        )
        err = capsys.readouterr().err.strip().splitlines()
        assert code == 1
        assert len(err) == 1 and err[0].startswith("release-ci: head-not-tested")

    def test_missing_state_file_exits_nonzero(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code = check.main(
            ["--state-file", str(tmp_path / "absent.json")],
            head_resolver=lambda: SHA,
            fetch_run=_live(),
        )
        assert code == 1
        assert "no-state-file" in capsys.readouterr().err


class TestResolveHead:
    def test_returns_git_rev_parse_output(self, monkeypatch: pytest.MonkeyPatch) -> None:
        class Done:
            returncode = 0
            stdout = SHA + "\n"
            stderr = ""

        monkeypatch.setattr(check.subprocess, "run", lambda *a, **k: Done())
        assert check.resolve_head() == SHA

    def test_git_failure_is_an_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        class Failed:
            returncode = 128
            stdout = ""
            stderr = "not a repo"

        monkeypatch.setattr(check.subprocess, "run", lambda *a, **k: Failed())
        with pytest.raises(check.ReleaseCiError, match="head-unresolvable"):
            check.resolve_head()


class TestAuthorisationConsumed:
    """#646 review ruling 1: a teamchat release that skipped the Stage 0 consume never tags.

    The used file sits at the main checkout, the state file's grandparent.
    """

    EVENT = "$evt1"

    def _used(self, root: Path, event: str) -> None:
        used = root / check.USED_AUTHORISATION_FILE
        used.parent.mkdir(parents=True, exist_ok=True)
        used.write_text(json.dumps({"event_id": event}), encoding="utf-8")

    def test_terminal_needs_no_consume(self, tmp_path: Path) -> None:
        check.check_authorisation_consumed(_state(), tmp_path)

    def test_teamchat_without_the_used_file_refuses(self, tmp_path: Path) -> None:
        with pytest.raises(check.ReleaseCiError, match="authorisation-not-consumed"):
            check.check_authorisation_consumed(
                _state(authorised_by=f"teamchat:{self.EVENT}"), tmp_path
            )

    def test_teamchat_with_another_events_used_file_refuses(self, tmp_path: Path) -> None:
        self._used(tmp_path, "$other")
        with pytest.raises(check.ReleaseCiError, match="authorisation-not-consumed"):
            check.check_authorisation_consumed(
                _state(authorised_by=f"teamchat:{self.EVENT}"), tmp_path
            )

    def test_teamchat_with_its_used_file_passes(self, tmp_path: Path) -> None:
        self._used(tmp_path, self.EVENT)
        check.check_authorisation_consumed(_state(authorised_by=f"teamchat:{self.EVENT}"), tmp_path)

    def test_a_grant_expiring_after_stage_0_still_reaches_tagging(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The grant's until gates the START only: a release that consumed its
        authorisation in time still tags after the window has closed."""
        from claude_code_hooks_daemon.core import release_authorise

        until_ms = 1_765_000_000_000
        pending = tmp_path / release_authorise.AUTHORISATION_FILE
        pending.parent.mkdir(parents=True, exist_ok=True)
        pending.write_text(
            json.dumps(
                {
                    "event_id": self.EVENT,
                    "args": ["minor", "accept-wip"],
                    "sent_ms": until_ms - 3_600_000,
                    "valid_until_ms": until_ms,
                    "grant": True,
                    "grant_uses": 1,
                }
            ),
            encoding="utf-8",
        )
        release_authorise.consume_authorisation(tmp_path, self.EVENT, now_ms=until_ms - 300_000)
        monkeypatch.setattr("time.time", lambda: (until_ms + 3_900_000) / 1000)
        check.check_authorisation_consumed(_state(authorised_by=f"teamchat:{self.EVENT}"), tmp_path)

    @pytest.mark.parametrize("value", [None, "", "teamchat:", "someone", 5])
    def test_a_missing_or_unknown_route_refuses(self, tmp_path: Path, value: Any) -> None:
        state = _state()
        if value is None:
            del state["authorised_by"]
        else:
            state["authorised_by"] = value
        with pytest.raises(check.ReleaseCiError, match="authorised-by"):
            check.check_authorisation_consumed(state, tmp_path)

    def test_a_pending_file_for_this_event_refuses_even_after_an_earlier_use(
        self, tmp_path: Path
    ) -> None:
        # Grant G, uses >= 2: use 1 consumed (used.json names G); use 2 was
        # authorised and its Stage 0 skipped --consume, so G is pending again.
        self._used(tmp_path, self.EVENT)
        pending = tmp_path / check.AUTHORISATION_FILE
        pending.write_text(json.dumps({"event_id": self.EVENT}), encoding="utf-8")
        with pytest.raises(check.ReleaseCiError, match="authorisation-not-consumed"):
            check.check_authorisation_consumed(
                _state(authorised_by=f"teamchat:{self.EVENT}"), tmp_path
            )

    def test_an_unreadable_pending_file_refuses(self, tmp_path: Path) -> None:
        self._used(tmp_path, self.EVENT)
        (tmp_path / check.AUTHORISATION_FILE).write_text("{", encoding="utf-8")
        with pytest.raises(check.ReleaseCiError, match="authorisation-not-consumed"):
            check.check_authorisation_consumed(
                _state(authorised_by=f"teamchat:{self.EVENT}"), tmp_path
            )

    def test_a_pending_file_for_another_event_does_not_block(self, tmp_path: Path) -> None:
        self._used(tmp_path, self.EVENT)
        (tmp_path / check.AUTHORISATION_FILE).write_text(
            json.dumps({"event_id": "$next"}), encoding="utf-8"
        )
        check.check_authorisation_consumed(_state(authorised_by=f"teamchat:{self.EVENT}"), tmp_path)

    def test_a_run_that_skipped_consume_cannot_reach_tagging(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        state_file = tmp_path / "untracked" / "release-state.json"
        state_file.parent.mkdir(parents=True)
        state_file.write_text(
            json.dumps(_state(_record(), authorised_by=f"teamchat:{self.EVENT}")), encoding="utf-8"
        )
        (tmp_path / check.ROUTE_FILE).write_text(f"teamchat:{self.EVENT}\n", encoding="utf-8")
        code = check.main(
            ["--state-file", str(state_file)], head_resolver=lambda: SHA, fetch_run=_live()
        )
        assert code == 1
        assert "authorisation-not-consumed" in capsys.readouterr().err


class TestRouteRecorded:
    """#657: the state file's route must match the one invoke.sh recorded itself."""

    def _route(self, root: Path, text: str) -> None:
        path = root / check.ROUTE_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_a_matching_terminal_route_passes(self, tmp_path: Path) -> None:
        self._route(tmp_path, "terminal\n")
        check.check_route_recorded(_state(), tmp_path)

    def test_a_matching_teamchat_route_passes(self, tmp_path: Path) -> None:
        self._route(tmp_path, "teamchat:$evt1\n")
        check.check_route_recorded(_state(authorised_by="teamchat:$evt1"), tmp_path)

    def test_a_missing_record_refuses(self, tmp_path: Path) -> None:
        with pytest.raises(check.ReleaseCiError, match="no-route-record"):
            check.check_route_recorded(_state(), tmp_path)

    def test_a_teamchat_start_reported_as_terminal_refuses(self, tmp_path: Path) -> None:
        self._route(tmp_path, "teamchat:$evt1\n")
        with pytest.raises(check.ReleaseCiError, match="route-mismatch"):
            check.check_route_recorded(_state(), tmp_path)
