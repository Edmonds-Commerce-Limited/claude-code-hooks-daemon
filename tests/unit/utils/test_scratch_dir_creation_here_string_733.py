"""The directory-creation scan reads a here-string as one word, not as a heredoc (GitHub #733).

``<<<'a`` was taken for the start of a heredoc. The lines after it were dropped as its body, so a
multi-line message read as a creation nobody can place, and a ``mkdir`` after it went unseen.
"""

from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils.scratch_dir_creation import (
    creates_directory_under,
    directory_creating_targets,
)

_CWD = Path("/repo")
_SCRATCH = _CWD / "untracked" / "scratch"


@pytest.mark.parametrize(
    "command",
    [
        "cat <<<'a\nb'",
        'cat <<< "line one\nline two"',
        "cat <<<word\necho b",
        "teamchat reply 'x' <<< 'a (b)\nmkdir untracked/scratch/x' && rm -- f",
        "cat 3<<<'a\nb'",
        'echo "n: $(grep -o -E \'<img[^>]+src="[^"]+"\' f.html)"',
        "echo '<<EOF'\necho b",
    ],
)
def test_a_here_string_creates_nothing(command: str) -> None:
    assert not creates_directory_under(command, _CWD, (_SCRATCH,))


@pytest.mark.parametrize(
    "command",
    [
        "cat <<<'a\nb'\nmkdir untracked/scratch/x",
        "cat <<<word\nmkdir untracked/scratch/x",
        "echo '<<EOF'\nmkdir untracked/scratch/x",
        "cat <<EOF\nmkdir y\nEOF\nmkdir untracked/scratch/x",
        "cat <<-'EOF'\n\tmkdir y\n\tEOF\nmkdir untracked/scratch/x",
    ],
)
def test_a_directory_made_after_it_is_seen(command: str) -> None:
    assert directory_creating_targets(command, _CWD) == (_SCRATCH / "x",)
