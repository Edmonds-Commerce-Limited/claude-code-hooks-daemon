"""An Edit that takes away what ran in front of a read is judged as any other (GitHub #1227).

A whole script that reads ``*`` behind a change of the folder is refused, whatever that folder
holds, so an edit of it that only moves lines is let pass (GitHub #1203), unless a line that may
read loses what ran in front of it. The starting folder and ``real`` hold a protected file each,
under a plain name: a star passes over a name that begins with a dot. ``sub`` holds none.
Synthetic fixtures only.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    _SHEBANG,
    _judge,
    _write,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    project as project,
)

from claude_code_hooks_daemon.core import Decision

_FOLDER = "cd real\n"
_READS = "cat *\n"
_TESTED = 'if [[ -z "$n" ]]; then\n'
_GOES = "go() {\n  echo a\n  cd real\n}\n"
_SAYS = 'say() {\n  echo "$1"\n}\n'
_TELLS = 'tell() {\n  echo "$2"\n}\n'
_MATCH = "[[ $a =~ ^(.*)$ ]]\n"
_ANOTHER_MATCH = "[[ $n =~ ^[a-z]+$ ]] && echo b\n"
_READS_THE_MATCH = 'cat "${BASH_REMATCH[1]}"/*\n'

_LOST = {
    "moved-into-block": (
        f"{_FOLDER}{_TESTED}  echo a\nfi\n{_READS}",
        f"{_TESTED}  {_FOLDER}  echo a\nfi\n{_READS}",
    ),
    "moved-behind-read": (_FOLDER + _READS, _READS + _FOLDER),
    "fi-moved": (
        f"{_TESTED}  echo a\nfi\n{_FOLDER}{_READS}",
        f"{_TESTED}  echo a\n{_FOLDER}fi\n{_READS}",
    ),
    "taken-out": (_FOLDER + _READS, _READS),
    "folders-in-another-order": (
        f"cd scripts\ncd ..\n{_FOLDER}{_READS}",
        f"cd scripts\n{_FOLDER}cd ..\n{_READS}",
    ),
    "folder-set-twice": (
        f'd=.\nd=real\ncd "$d"\n{_READS}',
        f'd=real\nd=.\ncd "$d"\n{_READS}',
    ),
    "folder-from-a-value": (
        f'n=real\nd=./$n\ncd "$d"\n{_READS}',
        f'd=./$n\nn=real\ncd "$d"\n{_READS}',
    ),
    "call-behind-read": (f"{_GOES}go\n{_READS}", f"{_GOES}{_READS}go\n"),
    "called-before-defined": (f"{_GOES}go\n{_READS}", f"go\n{_GOES}{_READS}"),
    "function-taken-out": (f"{_GOES}go\n{_READS}", f"go\n{_READS}"),
    "behind-read-in-loop": (
        f"for n in a b; do\n  {_FOLDER}  {_READS}done\n",
        f"for n in a b; do\n  {_READS}  {_FOLDER}done\n",
    ),
    "taken-out-behind-read-in-loop": (
        f"{_FOLDER}for n in a b; do\n  {_READS}  cd ..\n  {_FOLDER}done\n",
        f"{_FOLDER}for n in a b; do\n  {_READS}  cd ..\ndone\n",
    ),
    "out-of-the-function": (
        f"{_GOES}go\n{_READS}",
        f"go() {{\n  echo a\n}}\ngo\n{_READS}{_FOLDER}",
    ),
    "into-another-function": (
        f"{_GOES}back() {{\n  echo b\n}}\ngo\n{_READS}",
        f"go() {{\n  echo a\n}}\nback() {{\n  echo b\n  {_FOLDER}}}\ngo\n{_READS}",
    ),
    "into-a-subshell": (
        f"{_FOLDER}(\n  echo a\n)\n{_READS}",
        f"(\n  {_FOLDER}  echo a\n)\n{_READS}",
    ),
    "read-out-of-a-subshell": (
        f"(\n  {_FOLDER}  echo a\n  {_READS})\n",
        f"(\n  {_FOLDER}  echo a\n)\n{_READS}",
    ),
    "out-of-a-subshell-in-front": (
        f"(\n  echo a\n  cd ..\n)\n{_FOLDER}{_READS}",
        f"(\n  echo a\n)\n{_FOLDER}cd ..\n{_READS}",
    ),
    "in-a-text-that-bash-runs": (
        f"bash <<'EOF'\n{_FOLDER}{_READS}EOF\n",
        f"bash <<'EOF'\n{_READS}{_FOLDER}EOF\n",
    ),
    "in-quotes-that-bash-runs": (
        f"bash -c '\n{_FOLDER}{_READS}'\n",
        f"bash -c '\n{_READS}{_FOLDER}'\n",
    ),
    "value-the-read-names": (f'n=real\ncd "$n"\n{_READS}', f'cd "$n"\nn=real\n{_READS}'),
    "value-named-in-a-run-text": (f"n=real\neval 'cd $n'\n{_READS}", f"eval 'cd $n'\n{_READS}"),
    "block-that-moves": (f"{_TESTED}  {_FOLDER}fi\n{_READS}", f"{_READS}{_TESTED}  {_FOLDER}fi\n"),
    "block-that-sets": (
        f'{_TESTED}  n=real\nfi\ncd "$n"\n{_READS}',
        f'cd "$n"\n{_READS}{_TESTED}  n=real\nfi\n',
    ),
    "another-match-put-in-between": (
        f"{_FOLDER}{_MATCH}{_READS_THE_MATCH}{_READS}",
        f"{_FOLDER}{_MATCH}{_ANOTHER_MATCH}{_READS_THE_MATCH}{_READS}",
    ),
    "another-match-moved-in-between": (
        f"{_FOLDER}{_ANOTHER_MATCH}{_MATCH}{_READS_THE_MATCH}{_READS}",
        f"{_FOLDER}{_MATCH}{_ANOTHER_MATCH}{_READS_THE_MATCH}{_READS}",
    ),
    "read-into-another-arm": (
        f'case "$n" in\na)\n  {_FOLDER}  {_READS}  ;;\nb)\n  echo a\n  ;;\nesac\n',
        f'case "$n" in\na)\n  {_FOLDER}  ;;\nb)\n  echo a\n  {_READS}  ;;\nesac\n',
    ),
    "read-into-the-other-branch": (
        f"{_TESTED}  {_FOLDER}  {_READS}else\n  echo a\nfi\n",
        f"{_TESTED}  {_FOLDER}else\n  echo a\n  {_READS}fi\n",
    ),
}
_KEPT = {
    "two-reads": (f"{_FOLDER}{_READS}wc -l *\n", f"{_FOLDER}wc -l *\n{_READS}"),
    "functions-in-another-order": (
        f"{_GOES}{_SAYS}go\n{_READS}",
        f"{_SAYS}{_GOES}go\n{_READS}",
    ),
    "printing-functions-in-another-order": (
        _SAYS + _TELLS + _FOLDER + _READS,
        _TELLS + _SAYS + _FOLDER + _READS,
    ),
    "taken-out-behind-the-last-read": (f"{_FOLDER}{_READS}cd ..\n", _FOLDER + _READS),
    "value-behind-the-last-read": (
        f"{_FOLDER}{_READS}n=a\ncd ..\n",
        f"{_FOLDER}{_READS}cd ..\n",
    ),
    "values-behind-the-last-read": (
        f"{_FOLDER}{_READS}n=a\nm=b\n",
        f"{_FOLDER}{_READS}m=b\nn=a\n",
    ),
    "values-in-front": (f"n=a\nm=b\n{_FOLDER}{_READS}", f"m=b\nn=a\n{_FOLDER}{_READS}"),
    "values-sorted": (
        f"n=a\nl=$HOME\nm='b c'\n{_FOLDER}{_READS}",
        f"l=$HOME\nm='b c'\nn=a\n{_FOLDER}{_READS}",
    ),
    "unused-value-taken-out": (f"n=1\n{_FOLDER}{_READS}", _FOLDER + _READS),
    "unused-local-taken-out": (
        f"go() {{\n  local n\n  {_FOLDER}  {_READS}}}\ngo\n",
        f"go() {{\n  {_FOLDER}  {_READS}}}\ngo\n",
    ),
    "unused-export-taken-out": (f"export N=1\n{_FOLDER}{_READS}", _FOLDER + _READS),
    "value-behind-a-read-that-does-not-name-it": (
        f'n=1\n{_FOLDER}{_READS}echo "$n"\n',
        f'{_FOLDER}{_READS}n=1\necho "$n"\n',
    ),
    "printing-block-taken-out": (f"{_TESTED}  echo a\nfi\n{_FOLDER}{_READS}", _FOLDER + _READS),
    "printing-block-to-behind": (
        f"{_TESTED}  echo a\nfi\n{_FOLDER}{_READS}",
        f"{_FOLDER}{_READS}{_TESTED}  echo a\nfi\n",
    ),
    "print-beside-a-library": (
        f"source lib.sh\necho 'a'\n{_FOLDER}{_READS}",
        f"source lib.sh\n{_FOLDER}{_READS}echo 'a'\n",
    ),
    "another-match-in-front-of-the-one-that-is-read": (
        f"{_FOLDER}{_MATCH}{_READS_THE_MATCH}{_READS}",
        f"{_FOLDER}{_ANOTHER_MATCH}{_MATCH}{_READS_THE_MATCH}{_READS}",
    ),
    "print-to-in-front": (f"{_FOLDER}{_READS}echo a\n", f"{_FOLDER}echo a\n{_READS}"),
    "print-to-behind": (f"echo a\n{_FOLDER}{_READS}", f"{_FOLDER}{_READS}echo a\n"),
    "check-to-in-front": (
        f"{_FOLDER}{_READS}[[ -n $n ]] || exit 1\n",
        f"{_FOLDER}[[ -n $n ]] || exit 1\n{_READS}",
    ),
    "blanks": (_FOLDER + _READS, f"\n{_FOLDER}\n  {_READS}"),
    "block-indented": (
        f"{_TESTED}{_FOLDER}echo a\n{_READS}fi\n",
        f"{_TESTED}  {_FOLDER}  echo a\n  {_READS}fi\n",
    ),
    "text-in-a-here-document": (
        f"{_FOLDER}cat <<'EOF' > n.txt\ncd ..\none\nEOF\n{_READS}",
        f"{_FOLDER}cat <<'EOF' > n.txt\none\ncd ..\nEOF\n{_READS}",
    ),
}


def _edit(root: Path, old: str, new: str) -> Decision:
    """An Edit of the whole text of a script."""
    script = root / "scripts" / "x.bash"
    script.write_text(_SHEBANG + old)
    return _judge(root, "Edit", {"file_path": str(script), "old_string": old, "new_string": new})


@pytest.mark.parametrize(("old", "new"), _LOST.values(), ids=_LOST)
def test_a_read_that_loses_what_ran_in_front_of_it_is_refused(
    project: Path, old: str, new: str
) -> None:
    # Without these two, the edit would be let pass, or refused, for another reason.
    assert _write(project, old) == Decision.DENY
    assert _write(project, new) == Decision.DENY

    assert _edit(project, old, new) == Decision.DENY


@pytest.mark.parametrize(("old", "new"), _LOST.values(), ids=_LOST)
def test_so_is_it_where_only_the_new_place_holds_a_protected_file(
    project: Path, old: str, new: str
) -> None:
    (project / "sub").mkdir()
    (project / "sub" / "a.md").touch()
    old, new = old.replace("cd real", "cd sub"), new.replace("cd real", "cd sub")
    assert _write(project, new) == Decision.DENY

    assert _edit(project, old, new) == Decision.DENY


@pytest.mark.parametrize(("old", "new"), _KEPT.values(), ids=_KEPT)
def test_an_edit_that_leaves_each_read_what_it_had_is_allowed(
    project: Path, old: str, new: str
) -> None:
    assert _write(project, old) == Decision.DENY
    assert _write(project, new) == Decision.DENY
    assert _edit(project, old, new.replace(_READS, f"cd ..\n{_READS}", 1)) == Decision.DENY

    assert _edit(project, old, new) == Decision.ALLOW
