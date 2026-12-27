"""A plain listing in place of an operand reads as the file pattern it stands for."""

import pytest

from claude_code_hooks_daemon.utils.substituted_listing import with_listings_as_patterns

_READ_AS_A_PATTERN = {
    "head -n1 $(ls)": "head -n1 *",
    "cat `ls`": "cat *",
    "cat $(ls -1t) x": "cat * x",
    "cat $(ls .)": "cat *",
    "cat $(ls ./)": "cat *",
    "cat $( ls | sort -r )": "cat *",
    "cat $(ls -A)": "cat * .*",
    "cat $(ls -1a)": "cat * .*",
    "x=$(ls); cat $x": "x=*; cat $x",
    "for f in $(ls); do wc $f; done": "for f in *; do wc $f; done",
    "cat $(ls) $(ls)": "cat * *",
    "(cat $(ls))": "(cat *)",
}

_LEFT_AS_WRITTEN = [
    "cat notes.txt",
    "ls",
    'echo "$(ls)"',
    "echo '$(ls)'",
    "cat $(ls sub)",
    "cat $(ls *.txt)",
    "head -n $(ls | wc -l) notes.txt",
    "cat $(ls | grep txt)",
    "cat $(ls -l)",
    "cat $(ls -R)",
    "cat sub/$(ls)",
    "cat $(ls).txt",
    "cat \\$(ls)",
    "cat $(lsof)",
    "cat $(ls",
    "echo $(ls)",
    'x=$(ls); echo "$x"',
    'x=$(ls); echo "$x"; cat notes.txt',
    'for f in $(ls); do echo "$f"; done',
]


@pytest.mark.parametrize(("command", "read"), _READ_AS_A_PATTERN.items())
def test_a_listing_reads_as_a_pattern(command: str, read: str) -> None:
    assert with_listings_as_patterns(command) == read


@pytest.mark.parametrize("command", _LEFT_AS_WRITTEN)
def test_any_other_text_stays_as_it_is(command: str) -> None:
    assert with_listings_as_patterns(command) == command
