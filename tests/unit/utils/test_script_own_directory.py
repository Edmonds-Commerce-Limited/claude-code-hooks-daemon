"""The own-directory rewrite of a written script's text (GitHub #739)."""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.utils.script_own_directory import (
    directory_of_written_file,
    is_makefile_path,
    place_own_directory,
)

_PATH = "/proj/scripts/run.bash"


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/proj/Makefile", True),
        ("/proj/makefile", True),
        ("/proj/GNUmakefile", True),
        ("/proj/build/rules.mk", True),
        ("/proj/scripts/run.bash", False),
        ("/proj/Makefile.bak", False),
        ("/proj/docs/makefile-notes.md", False),
    ],
)
def test_is_makefile_path_names_every_makefile_form(path: str, expected: bool) -> None:
    """The one shared Makefile check matches the three names and the ``.mk`` suffix only."""
    assert is_makefile_path(path) is expected


@pytest.mark.parametrize(
    "lookup",
    [
        '$(dirname "${BASH_SOURCE[0]}")',
        '$(dirname "$0")',
        "$(dirname $0)",
        '$(dirname -- "${BASH_SOURCE[0]}")',
        '$(dirname "${BASH_SOURCE}")',
        '$(dirname "${0}")',
    ],
)
def test_an_own_directory_lookup_becomes_the_directory_of_the_file(lookup: str) -> None:
    text = f'#!/usr/bin/env bash\ncd "{lookup}"\n'
    assert place_own_directory(text, _PATH) == '#!/usr/bin/env bash\ncd "/proj/scripts"\n'


_SHEBANG = "#!/usr/bin/env bash\n"


@pytest.mark.parametrize(
    ("text", "placed"),
    [
        ('d="$(cd -- "/opt/app" && pwd)"\n', 'd="/opt/app"\n'),
        ("d=$(cd /opt/app && pwd -P)\n", "d=/opt/app\n"),
        ('d="$(cd "$DIR" && pwd -P)"\n', 'd="$DIR"\n'),
        ('d="$(cd "${DIR}" && pwd)"\n', 'd="${DIR}"\n'),
    ],
)
def test_a_query_of_an_absolute_plain_directory_becomes_that_directory(
    text: str, placed: str
) -> None:
    """The query's directory stays in the text, so the guard still reads its name."""
    assert place_own_directory(text, _PATH) == placed


@pytest.mark.parametrize(
    "text",
    [
        'd="$(cd "$DIR/sub" && pwd -P)"\n',
        'd="$(cd conf.d && pwd)"\n',
        "d=\"$(cd 'lib dir' && pwd)\"\n",
        'd=$(cd "/opt/my app" && pwd)\n',
        'd=$(cd "/opt/it\'s" && pwd)\n',
    ],
    ids=["variable-path", "relative", "single-quoted", "space", "quote-in-name"],
)
def test_any_other_query_is_left_as_written(text: str) -> None:
    """Relative, variable or oddly spelled directories keep the guard's old judgement."""
    assert place_own_directory(text, _PATH) == text


@pytest.mark.parametrize(
    "body",
    [
        "bash <<'EOF'\necho hi\nEOF\n",
        "bash -c 'echo hi'\n",
        "sh -c 'echo hi'\n",
        "bash -ec 'echo hi'\n",
        "bash -l -c 'echo hi'\n",
        "\"$SHELL\" -c 'echo hi'\n",
        "su app -c 'echo hi'\n",
        "ssh host 'echo hi'\n",
        'eval "$cmd"\n',
    ],
    ids=[
        "heredoc",
        "bash-c",
        "sh-c",
        "combined-flags",
        "later-c",
        "shell-variable",
        "su",
        "ssh",
        "eval",
    ],
)
def test_nothing_is_placed_in_a_file_with_a_nested_shell_body(body: str) -> None:
    """Inside a nested body ``$0`` and ``BASH_SOURCE`` name something else, however it is run."""
    text = _SHEBANG + 'cd "$(dirname "$0")"\ncd "$(dirname "${BASH_SOURCE[0]}")"\n' + body
    assert place_own_directory(text, _PATH) == text


def test_a_here_string_is_not_a_nested_body() -> None:
    text = _SHEBANG + 'cd "$(dirname "${BASH_SOURCE[0]}")"\ngrep x <<< "$line"\n'
    assert place_own_directory(text, _PATH).startswith(_SHEBANG + 'cd "/proj/scripts"')


@pytest.mark.parametrize(
    "lookup",
    [
        'cd "$(dirname "${BASH_SOURCE[0]})"\n',
        'cd "$(dirname ${BASH_SOURCE[0]}")"\n',
        'cd "$(dirname "$0)"\n',
    ],
    ids=["source-opening-only", "source-closing-only", "zero-opening-only"],
)
def test_a_lookup_with_a_one_sided_quote_is_left_as_written(lookup: str) -> None:
    text = _SHEBANG + lookup
    assert place_own_directory(text, _PATH) == text


def test_a_cd_to_the_own_directory_query_is_a_placed_move() -> None:
    text = _SHEBANG + 'cd "$(cd "$(dirname "$0")" && pwd)"\n'
    assert place_own_directory(text, _PATH) == _SHEBANG + 'cd "/proj/scripts"\n'


def test_dollar_zero_is_not_placed_without_a_shebang() -> None:
    """A file with no shebang may be sourced, where ``$0`` names the caller."""
    text = 'cd "$(dirname "$0")"\n'
    assert place_own_directory(text, _PATH) == text


def test_bash_source_is_placed_without_a_shebang() -> None:
    text = 'cd "$(dirname "${BASH_SOURCE[0]}")"\n'
    assert place_own_directory(text, _PATH) == 'cd "/proj/scripts"\n'


@pytest.mark.parametrize("path", ["/proj/Makefile", "/proj/GNUmakefile", "/proj/build/rules.mk"])
def test_a_makefile_is_left_as_written(path: str) -> None:
    text = _SHEBANG + 'D := $(cd /opt/app && pwd)\ncd "$(dirname "$0")"\n'
    assert place_own_directory(text, path) == text


@pytest.mark.parametrize(
    "text",
    ['cd "$(dirname "${BASH_SOURCE[1]}")"\n', 'cd "$(dirname "$BASH_SOURCE")"\n'],
)
def test_other_source_frames_are_left_alone(text: str) -> None:
    assert place_own_directory(text, _PATH) == text


@pytest.mark.parametrize(
    "text",
    [
        '$(cd "$DIR" && cat x)',
        '$(cd "$(pwd)" && pwd)',
        "$(cd x && pwd; cat y)",
        '$(dirname "$other")',
    ],
)
def test_other_substitutions_are_left_alone(text: str) -> None:
    assert place_own_directory(text, _PATH) == text


def test_the_assigned_bootstrap_line_becomes_the_own_directory() -> None:
    line = 'script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"\n'
    assert place_own_directory(line, _PATH) == 'script_dir="/proj/scripts"\n'


@pytest.mark.parametrize("path", ["run.bash", "/odd dir/run.bash", "/odd$dir/run.bash"])
def test_a_path_that_cannot_be_placed_leaves_the_lookup(path: str) -> None:
    text = _SHEBANG + 'cd "$(dirname "$0")"\n'
    assert directory_of_written_file(path) is None
    assert place_own_directory(text, path) == text
