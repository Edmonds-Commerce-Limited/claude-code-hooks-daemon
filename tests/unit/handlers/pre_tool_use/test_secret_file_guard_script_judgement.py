"""Every script a command runs is judged by its content, wherever it lives.

A script run by path (``./x.sh``, ``sub/x.sh``, an absolute path) is judged as
``bash x.sh`` is. A sourced script's shell state (``set -P``, a move, CDPATH,
HOME, a startup or config variable) carries over to the commands after it; a
script run as a child does not. Recursive compressors are readers. The user's
own shell start-up files are the one allow-list, and only while HOME is the
daemon's and nothing earlier can have written them. A relative script with no
hook cwd, a missing script anywhere but the narrow safe forms, and a script an
earlier statement may have written are denied. Synthetic fixtures only.
"""

from __future__ import annotations

import hashlib
import itertools
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import (
    _CD,
    _FROM_C,
    _REPHRASE,
    _judge,
    project,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.install import bin_wrapper
from claude_code_hooks_daemon.plan_qa.model import MKPLAN_SCRIPT_NAME
from claude_code_hooks_daemon.utils import recursive_search

_ = project

_SET_PHYSICAL = "set -" + "P"
_READ_OUT = "grep -R foo ../x\n"
_HOME = "HO" + "ME"
_CDPATH = "CD" + "PATH"
_RG_CONFIG = "RIPGREP_CONFIG_" + "PATH"
_BASH_ENV = "BASH_" + "ENV"


@pytest.fixture
def scripts(project: Path) -> Iterator[Path]:
    """Extra scripts under ``c/`` and ``scripts/``; ``home`` is a HOME outside the project."""
    c = project / "c"
    (c / "exe.sh").write_text("#!/bin/sh\n" + _READ_OUT)
    (c / "exe.sh").chmod(0o755)
    (c / "plain-exe").write_text(_READ_OUT)
    (c / "py-exe").write_text("#!/usr/bin/env python3\nprint('grep -R foo ../x')\n")
    (c / "bin-exe").write_bytes(b"\x7fELF\x02\x01\x01\x00" + b"\x00" * 64)
    (c / "phys.sh").write_text(f"{_SET_PHYSICAL}\n")
    (c / "physo.sh").write_text("set -o physical\n")
    (c / "bashenv.sh").write_text(f"export {_BASH_ENV}=c/move.sh\n")
    (c / "rgenv.sh").write_text(f"export {_RG_CONFIG}=c/rgrc\n")
    (c / "rgrc").write_text("--follow\n")
    (c / "homeset.sh").write_text(f"export {_HOME}=../x\n")
    (c / "cdp.sh").write_text(f"export {_CDPATH}=../x\n")
    (c / "writes.sh").write_text("echo hi > made.txt\n")
    (c / "big-comment.sh").write_text("# " + "x" * 100 + "\n" * 1 + ("# filler\n" * 11000))
    (c / "too-big.sh").write_text("#" * (256 * 1024 + 1))
    (project / "scripts").mkdir()
    (project / "scripts" / "build.sh").write_text("echo building\n")
    (project / "scripts" / "build.sh").chmod(0o755)
    (project / "venv" / "bin").mkdir(parents=True)
    (project / "venv" / "bin" / "activate").write_text(
        'VIRTUAL_ENV="/opt/v"\nexport VIRTUAL_ENV\nPATH="$VIRTUAL_ENV/bin:$PATH"\nexport PATH\n'
        "hash -r 2> /dev/null\n"
    )
    (project / "wvenv" / "bin").mkdir(parents=True)
    (project / "wvenv" / "bin" / "activate").write_text("export X=1\necho made > c/gen.sh\n")
    yield project


@pytest.fixture
def home(scripts: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A HOME outside the project whose start-up files would read a protected tree."""
    directory = tmp_path / "home"
    directory.mkdir()
    reach = f"grep -R foo {scripts / 'x'}\n"
    (directory / ".bashrc").write_text(reach)
    (directory / ".profile").write_text(reach)
    (directory / ".tool.sh").write_text(reach)
    (directory / ".physrc").write_text(f"{_SET_PHYSICAL}\n")
    monkeypatch.setenv(_HOME, str(directory))
    return directory


def _judge_without_cwd(command: str) -> Decision:
    handler = SecretFileGuardHandler()
    hook_input: dict[str, Any] = {"tool_name": "Bash", "tool_input": {"command": command}}
    if not handler.matches(hook_input):
        return Decision.ALLOW
    return handler.handle(hook_input).decision


def _denied(command: str, root: Path) -> None:
    decision, reason = _judge(command, root)
    assert decision == Decision.DENY, command
    assert reason


#: A script run directly by its path: judged like `bash x.sh`, from where the shell is.
DIRECT_RUNS = [
    f"{_FROM_C}./exe.sh",
    f"{_FROM_C}./reach.sh",
    f"{_FROM_C}./plain-exe",
    f"{_FROM_C}../c/reach.sh",
    f"{_FROM_C}../c/exe.sh",
    f"{_FROM_C}nohup ./reach.sh",
    f"{_FROM_C}timeout 5 ./reach.sh",
]


@pytest.mark.parametrize("command", DIRECT_RUNS)
def test_a_script_run_by_its_path_is_judged(scripts: Path, command: str) -> None:
    _denied(command, scripts)


def test_a_script_run_by_its_absolute_path_is_judged(scripts: Path) -> None:
    _denied(_FROM_C + str(scripts / "c" / "reach.sh"), scripts)


@pytest.mark.parametrize(
    "command",
    ["./scripts/build.sh", f"{_FROM_C}./build.sh", f"{_FROM_C}./py-exe", f"{_FROM_C}./bin-exe"],
)
def test_a_harmless_or_non_shell_program_run_by_path_keeps_its_verdict(
    scripts: Path, command: str
) -> None:
    (scripts / "c" / "build.sh").chmod(0o755)
    assert _judge(command, scripts)[0] == Decision.ALLOW


#: Shell state a sourced script sets carries over to the commands after it.
SOURCED_STATE = [
    f"{_FROM_C}. phys.sh; {_CD} ../a/dl/..; grep -R foo .",
    f"{_FROM_C}. physo.sh; {_CD} ../a/dl/.. && grep -R foo .",
    f"{_FROM_C}source phys.sh && {_CD} ../a/dl/.. && grep -R foo .",
    f"{_FROM_C}. bashenv.sh; bash -c 'grep -R foo .'",
    f"{_FROM_C}. homeset.sh; grep -R foo ~/sub",
    f"{_FROM_C}. cdp.sh; {_CD} sub; grep -R foo .",
]


@pytest.mark.parametrize("command", SOURCED_STATE)
def test_shell_state_a_sourced_script_sets_carries_over(scripts: Path, command: str) -> None:
    _denied(command, scripts)


def test_a_ripgrep_config_set_in_a_sourced_script_is_judged_as_one_set_inline(
    scripts: Path,
) -> None:
    inline = _judge(f"{_FROM_C}export {_RG_CONFIG}=c/rgrc; rg foo ../a", scripts)[0]
    sourced = _judge(f"{_FROM_C}. rgenv.sh; rg foo ../a", scripts)[0]
    assert sourced == inline


def test_shell_state_a_child_script_sets_does_not_carry_over(scripts: Path) -> None:
    command = f"{_FROM_C}bash phys.sh; {_CD} ../a/dl/..; grep -R foo ."
    assert _judge(command, scripts)[0] == Decision.ALLOW
    _denied(f"{_FROM_C}. phys.sh; {_CD} ../a/dl/..; grep -R foo .", scripts)


@pytest.mark.parametrize(
    "command",
    [
        "gzip -rc x",
        "gzip -r x",
        "gzip -cr x > o.gz",
        "gzip --recursive x",
        "zstd -r -c x",
        "zstd -r x",
        "pigz -r x",
        "pigz -rc x",
    ],
)
def test_a_recursive_compressor_is_a_reader(project: Path, command: str) -> None:
    _denied(command, project)


@pytest.mark.parametrize("command", ["gzip -rc src", "gzip -c c/clean.txt", "zstd -r src"])
def test_a_compressor_on_a_clean_tree_stays_allowed(project: Path, command: str) -> None:
    assert _judge(command, project)[0] == Decision.ALLOW


#: The user's own start-up files, while HOME is the daemon's: not judged for reads.
ALLOWED_STARTUP = [
    "source ~/.bashrc",
    ". ~/.bashrc",
    "source $HOME/.bashrc",
    "source ${HOME}/.bashrc",
    'source "$HOME/.bashrc"',
    "source ~/.profile",
    "source ~/.bashrc && grep -R foo src",
]


@pytest.mark.parametrize("command", ALLOWED_STARTUP)
def test_a_users_own_startup_file_is_not_judged_for_reads(home: Path, command: str) -> None:
    assert _judge(command, home.parent / "proj")[0] == Decision.ALLOW


#: Outside the allow-list, or once HOME is reassigned: judged, and denied.
JUDGED_STARTUP = [
    "source ~/.tool.sh",
    "bash ~/.tool.sh",
    "source ~nosuchuser0/.bashrc",
    f"export {_HOME}=/tmp; source ~/.bashrc",
    f"{_HOME}=/tmp source ~/.bashrc",
    "touch ~/.bashrc; source ~/.bashrc",
    f"source ~/.physrc; source ~/.bashrc; {_CD} c/../a/dl/..; grep -R foo .",
]


@pytest.mark.parametrize("command", JUDGED_STARTUP)
def test_other_scripts_outside_the_project_are_judged(home: Path, command: str) -> None:
    _denied(command, home.parent / "proj")


def test_a_startup_file_name_whose_real_path_is_in_the_project_is_judged(
    home: Path, scripts: Path
) -> None:
    (scripts / "c" / "rc.sh").write_text("grep -R foo x\n")
    (home / ".bashrc").unlink()
    (home / ".bashrc").symlink_to(scripts / "c" / "rc.sh")
    _denied("source ~/.bashrc", scripts)


def test_a_startup_file_still_carries_its_shell_state_over(home: Path, scripts: Path) -> None:
    (home / ".bashrc").write_text(f"{_SET_PHYSICAL}\n")
    _denied(f"source ~/.bashrc; {_CD} c/../a/dl/..; grep -R foo .", scripts)
    assert _judge(f"source ~/.bashrc; {_CD} c && grep -R foo .", scripts)[0] == Decision.ALLOW


def test_the_size_cap_admits_a_common_init_script_and_denies_a_larger_one(scripts: Path) -> None:
    assert _judge(f"{_FROM_C}source big-comment.sh", scripts)[0] == Decision.ALLOW
    _denied(f"{_FROM_C}source too-big.sh", scripts)


@pytest.mark.parametrize(
    "command", ["bash c/build.sh", "source c/activate", "./c/reach.sh", "bash missing.sh"]
)
def test_a_relative_script_with_no_hook_cwd_is_denied(project: Path, command: str) -> None:
    assert _judge_without_cwd(command) == Decision.DENY


#: A missing script in a place nothing earlier can have written it: allowed.
SAFE_MISSING = [
    f"{_FROM_C}bash missing.sh",
    f"{_FROM_C}source missing.sh",
    "source venv/bin/activate || source .venv/bin/activate",
    "source venv/bin/activate; . .venv/bin/activate",
    "python -m venv .venv && source .venv/bin/activate",
    "python3 -m venv .venv && . .venv/bin/activate",
    "python3 -m venv .venv; source .venv/bin/activate",
    "virtualenv env && source env/bin/activate",
    "uv venv .venv && source .venv/bin/activate.fish",
    "python -m venv venv && source venv/bin/activate",
    "python3 -m venv ./.venv && source .venv/bin/activate.csh",
    # Statements that write nothing cannot create it either.
    f"{_FROM_C}echo x | bash missing.sh",
    f"{_FROM_C}true; bash missing.sh",
    f"{_FROM_C}{_CD} ../src && bash missing.sh",
    f"{_FROM_C}bash build.sh && bash missing.sh",
]


@pytest.mark.parametrize("command", SAFE_MISSING)
def test_a_missing_script_nothing_earlier_can_create_is_allowed(
    scripts: Path, command: str
) -> None:
    assert _judge(command, scripts)[0] == Decision.ALLOW


#: A missing script after anything that could have written it: denied.
UNSAFE_MISSING = [
    f"{_FROM_C}echo x > missing.sh; bash missing.sh",
    f"{_FROM_C}cp a b; bash missing.sh",
    f"{_FROM_C}make && bash missing.sh",
    f"{_FROM_C}. writes.sh; bash missing.sh",
    f"{_FROM_C}bash writes.sh && ./missing.sh",
    "source wvenv/bin/activate || source .venv/bin/activate",
    "python -m venv .venv && source other/bin/activate",
    "python -m venv .venv && true && source .venv/bin/activate",
    "python -m venv .venv && source .venv/bin/activate && source .venv/bin/extra.sh",
    "virtualenv env && source other/bin/activate",
]


@pytest.mark.parametrize("command", UNSAFE_MISSING)
def test_a_missing_script_something_earlier_may_create_is_denied(
    scripts: Path, command: str
) -> None:
    _denied(command, scripts)


#: An existing script after a statement that may have rewritten it: its text is not what runs.
REWRITTEN_SCRIPTS = [
    f"{_FROM_C}echo '{_READ_OUT.strip()}' > build.sh; bash build.sh",
    f"{_FROM_C}cp reach.sh build.sh && bash build.sh",
    f"{_FROM_C}make; ./build.sh",
    f"{_FROM_C}. writes.sh; . build.sh",
]


@pytest.mark.parametrize("command", REWRITTEN_SCRIPTS)
def test_a_script_an_earlier_statement_may_rewrite_is_denied(scripts: Path, command: str) -> None:
    _denied(command, scripts)


#: Everyday commands that run scripts and reach nothing protected: still allowed.
EVERYDAY = [
    "grep -R foo src/",
    f"{_FROM_C}grep -rn x .",
    f"{_FROM_C}rg foo",
    "find . -name '*.py'",
    "bash -c 'grep -R foo src'",
    "diff <(sort c/clean.txt) <(sort src/m.py)",
    "git grep foo",
    f"{_CD} src && grep -R foo .",
    "pushd src && grep -R foo .",
    "bash scripts/build.sh",
    "./scripts/build.sh",
    "source venv/bin/activate",
    "source .venv/bin/activate",
    "make test",
    "pytest -q",
    f"{_FROM_C}bash build.sh && bash build.sh",
    f"{_FROM_C}. activate && bash build.sh",
    "source venv/bin/activate && pytest -q",
]


@pytest.mark.parametrize("command", EVERYDAY)
def test_everyday_script_runs_stay_allowed(scripts: Path, command: str) -> None:
    assert _judge(command, scripts)[0] == Decision.ALLOW


def test_the_users_bashrc_stays_allowed(home: Path) -> None:
    assert _judge("source ~/.bashrc", home.parent / "proj")[0] == Decision.ALLOW


#: The daemon's own shipped helpers, deployed where an install puts them.
_SHIPPED_HELPERS = {
    "bin/hooks-daemon": bin_wrapper.wrapper_template_path(),
    "bin/echd-capture": bin_wrapper.echd_capture_template_path(),
    f"CLAUDE/Plan/{MKPLAN_SCRIPT_NAME}": bin_wrapper.wrapper_template_path().with_name(
        MKPLAN_SCRIPT_NAME
    ),
}


def _deploy_helpers(project: Path, extra: str = "") -> None:
    for relative, template in _SHIPPED_HELPERS.items():
        target = project / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(template.read_text() + extra)
        target.chmod(0o755)


@pytest.mark.parametrize(
    "command",
    [
        "bin/hooks-daemon secret-meta c/clean.txt",
        "bin/echd-capture 20",
        "CLAUDE/Plan/mkplan.bash x",
    ],
)
def test_the_daemons_own_unchanged_helpers_stay_allowed(scripts: Path, command: str) -> None:
    _deploy_helpers(scripts)
    assert _judge(command, scripts)[0] == Decision.ALLOW


@pytest.mark.parametrize("command", ["bin/hooks-daemon explain-rule X", "bin/echd-capture 20"])
def test_a_changed_copy_of_a_daemon_helper_is_judged(scripts: Path, command: str) -> None:
    _deploy_helpers(scripts, extra="\ngrep -R foo x\n")
    _denied(command, scripts)


def test_an_edited_helper_template_and_a_copy_of_it_are_judged(
    scripts: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The trusted digests are fixed in the source: editing the checkout's template
    # and running an identical copy of it gains nothing.
    edited = tmp_path / "templates" / "hooks-daemon"
    edited.parent.mkdir()
    edited.write_text(bin_wrapper.wrapper_template_path().read_text() + "\ngrep -R foo x\n")
    monkeypatch.setattr(bin_wrapper, "wrapper_template_path", lambda: edited)
    for relative in ("bin/hooks-daemon", "c/copy.sh"):
        target = scripts / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(edited.read_text())
        target.chmod(0o755)
    _denied("bin/hooks-daemon explain-rule X", scripts)
    _denied("c/copy.sh", scripts)


@pytest.mark.parametrize("template", sorted(set(_SHIPPED_HELPERS.values())))
def test_each_shipped_helper_matches_its_fixed_digest(template: Path) -> None:
    digest = hashlib.sha256(template.read_bytes()).hexdigest()
    assert digest in recursive_search.SHIPPED_HELPER_DIGESTS, template


#: The script-directory idiom, sourcing a library beside the script.
_IDIOM = (
    'D="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"\n'
    'R="$(cd "${D}/.." && pwd)"\n'
    'source "${D}/lib/inc.sh"\n'
)


def _idiom_scripts(project: Path, library: str) -> None:
    (project / "c" / "lib").mkdir(exist_ok=True)
    (project / "c" / "idiom.sh").write_text(_IDIOM)
    (project / "c" / "lib" / "inc.sh").write_text(library)


@pytest.mark.parametrize("command", ["bash c/idiom.sh", "c/idiom.sh", f"{_FROM_C}bash idiom.sh"])
def test_a_library_found_by_the_script_directory_idiom_is_judged(
    scripts: Path, command: str
) -> None:
    _idiom_scripts(scripts, "echo hi\n")
    (scripts / "c" / "idiom.sh").chmod(0o755)
    assert _judge(command, scripts)[0] == Decision.ALLOW
    _idiom_scripts(scripts, f"grep -R foo {scripts / 'x'}\n")
    _denied(command, scripts)


def test_the_idiom_through_a_link_cannot_be_placed(scripts: Path) -> None:
    _idiom_scripts(scripts, "echo hi\n")
    (scripts / "via").symlink_to(scripts / "c")
    _denied("bash via/idiom.sh", scripts)


def test_a_library_that_changes_the_idiom_variable_is_uncertain(scripts: Path) -> None:
    _idiom_scripts(scripts, "D=/elsewhere\n")
    (scripts / "c" / "idiom.sh").write_text(_IDIOM + 'source "${D}/lib/inc.sh"\n')
    _denied("bash c/idiom.sh", scripts)


def test_an_unknown_command_before_a_missing_script_denies_it(scripts: Path) -> None:
    _denied(f"{_FROM_C}some-tool --flag; bash missing.sh", scripts)
    _denied(f"{_FROM_C}x=$(some-tool); bash missing.sh", scripts)


def test_the_production_deadline_is_half_a_second_and_passing_it_denies(
    scripts: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert recursive_search.EVALUATION_DEADLINE_SECONDS == 0.5
    ticks = itertools.count()
    # A clock that moves on 0.3 s at every reading: the third reading is past 0.5 s.
    monkeypatch.setattr(recursive_search.time, "monotonic", lambda: next(ticks) * 0.3)
    _denied("grep -R foo src/", scripts)


def test_a_comment_in_a_script_is_not_judged_as_a_statement(scripts: Path) -> None:
    (scripts / "c" / "noted.sh").write_text(
        "# grep -R foo ../x | tail; cat ../x\necho done  # (see ../x)\n"
    )
    assert _judge(f"{_FROM_C}bash noted.sh", scripts)[0] == Decision.ALLOW


def test_a_denied_script_names_the_rephrase_hint(scripts: Path) -> None:
    assert _REPHRASE in _judge(f"{_FROM_C}make; bash missing.sh", scripts)[1]
