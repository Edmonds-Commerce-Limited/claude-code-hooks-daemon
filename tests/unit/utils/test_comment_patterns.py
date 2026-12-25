"""Wildcards and quotes in a shell comment are taken out, all else is kept (GitHub #1163, #842)."""

import pytest

from claude_code_hooks_daemon.utils.comment_patterns import with_plain_comments

_BLANKED = {
    "a bullet": ("#   * second case\n", "#   _ second case\n"),
    "after a command": ("echo a # * b\n", "echo a # _ b\n"),
    "a file pattern": ("# reads conf/*.yml\n", "# reads __________\n"),
    "every kind of wildcard": ("# a* b? [cd] e\n", "# __ __ ____ e\n"),
    "after a separator": ("true;# 2 * 3\n", "true;# 2 _ 3\n"),
    "in a substitution": ("x=$(date # *\n)\n", "x=$(date # _\n)\n"),
    "after a heredoc": ("cat <<'E'\n# *\nE\n# *\n", "cat <<'E'\n# *\nE\n# _\n"),
    "after an apostrophe in a comment": ("# don't\n# *\nls *\n", "# don t\n# _\nls *\n"),
    "a double quote": ('# 5" wide\necho "*"\n', '# 5  wide\necho "*"\n'),
    "a backtick": ("# the ` sign\n", "# the   sign\n"),
    "an open substitution": ("# see $(ls\ncat *\n", "# see   ls\ncat *\n"),
    "a heredoc sign": ("# a <<E\ncat *\n", "# a   E\ncat *\n"),
    "a name in quotes": ("# reads 'a.yml'\n", "# reads  a.yml \n"),
    "after an escaped backslash": ("echo a\\\\ # *\n", "echo a\\\\ # _\n"),
    "after a comment that ends in a backslash": ("# a\\\n# *\n", "# a \n# _\n"),
    "behind a subshell": ("(true)# *\n", "(true)# _\n"),
    "behind a calculation as a command": ("((1))# *\n", "((1))# _\n"),
    "in a substitution behind a subshell": ("x=$( (true)# *\n)\n", "x=$( (true)# _\n)\n"),
    "a backslash at the end": ("# a\\\ncat *\n", "# a \ncat *\n"),
}
_KEPT = {
    "no comment": "cat *\n",
    "a name written out": "# reads conf/a.yml\n",
    "in single quotes": "echo ' # *'\n",
    "in double quotes": 'echo "a\n# *"\n',
    "a quoted hash": "echo '#' *\n",
    "an escaped hash": "echo \\# *\n",
    "a hash behind an escaped blank": "echo a\\ #x' *\n'\n",
    "a hash behind an escaped semicolon": "echo a\\;#x' *\n'\n",
    "a hash behind three backslashes": "echo a\\\\\\ #x' *\n'\n",
    "a hash behind a substitution": "echo $(true)#x' *\n'\n",
    "a hash behind a substitution of its own": "$(true)#x' *\n'\n",
    "a hash behind a number": "echo $((1))#x' *\n'\n",
    "a hash behind a process substitution": "cat <(true)#x' *\n'\n",
    "a hash behind an array": "a=()#x' *\n'\n",
    "a hash behind a pattern": "echo @(a)#x' *\n'\n",
    "a hash behind a substitution in a substitution": "echo $(echo $(true))#x' *\n'\n",
    "a hash in a word": "echo a#b *\n",
    "a trimmed variable": "echo ${x#y} *\n",
    "a trimmed variable with a blank": "echo ${x# *}\n",
    "the number of arguments": "echo $# *\n",
    "a number's base": "echo $((16#ff)) *\n",
    "in a heredoc": "bash <<'E'\n# *\nE\n",
    "after a quote that never closes": "echo 'a\n# *\n",
    "quotes around a hash": "x='a # b' y=\"# c\"\n",
}


@pytest.mark.parametrize(("script", "expected"), _BLANKED.values(), ids=_BLANKED.keys())
def test_a_comment_is_made_plain(script: str, expected: str) -> None:
    assert with_plain_comments(script) == expected


@pytest.mark.parametrize("script", _KEPT.values(), ids=_KEPT.keys())
def test_everything_else_is_kept(script: str) -> None:
    assert with_plain_comments(script) == script
