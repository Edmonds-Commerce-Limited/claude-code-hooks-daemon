"""Tests for the shell-context scan, comment removal and script-location modelling."""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils.script_paths import (
    disturbed_name,
    model_script_paths,
    shell_contexts,
    without_comments,
)

_DIR_OF_SOURCE = '"$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"'


class TestComments:
    """A ``#`` is a comment only where it starts a word outside quotes and expansions."""

    @pytest.mark.parametrize(
        "text",
        [
            "echo '# not' x",
            'echo "# not" x',
            "echo ${v#x} y",
            "echo ${#v} y",
            "echo $# y",
            "echo a#b y",
            "echo $'#a' y",
            'x="$(echo " #y")"',
            "echo `echo #x` y",
            "echo $(( 16#ff )) y",
        ],
    )
    def test_a_hash_that_is_not_a_comment_is_kept(self, text: str) -> None:
        assert without_comments(text) == text

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("a # x | tail\nb", "a \nb"),
            ("#!/bin/sh\nx=1 # y\n", "\nx=1 \n"),
            ("x=$(a # c\n)", "x=$(a \n)"),
            ("f() { a; } # c", "f() { a; } "),
            ("case $x in a) b ;; # c\nesac", "case $x in a) b ;; \nesac"),
        ],
    )
    def test_a_comment_is_removed(self, text: str, expected: str) -> None:
        assert without_comments(text) == expected

    def test_a_heredoc_body_keeps_its_hash(self) -> None:
        text = "cat <<EOF\n# kept\nEOF\nb # gone\n"
        assert without_comments(text) == "cat <<EOF\n# kept\nEOF\nb \n"

    @pytest.mark.parametrize("text", ["echo 'open", 'echo "open', "a )", "echo ${x"])
    def test_doubtful_quoting_leaves_the_text_alone(self, text: str) -> None:
        assert shell_contexts(text) is None
        assert without_comments(text + " # c") == text + " # c"


def _tree(tmp_path: Path) -> Path:
    root = tmp_path.resolve() / "proj"
    (root / "scripts" / "install").mkdir(parents=True)
    (root / "scripts" / "lib").mkdir()
    return root


def _model(text: str, invoked: str, cwd: Path | None, *, sourced: bool = False) -> str:
    return model_script_paths(text, invoked, str(cwd) if cwd else None, sourced=sourced).text


class TestModelling:
    """The script-directory idiom, modelled exactly from the script's own path."""

    def test_the_script_directory_idiom_is_resolved(self, tmp_path: Path) -> None:
        root = _tree(tmp_path)
        text = f'D={_DIR_OF_SOURCE}\nsource "${{D}}/install/o.sh"\n'
        out = _model(text, "scripts/s.sh", root)
        assert f'source "{root}/scripts/install/o.sh"' in out

    def test_a_parent_step_and_each_use_spelling_are_resolved(self, tmp_path: Path) -> None:
        root = _tree(tmp_path)
        text = f"D={_DIR_OF_SOURCE}\n" 'R="$(cd "${D}/.." && pwd)"\n' 'a "$R/x"\nb ${R}/y\nc $R/z\n'
        out = _model(text, "scripts/s.sh", root)
        assert f'a "{root}/x"' in out and 'b "${R}/y"' not in out
        # Unquoted, a value is split and globbed by settings a sourced script may change.
        assert "b ${R}/y" in out and "c $R/z" in out

    def test_dollar_zero_is_modelled_only_for_a_run_script(self, tmp_path: Path) -> None:
        root = _tree(tmp_path)
        text = 'D="$(cd "$(dirname "$0")" && pwd)"\nsource "$D/o.sh"\n'
        assert f"{root}/scripts/o.sh" in _model(text, "scripts/s.sh", root)
        assert "$D/o.sh" in _model(text, "scripts/s.sh", root, sourced=True)

    def test_a_link_on_the_path_leaves_the_idiom_unresolved(self, tmp_path: Path) -> None:
        root = _tree(tmp_path)
        (root / "via").symlink_to(root / "scripts")
        text = f'D={_DIR_OF_SOURCE}\nsource "$D/o.sh"\n'
        assert '"$D/o.sh"' in _model(text, "via/s.sh", root)

    def test_a_missing_directory_leaves_the_idiom_unresolved(self, tmp_path: Path) -> None:
        root = _tree(tmp_path)
        text = f'D={_DIR_OF_SOURCE}\nsource "$D/o.sh"\n'
        assert '"$D/o.sh"' in _model(text, "nowhere/s.sh", root)

    @pytest.mark.parametrize(
        "text",
        [
            f'D={_DIR_OF_SOURCE}\nD=/elsewhere\nsource "$D/o.sh"\n',
            f'if x; then D={_DIR_OF_SOURCE}; fi\nsource "$D/o.sh"\n',
            f'x && D={_DIR_OF_SOURCE}\nsource "$D/o.sh"\n',
            f'D={_DIR_OF_SOURCE}\neval "$1"\nsource "$D/o.sh"\n',
            f'D={_DIR_OF_SOURCE}\nprintf -v "$n" x\nsource "$D/o.sh"\n',
            f'D={_DIR_OF_SOURCE}\nf() {{ unset D; }}\nsource "$D/o.sh"\n',
            f'source "$D/o.sh"\nD={_DIR_OF_SOURCE}\n',
            f'cd /tmp\nD={_DIR_OF_SOURCE}\nsource "$D/o.sh"\n',
            f"D={_DIR_OF_SOURCE}\necho '$D/o.sh'\n",
            f'while x; do source "$D/o.sh"; D=/e; done\nD={_DIR_OF_SOURCE}\n',
        ],
    )
    def test_anything_outside_the_exact_shapes_stays_unresolved(
        self, tmp_path: Path, text: str
    ) -> None:
        root = _tree(tmp_path)
        assert str(root) not in _model(text, "scripts/s.sh", root)

    def test_an_assignment_in_a_branch_reaches_uses_in_that_branch(self, tmp_path: Path) -> None:
        root = _tree(tmp_path)
        word = str(root / "scripts" / "install" / "m.sh")
        text = (
            'if [ -z "$X" ]; then\n  L="$(dirname "${BASH_SOURCE[0]}")"\n  source "$L/o.sh"\nfi\n'
        )
        out = _model(text, word, root, sourced=True)
        assert f'source "{root}/scripts/install/o.sh"' in out

    def test_an_unset_in_a_branch_that_leaves_does_not_disturb(self, tmp_path: Path) -> None:
        root = _tree(tmp_path)
        word = str(root / "scripts" / "install" / "r.sh")
        text = (
            '_D="${BASH_SOURCE[0]%/*}"\n'
            'case "$_D" in\n    /*) ;;\n    *) _D="$PWD/$_D" ;;\nesac\n'
            '_R="${_D%/*/*}"\n'
            '_L="${_R}/scripts/lib/v.sh"\n'
            'if [ ! -f "$_L" ]; then\n    unset _D _R _L\n    return 5 2>/dev/null || exit 5\nfi\n'
            'source "$_L"\n'
        )
        out = _model(text, word, root, sourced=True)
        assert f'source "{root}/scripts/lib/v.sh"' in out

    def test_a_child_that_reassigns_a_pinned_name_disturbs_it(self, tmp_path: Path) -> None:
        root = _tree(tmp_path)
        word = str(root / "scripts" / "c.sh")
        same = model_script_paths(
            'R="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"\n',
            word,
            None,
            sourced=True,
            settings_needed=True,
        )
        pinned = {"R": str(root)}
        assert disturbed_name(same, pinned) is None
        for text in ["R=/elsewhere\n", "f() { R=x; }\n", "eval x\n", "echo 'open\n"]:
            child = model_script_paths(text, word, None, sourced=True, settings_needed=True)
            assert disturbed_name(child, pinned) == "R", text
        clean = model_script_paths("echo hi\n", word, None, sourced=True, settings_needed=True)
        assert disturbed_name(clean, pinned) is None
