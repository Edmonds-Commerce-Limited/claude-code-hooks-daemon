"""Ledger 00474 N744 / N760: the teamchat message-verb sink grammar.

``message_sink_view`` answers one question: is the WHOLE command one plain
teamchat message-verb statement whose message arrives on stdin (a quoted
heredoc, a single-quoted here-string, or one literal ``printf``/``echo``
piped in)? If so it returns the command with the message removed, so the
teamchat words themselves are still judged; otherwise None, and nothing is
relaxed.

Invented names only; nothing here names a real protected file.
"""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.utils.message_sink import (
    MESSAGE_SINK_VERBS,
    is_message_sink_stage,
    message_sink_view,
    only_posts_literal_text,
)

#: Unicode blanks bash does NOT treat as blank, built by code point (plain ASCII source).
_NBSP = chr(0x00A0)
_LINE_SEPARATOR = chr(0x2028)
_IDEOGRAPHIC_SPACE = chr(0x3000)
_EM_SPACE = chr(0x2003)
_BODY = "prose that quotes a glob such as x.y*z and a/b/** and a name like k_e_y"


class TestTheVerbList:
    def test_exactly_the_message_verbs(self) -> None:
        assert MESSAGE_SINK_VERBS == frozenset(
            {"say", "reply", "report", "thread", "ask-human", "close", "retitle"}
        )


class TestAcceptedShapes:
    @pytest.mark.parametrize(
        ("command", "view"),
        [
            (f"teamchat report <<'EOF'\n{_BODY}\nEOF", "teamchat report"),
            (f"teamchat report <<'EOF'\n{_BODY}\nEOF\n", "teamchat report"),
            (f'teamchat say --to lead <<"MSG"\n{_BODY}\nMSG', "teamchat say --to lead"),
            (
                f"teamchat reply ev1 --verb ack <<'EOF'\n{_BODY}\nEOF",
                "teamchat reply ev1 --verb ack",
            ),
            (f"teamchat thread Q3 --note <<'EOF'\n{_BODY}\nEOF", "teamchat thread Q3 --note"),
            (f"teamchat close Q1 Q2 <<'EOF'\n{_BODY}\nEOF", "teamchat close Q1 Q2"),
            (f"teamchat retitle Q4 <<'EOF'\n{_BODY}\nEOF", "teamchat retitle Q4"),
            (
                f"teamchat ask-human --for a,b --remind-after 600 <<'EOF'\n{_BODY}\nEOF",
                "teamchat ask-human --for a,b --remind-after 600",
            ),
            (f"teamchat say --to-coordinator <<< '{_BODY}'", "teamchat say --to-coordinator"),
            (f"teamchat report <<<'{_BODY}'", "teamchat report"),
            (f"printf '%s\\n' 'head' '{_BODY}' | teamchat report", "teamchat report"),
            (f"printf '{_BODY}\\n' | teamchat say --to lead", "teamchat say --to lead"),
            (f'echo "{_BODY}" | teamchat report', "teamchat report"),
            (f"echo '{_BODY}' | teamchat reply ev9", "teamchat reply ev9"),
            (f"teamchat report --team core <<'EOF'\n{_BODY}\nEOF", "teamchat report --team core"),
            (f"teamchat say --to=lead <<'EOF'\n{_BODY}\nEOF", "teamchat say --to=lead"),
            (f"printf '{_BODY}' | timeout 60 teamchat say --to lead", "teamchat say --to lead"),
            (f"timeout 30s teamchat report <<'EOF'\n{_BODY}\nEOF", "teamchat report"),
            (f"timeout -k 5 30 teamchat report <<< '{_BODY}'", "teamchat report"),
            (f"echo '{_BODY}' | nice -n 5 nohup teamchat report", "teamchat report"),
            (f"printf '{_BODY}' | teamchat report | cut -c 1-90", "teamchat report"),
            (
                f"timeout 25 teamchat reply ev1 <<'EOF' 2>&1 | cut -c 1-90\n{_BODY}\nEOF",
                "teamchat reply ev1",
            ),
        ],
    )
    def test_shape_gives_the_view(self, command: str, view: str) -> None:
        assert message_sink_view(command) == view

    @pytest.mark.parametrize("tail", ["\n", "\n \t\n", "\n\n"])
    def test_ascii_blank_lines_after_the_closer_are_allowed(self, tail: str) -> None:
        assert message_sink_view(f"teamchat report <<'EOF'\nx\nEOF{tail}") == "teamchat report"

    @pytest.mark.parametrize("tail", [" ", "\t"])
    def test_a_closer_with_trailing_blanks_is_not_the_closer(self, tail: str) -> None:
        """Bash closes only on a line exactly equal to the delimiter."""
        assert message_sink_view(f"teamchat report <<'EOF'\nx\nEOF{tail}") is None

    @pytest.mark.parametrize("tail", ["\n", "\n \t\n", "  ", "\t\n"])
    def test_ascii_blanks_after_the_feed_are_allowed(self, tail: str) -> None:
        assert message_sink_view(f"teamchat report <<< 'x'{tail}") == "teamchat report"
        assert message_sink_view(f"printf 'x' | teamchat report{tail}") == "teamchat report"

    def test_a_body_line_that_only_starts_like_the_closer_is_body(self) -> None:
        command = f"teamchat report <<'EOF'\nEOF but not the closer\n{_BODY}\nEOF"
        assert message_sink_view(command) == "teamchat report"

    def test_a_reference_argument_stays_in_the_view(self) -> None:
        command = "teamchat reply ev1 --verb done --ref path:o/r@abc:d/f.txt <<'EOF'\nok\nEOF"
        assert message_sink_view(command) == (
            "teamchat reply ev1 --verb done --ref path:o/r@abc:d/f.txt"
        )


class TestRejectedShapes:
    """Each returns None: the command is judged whole, exactly as before."""

    @pytest.mark.parametrize(
        "command",
        [
            # Not a message verb, or not teamchat.
            f"teamchat run --plain -- bash <<'EOF'\n{_BODY}\nEOF",
            f"teamchat ping review --to a <<'EOF'\n{_BODY}\nEOF",
            f"teamchat send general <<'EOF'\n{_BODY}\nEOF",
            f"teamchat history <<'EOF'\n{_BODY}\nEOF",
            f"/usr/bin/teamchat report <<'EOF'\n{_BODY}\nEOF",
            f"command teamchat report <<'EOF'\n{_BODY}\nEOF",
            f"X=1 teamchat report <<'EOF'\n{_BODY}\nEOF",
            f"cat <<'EOF'\n{_BODY}\nEOF",
            f"tee out.txt <<'EOF'\n{_BODY}\nEOF",
            "teamchat report",
            # An unknown flag.
            f"teamchat report --file x <<'EOF'\n{_BODY}\nEOF",
            f"teamchat say --body-file=x <<'EOF'\n{_BODY}\nEOF",
            # An unquoted or dashed heredoc: bash expands or strips the body.
            f"teamchat report <<EOF\n{_BODY}\nEOF",
            f"teamchat report <<-'EOF'\n{_BODY}\nEOF",
            # No closer, or anything after it.
            f"teamchat report <<'EOF'\n{_BODY}\n",
            f"teamchat report <<'EOF'\n{_BODY}\nEOF\ncat x",
            f"teamchat report <<'EOF'\n{_BODY}\nEOF\n\necho done",
            # Words after the heredoc operator, or a second feed.
            f"teamchat report <<'EOF' --team x\n{_BODY}\nEOF",
            "teamchat report <<'A' <<'B'\nx\nA\ny\nB",
            f"printf 'x' | teamchat report <<'EOF'\n{_BODY}\nEOF",
            # A redirect, chain, pipe out, substitution or expansion anywhere.
            f"teamchat report > out.txt <<'EOF'\n{_BODY}\nEOF",
            f"teamchat report 2>&1 <<'EOF'\n{_BODY}\nEOF",
            "teamchat report < notes.txt",
            f"teamchat report <<'EOF' | bash\n{_BODY}\nEOF",
            f"teamchat report <<'EOF' && cat x\n{_BODY}\nEOF",
            f"teamchat report; teamchat report <<'EOF'\n{_BODY}\nEOF",
            "printf 'x' | teamchat report | bash",
            "printf 'x' | teamchat report > o",
            "printf 'x' | teamchat report && cat y",
            "printf 'x' || teamchat report",
            "printf 'x' |& teamchat report",
            f"teamchat say --to \"$(cat x)\" <<'EOF'\n{_BODY}\nEOF",
            f"teamchat say --to $WHO <<'EOF'\n{_BODY}\nEOF",
            f"teamchat say --to `id` <<'EOF'\n{_BODY}\nEOF",
            f"teamchat say --to a* <<'EOF'\n{_BODY}\nEOF",
            f"teamchat say --to ~x <<'EOF'\n{_BODY}\nEOF",
            f"teamchat say --to a\\ b <<'EOF'\n{_BODY}\nEOF",
            f"teamchat say --to a'b' <<'EOF'\n{_BODY}\nEOF",
            f"teamchat\tsay --to a <<'EOF'\n{_BODY}\nEOF",
            # A wrapper that is not a plain time limit, and a receipt that goes elsewhere.
            "printf 'x' | timeout $T teamchat report",
            "printf 'x' | timeout teamchat report",
            "printf 'x' | /tmp/timeout 30 teamchat report",
            "printf 'x' | env timeout 30 teamchat report",
            "printf 'x' | timeout 30 bash teamchat report",
            "printf 'x' | timeout 30 teamchat run bash",
            "printf 'x' | teamchat report | cut -c 1-90 > o",
            "printf 'x' | teamchat report | cut -c 1-90 notes.txt",
            "printf 'x' | teamchat report | cut -c 1-90 | bash",
            # A here-string that bash would expand.
            'teamchat report <<< "$(cat x)"',
            'teamchat report <<< "plain"',
            "teamchat report <<< plain",
            "teamchat report <<< 'a' 'b'",
            # A producer that opens, expands or is not a plain literal printer.
            "cat notes.txt | teamchat report",
            "cat <<'EOF' | teamchat report\nx\nEOF",
            "tee x | teamchat report",
            "printf | teamchat report",
            "printf x | teamchat report",
            "printf -v v 'x' | teamchat report",
            "printf '-v' 'v' 'x' | teamchat report",
            "printf '%s' \"$X\" | teamchat report",
            "printf '%s' \"`id`\" | teamchat report",
            "printf '%s' \"a\\b\" | teamchat report",
            "printf '%s' \"hi!\" | teamchat report",
            "echo -e 'x' | teamchat report",
            "echo '-n' 'x' | teamchat report",
            "echo x* | teamchat report",
            "echo 'a'b | teamchat report",
            "printf 'x' > o | teamchat report",
            "printf 'x' 'y' 2>o | teamchat report",
            "(printf 'x') | teamchat report",
            "printf 'x' | printf 'y' | teamchat report",
            # Review minor 6: only space, tab and newline are blank to bash.
            f"teamchat report <<'EOF'\n{_BODY}\nEOF\n{_NBSP}",
            f"teamchat report <<'EOF'\n{_BODY}\nEOF\n{_LINE_SEPARATOR}",
            f"teamchat report <<< '{_BODY}'{_NBSP}",
            f"teamchat report <<< '{_BODY}'{_IDEOGRAPHIC_SPACE}",
            f"printf 'x' | teamchat report{_NBSP}",
            f"printf 'x' | teamchat report{_EM_SPACE}",
            # Unterminated quotes.
            "printf 'x | teamchat report",
            f"teamchat say --to 'a <<'EOF'\n{_BODY}\nEOF",
            "",
        ],
    )
    def test_shape_is_not_a_sink(self, command: str) -> None:
        assert message_sink_view(command) is None


class TestOneStageIsASink:
    """Plan 00651 P1: ONE pipeline stage that posts its stdin and runs nothing.

    The stage is read on its own (the pipe before it is the caller's concern),
    so a stage-level reader can accept `| timeout 30 teamchat reply ...` and
    an inert redirect without widening the whole-command grammar above.
    """

    @pytest.mark.parametrize(
        "stage",
        [
            " teamchat say ops",
            " teamchat reply 'm1' --team t",
            " timeout 30 teamchat reply 'm1' --team t",
            " timeout -s KILL 30 teamchat reply m1",
            " nice -n 5 teamchat say ops",
            " nohup teamchat report",
            " teamchat say ops 2>&1",
            " teamchat say ops >/dev/null 2>&1",
            " teamchat say ops > /dev/null",
            " teamchat ask-human --for a,b --remind-after 600",
            " teamchat reply ev1 --verb done --ref path:o/r@abc:d/f.txt",
            " teamchat say --to=lead",
            "teamchat close Q1 Q2\n",
        ],
    )
    def test_stage_is_a_sink(self, stage: str) -> None:
        assert is_message_sink_stage(stage)

    @pytest.mark.parametrize(
        "stage",
        [
            "",
            " bash",
            " sh -s",
            " teamchat run x",
            " teamchat",
            " teamchatx reply m1",
            " /opt/bin/teamchat reply m1",
            " ./teamchat say ops",
            # Plan 00651 Decision 5: only timeout, nice and nohup may wrap it.
            " env X=1 teamchat reply m1",
            " env teamchat reply m1",
            " sudo teamchat reply m1",
            " command teamchat reply m1",
            " stdbuf -o0 teamchat say ops",
            " X=1 teamchat reply m1",
            " timeout $T teamchat reply m1",
            # PR #502 review: a wrapper named by path is not the wrapper itself.
            " /tmp/nice teamchat reply m1",
            " /usr/bin/timeout 30 teamchat reply m1",
            " ./nohup teamchat reply m1",
            " teamchat reply m1 --file x",
            " teamchat reply m1 '--file' x",
            ' teamchat reply "$ID"',
            " teamchat reply m1 > out.txt",
            " teamchat reply m1 >> out.txt",
            " teamchat reply m1 < notes.txt",
            " teamchat reply m1 2>err.txt",
            " teamchat reply m1 <(cat x)",
            " teamchat reply `id`",
            " teamchat reply m1 # comment",
            " teamchat reply m1 'unterminated",
            " (teamchat reply m1)",
            " { teamchat reply m1; }",
        ],
    )
    def test_stage_is_not_a_sink(self, stage: str) -> None:
        assert not is_message_sink_stage(stage)


class TestOnlyPostsLiteralText:
    """The whole command posts literal text and does nothing else."""

    @pytest.mark.parametrize(
        "command",
        [
            "teamchat report <<'EOF'\nx\nEOF",
            "timeout 12 teamchat say --to a <<'EOF'\nx\nEOF",
            "printf 'x' | teamchat report",
            "printf '%s' 'x' | timeout 12 teamchat say --to a",
            "echo 'x' | nice teamchat reply an-id\n",
            "cat <<'EOF' | teamchat say --to a\nx\nEOF",
            'cat <<"END" | timeout 12 teamchat reply an-id\nx\nEND\n',
            # The text as an argument, and the receipt cut to a width.
            "teamchat say --to a 'some text'",
            'timeout 12 teamchat say --to a "some text"',
            "teamchat say --to a 'some text' | cut -c 1-110",
            "teamchat reply 'an-id' --team t <<'EOF' | cut -c 1-110\nx\nEOF",
            "timeout 12 teamchat reply 'an-id' <<'EOF' 2>&1 | cut -c 1-110\nx\nEOF",
            "printf 'x' | teamchat say --to a | cut -c -90",
            # What `cat` prints is one more word of the text.
            "printf '%s' 'x' \"$(cat notes.txt)\" | teamchat say --to a",
        ],
    )
    def test_a_literal_post(self, command: str) -> None:
        assert only_posts_literal_text(command)

    @pytest.mark.parametrize(
        "command",
        [
            "printf 'x'",
            "printf 'x' | bash",
            "printf 'x' | timeout 12 bash",
            "printf 'x' | env teamchat say",
            'printf "$X" | timeout 12 teamchat say',
            "cat f | timeout 12 teamchat say",
            "printf 'x' | timeout 12 teamchat say; ls",
            "printf 'x' | timeout 12 teamchat say\nls",
            "ls; printf 'x' | timeout 12 teamchat say",
            "printf 'x' | timeout 12 teamchat say > out",
            "printf 'a' | bash | timeout 12 teamchat say",
            "cat <<EOF | teamchat say\n$(ls)\nEOF",
            "cat <<'EOF' | bash\nls\nEOF",
            "cat <<'EOF' | teamchat say | bash\nls\nEOF",
            "cat <<'EOF' | teamchat say\nx\nEOF\nls",
            "cat <<'EOF' | teamchat say; ls\nx\nEOF",
            "cat <<'EOF' | teamchat say\nx",
            "cat f <<'EOF' | teamchat say\nx\nEOF",
            "teamchat say 'x'\nls -la",
            "teamchat say 'x'; ls",
            "teamchat say 'x' & ls",
            "teamchat say 'x' | cut -c 1-9; ls",
            "teamchat say 'x' | cut -c 1-9 | bash",
            "teamchat say 'x' | cut -c 1-9 > out",
            "teamchat say 'x' | bash",
            'teamchat say "$(ls)"',
            "teamchat say <<'EOF' | cut -c 1-9; ls\nx\nEOF",
            "printf '%s' \"$(cat notes.txt; ls)\" | teamchat say",
            "printf '%s' \"$(cat $X)\" | teamchat say",
            "printf '%s' \"$(bash notes.txt)\" | teamchat say",
            "printf '%s' $(cat notes.txt) | bash",
            "env teamchat say 'x'",
            "./teamchat say 'x'",
        ],
    )
    def test_anything_else(self, command: str) -> None:
        assert not only_posts_literal_text(command)


_SPLICED = "'It'\\''s done: rows * read.'"


@pytest.mark.parametrize(
    "command",
    [
        f"printf '%s\\n' {_SPLICED} | teamchat say --to s",
        f"echo {_SPLICED} | teamchat say --to s",
        f"echo {_SPLICED} | timeout 25 teamchat say --to s | cut -c 1-90",
        "echo 'a'\\''b'\\''c' 'd' | teamchat say --to s",
    ],
)
def test_a_printed_word_may_hold_a_spliced_apostrophe(command: str) -> None:
    """GitHub #1216: it is one literal word, like the same text without the apostrophe."""
    assert only_posts_literal_text(command)


@pytest.mark.parametrize(
    "command",
    [
        "echo 'It'\\''s'* | teamchat say --to s",
        "echo 'It'\\'* | teamchat say --to s",
        "echo 'It'\\''s'$(date) | teamchat say --to s",
        "echo 'It'\\''s' > a.sh | teamchat say --to s",
        "echo 'It'\\''s'; sh a.sh | teamchat say --to s",
        "echo 'It'\\\\''s' | teamchat say --to s",
        f"echo {_SPLICED} | sh",
    ],
)
def test_text_behind_a_spliced_word_that_expands_or_runs_is_none(command: str) -> None:
    assert not only_posts_literal_text(command)
