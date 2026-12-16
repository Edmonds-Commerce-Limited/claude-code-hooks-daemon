"""The own-directory rewrite of a written script's text (GitHub #739)."""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.utils.script_own_directory import (
    directory_of_written_file,
    place_own_directory,
)

_PATH = "/proj/scripts/run.bash"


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
        ('d="$(cd "$DIR" && pwd -P)"\n', 'd="$DIR"\n'),
        ('d="$(cd conf.d && pwd)"\n', 'd="conf.d"\n'),
        ("d=\"$(cd 'lib dir' && pwd)\"\n", "d=\"'lib dir'\"\n"),
        ('d="$(cd -- "/opt/app" && pwd)"\n', 'd="/opt/app"\n'),
    ],
)
def test_a_pure_cd_and_pwd_query_becomes_the_directory_it_names(text: str, placed: str) -> None:
    """The query's directory stays in the text, so the guard still reads its name."""
    assert place_own_directory(text, _PATH) == placed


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
    text = _SHEBANG + 'D := $(cd "$DIR" && pwd)\ncd "$(dirname "$0")"\n'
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
