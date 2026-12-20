"""Tests for utils.secret_redaction — the ONE place the secret word list is
loaded, matched, and used to redact text (Plan 00201).

No-echo threat model: a term that matches must never appear verbatim in any
value this module returns except the term list itself (which callers must
never surface directly — only an index into it).
"""

import logging
import random
from collections.abc import Generator
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.utils import secret_redaction as sr


class TestResolveSecretWordListPath:
    def test_default_path_is_relative_to_project_root(self, tmp_path: Path) -> None:
        result = sr.resolve_secret_word_list_path(None, tmp_path)
        assert result == tmp_path / ".claude" / "block-words.secret"

    def test_empty_string_uses_default(self, tmp_path: Path) -> None:
        result = sr.resolve_secret_word_list_path("", tmp_path)
        assert result == tmp_path / ".claude" / "block-words.secret"

    def test_configured_relative_path_is_joined_to_project_root(self, tmp_path: Path) -> None:
        result = sr.resolve_secret_word_list_path("custom/words.secret", tmp_path)
        assert result == tmp_path / "custom" / "words.secret"

    def test_configured_absolute_path_is_rejected_and_falls_back_to_default(
        self, tmp_path: Path
    ) -> None:
        """Config carries zero absolute paths (Plan 00303): degrade, never raise.

        This module's contract is fail-open/advisory (a missing/unreadable
        word list is a documented no-match, not an error), so an absolute
        ``configured_path`` is logged and treated as unset rather than raised.
        """
        absolute = tmp_path / "elsewhere" / "wordlist"
        result = sr.resolve_secret_word_list_path(str(absolute), tmp_path)
        assert result == sr.resolve_secret_word_list_path(None, tmp_path)


class TestDescribeSecretWordListDegradation:
    """Plan 00305 Task 1.3: surface the absolute-path degrade where a human
    sees it, not just a `logger.warning`. A missing default word list is
    inert BY DESIGN (module docstring) and must not be reported here -- only
    a configured value that was silently replaced is a degrade worth
    surfacing.
    """

    def test_none_is_not_degraded(self) -> None:
        assert sr.describe_word_list_path_degradation(None) is None

    def test_empty_string_is_not_degraded(self) -> None:
        assert sr.describe_word_list_path_degradation("") is None

    def test_relative_path_is_not_degraded(self) -> None:
        assert sr.describe_word_list_path_degradation("custom/wordlist") is None

    def test_absolute_path_is_degraded_without_echoing_the_value(self) -> None:
        message = sr.describe_word_list_path_degradation("/etc/wordlist")
        assert message is not None
        assert "absolute" in message
        assert "/etc/wordlist" not in message
        assert sr.DEFAULT_SECRET_WORD_LIST_PATH in message

    def test_home_relative_path_is_degraded_without_echoing_the_value(self) -> None:
        message = sr.describe_word_list_path_degradation("~/wordlist")
        assert message is not None
        assert "home-relative" in message
        assert "~/wordlist" not in message


class TestLoadSecretTerms:
    def test_missing_file_returns_empty_tuple(self, tmp_path: Path) -> None:
        assert sr.load_secret_terms(tmp_path / "nonexistent.secret") == ()

    def test_empty_file_returns_empty_tuple(self, tmp_path: Path) -> None:
        path = tmp_path / "words.secret"
        path.write_text("")
        assert sr.load_secret_terms(path) == ()

    def test_comments_only_file_returns_empty_tuple(self, tmp_path: Path) -> None:
        path = tmp_path / "words.secret"
        path.write_text("# just a comment\n# another\n")
        assert sr.load_secret_terms(path) == ()

    def test_blank_lines_ignored(self, tmp_path: Path) -> None:
        path = tmp_path / "words.secret"
        path.write_text("\n\nalpha\n\n\nbeta\n\n")
        assert sr.load_secret_terms(path) == ("alpha", "beta")

    def test_comments_and_terms_mixed(self, tmp_path: Path) -> None:
        path = tmp_path / "words.secret"
        path.write_text("# header comment\nalpha\n# inline note\nbeta\n")
        assert sr.load_secret_terms(path) == ("alpha", "beta")

    def test_preserves_file_order_for_index_stability(self, tmp_path: Path) -> None:
        path = tmp_path / "words.secret"
        path.write_text("zulu\nalpha\nmike\n")
        assert sr.load_secret_terms(path) == ("zulu", "alpha", "mike")

    def test_whitespace_around_terms_is_stripped(self, tmp_path: Path) -> None:
        path = tmp_path / "words.secret"
        path.write_text("  alpha  \n\tbeta\t\n")
        assert sr.load_secret_terms(path) == ("alpha", "beta")


class TestCachedSecretTerms:
    def test_missing_file_is_inert(self, tmp_path: Path) -> None:
        sr.reset_terms_cache()
        assert sr.get_cached_secret_terms(tmp_path / "nonexistent.secret") == ()

    def test_reads_file_on_first_call(self, tmp_path: Path) -> None:
        sr.reset_terms_cache()
        path = tmp_path / "words.secret"
        path.write_text("alpha\n")
        assert sr.get_cached_secret_terms(path) == ("alpha",)

    def test_caches_until_mtime_changes(self, tmp_path: Path) -> None:
        sr.reset_terms_cache()
        path = tmp_path / "words.secret"
        path.write_text("alpha\n")
        first = sr.get_cached_secret_terms(path)
        # Rewrite without changing mtime resolution granularity issues by
        # patching load_secret_terms to prove the cache short-circuits.
        with patch.object(sr, "load_secret_terms", return_value=("SHOULD_NOT_BE_CALLED",)):
            second = sr.get_cached_secret_terms(path)
        assert first == second == ("alpha",)

    def test_reloads_when_mtime_changes(self, tmp_path: Path) -> None:
        sr.reset_terms_cache()
        path = tmp_path / "words.secret"
        path.write_text("alpha\n")
        first = sr.get_cached_secret_terms(path)
        # Force a distinct mtime (filesystem mtime resolution can be coarse).
        new_mtime = (path.stat().st_mtime or 0) + 5
        path.write_text("beta\n")
        import os

        os.utime(path, (new_mtime, new_mtime))
        second = sr.get_cached_secret_terms(path)
        assert first == ("alpha",)
        assert second == ("beta",)

    def test_reset_terms_cache_clears_state(self, tmp_path: Path) -> None:
        path = tmp_path / "words.secret"
        path.write_text("alpha\n")
        sr.get_cached_secret_terms(path)
        sr.reset_terms_cache()
        with patch.object(sr, "load_secret_terms", return_value=("beta",)) as mock_load:
            result = sr.get_cached_secret_terms(path)
        mock_load.assert_called_once()
        assert result == ("beta",)


class TestFindFirstMatchIndex:
    def test_no_terms_returns_none(self) -> None:
        assert sr.find_first_match_index("hello world", ()) is None

    def test_no_match_returns_none(self) -> None:
        assert sr.find_first_match_index("hello world", ("zulu", "mike")) is None

    def test_match_returns_one_based_index(self) -> None:
        assert sr.find_first_match_index("contains alpha here", ("zulu", "alpha", "mike")) == 2

    def test_match_is_case_insensitive(self) -> None:
        assert sr.find_first_match_index("contains ALPHA here", ("alpha",)) == 1

    def test_regex_metacharacter_term_matches_literally(self) -> None:
        """A term like 'a.b*c' must be matched as the literal string, not a pattern."""
        assert sr.find_first_match_index("prefix a.b*c suffix", ("a.b*c",)) == 1
        # The "pattern interpretation" would match "axbyc" too (. any char, * repeat) -
        # literal matching must NOT match that.
        assert sr.find_first_match_index("prefix axbyc suffix", ("a.b*c",)) is None

    def test_empty_term_is_skipped(self) -> None:
        assert sr.find_first_match_index("anything", ("", "alpha")) is None
        assert sr.find_first_match_index("has alpha", ("", "alpha")) == 2


class TestPathTermMatchesItsSlugSpelling:
    """A path-shaped secret term must also match its venv-slug spelling.

    The venv fingerprinter renders a project path as a slug - leading ``/``
    dropped, inner ``/`` replaced by ``_`` - so ``/home/someone`` appears on
    disk as ``home_someone``. Plain substring matching on the path spelling
    never sees that form, which is not hypothetical: a tracked plan document
    carried the slug spelling of a listed path while the whole-tree scanner
    reported the repository clean.
    """

    def test_slug_spelling_is_matched(self) -> None:
        assert sr.find_first_match_index("venv-home_someone_project-py311", ("/home/someone",)) == 1

    def test_path_spelling_still_matches(self) -> None:
        assert sr.find_first_match_index("cd /home/someone/project", ("/home/someone",)) == 1

    def test_reported_index_is_the_original_term_position(self) -> None:
        """The deny message says 'entry N of M'; a variant must not shift N."""
        terms = ("zulu", "/home/someone", "mike")
        assert sr.find_first_match_index("home_someone_project", terms) == 2

    def test_deeper_path_slug_is_matched(self) -> None:
        assert sr.find_first_match_index("srv_apps_data_store", ("/srv/apps/data",)) == 1

    def test_single_segment_path_gains_no_slug_variant(self) -> None:
        """``/home`` -> ``home`` would match 'homepage'. Too broad to be safe."""
        assert sr.find_first_match_index("homepage banner", ("/home",)) is None

    def test_term_without_a_path_separator_is_unaffected(self) -> None:
        assert sr.find_first_match_index("unrelated text", ("alpha",)) is None


class TestHyphenAndUnderscoreAreInterchangeable:
    """The same identifier is spelled both ways, so a term must catch both.

    Prose and hostnames hyphenate (``some-host``); code identifiers, Python
    modules and filenames underscore the same name (``some_host_baseline``).
    This repository is its own evidence: a listed host appeared hyphenated in
    documentation and underscored in a test fixture filename, and the history
    rewrite needed a separate rule for each spelling. A guard that knows only
    one of them cannot prevent the other from re-accumulating.
    """

    def test_hyphenated_term_matches_underscored_text(self) -> None:
        assert sr.find_first_match_index("see some_host_baseline.json", ("some-host",)) == 1

    def test_underscored_term_matches_hyphenated_text(self) -> None:
        assert sr.find_first_match_index("deploy to some-host now", ("some_host",)) == 1

    def test_original_spelling_still_matches(self) -> None:
        assert sr.find_first_match_index("deploy to some-host now", ("some-host",)) == 1

    def test_reported_index_is_the_original_term_position(self) -> None:
        terms = ("zulu", "some-host", "mike")
        assert sr.find_first_match_index("some_host_baseline", terms) == 2

    def test_both_spellings_are_redacted(self) -> None:
        result = sr.redact_text("some-host and some_host", ("some-host",))
        assert "some-host" not in result
        assert "some_host" not in result

    def test_unrelated_separator_text_does_not_match(self) -> None:
        assert sr.find_first_match_index("some.host", ("some-host",)) is None


class TestRedactText:
    def test_no_terms_returns_text_unchanged(self) -> None:
        assert sr.redact_text("hello world", ()) == "hello world"

    def test_no_match_returns_text_unchanged(self) -> None:
        assert sr.redact_text("hello world", ("zulu",)) == "hello world"

    def test_matched_term_is_replaced(self) -> None:
        result = sr.redact_text("contains alpha here", ("alpha",))
        assert "alpha" not in result
        assert sr.REDACTED_PLACEHOLDER in result

    def test_matched_term_is_replaced_case_insensitively(self) -> None:
        result = sr.redact_text("contains ALPHA here", ("alpha",))
        assert "alpha" not in result.lower()

    def test_all_occurrences_are_replaced(self) -> None:
        result = sr.redact_text("alpha and alpha again", ("alpha",))
        assert "alpha" not in result.lower()
        assert result.count(sr.REDACTED_PLACEHOLDER) == 2

    def test_regex_metacharacter_term_redacted_literally(self) -> None:
        result = sr.redact_text("prefix a.b*c suffix", ("a.b*c",))
        assert "a.b*c" not in result
        # A literal-unrelated string that would match if '.' and '*' were
        # regex metacharacters must survive untouched.
        untouched = sr.redact_text("prefix axbyc suffix", ("a.b*c",))
        assert untouched == "prefix axbyc suffix"


class TestRedactStructure:
    def test_redacts_nested_strings(self) -> None:
        payload = {"tool_input": {"content": "has alpha in it"}, "other": ["alpha", "clean"]}
        result = sr.redact_structure(payload, ("alpha",))
        assert "alpha" not in str(result)

    def test_non_string_values_untouched(self) -> None:
        payload = {"count": 5, "flag": True, "nothing": None}
        result = sr.redact_structure(payload, ("alpha",))
        assert result == payload

    def test_empty_terms_returns_equivalent_structure(self) -> None:
        payload = {"a": ["b", "c"], "d": "e"}
        assert sr.redact_structure(payload, ()) == payload


class TestActiveSecretTerms:
    def test_uninitialized_project_context_returns_empty(self) -> None:
        sr.reset_active_path_cache()
        with patch(
            "claude_code_hooks_daemon.core.project_context.ProjectContext._initialized", False
        ):
            assert sr.get_active_secret_terms() == ()

    def test_resolves_and_caches_configured_path(self, tmp_path: Path) -> None:
        sr.reset_active_path_cache()
        sr.reset_terms_cache()
        secret_file = tmp_path / ".claude" / "block-words.secret"
        secret_file.parent.mkdir(parents=True)
        secret_file.write_text("alpha\n")

        with (
            patch(
                "claude_code_hooks_daemon.core.project_context.ProjectContext._initialized", True
            ),
            patch(
                "claude_code_hooks_daemon.core.project_context.ProjectContext.project_root",
                return_value=tmp_path,
            ),
            patch(
                "claude_code_hooks_daemon.core.project_context.ProjectContext.config_path",
                return_value=tmp_path / ".claude" / "hooks-daemon.yaml",
            ),
        ):
            result = sr.get_active_secret_terms()
        assert result == ("alpha",)

    def test_reset_active_path_cache_forces_re_resolution(self, tmp_path: Path) -> None:
        sr.reset_active_path_cache()
        sr.reset_terms_cache()
        with patch(
            "claude_code_hooks_daemon.core.project_context.ProjectContext._initialized", False
        ):
            assert sr.get_active_secret_terms() == ()
        sr.reset_active_path_cache()
        secret_file = tmp_path / ".claude" / "block-words.secret"
        secret_file.parent.mkdir(parents=True)
        secret_file.write_text("beta\n")
        with (
            patch(
                "claude_code_hooks_daemon.core.project_context.ProjectContext._initialized", True
            ),
            patch(
                "claude_code_hooks_daemon.core.project_context.ProjectContext.project_root",
                return_value=tmp_path,
            ),
            patch(
                "claude_code_hooks_daemon.core.project_context.ProjectContext.config_path",
                return_value=tmp_path / ".claude" / "hooks-daemon.yaml",
            ),
        ):
            assert sr.get_active_secret_terms() == ("beta",)

    def test_a_config_that_fails_schema_validation_goes_inert_rather_than_raising(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A config the model REJECTS must make the feature inert, not raise.

        `get_active_secret_terms` is documented as never raising, and every
        caller is a leak-vector site on a live path -- the router, the front
        controller's error log, payload capture, the transcript archiver. The
        resolver caught `OSError` and `RuntimeError`, but pydantic's
        `ValidationError` is a `ValueError`, so a config carrying a key the
        installed schema does not know propagated straight through the
        "never raises" boundary and out of whatever was being routed.

        Without the fix this test does not fail an assertion -- it ERRORS with
        that ValidationError, which is the defect stated exactly.
        """
        # `track_plans_in_project` belongs under `options:`; at handler level it
        # is an extra field and HandlerConfig forbids extras.
        (tmp_path / ".claude").mkdir()
        (tmp_path / ".claude" / "hooks-daemon.yaml").write_text(
            'version: "1.0"\n'
            "handlers:\n"
            "  pre_tool_use:\n"
            "    markdown_organization:\n"
            "      enabled: true\n"
            "      track_plans_in_project: CLAUDE/Plan\n"
        )

        with (
            patch(
                "claude_code_hooks_daemon.core.project_context.ProjectContext._initialized", True
            ),
            patch(
                "claude_code_hooks_daemon.core.project_context.ProjectContext.project_root",
                return_value=tmp_path,
            ),
            patch(
                "claude_code_hooks_daemon.core.project_context.ProjectContext.config_path",
                return_value=tmp_path / ".claude" / "hooks-daemon.yaml",
            ),
        ):
            with caplog.at_level(logging.WARNING, logger=sr.logger.name):
                assert sr.get_active_secret_terms() == ()

        # Going inert means no terms are matched, which weakens the guard this
        # module exists to power -- so it is reported at WARNING, not debug.
        assert any(
            record.levelno == logging.WARNING and "default word list" in record.getMessage()
            for record in caplog.records
        )

    def test_malformed_yaml_also_goes_inert_rather_than_raising(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The commonest unreadable config of all, and the first fix missed it.

        Plan 00405 N9 widened the catch to `ValueError`, reasoning that pydantic's
        `ValidationError` is one. `yaml.YAMLError` is NOT -- it derives straight
        from `Exception` -- so a config with a syntax error still sailed through
        a boundary documented as never raising. A schema mismatch needs a
        version skew to produce; a stray tab or an unclosed quote needs a typo,
        which makes this the MORE likely half and it was the half left open.
        """
        (tmp_path / ".claude").mkdir()
        (tmp_path / ".claude" / "hooks-daemon.yaml").write_text(
            'version: "1.0"\nhandlers:\n  pre_tool_use:\n   bad: [unclosed\n'
        )

        with (
            patch(
                "claude_code_hooks_daemon.core.project_context.ProjectContext._initialized", True
            ),
            patch(
                "claude_code_hooks_daemon.core.project_context.ProjectContext.project_root",
                return_value=tmp_path,
            ),
            patch(
                "claude_code_hooks_daemon.core.project_context.ProjectContext.config_path",
                return_value=tmp_path / ".claude" / "hooks-daemon.yaml",
            ),
        ):
            with caplog.at_level(logging.WARNING, logger=sr.logger.name):
                assert sr.get_active_secret_terms() == ()

        assert any(record.levelno == logging.WARNING for record in caplog.records)

    def test_a_config_that_cannot_be_read_says_so_at_warning(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """00466 N29: an OSError goes inert exactly like a bad config does.

        It was logged at debug on the reasoning that it meant "nothing
        configured", but a missing config loads the defaults without raising.
        An OSError means a config that is there and cannot be read, and the
        guard is left with no terms either way.
        """
        with (
            patch(
                "claude_code_hooks_daemon.core.project_context.ProjectContext._initialized", True
            ),
            patch(
                "claude_code_hooks_daemon.core.project_context.ProjectContext.project_root",
                return_value=tmp_path,
            ),
            patch(
                "claude_code_hooks_daemon.core.project_context.ProjectContext.config_path",
                return_value=tmp_path / ".claude" / "hooks-daemon.yaml",
            ),
            patch(
                "claude_code_hooks_daemon.config.models.Config.load_or_default",
                side_effect=PermissionError("denied"),
            ),
        ):
            with caplog.at_level(logging.WARNING, logger=sr.logger.name):
                assert sr.get_active_secret_terms() == ()

        assert any(
            record.levelno == logging.WARNING and "default word list" in record.getMessage()
            for record in caplog.records
        )

    def _terms_with_broken_config(
        self, tmp_path: Path, config_text: str, word_list: str, terms: str
    ) -> tuple[str, ...]:
        """Terms resolved while the project config fails to load (ledger 00466 N43)."""
        sr.reset_active_path_cache()
        sr.reset_terms_cache()
        (tmp_path / ".claude").mkdir(exist_ok=True)
        (tmp_path / ".claude" / "hooks-daemon.yaml").write_text(config_text)
        (tmp_path / word_list).write_text(terms)
        with (
            patch(
                "claude_code_hooks_daemon.core.project_context.ProjectContext._initialized", True
            ),
            patch(
                "claude_code_hooks_daemon.core.project_context.ProjectContext.project_root",
                return_value=tmp_path,
            ),
            patch(
                "claude_code_hooks_daemon.core.project_context.ProjectContext.config_path",
                return_value=tmp_path / ".claude" / "hooks-daemon.yaml",
            ),
        ):
            return sr.get_active_secret_terms()

    def test_a_config_that_fails_to_load_still_redacts_with_the_default_word_list(
        self, tmp_path: Path
    ) -> None:
        """A config typo is ordinary; it must not turn redaction off (N43)."""
        terms = self._terms_with_broken_config(
            tmp_path,
            'version: "1.0"\nhandlers:\n  pre_tool_use:\n   bad: [unclosed\n',
            sr.DEFAULT_SECRET_WORD_LIST_PATH,
            "alpha\n",
        )
        assert terms == ("alpha",)

    def test_a_schema_rejected_config_still_redacts_with_the_default_word_list(
        self, tmp_path: Path
    ) -> None:
        terms = self._terms_with_broken_config(
            tmp_path,
            'version: "1.0"\nhandlers:\n  pre_tool_use:\n    markdown_organization:\n'
            "      enabled: true\n      stale_key: x\n",
            sr.DEFAULT_SECRET_WORD_LIST_PATH,
            "beta\n",
        )
        assert terms == ("beta",)

    def test_a_broken_config_still_honours_a_configured_word_list_path(
        self, tmp_path: Path
    ) -> None:
        """The path is read from the raw YAML when the rest of it does not validate."""
        terms = self._terms_with_broken_config(
            tmp_path,
            'version: "1.0"\nhandlers:\n  pre_tool_use:\n    sensitive_content:\n'
            "      options:\n        secret_word_list_path: custom-terms.txt\n"
            "    markdown_organization:\n      enabled: true\n      stale_key: x\n",
            "custom-terms.txt",
            "gamma\n",
        )
        assert terms == ("gamma",)


class TestConfiguredWordListPathReachesEveryLeakVector:
    """A non-default ``secret_word_list_path`` must be honoured by redaction.

    Plan 00466 N14: the resolver read the handler block as a dict, but
    ``Config`` hands every block over as a ``HandlerConfig``, so a configured
    path was never seen and redaction always used the default list. This
    repository was unaffected only because its configured path IS the
    default -- so every test here uses a path that is not.
    """

    _TERM = "zzqx-custom-list-term"
    _WORD_LIST = "config/private/terms.txt"

    def _project(self, tmp_path: Path) -> Path:
        (tmp_path / ".claude").mkdir()
        (tmp_path / ".claude" / "hooks-daemon.yaml").write_text(
            'version: "1.0"\n'
            "handlers:\n"
            "  pre_tool_use:\n"
            "    sensitive_content:\n"
            "      enabled: true\n"
            "      options:\n"
            f"        secret_word_list_path: {self._WORD_LIST}\n"
        )
        word_list = tmp_path / self._WORD_LIST
        word_list.parent.mkdir(parents=True)
        word_list.write_text(f"{self._TERM}\n")
        return tmp_path

    @staticmethod
    def _context(project_root: Path) -> ExitStack:
        stack = ExitStack()
        target = "claude_code_hooks_daemon.core.project_context.ProjectContext"
        stack.enter_context(patch(f"{target}._initialized", True))
        stack.enter_context(patch(f"{target}.project_root", return_value=project_root))
        stack.enter_context(
            patch(
                f"{target}.config_path",
                return_value=project_root / ".claude" / "hooks-daemon.yaml",
            )
        )
        return stack

    def test_active_terms_come_from_the_configured_path(self, tmp_path: Path) -> None:
        with self._context(self._project(tmp_path)):
            assert sr.get_active_secret_terms() == (self._TERM,)

    def test_term_is_redacted_from_a_captured_payload(self, tmp_path: Path) -> None:
        from claude_code_hooks_daemon.daemon.payload_capture import capture_payload

        project_root = self._project(tmp_path)
        capture_dir = tmp_path / "captures"
        hook_input = {"tool_name": "Write", "tool_input": {"content": f"has {self._TERM}"}}

        with self._context(project_root):
            written = capture_payload(
                enabled=True,
                events=[],
                capture_dir=capture_dir,
                event="PreToolUse",
                hook_input=hook_input,
                secret_terms=sr.get_active_secret_terms(),
            )

        assert written is not None
        captured = written.read_text(encoding="utf-8")
        assert self._TERM not in captured
        assert sr.REDACTED_PLACEHOLDER in captured

    def test_term_is_redacted_from_the_router_debug_log(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        from claude_code_hooks_daemon.core.event import EventType
        from claude_code_hooks_daemon.core.router import EventRouter

        hook_input = {"tool_name": "Write", "tool_input": {"content": f"has {self._TERM}"}}
        with self._context(self._project(tmp_path)):
            with caplog.at_level(logging.DEBUG, logger="claude_code_hooks_daemon.core.router"):
                EventRouter().route(EventType.PRE_TOOL_USE, hook_input)

        assert "PRE_TOOL_USE hook_input" in caplog.text
        assert self._TERM not in caplog.text
        assert sr.REDACTED_PLACEHOLDER in caplog.text


class TestProjectSecretTerms:
    """Resolution for a process that never initialises ProjectContext."""

    def test_reads_the_list_the_config_names(self, tmp_path: Path) -> None:
        (tmp_path / "words.txt").write_text("alpha-term\n")
        config = tmp_path / "hooks-daemon.yaml"
        config.write_text(
            "handlers:\n  pre_tool_use:\n    sensitive_content:\n      options:\n"
            "        secret_word_list_path: words.txt\n"
        )
        assert sr.project_secret_terms(tmp_path, config) == ("alpha-term",)

    def test_a_config_that_does_not_parse_still_uses_the_default_path(self, tmp_path: Path) -> None:
        default = tmp_path / sr.DEFAULT_SECRET_WORD_LIST_PATH
        default.parent.mkdir(parents=True, exist_ok=True)
        default.write_text("beta-term\n")
        config = tmp_path / "hooks-daemon.yaml"
        config.write_text("handlers: [unclosed\n")
        assert sr.project_secret_terms(tmp_path, config) == ("beta-term",)

    def test_a_missing_list_is_no_terms(self, tmp_path: Path) -> None:
        assert sr.project_secret_terms(tmp_path, tmp_path / "absent.yaml") == ()

    def test_an_unreadable_list_raises(self, tmp_path: Path) -> None:
        (tmp_path / "words.txt").mkdir()
        config = tmp_path / "hooks-daemon.yaml"
        config.write_text(
            "handlers:\n  pre_tool_use:\n    sensitive_content:\n      options:\n"
            "        secret_word_list_path: words.txt\n"
        )
        with pytest.raises(sr.SecretWordListUnreadableError):
            sr.project_secret_terms(tmp_path, config)


_PARITY_RESPONSES = (
    "plain text with nothing to hide",
    "alpha beta alpha ALPHA Alpha",
    "abcd and abcd",
    "xx some-host yy some_host zz",
    "/home/someone/project and home_someone_project",
    "aaaa",
    "",
)
_PARITY_TERM_SETS: tuple[tuple[str, ...], ...] = (
    (),
    ("alpha",),
    ("abc", "bcd"),
    ("bcd", "abc"),
    ("abcd", "bc"),
    ("some-host",),
    ("/home/someone/project",),
    ("a",),
    ("", "beta"),
    ("alpha", "[REDACTED]"),
)


def _render(text: str, terms: tuple[str, ...]) -> str:
    """Build the output from slices of ``text`` and the placeholder only."""
    source = text + sr.REDACTED_PLACEHOLDER
    return "".join(source[i] for i in sr.redaction_index_map(text, terms))


class TestRedactionIndexMapParity:
    """The index map must reproduce ``redact_text`` byte for byte."""

    @pytest.mark.parametrize("text", _PARITY_RESPONSES)
    @pytest.mark.parametrize("terms", _PARITY_TERM_SETS)
    def test_matches_redact_text(self, text: str, terms: tuple[str, ...]) -> None:
        assert _render(text, terms) == sr.redact_text(text, terms)

    def test_seeded_random_cases_match_redact_text(self) -> None:
        rng = random.Random(20261220)
        alphabet = "abcdx-_/. \u00df\u0130\u0131\u212a[]"
        for _ in range(500):
            terms = tuple(
                "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 14)))
                for _ in range(rng.randint(0, 4))
            )
            text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 120)))
            assert _render(text, terms) == sr.redact_text(text, terms), (text, terms)

    def test_term_never_appears_in_rendered_output(self) -> None:
        rendered = _render("keep SECRET-one and secret_one", ("secret-one",))
        assert "secret" not in rendered.lower()

    def test_map_indexes_only_text_and_placeholder(self) -> None:
        text = "an alpha here"
        index_map = sr.redaction_index_map(text, ("alpha",))
        assert all(0 <= i < len(text) + len(sr.REDACTED_PLACEHOLDER) for i in index_map)


@pytest.fixture(autouse=True)
def _reset_module_caches() -> Generator[None, None, None]:
    """Isolate every test from the process-lifetime caches this module keeps."""
    sr.reset_terms_cache()
    sr.reset_active_path_cache()
    yield
    sr.reset_terms_cache()
    sr.reset_active_path_cache()
