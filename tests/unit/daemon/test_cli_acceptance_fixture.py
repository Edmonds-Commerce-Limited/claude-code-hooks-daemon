"""The ``acceptance-fixture`` CLI verb, end to end through a real playbook (GitHub #1000).

The verb resolves the block from the same generated playbook a release runs, so a
test named in the playbook is the test whose setup it performs. It takes no
content of its own: the parser has no option that could carry any.
"""

import argparse
import json
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.daemon.acceptance_fixture import FixtureRefusedError, find_block
from claude_code_hooks_daemon.daemon.cli import (
    build_parser,
    cmd_acceptance_fixture,
    cmd_generate_playbook,
    cmd_init_config,
)

_TITLE = "FIXTURE-CANARY-ACCEPTANCE-TEST"

_HANDLER_SOURCE = f'''"""Project handler fixture whose acceptance test declares a fixture."""

from typing import Any

from claude_code_hooks_daemon.constants import Priority
from claude_code_hooks_daemon.core import AcceptanceTest, Handler, HookResult, TestType
from claude_code_hooks_daemon.core.hook_result import Decision


class FixtureCanaryHandler(Handler):
    def __init__(self) -> None:
        super().__init__(
            handler_id="fixture-canary-handler",
            priority=Priority.PLAN_WORKFLOW,
            terminal=False,
        )

    def matches(self, hook_input: dict[str, Any]) -> bool:
        return False

    def handle(self, hook_input: dict[str, Any]) -> HookResult:
        return HookResult(decision=Decision.ALLOW)

    def get_claude_md(self) -> str | None:
        return None

    def get_acceptance_tests(self) -> list[AcceptanceTest]:
        return [
            AcceptanceTest(
                title="{_TITLE}",
                command="echo canary",
                description="Declares a fixture for the verb to perform",
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                test_type=TestType.ADVISORY,
                setup_commands=[
                    "mkdir -p untracked/acceptance/canary",
                    "printf 'from the block\\\\n' > untracked/acceptance/canary/f.txt",
                ],
                cleanup_commands=["rm -rf untracked/acceptance/canary"],
            ),
        ]
'''


def _project(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "remote", "add", "origin", "https://example.com/acme/demo-project.git"],
        cwd=tmp_path,
        check=True,
    )
    claude_dir = tmp_path / ".claude"
    (claude_dir / "hooks-daemon").mkdir(parents=True)
    init_args = argparse.Namespace(project_root=tmp_path, minimal=False, force=False)
    assert cmd_init_config(init_args) == 0
    handlers_dir = claude_dir / "project-handlers" / "pre_tool_use"
    handlers_dir.mkdir(parents=True)
    (handlers_dir / "__init__.py").write_text("")
    (handlers_dir / "fixture_canary.py").write_text(_HANDLER_SOURCE)
    config_path = claude_dir / "hooks-daemon.yaml"
    text = config_path.read_text()
    if "project_handlers:" not in text:
        config_path.write_text(
            text + "\nproject_handlers:\n  enabled: true\n  path: .claude/project-handlers\n"
        )
    return tmp_path


def _args(project: Path, phase: str, test: str) -> argparse.Namespace:
    # Disabled handlers included, so the built-in block is found whatever init-config enables.
    return argparse.Namespace(project_root=project, phase=phase, test=test, include_disabled=True)


def _vault_title() -> str:
    from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
        SecretFileGuardHandler,
    )

    [test] = [
        t
        for t in SecretFileGuardHandler().get_acceptance_tests()
        if "encrypted vault file" in t.title
    ]
    return test.title


def _number_of(project: Path, title: str, capsys: pytest.CaptureFixture[str]) -> int:
    args = argparse.Namespace(
        project_root=project,
        include_disabled=True,
        format="json",
        filter_type=None,
        filter_handler=None,
    )
    capsys.readouterr()  # drop init-config's output so only the playbook JSON remains
    assert cmd_generate_playbook(args) == 0
    blocks = json.loads(capsys.readouterr().out)
    return int(find_block(blocks, title)["test_number"])


def _acceptance_files(project: Path) -> list[Path]:
    root = project / "untracked" / "acceptance"
    return [p for p in root.rglob("*") if p.is_file()] if root.exists() else []


class TestTheVerb:
    def test_a_built_in_block_by_title_then_cleanup(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        project = _project(tmp_path)
        capsys.readouterr()

        assert cmd_acceptance_fixture(_args(project, "setup", _vault_title())) == 0
        written = _acceptance_files(project)
        assert written, "the built-in setup wrote nothing"
        assert all(str(p) in capsys.readouterr().out for p in written)

        assert cmd_acceptance_fixture(_args(project, "cleanup", _vault_title())) == 0
        assert not _acceptance_files(project)

    def test_a_built_in_block_by_the_playbook_test_number(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        project = _project(tmp_path)
        number = _number_of(project, _vault_title(), capsys)

        assert cmd_acceptance_fixture(_args(project, "setup", str(number))) == 0
        assert _acceptance_files(project)

    def test_a_project_handlers_block_is_refused_by_name(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        project = _project(tmp_path)
        capsys.readouterr()

        assert cmd_acceptance_fixture(_args(project, "setup", _TITLE)) == 1
        err = capsys.readouterr().err
        assert "built-in" in err and _TITLE in err
        assert not _acceptance_files(project)

    def test_an_unknown_test_fails_and_says_why(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        project = _project(tmp_path)

        assert cmd_acceptance_fixture(_args(project, "setup", "no such test")) == 1
        assert "no acceptance test" in capsys.readouterr().err


class TestFindingByNumber:
    def test_a_number_selects_by_test_number(self) -> None:
        blocks = [{"test_number": 1, "title": "a"}, {"test_number": 2, "title": "b"}]
        assert find_block(blocks, "2")["title"] == "b"

    def test_an_unknown_number_is_refused(self) -> None:
        with pytest.raises(FixtureRefusedError, match="no acceptance test"):
            find_block([{"test_number": 1, "title": "a"}], "9")


class TestTheParserTakesNoContent:
    def test_only_a_phase_and_a_test_are_accepted(self) -> None:
        parser = build_parser()
        parsed = parser.parse_args(["acceptance-fixture", "setup", "12"])
        assert (parsed.phase, parsed.test) == ("setup", "12")
        with pytest.raises(SystemExit):
            parser.parse_args(["acceptance-fixture", "setup", "12", "--content", "x"])

    def test_the_phase_is_closed(self) -> None:
        with pytest.raises(SystemExit):
            build_parser().parse_args(["acceptance-fixture", "command", "12"])
