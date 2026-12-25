r"""A search pattern in double quotes may hold `\|`, `\.` or `\b` (GitHub #757).

Bash keeps a backslash in double quotes unless `$`, a backtick, `"`, another backslash or a
newline follows, so such a pattern reaches `git grep` as written and runs nothing.
"""

import pytest

from claude_code_hooks_daemon.utils.command_position import blank_quoted_text_arguments

_NAMED = "git work" + "tree remove"


@pytest.mark.parametrize(
    "command",
    [
        rf'git grep -ln "force_removal\|{_NAMED}" -- tests',
        rf'git grep -n "{_NAMED}\b"',
        rf'git log --grep="{_NAMED}\."',
        rf'git log -G "x\s{_NAMED}"',
        rf"git grep -ln 'x\|{_NAMED}'",
    ],
)
def test_the_pattern_is_text(command: str) -> None:
    assert _NAMED not in blank_quoted_text_arguments(command)


@pytest.mark.parametrize(
    "command",
    [
        rf'git grep "x\|$({_NAMED} a)"',
        rf'git grep "x\|`{_NAMED} a`"',
        rf'git grep "x \"{_NAMED} a"',
        rf'git grep "x \\{_NAMED} a"',
        rf'git grep "x\|$Y {_NAMED} a"',
        rf'git submodule foreach "x\|{_NAMED} a"',
        rf'git rebase --exec "x\|{_NAMED} a"',
    ],
)
def test_what_may_run_is_kept(command: str) -> None:
    assert _NAMED in blank_quoted_text_arguments(command)
