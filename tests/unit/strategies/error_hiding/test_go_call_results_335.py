"""A discarded last result that is no error hides nothing (GitHub #335).

``i, _ := slices.BinarySearch(xs, v)`` throws a found flag away. The guard cannot type-check, so
it allows a call only when it knows the last result: a listed function of the standard library, or
one declared in the same package. Every other discarded last result is refused as before.
"""

from pathlib import Path

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use.error_hiding_blocker import (
    ErrorHidingBlockerHandler,
)
from claude_code_hooks_daemon.strategies.error_hiding import go_call_results

_DECLARED = """package app

func answers(s string) (string, bool) { return s, true }
func lookAt(f func(int) (int, error), m map[string]int) (at int, took time.Duration) { return }
func parts[T any, K comparable](x T) (T, []string) { return x, nil }
func risky(s string) (string, error) { return s, nil }
func named(s string) (out string, err error) { return }
func custom(s string) (string, *ParseError) { return s, nil }
func many() (int, []error) { return 0, nil }
func (i *Inventory) Flag() (string, bool) { return "", true }
func (i Inventory) Save() (int, error) { return 0, nil }
func (a A) Both() (int, bool) { return 0, true }
func (b B) Both() (int, error) { return 0, nil }
// func commented(s string) (string, bool)
"""


def _is_refused(statement: str, where: Path, head: str = "package app") -> bool:
    content = f"{head}\n\nfunc main() {{\n\t{statement}\n}}\n"
    return ErrorHidingBlockerHandler().matches(
        {
            "tool_name": "Write",
            "tool_input": {"file_path": str(where / "main.go"), "content": content},
        }
    )


@pytest.fixture
def package(tmp_path: Path) -> Path:
    (tmp_path / "declared.go").write_text(_DECLARED)
    return tmp_path


@pytest.mark.parametrize(
    "statement",
    [
        "i, _ := slices.BinarySearch([]int{1, 2}, 2)",
        'before, _, _ := strings.Cut("a=b", "=")',
        "before, after, _ := strings.Cut(s, sep)",
        'v, _ := os.LookupEnv("HOME")',
        "r, _ := utf8.DecodeRuneInString((s))",
        "v, _ = strings.CutPrefix(s, p)",
        "dir, _ := filepath.Split(p)",
    ],
)
def test_a_known_function_of_the_standard_library(statement: str, tmp_path: Path) -> None:
    assert not _is_refused(statement, tmp_path)


@pytest.mark.parametrize(
    "statement",
    [
        'v, _ := answers("x")',
        "at, _ := lookAt(f, m)",
        "x, _ := parts(y)",
    ],
)
def test_a_function_of_the_same_package(statement: str, package: Path) -> None:
    assert not _is_refused(statement, package)


@pytest.mark.parametrize(
    "statement",
    [
        "n, _ := strconv.Atoi(s)",
        "f, _ := os.Open(p)",
        "v, _ := risky(s)",
        "v, _ := named(s)",
        "v, _ := custom(s)",
        "v, _ := many()",
        "n, _ := inv.Save()",
        # Two methods of one name, and one of them returns an error.
        "n, _ := x.Both()",
        "v, _ := commented(s)",
        "v, _ := unknown(s)",
        "v, _ := other.answers(s)",
        "v, _ := Flag()",
        "v, _ := inv.Flag()",
        "v, _ := s.inv.Flag()",
        'v, _ := answers("x"); w, _ := risky("x")',
    ],
)
def test_an_error_or_an_unknown_result_is_refused(statement: str, package: Path) -> None:
    assert _is_refused(statement, package)


def _function_is_refused(source: str, where: Path) -> bool:
    return ErrorHidingBlockerHandler().matches(
        {
            "tool_name": "Write",
            "tool_input": {
                "file_path": str(where / "main.go"),
                "content": f"package app\n\n{source}\n",
            },
        }
    )


_CALL = "v, _ := inv.Flag(); use(v)"


@pytest.mark.parametrize(
    "source",
    [
        f"func f(inv *Inventory) {{ {_CALL} }}",
        f"func f(inv Inventory) {{ {_CALL} }}",
        f"func f(a int, inv *Inventory) {{ {_CALL} }}",
        f"func f(a, inv *Inventory) {{ {_CALL} }}",
        f"func f(inv, a *Inventory) {{ {_CALL} }}",
        f"func (inv *Inventory) f() {{ {_CALL} }}",
        f"func f() {{\n\tvar inv Inventory\n\t{_CALL}\n}}",
        f"func f() {{\n\tvar inv *Inventory = load()\n\t{_CALL}\n}}",
        f"func f() {{\n\tinv := &Inventory{{size: 1}}\n\t{_CALL}\n}}",
        f"func f() {{\n\tinv := Inventory{{}}\n\t{_CALL}\n}}",
        f"func f(inv *Inventory) {{\n\tinv = other()\n\t{_CALL}\n}}",
        f"func g(inv *http.Client) {{}}\n\nfunc f(inv *Inventory) {{ {_CALL} }}",
    ],
)
def test_a_method_of_a_receiver_whose_type_is_shown(source: str, package: Path) -> None:
    assert not _function_is_refused(source, package)


@pytest.mark.parametrize(
    "source",
    [
        # The type is another one, or comes from another package.
        f"func f(inv *http.Client) {{ {_CALL} }}",
        f"func f(inv *Other) {{ {_CALL} }}",
        f"func f(inv []Inventory) {{ {_CALL} }}",
        "func f(inv *Inventory, inv2 *Other) { v, _ := inv2.Flag() }",
        # The type is not shown in the function.
        f"func f() {{ {_CALL} }}",
        f"var inv *Inventory\n\nfunc f() {{ {_CALL} }}",
        f"func g(inv *Inventory) {{}}\n\nfunc f() {{ {_CALL} }}",
        f"func f() {{\n\tinv := load()\n\t{_CALL}\n}}",
        f"func f() {{\n\tvar inv = load()\n\t{_CALL}\n}}",
        f"type S struct {{\n\tinv *Inventory\n}}\n\nfunc f() {{ {_CALL} }}",
        # The name is bound again on the way to the call.
        f"func f(inv *Inventory) {{\n\tinv, err := http.Get(u)\n\t{_CALL}\n}}",
        f"func f(inv *Inventory) {{\n\tfor _, inv := range all {{ {_CALL} }}\n}}",
        f"func f(inv *Inventory) {{\n\tg(func(inv *http.Client) {{ {_CALL} }})\n}}",
        f"func f(inv *Inventory) {{\n\tg(func(inv, a *http.Client) {{ {_CALL} }})\n}}",
        f"func f(inv *Inventory) {{\n\tvar inv, a = b()\n\t{_CALL}\n}}",
        "func f(client *http.Client) { inv := &Inventory{}; v, _ := client.Flag() }",
        f"func f(inv *Inventory) {{\n\tvar (\n\t\ta = b()\n\t\tinv = g()\n\t)\n\t{_CALL}\n}}",
        # A field of a receiver that is known is still not known.
        "func f(inv *Inventory) { v, _ := inv.client.Flag() }",
        "func f(inv *Inventory) { v, _ := inv.Save() }",
    ],
)
def test_a_method_of_any_other_receiver_is_refused(source: str, package: Path) -> None:
    assert _function_is_refused(source, package)


@pytest.mark.parametrize(
    ("clause", "call"),
    [
        ('import "example.com/kit/inv"', "inv.Flag()"),
        ('import inv "example.com/kit/stock"', "inv.Flag()"),
        ('import (\n\t"fmt"\n\t"example.com/kit/inv/v2"\n)', "inv.Flag()"),
    ],
)
def test_a_function_of_an_imported_package_is_not_the_method(
    clause: str, call: str, package: Path
) -> None:
    assert _is_refused(f"v, _ := {call}", package, f"package app\n\n{clause}")


def test_a_declaration_in_the_written_text_counts(tmp_path: Path) -> None:
    declared = "package app\n\nfunc f() (int, bool) { return 1, true }"
    assert not _is_refused("v, _ := f()", tmp_path, declared)
    # The file as it is replaced says nothing about the file as it is written.
    (tmp_path / "main.go").write_text("package app\n\nfunc f() (int, error) { return 1, nil }\n")
    assert not _is_refused("v, _ := f()", tmp_path, declared)


def test_an_edit_reads_the_file_it_edits(tmp_path: Path) -> None:
    file = tmp_path / "main.go"
    file.write_text(_DECLARED + "\nfunc main() {\n\tx()\n}\n")

    def edit(new: str) -> bool:
        tool_input = {"file_path": str(file), "old_string": "x()", "new_string": new}
        return ErrorHidingBlockerHandler().matches({"tool_name": "Edit", "tool_input": tool_input})

    assert not edit('v, _ := answers("x")')
    assert edit('v, _ := risky("x")')


def test_a_package_that_is_not_read_in_full_declares_nothing(
    package: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(go_call_results, "MAX_PACKAGE_BYTES", 10)
    assert _is_refused('v, _ := answers("x")', package)
