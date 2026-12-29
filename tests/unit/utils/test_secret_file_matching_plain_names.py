"""The judgement of the words of a text as they are written, and where it ends."""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.utils.secret_file_matching import (
    find_protected_mention_detail,
    judges_plain_names_only,
    plain_names_only,
)
from claude_code_hooks_daemon.utils.shell_expansion import UnresolvableBraceQuotingError

_NAME = "guarded.dat"
_PATTERNS = (_NAME,)
_QUOTED = "cat guar''ded.dat\n"
_UNREAD = "name=\"${1/'{'/x}\"\ncat {a,b}\n"


def _found(text: str) -> bool:
    return find_protected_mention_detail(text, _PATTERNS) is not None


def test_a_name_is_found_where_the_full_judgement_gives_up() -> None:
    script = f"{_UNREAD}[ -f {_NAME} ] && cat {_NAME}\n"
    with pytest.raises(UnresolvableBraceQuotingError):
        _found(script)
    with plain_names_only():
        assert _found(script)


def test_neither_judgement_gets_the_answer_of_the_other() -> None:
    for _ in range(2):
        assert _found(_QUOTED)
        with plain_names_only():
            assert not _found(_QUOTED)
            assert _found(f"cat {_NAME}\n")
        assert _found(_QUOTED)


def test_a_name_that_is_only_tested_for_is_not_found() -> None:
    with plain_names_only():
        assert not _found(f"{_UNREAD}[ -f {_NAME} ] && echo there\n")


def test_it_ends_with_the_block_also_when_the_block_fails() -> None:
    assert not judges_plain_names_only()
    with pytest.raises(RuntimeError, match="synthetic"), plain_names_only():
        assert judges_plain_names_only()
        raise RuntimeError("synthetic")
    assert not judges_plain_names_only()
