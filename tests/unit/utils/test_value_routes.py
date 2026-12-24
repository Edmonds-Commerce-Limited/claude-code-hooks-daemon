"""Which variable receives which text, reported command by command (GitHub #1130).

The parts of a word are plain strings here: a text is itself, ``<name>`` refers to a variable.
"""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.utils.value_routes import Command, ValueRoutes


class _Given:
    """The values each variable was given, with references followed."""

    def __init__(self, text: str = "") -> None:
        self.values: dict[str, list[list[str]]] = {}
        self.routes: ValueRoutes[str] = ValueRoutes(
            text,
            give=lambda name, value: self.values.setdefault(name, []).append(value),
            refer=lambda name: f"<{name}>",
            form=lambda parts, printed: ["formatted", *parts, *printed],
            quote=lambda text: text,
        )

    def run(self, line: str, *, pipes: bool = False, reads: tuple[str, ...] = ()) -> None:
        """Report one command, its words split at blanks."""
        spoken = line.split()
        name, words = (spoken[0], spoken[1:]) if spoken else (None, [])
        self.routes.ended(
            Command(name, words, [[word] for word in words], [[text] for text in reads], reads),
            pipes=pipes,
        )

    def texts(self, name: str, seen: frozenset[str] = frozenset()) -> set[str]:
        found: set[str] = set()
        for value in self.values.get(name, []):
            for part in value:
                inner = part[1:-1]
                if not part.startswith("<"):
                    found.add(part)
                elif inner not in seen:
                    found |= self.texts(inner, seen | {inner})
        return found


@pytest.mark.parametrize(
    ("line", "name"),
    [
        ("read x", "x"),
        ("read -r x y", "y"),
        ("read -d , x", "x"),
        ("read -n1 x", "x"),
        ("read -ra x", "x"),
        ("read -p ask x", "x"),
        ("read -- x", "x"),
        ("read", "REPLY"),
        ("builtin read x", "x"),
        ("command read x", "x"),
        ("command -p read x", "x"),
        ("mapfile -t x", "x"),
        ("readarray -t -n 2 x", "x"),
        ("mapfile", "MAPFILE"),
    ],
)
def test_a_reader_gives_its_input_to_the_variable_it_names(line: str, name: str) -> None:
    given = _Given()
    given.run(line, reads=("*",))
    assert given.texts(name) == {"*"}


@pytest.mark.parametrize("line", ["printf -v x a* b", "printf -vx a* b"])
def test_printf_v_gives_its_format_and_its_words(line: str) -> None:
    given = _Given()
    given.run(line)
    assert given.texts("x") == {"formatted", "a*", "b"}


def test_an_option_value_is_no_variable() -> None:
    given = _Given()
    given.run("read -p ask x", reads=("*",))
    assert "ask" not in given.values


def test_a_pipe_reaches_a_reader_in_a_loop_through_a_filter() -> None:
    given = _Given()
    given.run("echo *", pipes=True)
    given.run("cat", pipes=True)
    given.routes.opened("while")
    given.run("read x")
    given.run("echo done")
    assert given.routes.closed("done") == []
    assert given.texts("x") == {"*"}


def test_a_pipe_ends_with_its_command() -> None:
    given = _Given()
    given.run("echo *", pipes=True)
    given.run("cat")
    given.run("read x")
    assert given.texts("x") == set()


@pytest.mark.parametrize(
    ("opener", "closer"), [("{", "}"), ("(", ")"), ("if", "fi"), ("for", "done"), ("case", "esac")]
)
def test_a_group_hands_on_all_that_it_prints(opener: str, closer: str) -> None:
    given = _Given()
    given.routes.opened(opener)
    given.run("echo a*")
    given.run("echo b*")
    given.routes.closed(closer)
    given.run("", pipes=True)
    given.run("read x")
    assert given.texts("x") == {"a*", "b*"}


@pytest.mark.parametrize(("opener", "closer"), [("while", "done"), ("{", "}"), ("if", "fi")])
def test_what_a_group_reads_reaches_the_readers_in_it(opener: str, closer: str) -> None:
    given = _Given()
    given.routes.opened(opener)
    given.run("read x")
    given.routes.closed(closer)
    given.run("", reads=("*",))
    given.run("read y")
    assert given.texts("x") == {"*"}
    assert given.texts("y") == set()


@pytest.mark.parametrize("piped", [True, False])
def test_what_a_function_reads_reaches_the_readers_in_it(piped: bool) -> None:
    given = _Given("f() {")
    given.routes.defines("f")
    given.routes.opened("{")
    given.run("read x")
    given.routes.closed("}")
    if piped:
        given.run("echo *", pipes=True)
    given.run("f", reads=() if piped else ("*",))
    assert given.texts("x") == {"*"}


def test_exec_opens_a_text_for_later_readers() -> None:
    given = _Given()
    given.run("exec", reads=("*",))
    given.run("read x")
    assert given.texts("x") == {"*"}


def test_a_second_shell_reads_what_is_piped_into_it() -> None:
    given = _Given()
    given.run("echo *", pipes=True)
    given.run("bash -c PROGRAM")
    assert given.texts("__input_of_") == {"*"}


def test_a_piped_text_is_a_program() -> None:
    given = _Given()
    given.run("echo PROGRAM", pipes=True)
    given.run("bash -s a*")
    given.routes.finish()
    assert given.routes.programs == ["PROGRAM"]
    assert given.texts(given.routes.shell_arguments) == {"-s", "a*"}


def test_a_program_that_calls_a_function_gives_it_its_words() -> None:
    given = _Given("f() {")
    given.run("eval f;b*")
    given.routes.finish()
    assert "b*" in given.texts("__arguments_of_f")


@pytest.mark.parametrize("opener", ["$(", "<("])
def test_the_end_of_a_substitution_answers_with_what_it_printed(opener: str) -> None:
    given = _Given()
    given.routes.opened(opener)
    given.run("echo *")
    assert given.routes.closed(")") == [["*"]]


def test_a_substitution_reads_the_pipe_outside_it() -> None:
    given = _Given()
    given.run("echo *", pipes=True)
    given.routes.opened("{")
    given.routes.opened("$(")
    given.run("read x")
    given.routes.closed(")")
    assert given.texts("x") == {"*"}


def test_an_end_without_a_beginning_is_passed_over() -> None:
    given = _Given()
    assert given.routes.closed(")") == []
    given.run("read x", reads=("*",))
    assert given.texts("x") == {"*"}


@pytest.mark.parametrize("text", ["f() {", "function f {", "function f() {"])
def test_a_function_is_given_the_words_of_its_calls(text: str) -> None:
    given = _Given(text)
    given.routes.defines("f")
    given.routes.opened("{")
    inside = given.routes.arguments
    given.run("echo *")
    given.routes.closed("}")
    assert given.routes.arguments != inside
    given.run("f a*", pipes=True)
    given.run("read x")
    assert given.texts(inside) == {"a*"}
    assert given.texts("x") == {"*"}


@pytest.mark.parametrize("line", ["set -- a* b", "set a* b", "set -e -- a* b"])
def test_set_changes_the_arguments(line: str) -> None:
    given = _Given()
    given.run(line)
    assert given.texts(given.routes.arguments) == {"a*", "b"}


def test_a_loop_without_a_list_goes_through_the_arguments() -> None:
    given = _Given()
    given.run("set -- a*")
    given.run("for x")
    assert given.texts("x") == {"a*"}


@pytest.mark.parametrize(
    ("line", "program"),
    [
        ("bash -c PROGRAM", "PROGRAM"),
        ("/bin/sh -euc PROGRAM", "PROGRAM"),
        ("env x=1 bash -c PROGRAM", "PROGRAM"),
        ("eval PROGRAM", "PROGRAM"),
        ("eval echo PROGRAM", "echo PROGRAM"),
    ],
)
def test_a_program_handed_to_a_shell_is_noted(line: str, program: str) -> None:
    given = _Given()
    given.run(line)
    assert program in given.routes.programs


def test_a_shell_reads_its_program_from_its_input() -> None:
    given = _Given()
    given.run("bash -s", reads=("PROGRAM",))
    given.run("cat", reads=("a text",))
    assert given.routes.programs == ["PROGRAM"]


def test_what_follows_a_program_is_its_arguments() -> None:
    given = _Given()
    given.run("bash -c PROGRAM _ a*")
    assert given.texts(given.routes.arguments) == {"_", "a*"}


def test_many_texts_are_handed_on_under_one_name() -> None:
    given = _Given()
    given.routes.opened("{")
    for number in range(100):
        given.run(f"echo a{number}")
    given.routes.closed("}")
    given.run("", pipes=True)
    given.run("read x")
    assert len(given.values["x"]) == 1
    assert len(given.texts("x")) == 100
