"""Text that is not a path is not judged as one (GitHub #200).

(a) the value of a git search option is a search string; (b) the value of a
grep/rg filename filter is a basename filter scoped to the searched path; (c) a
colon split never yields a wildcard-only part. Genuinely named protected paths
still deny.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.indexed_project import index_project

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import protected_file_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

# Assembled so this file never spells a protected name itself.
_SUFFIX = "sec" + "ret"
_PROTECTED = f"demo.{_SUFFIX}"
_SEARCH_STRING = "org.freedesktop." + _SUFFIX + "s"
_ABSENT = f"absent.{_SUFFIX}"


def _reindex(root: Path) -> None:
    index_project(root, SecretFileGuardHandler()._patterns())


@pytest.fixture()
def project(tmp_path: Path) -> Iterator[Path]:
    """A project whose root holds a protected file; ``sub`` holds none."""
    root = tmp_path / "project"
    root.mkdir()
    (root / _PROTECTED).write_bytes(b"not-a-real-secret\n")
    (root / "sub").mkdir()
    (root / "sub" / "plain.txt").write_bytes(b"hello\n")
    (root / "deep").mkdir()
    (root / "deep" / f"key.{_SUFFIX}").write_bytes(b"not-a-real-secret\n")
    protected_file_index.reset_index_cache()
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(root)),
        patch.object(sfm, "resolve_project_root", return_value=str(root)),
    ):
        _reindex(root)
        yield root
    protected_file_index.reset_index_cache()


def _verdict(root: Path, command: str) -> Decision:
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(root),
    }
    handler = SecretFileGuardHandler()
    if not handler.matches(hook_input):
        return Decision.ALLOW
    return handler.handle(hook_input).decision


class TestGitSearchStringIsNotAFile:
    """(a) -S/-G/--grep/--author/--committer values are search strings."""

    @pytest.mark.parametrize(
        "command",
        [
            f"git log --oneline -1 -S {_SEARCH_STRING} | cat",
            f"git log -S{_SEARCH_STRING}",
            f"git log -G {_SEARCH_STRING}",
            f"git log -G{_SEARCH_STRING}",
            f"git log --grep {_SEARCH_STRING}",
            f"git log --grep={_SEARCH_STRING}",
            f"git log --author={_SEARCH_STRING}",
            f"git log --author {_SEARCH_STRING}",
            f"git log --committer={_SEARCH_STRING}",
            f"git log --grep-reflog={_SEARCH_STRING}",
            f"git rev-list --all --grep={_SEARCH_STRING}",
            f"git whatchanged -S {_SEARCH_STRING}",
            f"git show --grep={_SEARCH_STRING} HEAD",
        ],
    )
    def test_search_string_allowed(self, project: Path, command: str) -> None:
        assert _verdict(project, command) is Decision.ALLOW

    @pytest.mark.parametrize(
        "command",
        [
            f"git log -- {_PROTECTED}",
            f"git show HEAD:{_PROTECTED}",
            f"git diff {_PROTECTED}",
            f"git log -S foo -- {_PROTECTED}",
            f"git log --grep=foo {_PROTECTED}",
            f"git log -S {_PROTECTED}x -- {_PROTECTED}",
        ],
    )
    def test_named_pathspec_still_denied(self, project: Path, command: str) -> None:
        assert _verdict(project, command) is Decision.DENY


class TestGitSearchExemptionIsScopedToSubcommand:
    """Plan 00618 B-3/B-4: -S/-G/--grep take a VALUE only on some git subcommands.

    On ``git grep``, ``-G`` is valueless (the next word is a file git reads); on
    ``git blame``, ``-S`` names a revs-file git reads. The same word after the
    same letters is a search string on ``git log`` and a file elsewhere.

    ``{p}`` is a name matched only by a protected GLOB and absent from the tree
    (the shape the review reproduced); the indexed protected file is denied by
    another route and is kept as a regression case.
    """

    @pytest.mark.parametrize(
        "template",
        [
            "git log -S {p}",
            "git log -G{p}",
            "git show -S {p} HEAD",
            "git diff -G {p}",
            "git log --grep {p}",
            "git log --grep={p}",
            "git -C sub log -S {p}",
            "git --no-pager log -p -S {p}",
            "git log --oneline -1 -S {p}",
            "git log -n5 -S {p}",
        ],
    )
    def test_same_letters_as_search_value_still_allowed(self, project: Path, template: str) -> None:
        assert _verdict(project, template.format(p=_ABSENT)) is Decision.ALLOW

    @pytest.mark.parametrize("name", [_ABSENT, _PROTECTED, f"sub/{_ABSENT}"])
    @pytest.mark.parametrize(
        "template",
        [
            # git grep: -G is --basic-regexp, valueless.
            "git grep --no-index -e . -G {p}",
            "git grep -G {p}",
            "git grep -G{p}",
            # git blame: -S <revs-file> is read.
            "git blame -S {p} f",
            "git blame -S{p} f",
            "git --no-pager blame -S {p} f",
            # A global option's value is not the subcommand.
            "git -C log blame -S {p} f",
            "git --work-tree log blame -S {p} f",
            "git --attr-source log blame -S {p} f",
            "git --unknown-global log -S {p}",
            # Other subcommands where -S/--grep is no search value.
            "git commit -S {p}",
            "git unknownsub -S {p}",
            "git shortlog --committer {p}",
            # After end-of-options the option and the word are both pathspecs.
            "git log -p -- -S {p}",
            "git log --end-of-options -S {p}",
            "git diff --no-index -- -S {p}",
            # The option is itself consumed as an earlier option's value.
            "git log -p --until -S {p}",
            "git show --until -S {p}",
            "git log -p -S -S {p}",
            "git log -p --grep -S {p}",
            # A wrapper argument spelled git is not the git command word.
            "sudo -u git git blame -S {p} f",
        ],
    )
    def test_option_that_is_no_search_value_denied(
        self, project: Path, template: str, name: str
    ) -> None:
        assert _verdict(project, template.format(p=name)) is Decision.DENY


class TestGrepPatternOptionSearchesEveryOperand:
    """Plan 00618 B-5: a pattern given by option leaves no pattern operand to skip."""

    @pytest.fixture()
    def dash_dir(self, project: Path) -> Path:
        """A protected file inside a directory whose name starts with a dash."""
        held = project / "-held"
        held.mkdir()
        (held / f"k.{_SUFFIX}").write_bytes(b"not-a-real-secret\n")
        _reindex(project)
        return held

    @pytest.mark.parametrize(
        "command",
        [
            "grep -r --regexp=zz deep sub --include=*",
            "grep -r -ezz deep sub --include=*",
            "grep -r -vezz deep sub --include=*",
            "grep -rezz deep sub --include=*",
            "rg --regexp=zz deep sub --glob=*",
            "rg -ezz deep sub -g '*'",
            "grep -r -fpats deep sub --include=*",
            "grep -r --file=pats deep sub --include=*",
            "rg --files deep sub -g '*'",
        ],
    )
    def test_first_searched_directory_is_checked(self, project: Path, command: str) -> None:
        assert _verdict(project, command) is Decision.DENY

    def test_operand_after_end_of_options_is_checked(self, project: Path, dash_dir: Path) -> None:
        assert _verdict(project, "grep -r zz sub -- -held --include=*") is Decision.DENY

    @pytest.mark.parametrize(
        "words",
        [
            ["grep", "-r", "--regexp=zz", "deep", "sub", "--include=*"],
            ["grep", "-r", "-ezz", "deep", "sub", "--include=*"],
            ["rg", "--regexp=zz", "deep", "sub", "--glob=*"],
            # GNU grep accepts any unambiguous abbreviation of a long option.
            ["grep", "-r", "--reg=zz", "deep", "sub", "--include=*"],
            ["grep", "-r", "--rege=zz", "deep", "sub", "--include=*"],
            ["grep", "-r", "--regex=zz", "deep", "sub", "--include=*"],
            ["grep", "-r", "--fil=pats", "deep", "sub", "--include=*"],
        ],
    )
    def test_function_never_judges_attached_pattern_clean(
        self, project: Path, words: list[str]
    ) -> None:
        index = index_project(project, SecretFileGuardHandler()._patterns())
        assert not sfm._searched_paths_hold_no_protected_file(words, index, (str(project),))


class TestGrepFilterValueIsScopedToSearchedPath:
    """(b) --include/--exclude/-g values are basename filters under the searched path."""

    @pytest.mark.parametrize(
        "command",
        [
            "grep -rl zz sub --include=* | wc -l",
            "grep -rl zz sub --include '*' | wc -l",
            "grep -rl zz sub --exclude=* | wc -l",
            "grep -rl zz sub --exclude-dir=* | wc -l",
            "rg -l zz sub -g '*'",
            "rg -l zz sub --glob '*'",
            "rg -l zz sub --glob=*",
            "rg -l zz sub --iglob '*'",
            # GitHub #214: a quoted separator belongs to the pattern, and with the
            # pattern given by option every operand is a searched path.
            "grep -rn 'a|b' --include=* sub",
            'grep -rn -i "a|b;c&d" --include=* sub',
            "grep -rn -e zz --include=* sub",
            "grep -rn -e a -e 'b|c' --include=* sub | wc -l",
            "grep -rn --regexp=zz --include=* sub",
        ],
    )
    def test_filter_over_clean_directory_allowed(self, project: Path, command: str) -> None:
        assert _verdict(project, command) is Decision.ALLOW

    @pytest.mark.parametrize(
        "command",
        [
            f"grep -r x . --include=*.{_SUFFIX}",
            "grep -r x . --include=*",
            "grep -r x deep --include=*",
            "rg x --glob=*",
            "grep -r x sub deep --include=*",
            "grep -r 'a|b' sub deep --include=*",
            "grep -r 'a|b' --include=* . | wc -l",
            "grep -r -e a -e b deep --include=* sub",
            "grep -r -e 'a|b' --include=*",
            # A redirect's sign ends no command: the operand behind it is searched too.
            "grep -r -e x --include=* sub >|out deep",
            "grep -r x --include=* sub >|out deep",
            "grep -r x --include=* sub 2>&1 deep",
            "grep -r x --include=* sub &>out deep",
            "grep -r x --include=* sub <&0 deep",
            "grep -r 'a|b' --include=* sub; grep -r x --include=* deep",
            "grep -r x * --include=*",
            f"grep -r x deep --include=*.{_SUFFIX}",
            "rg x . -g '*'",
            f"rg x . --glob '*.{_SUFFIX}'",
            f"grep -r x {_PROTECTED}",
        ],
    )
    def test_filter_that_can_match_protected_file_still_denied(
        self, project: Path, command: str
    ) -> None:
        assert _verdict(project, command) is Decision.DENY


class TestGrepFilterRelaxationNeedsRootsInsideProject:
    """The index only vouches for the project: roots outside it, or reached by a link, deny."""

    @pytest.fixture()
    def outside(self, project: Path) -> Path:
        """A directory beside the project holding a protected file, plus link fixtures."""
        out = project.parent / "outside"
        out.mkdir()
        (out / f"o.{_SUFFIX}").write_bytes(b"not-a-real-secret\n")
        (project / "outlnk").symlink_to(out)
        (project / "clean").mkdir()
        (project / "clean" / "lnk").symlink_to(project / "deep")
        return out

    def test_absolute_root_outside_project_denied(self, project: Path, outside: Path) -> None:
        command = f"grep -r . --include=* {outside}"
        assert _verdict(project, command) is Decision.DENY

    def test_absolute_root_outside_project_with_secret_glob_denied(
        self, project: Path, outside: Path
    ) -> None:
        command = f"grep -r . --include=*.{_SUFFIX}* {outside}"
        assert _verdict(project, command) is Decision.DENY

    @pytest.mark.parametrize("root", ["/etc", "/root/.ssh"])
    def test_system_roots_denied(self, project: Path, root: str) -> None:
        assert _verdict(project, f"grep -r . --include=* {root}") is Decision.DENY
        assert _verdict(project, f"grep -r . --include=*.{_SUFFIX}* {root}") is Decision.DENY

    def test_symlink_root_resolving_outside_denied(self, project: Path, outside: Path) -> None:
        assert _verdict(project, "grep -r . --include=* outlnk") is Decision.DENY

    @pytest.mark.parametrize(
        "command",
        [
            "grep -R x --include=* clean",
            "grep --dereference-recursive x --include=* clean",
            "rg -L x clean --glob=*",
            "rg --follow x clean --glob=*",
        ],
    )
    def test_symlink_following_flags_denied(
        self, project: Path, outside: Path, command: str
    ) -> None:
        assert _verdict(project, command) is Decision.DENY

    @pytest.mark.parametrize(
        "command",
        [
            "rg --follow x clean -g '*'",
            "rg -L x clean -g '*'",
            "rg --follow x clean --glob '*'",
            "rg --follow x clean --iglob '*'",
            'rg -L x clean -g "*"',
            "grep -R x clean --include '*'",
            "rg x outlnk -g '*'",
            "rg x /etc -g '*'",
        ],
    )
    def test_separate_value_filter_judged_like_attached(
        self, project: Path, outside: Path, command: str
    ) -> None:
        assert _verdict(project, command) is Decision.DENY

    @pytest.mark.parametrize(
        "command",
        [
            "rg x sub -g '*'",
            "rg x sub --glob '*'",
            "grep -rl zz sub --include '*'",
            'rg x sub -g "*"',
            "grep -r x --include='*' sub",
        ],
    )
    def test_separate_value_filter_over_clean_root_allowed(
        self, project: Path, command: str
    ) -> None:
        assert _verdict(project, command) is Decision.ALLOW

    @pytest.mark.parametrize(
        "command",
        [
            "grep -r x --exclude-dir * sub",
            "grep -r x --exclude * sub",
            "grep -r x --include * sub",
            "rg x -g * sub",
            "rg x --glob * sub",
            "rg x --iglob * sub",
            "grep -r x --exclude-dir d* sub",
            "rg x -g [d]* sub",
            f"rg x -g *.{_SUFFIX} sub",
        ],
    )
    def test_unquoted_separate_value_is_expanded_by_bash_so_denied(
        self, project: Path, command: str
    ) -> None:
        assert _verdict(project, command) is Decision.DENY

    @pytest.mark.parametrize(
        "command",
        [
            "rg x -g ''* sub",
            'rg x -g ""* sub',
            f"rg x -g ''*.{_SUFFIX} sub",
            "grep -r x --include ''* sub",
            'grep -r x --exclude-dir ""* sub',
            "rg x --glob ''[d]* sub",
            "rg x -g '*'* sub",
            "rg x -g *'*' sub",
            'rg x -g "$X"* sub',
        ],
    )
    def test_quoted_part_beside_unquoted_glob_is_expanded_so_denied(
        self, project: Path, command: str
    ) -> None:
        """Only a word that is wholly one quoted literal reaches the tool unexpanded."""
        assert _verdict(project, command) is Decision.DENY

    @pytest.mark.parametrize("word", ["'*'", '"*"', "'*.txt'", '"[d]*"', "''"])
    def test_one_quoted_literal(self, word: str) -> None:
        assert sfm._is_one_quoted_literal(word) is True

    @pytest.mark.parametrize(
        "word", ["*", "'", "''*", "'*'*", "*'*'", "'a''b'", '"$X"', '"`x`"', '"a\\b"', "'*\""]
    )
    def test_not_one_quoted_literal(self, word: str) -> None:
        assert sfm._is_one_quoted_literal(word) is False

    @pytest.mark.parametrize(
        "command",
        [
            "grep -r x --include=* .",
            "rg x -g '*' .",
            "rg x -g '*'",
            "grep -r x --include '*' .",
            'rg x --glob "*"',
        ],
    )
    def test_cwd_symlink_resolving_outside_project_denied(
        self, project: Path, outside: Path, command: str
    ) -> None:
        link = project / "sub" / "cwdlnk"
        link.symlink_to(outside)
        hook_input: dict[str, Any] = {
            "tool_name": "Bash",
            "tool_input": {"command": command},
            "cwd": str(link),
        }
        handler = SecretFileGuardHandler()
        assert handler.matches(hook_input)
        assert handler.handle(hook_input).decision is Decision.DENY

    def test_clean_root_inside_project_still_allowed(self, project: Path) -> None:
        (project / "untracked" / "scratch" / "sub").mkdir(parents=True)
        command = "grep -rl zz untracked/scratch/sub --include=*"
        assert _verdict(project, command) is Decision.ALLOW

    def test_clean_absolute_root_inside_project_still_allowed(self, project: Path) -> None:
        assert _verdict(project, f"grep -rl zz {project / 'sub'} --include=*") is Decision.ALLOW


class TestAMultipliedGroupInAProgramIsNoPattern:
    """``100*(d[1])`` in a quoted program is a product, not bash's ``*( )`` (GitHub #842)."""

    @pytest.mark.parametrize(
        "command",
        [
            'python3 -c "print(100*(d[1]))"',
            "python3 -c 'print(100*(d[1]))'",
            r'python3 -c "print(100*(d[\"a\"].get(\"b\",0)))"',
            "python3 -c 'print(100*(x))'",
            "python3 -c 'print(100/(d[1]))'",
            "n=$(python3 -c 'print(100*(d[1]))')",
            "python3 -c \"print('done?', 100*(d[1]))\"",
        ],
    )
    def test_a_python_program_is_allowed(self, project: Path, command: str) -> None:
        assert _verdict(project, command) is Decision.ALLOW

    @pytest.mark.parametrize(
        "template",
        [
            "cat *(k[e]y|demo).{s}",
            "cat ?(demo|[x]).{s}",
            "bash -O extglob -c 'cat *(k[e]y|demo).{s}'",
            "python3 -c 'print(100*(d[1]))'; cat *(demo|[x]).{s}",
            "python3 -c 'print(100*(d[1]))' *(demo|[x]).{s}",
            "python3 -c 'print(100*(d[1])); print(open(\"demo.{s}\").read())'",
            'python3 -c "print(100*(d[1])); print(open(\\"demo.{s}\\").read())"',
            'python3 -c "print(open(\\"demo.{s}\\").read())"',
            "python3 -c 'import glob; print(100*(d[1])); print(glob.glob(\"*.{s}\"))'",
            'python3 -c "import glob; print(100*(d[1])); print(glob.glob(\\"*.{s}\\"))"',
            "python3 -c 'import glob; print(100*(d[1])); print(glob.glob(\"dem*\"))'",
            'python3 -c "import glob; print(100*(d[1])); print(glob.glob(\\"dem*\\"))"',
            "python3 -c \"import glob; print(100*(d[1]), glob.glob('dem*'))\"",
            "python3 -c \"from pathlib import Path; print(100*(d[1]), *Path().glob('dem*'))\"",
            'python3 -c "print(open(\\"./demo.{s}\\").read())"',
        ],
    )
    def test_a_group_a_shell_expands_is_still_denied(self, project: Path, template: str) -> None:
        assert _verdict(project, template.format(s=_SUFFIX)) is Decision.DENY


class TestColonSplitYieldsNoWildcardOnlyPart:
    """(c) ``2:**`` is bold markdown, not ``prefix:path``."""

    def test_bold_markdown_in_python_heredoc_allowed(self, project: Path) -> None:
        command = "python3 - <<'PY'\n" 's = "x"\n' 'print("**Option 2:** build" in s)\n' "PY"
        assert _verdict(project, command) is Decision.ALLOW

    def test_wildcard_only_parts_are_dropped(self) -> None:
        assert sfm._colon_path_parts("2:**") == []
        assert sfm._colon_path_parts("a:*") == []
        assert "**" not in sfm._colon_path_parts("a:b:**")

    @pytest.mark.parametrize(
        "token",
        [f"host:{_PROTECTED}", f"HEAD:{_PROTECTED}", f"rev:path/{_PROTECTED}"],
    )
    def test_real_colon_path_parts_kept(self, token: str) -> None:
        assert token.split(":", 1)[1] in sfm._colon_path_parts(token)

    @pytest.mark.parametrize(
        "command",
        [
            f"scp host:{_PROTECTED} .",
            f"git show HEAD:{_PROTECTED}",
            f"git show rev:path/{_PROTECTED}",
        ],
    )
    def test_colon_path_naming_protected_file_still_denied(
        self, project: Path, command: str
    ) -> None:
        assert _verdict(project, command) is Decision.DENY


_JQ_FILTER = f".{_SUFFIX}s[].name"
_JQ_PROTECTED_FILTER_FILE = f"filter.{_SUFFIX}"
_JQ_PROTECTED_OPERAND = f".{_SUFFIX}s.json"


class TestJqFilterIsNotAFile:
    """GitHub #400: a jq program is not a path, whoever hands it to jq.

    The value of ``gh --jq``/``-q`` and the filter operand of ``jq`` are programs.
    Every file jq or gh reads stays judged: a file operand after the filter, the
    ``-f`` filter file, a ``--slurpfile``/``--rawfile`` file, ``gh --input`` and
    ``gh -F field=@file``.
    """

    @pytest.mark.parametrize(
        "command",
        [
            f"gh api repos/o/r/actions/{_SUFFIX}s --jq '{_JQ_FILTER}'",
            f"gh api repos/o/r/actions/{_SUFFIX}s --jq='{_JQ_FILTER}'",
            f"gh api repos/o/r/actions/{_SUFFIX}s -q '{_JQ_FILTER}'",
            f"gh api repos/o/r/actions/{_SUFFIX}s -q '{_JQ_FILTER}' --paginate",
            f"gh api repos/o/r/actions/{_SUFFIX}s --paginate --jq '{_JQ_FILTER}'",
            f"jq '.{_SUFFIX}s[]' sub/plain.txt",
            f"jq -r '{_JQ_FILTER}' sub/plain.txt",
            f"jq '{_JQ_FILTER}'",
            f"jq --arg k v '.{_SUFFIX}s' sub/plain.txt",
            f"jq --argjson k 1 --indent 2 '.{_SUFFIX}s' sub/plain.txt",
            f"jq --slurpfile k sub/plain.txt '.{_SUFFIX}s'",
            f"echo {{}} | jq '.{_SUFFIX}s'",
            f"gh api x --jq '.{_SUFFIX}s[]'",
            f"gh api x --paginate -H 'a: b' -q '.{_SUFFIX}s[]'",
            # GitHub #961: behind timeout, and with a pipe or interpolation in the program.
            f"timeout 25 gh api orgs/o/actions/{_SUFFIX}s --jq '.{_SUFFIX}s[].name'",
            f"timeout 25 gh api orgs/o/actions/{_SUFFIX}s -q '.{_SUFFIX}s[].name'",
            f"gh api orgs/o/actions/{_SUFFIX}s --jq '.{_SUFFIX}s[] | .name'",
            f"gh api orgs/o/actions/{_SUFFIX}s --jq '.{_SUFFIX}s[] | \"\\(.name)\"'",
            f"timeout 25 gh api 'orgs/o/actions/{_SUFFIX}s' --jq "
            f"'.{_SUFFIX}s[] | \"\\(.name) \\(.visibility)\"'",
            f"timeout -k 5 --preserve-status 25s gh api x --jq '.{_SUFFIX}s[]'",
            f"timeout --signal=TERM 1m jq '.{_SUFFIX}s[] | .name' sub/plain.txt",
            f"jq '.{_SUFFIX}s[] | .name' sub/plain.txt",
        ],
    )
    def test_jq_program_allowed(self, project: Path, command: str) -> None:
        assert _verdict(project, command) is Decision.ALLOW

    @pytest.mark.parametrize(
        "command",
        [
            f"jq '.x' {_JQ_PROTECTED_OPERAND}",
            f"jq . {_JQ_PROTECTED_OPERAND}",
            f"jq -r '.a' {_PROTECTED}",
            f"jq '.{_SUFFIX}s' {_PROTECTED}",
            f"jq --arg k v '.x' {_PROTECTED}",
            f"jq -f {_JQ_PROTECTED_FILTER_FILE} sub/plain.txt",
            f"jq --from-file {_JQ_PROTECTED_FILTER_FILE} sub/plain.txt",
            f"jq --slurpfile x {_PROTECTED} .",
            f"jq --rawfile x {_PROTECTED} .",
            f"gh api repos/o/r/x --input {_PROTECTED}",
            f"gh api repos/o/r/x -F field=@{_PROTECTED}",
            f"gh api repos/o/r/x --jq '.a' --input {_PROTECTED}",
            f"echo $(jq . {_PROTECTED})",
            f"cat sub/plain.txt > {_PROTECTED}",
            f"cat sub/plain.txt | cat {_PROTECTED}",
            # jq modules open the files a filter names.
            f"jq -n 'import \"{_PROTECTED}\" as $d; $d'",
            f"jq -n 'include \"{_PROTECTED}\"; f'",
            f"jq -n 'import \"./{_PROTECTED}\" as $d; $d'",
            f"jq -n 'import \"{_PROTECTED}\" as $d; $d' > copy.json",
            f"jq 'import \"{_PROTECTED}\" as $d; $d' sub/plain.txt",
            f"gh api x --jq 'import \"{_PROTECTED}\" as $d; $d'",
            f"gh api x --jq='include \"{_PROTECTED}\"; f'",
            f"jq -L . '.{_SUFFIX}s' sub/plain.txt",
            f"jq -L. '.{_SUFFIX}s' sub/plain.txt",
            f"jq -Ldir '.{_SUFFIX}s' sub/plain.txt",
            f"jq --library-path dir '.{_SUFFIX}s' sub/plain.txt",
            f"jq --library-path=dir '.{_SUFFIX}s' sub/plain.txt",
            # -q is another gh option's value, not the jq option.
            f"gh gist create -d -q {_PROTECTED}",
            f"gh release create v1 --notes -q {_PROTECTED}",
            # -f anywhere makes jq read the first operand as a program FILE.
            f"jq {_PROTECTED} -nf",
            f"jq -n {_PROTECTED} -rf",
            f"jq {_PROTECTED} -rf d.json",
            f"jq {_PROTECTED} --from-file d.json",
            # -L after the filter, and modulemeta, which opens a module.
            f"jq -n '\"{_PROTECTED}\"|modulemeta' -L .",
            f"jq -n '\"{_PROTECTED}\"|modulemeta' --library-path .",
            f"jq -n '\"{_PROTECTED}\"|modulemeta'",
            f"jq '.{_SUFFIX}s' sub/plain.txt --unknown-option",
            # Only gh api takes the exemption.
            f"gh pr list --json number -q '.{_SUFFIX}s'",
            f"gh pr list --json number --jq '.{_SUFFIX}s'",
            f"gh gist create -d -q {_PROTECTED} -f --json",
            f"gh api x --unknown-option --jq '.{_SUFFIX}s[]'",
            # GitHub #961: a wrapper only clears a program it hands over unchanged.
            f"timeout 25 gh api x --jq '.a' --input {_PROTECTED}",
            f"timeout 25 jq '.a | .b' {_PROTECTED}",
            f"timeout --unknown 25 gh api x --jq '.{_SUFFIX}s[]'",
            f"timeout 25 bash -c 'gh api x' --jq '.{_SUFFIX}s[]'",
            f"nice gh api x --jq '.{_SUFFIX}s[]'",
            f"gh api x --jq '.a | \"{_PROTECTED}\" | modulemeta'",
            f"gh api x --jq '.{_SUFFIX}s[]' --unknown-option",
            f"gh api x -H -q {_PROTECTED}",
        ],
    )
    def test_file_jq_or_gh_reads_still_denied(self, project: Path, command: str) -> None:
        assert _verdict(project, command) is Decision.DENY

    def test_a_filter_word_outside_jq_and_gh_is_still_judged(self, project: Path) -> None:
        assert _verdict(project, f"cat '{_JQ_FILTER}'") is Decision.DENY
