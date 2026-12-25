"""The stray-entry guard judges the entry ``mktemp`` makes, not only its folder (GitHub #1143).

``mktemp -d -p untracked/scratch`` makes an entry with a random name and no time limit. The scan
reported the folder it is made in, which is the scratch root itself, so nothing was judged.
"""

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_scratch_unowned_entry_cd import _T0, _judge, project

from claude_code_hooks_daemon.core import Decision

_ = project

_ROOT = "untracked/scratch"
_TTL = f"{_ROOT}/ttl-60m"
_STAMP = _T0 - 9


@pytest.mark.parametrize(
    ("command", "stray"),
    [
        (f"mktemp -d -p {_ROOT}", f"{_ROOT}/tmp.XXXXXXXXXX"),
        (f"mktemp -p {_ROOT}", f"{_ROOT}/tmp.XXXXXXXXXX"),
        (f"mktemp -dp {_ROOT}", f"{_ROOT}/tmp.XXXXXXXXXX"),
        (f"mktemp -p{_ROOT}", f"{_ROOT}/tmp.XXXXXXXXXX"),
        (f"mktemp -d --tmpdir={_ROOT} probe.XXXX", f"{_ROOT}/probe.XXXX"),
        (f"mktemp -d {_ROOT}/probe.XXXX", f"{_ROOT}/probe.XXXX"),
        (f"mktemp {_ROOT}/probe.XXXX", f"{_ROOT}/probe.XXXX"),
        (f"mktemp -d -p {_TTL}", f"{_TTL}/tmp.XXXXXXXXXX"),
        (f"mktemp -d {_TTL}/probe.XXXX", f"{_TTL}/probe.XXXX"),
        (f'd=$(mktemp -d -p {_ROOT}) && touch "$d/x"', f"{_ROOT}/tmp.XXXXXXXXXX"),
        (f'd="$(mktemp -d -p {_ROOT})" && touch "$d/x"', f"{_ROOT}/tmp.XXXXXXXXXX"),
        (f"d=`mktemp -d -p {_ROOT}`", f"{_ROOT}/tmp.XXXXXXXXXX"),
        (f'd="$(mktemp -d -p {_ROOT})" && cd "$d"', f"{_ROOT}/tmp.XXXXXXXXXX"),
        (f"cd {_ROOT} && mktemp -d probe.XXXX", f"{_ROOT}/probe.XXXX"),
    ],
)
def test_the_entry_mktemp_makes_is_refused(project: Path, command: str, stray: str) -> None:
    decision, reason, _context = _judge(command, project, project)

    assert decision == Decision.DENY
    assert f"{project / stray} would be" in reason


@pytest.mark.parametrize(
    "command",
    [
        f"mktemp -d {_TTL}/{_STAMP}-probe.XXXX",
        f"mktemp -d -p {_TTL} {_STAMP}-probe.XXXX",
        f'd="$(mktemp -d {_TTL}/{_STAMP}-probe.XXXX)"',
        f"mktemp -d -p {_TTL}/{_T0 - 30}-work",
        f"mktemp -u -p {_ROOT}",
        "mktemp -d",
        "mktemp",
        "mktemp -d -t probe.XXXX",
        f"echo 'mktemp -d -p {_ROOT}'",
        f"echo '$(mktemp -d -p {_ROOT})'",
        f"mkdir -p {_TTL}/{{{_STAMP}-a,{_STAMP}-b}}",
    ],
)
def test_a_valid_entry_or_none_is_allowed_in_silence(project: Path, command: str) -> None:
    assert _judge(command, project, project) == (Decision.ALLOW, "", [])


@pytest.mark.parametrize(
    "command",
    [
        f'cd src && d="$(mktemp -d -p ../{_ROOT})"',
        f'cd "$(mktemp -d -p {_ROOT})" && ls',
        f'cd "$SOMEWHERE" && d="$(mktemp -d -p {{ROOT}}/{_ROOT})"',
    ],
)
def test_one_in_quotes_after_a_move_gives_advice(project: Path, command: str) -> None:
    decision, _reason, context = _judge(command, project, project)

    assert decision == Decision.ALLOW
    assert any("could not tell where" in line for line in context)
