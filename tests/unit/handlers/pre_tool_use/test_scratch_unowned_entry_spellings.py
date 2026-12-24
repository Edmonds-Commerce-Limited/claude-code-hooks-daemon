"""The stray-entry guard reads a path as the shell spells it, and sees a ``touch`` (Plan 00672).

A brace group names one path for each of its words: read as part of the name, a valid stamp in a
group was refused as no stamp at all. An entry made with ``touch``, or with ``mkdir`` on a
variable the command itself sets, went unseen.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_scratch_unowned_entry_cd import _T0, _judge, project

from claude_code_hooks_daemon.core import Decision

_ = project

_TTL = "untracked/scratch/ttl-60m"
_VALID = f"{_TTL}/{{{_T0 - 9}-a,{_T0 - 9}-b}}"


@pytest.mark.parametrize(
    "command",
    [
        f"echo x > {_VALID}/f",
        f"mkdir -p {_VALID}",
        f"mkdir -p {_TTL}/{_T0 - 9}-{{a,b}}",
        f"mkdir -p {_TTL}/{_T0 - 9}-a/{{b,c}}",
        f"cd . && mkdir -p {_VALID}",
        f"touch {_TTL}/{_T0 - 30}-work/f",
        f"touch -r untracked/scratch/loose {_TTL}/{_T0 - 30}-work/f",
        "touch -c untracked/scratch/loose",
        "touch src/f",
        f"D={_TTL}/{_T0 - 9}-a; mkdir -p $D/sub",
        'mkdir "$D"',
    ],
)
def test_a_valid_entry_is_allowed_in_silence(project: Path, command: str) -> None:
    assert _judge(command, project, project) == (Decision.ALLOW, "", [])


@pytest.mark.parametrize(
    ("command", "stray"),
    [
        (f"mkdir -p {_TTL}/{{{_T0 - 9}-a,b}}", f"{_TTL}/b"),
        (f"mkdir -p {_TTL}/{{a,b}}", f"{_TTL}/a"),
        (f"echo x > {_TTL}/{{{_T0 - 9}-a,b}}/f", f"{_TTL}/b"),
        ("touch untracked/scratch/f", "untracked/scratch/f"),
        ("touch src/f untracked/scratch/f", "untracked/scratch/f"),
        ("touch -d yesterday untracked/scratch/f", "untracked/scratch/f"),
        ("cd src && touch ../untracked/scratch/f", "untracked/scratch/f"),
        ("D=untracked/scratch/d; mkdir $D", "untracked/scratch/d"),
        ('D=untracked/scratch/d && mkdir -p "$D/sub"', "untracked/scratch/d"),
        ('D=untracked/scratch/d; cd . && mkdir "$D"', "untracked/scratch/d"),
    ],
)
def test_a_stray_is_denied_by_its_own_name(project: Path, command: str, stray: str) -> None:
    decision, reason, _context = _judge(command, project, project)

    assert decision == Decision.DENY
    assert f"{project / stray} would be" in reason


def test_more_spellings_than_are_listed_give_advice(project: Path) -> None:
    groups = "{a,b}" * 12

    decision, _reason, context = _judge(f"mkdir -p {_TTL}/{groups}", project, project)

    assert decision == Decision.ALLOW
    assert any("could not tell" in line for line in context)
