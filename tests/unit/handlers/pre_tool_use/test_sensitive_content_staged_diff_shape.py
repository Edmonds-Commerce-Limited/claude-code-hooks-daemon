"""Commit-time scans cover every staged text file, whatever the diff shape.

Repository attributes and diff configuration change how git prints a diff:
whether a text file is called binary, how the file headers are prefixed, and
how added lines are laid out. None of that may change which added lines are
scanned.
"""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.support.git_fixtures import git_setup_timeout

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.handlers.pre_tool_use.sensitive_content import (
    SensitiveContentHandler,
)
from claude_code_hooks_daemon.utils import secret_redaction as sr

_PATTERN = {"name": "probe-marker", "pattern": "PROBE-MARKER-[0-9]+", "description": "d"}
_HIT = "this line carries PROBE-MARKER-42\n"
_BODY = "".join(f"line number {i} of the original file\n" for i in range(10))


@pytest.fixture(autouse=True)
def _reset_state() -> Iterator[None]:
    reset_data_layer()
    sr.reset_terms_cache()
    sr.reset_active_path_cache()
    yield
    reset_data_layer()
    sr.reset_terms_cache()
    sr.reset_active_path_cache()


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        check=True,
        timeout=git_setup_timeout(),
    )


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "probe@example.invalid")
    _git(root, "config", "user.name", "T")
    _git(root, "config", "commit.gpgsign", "false")
    (root / "README.md").write_text("# repo\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "initial")
    return root


@pytest.fixture()
def handler() -> SensitiveContentHandler:
    gate = SensitiveContentHandler()
    gate._public_patterns = [_PATTERN]
    return gate


def _commit(
    repo: Path, command: str = "git commit -m x", cwd: Path | None = None
) -> dict[str, Any]:
    return {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(cwd or repo),
    }


def _stage(repo: Path, relpath: str, content: str | bytes) -> None:
    path = repo / relpath
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content)
    _git(repo, "add", relpath)


class TestAttributeForcedBinaryIsStillScanned:
    @pytest.mark.parametrize("attribute", ["-diff", "binary"])
    def test_attributes_staged_in_the_same_commit_do_not_hide_the_file(
        self, handler: SensitiveContentHandler, repo: Path, attribute: str
    ) -> None:
        _stage(repo, ".gitattributes", f"s.txt {attribute}\n")
        _stage(repo, "s.txt", _BODY + _HIT)

        assert handler.handle(_commit(repo)).decision == Decision.DENY

    @pytest.mark.parametrize("attribute", ["-diff", "binary"])
    def test_attributes_committed_earlier_do_not_hide_the_file(
        self, handler: SensitiveContentHandler, repo: Path, attribute: str
    ) -> None:
        _stage(repo, ".gitattributes", f"s.txt {attribute}\n")
        _git(repo, "commit", "-q", "-m", "attrs")
        _stage(repo, "s.txt", _BODY + _HIT)

        assert handler.handle(_commit(repo)).decision == Decision.DENY

    def test_commit_all_is_not_hidden_by_an_attribute_either(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _stage(repo, ".gitattributes", "s.txt -diff\n")
        _stage(repo, "s.txt", _BODY)
        _git(repo, "commit", "-q", "-m", "attrs and file")
        (repo / "s.txt").write_text(_BODY + _HIT)

        assert handler.handle(_commit(repo, "git commit -a -m x")).decision == Decision.DENY

    def test_a_real_binary_blob_without_a_match_is_allowed_without_a_crash(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _stage(repo, "blob.bin", b"\x00\x01\x02" * 100)

        assert handler.handle(_commit(repo)).decision == Decision.ALLOW

    def test_a_real_binary_blob_has_its_bytes_scanned(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _stage(repo, "blob.bin", b"\x00\x01\x02" * 100 + b"PROBE-MARKER-7\x00")

        assert handler.handle(_commit(repo)).decision == Decision.DENY

    def test_a_real_binary_blob_has_its_bytes_scanned_on_commit_all(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _stage(repo, "blob.bin", b"\x00\x01\x02" * 100)
        _git(repo, "commit", "-q", "-m", "blob")
        (repo / "blob.bin").write_bytes(b"\x00\x01\x02" * 100 + b"PROBE-MARKER-7\x00")

        assert handler.handle(_commit(repo, "git commit -a -m x")).decision == Decision.DENY

    def test_one_nul_byte_early_does_not_hide_a_later_match(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _stage(repo, "s.txt", b"head\x00\n" + (_BODY + _HIT).encode())

        assert handler.handle(_commit(repo)).decision == Decision.DENY


class TestDiffPrefixConfigDoesNotChangeWhatIsScanned:
    @pytest.mark.parametrize(
        ("key", "value"),
        [("diff.noprefix", "true"), ("diff.mnemonicPrefix", "true")],
    )
    def test_a_staged_file_is_scanned_under_any_prefix_setting(
        self, handler: SensitiveContentHandler, repo: Path, key: str, value: str
    ) -> None:
        _git(repo, "config", key, value)
        _stage(repo, "s.txt", _BODY + _HIT)

        assert handler.handle(_commit(repo)).decision == Decision.DENY

    @pytest.mark.parametrize(
        ("key", "value"),
        [("diff.noprefix", "true"), ("diff.mnemonicPrefix", "true")],
    )
    def test_commit_all_is_scanned_under_any_prefix_setting(
        self, handler: SensitiveContentHandler, repo: Path, key: str, value: str
    ) -> None:
        _stage(repo, "s.txt", _BODY)
        _git(repo, "commit", "-q", "-m", "file")
        _git(repo, "config", key, value)
        (repo / "s.txt").write_text(_BODY + _HIT)

        assert handler.handle(_commit(repo, "git commit -a -m x")).decision == Decision.DENY

    def test_a_file_under_a_directory_named_b_is_scanned_without_a_prefix(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _git(repo, "config", "diff.noprefix", "true")
        _stage(repo, "b/s.txt", _BODY + _HIT)

        assert handler.handle(_commit(repo)).decision == Decision.DENY

    @pytest.mark.parametrize(
        ("key", "value"),
        [
            ("diff.algorithm", "patience"),
            ("diff.algorithm", "histogram"),
            ("diff.indentHeuristic", "false"),
            ("diff.suppressBlankEmpty", "true"),
            ("diff.context", "5"),
            ("diff.interHunkContext", "9"),
            ("color.diff", "always"),
            ("color.ui", "always"),
            ("diff.relative", "true"),
            ("core.quotePath", "false"),
        ],
    )
    def test_other_diff_settings_do_not_change_the_scan(
        self, handler: SensitiveContentHandler, repo: Path, key: str, value: str
    ) -> None:
        _git(repo, "config", key, value)
        _stage(repo, "sub/s.txt", _BODY + _HIT)

        result = handler.handle(_commit(repo, cwd=repo / "sub"))

        assert result.decision == Decision.DENY


class TestAddedLinesAreNeverReadAsDiffStructure:
    def test_an_added_line_shaped_like_a_file_header_does_not_redirect_the_scan(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _stage(repo, "s.txt", "++ b/other.txt\n" + _HIT)

        assert handler.handle(_commit(repo)).decision == Decision.DENY

    def test_a_line_separator_inside_an_added_line_does_not_split_it(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _stage(repo, "s.txt", "harmless\x0cPROBE-MARKER-42\n")

        assert handler.handle(_commit(repo)).decision == Decision.DENY


class TestTypeChangesAndOddNamesAreScanned:
    def test_a_symlink_replaced_by_a_regular_file_is_scanned(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        (repo / "link").symlink_to("README.md")
        _git(repo, "add", "link")
        _git(repo, "commit", "-q", "-m", "link")
        (repo / "link").unlink()
        _stage(repo, "link", _BODY + _HIT)

        assert handler.handle(_commit(repo)).decision == Decision.DENY

    def test_a_regular_file_replaced_by_a_symlink_is_scanned(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        (repo / "README.md").unlink()
        (repo / "README.md").symlink_to("PROBE-MARKER-42")
        _git(repo, "add", "README.md")

        assert handler.handle(_commit(repo)).decision == Decision.DENY

    def test_a_new_symlink_target_string_is_scanned(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        (repo / "link").symlink_to("PROBE-MARKER-42")
        _git(repo, "add", "link")

        assert handler.handle(_commit(repo)).decision == Decision.DENY

    @pytest.mark.parametrize("name", ["café.txt", "tab\tname.txt", 'quote"name.txt'])
    def test_a_file_whose_name_git_quotes_is_scanned(
        self, handler: SensitiveContentHandler, repo: Path, name: str
    ) -> None:
        _stage(repo, name, _BODY + _HIT)

        assert handler.handle(_commit(repo)).decision == Decision.DENY


class TestSizeStandDownsAreVisible:
    @staticmethod
    def _advisory(result: Any) -> str:
        return " ".join(result.context or [])

    def test_an_over_bound_file_warns_naming_it_and_does_not_deny(
        self,
        handler: SensitiveContentHandler,
        repo: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            "claude_code_hooks_daemon.handlers.pre_tool_use.sensitive_content."
            "MAX_STAGED_FILE_BYTES",
            200,
        )
        _stage(repo, "big.txt", "x" * 150 + "\n" + _HIT * 5)

        result = handler.handle(_commit(repo))

        assert result.decision == Decision.ALLOW
        assert "big.txt" in self._advisory(result)
        assert "NOT scanned" in self._advisory(result)

    def test_a_binary_blob_over_the_bound_warns_and_is_not_fetched(
        self,
        handler: SensitiveContentHandler,
        repo: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            "claude_code_hooks_daemon.handlers.pre_tool_use.sensitive_content."
            "MAX_STAGED_FILE_BYTES",
            200,
        )
        _stage(repo, "blob.bin", b"\x00" * 1000)

        result = handler.handle(_commit(repo))

        assert result.decision == Decision.ALLOW
        assert "blob.bin" in self._advisory(result)

    def test_the_commit_bound_warns_with_a_count(
        self,
        handler: SensitiveContentHandler,
        repo: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            "claude_code_hooks_daemon.handlers.pre_tool_use.sensitive_content."
            "MAX_STAGED_TOTAL_BYTES",
            40,
        )
        for name in ("a.txt", "b.txt", "c.txt", "d.txt", "e.txt"):
            _stage(repo, name, "clean padding line of text\n")

        result = handler.handle(_commit(repo))

        assert result.decision == Decision.ALLOW
        assert "4 staged file(s)" in self._advisory(result)

    def test_which_files_fit_the_commit_bound_does_not_depend_on_diff_order(
        self,
        handler: SensitiveContentHandler,
        repo: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            "claude_code_hooks_daemon.handlers.pre_tool_use.sensitive_content."
            "MAX_STAGED_TOTAL_BYTES",
            40,
        )
        (repo / "order.txt").write_text("b.txt\na.txt\n")
        _git(repo, "config", "diff.orderFile", "order.txt")
        _stage(repo, "a.txt", "PROBE-MARKER-42 padding\n")
        _stage(repo, "b.txt", "clean padding line here\n")

        assert handler.handle(_commit(repo)).decision == Decision.DENY


class TestACommitInAnotherIndexOrRepoIsJudgedOrWarnedAbout:
    """The gate judges the index or repository the commit records, or says it did not."""

    @staticmethod
    def _judged_or_warned(result: Any) -> bool:
        return result.decision == Decision.DENY or bool(result.context)

    @staticmethod
    def _other_repo(tmp_path: Path) -> Path:
        other = tmp_path / "other"
        other.mkdir()
        _git(other, "init", "-q")
        _git(other, "config", "user.email", "probe@example.invalid")
        _git(other, "config", "user.name", "T")
        _git(other, "config", "commit.gpgsign", "false")
        (other / "README.md").write_text("# other\n")
        _git(other, "add", "-A")
        _git(other, "commit", "-q", "-m", "initial")
        _stage(other, "s.txt", _BODY + _HIT)
        return other

    def test_an_alternate_index_file_is_judged_or_warned_about(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        alternate = repo / "alt.index"
        (repo / "s.txt").write_text(_BODY + _HIT)
        subprocess.run(
            ["git", "-C", str(repo), "add", "s.txt"],
            check=True,
            capture_output=True,
            env={**__import__("os").environ, "GIT_INDEX_FILE": str(alternate)},
            timeout=git_setup_timeout(),
        )

        result = handler.handle(_commit(repo, f"GIT_INDEX_FILE={alternate} git commit -m x"))

        assert self._judged_or_warned(result)

    def test_git_dash_c_another_repository_is_judged_or_warned_about(
        self, handler: SensitiveContentHandler, repo: Path, tmp_path: Path
    ) -> None:
        other = self._other_repo(tmp_path)

        result = handler.handle(_commit(repo, f"git -C {other} commit -m x"))

        assert self._judged_or_warned(result)

    def test_a_git_dir_and_work_tree_pair_is_judged_or_warned_about(
        self, handler: SensitiveContentHandler, repo: Path, tmp_path: Path
    ) -> None:
        other = self._other_repo(tmp_path)

        result = handler.handle(
            _commit(repo, f"git --git-dir={other}/.git --work-tree={other} commit -m x")
        )

        assert self._judged_or_warned(result)

    def test_the_git_dir_environment_variable_is_judged_or_warned_about(
        self, handler: SensitiveContentHandler, repo: Path, tmp_path: Path
    ) -> None:
        other = self._other_repo(tmp_path)

        result = handler.handle(_commit(repo, f"GIT_DIR={other}/.git git commit -m x"))

        assert self._judged_or_warned(result)


class TestOtherGitLocationSettingsAreAdvisoryOnly:
    """A setting that moves what git records is named in a visible advisory, never a deny."""

    def test_an_unrelated_config_override_is_still_scanned(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _stage(repo, "s.txt", _BODY + _HIT)

        result = handler.handle(_commit(repo, "git -c user.name=x commit -m x"))

        assert result.decision == Decision.DENY


class TestOtherRecordedShapesAreJudgedWithoutCrashing:
    def test_a_clean_filter_output_is_what_is_scanned(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _stage(repo, ".gitattributes", "*.txt filter=probe\n")
        _git(repo, "config", "filter.probe.clean", "sh -c 'cat; echo PROBE-MARKER-5'")
        _stage(repo, "s.txt", _BODY)

        assert handler.handle(_commit(repo)).decision == Decision.DENY

    def test_a_mode_only_change_adds_nothing(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _stage(repo, "run.sh", _BODY)
        _git(repo, "commit", "-q", "-m", "script")
        (repo / "run.sh").chmod(0o755)
        _git(repo, "add", "run.sh")

        assert handler.handle(_commit(repo)).decision == Decision.ALLOW
        assert handler.handle(_commit(repo, "git commit -a -m x")).decision == Decision.ALLOW

    def test_a_submodule_pointer_change_adds_nothing_to_scan(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _git(
            repo,
            "update-index",
            "--add",
            "--cacheinfo",
            "160000,1111111111111111111111111111111111111111,sub",
        )

        assert handler.handle(_commit(repo)).decision == Decision.ALLOW


class TestStageNumberShapedNamesAreStillScanned:
    @pytest.mark.parametrize("name", ["1:x.txt", "2:y.bin"])
    def test_a_binary_looking_file_named_like_a_stage_lookup_is_scanned(
        self, handler: SensitiveContentHandler, repo: Path, name: str
    ) -> None:
        _stage(repo, name, b"\x00\x01" * 50 + b"PROBE-MARKER-9\x00")

        assert handler.handle(_commit(repo)).decision == Decision.DENY

    def test_a_text_file_named_like_a_stage_lookup_is_scanned(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _stage(repo, "1:x.txt", _BODY + _HIT)

        assert handler.handle(_commit(repo)).decision == Decision.DENY


_SPACED_NAMES = ("s.txt ", "two  spaces  ", "a b\tc.txt", " lead and trail ")


class TestSpacesInNamesAreKeptWhenReadingDiffHeaders:
    """A name's own trailing spaces are part of the name; only git's tab terminator is not."""

    @pytest.mark.parametrize("name", _SPACED_NAMES)
    def test_a_staged_file_is_scanned(
        self, handler: SensitiveContentHandler, repo: Path, name: str
    ) -> None:
        _stage(repo, name, _BODY + _HIT)

        assert handler.handle(_commit(repo)).decision == Decision.DENY

    @pytest.mark.parametrize("name", _SPACED_NAMES)
    def test_commit_all_is_scanned(
        self, handler: SensitiveContentHandler, repo: Path, name: str
    ) -> None:
        _stage(repo, name, _BODY)
        _git(repo, "commit", "-q", "-m", "named file")
        (repo / name).write_text(_BODY + _HIT)

        assert handler.handle(_commit(repo, "git commit -a -m x")).decision == Decision.DENY


class TestALargeFilePointerIsNamedAsNotScanned:
    """GitHub #1086: the commit records a pointer, and the content is stored elsewhere."""

    _POINTER = (
        "version https://git-lfs.github.com/spec/v1\n" f"oid sha256:{'a' * 64}\n" "size 1234\n"
    )

    @staticmethod
    def _advisory(result: Any) -> str:
        return " ".join(result.context or [])

    def test_a_new_pointer(self, handler: SensitiveContentHandler, repo: Path) -> None:
        _stage(repo, "big.bin", self._POINTER)

        result = handler.handle(_commit(repo))

        assert result.decision == Decision.ALLOW
        assert "big.bin" in self._advisory(result)
        assert "NOT scanned" in self._advisory(result)

    @pytest.mark.parametrize("size", ["1234", "99"])
    def test_a_changed_pointer(
        self, handler: SensitiveContentHandler, repo: Path, size: str
    ) -> None:
        _stage(repo, "big.bin", self._POINTER)
        _git(repo, "commit", "-q", "-m", "pointer")
        changed = self._POINTER.replace("a" * 64, "b" * 64).replace("1234", size)
        _stage(repo, "big.bin", changed)

        assert "big.bin" in self._advisory(handler.handle(_commit(repo)))

    def test_a_pointer_does_not_hide_a_finding(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _stage(repo, "a.bin", self._POINTER)
        _stage(repo, "b.txt", _HIT)

        assert handler.handle(_commit(repo)).decision == Decision.DENY

    def test_a_text_that_quotes_a_pointer_is_scanned_whole(
        self, handler: SensitiveContentHandler, repo: Path
    ) -> None:
        _stage(repo, "notes.md", "A pointer looks like this:\n" + self._POINTER)

        assert "NOT scanned" not in self._advisory(handler.handle(_commit(repo)))
