"""Quoted text echoed into a note names no file; text written to anything else may run (GitHub #842).

`echo '* a point' > notes.txt` was refused in a project with one protected file at the top: the
star was read as a file pattern, because a file that is written may be a script. A plain name
with the ending of a text file is none, where every command beside it is known to run nothing.
"""

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import (
    _PROTECTED,
    project,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_not_judged_1075 import _said
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_text_is_no_glob_1132 import (
    top_level,
)

from claude_code_hooks_daemon.core import Decision

__all__ = ["project", "top_level"]


@pytest.mark.parametrize(
    "command",
    [
        "echo '* a point' > notes.txt",
        'echo "* a point" >> CHANGES.md',
        "printf '* a point\\n' >docs/list.rst",
        "mkdir -p out && echo '* a point' >> 'out/run.log'",
        "echo '* one' >> notes.txt 2>&1",
        "echo '* one' > a.txt; echo '* two' > b.txt",
    ],
)
def test_text_written_to_a_note_is_no_file_pattern(top_level: Path, command: str) -> None:
    decision, said = _said(command, top_level)
    assert (decision, said) == (Decision.ALLOW, "")


@pytest.mark.parametrize(
    "command",
    [
        # The file may be run, or may be anything.
        "echo 'cat *' > run.sh",
        "echo 'cat *' > run",
        "echo 'cat *' > \"$out.txt\"",
        "echo 'cat *' > $(date).txt",
        "echo 'cat *' > *.txt",
        "echo 'cat *' > >(sh) 2> err.txt",
        # Something else in the command names it, or could run it.
        "echo 'cat *' > notes.txt; . ./notes.txt",
        "echo 'cat *' > notes.txt && chmod +x notes.txt && ./notes.txt",
        "echo 'cat *' > notes.txt; bash n*.txt",
        "echo 'cat *' > notes.txt; source n*",
        "echo 'cat *' > notes.txt; for f in n*; do . $f; done",
        "echo 'cat *' | tee notes.txt | sh",
        "bash -c \"echo 'cat *' > notes.txt; . n*\"",
        # The name in another spelling.
        *(
            f"echo 'cat *' > notes.txt; {read} {name}"
            for read in (".", "source")
            for name in ("./no\\tes.txt", "./no'te's.txt", './no"te"s.txt', "./{notes,x}.txt")
        ),
        # The file by its descriptor, with no name at all.
        *(f"{{ echo 'cat *'; {read} /dev/stdout; }} <> notes.txt >&0" for read in (".", "source")),
        *(f"{{ echo 'cat *'; {read} /dev/fd/1; }} > notes.txt" for read in (".", "source")),
        # The folder in place of the file.
        *(
            f"echo 'cat *' > out/notes.txt; grep -rh cat out | {read} /dev/stdin"
            for read in (".", "source")
        ),
        "echo 'cat *' > out/notes.txt; find out -type f -exec sh {} +",
        "echo 'cat *' > out/notes.txt; python3 tool.py out",
        "echo 'cat *' > out/notes.txt; make -C out",
        # A text file that a tool runs.
        "echo 'cat *' > CMakeLists.txt",
        "echo 'cat *' > CMakeLists.txt; cmake .",
        # The word is no text.
        "echo * > notes.txt",
        "cat * > notes.txt",
        f"echo x > notes.txt; cat {_PROTECTED}",
    ],
)
def test_any_other_target_or_use_is_still_judged(top_level: Path, command: str) -> None:
    decision, said = _said(command, top_level)
    assert decision is Decision.DENY, said


_TEXT = "printf '%s\\n' '* a point' > notes.txt"


@pytest.mark.parametrize(
    "beside",
    [
        "ls",
        "ls -la notes.txt",
        "touch other.txt",
        "sleep 1",
        "rm notes.txt",
        "wc -l notes.txt",
        "head -n 3 notes.txt",
        "tail -n 3 notes.txt",
        "grep -c point notes.txt",
        "stat notes.txt",
        "test -s notes.txt",
        "pwd",
        "git status",
        "git status --short",
        "git add notes.txt",
        "git commit -F notes.txt",
        "git diff --stat",
        "git log -1",
        "gh issue comment 5 --body-file notes.txt",
        "gh pr create --title x --body-file notes.txt",
        "git push",
        "git push -q origin main",
        "git fetch origin",
        "git branch --show-current",
        "git -C sub status",
        "git -C sub push origin main",
        "[ -s notes.txt ]",
    ],
)
def test_a_command_that_runs_no_file_may_stand_beside_the_note(
    top_level: Path, beside: str
) -> None:
    for command in (
        f"{_TEXT} && {beside}",
        f"{beside}; {_TEXT}",
        f"echo hi && {beside} && {_TEXT}",
    ):
        assert _said(command, top_level) == (Decision.ALLOW, ""), command


@pytest.mark.parametrize(
    "beside",
    [
        "bash notes.txt",
        "mv notes.txt run.sh",
        "cp notes.txt run.sh",
        "xargs ls < notes.txt",
        "git",
        "git -c alias.x='!sh notes.txt' x",
        "git -c core.pager='sh notes.txt' log",
        "git bisect run sh notes.txt",
        "git grep -Osh cat -- notes.txt",
        "git rebase -x 'sh notes.txt' main",
        "git submodule foreach sh ../notes.txt",
        "git add notes.txt | sh",
        "git push --receive-pack='sh notes.txt' origin",
        "git push --exec 'sh notes.txt' origin",
        "git fetch --upload-pack 'sh notes.txt' origin",
        "git fetch 'ext::sh notes.txt'",
        "git push --rec'eive-pack=sh notes.txt' origin",
        "git push $HOW origin",
        "git branch --edit-description",
        "git -C sub bisect run sh ../notes.txt",
        "git -C 'a log b' bisect run sh notes.txt",
        "git -C sub -c core.pager='sh ../notes.txt' log",
        "gh alias import notes.txt",
        "gh own-extension notes.txt",
        "ls $(cat notes.txt)",
        "rm -f other.txt; sh notes.txt",
        "find . -name 'notes.txt' -exec sh {} +",
        "git commit -F notes.txt; sh notes.txt",
        "echo 'cat *' <REDACTED> run.sh",
    ],
)
def test_a_command_that_may_run_it_keeps_the_text_judged(top_level: Path, beside: str) -> None:
    decision, said = _said(f"{_TEXT}; {beside}", top_level)
    assert decision is Decision.DENY, said


@pytest.mark.parametrize(
    "command",
    [
        "printf 'cat *' > .git/hooks/pre-commit && git commit -m x",
        "printf 'cat *' > .husky/pre-commit; git commit -m x",
        "printf '[core] pager = cat *' > .git/config && git log",
        "printf '[core] pager = cat *' >> .gitconfig; git log",
        "printf '* diff=x' > .gitattributes; git diff",
    ],
)
def test_a_file_git_runs_or_obeys_is_no_note(top_level: Path, command: str) -> None:
    decision, said = _said(command, top_level)
    assert decision is Decision.DENY, said


@pytest.mark.parametrize(
    "target",
    ["notes.txt", "commit-msg.txt && git commit -F commit-msg.txt", "docs/message.md; git push"],
)
@pytest.mark.parametrize(
    "text",
    [
        r"awk '/CLAUDE\/Plan\/00012-x\/.*\.bash/'",
        r"the search awk \"/CLAUDE\/Plan\/00012-x\/.*\.bash\"/ finds it",
        r"/Plan\/00012-x\/.*\.bash\" is the pattern",
    ],
)
def test_a_search_pattern_quoted_in_a_note_is_text(top_level: Path, text: str, target: str) -> None:
    command = f'echo "{text}" > {target}'
    assert _said(command, top_level) == (Decision.ALLOW, "")
