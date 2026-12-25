"""A version range may be given with a leading ``v``; it is named with one ``v`` (GitHub #873)."""

from __future__ import annotations

import argparse
import sys

import pytest

from claude_code_hooks_daemon.daemon import cli


@pytest.mark.parametrize(
    ("verb", "handler"),
    [
        ("check-config-migrations", "cmd_check_config_migrations"),
        ("check-effective-handlers", "cmd_check_effective_handlers"),
        ("check-truth-changes", "cmd_check_truth_changes"),
        ("check-post-upgrade-tasks", "cmd_check_post_upgrade_tasks"),
        ("release-notes", "cmd_release_notes"),
    ],
)
@pytest.mark.parametrize("prefix", ["", "v"])
def test_a_leading_v_is_dropped(
    monkeypatch: pytest.MonkeyPatch, verb: str, handler: str, prefix: str
) -> None:
    seen: list[argparse.Namespace] = []

    def capture(args: argparse.Namespace) -> int:
        seen.append(args)
        return 0

    monkeypatch.setattr(cli, handler, capture)
    argv = ["cli", verb, "--from", f"{prefix}3.80.4", "--to", f"{prefix}3.80.5"]
    monkeypatch.setattr(sys, "argv", argv)
    assert cli.main() == 0
    assert [(args.from_version, args.to_version) for args in seen] == [("3.80.4", "3.80.5")]


@pytest.mark.parametrize("verb", ["check-config-migrations", "check-truth-changes"])
def test_the_header_names_each_version_with_one_v(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], verb: str
) -> None:
    monkeypatch.setattr(sys, "argv", ["cli", verb, "--from", "v3.80.4", "--to", "v3.80.5"])
    cli.main()
    said = capsys.readouterr().out
    assert "v3.80.4 → v3.80.5" in said
    assert "vv" not in said
