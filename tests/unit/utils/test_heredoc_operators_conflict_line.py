"""The line git writes above a conflict, taken out of a shell text (GitHub #1283)."""

import pytest

from claude_code_hooks_daemon.utils.heredoc_operators import conflict_openers_blanked


@pytest.mark.parametrize(
    ("text", "blanked"),
    [
        ("<<<<<<< HEAD\necho a\n", "        HEAD\necho a\n"),
        ("echo a\n<<<<<<< topic/x y\n", "echo a\n        topic/x y\n"),
    ],
)
def test_the_signs_are_blanked_and_every_other_place_stays(text: str, blanked: str) -> None:
    assert conflict_openers_blanked(text) == blanked


@pytest.mark.parametrize(
    "text",
    [
        "<<<<<< HEAD\n",
        "<<<<<<<< HEAD\n",
        "<<<<<<<\n",
        "<<<<<<< \n",
        "<<<<<<<HEAD\n",
        " <<<<<<< HEAD\n",
        "<<<<<<< <x\n",
        "cat <<< HEAD\n",
        "cat <<HEAD\nHEAD\n",
        ">>>>>>> topic\n",
    ],
)
def test_every_other_line_stays(text: str) -> None:
    assert conflict_openers_blanked(text) == text
