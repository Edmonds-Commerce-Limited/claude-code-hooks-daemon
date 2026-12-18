"""Tests for the ``docs-qa`` CLI subcommand (Plan 00284, Tasks 3.1a + 3.1e)."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

import pytest
from tests.support.git_fixtures import git_setup_timeout

from claude_code_hooks_daemon.daemon.cli import cmd_docs_qa, main


def _args(
    project_root: Path,
    sweep: bool = False,
    check_staged: bool = False,
    lint: Path | None = None,
    json_output: bool = False,
    footprint: bool = False,
    installed_version: str | None = None,
) -> argparse.Namespace:
    return argparse.Namespace(
        project_root=project_root,
        sweep=sweep,
        check_staged=check_staged,
        lint=lint,
        json_output=json_output,
        footprint=footprint,
        installed_version_reader=lambda: installed_version,
    )


def _scaffold(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "CLAUDE").mkdir(parents=True)
    (root / "CLAUDE" / "Foo.md").write_text("# Foo\n\n[link](Bar.md)\n")
    (root / "CLAUDE" / "Bar.md").write_text("# Bar\n")
    (root / ".claude").mkdir()
    (root / ".claude" / "hooks-daemon.yaml").write_text("version: '2.0'\n")
    # Self-install marker so _daemon_untracked_dir resolves to root/untracked.
    (root / "src" / "claude_code_hooks_daemon").mkdir(parents=True)
    return root


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        check=True,
        timeout=git_setup_timeout(),
    )


def _init_repo(root: Path) -> None:
    _git(root, "init")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "T")


class TestSweep:
    def test_clean_corpus_exits_zero(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = _scaffold(tmp_path)
        assert cmd_docs_qa(_args(root, sweep=True)) == 0
        assert "0 finding" in capsys.readouterr().out

    def test_default_action_is_sweep(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = _scaffold(tmp_path)
        assert cmd_docs_qa(_args(root)) == 0
        assert "0 finding" in capsys.readouterr().out

    def test_broken_link_in_corpus_exits_one(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = _scaffold(tmp_path)
        (root / "CLAUDE" / "Foo.md").write_text("# Foo\n\n[missing](Nope.md)\n")

        assert cmd_docs_qa(_args(root, sweep=True)) == 0
        out = capsys.readouterr().out
        assert "pointer-resolves" in out
        assert "Nope.md" in out

    def test_json_output_is_parseable(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = _scaffold(tmp_path)
        (root / "CLAUDE" / "Foo.md").write_text("# Foo\n\n[missing](Nope.md)\n")

        assert cmd_docs_qa(_args(root, sweep=True, json_output=True)) == 0
        payload = json.loads(capsys.readouterr().out)
        assert isinstance(payload, list)
        entry = payload[0]
        assert {"check_id", "severity", "message", "remediation", "path"} <= set(entry)

    def test_index_file_is_written_under_untracked(self, tmp_path: Path) -> None:
        root = _scaffold(tmp_path)
        cmd_docs_qa(_args(root, sweep=True))
        assert (root / "untracked" / "docs-qa" / "index.json").is_file()

    def test_runs_regardless_of_documentation_enabled(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = _scaffold(tmp_path)
        (root / ".claude" / "hooks-daemon.yaml").write_text(
            "version: '2.0'\ndocumentation:\n  enabled: false\n"
        )
        assert cmd_docs_qa(_args(root, sweep=True)) == 0
        assert "0 finding" in capsys.readouterr().out


class TestLint:
    def test_lint_clean_file_exits_zero(self, tmp_path: Path) -> None:
        root = _scaffold(tmp_path)
        assert cmd_docs_qa(_args(root, lint=root / "CLAUDE" / "Bar.md")) == 0

    def test_lint_broken_link_exits_one(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = _scaffold(tmp_path)
        target = root / "CLAUDE" / "New.md"
        target.write_text("# New\n\n[missing](Nope.md)\n")

        assert cmd_docs_qa(_args(root, lint=target)) == 0
        assert "pointer-resolves" in capsys.readouterr().out

    def test_lint_missing_file_exits_two(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = _scaffold(tmp_path)
        assert cmd_docs_qa(_args(root, lint=root / "CLAUDE" / "Nope.md")) == 2
        assert "does not exist" in capsys.readouterr().err.lower()

    def test_lint_out_of_scope_file_exits_two(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = _scaffold(tmp_path)
        outsider = root / "src" / "notes.md"
        outsider.write_text("# not a doc\n")

        assert cmd_docs_qa(_args(root, lint=outsider)) == 2
        assert "not a documentation file" in capsys.readouterr().err.lower()

    def test_lint_module_doc_path_is_in_scope(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A sub-folder ``CLAUDE.md`` is module-doc-scoped, not corpus-scoped
        (Plan 00284 Task 3.4) — the EDIT-time handler lints it via
        ``is_module_doc_path``, and the CLI must accept the same target
        instead of refusing it as "not a documentation file"."""
        root = _scaffold(tmp_path)
        module_doc = root / "src" / "CLAUDE.md"
        module_doc.write_text("# Module doc\n\nShort body.\n")

        assert cmd_docs_qa(_args(root, lint=module_doc)) == 0
        assert "not a documentation file" not in capsys.readouterr().err.lower()

    def test_lint_clean_file_does_not_claim_the_corpus_is_clean(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = _scaffold(tmp_path)
        assert cmd_docs_qa(_args(root, lint=root / "CLAUDE" / "Bar.md")) == 0
        assert "documentation corpus is clean" not in capsys.readouterr().out.lower()

    def test_relative_lint_target_matches_absolute(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = _scaffold(tmp_path)
        (root / "CLAUDE" / "New.md").write_text("# New\n\n[missing](Nope.md)\n")
        relative = Path("CLAUDE/New.md")

        absolute_exit = cmd_docs_qa(_args(root, lint=root / relative))
        monkeypatch.chdir(root)
        relative_exit = cmd_docs_qa(_args(root, lint=relative))

        assert absolute_exit == 0
        assert relative_exit == absolute_exit


class TestLintScope:
    """Issue #80: --lint refuses what the sweep and the EDIT handler skip."""

    # Far over any module-doc budget, so a lint that ran would exit 1.
    _OVERSIZE = "# Module\n\n" + "A line of module documentation.\n" * 5000

    def _oversize_doc(self, directory: Path) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        doc = directory / "CLAUDE.md"
        doc.write_text(self._OVERSIZE)
        return doc

    def test_a_module_doc_in_a_nested_clone_is_refused(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = _scaffold(tmp_path)
        _init_repo(root)
        clone = root / "vendor" / "other"
        _git(root, "init", str(clone))

        doc = self._oversize_doc(clone / "pkg")

        assert cmd_docs_qa(_args(root, lint=doc)) == 2
        assert "not a documentation file" in capsys.readouterr().err.lower()

    def test_a_module_doc_in_a_gitignored_directory_is_refused(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = _scaffold(tmp_path)
        _init_repo(root)
        (root / ".gitignore").write_text("ignored/\n")

        doc = self._oversize_doc(root / "ignored" / "pkg")

        assert cmd_docs_qa(_args(root, lint=doc)) == 2
        assert "not a documentation file" in capsys.readouterr().err.lower()

    def test_an_ordinary_module_doc_is_still_linted(self, tmp_path: Path) -> None:
        root = _scaffold(tmp_path)
        _init_repo(root)
        (root / ".gitignore").write_text("ignored/\n")

        doc = self._oversize_doc(root / "src" / "pkg")

        assert cmd_docs_qa(_args(root, lint=doc)) != 2


class TestCheckStaged:
    def test_clean_staged_tree_exits_zero(self, tmp_path: Path) -> None:
        root = _scaffold(tmp_path)
        _init_repo(root)
        _git(root, "add", "-A")

        assert cmd_docs_qa(_args(root, check_staged=True)) == 0

    def test_new_staged_broken_link_exits_one(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = _scaffold(tmp_path)
        (root / "CLAUDE" / "New.md").write_text("See [missing](Nope.md).\n")
        _init_repo(root)
        _git(root, "add", "-A")

        assert cmd_docs_qa(_args(root, check_staged=True)) == 1
        out = capsys.readouterr().out
        assert "pointer-resolves" in out

    def test_no_git_repo_is_clean(self, tmp_path: Path) -> None:
        """No .git at all: GitFacts fails soft, so nothing is staged to check."""
        root = _scaffold(tmp_path)
        assert cmd_docs_qa(_args(root, check_staged=True)) == 0


class TestGeneratedDocHandEdit:
    """Default config pre-seeds the manifest with .claude/HOOKS-DAEMON.md."""

    def test_lint_hand_edited_generated_doc_is_blocked(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = _scaffold(tmp_path)
        target = root / ".claude" / "HOOKS-DAEMON.md"
        target.write_text("# hand edit, not via generate-docs\n")

        assert cmd_docs_qa(_args(root, lint=target)) == 1
        out = capsys.readouterr().out
        assert "generated-doc-hand-edit" in out
        assert "bin/hooks-daemon generate-docs" in out

    def test_sweep_reports_stale_version_marker(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = _scaffold(tmp_path)
        target = root / ".claude" / "HOOKS-DAEMON.md"
        target.write_text("> Generated on 2020-01-01 (v0.0.1) by `generate-docs`.\n")

        assert cmd_docs_qa(_args(root, sweep=True)) == 0
        out = capsys.readouterr().out
        assert "generated-doc-hand-edit" in out
        assert "0.0.1" in out

    def test_sweep_runs_both_checks_together(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = _scaffold(tmp_path)
        (root / "CLAUDE" / "Foo.md").write_text("# Foo\n\n[missing](Nope.md)\n")
        (root / ".claude" / "HOOKS-DAEMON.md").write_text(
            "> Generated on 2020-01-01 (v0.0.1) by `generate-docs`.\n"
        )

        assert cmd_docs_qa(_args(root, sweep=True, json_output=True)) == 0
        payload = json.loads(capsys.readouterr().out)
        check_ids = {entry["check_id"] for entry in payload}
        assert check_ids == {"pointer-resolves", "generated-doc-hand-edit"}


class TestQuoteDrift:
    _LONG_SENTENCE = (
        "This is a real sentence that is long enough to clear the minimum "
        "quote length floor for verification purposes."
    )

    def test_lint_drifted_quote_is_blocked(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = _scaffold(tmp_path)
        (root / "CLAUDE" / "Bar.md").write_text(f"## Anchor\n\n{self._LONG_SENTENCE}\n")
        quoter = root / "CLAUDE" / "Quoter.md"
        quoter.write_text(
            "<!-- ssot-quote: CLAUDE/Bar.md#anchor -->\nThis text has drifted entirely "
            "from the source and no longer matches at all really.\n<!-- /ssot-quote -->\n"
        )

        assert cmd_docs_qa(_args(root, lint=quoter)) == 1
        out = capsys.readouterr().out
        assert "quote-drift" in out
        assert "drift" in out.lower()

    def test_lint_clean_quote_exits_zero(self, tmp_path: Path) -> None:
        root = _scaffold(tmp_path)
        (root / "CLAUDE" / "Bar.md").write_text(f"## Anchor\n\n{self._LONG_SENTENCE}\n")
        quoter = root / "CLAUDE" / "Quoter.md"
        quoter.write_text(
            f"<!-- ssot-quote: CLAUDE/Bar.md#anchor -->\n{self._LONG_SENTENCE}\n"
            "<!-- /ssot-quote -->\n"
        )

        assert cmd_docs_qa(_args(root, lint=quoter)) == 0

    def test_sweep_reports_drifted_quote(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = _scaffold(tmp_path)
        (root / "CLAUDE" / "Bar.md").write_text(f"## Anchor\n\n{self._LONG_SENTENCE}\n")
        (root / "CLAUDE" / "Quoter.md").write_text(
            "<!-- ssot-quote: CLAUDE/Bar.md#anchor -->\nThis text has drifted entirely "
            "from the source and no longer matches at all really.\n<!-- /ssot-quote -->\n"
        )

        assert cmd_docs_qa(_args(root, sweep=True)) == 0
        out = capsys.readouterr().out
        assert "quote-drift" in out


class TestLintSeverityMatchesHandler:
    """F1 (Plan 00287): ``--lint`` must judge worse-only checks against the
    file's OWN on-disk content, not treat it as brand new. Without
    ``file_content_before`` every worse-only check compares against empty/
    zero, so an unchanged, already-violating file reports BLOCK from the
    CLI and ADVISE from the EDIT-stage handler for identical content."""

    def test_unchanged_registered_module_doc_over_block_tier_is_advise_not_block(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = _scaffold(tmp_path)
        module_doc = root / "src" / "CLAUDE.md"
        huge_body = "\n".join(f"line {i}" for i in range(1000))
        module_doc.write_text(huge_body)
        (root / ".claude" / "hooks-daemon.yaml").write_text(
            "version: '2.0'\ndocumentation:\n  qa:\n    registered_module_docs: ['src/CLAUDE.md']\n"
        )

        assert cmd_docs_qa(_args(root, lint=module_doc)) == 0
        out = capsys.readouterr().out
        assert "module-doc-budget" in out
        assert "[block]" not in out
        assert "[advise]" in out

    def test_unchanged_rules_file_violation_is_advise_not_block(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = _scaffold(tmp_path)
        rules_dir = root / ".claude" / "rules"
        rules_dir.mkdir(parents=True)
        rules_file = rules_dir / "example.md"
        rules_file.write_text("```\nfenced code, forbidden in rules files\n```\n")

        assert cmd_docs_qa(_args(root, lint=rules_file)) == 0
        out = capsys.readouterr().out
        assert "rules-file-shape" in out
        assert "[block]" not in out
        assert "[advise]" in out


class TestQuoteSourceStale:
    """``quote-source-stale`` needs a would-be-vs-on-disk DIFF to fire.

    ``--lint`` checks one file's current content against itself (there is
    no "before"), so this check is structurally always silent through the
    CLI — it only ever fires through the PreToolUse handler's real Edit/
    Write diff. These tests pin that ``--lint`` stays clean (never crashes,
    never false-positives) both with and without a prebuilt corpus index.
    """

    _LONG_SENTENCE = (
        "This is a real sentence that is long enough to clear the minimum "
        "quote length floor for verification purposes."
    )

    def test_lint_of_a_known_source_file_is_silent(self, tmp_path: Path) -> None:
        root = _scaffold(tmp_path)
        source = root / "CLAUDE" / "Bar.md"
        source.write_text(f"## Anchor\n\n{self._LONG_SENTENCE}\n")
        (root / "CLAUDE" / "Quoter.md").write_text(
            f"<!-- ssot-quote: CLAUDE/Bar.md#anchor -->\n{self._LONG_SENTENCE}\n"
            "<!-- /ssot-quote -->\n"
        )
        # Sweep first so a corpus index exists (quote-source-stale reads it,
        # never builds one, at --lint time) -- still silent, since --lint
        # has no diff to offer it.
        cmd_docs_qa(_args(root, sweep=True))

        assert cmd_docs_qa(_args(root, lint=source)) == 0

    def test_lint_of_source_without_a_prebuilt_index_is_cold_safe(self, tmp_path: Path) -> None:
        root = _scaffold(tmp_path)
        source = root / "CLAUDE" / "Bar.md"
        source.write_text(f"## Anchor\n\n{self._LONG_SENTENCE}\n")
        # No prior --sweep, so no untracked/docs-qa/index.json exists.
        assert cmd_docs_qa(_args(root, lint=source)) == 0


class TestStaleCounterpartIndex:
    """Plan 00354: ``--lint`` refreshes the record for the file it is
    linting, but every COUNTERPART record came straight from the cache with
    no ``mtime_ns``/``size`` revalidation — so a single-file lint compared
    against content that had since changed on disk.

    Both directions run the real CLI end to end: sweep to build a genuine
    ``untracked/docs-qa/index.json``, mutate a counterpart on disk, then
    lint. Nothing here hand-builds a cache entry.
    """

    _FENCE = (
        "```bash\n"
        + "\n".join(f"echo 'line {n} of a block comfortably over the floor'" for n in range(6))
        + "\n```\n"
    )

    def test_a_counterpart_that_lost_the_block_is_not_cited(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The false positive: the finding named a line range that no longer
        held the block, sending the reader to unrelated content."""
        root = _scaffold(tmp_path)
        (root / "CLAUDE" / "Bar.md").write_text(f"# Bar\n\n{self._FENCE}")
        assert cmd_docs_qa(_args(root, sweep=True)) == 0
        capsys.readouterr()

        # Extract the block into a sibling and remove it from Bar.md --
        # exactly the "move content to its canonical home" edit.
        evidence = root / "CLAUDE" / "Evidence.md"
        evidence.write_text(f"# Evidence\n\n{self._FENCE}")
        (root / "CLAUDE" / "Bar.md").write_text("# Bar\n\nProse only, the block has moved.\n")

        exit_code = cmd_docs_qa(_args(root, lint=evidence))
        out = capsys.readouterr().out
        assert "duplicate-block" not in out
        assert exit_code == 0

    def test_a_counterpart_that_gained_the_block_is_reported(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The false negative, and the quieter half: nothing draws attention
        to a genuine duplicate that the stale cache hid."""
        root = _scaffold(tmp_path)
        assert cmd_docs_qa(_args(root, sweep=True)) == 0
        capsys.readouterr()

        # Both files gain the SAME block after the index was built.
        (root / "CLAUDE" / "Bar.md").write_text(f"# Bar\n\n{self._FENCE}")
        (root / "CLAUDE" / "Foo.md").write_text(f"# Foo\n\n{self._FENCE}")

        exit_code = cmd_docs_qa(_args(root, lint=root / "CLAUDE" / "Foo.md"))
        out = capsys.readouterr().out
        assert "duplicate-block" in out
        assert "CLAUDE/Bar.md" in out
        assert exit_code == 0

    def test_a_deleted_counterpart_is_not_cited(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = _scaffold(tmp_path)
        (root / "CLAUDE" / "Bar.md").write_text(f"# Bar\n\n{self._FENCE}")
        assert cmd_docs_qa(_args(root, sweep=True)) == 0
        capsys.readouterr()

        evidence = root / "CLAUDE" / "Evidence.md"
        evidence.write_text(f"# Evidence\n\n{self._FENCE}")
        (root / "CLAUDE" / "Bar.md").unlink()

        assert cmd_docs_qa(_args(root, lint=evidence)) == 0
        assert "duplicate-block" not in capsys.readouterr().out

    def test_an_unchanged_counterpart_is_still_reported(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Revalidation must not silence the case the check exists for."""
        root = _scaffold(tmp_path)
        (root / "CLAUDE" / "Bar.md").write_text(f"# Bar\n\n{self._FENCE}")
        assert cmd_docs_qa(_args(root, sweep=True)) == 0
        capsys.readouterr()

        evidence = root / "CLAUDE" / "Evidence.md"
        evidence.write_text(f"# Evidence\n\n{self._FENCE}")

        assert cmd_docs_qa(_args(root, lint=evidence)) == 0
        out = capsys.readouterr().out
        assert "duplicate-block" in out
        assert "CLAUDE/Bar.md" in out


class TestCheckStagedHelpText:
    """``--check-staged`` is fully implemented; its help must not deny that.

    ``cmd_docs_qa`` runs the STAGED stage (exercised by ``TestCheckStaged``
    above), but the argparse ``help=`` string still advertised the flag as
    unimplemented, so ``--help`` told the reader the opposite of the truth.
    """

    def test_help_does_not_claim_the_flag_is_unimplemented(
        self,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(sys, "argv", ["hooks-daemon", "docs-qa", "--help"])

        with pytest.raises(SystemExit):
            main()

        help_text = capsys.readouterr().out
        assert "--check-staged" in help_text
        assert "Not implemented" not in help_text


class TestProjectExcludePaths:
    """Plan 00362 Task 2.9: the CLI reads ``daemon.exclude_paths`` from config."""

    def test_sweep_skips_an_excluded_tree(self, tmp_path: Path) -> None:
        root = _scaffold(tmp_path)
        (root / "CLAUDE" / "fixtures").mkdir()
        (root / "CLAUDE" / "fixtures" / "Bad.md").write_text("[dead](Nope.md)\n")
        assert cmd_docs_qa(_args(root, sweep=True)) == 0

        (root / ".claude" / "hooks-daemon.yaml").write_text(
            "version: '2.0'\ndaemon:\n  exclude_paths:\n    - 'CLAUDE/fixtures/**'\n"
        )
        assert cmd_docs_qa(_args(root, sweep=True)) == 0

    def test_lint_refuses_an_excluded_file(self, tmp_path: Path) -> None:
        root = _scaffold(tmp_path)
        (root / ".claude" / "hooks-daemon.yaml").write_text(
            "version: '2.0'\ndaemon:\n  exclude_paths:\n    - 'CLAUDE/Bar.md'\n"
        )
        assert cmd_docs_qa(_args(root, lint=root / "CLAUDE" / "Bar.md")) == 2


class TestPlanTreeWiring:
    """Plan 00419 N2: the CLI hands docs QA the CONFIGURED plan tree.

    The CLI is the surface a human runs by hand, so a resolver wired only at
    handler-dispatch time would disagree with the edit-time check about
    whether the same link is dead.
    """

    def test_sweep_does_not_report_a_relocated_plan_link_as_dead(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = _scaffold(tmp_path)
        archived = root / "CLAUDE" / "Plan" / "Completed" / "00413-done"
        archived.mkdir(parents=True)
        (archived / "PLAN.md").write_text("# 413\n")
        (root / "CLAUDE" / "Foo.md").write_text(
            "# Foo\n\n[bar](Bar.md)\n[413](Plan/00413-done/PLAN.md)\n"
        )

        cmd_docs_qa(_args(root, sweep=True))
        out = capsys.readouterr().out

        assert "does not exist" not in out
        assert "CLAUDE/Plan/Completed/00413-done/PLAN.md" in out

    def test_a_configured_archive_name_reaches_the_sweep(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """With `Done` configured, the same link resolves the same way.

        Hardcoding `Completed` would report this one dead.
        """
        root = _scaffold(tmp_path)
        (root / ".claude" / "hooks-daemon.yaml").write_text(
            "version: '2.0'\nplan_workflow:\n  qa:\n    completed_dir: Done\n"
        )
        archived = root / "CLAUDE" / "Plan" / "Done" / "00413-done"
        archived.mkdir(parents=True)
        (archived / "PLAN.md").write_text("# 413\n")
        (root / "CLAUDE" / "Foo.md").write_text(
            "# Foo\n\n[bar](Bar.md)\n[413](Plan/00413-done/PLAN.md)\n"
        )

        cmd_docs_qa(_args(root, sweep=True))
        out = capsys.readouterr().out

        assert "does not exist" not in out
        assert "CLAUDE/Plan/Done/00413-done/PLAN.md" in out


class TestFootprint:
    """Plan 00532 Phase 3: ``docs-qa --footprint`` measures instruction files."""

    @pytest.fixture(autouse=True)
    def _home(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        home = tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)

    def test_user_scope_is_read_from_claude_config_dir(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # GitHub #799: user-scope instructions live in $CLAUDE_CONFIG_DIR when it is set.
        root = _scaffold(tmp_path)
        home_md = tmp_path / "home" / ".claude" / "CLAUDE.md"
        home_md.parent.mkdir(parents=True)
        home_md.write_text("home\n")
        config = tmp_path / "config"
        config.mkdir()
        (config / "CLAUDE.md").write_text("config\n")
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))

        assert cmd_docs_qa(_args(root, footprint=True, json_output=True)) == 0
        entries = json.loads(capsys.readouterr().out)["entries"]
        user = [e["path"] for e in entries if e["role"] == "user-claude-md"]

        assert user == [str((config / "CLAUDE.md").resolve())]

    def test_text_report_lists_files_versions_and_unmodelled(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = _scaffold(tmp_path)
        (root / "CLAUDE.md").write_text("a\nb\n")

        assert cmd_docs_qa(_args(root, footprint=True, installed_version="2.1.400")) == 0
        out = capsys.readouterr().out

        assert "CLAUDE.md" in out
        assert "installed v2.1.400" in out
        assert "claudeMdExcludes" in out

    def test_json_report_parses_and_carries_the_audited_version(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = _scaffold(tmp_path)
        (root / "CLAUDE.md").write_text("a\n")

        assert cmd_docs_qa(_args(root, footprint=True, json_output=True)) == 0
        payload = json.loads(capsys.readouterr().out)

        assert payload["installed_version"] is None
        assert payload["audited_version"]
        assert payload["entries"][0]["path"] == "CLAUDE.md"

    def test_documentation_enabled_is_read_from_config(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = _scaffold(tmp_path)
        cmd_docs_qa(_args(root, footprint=True, json_output=True))
        assert json.loads(capsys.readouterr().out)["documentation_enabled"] is False

        (root / ".claude" / "hooks-daemon.yaml").write_text(
            "version: '2.0'\ndocumentation:\n  enabled: true\n"
        )
        cmd_docs_qa(_args(root, footprint=True, json_output=True))
        assert json.loads(capsys.readouterr().out)["documentation_enabled"] is True

    def test_footprint_does_not_run_the_sweep_or_write_the_corpus_index(
        self, tmp_path: Path
    ) -> None:
        root = _scaffold(tmp_path)
        (root / "CLAUDE" / "Foo.md").write_text("[missing](Nope.md)\n")

        assert cmd_docs_qa(_args(root, footprint=True)) == 0
        assert not (root / "untracked" / "docs-qa").exists()

    @pytest.mark.parametrize("other", ["check_staged", "lint", "sweep"])
    def test_footprint_is_exclusive_with_other_actions(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str], other: str
    ) -> None:
        root = _scaffold(tmp_path)
        args = _args(root, footprint=True)
        setattr(args, other, root / "CLAUDE" / "Foo.md" if other == "lint" else True)

        assert cmd_docs_qa(args) == 2
        err = capsys.readouterr().err
        assert "--footprint" in err
        assert f"--{other.replace('_', '-')}" in err

    def test_declared_vendor_dirs_hide_a_nested_claude_md(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = _scaffold(tmp_path)
        (root / "thirdparty" / "pkg").mkdir(parents=True)
        (root / "thirdparty" / "pkg" / "CLAUDE.md").write_text("vendored\n")
        (root / "kept").mkdir()
        (root / "kept" / "CLAUDE.md").write_text("ours\n")
        (root / ".claude" / "hooks-daemon.yaml").write_text(
            "version: '2.0'\nlayout:\n  vendor_dirs:\n    - thirdparty\n"
        )

        assert cmd_docs_qa(_args(root, footprint=True, json_output=True)) == 0
        paths = [e["path"] for e in json.loads(capsys.readouterr().out)["entries"]]

        assert "kept/CLAUDE.md" in paths
        assert "thirdparty/pkg/CLAUDE.md" not in paths

    def test_daemon_exclude_paths_hide_a_nested_claude_md(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = _scaffold(tmp_path)
        (root / "skipme").mkdir()
        (root / "skipme" / "CLAUDE.md").write_text("skipped\n")
        (root / ".claude" / "hooks-daemon.yaml").write_text(
            "version: '2.0'\ndaemon:\n  exclude_paths:\n    - 'skipme/**'\n"
        )

        assert cmd_docs_qa(_args(root, footprint=True, json_output=True)) == 0
        paths = [e["path"] for e in json.loads(capsys.readouterr().out)["entries"]]

        assert "skipme/CLAUDE.md" not in paths

    def test_parser_accepts_the_flag(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sys, "argv", ["hooks-daemon", "docs-qa", "--help"])
        with pytest.raises(SystemExit):
            main()
