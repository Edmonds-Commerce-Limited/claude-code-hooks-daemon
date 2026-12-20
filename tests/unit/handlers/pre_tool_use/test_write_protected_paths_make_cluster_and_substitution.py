"""write_protected_paths: make's `-C` as a substitution value or inside a cluster (#973).

`make -C $(pwd) clean kit/x` was allowed while `make -C $D clean kit/x` was refused,
and make's short-option clusters (`-kC work`, `-sC kit`) were not read, so the
directory they name was judged as an operand.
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
    (tmp_path / "kit").mkdir()
    (tmp_path / "kit" / "record.toml").write_text("x = 1\n")
    (tmp_path / "work").mkdir()
    return tmp_path


@pytest.fixture
def guard(root: Path) -> WriteProtectedPathsHandler:
    handler = WriteProtectedPathsHandler(project_root=root)
    apply_handler_options(handler, {"paths": ["kit/record.toml"]})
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


class TestASubstitutionDirectoryIsUncertain:
    """A `$(...)` or backtick value is as unfollowable as a variable."""

    @pytest.mark.parametrize(
        "command",
        [
            "make -C $(pwd) clean kit/record.toml",
            "make -C `pwd` clean kit/record.toml",
            'make -C "$(pwd)" clean kit/record.toml',
            "make -C$(pwd) clean kit/record.toml",
            "make -kC $(pwd) clean kit/record.toml",
            "make --directory=$(pwd) clean kit/record.toml",
            "make -C $D clean kit/record.toml",
            "make -C $(pwd) kit/record.toml",
            'make -C "`pwd`" clean kit/record.toml',
            "go -C $(pwd) run x.go kit/record.toml",
        ],
    )
    def test_refused(self, guard: WriteProtectedPathsHandler, root: Path, command: str) -> None:
        assert _decision(guard, root, command) == "deny"


class TestASubstitutionNamingNothingProtectedIsAllowed:
    """Nothing visible names the protected file, so the unknown directory is no reason."""

    @pytest.mark.parametrize("command", ['make -C "$(pwd)" clean', "make -C $D clean"])
    def test_allowed(self, guard: WriteProtectedPathsHandler, root: Path, command: str) -> None:
        assert _decision(guard, root, command) == "allow"


class TestAHiddenTailUnderAnAllWildcardGlobStaysRefused:
    """A glob with no literal part gives the whole-text fallback nothing to look for.

    The hidden tail records only an unknown cause then; it never turns into an
    allow, because the same command is still refused on what it visibly names.
    """

    @pytest.mark.parametrize("glob", ["**", "*/*", "*"])
    @pytest.mark.parametrize(
        "command", ["make -C $(pwd) clean x", "make -C $(pwd)", "make -C $(pwd) clean"]
    )
    def test_refused(self, root: Path, glob: str, command: str) -> None:
        handler = WriteProtectedPathsHandler(project_root=root)
        apply_handler_options(handler, {"paths": [glob]})
        assert _decision(handler, root, command) == "deny"


class TestAClusterEndingInCNamesTheDirectory:
    """`-kC work` is `-k -C work`."""

    @pytest.mark.parametrize(
        "command",
        [
            "make -kC work clean ../kit/record.toml",
            "make -kCwork clean ../kit/record.toml",
            "make -ksC work clean ../kit/record.toml",
            "make -iC work clean ../kit/record.toml",
            "make clean ../kit/record.toml -kC work",
            "cd work && make -k clean ../kit/record.toml",
        ],
    )
    def test_the_operand_is_placed_under_the_directory(
        self, guard: WriteProtectedPathsHandler, root: Path, command: str
    ) -> None:
        assert _decision(guard, root, command) == "deny"

    @pytest.mark.parametrize(
        "command",
        [
            "make -sC kit clean",
            "make -sCkit clean",
            "make -ksC kit clean",
            "make -skC kit test",
            "cd kit && make -s clean",
        ],
    )
    def test_the_directory_is_not_an_operand(
        self, guard: WriteProtectedPathsHandler, root: Path, command: str
    ) -> None:
        assert _decision(guard, root, command) == "allow"


class TestAClusterWithAValueOptionBeforeC:
    """An option taking a value ends the cluster: what follows is its value."""

    @pytest.mark.parametrize(
        "command",
        [
            # -f takes `Cwork` as the makefile name: no directory change at all.
            "make -fCwork clean kit/record.toml",
            # -j takes `C` ... digits only when attached; `-jC` is -j with value `C`.
            "make -jC work clean kit/record.toml",
            # -I takes the rest of the cluster as an include directory.
            "make -IC kit clean record.toml",
        ],
    )
    def test_refused(self, guard: WriteProtectedPathsHandler, root: Path, command: str) -> None:
        assert _decision(guard, root, command) == "deny"

    def test_a_value_option_with_its_value_then_a_cluster_is_read(
        self, guard: WriteProtectedPathsHandler, root: Path
    ) -> None:
        assert _decision(guard, root, "make -f Makefile -sC kit clean") == "allow"
