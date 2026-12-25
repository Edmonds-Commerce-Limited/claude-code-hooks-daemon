"""Tests for ``named_file_reads``: a command segment read for the words that can name a file."""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.utils.named_file_reads import read_segment, split_redirections


class TestSplitRedirections:
    def test_an_output_target_is_dropped_and_an_input_source_kept(self) -> None:
        parts = split_redirections(["cat", ">", "out", "<", "in", "2>&1", "x"])
        assert parts.command_words == ("cat", "x")
        assert parts.inputs == ("in",)

    @pytest.mark.parametrize("word", [">out", ">>out", ">|out", "&>out", "2>out", "{fd}>out"])
    def test_a_glued_output_redirect_is_dropped(self, word: str) -> None:
        parts = split_redirections(["echo", word])
        assert parts.command_words == ("echo",)
        assert parts.inputs == ()

    @pytest.mark.parametrize("word", ["<in", "<>in", "0<in", "3<in", "{fd}<in"])
    def test_a_glued_input_source_is_kept(self, word: str) -> None:
        parts = split_redirections(["cat", word])
        assert parts.command_words == ("cat",)
        assert parts.inputs == ("in",)

    def test_a_here_string_is_set_apart_and_a_heredoc_delimiter_dropped(self) -> None:
        parts = split_redirections(["sh", "<<<", "'cat x'", "<<", "EOF", "<<-EOT"])
        assert parts.command_words == ("sh",)
        assert parts.here_strings == ("'cat x'",)
        assert parts.inputs == ()

    def test_a_descriptor_duplication_names_no_file(self) -> None:
        parts = split_redirections(["cat", "<&3", ">&2", "x"])
        assert parts.command_words == ("cat", "x")
        assert parts.inputs == ()

    def test_a_quoted_operator_is_a_plain_word(self) -> None:
        parts = split_redirections(["echo", "'>'", '">"'])
        assert parts.command_words == ("echo", "'>'", '">"')


class TestReadSegment:
    def test_a_no_content_verb_judges_only_its_input_sources(self) -> None:
        reading = read_segment("ls -l a.txt < b.txt", output_escapes=False)
        assert reading.judged == "b.txt"

    def test_another_verb_judges_every_word_but_its_output_targets(self) -> None:
        reading = read_segment("cat a.txt > out.txt", output_escapes=False)
        assert reading.judged == "cat a.txt"

    def test_an_output_that_escapes_withdraws_the_no_content_exemption(self) -> None:
        reading = read_segment("ls a.txt", output_escapes=True)
        assert reading.judged == "ls a.txt"

    def test_a_wrapper_is_read_past(self) -> None:
        assert read_segment("sudo nice rm a.txt", output_escapes=False).judged == ""
        assert read_segment("sudo nice cp a.txt b", output_escapes=False).judged != ""

    def test_a_segment_whose_words_cannot_be_read_is_judged_as_written(self) -> None:
        reading = read_segment('ls "$(cat a.txt)"', output_escapes=False)
        assert reading.judged == 'ls "$(cat a.txt)"'

    def test_a_process_substitution_is_judged_as_written(self) -> None:
        reading = read_segment("echo <(ls a.txt)", output_escapes=False)
        assert "a.txt" in reading.judged

    def test_an_assignment_alone_names_nothing(self) -> None:
        assert read_segment("F=a.txt", output_escapes=False).judged == ""

    def test_the_spelled_form_removes_quotes_and_backslashes(self) -> None:
        reading = read_segment('cat to"pic".m\\d', output_escapes=False)
        assert reading.spelled == "cat topic.md"

    def test_a_quoted_glob_stays_as_written(self) -> None:
        assert read_segment("cat '*.md'", output_escapes=False).spelled == "cat '*.md'"

    @pytest.mark.parametrize(
        "segment",
        ["git add -p", "git add --patch x", "git add -i", "git add -pu", "git -C . add -e"],
    )
    def test_an_interactive_git_add_is_flagged(self, segment: str) -> None:
        assert read_segment(segment, output_escapes=False).interactive_add is True

    @pytest.mark.parametrize(
        "segment", ["git add x", "git add -A", "git commit -p", "git add -- -p"]
    )
    def test_a_plain_git_add_is_not_flagged(self, segment: str) -> None:
        assert read_segment(segment, output_escapes=False).interactive_add is False

    def test_a_here_string_to_a_shell_is_code_and_to_a_data_reader_is_not(self) -> None:
        assert read_segment("sh <<< 'cat x'", output_escapes=False).stdin_code == ("'cat x'",)
        assert read_segment("cat <<< 'cat x'", output_escapes=False).stdin_code == ()
