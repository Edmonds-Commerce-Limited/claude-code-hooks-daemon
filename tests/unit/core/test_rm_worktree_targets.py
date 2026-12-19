"""Reading what a recursive `rm` removes, and which worktrees that reaches (GitHub #904)."""

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.rm_worktree_targets import (
    RmTargets,
    reached_worktrees,
    recursive_rm_targets,
    worktrees_a_variable_may_name,
)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    base = tmp_path.resolve()
    (base / "a" / "b").mkdir(parents=True)
    return base


class TestRecursiveRmTargets:
    @pytest.mark.parametrize(
        "command",
        [
            "ls -la",
            "rm -f a",
            "rm a",
            "rm -d a",
            "echo rm -rf a",
            "git rm -r a",
            "grep -r rm a",
            "rm -- -r",
        ],
    )
    def test_no_recursive_rm_reads_as_none(self, root: Path, command: str) -> None:
        assert recursive_rm_targets(command, root) is None

    @pytest.mark.parametrize(
        "flags",
        ["-r", "-R", "-rf", "-fr", "-rfv", "--recursive", "-f -r", "--force --recursive", "-rf --"],
    )
    def test_every_recursive_spelling_is_read(self, root: Path, flags: str) -> None:
        found = recursive_rm_targets(f"rm {flags} a", root)
        assert found == RmTargets(paths=(root / "a",), doubts=())

    def test_the_path_to_rm_is_read(self, root: Path) -> None:
        assert recursive_rm_targets("/bin/rm -rf a", root) is not None

    def test_a_relative_target_is_placed_after_a_cd(self, root: Path) -> None:
        found = recursive_rm_targets(f"cd {root / 'a'} && rm -rf b", root)
        assert found is not None
        assert found.paths == (root / "a" / "b",)

    def test_dotdot_and_dot_resolve(self, root: Path) -> None:
        found = recursive_rm_targets("rm -rf ../a/. ../a/b/..", root / "a")
        assert found is not None
        assert found.paths == (root / "a", root / "a")

    def test_a_symlinked_directory_in_the_path_is_resolved(self, root: Path) -> None:
        (root / "alias").symlink_to(root / "a", target_is_directory=True)
        found = recursive_rm_targets(f"rm -rf {root / 'alias' / 'b'}", root)
        assert found is not None
        assert found.paths == (root / "a" / "b",)

    def test_a_symlink_target_is_the_link_not_what_it_points_at(self, root: Path) -> None:
        (root / "alias").symlink_to(root / "a", target_is_directory=True)
        found = recursive_rm_targets(f"rm -rf {root / 'alias'}", root)
        assert found is not None
        assert found.paths == (root / "alias",)

    def test_a_glob_is_expanded(self, root: Path) -> None:
        (root / "a" / "c").mkdir()
        found = recursive_rm_targets(f"rm -rf {root / 'a'}/*", root)
        assert found is not None
        assert sorted(found.paths) == [root / "a" / "b", root / "a" / "c"]

    def test_a_wildcard_does_not_match_a_dot_entry_unless_the_pattern_starts_with_a_dot(
        self, root: Path
    ) -> None:
        (root / ".hidden" / "x").mkdir(parents=True)
        star = recursive_rm_targets("rm -rf *", root)
        assert star is not None
        assert root / ".hidden" not in star.paths
        assert root / "a" in star.paths
        deep = recursive_rm_targets("rm -rf */x", root)
        assert deep is not None
        assert deep.paths == ()
        dotted = recursive_rm_targets("rm -rf .*", root)
        assert dotted is not None
        assert root / ".hidden" in dotted.paths
        assert recursive_rm_targets("rm -rf .hid*/x", root) == RmTargets(
            paths=(root / ".hidden" / "x",), doubts=()
        )

    @pytest.mark.parametrize("pattern", ["**/target", "**/**/target", "a**/target"])
    def test_a_double_star_is_one_level_as_bash_reads_it_without_globstar(
        self, root: Path, pattern: str
    ) -> None:
        # Bash without `globstar` reads `**` as `*`; a recursive walk here is unbounded
        # work inside the guard's matches() and names targets bash never removes.
        (root / "a" / "target").mkdir()
        (root / "a" / "b" / "target").mkdir()
        (root / "a" / "b" / "c" / "target").mkdir(parents=True)
        found = recursive_rm_targets(f"rm -rf {pattern}", root)
        assert found is not None
        expected = (
            [root / "a" / "b" / "target"] if pattern == "**/**/target" else [root / "a" / "target"]
        )
        assert sorted(found.paths) == expected

    def test_a_glob_with_no_match_removes_nothing(self, root: Path) -> None:
        found = recursive_rm_targets(f"rm -rf {root}/zzz*", root)
        assert found == RmTargets(paths=(), doubts=())

    def test_several_targets_and_several_rms_are_all_read(self, root: Path) -> None:
        found = recursive_rm_targets("rm -rf a b; rm -r c", root)
        assert found is not None
        assert found.paths == (root / "a", root / "b", root / "c")

    @pytest.mark.parametrize("word", ["a/$X", "a/$(ls)", "a/`ls`", "a/{x,y}"])
    def test_an_unreadable_target_with_a_literal_prefix_is_a_doubt(
        self, root: Path, word: str
    ) -> None:
        found = recursive_rm_targets(f"rm -rf {word}", root)
        assert found == RmTargets(paths=(), doubts=(root / "a",))

    @pytest.mark.parametrize("word", ["$X", "$X/a", '"$X/a"', "${X}/a", "$OLDPWD/a"])
    def test_an_unresolved_leading_variable_is_a_variable_doubt_over_the_cwd(
        self, root: Path, word: str
    ) -> None:
        # Its value may be absolute, so the cwd is only where a relative value would
        # land: the caller advises on it instead of denying (see the handler tests).
        found = recursive_rm_targets(f"rm -rf {word}", root)
        assert found == RmTargets(paths=(), doubts=(), variable_doubts=(root,))

    @pytest.mark.parametrize("word", ["build-$VERSION", '"build-${VERSION}"', "build-$(date)"])
    def test_a_variable_after_a_literal_stem_doubts_only_the_names_it_can_match(
        self, root: Path, word: str
    ) -> None:
        # `build-$V` can only remove `./build-*`, never the whole working directory.
        (root / "build-1").mkdir()
        found = recursive_rm_targets(f"rm -rf {word}", root)
        assert found == RmTargets(paths=(), doubts=(root / "build-1",))

    def test_a_stemmed_variable_matching_nothing_doubts_nothing(self, root: Path) -> None:
        found = recursive_rm_targets('rm -rf "out_${NAME}"', root)
        assert found == RmTargets(paths=(), doubts=())

    def test_a_stemmed_variable_under_a_literal_directory_globs_there(self, root: Path) -> None:
        found = recursive_rm_targets("rm -rf a/b$X", root)
        assert found == RmTargets(paths=(), doubts=(root / "a" / "b",))

    def test_a_leading_wildcard_before_a_variable_is_still_a_doubt(self, root: Path) -> None:
        found = recursive_rm_targets("rm -rf *$X", root)
        assert found == RmTargets(paths=(), doubts=(root,))

    @pytest.mark.parametrize(
        "command",
        [
            'd={a}; rm -rf "$d"',
            "d={a} && rm -rf $d",
            "export d={a}; rm -rf ${{d}}",
            "d=/elsewhere; d={a}; rm -rf $d",
        ],
    )
    def test_a_literal_assignment_earlier_in_the_command_is_followed(
        self, root: Path, command: str
    ) -> None:
        found = recursive_rm_targets(command.format(a=root / "a"), root)
        assert found == RmTargets(paths=(root / "a",), doubts=())

    def test_a_followed_variable_keeps_the_rest_of_the_word(self, root: Path) -> None:
        found = recursive_rm_targets(f'd={root}; rm -rf "$d"/a/b', root)
        assert found == RmTargets(paths=(root / "a" / "b",), doubts=())

    @pytest.mark.parametrize(
        "command",
        [
            'tmp=$(mktemp -d) && rm -rf "$tmp"',
            "d={a}; d=$(pwd); rm -rf $d",
            # A prefix assignment applies to the command's environment, not to the
            # expansion of its own words: bash expands `$d` before assigning it.
            "d={a} rm -rf $d",
        ],
    )
    def test_a_variable_without_a_literal_value_stays_a_variable_doubt(
        self, root: Path, command: str
    ) -> None:
        found = recursive_rm_targets(command.format(a=root / "a"), root)
        assert found == RmTargets(paths=(), doubts=(), variable_doubts=(root,))

    @pytest.mark.parametrize(
        "command",
        [
            "command rm -rf a",
            "sudo rm -rf a",
            "sudo -u root rm -rf a",
            "env rm -rf a",
            "env A=1 rm -rf a",
            "timeout 5 rm -rf a",
            "nice rm -rf a",
            "nice -n 5 rm -rf a",
            "nohup rm -rf a",
            "time rm -rf a",
            "xargs rm -rf a",
            "A=1 /bin/rm -rf a",
            "sudo command rm -rf a",
        ],
    )
    def test_an_rm_behind_a_wrapper_is_read(self, root: Path, command: str) -> None:
        found = recursive_rm_targets(command, root)
        assert found == RmTargets(paths=(root / "a",), doubts=())

    @pytest.mark.parametrize("command", ["sudo ls -r a", "env FOO=rm ls -r a", "xargs ls -r a"])
    def test_a_wrapper_around_something_else_is_not_an_rm(self, root: Path, command: str) -> None:
        assert recursive_rm_targets(command, root) is None

    @pytest.mark.parametrize("word", ["$HOME/a", '"$HOME/a"', "${HOME}/a", "~/a"])
    def test_home_is_expanded(self, root: Path, monkeypatch: pytest.MonkeyPatch, word: str) -> None:
        monkeypatch.setenv("HOME", str(root))
        found = recursive_rm_targets(f"rm -rf {word}", root / "a" / "b")
        assert found == RmTargets(paths=(root / "a",), doubts=())

    @pytest.mark.parametrize("word", ["$PWD/b", "${PWD}/b", "$PWD"])
    def test_pwd_is_the_directory_the_rm_runs_in(self, root: Path, word: str) -> None:
        found = recursive_rm_targets(f"rm -rf {word}", root / "a")
        expected = root / "a" / "b" if word.endswith("b") else root / "a"
        assert found == RmTargets(paths=(expected,), doubts=())

    def test_a_home_prefix_with_an_unreadable_rest_is_a_doubt_below_home(
        self, root: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("HOME", str(root))
        found = recursive_rm_targets("rm -rf $HOME/a/$X", root)
        assert found == RmTargets(paths=(), doubts=(root / "a",))

    def test_a_trailing_slash_resolves_through_a_symlink(self, root: Path) -> None:
        (root / "alias").symlink_to(root / "a", target_is_directory=True)
        found = recursive_rm_targets(f"rm -rf {root / 'alias'}/", root)
        assert found == RmTargets(paths=(root / "a",), doubts=())

    def test_a_trailing_slash_on_a_plain_directory_changes_nothing(self, root: Path) -> None:
        found = recursive_rm_targets(f"rm -rf {root / 'a'}/", root)
        assert found == RmTargets(paths=(root / "a",), doubts=())


class TestReachedWorktrees:
    def test_a_worktree_equal_to_or_under_a_target_is_reached(self, root: Path) -> None:
        targets = RmTargets(paths=(root / "a",), doubts=())
        reached, doubtful = reached_worktrees([root / "a", root / "a" / "b", root / "z"], targets)
        assert reached == [root / "a", root / "a" / "b"]
        assert doubtful == []

    def test_a_target_inside_a_worktree_does_not_reach_it(self, root: Path) -> None:
        targets = RmTargets(paths=(root / "a" / "b",), doubts=())
        assert reached_worktrees([root / "a"], targets) == ([], [])

    def test_a_worktree_under_a_doubt_is_doubtful(self, root: Path) -> None:
        targets = RmTargets(paths=(), doubts=(root / "a",))
        assert reached_worktrees([root / "a" / "b", root / "z"], targets) == (
            [],
            [root / "a" / "b"],
        )

    def test_a_worktree_under_a_variable_doubt_is_one_the_variable_may_name(
        self, root: Path
    ) -> None:
        targets = RmTargets(paths=(), doubts=(), variable_doubts=(root / "a",))
        assert reached_worktrees([root / "a" / "b", root / "z"], targets) == ([], [])
        assert worktrees_a_variable_may_name([root / "a" / "b", root / "z"], targets) == [
            root / "a" / "b"
        ]

    def test_a_symlinked_worktree_path_is_resolved(self, root: Path) -> None:
        (root / "alias").symlink_to(root / "a", target_is_directory=True)
        targets = RmTargets(paths=(root / "a",), doubts=())
        assert reached_worktrees([root / "alias" / "b"], targets)[0] == [root / "alias" / "b"]
