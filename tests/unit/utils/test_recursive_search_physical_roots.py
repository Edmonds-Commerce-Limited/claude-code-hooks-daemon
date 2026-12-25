"""Where a recursive read's roots are placed once links and physical moves are followed.

``a/dl`` links to ``x/y``. Bash expands a glob after ``a/dl/..`` beside the link's
target (under ``x``), and a physical ``cd`` (``cd -P``, ``set -P``) lands there too;
a logical ``cd`` lands beside the link's spelling (``a``), unless that place does
not exist, when bash falls back to the physical path.
"""

from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils import recursive_search as rs
from tests.evaluation_deadlines import lengthen_deadlines
from tests.load_scaling import scaled_seconds

_CD = "c" + "d"

#: Idle-host evaluation deadline, far above the 0.5 s production one; scaled by host load.
_DEADLINE_BASE_SECONDS = 30.0


@pytest.fixture(autouse=True)
def _host_independent_deadlines(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every case pins where a read lands; crossing the 0.5 s evaluation deadline on a
    loaded host raises UncertainReadRootError instead, so none may depend on host speed."""
    lengthen_deadlines(monkeypatch, scaled_seconds(_DEADLINE_BASE_SECONDS))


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


def _physical_roots(command: str, cwd: Path) -> list[str]:
    return [read.root for read in rs.search_reads(command, str(cwd)) if read.physical]


class TestGlobAfterLinkParent:
    @pytest.mark.parametrize(
        ("word", "pattern"),
        [
            ("a/dl/../*/", "*"),
            ("a/dl/../*", "*"),
            ("./a/dl/../s*/", "s*"),
            ("a/dl/../[s]ub", "[s]ub"),
        ],
    )
    def test_the_glob_is_placed_beside_the_link_target(
        self, tree: Path, word: str, pattern: str
    ) -> None:
        reads = rs.search_reads(f"grep -R foo {word}", str(tree))
        physical = [read for read in reads if read.physical and read.glob]
        assert [read.root for read in physical] == [f"{tree}/x/{pattern}/"]

    def test_the_lexical_glob_is_still_read(self, tree: Path) -> None:
        assert f"{tree}/a/*/" in _roots("grep -R foo a/dl/../*/", tree)

    def test_a_glob_through_no_link_gains_no_second_read(self, tree: Path) -> None:
        assert _physical_roots("grep -R foo x/y/../*/", tree) == []
        assert _physical_roots("grep -R foo a/*/", tree) == []

    @pytest.mark.parametrize("root", ["a/d*/../", "a/*/../s*/"])
    def test_a_parent_after_a_wildcard_is_a_doubt(self, tree: Path, root: str) -> None:
        with pytest.raises(rs.UncertainReadRootError, match="after a wildcard"):
            _roots(f"grep -R foo {root}", tree)


class TestPhysicalDirectoryChange:
    @pytest.mark.parametrize(
        "command",
        [
            f"{_CD} -P a/dl/.. && grep -R foo .",
            f"{_CD} -LP a/dl/.. && grep -R foo .",
            f"{_CD} -P a/dl && {_CD} .. && grep -R foo .",
            f"{_CD} -P a/dl && {_CD} -L .. && grep -R foo .",
        ],
    )
    def test_an_explicit_physical_move_lands_beside_the_target(
        self, tree: Path, command: str
    ) -> None:
        assert _roots(command, tree) == [f"{tree}/x"]

    @pytest.mark.parametrize(
        "prelude",
        ["set -P", "set -o physical", "set -eP", "set -eo physical", 'set "$OPTS"', "set $OPTS"],
    )
    def test_a_physical_or_unknown_mode_judges_both_places(self, tree: Path, prelude: str) -> None:
        roots = _roots(f"{prelude}; {_CD} a/dl/.. && grep -R foo .", tree)
        assert f"{tree}/x" in roots
        assert f"{tree}/a" in roots

    @pytest.mark.parametrize(
        "command",
        [
            f"{_CD} a/dl/.. && grep -R foo .",
            f"{_CD} -PL a/dl/.. && grep -R foo .",
            f"set -- -P; {_CD} a/dl/.. && grep -R foo .",
            f"set -e; {_CD} a/dl/.. && grep -R foo .",
        ],
    )
    def test_a_logical_move_lands_beside_the_spelling(self, tree: Path, command: str) -> None:
        assert _roots(command, tree) == [f"{tree}/a"]

    @pytest.mark.parametrize(
        "command",
        [
            f"set -P; set +P; {_CD} a/dl/.. && grep -R foo .",
            f"set -o physical; set +o physical; {_CD} a/dl/.. && grep -R foo .",
            f"set -P; x=$(set +P); {_CD} a/dl/.. && grep -R foo .",
            f"set -o physical; x=$(set +o physical); {_CD} a/dl/.. && grep -R foo .",
            f"set -P; set +P | true; {_CD} a/dl/.. && grep -R foo .",
            f"set -P; false && set +P; {_CD} a/dl/.. && grep -R foo .",
            f"shopt -so physical; shopt -uo physical; {_CD} a/dl/.. && grep -R foo .",
        ],
    )
    def test_physical_mode_only_turns_on_within_one_command(self, tree: Path, command: str) -> None:
        """A later ``set +P`` may run in a subshell or be skipped: the move is judged both ways."""
        roots = _roots(command, tree)
        assert f"{tree}/x" in roots
        assert f"{tree}/a" in roots

    def test_a_reversal_inside_a_subshell_does_not_end_the_mode(self, tree: Path) -> None:
        roots = _roots(f"set -P; (set +P); {_CD} a/dl/.. && grep -R foo .", tree)
        assert f"{tree}/x" in roots

    def test_the_mode_set_inside_a_subshell_applies_there(self, tree: Path) -> None:
        assert f"{tree}/x" in _roots(f"(set -P; {_CD} a/dl/.. && grep -R foo .)", tree)

    def test_a_shell_option_named_on_the_line_judges_both_places(self, tree: Path) -> None:
        command = f"bash -o physical -c '{_CD} a/dl/.. && grep -R foo .'"
        assert f"{tree}/x" in _roots(command, tree)

    def test_a_logical_move_to_a_missing_place_falls_back_to_the_physical_one(
        self, tree: Path
    ) -> None:
        assert f"{tree}/x/sub" in _roots(f"{_CD} a/dl/../sub && grep -R foo .", tree)

    def test_pushd_with_an_option_it_rejects_stays_where_it_was(self, tree: Path) -> None:
        assert str(tree) in _roots("pushd -P a/dl/.. && grep -R foo .", tree)

    def test_pushd_follows_the_shell_mode(self, tree: Path) -> None:
        assert f"{tree}/x" in _roots("set -P; pushd a/dl/.. && grep -R foo .", tree)

    def test_a_chdir_wrapper_moves_physically(self, tree: Path) -> None:
        assert f"{tree}/x" in _roots("env -C a/dl/.. grep -R foo .", tree)

    def test_a_read_below_a_physical_landing_place_is_marked_physical(self, tree: Path) -> None:
        assert _physical_roots(f"{_CD} -P a/dl/.. && grep -R foo sub", tree) == [f"{tree}/x/sub"]
