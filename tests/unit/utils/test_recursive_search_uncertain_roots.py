"""Read roots the resolver cannot place with certainty, and a nested shell's startup mode.

``a/dl`` links to ``x/y``. A ``bash -P -c`` body starts with physical moves, so
``a/dl/..`` there lands under ``x``; a shell that may read startup files, a root
whose expansion hides a glob or a ``..``, and an extended glob root raise
:class:`UncertainReadRootError` here, where the caller binds no list for its doubts.
"""

from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils import recursive_search as rs
from claude_code_hooks_daemon.utils.resolution_failure import (
    ResolutionFailedError,
    UncertainReadRootError,
)
from tests.evaluation_deadlines import lengthen_deadlines

_CD = "c" + "d"


@pytest.fixture(autouse=True)
def _host_independent_deadlines(monkeypatch: pytest.MonkeyPatch) -> None:
    """Past the half-second evaluation deadline a search raises, as an uncertain root does:
    neither a placed root nor a refusal here may depend on the host reaching it."""
    lengthen_deadlines(monkeypatch)


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    root = tmp_path.resolve()
    (root / "x" / "y").mkdir(parents=True)
    (root / "x" / "sub").mkdir()
    (root / "a").mkdir()
    (root / "a" / "dl").symlink_to(root / "x" / "y", target_is_directory=True)
    return root


def _roots(command: str, cwd: Path) -> list[str]:
    return [read.root for read in rs.search_reads(command, str(cwd))]


def test_the_error_is_a_resolution_failure_naming_its_word() -> None:
    error = UncertainReadRootError("x/+(sub)/", "an extended glob")
    assert isinstance(error, ResolutionFailedError)
    assert error.token == "x/+(sub)/"


class TestShellStartupMode:
    @pytest.mark.parametrize(
        "shell",
        [
            "bash -P -c",
            "bash -Pc",
            "bash -eP -c",
            "bash -c -P",
            "bash --norc -P -c",
            "bash -o pipefail -P -c",
            "bash -o physical -c",
            "sh -P -c",
            "bash -o $MODE -c",
        ],
    )
    def test_a_physical_start_judges_the_body_beside_the_target(
        self, tree: Path, shell: str
    ) -> None:
        assert f"{tree}/x" in _roots(f"{shell} '{_CD} a/dl/.. && grep -R foo .'", tree)

    @pytest.mark.parametrize(
        "shell",
        ["bash -c", "bash +P -c", "bash -P +P -c", "bash +o physical -c", "bash --posix -c"],
    )
    def test_a_logical_start_lands_beside_the_spelling(self, tree: Path, shell: str) -> None:
        assert _roots(f"{shell} '{_CD} a/dl/.. && grep -R foo .'", tree) == [f"{tree}/a"]

    def test_the_body_mode_does_not_outlive_the_body(self, tree: Path) -> None:
        command = f"bash -P -c 'true'; {_CD} a/dl/.. && grep -R foo ."
        assert _roots(command, tree) == [f"{tree}/a"]

    def test_a_clustered_body_flag_is_looked_into(self, tree: Path) -> None:
        assert _roots("bash -ec 'grep -R foo x'", tree) == [f"{tree}/x"]

    @pytest.mark.parametrize(
        "command",
        [
            "bash -i -c 'grep -R foo x'",
            "bash -l -c 'grep -R foo x'",
            "bash -lc 'grep -R foo x'",
            "bash --login -c 'grep -R foo x'",
            "bash --rcfile e.sh -c 'grep -R foo x'",
            "bash --init-file e.sh -c 'grep -R foo x'",
            "BASH_ENV=e.sh bash -c 'grep -R foo x'",
            "export BASH_ENV=e.sh; bash -c 'grep -R foo x'",
            "ENV=e.sh sh -i -c 'grep -R foo x'",
            "zsh -c 'grep -R foo x'",
            "ksh -i -c 'grep -R foo x'",
        ],
    )
    def test_a_shell_that_may_read_startup_files_cannot_place_its_reads(
        self, tree: Path, command: str
    ) -> None:
        with pytest.raises(UncertainReadRootError):
            rs.search_reads(command, str(tree))

    @pytest.mark.parametrize(
        "command", ["bash -i -c 'echo hi'", "zsh -c 'true'", "BASH_ENV=e.sh bash -c 'ls'"]
    )
    def test_a_startup_shell_that_reads_no_tree_is_left_alone(
        self, tree: Path, command: str
    ) -> None:
        assert rs.search_reads(command, str(tree)) == []

    @pytest.mark.parametrize(
        "command",
        [
            "bash -lc 'grep -E \"^(x|y)/.*:[0-9]+\" README.md'",
            "zsh -c 'find . -name x'",
        ],
    )
    def test_a_startup_shell_whose_body_reads_no_tree_is_judged_as_plain(
        self, tree: Path, command: str
    ) -> None:
        assert rs.search_reads(command, str(tree)) == []


class TestProcessSubstitutionPieces:
    @pytest.mark.parametrize(
        "command",
        [
            'diff <(grep "^x/.*_y\\.py$" l.txt) o.txt',
            "diff <(grep '^x/.*_y\\.py$' l.txt) o.txt",
        ],
    )
    def test_a_word_inside_the_group_is_not_an_uncertain_root(
        self, tree: Path, command: str
    ) -> None:
        rs.search_reads(command, str(tree))

    @pytest.mark.parametrize(
        "command",
        [
            "grep -R foo <(echo .*) .*",
            "grep -R foo '<(' $OLDPWD/x/*/ ')'",
            "grep -R foo <(echo `a`) $OLDPWD/x/*/",
            "grep -R foo <(echo $OLDPWD/x/*/) $OLDPWD/x/*/",
        ],
    )
    def test_a_word_outside_every_real_group_is_still_checked(
        self, tree: Path, command: str
    ) -> None:
        with pytest.raises(UncertainReadRootError):
            rs.search_reads(command, str(tree))


class TestUncertainRoots:
    @pytest.mark.parametrize(
        "root",
        [
            "$OLDPWD/x/*/",
            "$OLDPWD/a/dl/../sub",
            "`pwd`/x/*/",
            "x/+(sub)/",
            "x/@(sub|q)/",
            "x/!(y)/",
            "x/*(sub)/",
            "x/?(sub)/",
        ],
    )
    def test_the_root_cannot_be_placed(self, tree: Path, root: str) -> None:
        with pytest.raises(UncertainReadRootError):
            rs.search_reads(f"grep -R foo {root}", str(tree))

    def test_an_extended_glob_root_of_a_directory_reader_cannot_be_placed(self, tree: Path) -> None:
        with pytest.raises(UncertainReadRootError):
            rs.search_reads("zip -r /dev/null x/+(sub)", str(tree))

    @pytest.mark.parametrize("root", ["$OLDPWD/x/", "$HOME"])
    def test_an_expansion_root_cannot_be_placed(self, tree: Path, root: str) -> None:
        with pytest.raises(UncertainReadRootError):
            rs.search_reads(f"grep -R foo {root}", str(tree))

    @pytest.mark.parametrize(
        ("quoted", "plain"),
        [
            ("a/dl/$'..'/*/", "a/dl/../*/"),
            ("a/dl/..$'/'*/", "a/dl/../*/"),
            ("x/$'s'*/", "x/s*/"),
            ('a/dl/$"..""/"*/', "a/dl/../*/"),
            ("a/dl/$'\\x2e\\x2e'/sub/", "a/dl/../sub/"),
        ],
    )
    def test_a_quoted_root_is_placed_as_the_word_it_spells(
        self, tree: Path, quoted: str, plain: str
    ) -> None:
        found = _roots(f"grep -R foo {quoted}", tree)
        assert found
        assert found == _roots(f"grep -R foo {plain}", tree)

    def test_ansi_c_quoting_is_placed_as_its_text(self, tree: Path) -> None:
        assert _roots("grep -R foo $'x'", tree) == [f"{tree}/x"]

    def test_a_search_pattern_is_not_a_root(self, tree: Path) -> None:
        assert _roots("grep -R 'foo+(' x", tree) == [f"{tree}/x"]

    def test_plain_quoting_is_placed_as_written(self, tree: Path) -> None:
        assert f"{tree}/x/sub" in _roots("grep -R foo 'x'/\"sub\"", tree)


class TestSubstitutionGroups:
    """A substitution group holding a space is one word, as the shell reads it."""

    @pytest.mark.parametrize(
        "command",
        [
            f"{_CD} a/dl && grep -R foo `pwd -P`/..",
            "grep -R foo `readlink -f a/dl`/..",
            "zip -r o.zip `pwd -P`/..",
            f"{_CD} a/dl && zip -r o.zip `pwd -P`/..",
            f"{_CD} a/dl && grep -R foo $(pwd -P)/..",
            "grep -R foo $(readlink -f a/dl)/..",
        ],
    )
    def test_a_spaced_group_beside_a_parent_cannot_be_placed(
        self, tree: Path, command: str
    ) -> None:
        with pytest.raises(UncertainReadRootError):
            rs.search_reads(command, str(tree))

    @pytest.mark.parametrize(
        "command", ["grep -R foo `git ls-files -m` x", "grep -R foo $(git ls-files -m) x"]
    )
    def test_a_spaced_group_root_cannot_be_placed(self, tree: Path, command: str) -> None:
        with pytest.raises(UncertainReadRootError):
            rs.search_reads(command, str(tree))


class TestDotGlobRoots:
    """``.*`` and ``.?`` match ``..`` where dot entries are not skipped (dash, bash)."""

    @pytest.mark.parametrize(
        "command",
        [
            "grep -R foo a/dl/.*/",
            "grep -R foo a/dl/.?/",
            "grep -R foo a/dl/.[.]/",
            "grep -R foo a/dl/.[!a]/",
            "grep -R foo a/dl/.[^a]/",
            "grep -R foo a/dl/.*",
            "grep -R foo a/dl/.*/sub",
            "sh -c 'grep -R foo a/dl/.*/'",
            "dash -c 'grep -R foo a/dl/.?/'",
            "shopt -u globskipdots; grep -R foo a/dl/.?/",
            "sh -c 'zip -r o.zip a/dl/.*'",
        ],
    )
    def test_a_dot_glob_that_can_match_the_parent_cannot_be_placed(
        self, tree: Path, command: str
    ) -> None:
        with pytest.raises(UncertainReadRootError):
            rs.search_reads(command, str(tree))

    @pytest.mark.parametrize("root", ["a/dl/[.][.]/", "a/dl/?./", "x/.[!.]*/", "x/.[^.]*/"])
    def test_a_glob_that_cannot_match_the_parent_is_placed(self, tree: Path, root: str) -> None:
        assert rs.search_reads(f"grep -R foo {root}", str(tree))


class TestHookWorkingDirectory:
    """``$PWD`` is the hook cwd, and after a move that can be followed where it lands."""

    @pytest.mark.parametrize(
        ("root", "expected"),
        [
            ('"$PWD"/x/*/', "/x/*"),
            ("$PWD/x", "/x"),
            ("${PWD}/x", "/x"),
            ('"${PWD}/x"', "/x"),
            ('"$PWD/x"', "/x"),
            ("$PWD", ""),
        ],
    )
    def test_pwd_with_no_move_is_the_hook_cwd(self, tree: Path, root: str, expected: str) -> None:
        roots = [found.rstrip("/") for found in _roots(f"grep -R foo {root}", tree)]
        assert f"{tree}{expected}" in roots

    def test_pwd_beside_a_parent_is_judged_beside_the_target(self, tree: Path) -> None:
        assert f"{tree}/x" in _roots("grep -R foo $PWD/a/dl/..", tree)

    @pytest.mark.parametrize(
        ("command", "expected"),
        [
            (f"{_CD} . && grep -R foo $PWD/x/*/", "/x/*"),
            (f"{_CD} a/dl && grep -R foo $PWD/..", "/x"),
            ("pushd a && grep -R foo $PWD/x/*/", "/a/x/*"),
            ("eval c\\d a; grep -R foo $PWD/x/*/", "/a/x/*"),
            (f"bash -c '{_CD} a; grep -R foo $PWD/x/*/'", "/a/x/*"),
            (f"{_CD} a && grep -R foo $PWD/x", "/a/x"),
        ],
    )
    def test_pwd_after_a_followed_move_is_where_it_lands(
        self, tree: Path, command: str, expected: str
    ) -> None:
        assert f"{tree}{expected}" in [found.rstrip("/") for found in _roots(command, tree)]

    @pytest.mark.parametrize(
        "command",
        [
            "env -C a grep -R foo $PWD/x/*/",
            "PWD=/ grep -R foo $PWD/x/*/",
        ],
    )
    def test_pwd_beside_a_prefix_that_changes_it_cannot_be_placed(
        self, tree: Path, command: str
    ) -> None:
        with pytest.raises(UncertainReadRootError):
            rs.search_reads(command, str(tree))

    def test_a_longer_name_is_not_pwd_and_cannot_be_placed(self, tree: Path) -> None:
        with pytest.raises(UncertainReadRootError):
            rs.search_reads("grep -R foo $PWDX/x", str(tree))

    def test_a_hook_cwd_the_shell_would_split_cannot_be_placed(self, tmp_path: Path) -> None:
        spaced = tmp_path.resolve() / "s p"
        (spaced / "x").mkdir(parents=True)
        with pytest.raises(UncertainReadRootError):
            rs.search_reads("grep -R foo $PWD/x", str(spaced))
