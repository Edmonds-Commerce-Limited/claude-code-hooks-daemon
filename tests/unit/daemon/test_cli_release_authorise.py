"""Tests for the ``release-authorise`` CLI verb and its config option."""

from __future__ import annotations

import argparse
import json
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.core.release_authorise import (
    AUTHORISATION_FILE,
    Authorisation,
    ReleaseAuthoriseError,
)
from claude_code_hooks_daemon.daemon.cli import cmd_release_authorise


def _namespace(*, as_json: bool = False) -> argparse.Namespace:
    return argparse.Namespace(teamchat="$evt", team="hooks-daemon", json=as_json)


@pytest.fixture(autouse=True)
def _main_root(tmp_path: Path) -> Iterator[None]:
    """Resolve the main checkout to ``tmp_path`` for every test."""
    with patch("claude_code_hooks_daemon.daemon.cli.main_checkout_root", return_value=tmp_path):
        yield


def _config(root: Path, body: str) -> None:
    (root / ".claude").mkdir()
    (root / ".claude" / "hooks-daemon.yaml").write_text(body)


def _accepted() -> Authorisation:
    return Authorisation(
        event_id="$evt",
        team="hooks-daemon",
        sender="@j:x",
        body_sha256="h",
        args=["patch"],
        accepted_at="2026-12-07T00:00:00+00:00",
        sent_ms=1796665996858,
        valid_until_ms=1796665996858 + 24 * 3600 * 1000,
    )


class TestConfigOption:
    def test_default_route_is_off(self) -> None:
        assert Config().release_authorise.teams == []

    def test_teams_parse(self) -> None:
        config = Config.model_validate({"release_authorise": {"teams": ["a"]}})
        assert config.release_authorise.teams == ["a"]


class TestCmd:
    def test_route_off_by_default(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        assert cmd_release_authorise(_namespace()) == 1
        assert "not allowed" in capsys.readouterr().err

    def test_success_prints_args_and_invoke_line(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _config(tmp_path, "version: '2.0'\nrelease_authorise:\n  teams: [hooks-daemon]\n")
        with patch(
            "claude_code_hooks_daemon.daemon.cli.authorise", return_value=_accepted()
        ) as mocked:
            assert cmd_release_authorise(_namespace()) == 0
        assert mocked.call_args.kwargs["allowed_teams"] == ("hooks-daemon",)
        out = capsys.readouterr().out
        assert "bash .claude/skills/release/invoke.sh patch 'teamchat:$evt'" in out

    def test_success_json(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        _config(tmp_path, "version: '2.0'\nrelease_authorise:\n  teams: [hooks-daemon]\n")
        with patch("claude_code_hooks_daemon.daemon.cli.authorise", return_value=_accepted()):
            assert cmd_release_authorise(_namespace(as_json=True)) == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["args"] == ["patch"]
        assert payload["invoke"] == "bash .claude/skills/release/invoke.sh patch 'teamchat:$evt'"

    def test_refusal_exit_one(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        _config(tmp_path, "version: '2.0'\nrelease_authorise:\n  teams: [hooks-daemon]\n")
        with patch(
            "claude_code_hooks_daemon.daemon.cli.authorise",
            side_effect=ReleaseAuthoriseError("nope"),
        ):
            assert cmd_release_authorise(_namespace()) == 1
        assert "nope" in capsys.readouterr().err

    def test_outside_a_repository_refuses(self, capsys: pytest.CaptureFixture[str]) -> None:
        with patch(
            "claude_code_hooks_daemon.daemon.cli.main_checkout_root",
            side_effect=ReleaseAuthoriseError("not a repo"),
        ):
            assert cmd_release_authorise(_namespace()) == 1
        assert "not a repo" in capsys.readouterr().err

    def test_project_root_option_is_not_accepted(self) -> None:
        from claude_code_hooks_daemon.daemon.cli import build_parser

        with pytest.raises(SystemExit):
            build_parser().parse_args(
                ["release-authorise", "--teamchat", "$e", "--team", "t", "--project-root", "/x"]
            )

    def test_parser_wires_verb(self) -> None:
        from claude_code_hooks_daemon.daemon.cli import build_parser

        args = build_parser().parse_args(
            ["release-authorise", "--teamchat", "$e", "--team", "t", "--json"]
        )
        assert args.func is cmd_release_authorise
        assert (args.teamchat, args.team, args.json) == ("$e", "t", True)
        assert AUTHORISATION_FILE.endswith("release-authorisation.json")


class TestGrantArgs:
    """#646 part C: ``--args`` names the release a standing grant is used for."""

    def test_args_reach_authorise(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        _config(tmp_path, "version: '2.0'\nrelease_authorise:\n  teams: [hooks-daemon]\n")
        namespace = _namespace()
        namespace.args = ["minor", "accept-wip"]
        with patch(
            "claude_code_hooks_daemon.daemon.cli.authorise", return_value=_accepted()
        ) as mocked:
            assert cmd_release_authorise(namespace) == 0
        assert mocked.call_args.kwargs["requested_args"] == ["minor", "accept-wip"]

    def test_no_args_passes_none(self, tmp_path: Path) -> None:
        _config(tmp_path, "version: '2.0'\nrelease_authorise:\n  teams: [hooks-daemon]\n")
        with patch(
            "claude_code_hooks_daemon.daemon.cli.authorise", return_value=_accepted()
        ) as mocked:
            assert cmd_release_authorise(_namespace()) == 0
        assert mocked.call_args.kwargs["requested_args"] is None
