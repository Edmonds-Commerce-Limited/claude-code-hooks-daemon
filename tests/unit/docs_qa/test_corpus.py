"""Tests for ``docs_qa.corpus`` (Plan 00284, Task 3.1a)."""

import json
import logging
import os
import subprocess
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.constants.layout import CORE_VENDORED_BUILD_DIR_NAMES
from claude_code_hooks_daemon.constants.paths import ProjectPath
from claude_code_hooks_daemon.docs_qa import corpus as corpus_module
from claude_code_hooks_daemon.docs_qa.corpus import (
    _CACHE_SCHEMA_VERSION,
    COMMON_VENDORED_BUILD_DIR_NAMES,
    OWN_EXCLUDED_DIR_NAMES,
    DocCorpus,
    DocRecord,
    QuoteRef,
    build_and_save_corpus,
    dir_matches_scope_exclude,
    extract_link_targets,
    is_in_scope,
    is_module_doc_path,
    iter_corpus_paths,
    iter_markdown_paths,
    load_cached_corpus,
    load_edit_corpus,
    load_or_cold_corpus,
    refresh_own_record,
    revalidate_corpus,
    walk_into,
)
from claude_code_hooks_daemon.docs_qa.policy import (
    DocumentationPolicy,
    DocumentationQaPolicy,
    DocumentationTreesPolicy,
)
from claude_code_hooks_daemon.utils.vendor_paths import VendorScope
from tests.logger_records import records_from
from tests.support.git_fixtures import git_setup_timeout

_CORPUS_LOGGER = "claude_code_hooks_daemon.docs_qa.corpus"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        check=True,
        timeout=git_setup_timeout(),
    )


def _init_repo(root: Path) -> None:
    """A committable git repo at ``root`` -- shared by every test that needs
    ``git ls-files`` to answer for real (Plan 00466 N9)."""
    _git(root, "init")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "T")


def _scaffold(root: Path) -> None:
    (root / "CLAUDE").mkdir(parents=True)
    (root / "CLAUDE" / "Foo.md").write_text("# Foo\n\n[link](Bar.md)\n")
    (root / "CLAUDE" / "Plan").mkdir()
    (root / "CLAUDE" / "Plan" / "Completed").mkdir()
    (root / "CLAUDE" / "Plan" / "Completed" / "OLD.md").write_text("# old\n")
    (root / "CLAUDE" / "Plan" / "Cancelled").mkdir()
    (root / "CLAUDE" / "Plan" / "Cancelled" / "GONE.md").write_text("# gone\n")
    (root / "docs").mkdir()
    (root / "docs" / "Guide.md").write_text("# Guide\n")
    (root / ".claude" / "rules").mkdir(parents=True)
    (root / ".claude" / "rules" / "one.md").write_text("---\npaths: ['*']\n---\nrule\n")
    (root / ".claude" / "skills").mkdir(parents=True)
    (root / ".claude" / "skills" / "SKILL.md").write_text("skill\n")
    (root / ".claude" / "agents").mkdir(parents=True)
    (root / ".claude" / "agents" / "agent.md").write_text("agent\n")
    (root / "README.md").write_text("# root readme\n")
    (root / "CHANGELOG.md").write_text("# changelog\n")
    (root / "RELEASES").mkdir()
    (root / "RELEASES" / "v1.md").write_text("# v1\n")
    (root / "src").mkdir()  # not a .md scope dir
    (root / "src" / "notes.md").write_text("# not in scope\n")


class TestExtractLinkTargets:
    def test_extracts_plain_markdown_links(self) -> None:
        text = "See [the guide](docs/Guide.md) and [other](../CLAUDE/Foo.md)."
        assert extract_link_targets(text) == ["docs/Guide.md", "../CLAUDE/Foo.md"]

    def test_skips_links_inside_fenced_code_blocks(self) -> None:
        text = "prose\n```\n[fenced](nope.md)\n```\nreal [ok](Bar.md)\n"
        assert extract_link_targets(text) == ["Bar.md"]

    def test_ignores_backticked_prose_paths(self) -> None:
        text = "See `src/foo.py` for details, not a link."
        assert extract_link_targets(text) == []

    def test_no_links_returns_empty_list(self) -> None:
        assert extract_link_targets("just prose, no links here") == []


class TestIsInScope:
    def test_agent_tree_md_is_in_scope(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        assert is_in_scope(tmp_path / "CLAUDE" / "Foo.md", tmp_path, DocumentationPolicy())

    def test_human_tree_md_is_in_scope(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        assert is_in_scope(tmp_path / "docs" / "Guide.md", tmp_path, DocumentationPolicy())

    def test_root_level_md_is_in_scope(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        assert is_in_scope(tmp_path / "README.md", tmp_path, DocumentationPolicy())

    def test_rules_skills_agents_are_in_scope(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        policy = DocumentationPolicy()
        assert is_in_scope(tmp_path / ".claude" / "rules" / "one.md", tmp_path, policy)
        assert is_in_scope(tmp_path / ".claude" / "skills" / "SKILL.md", tmp_path, policy)
        assert is_in_scope(tmp_path / ".claude" / "agents" / "agent.md", tmp_path, policy)

    def test_changelog_is_excluded(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        assert not is_in_scope(tmp_path / "CHANGELOG.md", tmp_path, DocumentationPolicy())

    def test_releases_dir_is_excluded(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        assert not is_in_scope(tmp_path / "RELEASES" / "v1.md", tmp_path, DocumentationPolicy())

    def test_plan_archive_dirs_are_excluded(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        policy = DocumentationPolicy()
        assert not is_in_scope(
            tmp_path / "CLAUDE" / "Plan" / "Completed" / "OLD.md", tmp_path, policy
        )
        assert not is_in_scope(
            tmp_path / "CLAUDE" / "Plan" / "Cancelled" / "GONE.md", tmp_path, policy
        )

    def test_a_configured_plan_dir_and_archive_name_are_honoured(self, tmp_path: Path) -> None:
        """Plan 00419 N2: the archive exclusion was hardcoded to
        ``CLAUDE/Plan/Completed``, so a project that configured either name
        had its live plans excluded and its real archive indexed."""
        from claude_code_hooks_daemon.plan_links import PlanTreeLayout

        _scaffold(tmp_path)
        (tmp_path / "docs" / "plans" / "Done").mkdir(parents=True)
        (tmp_path / "docs" / "plans" / "Done" / "OLD.md").write_text("# old\n")
        policy = DocumentationPolicy(
            plan_tree=PlanTreeLayout(plan_dir="docs/plans", archive_dirs=("Done",))
        )

        assert not is_in_scope(tmp_path / "docs" / "plans" / "Done" / "OLD.md", tmp_path, policy)
        assert is_in_scope(tmp_path / "CLAUDE" / "Plan" / "Completed" / "OLD.md", tmp_path, policy)

    def test_vendored_build_dirs_inside_human_tree_are_excluded(self, tmp_path: Path) -> None:
        """F3 (Plan 00287): a client whose ``docs/`` is a site root
        (Docusaurus etc.) has its OWN node_modules/build/dist -- these must
        not be indexed as documentation."""
        _scaffold(tmp_path)
        policy = DocumentationPolicy()
        for heavy_dir in (
            "node_modules",
            "dist",
            "build",
            "target",
            ".venv",
            ".next",
            "third_party",
            # Plan 00288 Task 3.2: newly-accepted core deltas (measurement §3).
            ".build",
            "venv",
            "coverage",
        ):
            assert not is_in_scope(tmp_path / "docs" / heavy_dir / "README.md", tmp_path, policy)

    def test_common_vendored_build_dir_names_is_the_core_alias(self) -> None:
        """Plan 00288 Task 3.2: corpus's verdict is ACCEPT-all with zero
        domain extras, so the public name is a straight re-export of the
        canonical core -- no separate membership to drift out of sync."""
        assert COMMON_VENDORED_BUILD_DIR_NAMES == CORE_VENDORED_BUILD_DIR_NAMES

    def test_a_declared_vendor_dir_is_excluded(self, tmp_path: Path) -> None:
        """Plan 00331: `layout.vendor_dirs` shipped declarable and inert.

        The client case: an ansible-galaxy role tree is third-party code, but
        `roles` is not in the canonical set and cannot be added to it (its
        inclusion criterion admits only names no consumer could ever be wrong
        to skip). The CONFIG axis exists for exactly this, and did nothing.
        """
        _scaffold(tmp_path)
        policy = DocumentationPolicy(
            vendor_scopes=(VendorScope(vendor_dirs=CORE_VENDORED_BUILD_DIR_NAMES | {"roles"}),)
        )
        assert not is_in_scope(
            tmp_path / "docs" / "roles" / "vault" / "README.md", tmp_path, policy
        )

    def test_a_declaration_does_not_displace_the_canonical_set(self, tmp_path: Path) -> None:
        """Additive is the default mode, so the built-ins must survive it."""
        _scaffold(tmp_path)
        policy = DocumentationPolicy(
            vendor_scopes=(VendorScope(vendor_dirs=CORE_VENDORED_BUILD_DIR_NAMES | {"roles"}),)
        )
        assert not is_in_scope(tmp_path / "docs" / "node_modules" / "README.md", tmp_path, policy)

    def test_an_undeclared_dir_of_that_name_stays_in_scope(self, tmp_path: Path) -> None:
        """The exclusion must come from the DECLARATION, not from the name.

        Without this the previous two tests would still pass if `roles` were
        quietly added to the canonical set -- which is the Non-Goal.
        """
        _scaffold(tmp_path)
        assert is_in_scope(
            tmp_path / "docs" / "roles" / "vault" / "README.md", tmp_path, DocumentationPolicy()
        )

    def test_iter_corpus_paths_never_returns_a_declared_vendor_dir(self, tmp_path: Path) -> None:
        """`is_in_scope` is the primitive; the sweep is what a human sees."""
        _scaffold(tmp_path)
        role_doc = tmp_path / "docs" / "roles" / "vault" / "README.md"
        role_doc.parent.mkdir(parents=True)
        role_doc.write_text("# vendored role\n")
        policy = DocumentationPolicy(
            vendor_scopes=(VendorScope(vendor_dirs=CORE_VENDORED_BUILD_DIR_NAMES | {"roles"}),)
        )
        assert role_doc not in iter_corpus_paths(tmp_path, policy)
        assert role_doc in iter_corpus_paths(tmp_path, DocumentationPolicy())

    def test_a_vendor_exception_is_back_in_scope(self, tmp_path: Path) -> None:
        """Plan 00331 Phase 3: a first-party library inside a vendored tree.

        Declaring the tree vendored must not hide a library the project
        maintains in place -- that is documentation they own and want checked.
        """
        _scaffold(tmp_path)
        policy = DocumentationPolicy(
            vendor_scopes=(
                VendorScope(
                    vendor_dirs=CORE_VENDORED_BUILD_DIR_NAMES | {"roles"},
                    vendor_exceptions=("docs/roles/ours/**",),
                ),
            )
        )
        assert is_in_scope(tmp_path / "docs" / "roles" / "ours" / "README.md", tmp_path, policy)

    def test_a_sibling_of_the_exception_stays_excluded(self, tmp_path: Path) -> None:
        """The carve-out must be surgical, not switch the vendor dir off."""
        _scaffold(tmp_path)
        policy = DocumentationPolicy(
            vendor_scopes=(
                VendorScope(
                    vendor_dirs=CORE_VENDORED_BUILD_DIR_NAMES | {"roles"},
                    vendor_exceptions=("docs/roles/ours/**",),
                ),
            )
        )
        assert not is_in_scope(
            tmp_path / "docs" / "roles" / "theirs" / "README.md", tmp_path, policy
        )

    def test_unscoped_directory_is_excluded(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        assert not is_in_scope(tmp_path / "src" / "notes.md", tmp_path, DocumentationPolicy())

    def test_non_markdown_file_is_excluded(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        (tmp_path / "CLAUDE" / "notes.txt").write_text("x")
        assert not is_in_scope(tmp_path / "CLAUDE" / "notes.txt", tmp_path, DocumentationPolicy())

    def test_module_doc_outside_every_tracked_tree_is_still_module_scoped(
        self, tmp_path: Path
    ) -> None:
        """The live scope gap this test guards: ``src/CLAUDE.md`` is not
        agent tree, human tree, or a satellite dir, so ``is_in_scope`` is
        (correctly) False for it -- but ``is_module_doc_path`` must be True,
        since module-doc-budget exists specifically to police files exactly
        like this one."""
        assert not is_in_scope(tmp_path / "src" / "CLAUDE.md", tmp_path, DocumentationPolicy())
        assert is_module_doc_path("src/CLAUDE.md", "CLAUDE")

    def test_scope_excluded_glob_is_excluded(self, tmp_path: Path) -> None:
        """A ``scope_exclude_globs`` match is invisible to the corpus
        entirely (Plan 00289) -- unlike ``grandfather_allowlist``, which
        still indexes the file and merely caps its severity."""
        (tmp_path / "CLAUDE" / "UPGRADES" / "v2" / "v2.0-to-v2.1").mkdir(parents=True)
        policy = DocumentationPolicy(
            qa=DocumentationQaPolicy(scope_exclude_globs=("CLAUDE/UPGRADES/v[0-9]*/**",))
        )
        assert not is_in_scope(
            tmp_path / "CLAUDE" / "UPGRADES" / "v2" / "v2.0-to-v2.1" / "README.md",
            tmp_path,
            policy,
        )

    def test_scope_exclude_globs_matches_by_basename_too(self, tmp_path: Path) -> None:
        """A slash-less pattern (e.g. ``PLAN-v[0-9]*.md``) targets the
        FILENAME's own shape, not any directory segment sharing the same
        substring -- so it must be checked against the basename, not just
        the full path (a naive full-path-only fnmatch would never match a
        slash-less pattern against a nested file at all)."""
        (tmp_path / "CLAUDE" / "Plan" / "00100-venv-ssot").mkdir(parents=True)
        policy = DocumentationPolicy(
            qa=DocumentationQaPolicy(scope_exclude_globs=("PLAN-v[0-9]*.md",))
        )
        assert not is_in_scope(
            tmp_path / "CLAUDE" / "Plan" / "00100-venv-ssot" / "PLAN-v1.md", tmp_path, policy
        )
        # A live PLAN.md in the same directory is unaffected.
        assert is_in_scope(
            tmp_path / "CLAUDE" / "Plan" / "00100-venv-ssot" / "PLAN.md", tmp_path, policy
        )

    def test_scope_exclude_globs_does_not_exclude_sibling_live_dirs(self, tmp_path: Path) -> None:
        """A frozen ``v2/**``/``v3/**`` exclusion must not swallow the LIVE
        siblings under the same ``CLAUDE/UPGRADES/`` parent (README,
        ``upgrade-template/``, ``UNRELEASED/``, ``truth-changes/``,
        ``config-changes/``)."""
        (tmp_path / "CLAUDE" / "UPGRADES").mkdir(parents=True)
        policy = DocumentationPolicy(
            qa=DocumentationQaPolicy(scope_exclude_globs=("CLAUDE/UPGRADES/v[0-9]*/**",))
        )
        assert is_in_scope(tmp_path / "CLAUDE" / "UPGRADES" / "README.md", tmp_path, policy)

    def test_respects_configured_tree_names(self, tmp_path: Path) -> None:
        (tmp_path / "AgentDocs").mkdir()
        (tmp_path / "AgentDocs" / "X.md").write_text("x")
        policy = DocumentationPolicy(
            trees=DocumentationTreesPolicy(agent="AgentDocs", human="HumanDocs")
        )
        assert is_in_scope(tmp_path / "AgentDocs" / "X.md", tmp_path, policy)


class TestIsModuleDocPath:
    def test_repo_root_claude_md_is_not_module_scoped(self) -> None:
        assert not is_module_doc_path("CLAUDE.md", "CLAUDE")

    def test_agent_tree_root_claude_md_is_not_module_scoped(self) -> None:
        assert not is_module_doc_path("CLAUDE/CLAUDE.md", "CLAUDE")

    def test_non_claude_md_filename_is_not_module_scoped(self) -> None:
        assert not is_module_doc_path("src/Other.md", "CLAUDE")

    def test_nested_claude_md_anywhere_is_module_scoped(self) -> None:
        assert is_module_doc_path("src/foo/CLAUDE.md", "CLAUDE")
        assert is_module_doc_path(".claude/ccy/CLAUDE.md", "CLAUDE")
        assert is_module_doc_path("CLAUDE/strategies/tdd/CLAUDE.md", "CLAUDE")

    def test_path_equal_to_project_root_is_excluded(self, tmp_path: Path) -> None:
        # An edge case where the "path" resolves to empty relative parts —
        # only reachable when project_root itself carries a .md suffix.
        weird_root = tmp_path / "weird.md"
        weird_root.mkdir()
        assert not is_in_scope(weird_root, weird_root, DocumentationPolicy())

    def test_path_outside_project_root_is_excluded(self, tmp_path: Path) -> None:
        other_root = tmp_path / "elsewhere"
        outside_file = other_root / "CLAUDE" / "Foo.md"
        outside_file.parent.mkdir(parents=True)
        outside_file.write_text("x")
        project_root = tmp_path / "project"
        project_root.mkdir()
        assert not is_in_scope(outside_file, project_root, DocumentationPolicy())


class TestIterCorpusPaths:
    def test_finds_every_in_scope_file_and_none_excluded(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        paths = iter_corpus_paths(tmp_path, DocumentationPolicy())
        rel = {str(p.relative_to(tmp_path)) for p in paths}
        assert "CLAUDE/Foo.md" in rel
        assert "docs/Guide.md" in rel
        assert "README.md" in rel
        assert ".claude/rules/one.md" in rel
        assert ".claude/skills/SKILL.md" in rel
        assert ".claude/agents/agent.md" in rel
        assert "CHANGELOG.md" not in rel
        assert "RELEASES/v1.md" not in rel
        assert "CLAUDE/Plan/Completed/OLD.md" not in rel
        assert "CLAUDE/Plan/Cancelled/GONE.md" not in rel
        assert "src/notes.md" not in rel

    def test_skips_a_directory_that_merely_matches_the_md_glob(self, tmp_path: Path) -> None:
        (tmp_path / "weird.md").mkdir()  # a directory, not a file
        paths = iter_corpus_paths(tmp_path, DocumentationPolicy())
        assert tmp_path / "weird.md" not in paths

    def test_missing_configured_trees_are_skipped_without_error(self, tmp_path: Path) -> None:
        # Neither tmp_path/CLAUDE nor tmp_path/docs exists.
        assert iter_corpus_paths(tmp_path, DocumentationPolicy()) == []

    def test_missing_satellite_dirs_are_skipped_without_error(self, tmp_path: Path) -> None:
        (tmp_path / "CLAUDE").mkdir()
        (tmp_path / "CLAUDE" / "Foo.md").write_text("# foo\n")
        # No .claude/ directory at all.
        paths = iter_corpus_paths(tmp_path, DocumentationPolicy())
        assert paths == [tmp_path / "CLAUDE" / "Foo.md"]


class TestIterCorpusPathsGitIgnore:
    """Plan 00466 N9: the corpus must judge ``git``'s view of the tree, not
    the raw filesystem -- a gitignored Claude Code plugin install
    (``.claude/ccy/plugins/...``) must never surface as a corpus document."""

    def test_gitignored_markdown_is_not_returned(self, tmp_path: Path) -> None:
        _init_repo(tmp_path)
        (tmp_path / "CLAUDE").mkdir()
        (tmp_path / "CLAUDE" / "Tracked.md").write_text("# tracked\n")
        _git(tmp_path, "add", "-A")
        _git(tmp_path, "commit", "-m", "initial")
        (tmp_path / ".gitignore").write_text("CLAUDE/Vendored.md\n")
        (tmp_path / "CLAUDE" / "Vendored.md").write_text("# vendored\n")

        rel = {
            str(p.relative_to(tmp_path)) for p in iter_corpus_paths(tmp_path, DocumentationPolicy())
        }

        assert "CLAUDE/Tracked.md" in rel
        assert "CLAUDE/Vendored.md" not in rel

    def test_tracked_markdown_is_still_returned(self, tmp_path: Path) -> None:
        _init_repo(tmp_path)
        (tmp_path / "CLAUDE").mkdir()
        (tmp_path / "CLAUDE" / "Tracked.md").write_text("# tracked\n")
        _git(tmp_path, "add", "-A")
        _git(tmp_path, "commit", "-m", "initial")

        rel = {
            str(p.relative_to(tmp_path)) for p in iter_corpus_paths(tmp_path, DocumentationPolicy())
        }

        assert "CLAUDE/Tracked.md" in rel

    def test_untracked_but_not_ignored_markdown_is_still_returned(self, tmp_path: Path) -> None:
        _init_repo(tmp_path)
        (tmp_path / ".gitkeep").write_text("")
        _git(tmp_path, "add", "-A")
        _git(tmp_path, "commit", "-m", "initial")
        (tmp_path / "CLAUDE").mkdir()
        (tmp_path / "CLAUDE" / "New.md").write_text("# new, unstaged\n")

        rel = {
            str(p.relative_to(tmp_path)) for p in iter_corpus_paths(tmp_path, DocumentationPolicy())
        }

        assert "CLAUDE/New.md" in rel

    def test_outside_a_git_repo_falls_back_to_the_unfiltered_walk(self, tmp_path: Path) -> None:
        (tmp_path / "CLAUDE").mkdir()
        (tmp_path / "CLAUDE" / "Foo.md").write_text("# foo\n")

        rel = {
            str(p.relative_to(tmp_path)) for p in iter_corpus_paths(tmp_path, DocumentationPolicy())
        }

        assert "CLAUDE/Foo.md" in rel

    def test_outside_a_git_repo_protected_file_is_still_excluded(self, tmp_path: Path) -> None:
        """Plan 00412: closing the non-git fallback residual."""
        from claude_code_hooks_daemon.utils import secret_file_matching as sfm

        both_edges_pattern = next(p for p in sfm.DEFAULT_PROTECTED_PATTERNS if p.count("*") == 2)
        protected_name = f"{both_edges_pattern.replace('*', 'x')}.md"

        (tmp_path / "CLAUDE").mkdir()
        (tmp_path / "CLAUDE" / "Foo.md").write_text("# foo\n")
        (tmp_path / "CLAUDE" / protected_name).write_text("protected content")

        rel = {
            str(p.relative_to(tmp_path)) for p in iter_corpus_paths(tmp_path, DocumentationPolicy())
        }

        assert "CLAUDE/Foo.md" in rel
        assert f"CLAUDE/{protected_name}" not in rel


class TestBuildAndSaveCorpus:
    def test_builds_records_for_every_in_scope_file(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        corpus = build_and_save_corpus(tmp_path, DocumentationPolicy(), index_path)
        assert corpus.cold is False
        assert "CLAUDE/Foo.md" in corpus.documents
        record = corpus.documents["CLAUDE/Foo.md"]
        assert record.links == ("Bar.md",)

    def test_writes_index_atomically_and_it_is_reloadable(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        build_and_save_corpus(tmp_path, DocumentationPolicy(), index_path)
        assert index_path.is_file()
        assert not index_path.with_suffix(".json.tmp").exists()
        payload = json.loads(index_path.read_text())
        assert "documents" in payload

        reloaded = load_cached_corpus(tmp_path, index_path)
        assert reloaded is not None
        assert set(reloaded.documents.keys()) == {
            "CLAUDE/Foo.md",
            "docs/Guide.md",
            "README.md",
            ".claude/rules/one.md",
            ".claude/skills/SKILL.md",
            ".claude/agents/agent.md",
        }

    def test_reuses_unchanged_entries_by_mtime_and_size(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        first = build_and_save_corpus(tmp_path, DocumentationPolicy(), index_path)
        second = build_and_save_corpus(tmp_path, DocumentationPolicy(), index_path)
        assert first.documents["CLAUDE/Foo.md"] == second.documents["CLAUDE/Foo.md"]

    def test_picks_up_content_changes_via_mtime_and_size(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        build_and_save_corpus(tmp_path, DocumentationPolicy(), index_path)
        (tmp_path / "CLAUDE" / "Foo.md").write_text("# Foo\n\n[new](Baz.md)\n\nextra padding\n")
        second = build_and_save_corpus(tmp_path, DocumentationPolicy(), index_path)
        assert second.documents["CLAUDE/Foo.md"].links == ("Baz.md",)

    def test_handles_non_utf8_file_without_crashing(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        (tmp_path / "CLAUDE" / "Binaryish.md").write_bytes(b"\xff\xfe\x00\x01not valid utf8")
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        corpus = build_and_save_corpus(tmp_path, DocumentationPolicy(), index_path)
        assert corpus.documents["CLAUDE/Binaryish.md"].links == ()

    def test_drops_removed_files_from_the_index(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        build_and_save_corpus(tmp_path, DocumentationPolicy(), index_path)
        (tmp_path / "docs" / "Guide.md").unlink()
        second = build_and_save_corpus(tmp_path, DocumentationPolicy(), index_path)
        assert "docs/Guide.md" not in second.documents

    def test_a_file_removed_after_enumeration_is_dropped_not_raised(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A git merge moving a plan folder runs concurrently with a post-merge
        # handler: the file is listed, then gone before its stat.
        _scaffold(tmp_path)
        vanished = tmp_path / "CLAUDE" / "Vanished.md"
        listed = [*corpus_module.iter_corpus_paths(tmp_path, DocumentationPolicy()), vanished]
        monkeypatch.setattr(corpus_module, "iter_corpus_paths", lambda _root, _policy: listed)
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"

        corpus = build_and_save_corpus(tmp_path, DocumentationPolicy(), index_path)

        assert "CLAUDE/Vanished.md" not in corpus.documents
        assert "CLAUDE/Foo.md" in corpus.documents

    def test_a_file_unreadable_after_its_stat_keeps_an_empty_record_not_raised(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Same shape as revalidate_corpus: identity kept, derived fields dropped.
        _scaffold(tmp_path)
        target = tmp_path / "CLAUDE" / "Foo.md"
        real_read_text = Path.read_text

        def read_text(self: Path, *args: Any, **kwargs: Any) -> str:
            if self == target:
                raise FileNotFoundError(str(self))
            return real_read_text(self, *args, **kwargs)

        monkeypatch.setattr(Path, "read_text", read_text)
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"

        corpus = build_and_save_corpus(tmp_path, DocumentationPolicy(), index_path)

        assert corpus.documents["CLAUDE/Foo.md"].links == ()
        assert "docs/Guide.md" in corpus.documents


class TestCacheSchemaVersioning:
    def test_index_payload_carries_the_current_schema_version(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        build_and_save_corpus(tmp_path, DocumentationPolicy(), index_path)
        payload = json.loads(index_path.read_text())
        assert payload["schema_version"] == _CACHE_SCHEMA_VERSION

    def test_cache_missing_schema_version_is_rejected(self, tmp_path: Path) -> None:
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        index_path.parent.mkdir(parents=True)
        index_path.write_text(json.dumps({"documents": {}}))
        assert load_cached_corpus(tmp_path, index_path) is None

    def test_cache_with_mismatched_schema_version_is_rejected(self, tmp_path: Path) -> None:
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        index_path.parent.mkdir(parents=True)
        index_path.write_text(
            json.dumps({"schema_version": _CACHE_SCHEMA_VERSION - 1, "documents": {}})
        )
        assert load_cached_corpus(tmp_path, index_path) is None

    def test_cache_with_no_schema_version_forces_a_full_rebuild_not_reuse(
        self, tmp_path: Path
    ) -> None:
        """A pre-3.1h cache has no ``schema_version`` key at all. Even when a
        record's mtime+size line up exactly with the file on disk, that
        record must NOT be reused -- it may be missing fields (``quotes``,
        ``block_hashes``) a newer check now depends on. This is the bug the
        schema version fixes: reuse-by-mtime alone cannot see a field it
        does not know to look for."""
        _scaffold(tmp_path)
        foo_path = tmp_path / "CLAUDE" / "Foo.md"
        stat = foo_path.stat()
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        index_path.parent.mkdir(parents=True)
        # Old-shape payload: correct mtime/size (so a naive reuse-check would
        # accept it) but a deliberately wrong "links" value that must not
        # survive into the rebuilt corpus, and no schema_version at all.
        index_path.write_text(
            json.dumps(
                {
                    "documents": {
                        "CLAUDE/Foo.md": {
                            "mtime_ns": stat.st_mtime_ns,
                            "size": stat.st_size,
                            "links": ["stale-value-must-not-be-reused.md"],
                        }
                    }
                }
            )
        )
        corpus = build_and_save_corpus(tmp_path, DocumentationPolicy(), index_path)
        assert corpus.documents["CLAUDE/Foo.md"].links == ("Bar.md",)

    def test_cache_with_current_schema_version_still_reuses_unchanged_entries(
        self, tmp_path: Path
    ) -> None:
        _scaffold(tmp_path)
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        first = build_and_save_corpus(tmp_path, DocumentationPolicy(), index_path)
        payload = json.loads(index_path.read_text())
        assert payload["schema_version"] == _CACHE_SCHEMA_VERSION
        second = build_and_save_corpus(tmp_path, DocumentationPolicy(), index_path)
        assert first.documents["CLAUDE/Foo.md"] == second.documents["CLAUDE/Foo.md"]


class TestLoadCachedCorpus:
    def test_missing_index_returns_none(self, tmp_path: Path) -> None:
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        assert load_cached_corpus(tmp_path, index_path) is None

    def test_corrupt_index_returns_none(self, tmp_path: Path) -> None:
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        index_path.parent.mkdir(parents=True)
        index_path.write_text("not json{{{")
        assert load_cached_corpus(tmp_path, index_path) is None

    def test_documents_not_a_dict_returns_none(self, tmp_path: Path) -> None:
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        index_path.parent.mkdir(parents=True)
        index_path.write_text(json.dumps({"documents": "not-a-dict"}))
        assert load_cached_corpus(tmp_path, index_path) is None

    def test_malformed_entry_returns_none(self, tmp_path: Path) -> None:
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        index_path.parent.mkdir(parents=True)
        index_path.write_text(json.dumps({"documents": {"a.md": {"mtime_ns": 1}}}))
        assert load_cached_corpus(tmp_path, index_path) is None


class TestLoadOrColdCorpus:
    def test_missing_index_is_cold_and_empty(self, tmp_path: Path) -> None:
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        corpus = load_or_cold_corpus(tmp_path, index_path)
        assert corpus.cold is True
        assert corpus.documents == {}

    def test_valid_index_is_not_cold(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        build_and_save_corpus(tmp_path, DocumentationPolicy(), index_path)
        corpus = load_or_cold_corpus(tmp_path, index_path)
        assert corpus.cold is False
        assert "CLAUDE/Foo.md" in corpus.documents


class TestDocCorpusHelpers:
    def test_document_paths_are_sorted(self, tmp_path: Path) -> None:
        corpus = DocCorpus(
            project_root=tmp_path,
            documents={
                "b.md": DocRecord(rel_path="b.md", mtime_ns=1, size=1, links=()),
                "a.md": DocRecord(rel_path="a.md", mtime_ns=1, size=1, links=()),
            },
        )
        assert corpus.document_paths() == ("a.md", "b.md")


class TestQuoteExtractionAndReverseIndex:
    def test_build_extracts_quote_refs(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        (tmp_path / "CLAUDE" / "Foo.md").write_text(
            "# Foo\n\n<!-- ssot-quote: CLAUDE/Bar.md#anchor -->\n"
            + ("word " * 20)
            + "\n<!-- /ssot-quote -->\n"
        )
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        corpus = build_and_save_corpus(tmp_path, DocumentationPolicy(), index_path)
        record = corpus.documents["CLAUDE/Foo.md"]
        assert record.quotes == (QuoteRef(source_path="CLAUDE/Bar.md", anchor="anchor"),)

    def test_quote_refs_round_trip_through_the_cache(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        (tmp_path / "CLAUDE" / "Foo.md").write_text(
            "# Foo\n\n<!-- ssot-quote: CLAUDE/Bar.md#anchor -->\nbody\n<!-- /ssot-quote -->\n"
        )
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        build_and_save_corpus(tmp_path, DocumentationPolicy(), index_path)
        reloaded = load_cached_corpus(tmp_path, index_path)
        assert reloaded is not None
        assert reloaded.documents["CLAUDE/Foo.md"].quotes == (
            QuoteRef(source_path="CLAUDE/Bar.md", anchor="anchor"),
        )

    def test_no_quote_blocks_yields_empty_tuple(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        corpus = build_and_save_corpus(tmp_path, DocumentationPolicy(), index_path)
        assert corpus.documents["CLAUDE/Foo.md"].quotes == ()

    def test_current_schema_cache_without_quotes_key_defaults_to_empty(
        self, tmp_path: Path
    ) -> None:
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        index_path.parent.mkdir(parents=True)
        index_path.write_text(
            json.dumps(
                {
                    "schema_version": _CACHE_SCHEMA_VERSION,
                    "documents": {"a.md": {"mtime_ns": 1, "size": 1, "links": []}},
                }
            )
        )
        corpus = load_cached_corpus(tmp_path, index_path)
        assert corpus is not None
        assert corpus.documents["a.md"].quotes == ()

    def test_reverse_quote_index_finds_quoters(self, tmp_path: Path) -> None:
        corpus = DocCorpus(
            project_root=tmp_path,
            documents={
                "A.md": DocRecord(
                    rel_path="A.md",
                    mtime_ns=1,
                    size=1,
                    links=(),
                    quotes=(QuoteRef(source_path="Source.md", anchor="x"),),
                ),
                "B.md": DocRecord(
                    rel_path="B.md",
                    mtime_ns=1,
                    size=1,
                    links=(),
                    quotes=(QuoteRef(source_path="Source.md", anchor="x"),),
                ),
                "C.md": DocRecord(
                    rel_path="C.md",
                    mtime_ns=1,
                    size=1,
                    links=(),
                    quotes=(QuoteRef(source_path="Other.md", anchor="y"),),
                ),
            },
        )
        quoters = corpus.quoters_of("Source.md", "x")
        assert quoters == ("A.md", "B.md")


_LONG_FENCE_BODY = "\n".join(
    f"echo 'line number {n} of a long fenced example block'" for n in range(6)
)


class TestStructuredBlockHashExtraction:
    def test_build_extracts_block_hashes(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        (tmp_path / "CLAUDE" / "Foo.md").write_text(f"# Foo\n\n```bash\n{_LONG_FENCE_BODY}\n```\n")
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        corpus = build_and_save_corpus(tmp_path, DocumentationPolicy(), index_path)
        record = corpus.documents["CLAUDE/Foo.md"]
        assert len(record.block_hashes) == 1

    def test_no_structured_blocks_yields_empty_tuple(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        corpus = build_and_save_corpus(tmp_path, DocumentationPolicy(), index_path)
        assert corpus.documents["CLAUDE/Foo.md"].block_hashes == ()

    def test_block_hashes_round_trip_through_the_cache(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        (tmp_path / "CLAUDE" / "Foo.md").write_text(f"# Foo\n\n```bash\n{_LONG_FENCE_BODY}\n```\n")
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        built = build_and_save_corpus(tmp_path, DocumentationPolicy(), index_path)
        reloaded = load_cached_corpus(tmp_path, index_path)
        assert reloaded is not None
        assert (
            reloaded.documents["CLAUDE/Foo.md"].block_hashes
            == built.documents["CLAUDE/Foo.md"].block_hashes
        )

    def test_current_schema_cache_without_block_hashes_key_defaults_to_empty(
        self, tmp_path: Path
    ) -> None:
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        index_path.parent.mkdir(parents=True)
        index_path.write_text(
            json.dumps(
                {
                    "schema_version": _CACHE_SCHEMA_VERSION,
                    "documents": {"a.md": {"mtime_ns": 1, "size": 1, "links": []}},
                }
            )
        )
        corpus = load_cached_corpus(tmp_path, index_path)
        assert corpus is not None
        assert corpus.documents["a.md"].block_hashes == ()

    def test_identical_blocks_in_two_documents_hash_identically(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        (tmp_path / "CLAUDE" / "Foo.md").write_text(f"# Foo\n\n```bash\n{_LONG_FENCE_BODY}\n```\n")
        (tmp_path / "docs" / "Guide.md").write_text(
            f"# Guide, different prose\n\n```bash\n{_LONG_FENCE_BODY}\n```\n"
        )
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        corpus = build_and_save_corpus(tmp_path, DocumentationPolicy(), index_path)
        assert (
            corpus.documents["CLAUDE/Foo.md"].block_hashes
            == corpus.documents["docs/Guide.md"].block_hashes
        )

    def test_reverse_quote_index_empty_when_no_quoters(self, tmp_path: Path) -> None:
        corpus = DocCorpus(project_root=tmp_path, documents={})
        assert corpus.quoters_of("Source.md", "x") == ()


class TestStructuredBlockLocations:
    """Task 3.3 T1: block spans persisted alongside block hashes."""

    def test_build_extracts_block_locations(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        (tmp_path / "CLAUDE" / "Foo.md").write_text(f"# Foo\n\n```bash\n{_LONG_FENCE_BODY}\n```\n")
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        corpus = build_and_save_corpus(tmp_path, DocumentationPolicy(), index_path)
        record = corpus.documents["CLAUDE/Foo.md"]
        assert len(record.block_locations) == 1
        assert record.block_locations[0].start_line == 3
        assert record.block_locations[0].block_hash == record.block_hashes[0]

    def test_no_structured_blocks_yields_empty_locations_tuple(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        corpus = build_and_save_corpus(tmp_path, DocumentationPolicy(), index_path)
        assert corpus.documents["CLAUDE/Foo.md"].block_locations == ()

    def test_block_locations_round_trip_through_the_cache(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        (tmp_path / "CLAUDE" / "Foo.md").write_text(f"# Foo\n\n```bash\n{_LONG_FENCE_BODY}\n```\n")
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        built = build_and_save_corpus(tmp_path, DocumentationPolicy(), index_path)
        reloaded = load_cached_corpus(tmp_path, index_path)
        assert reloaded is not None
        assert (
            reloaded.documents["CLAUDE/Foo.md"].block_locations
            == built.documents["CLAUDE/Foo.md"].block_locations
        )

    def test_current_schema_cache_without_block_locations_key_defaults_to_empty(
        self, tmp_path: Path
    ) -> None:
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        index_path.parent.mkdir(parents=True)
        index_path.write_text(
            json.dumps(
                {
                    "schema_version": _CACHE_SCHEMA_VERSION,
                    "documents": {"a.md": {"mtime_ns": 1, "size": 1, "links": []}},
                }
            )
        )
        corpus = load_cached_corpus(tmp_path, index_path)
        assert corpus is not None
        assert corpus.documents["a.md"].block_locations == ()

    def test_pre_v2_cache_without_block_locations_forces_a_full_rebuild(
        self, tmp_path: Path
    ) -> None:
        """A v1 cache carries ``block_hashes`` but no ``block_locations`` --
        even with matching mtime/size, it must not be reused as-is."""
        _scaffold(tmp_path)
        foo_path = tmp_path / "CLAUDE" / "Foo.md"
        foo_path.write_text(f"# Foo\n\n```bash\n{_LONG_FENCE_BODY}\n```\n")
        stat = foo_path.stat()
        index_path = tmp_path / "untracked" / "docs-qa" / "index.json"
        index_path.parent.mkdir(parents=True)
        index_path.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "documents": {
                        "CLAUDE/Foo.md": {
                            "mtime_ns": stat.st_mtime_ns,
                            "size": stat.st_size,
                            "links": [],
                            "block_hashes": ["stale"],
                        }
                    },
                }
            )
        )
        corpus = build_and_save_corpus(tmp_path, DocumentationPolicy(), index_path)
        assert len(corpus.documents["CLAUDE/Foo.md"].block_locations) == 1
        assert corpus.documents["CLAUDE/Foo.md"].block_hashes[0] != "stale"


class TestWorktreeExclusion:
    """Task 3.3 T2: transient agent-worktree checkouts are never indexed."""

    def test_claude_worktrees_dir_is_excluded(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        worktree_doc = tmp_path / ".claude" / "worktrees" / "agent-x" / "CLAUDE" / "Foo.md"
        worktree_doc.parent.mkdir(parents=True)
        worktree_doc.write_text("# Foo copy\n")
        assert not is_in_scope(worktree_doc, tmp_path, DocumentationPolicy())

    def test_untracked_worktrees_dir_is_excluded(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        worktree_doc = tmp_path / "untracked" / "worktrees" / "agent-x" / "CLAUDE" / "Foo.md"
        worktree_doc.parent.mkdir(parents=True)
        worktree_doc.write_text("# Foo copy\n")
        assert not is_in_scope(worktree_doc, tmp_path, DocumentationPolicy())

    def test_iter_corpus_paths_never_returns_worktree_copies(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        worktree_doc = tmp_path / ".claude" / "worktrees" / "agent-x" / "CLAUDE" / "Foo.md"
        worktree_doc.parent.mkdir(parents=True)
        worktree_doc.write_text("# Foo copy\n")
        paths = iter_corpus_paths(tmp_path, DocumentationPolicy())
        assert worktree_doc not in paths

    def test_a_path_merely_containing_the_substring_worktrees_is_not_excluded(
        self, tmp_path: Path
    ) -> None:
        # Regression guard: exclusion is prefix-scoped, not a bare substring
        # match -- a real doc dir that happens to be named similarly must
        # not be swept up by accident.
        (tmp_path / "CLAUDE" / "myworktrees-notes").mkdir(parents=True)
        doc = tmp_path / "CLAUDE" / "myworktrees-notes" / "Real.md"
        doc.write_text("# real doc\n")
        assert is_in_scope(doc, tmp_path, DocumentationPolicy())


class TestVendoredDaemonInstallExclusion:
    """Task 3.6: a CLIENT project's vendored ``.claude/hooks-daemon/`` install
    contains a full copy of the daemon's own docs; scanning it reports the
    daemon's own module docs as the client's findings."""

    def test_claude_hooks_daemon_dir_is_excluded(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        vendored_doc = tmp_path / ".claude" / "hooks-daemon" / "CLAUDE" / "Foo.md"
        vendored_doc.parent.mkdir(parents=True)
        vendored_doc.write_text("# Foo copy\n")
        assert not is_in_scope(vendored_doc, tmp_path, DocumentationPolicy())

    def test_iter_corpus_paths_never_returns_vendored_daemon_copies(self, tmp_path: Path) -> None:
        _scaffold(tmp_path)
        vendored_doc = tmp_path / ".claude" / "hooks-daemon" / "CLAUDE" / "Foo.md"
        vendored_doc.parent.mkdir(parents=True)
        vendored_doc.write_text("# Foo copy\n")
        paths = iter_corpus_paths(tmp_path, DocumentationPolicy())
        assert vendored_doc not in paths

    def test_a_path_merely_containing_the_substring_hooks_daemon_is_not_excluded(
        self, tmp_path: Path
    ) -> None:
        # Regression guard: exclusion is prefix-scoped to ``.claude/hooks-daemon``
        # exactly -- a real doc dir that happens to be named similarly (or a
        # tracked source dir like ``src/.../skills/hooks-daemon`` in
        # self-install mode) must not be swept up by accident.
        (tmp_path / "CLAUDE" / "myhooks-daemon-notes").mkdir(parents=True)
        doc = tmp_path / "CLAUDE" / "myhooks-daemon-notes" / "Real.md"
        doc.write_text("# real doc\n")
        assert is_in_scope(doc, tmp_path, DocumentationPolicy())

    def test_self_install_mode_is_unaffected(self, tmp_path: Path) -> None:
        """Self-install mode (this repo) has no ``.claude/hooks-daemon/``
        vendored copy -- its own tracked docs under a real dir that merely
        CONTAINS "hooks-daemon" in its path (e.g. ``.claude/skills/hooks-daemon/``,
        which this exact repo ships) must stay in scope."""
        skill_doc = tmp_path / ".claude" / "skills" / "hooks-daemon" / "SKILL.md"
        skill_doc.parent.mkdir(parents=True)
        skill_doc.write_text("# skill doc\n")
        assert is_in_scope(skill_doc, tmp_path, DocumentationPolicy())


class TestRefreshOwnRecord:
    """Task 3.5: a lint of file X must never see a stale record for X itself.

    ``load_or_cold_corpus`` performs no staleness check at all -- these
    tests seed a corpus whose record for the file being linted was built
    from OLD content, then assert ``refresh_own_record`` replaces it with
    one reflecting the content actually passed in.
    """

    def test_replaces_a_stale_record_for_the_linted_file(self, tmp_path: Path) -> None:
        stale = DocRecord(rel_path="CLAUDE/X.md", mtime_ns=1, size=1, links=("stale-target.md",))
        corpus = DocCorpus(project_root=tmp_path, documents={"CLAUDE/X.md": stale})
        refreshed = refresh_own_record(
            corpus, tmp_path, tmp_path / "CLAUDE" / "X.md", "# X\n\n[fresh](fresh-target.md)\n"
        )
        assert refreshed.documents["CLAUDE/X.md"].links == ("fresh-target.md",)

    def test_inserts_a_record_when_none_existed_yet(self, tmp_path: Path) -> None:
        corpus = DocCorpus(project_root=tmp_path, documents={})
        refreshed = refresh_own_record(
            corpus, tmp_path, tmp_path / "CLAUDE" / "New.md", "# New\n\n[a](b.md)\n"
        )
        assert refreshed.documents["CLAUDE/New.md"].links == ("b.md",)

    def test_leaves_every_other_document_untouched(self, tmp_path: Path) -> None:
        partner = DocRecord(rel_path="CLAUDE/Y.md", mtime_ns=1, size=1, links=("kept.md",))
        corpus = DocCorpus(project_root=tmp_path, documents={"CLAUDE/Y.md": partner})
        refreshed = refresh_own_record(
            corpus, tmp_path, tmp_path / "CLAUDE" / "X.md", "# X\n\nno links\n"
        )
        assert refreshed.documents["CLAUDE/Y.md"] is partner

    def test_preserves_the_cold_flag(self, tmp_path: Path) -> None:
        cold_corpus = DocCorpus(project_root=tmp_path, documents={}, cold=True)
        refreshed = refresh_own_record(cold_corpus, tmp_path, tmp_path / "CLAUDE" / "X.md", "# X\n")
        assert refreshed.cold is True

    def test_refreshed_block_hashes_reflect_the_content_being_linted(self, tmp_path: Path) -> None:
        long_block = (
            "```bash\n"
            + "\n".join(f"echo 'line {n} of a block comfortably over the floor'" for n in range(6))
            + "\n```\n"
        )
        stale = DocRecord(rel_path="CLAUDE/X.md", mtime_ns=1, size=1, links=(), block_hashes=())
        corpus = DocCorpus(project_root=tmp_path, documents={"CLAUDE/X.md": stale})
        refreshed = refresh_own_record(
            corpus, tmp_path, tmp_path / "CLAUDE" / "X.md", f"# X\n\n{long_block}"
        )
        assert len(refreshed.documents["CLAUDE/X.md"].block_hashes) == 1


_STALENESS_FENCE = (
    "```bash\n"
    + "\n".join(f"echo 'line {n} of a block comfortably over the floor'" for n in range(6))
    + "\n```\n"
)


def _staleness_scaffold(root: Path, own_text: str, partner_text: str) -> Path:
    """Two in-scope docs plus a REAL on-disk index built from them.

    Deliberately goes through ``build_and_save_corpus`` rather than
    hand-building a ``DocRecord``: the defect these tests cover is that the
    EDIT path trusts what the real cache last wrote, so a hand-built stale
    entry could pass while the real load path stayed broken.
    """
    (root / "CLAUDE").mkdir(parents=True, exist_ok=True)
    (root / "CLAUDE" / "Own.md").write_text(own_text)
    (root / "CLAUDE" / "Partner.md").write_text(partner_text)
    index_path = root / "untracked" / "docs-qa" / "index.json"
    build_and_save_corpus(root, DocumentationPolicy(), index_path)
    return index_path


class TestRevalidateCorpus:
    """Plan 00354: ``load_or_cold_corpus`` returns the cache verbatim, so a
    COUNTERPART record can describe content that is no longer on disk.

    ``build_and_save_corpus`` already stats every file before reusing its
    entry; these tests pin the same guarantee for the EDIT-stage load, which
    is the path that had none.
    """

    def test_a_counterpart_that_lost_a_block_is_reparsed(self, tmp_path: Path) -> None:
        index_path = _staleness_scaffold(tmp_path, "# Own\n", f"# Partner\n\n{_STALENESS_FENCE}")
        (tmp_path / "CLAUDE" / "Partner.md").write_text("# Partner\n\nJust prose now, no block.\n")

        cached = load_or_cold_corpus(tmp_path, index_path)
        assert cached.documents["CLAUDE/Partner.md"].block_hashes  # the stale truth

        revalidated = revalidate_corpus(cached, tmp_path)
        assert revalidated.documents["CLAUDE/Partner.md"].block_hashes == ()
        assert revalidated.documents["CLAUDE/Partner.md"].block_locations == ()

    def test_a_counterpart_that_gained_a_block_is_reparsed(self, tmp_path: Path) -> None:
        index_path = _staleness_scaffold(tmp_path, "# Own\n", "# Partner\n\nProse only.\n")
        (tmp_path / "CLAUDE" / "Partner.md").write_text(f"# Partner\n\n{_STALENESS_FENCE}")

        cached = load_or_cold_corpus(tmp_path, index_path)
        assert cached.documents["CLAUDE/Partner.md"].block_hashes == ()  # the stale truth

        revalidated = revalidate_corpus(cached, tmp_path)
        assert len(revalidated.documents["CLAUDE/Partner.md"].block_hashes) == 1

    def test_a_deleted_counterpart_is_dropped(self, tmp_path: Path) -> None:
        index_path = _staleness_scaffold(tmp_path, "# Own\n", f"# Partner\n\n{_STALENESS_FENCE}")
        (tmp_path / "CLAUDE" / "Partner.md").unlink()

        revalidated = revalidate_corpus(load_or_cold_corpus(tmp_path, index_path), tmp_path)
        assert "CLAUDE/Partner.md" not in revalidated.documents
        assert "CLAUDE/Own.md" in revalidated.documents

    def test_an_unchanged_record_is_reused_not_reparsed(self, tmp_path: Path) -> None:
        """The cost guarantee: an untouched entry is passed through by
        identity, so a steady-state revalidation costs one ``stat`` per
        document and re-parses nothing."""
        index_path = _staleness_scaffold(tmp_path, "# Own\n", f"# Partner\n\n{_STALENESS_FENCE}")
        cached = load_or_cold_corpus(tmp_path, index_path)
        revalidated = revalidate_corpus(cached, tmp_path)
        for rel_path, record in cached.documents.items():
            assert revalidated.documents[rel_path] is record

    def test_a_changed_counterpart_also_refreshes_links_and_quotes(self, tmp_path: Path) -> None:
        """Every derived field is re-derived, not just the block hashes --
        ``quote-source-stale`` reads ``quotes`` from the same records."""
        index_path = _staleness_scaffold(tmp_path, "# Own\n", "# Partner\n\n[old](Old.md)\n")
        (tmp_path / "CLAUDE" / "Partner.md").write_text(
            "# Partner\n\n[new](New.md)\n\n"
            "<!-- ssot-quote: CLAUDE/Own.md#anchor -->\nbody\n<!-- /ssot-quote -->\n"
        )

        revalidated = revalidate_corpus(load_or_cold_corpus(tmp_path, index_path), tmp_path)
        partner = revalidated.documents["CLAUDE/Partner.md"]
        assert partner.links == ("New.md",)
        assert partner.quotes == (QuoteRef(source_path="CLAUDE/Own.md", anchor="anchor"),)

    def test_an_undecodable_counterpart_keeps_its_identity_without_derived_fields(
        self, tmp_path: Path
    ) -> None:
        """Mirrors ``build_and_save_corpus``'s own UnicodeDecodeError arm, so
        a file that becomes undecodable between sweeps is recorded the same
        way on both paths instead of the two disagreeing."""
        index_path = _staleness_scaffold(tmp_path, "# Own\n", f"# Partner\n\n{_STALENESS_FENCE}")
        (tmp_path / "CLAUDE" / "Partner.md").write_bytes(b"\xff\xfe not valid utf-8 \xff")

        revalidated = revalidate_corpus(load_or_cold_corpus(tmp_path, index_path), tmp_path)
        partner = revalidated.documents["CLAUDE/Partner.md"]
        assert partner.block_hashes == ()
        assert partner.links == ()
        assert partner.quotes == ()

    def test_a_cold_corpus_is_returned_unchanged(self, tmp_path: Path) -> None:
        cold = DocCorpus(project_root=tmp_path, documents={}, cold=True)
        assert revalidate_corpus(cold, tmp_path) is cold

    def test_dropping_an_unstattable_file_is_logged_at_info(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Plan 00364 Task 2.10.

        Dropping the record is right -- the corpus caches what is on disk and
        this file is not there. But the drop was logged at ``debug``, which
        is off at the default level, so an unexpected ``EACCES`` produced no
        trace anywhere: a document silently stops being checked and nothing
        says why. ``info`` keeps it findable without adding noise, because
        the branch only fires when a file really has gone.
        """
        index_path = _staleness_scaffold(tmp_path, "# Own\n", f"# Partner\n\n{_STALENESS_FENCE}")
        (tmp_path / "CLAUDE" / "Partner.md").unlink()

        with caplog.at_level(logging.INFO, logger="claude_code_hooks_daemon.docs_qa.corpus"):
            revalidate_corpus(load_or_cold_corpus(tmp_path, index_path), tmp_path)

        dropped = [r for r in caplog.records if "CLAUDE/Partner.md" in r.getMessage()]
        assert len(dropped) == 1
        assert dropped[0].levelno == logging.INFO

    def test_a_steady_state_revalidation_logs_nothing(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The reason INFO is affordable: the branch does not fire normally."""
        index_path = _staleness_scaffold(tmp_path, "# Own\n", f"# Partner\n\n{_STALENESS_FENCE}")

        with caplog.at_level(logging.INFO, logger=_CORPUS_LOGGER):
            revalidate_corpus(load_or_cold_corpus(tmp_path, index_path), tmp_path)

        assert records_from(caplog, _CORPUS_LOGGER) == []


class TestLoadEditCorpus:
    """The composed EDIT-stage entry point. The ORDER it fixes is
    load-bearing: revalidating AFTER ``refresh_own_record`` would re-read
    the edited file from disk and throw away the would-be content the EDIT
    stage exists to judge."""

    def test_counterparts_are_revalidated(self, tmp_path: Path) -> None:
        index_path = _staleness_scaffold(tmp_path, "# Own\n", f"# Partner\n\n{_STALENESS_FENCE}")
        (tmp_path / "CLAUDE" / "Partner.md").write_text("# Partner\n\nProse only now.\n")

        corpus = load_edit_corpus(tmp_path, index_path, tmp_path / "CLAUDE" / "Own.md", "# Own\n")
        assert corpus.documents["CLAUDE/Partner.md"].block_hashes == ()

    def test_own_record_reflects_the_would_be_content_not_disk(self, tmp_path: Path) -> None:
        """A ``Write``/``Edit`` is judged BEFORE it lands, so the file on
        disk still holds the old content. Revalidation must not overwrite
        the pending content with it."""
        index_path = _staleness_scaffold(tmp_path, "# Own\n", "# Partner\n\nProse.\n")
        would_be = f"# Own\n\n{_STALENESS_FENCE}"

        corpus = load_edit_corpus(tmp_path, index_path, tmp_path / "CLAUDE" / "Own.md", would_be)
        assert len(corpus.documents["CLAUDE/Own.md"].block_hashes) == 1
        assert (tmp_path / "CLAUDE" / "Own.md").read_text() == "# Own\n"

    def test_a_missing_index_still_yields_a_cold_corpus_with_the_own_record(
        self, tmp_path: Path
    ) -> None:
        (tmp_path / "CLAUDE").mkdir()
        corpus = load_edit_corpus(
            tmp_path,
            tmp_path / "untracked" / "docs-qa" / "index.json",
            tmp_path / "CLAUDE" / "New.md",
            "# New\n\n[a](b.md)\n",
        )
        assert corpus.cold is True
        assert corpus.documents["CLAUDE/New.md"].links == ("b.md",)


class TestWalkInto:
    """The prune decision every check that walks the tree ITSELF has to make.

    ``module-doc-budget`` and ``source-tree-markdown`` both walk from the
    project root rather than reading the corpus, so both need the same answer
    to "descend into this directory?". They carried a near-identical private
    copy each, and the v3.62.1 bundle had to apply finding I3's fix to both —
    the standard warning that the next fix will land on one and miss the
    other. The two differ only in an extra prune the caller supplies, which is
    what ``also_prune`` is for.
    """

    _WILDCARD_EXCEPTION = ("**/ours/**",)

    def _scopes(self) -> tuple[VendorScope, ...]:
        return (
            VendorScope(
                vendor_dirs=frozenset({"node_modules"}),
                vendor_exceptions=self._WILDCARD_EXCEPTION,
            ),
        )

    def test_own_excluded_dirs_stay_pruned_despite_a_wildcard_exception(self) -> None:
        """Finding I3 (Plan 00335): a leading-wildcard ``vendor_exceptions``
        entry has no literal prefix, so ``may_contain_vendor_exception``
        answers True for every directory. The conservative "might contain an
        exception, so descend" fallback is for genuinely vendored trees only;
        it must not un-prune ``.git``, ``untracked`` or a worktree root, where
        a repo-relative vendor exception can never resolve."""
        scopes = self._scopes()
        for name in OWN_EXCLUDED_DIR_NAMES:
            assert walk_into((name,), vendor_scopes=scopes) is False

    def test_a_genuinely_vendored_dir_is_still_descended_for_the_wildcard(self) -> None:
        """The conservative fallback finding I3's fix must NOT have removed."""
        assert walk_into(("node_modules",), vendor_scopes=self._scopes()) is True

    def test_a_vendored_dir_with_no_possible_exception_is_pruned(self) -> None:
        scopes = (VendorScope(vendor_dirs=frozenset({"node_modules"})),)
        assert walk_into(("node_modules",), vendor_scopes=scopes) is False

    def test_an_ordinary_dir_is_descended(self) -> None:
        assert walk_into(("src", "pkg"), vendor_scopes=self._scopes()) is True

    def test_the_vendored_daemon_install_is_pruned(self) -> None:
        install_parts = tuple(ProjectPath.HOOKS_DAEMON_INSTALL_DIR.split("/"))
        assert walk_into(install_parts, vendor_scopes=()) is False

    def test_also_prune_can_veto_an_otherwise_walkable_dir(self) -> None:
        """``module-doc-budget``'s ``scope_exclude_globs`` reaches the walk
        this way rather than as a second parameter only one caller passes."""
        assert (
            walk_into(
                ("infra", "roles"),
                vendor_scopes=(),
                also_prune=lambda parts: parts == ("infra", "roles"),
            )
            is False
        )

    def test_also_prune_cannot_un_prune_what_the_shared_rules_reject(self) -> None:
        """The predicate ADDS exclusions; it is never asked to overrule one."""
        assert walk_into((".git",), vendor_scopes=(), also_prune=lambda _parts: False) is False


class TestDirMatchesScopeExclude:
    """The directory-level counterpart to ``matches_scope_exclude`` -- shared
    by ``iter_markdown_paths`` so a ``scope_exclude_globs`` subtree is pruned
    once, for every caller, rather than merely post-filtered."""

    def test_subtree_glob_matches_its_own_root_directory(self) -> None:
        assert dir_matches_scope_exclude(("infra", "roles"), ("infra/roles/**",)) is True

    def test_subtree_glob_does_not_match_an_unrelated_directory(self) -> None:
        assert dir_matches_scope_exclude(("src", "pkg"), ("infra/roles/**",)) is False

    def test_no_patterns_never_matches(self) -> None:
        assert dir_matches_scope_exclude(("infra", "roles"), ()) is False


class TestIterMarkdownPaths:
    """The single shared walk ``module-doc-budget`` and ``source-tree-markdown``
    both draw from (Plan 00295 Task 3.3) rather than each running its own
    ``os.walk`` of the whole project root."""

    def test_finds_every_markdown_file(self, tmp_path: Path) -> None:
        (tmp_path / "src" / "pkg").mkdir(parents=True)
        (tmp_path / "src" / "pkg" / "NOTES.md").write_text("notes")
        (tmp_path / "CLAUDE.md").write_text("root")
        assert iter_markdown_paths(tmp_path, vendor_scopes=()) == [
            "CLAUDE.md",
            "src/pkg/NOTES.md",
        ]

    def test_non_markdown_files_are_excluded(self, tmp_path: Path) -> None:
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "module.py").write_text("x = 1\n")
        assert iter_markdown_paths(tmp_path, vendor_scopes=()) == []

    def test_vendor_scopes_prune_a_directory(self, tmp_path: Path) -> None:
        (tmp_path / "node_modules" / "pkg").mkdir(parents=True)
        (tmp_path / "node_modules" / "pkg" / "README.md").write_text("vendored")
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "NOTES.md").write_text("real")
        scopes = (VendorScope(vendor_dirs=frozenset({"node_modules"})),)
        assert iter_markdown_paths(tmp_path, vendor_scopes=scopes) == ["src/NOTES.md"]

    def test_also_prune_removes_a_configured_subtree(self, tmp_path: Path) -> None:
        (tmp_path / "infra" / "roles").mkdir(parents=True)
        (tmp_path / "infra" / "roles" / "NOTES.md").write_text("excluded")
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "NOTES.md").write_text("real")

        def also_prune(rel_parts: tuple[str, ...]) -> bool:
            return dir_matches_scope_exclude(rel_parts, ("infra/roles/**",))

        assert iter_markdown_paths(tmp_path, vendor_scopes=(), also_prune=also_prune) == [
            "src/NOTES.md"
        ]

    def test_the_walk_does_not_physically_descend_into_a_pruned_directory(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmp_path / "node_modules" / "pkg").mkdir(parents=True)
        (tmp_path / "node_modules" / "pkg" / "README.md").write_text("vendored")
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "NOTES.md").write_text("real")

        entered_dirs: list[str] = []
        real_walk = os.walk

        def _spying_walk(
            top: str,
            topdown: bool = True,
            onerror: Callable[[OSError], object] | None = None,
            followlinks: bool = False,
        ) -> Generator[tuple[str, list[str], list[str]], None, None]:
            for dirpath, dirnames, filenames in real_walk(
                top, topdown=topdown, onerror=onerror, followlinks=followlinks
            ):
                entered_dirs.append(dirpath)
                yield dirpath, dirnames, filenames

        monkeypatch.setattr(os, "walk", _spying_walk)
        scopes = (VendorScope(vendor_dirs=frozenset({"node_modules"})),)

        matches = iter_markdown_paths(tmp_path, vendor_scopes=scopes)

        assert matches == ["src/NOTES.md"]
        assert entered_dirs
        assert not any("node_modules" in entered for entered in entered_dirs)


class TestIterMarkdownPathsGitIgnore:
    """Plan 00466 N9: installing a Claude Code plugin lands vendored markdown
    under the gitignored ``.claude/ccy/plugins/`` tree. ``module-doc-budget``
    and ``source-tree-markdown`` both draw from this walk, so a gitignored
    file reaching either as a finding is the reported defect."""

    def test_gitignored_markdown_under_a_source_like_dir_is_not_returned(
        self, tmp_path: Path
    ) -> None:
        _init_repo(tmp_path)
        (tmp_path / "src" / "pkg").mkdir(parents=True)
        (tmp_path / "src" / "pkg" / "TRACKED.md").write_text("tracked")
        _git(tmp_path, "add", "-A")
        _git(tmp_path, "commit", "-m", "initial")
        (tmp_path / ".gitignore").write_text("ignored/\n")
        (tmp_path / "ignored" / "src").mkdir(parents=True)
        (tmp_path / "ignored" / "src" / "VENDORED.md").write_text("vendored")

        assert iter_markdown_paths(tmp_path, vendor_scopes=()) == ["src/pkg/TRACKED.md"]

    def test_tracked_markdown_is_still_returned(self, tmp_path: Path) -> None:
        _init_repo(tmp_path)
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "NOTES.md").write_text("real")
        _git(tmp_path, "add", "-A")
        _git(tmp_path, "commit", "-m", "initial")

        assert iter_markdown_paths(tmp_path, vendor_scopes=()) == ["src/NOTES.md"]

    def test_untracked_but_not_ignored_markdown_is_still_returned(self, tmp_path: Path) -> None:
        _init_repo(tmp_path)
        (tmp_path / ".gitkeep").write_text("")
        _git(tmp_path, "add", "-A")
        _git(tmp_path, "commit", "-m", "initial")
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "NEW.md").write_text("new, unstaged")

        assert iter_markdown_paths(tmp_path, vendor_scopes=()) == ["src/NEW.md"]

    def test_outside_a_git_repo_falls_back_to_the_unfiltered_walk(self, tmp_path: Path) -> None:
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "NOTES.md").write_text("real")

        assert iter_markdown_paths(tmp_path, vendor_scopes=()) == ["src/NOTES.md"]

    def test_claude_ccy_claude_md_is_returned_despite_being_gitignored(
        self, tmp_path: Path
    ) -> None:
        """``.claude/ccy/CLAUDE.md`` is deliberately never whitelisted in
        ``.claude/ccy/.gitignore`` (untracked, ignored by design -- see that
        file's own comment), yet ``is_module_doc_path`` names it as squarely
        in ``module-doc-budget``'s scope. The git-visibility filter must not
        silently drop this named, deliberate exception."""
        _init_repo(tmp_path)
        (tmp_path / ".gitkeep").write_text("")
        _git(tmp_path, "add", "-A")
        _git(tmp_path, "commit", "-m", "initial")
        (tmp_path / ".claude" / "ccy").mkdir(parents=True)
        (tmp_path / ".claude" / "ccy" / ".gitignore").write_text("*\n!.gitignore\n")
        (tmp_path / ".claude" / "ccy" / "CLAUDE.md").write_text("module doc")

        assert iter_markdown_paths(tmp_path, vendor_scopes=()) == [".claude/ccy/CLAUDE.md"]


class TestIterMarkdownPathsProtectedPath:
    """Plan 00412: closing the non-git fallback residual -- a protected file
    must be excluded even when ``project_root`` is not a git repository, so
    ``git_visible_paths`` returns ``None`` and this walk has no git truth to
    filter by on its own."""

    def test_outside_a_git_repo_protected_file_is_still_excluded(self, tmp_path: Path) -> None:
        from claude_code_hooks_daemon.utils import secret_file_matching as sfm

        both_edges_pattern = next(p for p in sfm.DEFAULT_PROTECTED_PATTERNS if p.count("*") == 2)
        protected_name = f"{both_edges_pattern.replace('*', 'x')}.md"

        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "NOTES.md").write_text("real")
        (tmp_path / "src" / protected_name).write_text("protected content")

        assert iter_markdown_paths(tmp_path, vendor_scopes=()) == ["src/NOTES.md"]


class TestProjectExcludePaths:
    """Plan 00362 Task 2.9: ``daemon.exclude_paths`` (carried on
    ``policy.exclude_paths``) removes a path from every docs-QA scope
    judgement, through the same glob dialect the content blockers use."""

    def test_an_excluded_tree_file_is_out_of_scope(self, tmp_path: Path) -> None:
        (tmp_path / "docs" / "fixtures").mkdir(parents=True)
        target = tmp_path / "docs" / "fixtures" / "bad.md"
        target.write_text("# bad\n")
        policy = DocumentationPolicy(exclude_paths=("docs/fixtures/**",))
        assert not is_in_scope(target, tmp_path, policy)
        assert is_in_scope(target, tmp_path, DocumentationPolicy())

    def test_an_anchored_pattern_resolves_against_the_project_root(self, tmp_path: Path) -> None:
        (tmp_path / "CLAUDE").mkdir()
        target = tmp_path / "CLAUDE" / "Foo.md"
        target.write_text("# foo\n")
        assert not is_in_scope(target, tmp_path, DocumentationPolicy(exclude_paths=("/CLAUDE/*",)))

    def test_excluded_paths_drop_out_of_the_corpus_inventory(self, tmp_path: Path) -> None:
        (tmp_path / "CLAUDE" / "fixtures").mkdir(parents=True)
        kept = tmp_path / "CLAUDE" / "Kept.md"
        kept.write_text("# kept\n")
        dropped = tmp_path / "CLAUDE" / "fixtures" / "Dropped.md"
        dropped.write_text("# dropped\n")
        policy = DocumentationPolicy(exclude_paths=("**/fixtures/**",))
        assert iter_corpus_paths(tmp_path, policy) == [kept]

    def test_a_manifest_or_module_doc_path_is_not_lintable_when_excluded(
        self, tmp_path: Path
    ) -> None:
        from claude_code_hooks_daemon.docs_qa.corpus import is_lintable_path
        from claude_code_hooks_daemon.docs_qa.policy import GeneratedDocEntry

        (tmp_path / "vendored" / "pkg").mkdir(parents=True)
        module_doc = tmp_path / "vendored" / "pkg" / "CLAUDE.md"
        module_doc.write_text("# module\n")
        generated = tmp_path / "vendored" / "GENERATED.md"
        generated.write_text("# generated\n")
        qa = DocumentationQaPolicy(
            generated_docs=(GeneratedDocEntry(glob="vendored/GENERATED.md", generator="x"),)
        )
        included = DocumentationPolicy(qa=qa)
        excluded = DocumentationPolicy(qa=qa, exclude_paths=("vendored/**",))

        assert is_lintable_path("vendored/pkg/CLAUDE.md", module_doc, tmp_path, included)
        assert is_lintable_path("vendored/GENERATED.md", generated, tmp_path, included)
        assert not is_lintable_path("vendored/pkg/CLAUDE.md", module_doc, tmp_path, excluded)
        assert not is_lintable_path("vendored/GENERATED.md", generated, tmp_path, excluded)
