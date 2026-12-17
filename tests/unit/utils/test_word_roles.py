"""Plan 00651 Phase 0: the role of every word of a Bash command (#478, #486).

``classify_command`` answers, per word, "what does the shell and the command do
with this text?": EXECUTED, FILE_OPERAND, MESSAGE, NON_PATH or UNKNOWN. A guard
may relax only MESSAGE (text printed, posted or searched for) and NON_PATH (a
command name, option word or wrapper operand); everything else is judged as
before. UNKNOWN is the default and a parse failure makes every word UNKNOWN.

The cases are DESIGN.md section 4 at helper level: every must-ALLOW live
reproduction has its quoted message classified MESSAGE, and every must-DENY
bypass shape keeps the dangerous word out of MESSAGE.

``<P>`` is a protected-looking name assembled from pieces, so this file never
spells one.
"""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.utils.word_roles import (
    MAX_NESTING,
    WHY_GH_BODY,
    WHY_GIT_MESSAGE,
    WHY_PRINTED,
    WHY_SEARCH_PATTERN,
    WHY_TEAMCHAT_STDIN,
    CommandRoles,
    RoledWord,
    WordRole,
    classify_command,
    message_spans,
    non_path_words,
    output_reaches_only_receivers,
    without_message_text,
)

_P = "app" + ".sec" + "ret"
_SUB = "$" + "("
_PROC = "<" + "("
_TICK = "`"


def _words(command: str, raw: str) -> list[RoledWord]:
    found = [word for word in classify_command(command).words if word.raw == raw]
    assert found, f"no word {raw!r} in {command!r}"
    return found


def _role(command: str, raw: str) -> WordRole:
    """The role of the FIRST word written exactly as ``raw``."""
    return _words(command, raw)[0].role


def _roles(command: str) -> set[WordRole]:
    return {word.role for word in classify_command(command).words}


def _has_message(command: str) -> bool:
    return WordRole.MESSAGE in _roles(command)


# --- The contract -----------------------------------------------------------


class TestTheContract:
    def test_the_roles(self) -> None:
        assert {role.value for role in WordRole} == {
            "executed",
            "file",
            "message",
            "non_path",
            "unknown",
        }

    def test_offsets_index_the_original_command(self) -> None:
        command = "printf '%s\\n' 'hello there' | teamchat say ops"
        for word in classify_command(command).words:
            assert command[word.start : word.end] == word.raw

    def test_an_empty_command_is_complete_and_has_no_words(self) -> None:
        roles = classify_command("")
        assert roles == CommandRoles(command="", words=(), complete=True)

    @pytest.mark.parametrize(
        "command",
        [
            "printf 'unbalanced | teamchat say ops",
            'echo "unbalanced',
            f"printf '%s' \"{_SUB}cat {_P})\" | teamchat say x",
            f'echo "{_TICK}cat {_P}{_TICK}"',
            f"printf '%s' {_PROC}cat {_P}) | teamchat say x",
            f"teamchat say ops <<'EOF'\n{_P}\nEOF",
            "teamchat say ops <<< 'x'",
            "(printf 'x') | teamchat say ops",
            "{ printf 'x'; } | teamchat say ops",
            "printf 'x' |& teamchat say ops",
            "printf 'x' # a comment",
            "echo a{b,c}",
        ],
    )
    def test_unreadable_input_is_all_unknown(self, command: str) -> None:
        roles = classify_command(command)
        assert roles.complete is False
        assert all(word.role is WordRole.UNKNOWN for word in roles.words)
        assert without_message_text(command) == command
        assert message_spans(command) == ()
        assert non_path_words(command) == frozenset()

    def test_nesting_past_the_limit_is_all_unknown(self) -> None:
        command = "printf 'x' | teamchat say ops"
        assert classify_command(command, depth=MAX_NESTING).complete is True
        deep = classify_command(command, depth=MAX_NESTING + 1)
        assert deep.complete is False
        assert all(word.role is WordRole.UNKNOWN for word in deep.words)

    @pytest.mark.parametrize(
        "command",
        ["'", '"', "\\", "|", "&&", ";;", "$", "${", "${x", "<<", ")(", "\x00", "a\\\n"],
    )
    def test_it_never_raises(self, command: str) -> None:
        classify_command(command)
        without_message_text(command)

    def test_a_word_no_rule_claims_is_unknown(self) -> None:
        assert _role("frobnicate 'some text'", "'some text'") is WordRole.UNKNOWN


# --- Must ALLOW: the live reproductions -------------------------------------


class TestMustAllow478:
    def test_1_teamchat_with_an_fd_redirect(self) -> None:
        command = f"printf 'the guard denies {_P} here' | teamchat say ops 2>&1"
        word = _words(command, f"'the guard denies {_P} here'")[0]
        assert word.role is WordRole.MESSAGE
        assert word.why == WHY_TEAMCHAT_STDIN

    def test_2_followed_by_a_chained_echo(self) -> None:
        command = f"printf 'see {_P}' | teamchat say ops && echo sent"
        assert _role(command, f"'see {_P}'") is WordRole.MESSAGE

    def test_3_behind_a_cd(self) -> None:
        command = f"cd /work/root && printf 'see {_P}' | teamchat say ops"
        assert _role(command, f"'see {_P}'") is WordRole.MESSAGE
        assert _role(command, "/work/root") is WordRole.FILE_OPERAND

    def test_4_a_path_to_the_binary_is_not_trusted(self) -> None:
        """Plan 00651 Decision 3: bare name only."""
        command = f"printf 'see {_P}' | /abs/path/teamchat say ops"
        assert _role(command, f"'see {_P}'") is not WordRole.MESSAGE

    def test_5_a_regex_only_awk_program_is_message_and_the_operand_a_file(self) -> None:
        command = f"awk '/{_P}/ {{print}}' notes.txt"
        assert _role(command, f"'/{_P}/ {{print}}'") is WordRole.MESSAGE
        assert _role(command, "notes.txt") is WordRole.FILE_OPERAND

    @pytest.mark.parametrize(
        "program",
        [
            'BEGIN{system("cat f")}',
            '{print > "out"}',
            '{print | "sh"}',
            'BEGIN{getline l < "f"}',
            'BEGIN{ARGV[1]="f"}',
            "{print $1} # c",
            '@include "f"',
        ],
    )
    def test_5b_an_awk_program_that_can_open_or_run_is_not_message(self, program: str) -> None:
        command = f"awk '{program}' notes.txt"
        assert _role(command, f"'{program}'") is not WordRole.MESSAGE

    def test_6_timeout_wrapped_teamchat_reply(self) -> None:
        command = (
            "printf '%s\\n' 'l' '' 'text /.*zz_probe_test.go' "
            "| timeout 30 teamchat reply 'm1' --team t"
        )
        for raw in ("'%s\\n'", "'l'", "''", "'text /.*zz_probe_test.go'"):
            assert _role(command, raw) is WordRole.MESSAGE
        assert _role(command, "30") is WordRole.NON_PATH

    def test_7_git_config_prose_in_a_message(self) -> None:
        body = "'git -c core.sshCommand=x GIT_SSH_COMMAND git -C /some/path push'"
        command = f"printf '%s\\n' {body} | teamchat reply m1"
        assert _role(command, body) is WordRole.MESSAGE

    def test_8_a_grep_pattern_holding_cd(self) -> None:
        pattern = "'gh run watch [0-9]+|cd [^ ]+'"
        command = f"ps -o args= -p 1 | grep -o -E {pattern}"
        word = _words(command, pattern)[0]
        assert word.role is WordRole.MESSAGE
        assert word.why == WHY_SEARCH_PATTERN

    def test_9_a_quoted_cd_and_dotdot(self) -> None:
        body = "'example: cd d && printf x > ../file'"
        command = f"printf '%s\\n' {body} | teamchat reply m1"
        assert _role(command, body) is WordRole.MESSAGE
        assert "../file" not in without_message_text(command)

    def test_10_the_timeout_duration_is_not_a_path(self) -> None:
        command = (
            "W=/abs; git -C $W status --short && git -C $W log --oneline -3 "
            "&& timeout 30 git -C $W push"
        )
        assert {"30", "status", "log", "push", "--short", "--oneline"} <= non_path_words(command)
        assert "$W" not in {
            word.raw for word in classify_command(command).words if word.role is WordRole.NON_PATH
        }


class TestMustAllow486:
    _CHECKOUT = "'use git checkout main -- src/x.py'"

    def test_11_the_live_repro(self) -> None:
        command = f"printf '%s\\n' {self._CHECKOUT} | timeout 30 teamchat reply 'm1' --team t"
        assert _role(command, self._CHECKOUT) is WordRole.MESSAGE
        assert self._CHECKOUT not in without_message_text(command)

    @pytest.mark.parametrize(
        "command",
        [
            f"echo {_CHECKOUT} | teamchat reply m1",
            f"echo {_CHECKOUT} | teamchat reply m1 2>&1",
            f"printf '%s\\n' {_CHECKOUT} | teamchat reply m1 2>&1",
            f"echo -n {_CHECKOUT} | nice -n 5 teamchat say ops",
        ],
    )
    def test_12_echo_and_fd_redirect(self, command: str) -> None:
        assert _role(command, self._CHECKOUT) is WordRole.MESSAGE


class TestMustStayAllowed:
    def test_14_a_commit_message(self) -> None:
        command = f"git commit -m 'mention {_P}'"
        word = _words(command, f"'mention {_P}'")[0]
        assert word.role is WordRole.MESSAGE
        assert word.why == WHY_GIT_MESSAGE

    @pytest.mark.parametrize(
        "command",
        [
            "git commit -am 'msg text'",
            "git commit --message 'msg text'",
            "git tag -a v1 -m 'msg text'",
            "git merge --no-ff b -m 'msg text'",
            "git notes add -m 'msg text'",
            "git -C /repo commit -m 'msg text'",
        ],
    )
    def test_git_message_positions(self, command: str) -> None:
        assert _role(command, "'msg text'") is WordRole.MESSAGE

    def test_15_a_gh_body(self) -> None:
        command = "gh issue comment 1 --body 'body text'"
        word = _words(command, "'body text'")[0]
        assert word.role is WordRole.MESSAGE
        assert word.why == WHY_GH_BODY

    @pytest.mark.parametrize(
        "command",
        [
            "gh pr create --title 'body text' --body 'b'",
            "gh issue create -t 'body text' -b 'b'",
            "gh release create v1 --notes 'body text'",
            "gh pr review 3 -b 'body text'",
        ],
    )
    def test_gh_prose_positions(self, command: str) -> None:
        assert _role(command, "'body text'") is WordRole.MESSAGE

    def test_a_printed_message_keeps_its_own_why(self) -> None:
        """Plan 00651 Decision 1 (9 c): printed text is told apart from teamchat stdin."""
        word = _words(f"echo 'see {_P}'", f"'see {_P}'")[0]
        assert word.role is WordRole.MESSAGE
        assert word.why == WHY_PRINTED

    def test_a_message_through_a_reformatting_sink_is_printed_not_posted(self) -> None:
        command = f"printf 'see {_P}' | tee out.txt | teamchat say ops"
        word = _words(command, f"'see {_P}'")[0]
        assert word.why != WHY_TEAMCHAT_STDIN

    def test_a_message_inside_a_literal_shell_body(self) -> None:
        command = 'bash -c \'printf "%s" "git stash" | teamchat say ops\''
        assert _role(command, '"git stash"') is WordRole.MESSAGE
        assert _words(command, command[len("bash -c ") :])[0].role is WordRole.EXECUTED


# --- Must DENY: the bypass shapes -------------------------------------------


class TestExecutedQuotedText:
    @pytest.mark.parametrize("shell", ["bash", "sh"])
    def test_1_a_shell_body_is_executed(self, shell: str) -> None:
        command = f"{shell} -c 'cat {_P}'"
        assert _role(command, f"'cat {_P}'") is WordRole.EXECUTED
        assert _role(command, _P) is WordRole.FILE_OPERAND

    @pytest.mark.parametrize(
        "command",
        [
            f"env sh -c 'cat {_P}'",
            f"sudo bash -c 'cat {_P}'",
            f"env -S 'cat {_P}'",
            f"eval 'cat {_P}'",
            f"printf '{_P}' | xargs cat",
            f"ssh h 'cat {_P}'",
            f"find . -name x -exec cat {_P} \\;",
            f"awk 'BEGIN{{system(\"cat {_P}\")}}'",
            f"awk 'BEGIN{{while((getline l < \"{_P}\")>0) print l}}'",
            f"awk 'BEGIN{{ARGV[1]=\"{_P}\";ARGC=2}}{{print}}'",
            f"python -c 'open(\"{_P}\").read()'",
            f"perl -e 'open(F, \"{_P}\")'",
            f'node -e \'require("fs").readFileSync("{_P}")\'',
            f"printf -v 'a[x]' '{_P}'",
            f"printf -v v '{_P}' | teamchat say x",
        ],
    )
    def test_no_word_is_a_message(self, command: str) -> None:
        assert not _has_message(command)

    @pytest.mark.parametrize(
        "command",
        [
            f"eval \"{_SUB}printf 'cat {_P}')\"",
            f"echo {_P} | xargs -I{{}} sh -c 'cat {{}}'",
            f"printf -v 'a[{_SUB}cat {_P})]' x",
        ],
    )
    def test_unreadable_executor_shapes_are_unknown(self, command: str) -> None:
        assert not _has_message(command)

    def test_awk_program_file_and_operand(self) -> None:
        command = f"awk -f prog.awk {_P}"
        assert _role(command, "prog.awk") is WordRole.FILE_OPERAND
        assert _role(command, _P) is WordRole.FILE_OPERAND


class TestMessagePipedToAnExecutor:
    @pytest.mark.parametrize(
        "sink",
        [
            "bash",
            "sh",
            "eval",
            "xargs sh -c",
            "ssh h",
            "awk -f /dev/stdin",
            "sed -f -",
            "sqlite3",
            "teamchat run x",
            "env X=1 teamchat reply m1",
            "sudo teamchat reply m1",
            "teamchatx reply m1",
            "/opt/bin/teamchat reply m1",
            "teamchat reply m1 | sh",
        ],
    )
    def test_9_10_the_message_is_not_a_message(self, sink: str) -> None:
        command = f"printf 'cat {_P}' | {sink}"
        assert _role(command, f"'cat {_P}'") is not WordRole.MESSAGE

    def test_11_a_checkout_piped_to_bash(self) -> None:
        command = "printf 'git checkout r -- p' | bash"
        assert not _has_message(command)

    def test_12_a_script_written_then_run(self) -> None:
        assert not _has_message("printf 'git reset --hard' > s.sh && bash s.sh")

    def test_13_a_script_teed_then_run(self) -> None:
        assert not _has_message("printf 'git stash' | tee s.sh; sh s.sh")

    @pytest.mark.parametrize(
        "command",
        [
            'bash -c \'printf "%s" "git stash"\' | sh',
            "printf 'git stash' | teamchat say ops > out.sh",
            "git commit -m 'git stash' | sh",
            "printf 'git stash' | tee /dev/stdout | sh",
            "printf 'git stash' > >(sh)",
        ],
    )
    def test_text_that_can_still_reach_a_shell_is_not_a_message(self, command: str) -> None:
        assert not _has_message(command)

    def test_an_executor_anywhere_voids_every_message(self) -> None:
        assert not _has_message("printf 'x' | teamchat say ops; xargs cat < list.txt")


class TestFileOperandsStayJudged:
    @pytest.mark.parametrize(
        ("command", "raw"),
        [
            (f"cat {_P}", _P),
            (f"cat {_P} | teamchat say x", _P),
            (f"grep x {_P}", _P),
            (f"grep -f {_P} x", _P),
            (f"awk '{{print}}' {_P}", _P),
            (f"head {_P}", _P),
            (f"teamchat say x --ref {_P}:1", f"{_P}:1"),
            (f"git commit -F {_P}", _P),
            (f"gh pr create --body-file {_P}", _P),
            (f"gh release create v1 --notes-file {_P}", _P),
            (f"printf 'x' > {_P}", _P),
            (f"tee {_P}", _P),
            (f"teamchat say x < {_P}", _P),
            (f"git -C {_P} log", _P),
        ],
    )
    def test_the_operand_is_a_file(self, command: str, raw: str) -> None:
        assert _role(command, raw) is WordRole.FILE_OPERAND

    def test_19_a_write_voids_the_message(self) -> None:
        assert _role(f"printf 'x' > {_P}", "'x'") is WordRole.UNKNOWN

    def test_a_quoted_file_operand_is_never_a_message(self) -> None:
        command = f"grep 'x' '{_P}'"
        assert _role(command, "'x'") is WordRole.MESSAGE
        assert _role(command, f"'{_P}'") is WordRole.FILE_OPERAND


class TestMixedStatements:
    def test_21_a_message_then_a_read(self) -> None:
        command = f"printf 'note' | teamchat say x && cat {_P}"
        assert _role(command, "'note'") is WordRole.MESSAGE
        assert _role(command, _P) is WordRole.FILE_OPERAND

    def test_22_a_real_dotdot_after_a_real_cd(self) -> None:
        command = f"printf '{_P}' | teamchat say x; cd sub && cat ../{_P}"
        assert _role(command, f"'{_P}'") is WordRole.MESSAGE
        assert _role(command, "sub") is WordRole.FILE_OPERAND
        assert _role(command, f"../{_P}") is WordRole.FILE_OPERAND

    def test_23_a_name_also_unquoted_elsewhere(self) -> None:
        command = f"printf '{_P}' | teamchat say x; ls {_P}"
        assert _role(command, _P) is not WordRole.MESSAGE
        assert _P in without_message_text(command)


class TestRealDestructiveGit:
    @pytest.mark.parametrize(
        "command",
        ["git checkout r -- p", "printf x | teamchat say y && git checkout r -- p"],
    )
    def test_24_no_checkout_word_is_a_message(self, command: str) -> None:
        for raw in ("git", "checkout", "r", "--", "p"):
            assert _role(command, raw) is not WordRole.MESSAGE


class TestWhatIsNotAMessage:
    @pytest.mark.parametrize(
        ("command", "raw"),
        [
            ("echo unquoted", "unquoted"),
            ("echo x*", "x*"),
            ('echo "a $b"', '"a $b"'),
            ('echo "a\\"b"', '"a\\"b"'),
            ('echo "hi!"', '"hi!"'),
            ("echo $'a\\nb'", "$'a\\nb'"),
            ("echo 'a'b", "'a'b"),
            ("X=1 printf 'x'", "'x'"),
            ("env printf 'x'", "'x'"),
            ("command printf 'x'", "'x'"),
            ("printf 'x' >> log.txt", "'x'"),
            ("printf 'x' 2> err.txt", "'x'"),
            ("git -c core.editor=vi commit -m 'x'", "'x'"),
            ("git -c alias.x=y commit -m 'x'", "'x'"),
            ("git log -m 'x'", "'x'"),
            ("gh api -F 'x'", "'x'"),
            ("rg --pre cat 'x'", "'x'"),
            ("rg --pre=cat 'x'", "'x'"),
            ("grep --frobnicate 'x' f", "'x'"),
            ("teamchat say ops 'x'", "'x'"),
        ],
    )
    def test_the_word_is_not_a_message(self, command: str, raw: str) -> None:
        assert _role(command, raw) is not WordRole.MESSAGE

    def test_an_inert_dev_null_redirect_keeps_the_message(self) -> None:
        assert _role("printf 'x' >/dev/null 2>&1", "'x'") is WordRole.MESSAGE


# --- NON_PATH ---------------------------------------------------------------


class TestNonPath:
    @pytest.mark.parametrize(
        ("command", "raw"),
        [
            ("timeout 30 git push", "30"),
            ("timeout -s KILL 30 git push", "KILL"),
            ("timeout -k 5 30 git push", "5"),
            ("nice -n 5 make", "5"),
            ("git status --short", "status"),
            ("git status --short", "--short"),
            ("git log -3", "-3"),
            ("ls -l", "ls"),
            ("teamchat reply m1 --team t", "t"),
            ("teamchat reply m1 --team t", "m1"),
        ],
    )
    def test_the_word_is_not_a_path(self, command: str, raw: str) -> None:
        assert _role(command, raw) is WordRole.NON_PATH

    @pytest.mark.parametrize(
        ("command", "raw"),
        [
            ("grep --file=x y", "--file=x"),
            ("grep -fx y", "-fx"),
            ("./run.sh", "./run.sh"),
            ("git -C $W push", "$W"),
        ],
    )
    def test_the_word_is_judged(self, command: str, raw: str) -> None:
        assert _role(command, raw) is not WordRole.NON_PATH

    def test_a_path_command_is_executed(self) -> None:
        assert _role("./run.sh x", "./run.sh") is WordRole.EXECUTED


# --- The receivers ----------------------------------------------------------


class TestOutputReachesOnlyReceivers:
    @staticmethod
    def _first(command: str) -> bool:
        end = command.index("|") if "|" in command else len(command)
        return output_reaches_only_receivers(command, (0, end))

    @pytest.mark.parametrize(
        "command",
        [
            "printf 'x'",
            "printf 'x' | teamchat say ops",
            "printf 'x' | timeout 30 teamchat reply m1 --team t",
            "printf 'x' | wc -l",
            "printf 'x' | grep -c y",
            "printf 'x' | teamchat say ops && bash",
        ],
    )
    def test_reaches_only_receivers(self, command: str) -> None:
        assert self._first(command)

    @pytest.mark.parametrize(
        "command",
        [
            "printf 'x' | bash",
            "printf 'x' | xargs cat",
            "printf 'x' | env X=1 teamchat reply m1",
            "printf 'x' | /x/teamchat say ops",
            "printf 'x' | teamchat run y",
            "printf 'x' | teamchat say ops | sh",
            "printf 'x' | sudo teamchat say ops",
        ],
    )
    def test_reaches_something_else(self, command: str) -> None:
        assert not self._first(command)

    def test_an_unknown_statement_span_is_not_vouched_for(self) -> None:
        assert not output_reaches_only_receivers("printf 'x' | wc", (1, 3))


# --- Properties -------------------------------------------------------------

_PROPERTY_COMMANDS = (
    f"printf 'the guard denies {_P} here' | teamchat say ops 2>&1",
    "printf '%s\\n' 'use git checkout main -- src/x.py' | timeout 30 teamchat reply 'm1' --team t",
    "git commit -m 'one' && gh issue comment 1 --body \"two\"",
    "ps -o args= -p 1 | grep -o -E 'gh run watch [0-9]+|cd [^ ]+'",
    f"printf '{_P}' | teamchat say x; ls {_P}",
    'bash -c \'printf "%s" "git stash" | teamchat say ops\'',
    f'echo "{_SUB}cat {_P})"',
    "echo 'unbalanced",
)


class TestProperties:
    @pytest.mark.parametrize("command", _PROPERTY_COMMANDS)
    def test_only_literal_quoted_spans_are_replaced(self, command: str) -> None:
        for start, end in message_spans(command):
            text = command[start:end]
            assert text[0] in "'\"" and text[-1] == text[0]

    @pytest.mark.parametrize("command", _PROPERTY_COMMANDS)
    def test_a_message_never_carries_an_expansion_unless_single_quoted(self, command: str) -> None:
        for word in classify_command(command).words:
            if word.role is WordRole.MESSAGE and word.raw[0] != "'":
                assert not any(mark in word.raw for mark in (_SUB, _TICK, _PROC, "$"))

    @pytest.mark.parametrize("command", _PROPERTY_COMMANDS)
    def test_the_view_replaces_exactly_the_message_spans(self, command: str) -> None:
        spans = message_spans(command)
        view = without_message_text(command, placeholder="M")
        expected = command
        for start, end in reversed(spans):
            expected = expected[:start] + "M" + expected[end:]
        assert view == expected
        if not classify_command(command).complete:
            assert view == command


class TestAMessageFlagThatIsAnotherFlagsValue:
    """`-m` / `-b` taken as an earlier option's value leaves a pathspec, not a message."""

    @pytest.mark.parametrize(
        "command",
        [
            f"git commit -Fm '{_P}'",
            f"git commit -tm '{_P}'",
            f"git commit --template -m '{_P}'",
            f"git commit --author -m '{_P}'",
            f"git commit -C -m '{_P}'",
            f"git commit --cleanup -m '{_P}'",
            f"git commit --squash -m '{_P}'",
            f"git tag -u -m '{_P}' v1",
            f"git merge -s -m '{_P}' topic",
            f"git commit --frobnicate -m '{_P}'",
            f"git commit -- -m '{_P}'",
            f"gh issue comment 1 --repo -b '{_P}'",
            f"gh issue create -t -b '{_P}'",
            f"gh issue create --frobnicate -b '{_P}'",
            f"gh issue create -- -b '{_P}'",
        ],
    )
    def test_the_quoted_word_is_not_a_message(self, command: str) -> None:
        assert not _has_message(command)

    @pytest.mark.parametrize(
        "command",
        [
            f"git commit -m '{_P}'",
            f"git commit -am '{_P}'",
            f"git commit --no-verify --amend -m '{_P}'",
            f"git tag -a -m '{_P}' v1",
            f"git merge --no-ff -m '{_P}' topic",
            f"gh issue comment 1 --repo o/r --body '{_P}'",
            f"gh issue create --title t -b '{_P}'",
        ],
    )
    def test_a_real_message_flag_still_is(self, command: str) -> None:
        assert _has_message(command)


class TestWithoutMessageTextReasons:
    """`reasons` limits the blanking to the kinds of message a guard relaxes."""

    def test_only_the_named_reasons_are_blanked(self) -> None:
        command = "echo 'printed' && git commit -m 'stored'"
        assert without_message_text(command, "M", reasons=frozenset({WHY_GIT_MESSAGE})) == (
            "echo 'printed' && git commit -m M"
        )

    def test_no_reasons_blanks_every_message(self) -> None:
        assert without_message_text("echo 'printed'", "M") == "echo M"
