"""The old scratch verbs and housekeeping steps are gone (Plan 00665, DESIGN-scratch-ttl.md section 7).

What stays is ``scratch new <name> --ttl <limit>``; the TTL sweep runs from the prompt-time hygiene
runner, so nothing needs a verb or a ``housekeeping --run`` step to remove scratch.
"""

from __future__ import annotations

import argparse

import pytest

from claude_code_hooks_daemon.daemon import cli, housekeeping


def _parse(*argv: str) -> argparse.Namespace:
    return cli.build_parser().parse_args(list(argv))


@pytest.mark.parametrize(
    "argv",
    [
        ("scratch-sweep",),
        ("scratch-sweep", "--apply"),
        ("scratch-sweep", "held"),
        ("scratch-sweep", "restore-held", "abc"),
        ("scratch-sweep", "purge-archives"),
        ("scratch-sweep", "status"),
        ("scratch-sweep", "keep", "abc"),
        ("scratch-sweep", "restore", "abc"),
        ("scratch-inventory-refresh",),
        ("scratch", "retire", "x"),
        ("housekeeping", "--run", "scratch-sweep-apply"),
    ],
)
def test_a_removed_verb_is_refused_by_the_parser(
    argv: tuple[str, ...], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as raised:
        _parse(*argv)

    assert raised.value.code == 2
    assert "usage" in capsys.readouterr().err


def test_scratch_new_is_the_only_scratch_verb() -> None:
    parsed = _parse("scratch", "new", "notes", "--ttl", "5m")

    assert parsed.func is cli.cmd_scratch_new


def test_the_cli_module_no_longer_defines_the_removed_commands() -> None:
    for name in (
        "cmd_scratch_sweep",
        "cmd_scratch_retire",
        "cmd_scratch_inventory_refresh",
        "run_scratch_sweep_apply_step",
        "start_scratch_inventory_refresh",
    ):
        assert not hasattr(cli, name)


def test_housekeeping_has_no_scratch_step_and_no_run_mechanism() -> None:
    names = housekeeping.step_names()

    assert "scratch-sweep" not in names
    assert "scratch-sweep-apply" not in names
    assert not hasattr(housekeeping, "RUNNABLE_STEP_NAMES")
    assert not hasattr(housekeeping, "SCRATCH_SWEEP_APPLY_STEP")
    assert not hasattr(housekeeping, "RUN_FLAG")
