"""Past the link-scan cap a word reaching a link by name is RESOLVED, not denied (GitHub #394).

Past :data:`LINK_SCAN_DIRECTORY_CAP` link-holding directories a computed move
is judged by link NAME (:class:`LinkNames`). A word whose leading components
spell the tail of a link path was then denied outright, reported as a match of
the first protected glob, whatever the link led to: a harmless
``roles/common/playbooks -> ../../playbooks`` link made every
``./playbooks/...`` word after ``cd "$(dirname "$0")"`` a deny.

The word is now resolved from the directory each matched link hangs from and
denied only when a real path it reaches is protected. A word that cannot be
resolved that way (a ``..``) is still denied, with its own reason.

The caps are monkeypatched small so the fixture stays fast. Synthetic fixtures
only: the protected file is a dummy outside the project, its name assembled so
this file never spells one.
"""

from __future__ import annotations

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
from claude_code_hooks_daemon.utils import link_index, path_exclusion, protected_file_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

_PROTECTED = "id_" + "rsa"
_CAP = 8
_HOLDING = 20
_PLAY = "playbooks/dev/play.yml"
_COMPUTED_CD = 'cd "$(dirname "$0")"\n'


@dataclass(frozen=True)
class Project:
    root: Path
    outside: Path


@pytest.fixture()
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Project]:
    """Over the patched cap, with a harmless directory link named ``playbooks`` deep in it."""
    base = tmp_path.resolve()
    outside = base / "outside"
    outside.mkdir()
    (outside / _PROTECTED).write_bytes(b"DUMMY\n")
    root = base / "proj"
    (root / "playbooks" / "dev").mkdir(parents=True)
    (root / _PLAY).write_bytes(b"- hosts: localhost\n")
    (root / "r.md").write_bytes(b"hello\n")
    for number in range(_HOLDING):
        holder = root / "links" / f"d{number:02d}"
        holder.mkdir(parents=True)
        (holder / "readme-link").symlink_to(root / "r.md")
    (root / "roles" / "common").mkdir(parents=True)
    (root / "roles" / "common" / "playbooks").symlink_to(Path("../../playbooks"))
    monkeypatch.chdir("/")
    monkeypatch.setattr(sfm, "LINK_SCAN_DIRECTORY_CAP", _CAP)
    protected_file_index.reset_index_cache()
    link_index.reset_link_indexes()
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(root)),
        patch.object(sfm, "resolve_project_root", return_value=str(root)),
        patch.object(path_exclusion, "resolve_project_root", return_value=str(root)),
    ):
        index_project(root, SecretFileGuardHandler()._patterns())
        yield Project(root=root, outside=outside)
    link_index.reset_link_indexes()
    protected_file_index.reset_index_cache()


def _built(project: Project) -> None:
    link_index.prewarm(str(project.root))
    link_index.wait_for_link_index(60.0)
    scan = sfm.scan_project_links(str(project.root))
    assert scan.complete
    assert scan.value.named is not None, "the fixture must be judged by link name"


def _bash(project: Project, command: str) -> dict[str, Any]:
    return {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(project.root),
    }


def _write(project: Project, name: str, content: str) -> dict[str, Any]:
    return {
        "tool_name": "Write",
        "tool_input": {"file_path": str(project.root / name), "content": content},
        "cwd": str(project.root),
    }


def _decision(hook_input: dict[str, Any]) -> Decision:
    handler = SecretFileGuardHandler()
    if not handler.matches(hook_input):
        return Decision.ALLOW
    return handler.handle(hook_input).decision


HARMLESS_BASH = [
    f'cd "$D" && cat {_PLAY}',
    f'cd "$D" && cat ./{_PLAY}',
    'cd "$D" && ls playbooks',
    'cd "$D" && cat playbooks/dev/p*.yml',
    f'cd "$D" && cat playbooks/dev/missing.yml && cat {_PLAY}',
]


class TestAHarmlessLinkNamedLikeTheWord:
    """The false positive of #394: resolved through the link, the word reaches nothing protected."""

    @pytest.mark.parametrize("command", HARMLESS_BASH)
    def test_a_bash_read_is_allowed(self, project: Project, command: str) -> None:
        _built(project)
        assert _decision(_bash(project, command)) is Decision.ALLOW

    def test_a_script_with_a_computed_cd_is_allowed(self, project: Project) -> None:
        _built(project)
        content = f'#!/usr/bin/env bash\n{_COMPUTED_CD}readonly PLAY="./{_PLAY}"\n'
        assert _decision(_write(project, "run.bash", content)) is Decision.ALLOW


#: The reporter's minimal reproduction, generic names: each line alone was allowed.
_SCRIPT_DIR_LINE = 'script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"\n'
_PLAY_LINE = f'readonly CREATE_PLAY="./{_PLAY}"\n'
_REPRO = "#!/usr/bin/env bash\n" + _SCRIPT_DIR_LINE + _PLAY_LINE


class TestTheReportersMinimalReproduction:
    """GitHub #394 follow-up: the two lines together were denied, on the script and Bash routes."""

    @pytest.mark.parametrize(
        "content",
        [
            "#!/usr/bin/env bash\n" + _SCRIPT_DIR_LINE,
            "#!/usr/bin/env bash\n" + _PLAY_LINE,
            _REPRO,
        ],
        ids=["cd line alone", "play line alone", "both lines"],
    )
    def test_the_script_is_allowed(self, project: Project, content: str) -> None:
        _built(project)
        assert _decision(_write(project, "create.bash", content)) is Decision.ALLOW

    def test_a_bash_command_quoting_the_script_is_allowed(self, project: Project) -> None:
        """R-SECRET-BASH-MENTION: an echo carrying the text as an argument was denied."""
        _built(project)
        quoted = (_SCRIPT_DIR_LINE + _PLAY_LINE).replace("'", "")
        assert _decision(_bash(project, f"echo '{quoted}'")) is Decision.ALLOW

    def test_the_bash_command_runs_the_lines_and_is_allowed(self, project: Project) -> None:
        _built(project)
        command = _SCRIPT_DIR_LINE + f'cat "./{_PLAY}"'
        assert _decision(_bash(project, command)) is Decision.ALLOW

    def test_the_bash_command_reaching_a_protected_file_denies(self, project: Project) -> None:
        (project.root / "playbooks" / "dev" / "leak.yml").symlink_to(project.outside / _PROTECTED)
        _built(project)
        command = _SCRIPT_DIR_LINE + 'cat "./playbooks/dev/leak.yml"'
        assert _decision(_bash(project, command)) is Decision.DENY


class TestALinkThatReachesAProtectedFile:
    """Security: resolving instead of denying must never let a real protected path through."""

    def test_a_file_link_named_like_the_word_denies(self, project: Project) -> None:
        (project.root / "roles" / "common" / "creds").symlink_to(project.outside / _PROTECTED)
        _built(project)
        assert _decision(_bash(project, 'cd "$D" && cat creds')) is Decision.DENY

    def test_a_link_behind_the_named_link_denies(self, project: Project) -> None:
        """The named link is harmless; a second link behind it reaches the protected dummy."""
        (project.root / "playbooks" / "dev" / "leak.yml").symlink_to(project.outside / _PROTECTED)
        _built(project)
        assert _decision(_bash(project, 'cd "$D" && cat playbooks/dev/leak.yml')) is Decision.DENY

    def test_a_script_reading_through_the_links_denies(self, project: Project) -> None:
        (project.root / "playbooks" / "dev" / "leak.yml").symlink_to(project.outside / _PROTECTED)
        _built(project)
        content = f'#!/usr/bin/env bash\n{_COMPUTED_CD}cat "./playbooks/dev/leak.yml"\n'
        assert _decision(_write(project, "run.bash", content)) is Decision.DENY

    def test_a_named_directory_link_out_denies(self, project: Project) -> None:
        (project.root / "roles" / "common" / "vault").symlink_to(project.outside)
        _built(project)
        assert _decision(_bash(project, 'cd "$D" && cat vault/' + _PROTECTED)) is Decision.DENY

    def test_a_glob_through_the_links_denies(self, project: Project) -> None:
        (project.root / "playbooks" / "dev" / "leak.yml").symlink_to(project.outside / _PROTECTED)
        _built(project)
        assert _decision(_bash(project, 'cd "$D" && cat playbooks/dev/l*')) is Decision.DENY

    @pytest.mark.parametrize(
        "word",
        [
            "{creds,nothing}",
            "cre{ds,x}",
            "@(creds)",
            "+(cred)s",
            "c\\reds",
            "[c]reds",
            "cred?",
            "c*",
            "playbooks/{dev,x}/leak.yml",
            "playbooks/@(dev)/leak.yml",
            "{playbooks,x}/dev/leak.yml",
        ],
    )
    def test_a_brace_extglob_or_glob_spelling_denies(self, project: Project, word: str) -> None:
        """A component LinkNames reads as any name still resolves to the protected dummy."""
        (project.root / "roles" / "common" / "creds").symlink_to(project.outside / _PROTECTED)
        (project.root / "playbooks" / "dev" / "leak.yml").symlink_to(project.outside / _PROTECTED)
        _built(project)
        command = f'shopt -s extglob\ncd "$D" && cat {word}'
        assert _decision(_bash(project, command)) is Decision.DENY

    @pytest.mark.parametrize(
        "command",
        [
            'cd "$D" && cat ${X:-creds}',
            'cd "$D" && cat "${X:-creds}"',
            'cd "$D" && cat ${X-creds}',
            'cd "$D" && cat ${X:=creds}',
            'cd "$D" && cat ${X:+creds}',
            'cd "$D" && cat ${X:-common/creds}',
            'cd "$D" && cat ./${X:-creds}',
            'K="${X:-creds}"; cd "$D" && cat "$K"',
        ],
    )
    def test_a_parameter_expansion_word_denies(self, project: Project, command: str) -> None:
        """A ``${...}`` default is never substituted, so the word cannot be resolved: deny."""
        (project.root / "roles" / "common" / "creds").symlink_to(project.outside / _PROTECTED)
        _built(project)
        assert _decision(_bash(project, command)) is Decision.DENY

    def test_a_default_that_is_part_of_a_word_warns(self, project: Project) -> None:
        (project.root / "roles" / "common" / "creds").symlink_to(project.outside / _PROTECTED)
        _built(project)
        warning_for(SecretFileGuardHandler(), _bash(project, 'cd "$D" && cat ${X:-cr}eds'))

    def test_a_word_that_matches_a_link_only_deeper_denies(self, project: Project) -> None:
        """``common/creds`` reaches the link from ``roles``, not from ``roles/common``."""
        (project.root / "roles" / "common" / "creds").symlink_to(project.outside / _PROTECTED)
        _built(project)
        assert _decision(_bash(project, 'cd "$D" && cat common/creds')) is Decision.DENY


_CD_DIR = 'script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"\n'


class TestABracedVariableBeforeAPath:
    """Review of #394: ``${s}/rest`` after a computed cd is ``rest`` read from that directory."""

    @pytest.mark.parametrize(
        "command",
        [
            's="$(cd "$D" && pwd)"; cat "${s}/zork"',
            _CD_DIR + 'cat "${script_dir}/zork"',
            'cd "$D" && cat "${PWD}/zork"',
            'cd "$D" && cat ${PWD}/zork',
            'cd "$D" && cat "${PWD}/./zork"',
        ],
    )
    def test_a_link_to_a_protected_file_denies(self, project: Project, command: str) -> None:
        (project.root / "roles" / "common" / "zork").symlink_to(project.outside / _PROTECTED)
        _built(project)
        assert _decision(_bash(project, command)) is Decision.DENY

    @pytest.mark.parametrize(
        "command",
        [
            _CD_DIR + f'cat "${{script_dir}}/{_PLAY}"',
            'cd "$D" && cat "${LOG_DIR}/x.log"',
            _CD_DIR + 'cat "${script_dir}/zork"',
        ],
    )
    def test_a_harmless_word_is_allowed(self, project: Project, command: str) -> None:
        (project.root / "roles" / "common" / "zork").symlink_to(project.root / "r.md")
        _built(project)
        assert _decision(_bash(project, command)) is Decision.ALLOW

    @pytest.mark.parametrize("prefix", ['cd "$D" && cat ', 's="$(cd "$D" && pwd)"; cat '])
    @pytest.mark.parametrize("lead", ["$A", "$s", "$PWD"])
    def test_an_unbraced_variable_lead_before_a_plain_rest_denies(
        self, project: Project, prefix: str, lead: str
    ) -> None:
        (project.root / "roles" / "common" / "zork").symlink_to(project.outside / _PROTECTED)
        _built(project)
        assert _decision(_bash(project, f"{prefix}{lead}/zork")) is Decision.DENY

    @pytest.mark.parametrize("lead", ["${A}", "${s}", "${PWD}"])
    @pytest.mark.parametrize(
        "rest",
        [
            "zo{r..r}k",
            "{z..z}ork",
            "\\zork",
            "zor\\k",
            "z${B}ork",
            "${B}zork",
            "z$(echo o)rk",
            "zo$'r'k",
            "${B}/\\zork",
        ],
    )
    @pytest.mark.parametrize("prefix", ['cd "$D" && cat ', 's="$(cd "$D" && pwd)"; cat '])
    def test_a_decoded_word_after_a_variable_lead_warns(
        self, project: Project, prefix: str, lead: str, rest: str
    ) -> None:
        (project.root / "roles" / "common" / "zork").symlink_to(project.outside / _PROTECTED)
        _built(project)
        warning_for(SecretFileGuardHandler(), _bash(project, f"{prefix}{lead}/{rest}"))

    @pytest.mark.parametrize("lead", ["${A}", "${s}", "${PWD}"])
    @pytest.mark.parametrize("prefix", ['cd "$D" && cat ', 's="$(cd "$D" && pwd)"; cat '])
    def test_a_plain_word_after_a_variable_lead_denies(
        self, project: Project, prefix: str, lead: str
    ) -> None:
        (project.root / "roles" / "common" / "zork").symlink_to(project.outside / _PROTECTED)
        _built(project)
        assert _decision(_bash(project, f"{prefix}{lead}/zork")) is Decision.DENY

    def test_a_variable_that_is_the_whole_lead_denies(self, project: Project) -> None:
        (project.root / "roles" / "common" / "zork").symlink_to(project.outside / _PROTECTED)
        _built(project)
        assert _decision(_bash(project, 'cd "$D" && cat $Ax/zork')) is Decision.DENY

    @pytest.mark.parametrize(
        "word", ["${A}x/zork", "${A}ommon/zork", '"${PWD}"/zork', '"${A}/${B}/zork"']
    )
    def test_a_variable_glued_to_text_warns(self, project: Project, word: str) -> None:
        (project.root / "roles" / "common" / "zork").symlink_to(project.outside / _PROTECTED)
        _built(project)
        warning_for(SecretFileGuardHandler(), _bash(project, f'cd "$D" && cat {word}'))

    @pytest.mark.parametrize(
        "word",
        [
            # B1: empty quotes glued to the lead
            "${A}''/\\zork",
            '${A}""/\\zork',
            "${A}''/zo{r..r}k",
            "${A}''/${B}zork",
            # B2: the unbraced special parameter
            "$*/\\zork",
            "$*/zo{r..r}k",
            # B3: two references next to each other
            "${A}${B}/\\zork",
            "${A}${B}/zo{r..r}k",
            "${A}${B}/z${C}ork",
            # B4: a nested substitution in the rest
            "${A}/z$(echo $(echo o))rk",
        ],
    )
    @pytest.mark.parametrize("prefix", ['cd "$D" && cat ', 's="$(cd "$D" && pwd)"; cat '])
    def test_a_word_outside_the_allow_list_takes_the_original_path_and_warns(
        self, project: Project, prefix: str, word: str
    ) -> None:
        """Only ``${NAME}/plain/rest`` is judged by its rest; every other spelling is a doubt."""
        (project.root / "roles" / "common" / "zork").symlink_to(project.outside / _PROTECTED)
        _built(project)
        warning_for(SecretFileGuardHandler(), _bash(project, f"{prefix}{word}"))

    def test_an_unbraced_variable_lead_with_a_harmless_word_is_allowed(
        self, project: Project
    ) -> None:
        (project.root / "roles" / "common" / "zork").symlink_to(project.root / "r.md")
        _built(project)
        assert _decision(_bash(project, 'cd "$D" && cat $LOG_DIR/x.log')) is Decision.ALLOW

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ('cat "${A}/x.log" ok', "cat x.log ok"),
            ("cat $A/a/b.c-d", "cat a/b.c-d"),
            ('cat "${A}"/x.log', 'cat "${A}"/x.log'),
            ("cat $A/${B}/x", "cat $A/${B}/x"),
            ("cat ${A}/z$(echo o)rk", "cat ${A}/z$(echo o)rk"),
            ("cat ${A}/${B}z", "cat ${A}/${B}z"),
            ("cat ${A}''/zork", "cat ${A}''/zork"),
            ("cat ${A}${B}/zork", "cat ${A}${B}/zork"),
            ("cat $*/zork", "cat $*/zork"),
            ("cat ${A}/../zork", "cat ${A}/../zork"),
            ("cat ${A}//zork", "cat ${A}//zork"),
            ("cat ${A}/zo*", "cat ${A}/zo*"),
            ("cat ${A}/zo\\rk", "cat ${A}/zo\\rk"),
            ("cat ${A}x/zork", "cat ${A}x/zork"),
            ("cat a${A}/zork", "cat a${A}/zork"),
            ('x="$(f "${A}")" y', 'x="$(f "${A}")" y'),
        ],
    )
    def test_the_lead_is_removed_from_the_text_before_decoding(
        self, text: str, expected: str
    ) -> None:
        assert sfm._without_parameter_lead_text(text) == expected

    def test_a_braced_variable_mid_path_warns(self, project: Project) -> None:
        (project.root / "roles" / "common" / "zork").symlink_to(project.outside / _PROTECTED)
        _built(project)
        hook_input = _bash(project, 'cd "$D" && cat "x/${A}/zork"')
        warning_for(SecretFileGuardHandler(), hook_input)


class TestAWordThatCannotBeResolved:
    """A ``..`` is not followed by name: a doubt, warned on with its own reason."""

    def test_a_parent_step_warns_and_names_the_word(self, project: Project) -> None:
        _built(project)
        said = warning_for(
            SecretFileGuardHandler(), _bash(project, f'cd "$D" && cat playbooks/../{_PLAY}')
        )
        assert "Matched protected-path class" not in said
        assert "moves into more than" not in said
        assert f"`playbooks/../{_PLAY}`" in said

    def test_a_real_match_past_the_cap_names_its_class(self, project: Project) -> None:
        """A deny resolved through a link is a real match: its class is named, not the cap."""
        (project.root / "roles" / "common" / "creds").symlink_to(project.outside / _PROTECTED)
        _built(project)
        result = SecretFileGuardHandler().handle(_bash(project, 'cd "$D" && cat creds'))
        assert result.decision is Decision.DENY
        reason = result.reason or ""
        assert "Matched protected-path class" in reason
        assert "moves into more than" not in reason
        assert "could not be resolved through a link" not in reason

    def test_a_real_match_after_an_unresolvable_word_names_its_class(
        self, project: Project
    ) -> None:
        """The first unresolvable word does not hide a later real match's class."""
        (project.root / "roles" / "common" / "creds").symlink_to(project.outside / _PROTECTED)
        _built(project)
        command = f'cd "$D" && cat playbooks/../{_PLAY} && cat creds'
        result = SecretFileGuardHandler().handle(_bash(project, command))
        assert result.decision is Decision.DENY
        reason = result.reason or ""
        assert "Matched protected-path class" in reason
        assert "could not be resolved through a link" not in reason

    def test_an_unfinished_glob_spelling_walk_is_unresolved_not_a_pattern(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No deny names a pattern that did not match: an unfinished walk raises."""
        monkeypatch.setattr(sfm, "_every_glob_match", lambda *args, **kwargs: None)
        with pytest.raises(sfm.LinkUnresolvedError) as raised:
            sfm._glob_spelling_mention("/nowhere", ["c*"], ("**/x",), None, "c*")
        assert raised.value.token == "c*"


class TestResolvableByName:
    """Which words past the cap are expanded as written, and which fail closed."""

    @pytest.mark.parametrize(
        "word",
        [
            "creds",
            "{creds,nothing}",
            "cre{d,}s",
            "f{1..3}",
            "f{a..c..2}",
            "{a,{b,c}}",
        ],
    )
    def test_expanded_as_written(self, word: str) -> None:
        assert sfm._resolvable_by_name(word)

    @pytest.mark.parametrize(
        "word",
        [
            "${X:-creds}",
            "{X:-creds}",
            "{BASH_SOURCE[0]}",
            "*/\\zork",
            "{X}creds",
            "{#X}",
            "{*}",
            "{X}/creds",
            "{X-creds}",
            "{X:=creds}",
            "{X:+creds}",
            "{X:-cr}eds",
            "{X//a/b}creds",
            "{X",
            "X}",
            "$X",
        ],
    )
    def test_not_resolvable(self, word: str) -> None:
        assert not sfm._resolvable_by_name(word)


class TestLinkNamesBases:
    """The directory each matched link hangs from is where the word is resolved from."""

    @pytest.fixture()
    def names(self) -> sfm.LinkNames:
        return sfm.LinkNames(("/p/a/.bin/tool", "/p/b/zz/late", "/p/r/c/playbooks"))

    @pytest.mark.parametrize(
        ("word", "bases"),
        [
            ("late", ["/p/b/zz"]),
            ("zz/late", ["/p/b"]),
            ("zz/late/more", ["/p/b"]),
            ("b/zz/late", ["/p"]),
            ("playbooks/dev/x.yml", ["/p/r/c"]),
            ("l*", ["/p/b/zz"]),
            ("r.md", []),
            ("a/late", []),
        ],
    )
    def test_the_bases(self, names: sfm.LinkNames, word: str, bases: list[str]) -> None:
        components = [part for part in word.split("/") if part not in ("", ".")]
        assert names.bases(components) == bases
