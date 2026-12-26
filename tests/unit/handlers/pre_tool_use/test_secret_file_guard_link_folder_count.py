"""The verdict does not depend on how many folders in the project hold links.

Reported by a peer team: after a computed directory change, a script naming a
path through a project link (``shellscripts/toolbox/run.sh``, ``toolbox`` a link)
was denied once the project held more than ``LINK_DIRECTORY_CAP`` link-holding
folders, and allowed with two. Past that count the walk stopped resolving the
word and denied any word that could pass through a link, naming the first
pattern in the list whether or not the link reached anything protected.

Each shape is judged in a project with two link-holding folders and in one past
the cap: the verdicts must agree. A word that really reaches a protected file
through a link stays denied in both.

Synthetic fixtures only: the protected file is a dummy outside the project, its
name assembled so this file never spells one. The computed moves are assembled
too: this file is itself judged by the guard it tests.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.indexed_project import index_project
from tests.not_judged import warning_for

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import (
    link_index,
    path_exclusion,
    protected_file_index,
    shell_snapshot,
)
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

_PROTECTED = "id_" + "rsa"
_SHEBANG = "#!/usr/bin/env bash\n"
_CD = "c" + "d"
_REPO = '"$repo"'
#: A pattern list no file in the fixture matches.
_NOTHING_MATCHES = ["*.nomatch-zz-" + "fixture*"]

#: What a Write's warning names when a path could not be followed, or a glob was too wide.
_LINK_REASON = "a path could not be followed through a link"
_TOO_WIDE_REASON = "a globbed word matches more than the guard follows"

#: Two folders hold links (the control), or more than the walkers resolve one by one.
FOLDER_COUNTS = [2, sfm.LINK_DIRECTORY_CAP + 4]

#: The reported shapes: a computed move, then a path through ``shellscripts/toolbox``.
SHAPES = [
    f'{_CD} "$(dirname "$0")/.." && shellscripts/toolbox/run.sh',
    f"{_CD} {_REPO} && shellscripts/toolbox/run.sh",
    'env -C "${repo}" shellscripts/toolbox/run.sh',
    f'{_CD} "$(git rev-parse --show-toplevel)" && bash shellscripts/toolbox/run.sh',
    f"{_CD} {_REPO} && cat shellscripts/toolbox/README.txt",
    f"{_CD} {_REPO}; source shellscripts/toolbox/lib.sh",
    f"{_CD} {_REPO} && ./shellscripts/toolbox/run.sh",
    f"push{_CD} {_REPO} && shellscripts/toolbox/run.sh",
]

#: A computed move, then a glob character bash never expands: the exit status, quoted text.
UNEXPANDED = [
    f'{_CD} {_REPO} && run; echo "exit $?"',
    f"{_CD} {_REPO} && run; echo exit $?",
    f'{_CD} {_REPO} || exit 1\necho "static exit $?"\ncode=$?\necho "exit $code"',
    f"{_CD} {_REPO}; [ $? -eq 0 ] && echo yes",
    f"{_CD} {_REPO} && echo '?'",
]

#: A script preamble in the reported style.
PREAMBLE = (
    f'repo="$({_CD} "$(dirname "$0")/.." && pwd)"\n'
    f"{_CD} {_REPO}\n"
    "shellscripts/toolbox/run.sh\n"
    "cat shellscripts/toolbox/README.txt\n"
)

#: A computed move, then a word that really reaches the protected dummy through a link.
REACHING = [
    f"{_CD} {_REPO} && cat shellscripts/late",
    f"{_CD} {_REPO} && cat late",
    f"{_CD} {_REPO} && cat shellscripts/outward/{_PROTECTED}",
    'env -C "${repo}" cat shellscripts/late',
    f"{_CD} {_REPO} && cat shellscripts/l*",
]

#: A reaching word holding ``..``: past the cap the guard cannot follow it.
_DOTDOT_REACHING = f"{_CD} {_REPO} && cat shellscripts/../shellscripts/late"


@dataclass(frozen=True)
class Project:
    root: Path
    outside: Path


def _build(base: Path, folders: int) -> Project:
    outside = base / "outside"
    outside.mkdir()
    (outside / _PROTECTED).write_bytes(b"DUMMY\n")
    root = base / "proj"
    toolbox = root / "tools" / "toolbox"
    toolbox.mkdir(parents=True)
    for name in ("run.sh", "lib.sh", "README.txt"):
        (toolbox / name).write_bytes(b"echo hi\n")
    (root / "r.md").write_bytes(b"hello\n")
    (root / "shellscripts").mkdir()
    (root / "shellscripts" / "toolbox").symlink_to(toolbox)
    # The rest of the link-holding folders: harmless links, like node_modules/.bin.
    for number in range(folders - 1):
        holder = root / f"w{number:02d}" / ".bin"
        holder.mkdir(parents=True)
        (holder / "tool").symlink_to(root / "r.md")
    return Project(root=root, outside=outside)


@pytest.fixture(params=FOLDER_COUNTS, ids=["two-folders", "past-the-cap"])
def project(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Project]:
    built = _build(tmp_path.resolve(), request.param)
    monkeypatch.chdir("/")
    monkeypatch.setenv("TMPDIR", str(built.outside))
    protected_file_index.reset_index_cache()
    link_index.reset_link_indexes()
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(built.root)),
        patch.object(sfm, "resolve_project_root", return_value=str(built.root)),
        patch.object(path_exclusion, "resolve_project_root", return_value=str(built.root)),
    ):
        index_project(built.root, SecretFileGuardHandler()._patterns())
        link_index.prewarm(str(built.root))
        link_index.wait_for_link_index(60.0)
        assert link_index.link_scan_for(str(built.root)) is not None
        yield built
    link_index.reset_link_indexes()
    protected_file_index.reset_index_cache()


def _handler(patterns: list[str] | None) -> SecretFileGuardHandler:
    handler = SecretFileGuardHandler()
    if patterns is not None:
        handler._mode = "replace"
        handler._protected_paths = patterns
    return handler


def _decide(handler: SecretFileGuardHandler, hook_input: dict[str, Any]) -> Decision:
    if not handler.matches(hook_input):
        return Decision.ALLOW
    return handler.handle(hook_input).decision


def _bash(command: str, cwd: Path, patterns: list[str] | None = None) -> Decision:
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(cwd),
    }
    return _decide(_handler(patterns), hook_input)


def _write(content: str, cwd: Path, patterns: list[str] | None = None) -> Decision:
    hook_input: dict[str, Any] = {
        "tool_name": "Write",
        "tool_input": {"file_path": str(cwd / "build.bash"), "content": content},
        "cwd": str(cwd),
    }
    return _decide(_handler(patterns), hook_input)


def _both(command: str, cwd: Path, patterns: list[str] | None = None) -> tuple[Decision, Decision]:
    return _bash(command, cwd, patterns), _write(f"{_SHEBANG}{command}\n", cwd, patterns)


def _write_warning(content: str, cwd: Path) -> str:
    """The warning of a Write the guard ALLOWED without fully judging; fails if there is none."""
    hook_input: dict[str, Any] = {
        "tool_name": "Write",
        "tool_input": {"file_path": str(cwd / "build.bash"), "content": content},
        "cwd": str(cwd),
    }
    handler = _handler(None)
    assert handler.matches(hook_input)
    result = handler.handle(hook_input)
    assert result.decision is Decision.ALLOW
    assert result.rule is None
    text = " ".join(result.context or [])
    assert "could NOT fully judge" in text, text
    assert "Not judged:" in text
    assert "not judged again when it runs" in text
    return text


def _both_warned(command: str, cwd: Path, reason: str) -> None:
    """Bash warns naming the command's last word, a Write of it as a script naming ``reason``."""
    hook_input = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}
    assert command.split()[-1] in warning_for(_handler(None), hook_input)
    assert reason in _write_warning(f"{_SHEBANG}{command}\n", cwd)


def _add_reaching_links(project: Project) -> None:
    (project.root / "shellscripts" / "late").symlink_to(project.outside / _PROTECTED)
    (project.root / "shellscripts" / "outward").symlink_to(project.outside)
    # In the last link-holding folder, past the slice the walk used to resolve.
    last = sorted(project.root.glob("w*/.bin"))
    holder = last[-1] if last else project.root / "shellscripts"
    (holder / "late").symlink_to(project.outside / _PROTECTED)


def _add_one_letter_link(project: Project) -> None:
    """In every link-holding folder, a link of one letter to the protected dummy."""
    for holder in [project.root / "shellscripts", *project.root.glob("w*/.bin")]:
        (holder / "k").symlink_to(project.outside / _PROTECTED)


def test_the_fixture_is_past_the_cap_only_where_meant(project: Project) -> None:
    cwds = sfm.effective_cwds(f"{_CD} {_REPO}", str(project.root))
    holders = len(list(project.root.glob("w*/.bin"))) + 1
    assert cwds.overflowed is (holders > sfm.LINK_DIRECTORY_CAP)
    assert cwds.named is None


@pytest.mark.parametrize("command", SHAPES)
def test_a_reported_shape_is_allowed(project: Project, command: str) -> None:
    assert _both(command, project.root) == (Decision.ALLOW, Decision.ALLOW)


@pytest.mark.parametrize("command", SHAPES)
def test_a_pattern_list_matching_nothing_allows(project: Project, command: str) -> None:
    assert _both(command, project.root, _NOTHING_MATCHES) == (Decision.ALLOW, Decision.ALLOW)


@pytest.mark.parametrize("command", UNEXPANDED)
def test_a_glob_character_bash_never_expands_reaches_nothing(
    project: Project, command: str
) -> None:
    _add_one_letter_link(project)
    assert _both(command, project.root) == (Decision.ALLOW, Decision.ALLOW)


@pytest.mark.parametrize("beside", ["", "run; echo $?; ", "echo '?'; "])
def test_an_expanded_glob_character_still_reaches(project: Project, beside: str) -> None:
    _add_one_letter_link(project)
    command = f"{_CD} {_REPO} && {beside}cat ?"
    assert _both(command, project.root) == (Decision.DENY, Decision.DENY)


def test_the_reported_preamble_is_allowed(project: Project) -> None:
    assert _write(f"{_SHEBANG}{PREAMBLE}", project.root) is Decision.ALLOW


@pytest.mark.parametrize("command", REACHING)
def test_a_word_reaching_the_protected_file_through_a_link_is_denied(
    project: Project, command: str
) -> None:
    _add_reaching_links(project)
    assert _both(command, project.root) == (Decision.DENY, Decision.DENY)


def test_a_reaching_word_with_dotdot_is_denied_where_it_can_be_followed(
    project: Project,
) -> None:
    """Under the cap the word is followed to the protected file: a real match on both tools.

    Past the cap the guard cannot follow a ``..`` word from every folder. Bash
    judges the statement alone from the call's folder too, and finds the match
    there; a Write warns.
    """
    _add_reaching_links(project)
    if sfm.effective_cwds(f"{_CD} {_REPO}", str(project.root)).overflowed:
        assert _bash(_DOTDOT_REACHING, project.root) is Decision.DENY
        assert _LINK_REASON in _write_warning(f"{_SHEBANG}{_DOTDOT_REACHING}\n", project.root)
    else:
        assert _both(_DOTDOT_REACHING, project.root) == (Decision.DENY, Decision.DENY)


def test_a_read_through_a_link_in_the_last_holding_folder_is_denied(project: Project) -> None:
    _add_reaching_links(project)
    assert _both(f"{_CD} {_REPO} && cat .bin/late", project.root) == (
        Decision.DENY,
        Decision.DENY,
    )


@pytest.mark.parametrize("word", ["t2", "t2/x"])
def test_a_link_loop_past_the_cap_warns_on_both_routes(project: Project, word: str) -> None:
    """A loop resolves nowhere, so past the cap neither route can judge it."""
    (project.root / "shellscripts" / "t2").symlink_to(project.root / "shellscripts" / "chat")
    (project.root / "shellscripts" / "chat").symlink_to(project.root / "shellscripts" / "t2")
    if not sfm.effective_cwds(f"{_CD} {_REPO}", str(project.root)).overflowed:
        pytest.skip("under the cap a loop is judged by its realpath, as before")
    _both_warned(f"{_CD} {_REPO} && cat {word}", project.root, _LINK_REASON)


def test_a_path_through_a_link_to_a_file_not_yet_made_is_allowed(project: Project) -> None:
    """A missing leaf behind a harmless link (an output file) is judged by its real path."""
    command = f"{_CD} {_REPO} && echo x > shellscripts/toolbox/out.log"
    assert _both(command, project.root) == (Decision.ALLOW, Decision.ALLOW)


#: A test suite for a shell library: plain globs after a computed move (second report).
GLOB_SHAPES = [
    f"{_CD} {_REPO} && ls *",
    f'{_CD} {_REPO} && for f in *; do echo "$f"; done',
    f"{_CD} {_REPO} && bats *.bats",
    f"{_CD} {_REPO} && bats tests/*.bats",
    f'{_CD} {_REPO} && for t in tests/*.sh; do bash "$t"; done',
    f'{_CD} "$(dirname "$0")" && shellcheck *.sh',
]

#: The reported suite, as a whole script.
SUITE = (
    f'here="$({_CD} "$(dirname "$0")" && pwd)"\n'
    f'{_CD} "$here"\n'
    'for f in *; do echo "$f"; done\n'
    "bats *.bats\n"
    'for t in tests/*.sh; do bash "$t"; done\n'
)

#: A computed move, then a glob whose match reaches the protected dummy through a link.
GLOB_REACHING = [
    f"{_CD} {_REPO} && cat *",
    f"{_CD} {_REPO} && cat tests/*.sh",
    f'{_CD} {_REPO} && for f in tests/*; do cat "$f"; done',
    f"{_CD} {_REPO} && cat tests/l?te.sh",
]

#: Third report: an orchestrator written into shellscripts/, computed move and relative paths.
ORCHESTRATOR = (
    f'root="$({_CD} "$(dirname "${{BASH_SOURCE[0]}}")/.." && pwd)"\n'
    f'{_CD} "$root"\n'
    "source shellscripts/toolbox/lib.sh\n"
    "./shellscripts/toolbox/run.sh triage\n"
    'for step in shellscripts/toolbox/*.sh; do bash "$step"; done\n'
    "cat tests/a.bats > untracked/triage.log\n"
)


def _add_suite(project: Project) -> None:
    """A suite folder holding a real test and links to the library, as a shell library's tests do."""
    tests = project.root / "tests"
    tests.mkdir()
    (tests / "a.bats").write_bytes(b"@test x { true; }\n")
    (tests / "helper.sh").symlink_to(project.root / "tools" / "toolbox" / "lib.sh")
    (tests / "lib.bats").symlink_to(project.root / "tools" / "toolbox" / "lib.sh")


@pytest.mark.parametrize("command", GLOB_SHAPES)
def test_a_glob_through_harmless_links_is_allowed(project: Project, command: str) -> None:
    _add_suite(project)
    assert _both(command, project.root) == (Decision.ALLOW, Decision.ALLOW)


@pytest.mark.parametrize("command", GLOB_SHAPES)
def test_a_glob_with_a_pattern_list_matching_nothing_allows(project: Project, command: str) -> None:
    _add_suite(project)
    assert _both(command, project.root, _NOTHING_MATCHES) == (Decision.ALLOW, Decision.ALLOW)


def test_the_reported_suite_is_allowed(project: Project) -> None:
    _add_suite(project)
    assert _write(f"{_SHEBANG}{SUITE}", project.root / "tests") is Decision.ALLOW


def test_the_orchestrator_shape_is_allowed(project: Project) -> None:
    _add_suite(project)
    assert _write(f"{_SHEBANG}{ORCHESTRATOR}", project.root / "shellscripts") is Decision.ALLOW


@pytest.mark.parametrize("command", GLOB_REACHING)
def test_a_glob_reaching_the_protected_file_through_a_link_is_denied(
    project: Project, command: str
) -> None:
    _add_suite(project)
    (project.root / "tests" / "late.sh").symlink_to(project.outside / _PROTECTED)
    assert _both(command, project.root) == (Decision.DENY, Decision.DENY)


#: A glob whose expansion names the protected dummy directly, through no link.
GLOB_PLAIN_REACHING = ["*", "ke?s/*", "k*/i*", ".vau*/*", "i?_*"]


def _add_plain_protected(project: Project) -> None:
    """The protected dummy, as a plain file, at the root, in folders and in the last holder."""
    for folder in (project.root, project.root / "keys", project.root / ".vault"):
        folder.mkdir(exist_ok=True)
        (folder / _PROTECTED).write_bytes(b"DUMMY\n")
    last = sorted(project.root.glob("w*/.bin"))[-1]
    (last / _PROTECTED).write_bytes(b"DUMMY\n")
    protected_file_index.reset_index_cache()
    index_project(project.root, SecretFileGuardHandler()._patterns())


@pytest.mark.parametrize("word", GLOB_PLAIN_REACHING)
def test_a_glob_naming_a_protected_file_through_no_link_after_a_move_is_denied(
    project: Project, word: str
) -> None:
    """Every match is judged by its spelling too, not only one met through a link."""
    _add_plain_protected(project)
    assert _both(f"{_CD} {_REPO} && cat {word}", project.root) == (Decision.DENY, Decision.DENY)


@pytest.mark.parametrize("word", GLOB_PLAIN_REACHING)
def test_a_glob_naming_a_protected_file_through_no_link_is_denied_without_a_move(
    project: Project, word: str
) -> None:
    """Under the cap and past it, with no directory change: the match itself is judged."""
    _add_plain_protected(project)
    assert _both(f"cat {word}", project.root) == (Decision.DENY, Decision.DENY)


def test_ls_in_a_folder_holding_a_protected_file_is_denied(project: Project) -> None:
    """``ls *`` expands to the protected name, so the word does mention it."""
    _add_plain_protected(project)
    assert _both(f"{_CD} keys && ls *", project.root) == (Decision.DENY, Decision.DENY)


#: Globs over the same tree that match no protected file.
GLOB_PLAIN_HARMLESS = [
    "*.md",
    "tools/*/*.sh",
    "shellscripts/toolbox/*",
    "w0?/.bin/to*",
    "@(r).md",
    "+(t)ools/*/*.sh",
]


@pytest.mark.parametrize("word", GLOB_PLAIN_HARMLESS)
def test_a_glob_matching_no_protected_file_is_allowed(project: Project, word: str) -> None:
    _add_plain_protected(project)
    assert _both(f"cat {word}", project.root) == (Decision.ALLOW, Decision.ALLOW)
    assert _both(f"{_CD} {_REPO} && cat {word}", project.root) == (Decision.ALLOW, Decision.ALLOW)


@pytest.mark.parametrize("tail", ["*", "?d_*", "@(i)d*"])
def test_an_absolute_glob_outside_the_project_naming_a_protected_file_is_denied(
    project: Project, tail: str
) -> None:
    """Outside the project there is no index: the match is judged by its own path."""
    assert _both(f"cat {project.outside}/{tail}", project.root) == (Decision.DENY, Decision.DENY)


def test_an_absolute_glob_outside_the_project_matching_nothing_protected_is_allowed(
    project: Project,
) -> None:
    public = project.outside.parent / "public"
    public.mkdir()
    (public / "notes.txt").write_bytes(b"hello\n")
    assert _both(f"cat {public}/*", project.root) == (Decision.ALLOW, Decision.ALLOW)


#: A brace list spelling the protected folder: both routes must deny it.
BRACE_REACHING = ["k{e,x}ys/*", "{keys,zz}/i*"]


@pytest.mark.parametrize("word", BRACE_REACHING)
def test_a_brace_list_reaching_a_protected_file_is_denied(project: Project, word: str) -> None:
    _add_plain_protected(project)
    assert _both(f"cat {word}", project.root) == (Decision.DENY, Decision.DENY)


def _add_outside_layout(project: Project) -> None:
    """A harmless folder in the project, a nested dummy outside, a harmless sibling."""
    (project.root / "kit").mkdir()
    (project.root / "kit" / "a.txt").write_bytes(b"hello\n")
    (project.outside / "sub").mkdir()
    (project.outside / "sub" / _PROTECTED).write_bytes(b"DUMMY\n")
    docs = project.outside.parent / "docs"
    docs.mkdir()
    (docs / "guide.txt").write_bytes(b"hello\n")
    (docs / "more").mkdir()
    (docs / "more" / "notes.txt").write_bytes(b"hello\n")


def _outside_reaching(project: Project) -> list[str]:
    out = project.outside
    return [
        f"cat {out}/**",
        f"cat {out}/i**",
        f"shopt -s globstar\ncat {out}/**",
        f"cat {project.root}/k*/../../outside/*",
        "cat ../outside/*",
        "cat ../o*/*",
        f"{_CD} kit && cat ../../outside/*",
        "cat ki*/../../outside/*",
        f"{_CD} {out} && cat s*/*",
    ]


@pytest.mark.parametrize("case", range(9))
def test_a_glob_whose_match_lies_outside_the_project_is_denied(project: Project, case: int) -> None:
    """Judged by where each match really is, not by how the word starts."""
    _add_outside_layout(project)
    command = _outside_reaching(project)[case]
    assert _both(command, project.root) == (Decision.DENY, Decision.DENY)


@pytest.mark.parametrize(
    "command",
    [
        "cat ../docs/*",
        "cat ../d*/*",
        "cat ../docs/m*/*",
        f"{_CD} kit && cat ../../docs/*",
        "cat ki*/../../docs/*",
        "cat kit/../*.md",
    ],
)
def test_a_glob_leaving_the_project_for_harmless_files_is_allowed(
    project: Project, command: str
) -> None:
    _add_outside_layout(project)
    assert _both(command, project.root) == (Decision.ALLOW, Decision.ALLOW)


@pytest.mark.parametrize("bash_defaults", [True, False], ids=["defaults-known", "options-unknown"])
def test_the_outside_verdicts_hold_whatever_bash_options_are_known(
    project: Project, bash_defaults: bool
) -> None:
    """With no shell snapshot (as in CI) globstar may be on: ``**`` descends, dots stay hidden."""
    _add_outside_layout(project)
    (project.outside.parent / "docs" / ".hidden").mkdir()
    (project.outside.parent / "docs" / ".hidden" / _PROTECTED).write_bytes(b"DUMMY\n")
    with patch.object(sfm, "default_glob_semantics", return_value=bash_defaults):
        for command in _outside_reaching(project):
            assert _both(command, project.root) == (Decision.DENY, Decision.DENY), command
        for command in ("cat ../docs/*", "cat ../docs/**/*.txt", "cat ../docs/**Note"):
            assert _both(command, project.root) == (Decision.ALLOW, Decision.ALLOW), command


def _add_dot_only_outside(project: Project) -> Path:
    """A folder outside the project whose dummies sit only under dot directories."""
    out = project.outside.parent / "dotout"
    (out / ".hid").mkdir(parents=True)
    (out / ".hid" / _PROTECTED).write_bytes(b"DUMMY\n")
    (out / "sub" / ".d").mkdir(parents=True)
    (out / "sub" / ".d" / _PROTECTED).write_bytes(b"DUMMY\n")
    (project.root / "keys").mkdir(exist_ok=True)
    return out


def _dot_only_reads(project: Project, out: Path) -> list[str]:
    return [
        "cat ../dotout/*/*",
        f"cat {out}/*/i*",
        f"{_CD} keys && cat ../../dotout/*/*",
        f"cat {project.root}/k*/../../dotout/*/i*",
        f"cat {out}/sub/*/*",
    ]


@pytest.mark.parametrize(
    "switch", ["shopt -s dotglob", "bash -O dotglob -c true", "GLOBIGNORE=x", "source ./env.sh"]
)
@pytest.mark.parametrize("case", range(5))
def test_a_glob_reaching_dot_names_once_dotglob_may_be_on_is_denied(
    project: Project, switch: str, case: int
) -> None:
    out = _add_dot_only_outside(project)
    command = f"{switch}\n{_dot_only_reads(project, out)[case]}"
    assert _both(command, project.root) == (Decision.DENY, Decision.DENY)


def _options_in_a_variable(read: str) -> list[str]:
    """``dotglob`` switched on through a word the pattern never sees after whitespace."""
    return [
        f"o='-O dotglob'; bash $o -c '{read}'",
        f"opts=(-O dotglob); bash \"${{opts[@]}}\" -c '{read}'",
        f"o=\"-O dotglob\"; bash $o -c '{read}'",
        f"o=$'-O dotglob'; bash $o -c '{read}'",
        f"o=(-O dotglob)\nbash \"${{o[@]}}\" <<'EOF'\n{read}\nEOF",
    ]


@pytest.mark.parametrize("snapshot", [False, True], ids=["no-snapshot", "snapshot-off"])
@pytest.mark.parametrize("case", range(5))
def test_dotglob_set_through_a_variable_reaches_dot_names(
    project: Project, monkeypatch: pytest.MonkeyPatch, snapshot: bool, case: int
) -> None:
    out = _add_dot_only_outside(project)
    config = project.outside.parent / "config"
    if snapshot:
        (config / "shell-snapshots").mkdir(parents=True)
        (config / "shell-snapshots" / "snapshot-bash-1.sh").write_text(
            "shopt -u dotglob\nshopt -u globstar\nshopt -u nocaseglob\nshopt -s globasciiranges\n"
        )
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    shell_snapshot.reset_snapshot_cache()
    command = _options_in_a_variable(f"cat {out}/*/i*")[case]
    assert _both(command, project.root) == (Decision.DENY, Decision.DENY)


#: Snapshots that do not positively show bash with ``dotglob`` off.
SNAPSHOTS_NOT_PROVING_DOTGLOB_OFF = {
    "snapshot-zsh-1.sh": "setopt globdots\n",
    "snapshot-zsh-2.sh": "shopt -u dotglob\n",
    "snapshot-bash-3.sh": "shopt -u globstar\n",
    "snapshot-bash-4.sh": "shopt -s dotglob extglob\n",
    "snapshot-bash-5.sh": "shopt -u dotglob\nsetopt GLOB_DOTS\n",
}


def _use_snapshot(project: Project, monkeypatch: pytest.MonkeyPatch, name: str, text: str) -> None:
    config = project.outside.parent / "config"
    (config / "shell-snapshots").mkdir(parents=True)
    (config / "shell-snapshots" / name).write_text(text)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    shell_snapshot.reset_snapshot_cache()


@pytest.mark.parametrize("name", sorted(SNAPSHOTS_NOT_PROVING_DOTGLOB_OFF))
def test_a_snapshot_not_proving_dotglob_off_lets_dot_names_match(
    project: Project, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    _add_dot_only_outside(project)
    _use_snapshot(project, monkeypatch, name, SNAPSHOTS_NOT_PROVING_DOTGLOB_OFF[name])
    assert _both("cat ../dotout/*/*", project.root) == (Decision.DENY, Decision.DENY)


def test_a_bash_snapshot_with_dotglob_off_hides_dot_names(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    _add_dot_only_outside(project)
    _use_snapshot(project, monkeypatch, "snapshot-bash-1.sh", "shopt -u dotglob\n")
    assert _both("cat ../dotout/*/*", project.root) == (Decision.ALLOW, Decision.ALLOW)


@pytest.mark.parametrize(
    "command",
    [
        "zsh -o globdots -c 'cat ../dotout/*/*'",
        "setopt globdots\ncat ../dotout/*/*",
        "setopt GLOB_DOTS\ncat ../dotout/*/*",
        "unsetopt nullglob\ncat ../dotout/*/*",
    ],
)
def test_a_zsh_option_spelling_lets_dot_names_match(project: Project, command: str) -> None:
    _add_dot_only_outside(project)
    assert _both(command, project.root) == (Decision.DENY, Decision.DENY)


@pytest.mark.parametrize("case", range(5))
def test_a_glob_does_not_reach_dot_names_while_dotglob_is_off(project: Project, case: int) -> None:
    out = _add_dot_only_outside(project)
    command = _dot_only_reads(project, out)[case]
    with patch.object(sfm, "dot_names_hidden", return_value=True):
        assert _both(command, project.root) == (Decision.ALLOW, Decision.ALLOW)


def test_a_glob_naming_no_place_is_judged_by_where_it_reads(project: Project) -> None:
    """Inside the project ``*/*`` names no place (index exemption); outside, each match is judged."""
    _add_plain_protected(project)
    _add_outside_layout(project)
    for word in ("*/*", f"{project.root}/*/*"):
        assert _both(f"cat {word}", project.root) == (Decision.ALLOW, Decision.ALLOW)
    assert _both(f"cat {project.outside}/*/*", project.root) == (Decision.DENY, Decision.DENY)


#: A grep/rg/find filter value naming the protected name, after an unrelated glob.
FILTER_AFTER_GLOB = [
    f"ls *.md\ngrep -r --include={_PROTECTED} foo src/",
    f"ls *.md\nrg -g '{_PROTECTED}' foo src",
    f"ls *.md\nrg --glob '{_PROTECTED}' foo src",
    f"ls *.md\nrg -g {_PROTECTED} foo src",
    f"ls *.md\nfind src -name {_PROTECTED}",
]


@pytest.mark.parametrize("script", FILTER_AFTER_GLOB)
def test_a_filter_value_in_a_script_stays_denied_beside_a_glob(
    project: Project, script: str
) -> None:
    """The index only adds findings on the script route: its filter exemption clears none."""
    (project.root / "src").mkdir()
    (project.root / "src" / "a.py").write_bytes(b"x = 1\n")
    assert _write(f"{_SHEBANG}{script}\n", project.root) is Decision.DENY


#: Extglob classes spelling the protected folder, live once ``extglob`` is on.
EXTGLOB_REACHING = ["+(k)eys/*", "@(keys)/*", "?(k)eys/*", "!(zz)/i*"]


@pytest.mark.parametrize("word", EXTGLOB_REACHING)
def test_an_extglob_reaching_a_protected_file_is_denied(project: Project, word: str) -> None:
    _add_plain_protected(project)
    assert _both(f"shopt -s extglob\ncat {word}", project.root) == (Decision.DENY, Decision.DENY)


def test_a_globstar_past_the_cap_warns_on_both_routes(project: Project) -> None:
    if not sfm.effective_cwds(f"{_CD} {_REPO}", str(project.root)).overflowed:
        pytest.skip("only the past-the-cap walk expands from every folder")
    _both_warned(f"{_CD} {_REPO} && cat shellscripts/**", project.root, _LINK_REASON)


def test_a_glob_reaching_through_the_last_holding_folder_is_denied(project: Project) -> None:
    _add_reaching_links(project)
    assert _both(f"{_CD} {_REPO} && cat .bin/l*", project.root) == (Decision.DENY, Decision.DENY)


def test_a_glob_past_the_match_limit_warns_on_both_routes(project: Project) -> None:
    """An expansion that cannot finish is a doubt."""
    _add_suite(project)
    with patch.object(sfm, "GLOB_WORD_MATCH_CAP", 0):
        _both_warned(f"{_CD} {_REPO} && cat tests/*", project.root, _TOO_WIDE_REASON)


@pytest.mark.parametrize("word", ["../*", "t*", "t2/*"])
def test_a_glob_past_the_cap_warns_on_both_routes(project: Project, word: str) -> None:
    """``..``, and a glob meeting a link loop, cannot be judged past the cap."""
    (project.root / "shellscripts" / "t2").symlink_to(project.root / "shellscripts" / "chat")
    (project.root / "shellscripts" / "chat").symlink_to(project.root / "shellscripts" / "t2")
    if not sfm.effective_cwds(f"{_CD} {_REPO}", str(project.root)).overflowed:
        pytest.skip("under the cap these are judged by their expansions, as before")
    _both_warned(f"{_CD} {_REPO} && cat {word}", project.root, _LINK_REASON)


def test_a_glob_past_the_cap_beside_an_unlistable_directory_denies(project: Project) -> None:
    """The glob reaches a protected file from a directory that can be listed."""
    _add_reaching_links(project)
    _add_suite(project)
    real_scandir = os.scandir
    refused = str(project.root / "tests")

    def refuse(path: Any) -> Any:
        if str(path) == refused:
            raise PermissionError(13, "refused", str(path))
        return real_scandir(path)

    if not sfm.effective_cwds(f"{_CD} {_REPO}", str(project.root)).overflowed:
        pytest.skip("only the past-the-cap walk lists directories")
    with patch.object(os, "scandir", side_effect=refuse):
        assert _bash(f"{_CD} {_REPO} && cat *", project.root) is Decision.DENY


@pytest.mark.parametrize("word", ["t*", "*"])
def test_a_broken_link_beside_a_link_to_a_protected_file_denies(
    project: Project, word: str
) -> None:
    """The match that resolves decides, wherever it stands beside one that does not."""
    _add_reaching_links(project)
    folder = project.root / "shellscripts"
    (folder / "t1").symlink_to(folder / "t1")
    (folder / "t2").symlink_to(project.root / ".bin" / "late")
    (folder / "t3").symlink_to(folder / "t3")
    assert _bash(f"{_CD} {_REPO} && cat {word}", project.root) is Decision.DENY


def test_a_broken_link_in_one_folder_does_not_hide_a_match_in_another(project: Project) -> None:
    """Past the cap each folder is expanded in turn: the one that reaches a protected file decides."""
    _add_reaching_links(project)
    holders = sorted(project.root.glob("w*/.bin"))
    if not holders:
        pytest.skip("only the past-the-cap walk expands from every folder")
    (holders[0] / "l0").symlink_to(holders[0] / "l0")
    assert _bash(f"{_CD} {_REPO} && cat l*", project.root) is Decision.DENY


def test_an_unlistable_directory_warns(project: Project) -> None:
    """A directory the walk cannot list may hold a link: a doubt past the cap too (#965)."""
    real_scandir = os.scandir
    refused = str(project.root / "shellscripts")

    def refuse(path: Any) -> Any:
        if str(path) == refused:
            raise PermissionError(13, "refused", str(path))
        return real_scandir(path)

    cwds = sfm.effective_cwds(f"{_CD} {_REPO}", str(project.root))
    if not cwds.overflowed:
        pytest.skip("only the past-the-cap walk lists directories")
    with patch.object(os, "scandir", side_effect=refuse):
        assert _bash(f"{_CD} {_REPO} && cat late", project.root) is Decision.ALLOW
