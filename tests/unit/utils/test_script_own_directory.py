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
    assert place_own_directory(f'cd "{lookup}"\n', _PATH) == 'cd "/proj/scripts"\n'


def test_a_pure_cd_and_pwd_query_is_replaced_by_a_variable() -> None:
    text = 'd="$(cd "$DIR" && pwd -P)"\n'
    assert place_own_directory(text, _PATH) == 'd="${probed_directory}"\n'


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


def test_the_assigned_bootstrap_line_is_set_aside() -> None:
    line = 'script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"\n'
    assert place_own_directory(line, _PATH) == 'script_dir="${probed_directory}"\n'


@pytest.mark.parametrize("path", ["run.bash", "/odd dir/run.bash", "/odd$dir/run.bash"])
def test_a_path_that_cannot_be_placed_leaves_the_lookup(path: str) -> None:
    text = 'cd "$(dirname "$0")"\n'
    assert directory_of_written_file(path) is None
    assert place_own_directory(text, path) == text
