"""Words with a wildcard in a shell comment are taken out; everything else is kept (GitHub #1163)."""

import pytest

from claude_code_hooks_daemon.utils.comment_patterns import with_comment_patterns_blanked

_BLANKED = {
    "a bullet": ("#   * second case\n", "#   _ second case\n"),
    "after a command": ("echo a # * b\n", "echo a # _ b\n"),
    "a file pattern": ("# reads conf/*.yml\n", "# reads __________\n"),
    "every kind of wildcard": ("# a* b? [cd] e\n", "# __ __ ____ e\n"),
    "after a separator": ("true;# 2 * 3\n", "true;# 2 _ 3\n"),
    "in a substitution": ("x=$(date # *\n)\n", "x=$(date # _\n)\n"),
    "after a heredoc": ("cat <<'E'\n# *\nE\n# *\n", "cat <<'E'\n# *\nE\n# _\n"),
    "after an apostrophe in a comment": ("# don't\n# *\nls *\n", "# don't\n# _\nls *\n"),
}
_KEPT = {
    "no comment": "cat *\n",
    "a name written out": "# reads conf/a.yml\n",
    "in single quotes": "echo ' # *'\n",
    "in double quotes": 'echo "a\n# *"\n',
    "a quoted hash": "echo '#' *\n",
    "an escaped hash": "echo \\# *\n",
    "a hash in a word": "echo a#b *\n",
    "a trimmed variable": "echo ${x#y} *\n",
    "a trimmed variable with a blank": "echo ${x# *}\n",
    "the number of arguments": "echo $# *\n",
    "a number's base": "echo $((16#ff)) *\n",
    "in a heredoc": "bash <<'E'\n# *\nE\n",
    "after a quote that never closes": "echo 'a\n# *\n",
    "the next line": "# a\\\ncat *\n",
}


@pytest.mark.parametrize(("script", "expected"), _BLANKED.values(), ids=_BLANKED.keys())
def test_a_word_with_a_wildcard_in_a_comment_is_blanked(script: str, expected: str) -> None:
    assert with_comment_patterns_blanked(script) == expected


@pytest.mark.parametrize("script", _KEPT.values(), ids=_KEPT.keys())
def test_everything_else_is_kept(script: str) -> None:
    assert with_comment_patterns_blanked(script) == script
