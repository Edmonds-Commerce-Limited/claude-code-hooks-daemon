"""GitHub #972: a literal handed to a file-open or path-building call is a path.

#969 lets a dotted identifier-shaped token in authored non-shell source through
when no file of that name exists. A string literal that is the argument of a
known file-open or path-building call is a path whatever its shape, so it is
judged as a path. A dotted token anywhere else stays an identifier.
Synthetic fixtures only: protected words are assembled at run time.
"""

from __future__ import annotations

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_dotted_identifier import (
    _edit,
    _write,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_quoted_text import (
    Project,
    project,
)

from claude_code_hooks_daemon.core import Decision

_ = project

_PLURAL = "sec" + "ret" + "s"
_NAME = f"app.{_PLURAL}.local"

CALL_DENIED = [
    ("rules.py", f'f = open("{_NAME}")\n'),
    ("rules.py", f"f = open('{_NAME}', 'rb')\n"),
    ("rules.py", f'p = os.path.join(d, "{_NAME}")\n'),
    ("rules.py", f'p = os.path.join(os.path.dirname(f), "{_NAME}")\n'),
    ("rules.py", f'p = pathlib.Path("{_NAME}")\n'),
    ("rules.py", f'p = Path(base) / "{_NAME}"\n'),
    ("rules.py", f'p = base.joinpath("{_NAME}")\n'),
    ("rules.py", f'p = "./" + "{_NAME}"\n'),
    ("rules.go", f'f, err := os.Open("{_NAME}")\n'),
    ("rules.go", f'b, err := os.ReadFile("{_NAME}")\n'),
    ("rules.go", f'p := filepath.Join(dir, "{_NAME}")\n'),
    ("rules.go", f'p := "./" + "{_NAME}"\n'),
    ("rules.go", f"b, err := os.ReadFile(`{_NAME}`)\n"),
    ("rules.js", f'const b = fs.readFileSync("{_NAME}");\n'),
    ("rules.ts", f"const b = fs.readFileSync('{_NAME}', 'utf8');\n"),
    ("rules.ts", f"const p = path.join(dir, '{_NAME}');\n"),
    ("rules.ts", f"const p = './' + '{_NAME}';\n"),
]

IDENTIFIER_ALLOWED = [
    ("rules.py", f'RULE_ID = "{_NAME}"\n'),
    ("rules.py", f'CONFIG = {{ "{_NAME}": 1 }}\n'),
    ("rules.py", f'log.info("loaded {_NAME}")\n'),
    ("rules.py", f'name = "{_NAME}"\nf = open(name)\n'),
    ("rules.go", f'const ruleID = "{_NAME}"\n'),
    ("rules.go", f'log.Printf("rule %s", "{_NAME}")\n'),
    ("rules.ts", f"const rules = {{ '{_NAME}': true }};\n"),
    ("rules.ts", f"console.log('{_NAME}');\n"),
]


_WORD = "sec" + "ret"

PREFIX_ALLOWED = [
    # GitHub #969 reopened: a dotted id prefix ending in a dot, in a table row.
    ("rules.go", f'\t{{"tool.{_PLURAL}.", "{_WORD}"}},\n'),
    ("rules.go", f'\t{{"tool.{_PLURAL}.found", "{_WORD}"}},\n'),
    ("rules.go", '\t{"tool.rules.", "rules"},\n'),
    ("rules.py", f'PREFIXES = ["tool.{_PLURAL}.", "{_WORD}"]\n'),
    ("rules.ts", f"const p = ['tool.{_PLURAL}.', '{_WORD}'];\n"),
]


ANCHORING_ALLOWED = [
    # A path call earlier on the line that is already closed does not wrap the literal.
    ("rules.py", f'print(open(p).read(), "tool.{_PLURAL}.found")\n'),
    ("rules.py", f'log(Path(x), "tool.{_PLURAL}.found")\n'),
    ("rules.py", f'log(os.path.join(a, b), ["tool.{_PLURAL}.found"])\n'),
    ("rules.go", f'\t{{"app.{_PLURAL}.", "{_WORD}"}},\n'),
]

ANCHORING_DENIED = [
    ("rules.py", f'f = open(f"app.{_PLURAL}.local")\n'),
    ("rules.py", f'p = Path(r"app.{_PLURAL}.local")\n'),
    ("rules.py", f'f = io.open("app.{_PLURAL}.local")\n'),
    ("rules.py", f'f = gzip.open("app.{_PLURAL}.local")\n'),
    ("rules.py", f'f = codecs.open("app.{_PLURAL}.local", "r")\n'),
    ("rules.py", f'print(open(p).read(), os.path.join(d, "app.{_PLURAL}.local"))\n'),
]


class TestPathCallAnchoring:
    @pytest.mark.parametrize(("name", "text"), ANCHORING_ALLOWED)
    def test_a_literal_outside_the_path_call_is_an_identifier(
        self, project: Project, name: str, text: str
    ) -> None:
        assert _edit(project, name, text) == Decision.ALLOW

    @pytest.mark.parametrize(("name", "text"), ANCHORING_DENIED)
    def test_a_literal_in_the_wrapping_path_call_denies(
        self, project: Project, name: str, text: str
    ) -> None:
        assert _edit(project, name, text) == Decision.DENY


class TestTheCallSearchIsBounded:
    """The walk back to the wrapping call reads a bounded window, so it stays linear.

    It runs for every literal on every authored line: an unbounded walk made a
    long generated line (thousands of literals in one call) take seconds.
    """

    def test_a_call_opened_beyond_the_window_is_not_read(self, project: Project) -> None:
        filler = ", ".join(["x"] * 400)
        text = f'f = open({filler}, "app.{_PLURAL}.local")\n'
        assert _edit(project, "rules.py", text) == Decision.ALLOW

    def test_a_call_opened_inside_the_window_still_denies(self, project: Project) -> None:
        filler = ", ".join(["x"] * 20)
        text = f'f = open({filler}, "app.{_PLURAL}.local")\n'
        assert _edit(project, "rules.py", text) == Decision.DENY


class TestTrailingDotIdentifierPrefix:
    @pytest.mark.parametrize(("name", "text"), PREFIX_ALLOWED)
    def test_prefix_ending_in_a_dot_is_an_identifier(
        self, project: Project, name: str, text: str
    ) -> None:
        assert _edit(project, name, text) == Decision.ALLOW

    @pytest.mark.parametrize(
        ("name", "text"),
        [
            ("rules.go", f'\t{{"tool.{_WORD}.", "x"}},\n'),
            ("rules.go", f'\t{{"vault/tool.{_PLURAL}.", "x"}},\n'),
            ("rules.go", f'f, err := os.Open("tool.{_PLURAL}.")\n'),
        ],
    )
    def test_a_real_path_still_denies(self, project: Project, name: str, text: str) -> None:
        assert _edit(project, name, text) == Decision.DENY


class TestOpenCallLiteralIsAPath:
    @pytest.mark.parametrize(("name", "text"), CALL_DENIED)
    def test_literal_argument_of_a_path_call_denies_on_edit(
        self, project: Project, name: str, text: str
    ) -> None:
        assert _edit(project, name, text) == Decision.DENY

    @pytest.mark.parametrize(("name", "text"), CALL_DENIED)
    def test_literal_argument_of_a_path_call_denies_on_write(
        self, project: Project, name: str, text: str
    ) -> None:
        assert _write(project, name, "head\n" + text) == Decision.DENY

    @pytest.mark.parametrize(("name", "text"), IDENTIFIER_ALLOWED)
    def test_the_same_token_outside_a_path_call_stays_an_identifier(
        self, project: Project, name: str, text: str
    ) -> None:
        assert _edit(project, name, text) == Decision.ALLOW

    def test_a_non_protected_literal_in_open_is_allowed(self, project: Project) -> None:
        assert _edit(project, "rules.py", 'f = open("app.config.local")\n') == Decision.ALLOW

    def test_a_non_protected_literal_in_a_go_open_is_allowed(self, project: Project) -> None:
        assert _edit(project, "rules.go", 'f, err := os.Open("app.config.local")\n') == (
            Decision.ALLOW
        )
