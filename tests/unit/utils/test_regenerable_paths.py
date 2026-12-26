"""Tests for the regenerable-store matcher (Plan 00558 Task 3.1)."""

from __future__ import annotations

from collections.abc import Iterable, Iterator

import pytest

from claude_code_hooks_daemon.utils.regenerable_paths import (
    BUNDLER_CLONE_PROBE,
    DEFAULT_REGENERABLE_STORES,
    NEVER_REGENERABLE,
    clone_probe_globs,
    is_regenerable,
    lock_regenerated_dirs,
    never_regenerable_violations,
    under_any,
)


class TestDefaults:
    @pytest.mark.parametrize(
        "entry",
        [
            "untracked/venv-x-py313/",
            "untracked/qa/",
            "untracked/qa/report.json",
            "untracked/docs-qa/",
            "untracked/branch-inventory/cache.json",
            "untracked/daemon-1234.sock",
            "untracked/events-today.jsonl",
            "src/pkg/__pycache__/",
            "src/pkg/__pycache__/mod.pyc",
            ".pytest_cache/",
            ".mypy_cache/",
            ".ruff_cache/",
            ".claude/hooks-daemon/",
            ".claude/hooks-daemon/venv/bin/python",
            "src/claude_code_hooks_daemon.egg-info/",
            "untracked/.venv-bootstrap-py313/",
            "untracked/.venv-bootstrap.log",
            "untracked/lsp-venv/",
            "untracked/repair.log",
            "untracked/repair.txt",
            ".coverage",
            "untracked/.python-cmd-cache",
            "untracked/context-sidecar/",
            "untracked/logs/",
            "untracked/logs/daemon.log",
            "untracked/acceptance/",
            ".CLAUDE.md.pre-inject",
            "untracked/spend-ledger/",
            "untracked/spend-ledger/00000000-0000-0000-0000-000000000000/unmeasured/x.json",
        ],
    )
    def test_default_stores_are_regenerable(self, entry: str) -> None:
        assert is_regenerable(entry, DEFAULT_REGENERABLE_STORES) is True

    @pytest.mark.parametrize(
        "entry",
        [
            "untracked/scratch/",
            "untracked/notes.md",
            "untracked/",
            "secret.env",
            "untracked/qa",
            "untracked/screen-build",
            "untracked/screen-build-old/",
            "untracked/contract_staleness_cache.json",
            "untracked/lsp-venv",
            "src/x.egg-info",
            ".claude/settings.local.json",
            "nested/untracked/qa/",
        ],
    )
    def test_anything_else_blocks(self, entry: str) -> None:
        assert is_regenerable(entry, DEFAULT_REGENERABLE_STORES) is False

    def test_defaults_never_cover_scratch(self) -> None:
        assert never_regenerable_violations(DEFAULT_REGENERABLE_STORES) == []


class TestDaemonRuntimeStores:
    """The daemon's runtime stores under ``untracked/`` are not default-regenerable."""

    @pytest.mark.parametrize(
        "entry",
        [
            "untracked/cache-sidecar/",
            "untracked/stop-events.jsonl",
            "untracked/thread-registry/",
            "untracked/screen-build/",
        ],
    )
    def test_they_are_not_defaults_because_a_client_keeps_them_elsewhere(self, entry: str) -> None:
        # Writers use ProjectContext.daemon_untracked_dir(): <project>/untracked/ only in
        # self-install mode, .claude/hooks-daemon/untracked/ in a client.
        assert is_regenerable(entry, DEFAULT_REGENERABLE_STORES) is False


class TestPatterns:
    def test_a_slashless_name_matches_at_any_depth(self) -> None:
        assert is_regenerable("a/b/build/", ["build/"]) is True
        assert is_regenerable("a/b/build/x.o", ["build/"]) is True

    def test_an_anchored_pattern_matches_only_from_the_root(self) -> None:
        assert is_regenerable("cache/x", ["cache/"]) is True
        assert is_regenerable("a/b/c/", ["a/b/"]) is True
        assert is_regenerable("z/a/b/", ["a/b/"]) is False

    def test_a_file_pattern_matches_a_file_or_a_directory(self) -> None:
        assert is_regenerable("logs/run.log", ["logs/*.log"]) is True
        assert is_regenerable("logs/run.log/", ["logs/*.log"]) is True

    def test_star_never_crosses_a_slash(self) -> None:
        assert is_regenerable("a/b/c", ["a/*"]) is True
        assert is_regenerable("a/b/c", ["*/c"]) is False

    def test_a_leading_slash_anchors(self) -> None:
        assert is_regenerable("build/", ["/build/"]) is True
        assert is_regenerable("x/build/", ["/build/"]) is False

    def test_an_empty_list_keeps_everything(self) -> None:
        assert is_regenerable("untracked/qa/", []) is False


class TestNeverRegenerable:
    @pytest.mark.parametrize(
        "pattern",
        ["untracked/scratch/", "untracked/", "untracked/*/", "*", "untracked/s*", "scratch/"],
    )
    def test_a_pattern_covering_scratch_is_reported(self, pattern: str) -> None:
        assert never_regenerable_violations(["untracked/qa/", pattern]) == [pattern]

    def test_the_protected_path_is_scratch(self) -> None:
        assert NEVER_REGENERABLE == "untracked/scratch/"


def _no_read(_path: str) -> str | None:
    return None


class TestLockRegeneratedDirs:
    def test_nested_composer_pair_yields_vendor_dir(self) -> None:
        committed = ["app/api/composer.json", "app/api/composer.lock", "app/api/src/a.php"]
        assert "app/api/vendor/" in lock_regenerated_dirs(committed, _no_read)

    def test_manifest_without_lock_yields_nothing(self) -> None:
        assert lock_regenerated_dirs(["app/composer.json"], _no_read) == ()

    def test_lock_without_manifest_yields_nothing(self) -> None:
        assert lock_regenerated_dirs(["app/composer.lock"], _no_read) == ()

    @pytest.mark.parametrize("lock", ["package-lock.json", "yarn.lock", "pnpm-lock.yaml"])
    def test_node_modules_at_depth_three_with_any_lock(self, lock: str) -> None:
        committed = ["a/b/c/package.json", f"a/b/c/{lock}"]
        assert lock_regenerated_dirs(committed, _no_read) == ("a/b/c/node_modules/",)

    @pytest.mark.parametrize(
        ("files", "expected"),
        [
            (["Gemfile", "Gemfile.lock"], "vendor/bundle/"),
            (["Cargo.toml", "Cargo.lock"], "target/"),
            (["pyproject.toml", "uv.lock"], ".venv/"),
            (["pyproject.toml", "poetry.lock"], ".venv/"),
        ],
    )
    def test_other_managers(self, files: list[str], expected: str) -> None:
        assert expected in lock_regenerated_dirs(files, _no_read)

    def test_composer_dirs_are_read_from_the_committed_manifest(self) -> None:
        def read(path: str) -> str | None:
            assert path == "web/composer.json"
            return '{"config": {"bin-dir": "bin", "vendor-dir": "libs"}}'

        dirs = lock_regenerated_dirs(["web/composer.json", "web/composer.lock"], read)
        assert "web/bin/" in dirs
        assert "web/libs/" in dirs

    @pytest.mark.parametrize(
        "text", ["not json", "[]", '{"config": {"bin-dir": "", "vendor-dir": 3}}']
    )
    def test_odd_composer_config_falls_back_to_defaults(self, text: str) -> None:
        committed = ["composer.json", "composer.lock"]
        assert lock_regenerated_dirs(committed, lambda _p: text) == ("vendor/", "vendor/bin/")

    def test_a_dir_under_the_never_regenerable_path_is_dropped(self) -> None:
        committed = [f"{NEVER_REGENERABLE}composer.json", f"{NEVER_REGENERABLE}composer.lock"]
        assert lock_regenerated_dirs(committed, _no_read) == ()

    def test_a_dir_with_a_committed_file_inside_is_dropped(self) -> None:
        committed = ["composer.json", "composer.lock", "vendor/keep.txt"]
        assert lock_regenerated_dirs(committed, _no_read) == ("vendor/bin/",)


class TestManagerSettingsAreRead:
    """Where a manager's own committed settings put its output (issue #956)."""

    CARGO = ("rs/Cargo.toml", "rs/Cargo.lock", "rs/.cargo/config.toml")
    RUBY = ("Gemfile", "Gemfile.lock", ".bundle/config")

    def _cargo(self, text: str) -> tuple[str, ...]:
        return lock_regenerated_dirs(self.CARGO, {"rs/.cargo/config.toml": text}.get)

    def test_cargo_target_dir_replaces_the_default(self) -> None:
        assert self._cargo('[build]\ntarget-dir = "./out/cargo"\n') == ("rs/out/cargo/",)

    @pytest.mark.parametrize(
        "text",
        [
            "",
            "[build]\njobs = 2\n",
            "not toml [",
            "build = 3\n",
            "[build]\ntarget-dir = 3\n",
            '[build]\ntarget-dir = ""\n',
        ],
    )
    def test_cargo_settings_that_name_no_place_keep_the_default(self, text: str) -> None:
        assert self._cargo(text) == ("rs/target/",)

    @pytest.mark.parametrize("named", ["/abs", "//abs", "../up", "a/../../up", "."])
    def test_a_place_outside_leaves_no_output(self, named: str) -> None:
        assert self._cargo(f'[build]\ntarget-dir = "{named}"\n') == ()
        bundle = {".bundle/config": f'BUNDLE_PATH: "{named}"\n'}
        assert lock_regenerated_dirs(self.RUBY, bundle.get) == ()
        php = ["composer.json", "composer.lock"]
        for settings, expected in (
            (f'"vendor-dir": "{named}"', ()),
            (f'"bin-dir": "{named}"', ("vendor/",)),
            (f'"vendor-dir": "{named}", "bin-dir": "bin"', ("bin/",)),
        ):
            text = f'{{"config": {{{settings}}}}}'
            assert lock_regenerated_dirs(php, {"composer.json": text}.get) == expected

    def test_settings_that_are_not_committed_are_not_read(self) -> None:
        def read(path: str) -> str | None:
            raise AssertionError(path)

        assert lock_regenerated_dirs(["Cargo.toml", "Cargo.lock"], read) == ("target/",)

    def test_bundler_path_replaces_the_default(self) -> None:
        read = {".bundle/config": '---\nBUNDLE_PATH: "gems"\n'}.get
        assert lock_regenerated_dirs(self.RUBY, read) == ("gems/",)

    @pytest.mark.parametrize("text", ["", "- a\n", "a: [", "BUNDLE_PATH: 3\n"])
    def test_odd_bundler_settings_keep_the_default(self, text: str) -> None:
        assert lock_regenerated_dirs(self.RUBY, {".bundle/config": text}.get) == ("vendor/bundle/",)

    def test_a_clone_is_looked_for_wherever_the_gems_are(self) -> None:
        assert BUNDLER_CLONE_PROBE in clone_probe_globs()

    @pytest.mark.parametrize("named", ["untracked", "untracked/scratch", "untracked/scratch/x"])
    def test_no_setting_reaches_the_scratch_notes(self, named: str) -> None:
        assert _cargo_at_the_root(f'[build]\ntarget-dir = "{named}"\n') == ()


def _cargo_at_the_root(text: str) -> tuple[str, ...]:
    """The Cargo output of a manifest at the root of the tree."""
    files = ["Cargo.toml", "Cargo.lock", ".cargo/config.toml"]
    return lock_regenerated_dirs(files, {".cargo/config.toml": text}.get)


class TestWorkspaceMembers:
    """A member of a JavaScript workspace has no lock of its own (issue #956)."""

    TREE = (
        "web/package.json",
        "web/yarn.lock",
        "web/packages/a/package.json",
        "web/packages/b/package.json",
        "web/packages/b/deep/package.json",
        "web/other/package.json",
        "elsewhere/package.json",
    )

    def _dirs(self, workspaces: str, *more: str, pnpm: str | None = None) -> set[str]:
        texts = {"web/package.json": f'{{"workspaces": {workspaces}}}'}
        if pnpm is not None:
            texts["web/pnpm-workspace.yaml"] = pnpm
        return set(lock_regenerated_dirs([*self.TREE, *more], texts.get))

    @pytest.mark.parametrize(
        ("workspaces", "members"),
        [
            ('["packages/*"]', ["packages/a", "packages/b"]),
            ('{"packages": ["./packages/a/"]}', ["packages/a"]),
            ('["packages/**"]', ["packages/a", "packages/b", "packages/b/deep"]),
            ('["packages/*", "!packages/b"]', ["packages/a"]),
            ('["../elsewhere"]', []),
            ("[3]", []),
            ('"packages/*"', []),
        ],
    )
    def test_members_the_root_names(self, workspaces: str, members: list[str]) -> None:
        expected = {"web/node_modules/"} | {f"web/{m}/node_modules/" for m in members}
        assert self._dirs(workspaces) == expected

    def test_pnpm_names_its_members_in_a_file_of_its_own(self) -> None:
        found = self._dirs(
            "null", "web/pnpm-workspace.yaml", pnpm="packages:\n  - other\n  - packages/a\n"
        )
        assert found == {
            "web/node_modules/",
            "web/other/node_modules/",
            "web/packages/a/node_modules/",
        }

    def test_a_root_without_a_lock_names_no_members(self) -> None:
        tree = [path for path in self.TREE if path != "web/yarn.lock"]
        read = {"web/package.json": '{"workspaces": ["packages/*"]}'}.get
        assert lock_regenerated_dirs(tree, read) == ()

    def test_a_member_with_a_committed_file_in_its_modules_is_kept(self) -> None:
        found = self._dirs('["packages/*"]', "web/packages/a/node_modules/keep.js")
        assert "web/packages/a/node_modules/" not in found


class _CountingTree(list[str]):
    """A committed-path listing that counts how often it is walked or probed."""

    def __init__(self, paths: list[str]) -> None:
        super().__init__(paths)
        self.walks = 0

    def __iter__(self) -> Iterator[str]:
        self.walks += 1
        return super().__iter__()


class TestLockRegeneratedDirsComplexity:
    @pytest.mark.parametrize("pairs", [1, 5, 40])
    def test_work_is_one_lookup_per_candidate_not_a_scan_of_the_tree(
        self, pairs: int, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon.utils import regenerable_paths

        files = [
            f"svc{n}/{name}" for n in range(pairs) for name in ("composer.json", "composer.lock")
        ]
        files += [f"svc{n}/src/f{i}.php" for n in range(pairs) for i in range(3)]
        tree = _CountingTree(files)
        original = regenerable_paths.under_any
        calls: list[str] = []

        def spy(entry: str, directories: Iterable[str]) -> bool:
            calls.append(entry)
            return original(entry, directories)

        monkeypatch.setattr(regenerable_paths, "under_any", spy)
        dirs = lock_regenerated_dirs(tree, _no_read)
        assert f"svc{pairs - 1}/vendor/" in dirs
        assert len(calls) <= 2 * pairs  # at most one check per candidate directory
        assert tree.walks <= 2

    def test_a_dir_that_contains_the_never_regenerable_path_is_dropped(self) -> None:
        text = '{"config": {"vendor-dir": "untracked", "bin-dir": "untracked/bin"}}'
        committed = ["composer.json", "composer.lock"]
        assert lock_regenerated_dirs(committed, lambda _p: text) == ("untracked/bin/",)

    def test_all_public_names_are_exported(self) -> None:
        from claude_code_hooks_daemon.utils import regenerable_paths

        for name in ("lock_regenerated_dirs", "under_any", "LOCK_REGENERATED_RULES"):
            assert name in regenerable_paths.__all__
        assert "LockRegeneratedRule" in regenerable_paths.__all__


class TestUnderAny:
    def test_prefix_match_on_directory_boundary(self) -> None:
        assert under_any("a/vendor/x/y.php", ["a/vendor/"])
        assert under_any("a/vendor/", ["a/vendor/"])
        assert not under_any("a/vendors/", ["a/vendor/"])
        assert not under_any("b/vendor/", ["a/vendor/"])


class TestCloneProbeGlobs:
    def test_the_deeper_clone_places_of_every_manager(self) -> None:
        assert clone_probe_globs() == ("ruby/*/bundler/gems/*/.git",)
