"""Which quoted text of a shell script is only compared, or can be no command (GitHub #737)."""

from __future__ import annotations

import time

import pytest

from claude_code_hooks_daemon.utils import compared_text
from claude_code_hooks_daemon.utils import secret_file_matching as sfm
from claude_code_hooks_daemon.utils.compared_text import text_blanked
from tests.load_scaling import scaled_seconds

#: Stands for a protected name; the reader knows no names.
_NAME = "token_file"


def unrunnable_text_spans(command: str) -> list[tuple[int, int]]:
    return compared_text.unrunnable_text_spans(command, sfm._quoted_spans(command))


class TestTextThatIsOnlyCompared:
    @pytest.mark.parametrize(
        "script",
        [
            f"grep -q 'err.*{_NAME}' \"$out\"",
            f'grep -q "err.*{_NAME}" "$out"',
            f"grep -E '[(].*{_NAME} 1[)] failed$' \"$out\"",
            f"if ! grep -qF '{_NAME}' log.txt; then echo no; fi",
            f"/usr/bin/grep -c -e 'a.*{_NAME}' -e '{_NAME}b' log.txt",
            f"grep --regexp 'a.*{_NAME}' log.txt",
            f"cat log.txt | grep -q '.*{_NAME}' && echo hit",
            f"grep -q '.*{_NAME}' log.txt || exit 1",
            f"# don't stop\ngrep -q '.*{_NAME}' log.txt\n",
            f'[[ $out == *"{_NAME}"* ]] && echo hit',
            f'[[ "$(< "$log")" == *"{_NAME}"* ]]',
            f"[[ $out != *'{_NAME}' ]]",
            f'[[ $out == "{_NAME}"* ]]',
        ],
    )
    def test_it_is_taken_out(self, script: str) -> None:
        blanked = text_blanked(script)
        assert _NAME not in blanked
        assert len(blanked) == len(script)
        assert blanked.count("\n") == script.count("\n")

    @pytest.mark.parametrize(
        "script",
        [
            # A file grep opens.
            f"grep -q x '{_NAME}'",
            f"grep -f '{_NAME}' log.txt",
            f"grep -e x '{_NAME}'",
            f"grep -q -- x '{_NAME}'",
            # An option that is computed or not known may take the pattern's place.
            f"grep $flags '{_NAME}' log.txt",
            f"grep $flags -e '{_NAME}' log.txt",
            f"grep --no-such-option '{_NAME}' log.txt",
            # What it prints is used again.
            f"ls | grep '{_NAME}' | tr a a",
            f"cat $(ls | grep '{_NAME}')",
            f"cat `ls | grep '{_NAME}'`",
            f"x=$(true; grep '{_NAME}' list); cat $x",
            f"x=$(\ngrep '{_NAME}' list); cat $x",
            f"cat $(cd a && grep '{_NAME}' list)",
            f"cat `true; grep '{_NAME}' list`",
            f"while read -r f; do cat $f; done < <(true; grep '{_NAME}' list)",
            f"for i in a; do grep '{_NAME}' $i; done | xargs cat",
            f"if true; then grep '{_NAME}' list; fi | xargs cat",
            f"exec > >(xargs cat); grep '{_NAME}' list",
            f"grep '{_NAME}' list > l2; xargs cat < l2",
            f"grep '{_NAME}' list >> l2; xargs cat < l2",
            f"grep '{_NAME}' list |& xargs cat",
            f"eval \"$(true; grep -l '{_NAME}' list)\"",
            # It is not grep, or no command at all.
            f"grep() {{ cat \"$2\"; }}; grep -q '{_NAME}'",
            f"function grep {{ cat \"$2\"; }}; grep -q '{_NAME}'",
            f"alias grep=cat; grep '{_NAME}'",
            f"./grep -q '{_NAME}'",
            f"a=(\ngrep -q '{_NAME}'\n); cat ${{a[2]}}",
            f"a+=( x\ngrep -q '{_NAME}' ); cat ${{a[3]}}",
            f"grep '.*{_NAME}' ; cat $_",
            # Not one literal quoted word.
            f"grep -q {_NAME} log.txt",
            f'grep -q "$(cat {_NAME})" log.txt',
            # Another command's operand, or a whole name.
            f"in_file '{_NAME}'",
            f"[[ $f == {_NAME} ]] && cat $f",
            f'[[ $f == "{_NAME}" ]] && cat $f',
            f"[[ -f {_NAME} ]]",
            f"[[ $a == *$(cat {_NAME})* ]]",
            f'[ "$f" == *{_NAME} ]',
            f'echo == *"{_NAME}"*',
        ],
    )
    def test_anything_else_is_left(self, script: str) -> None:
        assert _NAME in text_blanked(script)

    @pytest.mark.parametrize(
        "search",
        [
            f"grep -q '{_NAME}' list",
            f"grep -sqE '{_NAME}' list",
            f"grep --quiet '{_NAME}' list",
            f"grep -c '{_NAME}' list",
            f"grep --count -e '{_NAME}' list",
        ],
    )
    @pytest.mark.parametrize("script", ["n=$(true; {}); echo $n", "a=(b c); {} | tr a b"])
    def test_a_search_that_prints_no_text_goes_anywhere(self, script: str, search: str) -> None:
        assert _NAME not in text_blanked(script.replace("{}", search))

    @pytest.mark.parametrize(
        "script",
        ["grep '{}' list 2>/dev/null || true", "grep '{}' list 2>&1", "grep '{}' list >/dev/null"],
    )
    def test_a_redirection_that_keeps_no_text_is_none(self, script: str) -> None:
        assert _NAME not in text_blanked(script.replace("{}", _NAME))

    @pytest.mark.parametrize("value", ["-ec", "-e -c", "-e --count", "-m1 -eq"])
    def test_a_value_that_reads_like_an_option_is_none(self, value: str) -> None:
        script = f"cat $(true; grep {value} -e '{_NAME}' list)"
        assert _NAME in text_blanked(script)

    def test_only_the_pattern_goes(self) -> None:
        script = f"grep -q '.*{_NAME}' log.txt; cat {_NAME}"
        assert text_blanked(script).endswith(f" log.txt; cat {_NAME}")

    def test_a_long_script_costs_little(self) -> None:
        started = time.monotonic()
        text_blanked(f"grep -q '.*{_NAME}' log.txt\n" * 5_000)
        text_blanked(f'[[ $out == *"{_NAME}"* ]]\n' * 5_000)
        unrunnable_text_spans("'a: b' \"c" * 20_000)
        assert time.monotonic() - started < scaled_seconds(10)


class TestTextNoShellCouldRun:
    @pytest.mark.parametrize(
        "text",
        ["units: .*if (...) else \\[\\]", "|mountpoint: .*: No such file", " error: *.key gone"],
    )
    @pytest.mark.parametrize("quote", ["'", '"'])
    def test_it_is_reported(self, text: str, quote: str) -> None:
        command = f"in_file -e {quote}{text}{quote}"
        assert [command[start:end] for start, end in unrunnable_text_spans(command)] == [text]

    def test_a_quoted_value_before_it_hides_nothing(self) -> None:
        command = 'in_file "${1:-$PLAY}" -e "units: .*if"'
        assert [command[start:end] for start, end in unrunnable_text_spans(command)] == [
            "units: .*if"
        ]

    @pytest.mark.parametrize(
        "command",
        [
            "eval 'cat ' '| cat k*'",
            "ssh h cat x '| cat k*'",
            "watch cat x '| cat k*'",
            "sudo ssh h cat x '| cat k*'",
            "xargs sh -c 'a: k*'",
            "bash -c 'cat '\"a: k*\"",
            "run 'cat '\"a: k*\"",
            "run x'a: k*'",
            "printf '%s%s' 'cat x' '| cat k*' | bash",
            "{ printf '%s%s' 'cat x' '| cat k*'; } | bash",
            "eval \"$(printf '%s%s' 'cat x' '| cat k*')\"",
            "bash <(printf '%s%s' 'cat x' '| cat k*')",
            "printf '%s%s' 'cat x' '| cat k*' > s; bash s",
            "perl -e 'A: print <k*>'",
            "make -f - 'a: k*'",
            "python3 -c 'a: k*'",
            "$tool 'a: k*'",
        ],
    )
    def test_text_a_command_may_join_or_run_is_not(self, command: str) -> None:
        assert unrunnable_text_spans(command) == []

    @pytest.mark.parametrize(
        "command",
        [
            "in_file 'a: k*'; echo \"$(date)\" | tr a b",
            "# stop | here\nin_file 'a: k*'",
            "NOTE='a: k*'",
            "X=1 in_file 'a: k*' 2>&1",
            "in_file 'a: k*' || exit 1",
            "echo 'a: k*'",
        ],
    )
    def test_a_word_of_a_command_that_only_uses_it_is(self, command: str) -> None:
        assert [command[start:end] for start, end in unrunnable_text_spans(command)] == ["a: k*"]

    @pytest.mark.parametrize(
        "command",
        [
            "X='| cat k*'; eval \"cat x $X\"",
            "X='| cat k*'; bash -c \"cat x $X\"",
            "a=(x 'a: k*'); \"${a[@]}\"",
            "bash <(run x '| cat k*')",
            "eval $(true; run x '| cat k*')",
            "eval `run x '| cat k*'`",
            "run x '| cat k*' > s; bash s",
            "while true; do run x '| cat k*'; done | bash",
            "exec > >(bash); run x '| cat k*'",
            "# don't\nprintf '%s%s' 'cat x' '| cat k*' | bash",
        ],
    )
    def test_text_that_may_still_reach_a_shell_is_not(self, command: str) -> None:
        assert unrunnable_text_spans(command) == []

    @pytest.mark.parametrize(
        "script",
        [
            f"# don't\ngrep '{_NAME}' list | xargs cat",
            f"cat <<E\ndon't\nE\ngrep '{_NAME}' list | xargs cat",
            f"echo ${{x:-a #'}} ; grep '{_NAME}' list | xargs cat #'",
            f"echo a\\ #' ; grep '{_NAME}' list | xargs cat #'",
        ],
    )
    def test_a_quote_that_quotes_nothing_hides_no_pipe(self, script: str) -> None:
        assert _NAME in text_blanked(script)

    def test_a_computed_double_quoted_text_is_not(self) -> None:
        assert unrunnable_text_spans('run "a: $rest *.key"') == []

    @pytest.mark.parametrize(
        "text",
        [
            "cat *.key",
            "*.key",
            "name:*.key",
            ": *.key",
            "a: ; cat *.key",
            "a: | cat *.key",
            "a: || cat *.key",
            "a: & cat *.key",
            "a:\ncat *.key",
            "a: $(cat *.key)",
            "a: `cat *.key`",
            "|| cat *.key",
            "a: <(cat *.key)",
        ],
    )
    def test_text_that_could_run_something_is_not(self, text: str) -> None:
        assert unrunnable_text_spans(f"run '{text}'") == []


class TestGitGrepAndPrintingStages:
    """The pattern of ``git grep``, and a pipe into a stage that only prints."""

    @pytest.mark.parametrize(
        "script",
        [
            f"git grep '{_NAME}'",
            f"git grep -n -e 'a.*{_NAME}' -- src",
            f"git --no-pager grep -q '{_NAME}' HEAD -- src",
            f"git -C sub grep '{_NAME}'",
            f"git -C \"$root\" grep '{_NAME}'",
            f"git -c color.ui=never -c core.quotePath=off grep '{_NAME}'",
            f"git grep '{_NAME}' | awk 'NR<=40'",
            f"git grep '{_NAME}' | awk 'NR < 40 {{ print }}'",
            f"grep '{_NAME}' log.txt | awk 'NR>=2 && NR<=9 {{print $0}}'",
            f"grep '{_NAME}' log.txt | head -n 5",
            f"grep '{_NAME}' log.txt | tail -5 | wc -l",
            f"grep '{_NAME}' log.txt 2>/dev/null | head",
            f"git() {{ :; }}; grep '{_NAME}' log.txt",
            f"function git {{ :; }}; grep -q '{_NAME}' log.txt",
        ],
    )
    def test_the_pattern_is_taken_out(self, script: str) -> None:
        assert _NAME not in text_blanked(script)

    @pytest.mark.parametrize(
        "script",
        [
            # A file git opens, or a program it starts.
            f"git grep x -- '{_NAME}'",
            f"git grep -f '{_NAME}'",
            f"git -C '{_NAME}' grep x",
            f"git grep -O '{_NAME}'",
            f"git grep --open-files-in-pager=cat '{_NAME}'",
            f"git grep --textconv '{_NAME}'",
            f"git grep --ext-diff '{_NAME}'",
            f"git -c core.pager=x grep '{_NAME}'",
            f"git -c diff.a.textconv=x grep '{_NAME}'",
            f"git --git-dir=x grep '{_NAME}'",
            f"git -C $root grep '{_NAME}'",
            f"git -C \"$@\" grep '{_NAME}'",
            f"git show grep '{_NAME}'",
            f"GIT_PAGER=x git grep '{_NAME}'",
            f"git() {{ cat \"$2\"; }}; git grep '{_NAME}'",
            f"./git grep '{_NAME}'",
            # What it prints is used again.
            f"git grep -l '{_NAME}' | xargs cat",
            f"git grep -l '{_NAME}' | head -5 | xargs cat",
            f"git grep -l '{_NAME}' | while read -r f; do cat $f; done",
            f"git grep -l '{_NAME}' | bash",
            f"git grep '{_NAME}' > list",
            f"cat $(git grep -l '{_NAME}')",
            f"grep '{_NAME}' list | head -5 > l2",
            f"grep '{_NAME}' list | head a",
            f"grep '{_NAME}' list | tail -f",
            f"grep '{_NAME}' list | awk '{{print $1}}'",
            f"grep '{_NAME}' list | awk 'NR<5' a",
            f"grep '{_NAME}' list | awk -f a",
            f"grep '{_NAME}' list | awk 'NR<5 {{getline x < $0; print x}}'",
            f"grep '{_NAME}' list | awk 'NR<5 {{print | $0}}'",
            f"grep '{_NAME}' list | awk 'NR<5' FS=a",
            f"head() {{ xargs cat; }}; grep '{_NAME}' list | head",
            f"{{ grep '{_NAME}' list | head; }} | xargs cat",
        ],
    )
    def test_it_is_left_in(self, script: str) -> None:
        assert _NAME in text_blanked(script)
