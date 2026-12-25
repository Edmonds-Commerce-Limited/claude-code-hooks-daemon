"""write_protected_paths: the operands after a `$(...)` word are judged too (#982).

The shared tokenizer ends a command's words at the first word a command
substitution hides, so `rm $(echo x) kit/record.toml` was read as `rm` with no
operands and allowed. What follows such a word is judged by the protected file's name.
"""

import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
from tests.load_scaling import scaled_seconds

from claude_code_hooks_daemon.handlers.pre_tool_use.write_protected_paths import (
    WriteProtectedPathsHandler,
)
from claude_code_hooks_daemon.handlers.registry import apply_handler_options
from claude_code_hooks_daemon.utils.simple_commands import lift_substitutions, simple_commands


@pytest.fixture
def root(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "kit").mkdir()
    (tmp_path / "kit" / "record.toml").write_text("x = 1\n")
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "file").write_text("y\n")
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


class TestProtectedOperandAfterSubstitutionIsDenied:
    """A substitution word is no cover for the operands after it."""

    @pytest.mark.parametrize(
        "command",
        [
            "rm $(echo x) kit/record.toml",
            "rm `echo x` kit/record.toml",
            "mv $(echo x) kit/record.toml",
            "rm -f $(echo x) other/file kit/record.toml",
            "make clean $(echo x) kit/record.toml",
            "make -kC work $(echo clean) ../kit/record.toml",
            "rm $(echo x) $(echo y) kit/record.toml",
            'rm "$(echo x)" kit/record.toml',
            "rm kit/record.toml",
            "echo ok && rm $(echo x) kit/record.toml",
        ],
    )
    def test_denied(self, guard: WriteProtectedPathsHandler, root: Path, command: str) -> None:
        assert _decision(guard, root, command) == "deny"


class TestAQuoteInACommentOpensNothing:
    """The text of a comment changes nothing on the lines after it (GitHub #984)."""

    @pytest.mark.parametrize(
        "command",
        [
            "echo x # it's\necho 'a $(rm kit/record.toml) b'",
            "# it's\necho 'a $(rm kit/record.toml) b'",
            "echo x;# it's\necho 'a `rm kit/record.toml` b'",
        ],
    )
    def test_quoted_text_after_it_is_allowed(
        self, guard: WriteProtectedPathsHandler, root: Path, command: str
    ) -> None:
        assert _decision(guard, root, command) == "allow"

    @pytest.mark.parametrize(
        "command",
        [
            "echo x # it's\nrm $(echo x) kit/record.toml",
            "echo x # it's\necho $(rm kit/record.toml)",
            "echo a#b $(rm $(echo x) kit/record.toml)",
            "echo \\ #'x' $(rm kit/record.toml)",
            "echo ' # ' $(rm $(echo x) kit/record.toml)",
            'echo " # $(rm $(echo x) kit/record.toml)"',
            # A `#` that bash reads as text hides nothing behind it (#1171).
            "echo ${x% #*} && rm $(echo x) kit/record.toml",
            "y=${x%% #*}; rm $(echo x) kit/record.toml",
            "echo ${x/ # /_} && rm $(echo x) kit/record.toml",
            "[[ $a =~ (#|b) ]] && rm $(echo x) kit/record.toml",
            "echo ${x% #*} && cat a > kit/record.toml",
            "echo ${x%#*} && cat a > kit/record.toml",
            "[[ $a =~ (#|b) ]] && echo b > kit/record.toml",
            "(( 1 #2 )); echo b > kit/record.toml",
            "echo a@(#|b); echo b > kit/record.toml",
            '[[ $x == "]]" || $a =~ (#|b) ]]; rm $(echo x) kit/record.toml',
            "[[ $a =~ [[:alpha:]] || $a =~ (#|b) ]]; rm $(echo x) kit/record.toml",
        ],
    )
    def test_what_runs_stays_denied(
        self, guard: WriteProtectedPathsHandler, root: Path, command: str
    ) -> None:
        assert _decision(guard, root, command) == "deny"


class TestAQuoteInAHereDocumentOpensNothing:
    """An unquoted here-document's body has no quotes and no comments, only expansions."""

    @pytest.mark.parametrize(
        "command",
        [
            "cat <<EOF\nit's\nEOF\nrm $(echo x) kit/record.toml",
            'cat <<EOF\n5" wide\nEOF\nrm $(echo x) kit/record.toml',
            "cat <<-EOF\n\tit's\n\tEOF\nrm `echo x` kit/record.toml",
            "cat <<A; cat <<B\nit's\nA\nit's not\nB\nrm $(echo x) kit/record.toml",
            "cat <<EOF\n'$(rm kit/record.toml)'\nEOF",
            "cat <<EOF\n# $(rm $(echo x) kit/record.toml)\nEOF",
            "cat <<'EOF'\nit's\nEOF\nrm $(echo x) kit/record.toml",
            "bash <<EOF\nrm $(echo x) 'kit/record.toml'\necho it's\nEOF",
        ],
    )
    def test_what_runs_is_denied(
        self, guard: WriteProtectedPathsHandler, root: Path, command: str
    ) -> None:
        assert _decision(guard, root, command) == "deny"

    @pytest.mark.parametrize(
        "command",
        [
            "cat <<EOF\nit's rm $(echo x) kit/record.toml\nEOF",
            "cat <<EOF\nit's\nEOF\necho 'a $(rm kit/record.toml) b'",
            "cat <<EOF\nit's\nEOF\nrm $(echo x) other/file",
        ],
    )
    def test_what_only_stands_there_is_allowed(
        self, guard: WriteProtectedPathsHandler, root: Path, command: str
    ) -> None:
        assert _decision(guard, root, command) == "allow"


class TestOrdinarySubstitutionIsAllowed:
    """A substitution with no protected name after it is judged as before."""

    @pytest.mark.parametrize(
        "command",
        [
            "rm $(echo x) other/file",
            "make clean $(echo x) other/file",
            "rm `echo x` other/file",
            "mv $(echo x) other/file",
            "rm $(echo x)",
            "echo $(echo x) kit/record.toml",
            "cat $(echo x) kit/record.toml",
        ],
    )
    def test_allowed(self, guard: WriteProtectedPathsHandler, root: Path, command: str) -> None:
        assert _decision(guard, root, command) == "allow"


class TestNothingMainRefusedIsAllowed:
    """The lifted view only adds to what the unlifted one refuses (#982 review)."""

    @pytest.mark.parametrize(
        "command",
        [
            "echo $(ls kit/record.toml) | xargs rm",
            "echo `ls kit/record.toml` | xargs rm",
            "printf '%s\\n' $(echo kit/record.toml) | xargs rm",
            "echo $(echo kit/record.toml) | tee /dev/null | xargs rm",
            "$(cat kit/record.toml) | xargs rm",
            "ls $(echo kit) | xargs -I{} rm kit/{}",
            "echo $(find kit -name record.toml) | xargs rm -f",
            "rm kit/`echo record.toml`",
            "sed $(echo -i) 's/a/b/' kit/record.toml",
            "sort $(echo -o) kit/record.toml kit/record.toml",
            "git show $(echo HEAD) -- kit/record.toml",
        ],
    )
    def test_denied(self, guard: WriteProtectedPathsHandler, root: Path, command: str) -> None:
        assert _decision(guard, root, command) == "deny"


class TestHostileInputStaysBounded:
    """Unclosed and deeply nested substitutions neither blow up nor stall."""

    def test_unclosed_substitution_repeated_is_fast(
        self, guard: WriteProtectedPathsHandler, root: Path
    ) -> None:
        start = time.monotonic()
        _decision(guard, root, "echo " + "$( " * 2000)
        assert time.monotonic() - start < scaled_seconds(2)

    def test_deep_nesting_does_not_raise(
        self, guard: WriteProtectedPathsHandler, root: Path
    ) -> None:
        depth = 800
        command = "rm " + "$(echo " * depth + "x" + ")" * depth + " kit/record.toml"
        # Past the lift cap the unlifted view alone judges it, as on main, which
        # allows this shape.
        assert _decision(guard, root, command) == "allow"

    def test_moderate_nesting_is_judged(
        self, guard: WriteProtectedPathsHandler, root: Path
    ) -> None:
        command = "rm " + "$(echo " * 10 + "x" + ")" * 10 + " kit/record.toml"
        assert _decision(guard, root, command) == "deny"


class TestLiftSubstitutions:
    """The lifting itself."""

    def test_lifts_body_onto_own_line(self) -> None:
        assert lift_substitutions("rm $(echo x) f") == "rm __substitution__ f\necho x"

    def test_unclosed_is_left_as_written(self) -> None:
        assert lift_substitutions("echo $( x") == "echo $( x"

    def test_single_quoted_is_not_lifted(self) -> None:
        assert lift_substitutions("echo '$(x)'") == "echo '$(x)'"

    def test_unclosed_repeated_is_linear(self) -> None:
        start = time.monotonic()
        lift_substitutions("echo " + "$( " * 2000)
        assert time.monotonic() - start < scaled_seconds(1)

    def test_deep_nesting_does_not_raise(self) -> None:
        text = "rm " + "$(echo " * 800 + "x" + ")" * 800
        assert isinstance(lift_substitutions(text), str)

    def test_unlifted_view_keeps_the_split(self) -> None:
        plain = simple_commands("rm $(echo x) f", known_verbs=frozenset({"rm"}))
        assert [c.verb for c in plain] == ["rm", "echo", "f"]
        lifted = simple_commands("rm $(echo x) f", known_verbs=frozenset({"rm"}), lift=True)
        assert lifted[0].operands == ("__substitution__", "f")
