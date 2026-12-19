"""write_protected_paths: `go -C` and `make -C` name a working directory, not an operand (#950).

The value after the option was judged as an operand of an unknown command, so a
directory holding a protected file read as something the command could remove.
`cd qa && go get ...` and `git -C qa status` were allowed; `go -C qa get ...` was not.
"""

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use.write_protected_paths import (
    WriteProtectedPathsHandler,
)
from claude_code_hooks_daemon.handlers.registry import apply_handler_options


@pytest.fixture
def root(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "qa").mkdir()
    (tmp_path / "qa" / "record.toml").write_text("x = 1\n")
    (tmp_path / "qa" / "go.mod").write_text("module m\n")
    return tmp_path


@pytest.fixture
def guard(root: Path) -> WriteProtectedPathsHandler:
    handler = WriteProtectedPathsHandler(project_root=root)
    apply_handler_options(handler, {"paths": ["qa/record.toml"]})
    return handler


def _decision(guard: WriteProtectedPathsHandler, root: Path, command: str) -> str:
    event: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(root),
    }
    if not guard.matches(event):
        return "allow"
    return guard.handle(event).decision.value


class TestWorkingDirectoryOptionsAreAllowed:
    """The directory after the option is where the command runs."""

    @pytest.mark.parametrize(
        "template",
        [
            "go -C {root}/qa get example.com/m@v1.2.3",
            "go -C qa get example.com/m@v1.2.3",
            "go -C {root}/qa mod tidy",
            "go -C qa version",
            "go -C qa tool x",
            "make -C {root}/qa test",
            "make -C qa test",
            "make -Cqa test",
            "make --directory=qa test",
            "make --directory qa test",
            "make test -C qa",
            "go --C qa get example.com/m@v1.2.3",
            "go -C=qa mod tidy",
            "go -C qa/.. get example.com/m@v1.2.3",
            "cd {root}/qa && go get example.com/m@v1.2.3",
            "git -C {root}/qa status",
        ],
    )
    def test_allowed(self, guard: WriteProtectedPathsHandler, root: Path, template: str) -> None:
        assert _decision(guard, root, template.format(root=root)) == "allow"


class TestOperandsArePlacedUnderTheDirectory:
    """The option is no cover for an operand that names the protected file."""

    @pytest.mark.parametrize(
        "command",
        [
            "go -C qa run x.go record.toml",
            "go --C qa run x.go record.toml",
            "make -C qa clean record.toml",
            "make -C {root}/qa clean record.toml",
            "make --directory=qa clean record.toml",
            "make -C sub -C ../qa clean record.toml",
            "make clean qa/record.toml -C",
            "make -C qa -- clean record.toml",
            "cd qa && go run x.go record.toml",
        ],
    )
    def test_refused(self, guard: WriteProtectedPathsHandler, root: Path, command: str) -> None:
        assert _decision(guard, root, command.format(root=root)) == "deny"

    def test_an_operand_outside_the_directory_is_not_placed_under_it(
        self, guard: WriteProtectedPathsHandler, root: Path
    ) -> None:
        assert _decision(guard, root, "go -C other run x.go record.toml") == "allow"


class TestAnOptionTheToolDoesNotReadIsNoCover:
    """Only where the tool itself reads the option does it move the command.

    go reads `-C` only as its first argument; later it is passed on to the program.
    make reads no option after `--`. Both shapes stay as strict as without the option.
    """

    @pytest.mark.parametrize(
        "command",
        [
            "go run x.go qa/record.toml -C sub",
            "go run x.go -C sub qa/record.toml",
            "go run -C sub x.go qa/record.toml",
            "make -- -C sub qa/record.toml",
            "make clean -- --directory=sub qa/record.toml",
        ],
    )
    def test_refused(self, guard: WriteProtectedPathsHandler, root: Path, command: str) -> None:
        assert _decision(guard, root, command) == "deny"


class TestADirectoryTheShellWouldExpandIsStillAnOperand:
    """A `-C` value with a variable or `~` cannot be followed.

    The command is then judged as without the option, exactly as on main.
    """

    @pytest.mark.parametrize(
        "command",
        [
            "make -C $D clean qa/record.toml",
            "go -C ~ run x.go qa/record.toml",
        ],
    )
    def test_refused(self, guard: WriteProtectedPathsHandler, root: Path, command: str) -> None:
        assert _decision(guard, root, command) == "deny"


class TestHowEachToolReadsItsOption:
    """Shapes where the tool's own reading decides the directory."""

    def test_make_reads_a_short_option_with_an_equals_sign_as_part_of_the_directory(
        self, guard: WriteProtectedPathsHandler, root: Path
    ) -> None:
        """make's getopt reads `-C=qa` as the directory `=qa`, so `qa/` lies under it."""
        assert _decision(guard, root, "make -C=qa clean qa/record.toml") == "allow"

    def test_go_reads_only_the_first_working_directory_option(
        self, guard: WriteProtectedPathsHandler, root: Path
    ) -> None:
        """The second `-C` is not read as a directory (go itself rejects a repeat)."""
        assert _decision(guard, root, "go -C sub -C qa run x.go record.toml") == "allow"


class TestOtherShapesAreUnchanged:
    """No table entry, no change."""

    @pytest.mark.parametrize("command", ["frobnicate -C qa", "rm -rf qa"])
    def test_refused(self, guard: WriteProtectedPathsHandler, root: Path, command: str) -> None:
        assert _decision(guard, root, command) == "deny"
