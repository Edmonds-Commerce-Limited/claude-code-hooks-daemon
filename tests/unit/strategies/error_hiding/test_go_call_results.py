"""What is known of the last result of a Go function (GitHub #335)."""

import pytest

from claude_code_hooks_daemon.strategies.error_hiding.go_call_results import (
    imported_names,
    last_results,
)


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("func f() (int, bool) {}", {("f", None): [False]}),
        ("func f() (int, error) {}", {("f", None): [True]}),
        ("func (r *T) f(a (int)) (int, bool) {}", {("f", "T"): [False]}),
        ("func f[T any](a T) (T, bool) {}", {("f", None): [False]}),
        ("func f() (a, b int, err error) {}", {("f", None): [True]}),
        ("func f() (int, func(int) (int, bool)) {}", {("f", None): [False]}),
        ("func (*T) f() (int, bool) {}", {("f", "T"): [False]}),
        ("func (r *T[K, V]) f() (int, bool) {}", {("f", "T"): [False]}),
        ("func () f() (int, bool) {}", {}),
        # One result or none cannot be taken apart by an assignment, so nothing is claimed.
        ("func f() bool {}", {("f", None): [True]}),
        ("func f() {}", {("f", None): [True]}),
        ("func f(a int", {}),
        ("var f = func() (int, bool) {}", {}),
    ],
)
def test_the_last_result_of_each_function(
    code: str, expected: dict[tuple[str, str | None], list[bool]]
) -> None:
    assert last_results(code) == expected


@pytest.mark.parametrize(
    ("source", "names"),
    [
        ('import "fmt"', {"fmt"}),
        ('import x "a/b"', {"x"}),
        (
            'import (\n\t"fmt"\n\ty "a/b"\n\t"a/c/v3"\n\t"a/go-kit"\n)',
            {"fmt", "y", "c", "v3", "go-kit"},
        ),
        ("package a", set()),
    ],
)
def test_the_names_of_the_imports(source: str, names: set[str]) -> None:
    assert imported_names(source) == names
