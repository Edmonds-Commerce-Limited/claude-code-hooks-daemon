"""Tests for BackgroundProcessTrackerHandler (Plan 00142, Layer B).

PostToolUse advisory that fires when a Bash tool call backgrounds a process
(`run_in_background: true` or a `&`/`nohup`/`setsid`/`disown` command). It:
  - records the backgrounded command to a best-effort JSONL state file, and
  - injects rate-limited guidance to run `harvest-background` and manage a
    non-durable watchdog cron — the daemon never kills.
"""

import json
import os
import time

import pytest
from tests.support.autonomy import pin_no_session_modes

from claude_code_hooks_daemon.config.models import (
    Config,
    PersistentCronConfig,
    PersistentCronsConfig,
)
from claude_code_hooks_daemon.constants.priority import Priority
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.scratch_liveness import process_start_ticks
from claude_code_hooks_daemon.handlers.post_tool_use.background_process_tracker import (
    BackgroundProcessTrackerHandler,
    _command_is_backgrounded,
    _mask_heredoc_bodies,
    _mask_quoted_spans,
    watchdog_cron_prompt,
    write_state_record,
)
from claude_code_hooks_daemon.utils.cron_tick import DaemonTick, TickKind, classify_tick


@pytest.fixture(autouse=True)
def _no_session_modes(monkeypatch: pytest.MonkeyPatch) -> None:
    """The payloads name a session, so the autonomy gate reads its modes: give it none."""
    pin_no_session_modes(monkeypatch)


def _bash(command="echo hi", *, run_in_background=False, session_id="s1"):
    tool_input: dict[str, object] = {"command": command}
    if run_in_background:
        tool_input["run_in_background"] = True
    return {
        "tool_name": "Bash",
        "tool_input": tool_input,
        "session_id": session_id,
    }


class TestInit:
    @pytest.fixture
    def handler(self):
        return BackgroundProcessTrackerHandler()

    def test_name(self, handler):
        assert handler.name == "background-process-tracker"

    def test_priority(self, handler):
        assert handler.priority == Priority.BACKGROUND_PROCESS_TRACKER

    def test_not_terminal(self, handler):
        assert handler.terminal is False

    def test_default_enabled_on(self, handler):
        # User decision: full Layer B, default-ON (rate-limited).
        assert handler.get_default_enabled() is True


class TestMatches:
    @pytest.fixture
    def handler(self):
        return BackgroundProcessTrackerHandler()

    @pytest.mark.parametrize(
        "command,rib",
        [
            ("npm run dev", True),  # run_in_background flag
            ("sleep 1000 &", False),  # trailing single &
            ("nohup ./server.sh", False),
            ("setsid python worker.py", False),
            ("some-daemon & echo started", False),  # mid-command backgrounder
        ],
    )
    def test_matches_backgrounded(self, handler, command, rib):
        assert handler.matches(_bash(command, run_in_background=rib)) is True

    @pytest.mark.parametrize(
        "command",
        [
            "echo hello",
            "ls -la && pwd",  # && is not backgrounding
            "grep x file 2>&1",  # 2>&1 is a redirect, not a backgrounder
            "git commit -m 'x'",
            # Plan 00190: a literal & INSIDE A QUOTED STRING is data, not a
            # control operator. Both of these are verbatim commands that
            # misfired during the v3.49.1 work -- the second is a commit
            # message describing this very bug.
            'grep -rn "Notes & Updates" /workspace/tests/',
            "git commit -m \"false-positives on a literal '&' inside a string\"",
            "rg -n 'foo & bar' src/",
            'echo "a & b" > /tmp/x.txt',
        ],
    )
    def test_does_not_match_foreground(self, handler, command):
        assert handler.matches(_bash(command)) is False

    @pytest.mark.parametrize(
        "command",
        [
            "sleep 600 &",
            "python worker.py & echo started",
            'echo "quoted & here" && sleep 600 &',  # quoted &, then a REAL one
            "nohup bash -c 'sleep 600 &'",  # keyword still caught inside quotes
        ],
    )
    def test_still_matches_real_backgrounding(self, handler, command):
        """Stripping quotes must not blind the detector to genuine backgrounding."""
        assert handler.matches(_bash(command)) is True

    def test_non_bash_ignored(self, handler):
        assert handler.matches({"tool_name": "Read", "tool_input": {"file_path": "/x"}}) is False


class TestMaskQuotedSpans:
    """Plan 00190: shell quoting decides whether a ``&`` is data or an operator."""

    @pytest.mark.parametrize(
        "command",
        [
            "echo a \\& b",  # backslash-escaped & outside quotes is literal
            "echo 'a \\& b'",  # backslash is NOT an escape inside single quotes
            'echo "a \\& b"',  # ...but it is inside double quotes
            'echo "unterminated & ',  # unterminated quote masks to end of string
        ],
    )
    def test_escaped_and_quoted_ampersands_are_masked(self, command):
        assert _command_is_backgrounded(command) is False

    def test_masking_preserves_offsets(self):
        """Masking must not delete characters — the lookbehind depends on them."""
        command = 'echo "x & y" 2>&1'
        assert len(_mask_quoted_spans(command)) == len(command)

    def test_unquoted_text_is_untouched(self):
        assert _mask_quoted_spans("sleep 600 &") == "sleep 600 &"


class TestHeredocBodies:
    """A heredoc body is literal data — prose there is never a control operator.

    This is how journal and plan prose reaches disk in this project, so an
    unmasked heredoc body makes the advisory fire on routine documentation
    writes (observed: it fired on the very commit that documented this fix).
    """

    QUOTED_HEREDOC = "cat >> notes.md <<'EOF'\nfixed a literal & in a string\nEOF"
    BARE_HEREDOC = "cat >> notes.md <<EOF\nfixed a literal & in a string\nEOF"
    TAB_HEREDOC = "cat <<-EOF\n\tprose with & inside\n\tEOF"

    @pytest.mark.parametrize(
        "command",
        [QUOTED_HEREDOC, BARE_HEREDOC, TAB_HEREDOC],
    )
    def test_ampersand_in_heredoc_body_is_not_backgrounding(self, command):
        assert _command_is_backgrounded(command) is False

    def test_real_backgrounding_after_heredoc_still_detected(self):
        command = "cat <<'EOF' > f.txt\nprose with & inside\nEOF\nsleep 600 &"
        assert _command_is_backgrounded(command) is True

    def test_herestring_is_not_a_heredoc(self):
        """``<<<`` takes a single-line word, not a delimited body."""
        assert _command_is_backgrounded('grep x <<< "a & b"') is False

    def test_a_line_after_a_here_string_is_a_command_n116(self):
        """Plan 00466 N116: from its second `<`, `<<<EOF` read as a heredoc
        opener, and the command on the next line was masked as its body."""
        assert _command_is_backgrounded("cat <<<EOF\nsleep 600 &\nEOF") is True

    @pytest.mark.parametrize(
        ("opener", "closer"),
        [
            ("'EOF-1'", "EOF-1"),
            ("END.MD", "END.MD"),
            ("\\EOF", "EOF"),
            ('E"O"F', "EOF"),
            ("'my-notes'", "my-notes"),
        ],
    )
    def test_every_delimiter_spelling_masks_its_body_n120(self, opener, closer):
        """Plan 00466 N120: the shared heredoc scanner reads any delimiter word;
        this handler's own regex took only an identifier, so these bodies
        were scanned and their prose ``&`` fired the advisory."""
        command = f"cat >> notes.md <<{opener}\nTom & Jerry\n{closer}"
        assert _command_is_backgrounded(command) is False

    def test_a_closer_with_trailing_text_does_not_close_the_body_n120(self):
        """Only a line that IS the delimiter closes a body; ``EOF &`` is body
        text, and the command after the real closer is still judged."""
        command = "cat <<'EOF'\nEOF &\nEOF\nsleep 600 &"
        assert _mask_heredoc_bodies(command).count("&") == 1
        assert _command_is_backgrounded(command) is True

    def test_masking_preserves_length(self):
        assert len(_mask_heredoc_bodies(self.QUOTED_HEREDOC)) == len(self.QUOTED_HEREDOC)

    def test_keyword_in_heredoc_body_is_prose(self):
        """A heredoc body is stdin data — the outer shell never executes it.

        Observed: a commit message describing this handler mentioned nohup and
        tripped the advisory.
        """
        command = (
            "git commit -F - <<'EOF'\n"
            "keyword detection (nohup/setsid/disown) needs structural context\n"
            "EOF"
        )
        assert _command_is_backgrounded(command) is False

    def test_keyword_in_quoted_span_still_fires(self):
        """A quoted span MAY be a command for a nested interpreter, unlike a
        heredoc body — so keyword detection stays active inside quotes."""
        assert _command_is_backgrounded("bash -c 'nohup worker.sh'") is True


class TestHandleAdvisory:
    @pytest.fixture
    def handler(self, tmp_path, monkeypatch):
        h = BackgroundProcessTrackerHandler()
        # Redirect state writes to a temp file (ProjectContext not initialised in tests).
        monkeypatch.setattr(h, "_resolve_state_file", lambda: tmp_path / "bg.jsonl")
        return h

    def test_first_detection_advises(self, handler):
        result = handler.handle(_bash("sleep 999 &", session_id="sA"))
        assert result.decision == Decision.ALLOW
        text = " ".join(result.context or [])
        assert "harvest-background" in text
        assert "kill -- -" in text
        assert "CronCreate" in text or "watchdog" in text.lower()

    def test_advisory_is_rate_limited_per_session(self, handler):
        first = handler.handle(_bash("a &", session_id="sB"))
        second = handler.handle(_bash("b &", session_id="sB"))
        assert first.context  # advised on first
        assert not second.context  # suppressed on the immediate next

    def test_state_record_written(self, handler, tmp_path):
        handler.handle(_bash("sleep 999 &", session_id="sC"))
        state = tmp_path / "bg.jsonl"
        assert state.exists()
        lines = [ln for ln in state.read_text().splitlines() if ln.strip()]
        record = json.loads(lines[-1])
        assert record["session_id"] == "sC"
        assert "sleep 999" in record["command"]

    def test_state_record_carries_when_it_was_recorded(self, handler, tmp_path):
        """Plan 00646: a record without a pid expires by age, so its time is recorded."""
        before = time.time()
        handler.handle(_bash("sleep 999 &", session_id="sD"))
        record = json.loads((tmp_path / "bg.jsonl").read_text().splitlines()[-1])
        assert before <= record["recorded_at"] <= time.time()
        assert "pid" not in record

    def test_a_pid_in_the_tool_response_is_recorded_with_its_start_time(self, handler, tmp_path):
        hook_input = _bash("sleep 999", run_in_background=True, session_id="sE")
        hook_input["tool_response"] = {"pid": os.getpid(), "backgroundTaskId": "b1"}
        handler.handle(hook_input)
        record = json.loads((tmp_path / "bg.jsonl").read_text().splitlines()[-1])
        assert record["pid"] == os.getpid()
        assert record["pid_start"] == process_start_ticks(os.getpid())
        assert record["background_task_id"] == "b1"

    @pytest.mark.parametrize("pid", ["123", True, 0, -4, 1.5])
    def test_a_pid_that_is_not_a_positive_integer_is_not_recorded(self, handler, tmp_path, pid):
        hook_input = _bash("sleep 999", run_in_background=True, session_id="sF")
        hook_input["tool_response"] = {"pid": pid}
        handler.handle(hook_input)
        record = json.loads((tmp_path / "bg.jsonl").read_text().splitlines()[-1])
        assert "pid" not in record


class TestWatchdogCronIsNeverStacked:
    """One watchdog cron per session, not one per backgrounded process.

    Same defect as `recovery_cron_advisor` (Plan 00247): the advisory said
    "Create a non-durable recurring watchdog cron" unconditionally, and it fires
    on EVERY backgrounded process. A session that launches several — a test run,
    a CI waiter, a build — would accumulate one identical cron each, all running
    the same `harvest-background` command on the same schedule.

    One is sufficient: the cron's prompt harvests ALL tracked background
    processes, not a particular one.
    """

    def _advisory(self) -> str:
        handler = BackgroundProcessTrackerHandler()
        result = handler.handle(_bash("sleep 600 &", run_in_background=True))
        assert result.context, "backgrounded process must produce advisory context"
        return " ".join(result.context)

    def test_advisory_says_to_list_before_creating(self) -> None:
        assert "CronList" in self._advisory(), (
            "Watchdog advisory must tell the agent to check for an existing "
            "watchdog cron first, or every backgrounded process stacks another."
        )

    def test_advisory_makes_creation_conditional(self) -> None:
        lowered = self._advisory().lower()
        assert (
            "only if" in lowered or "if none" in lowered or "if no " in lowered
        ), "The CronCreate step must be gated on none already existing."

    def test_advisory_states_the_one_cron_invariant(self) -> None:
        lowered = self._advisory().lower()
        assert "exactly one" in lowered or "only one" in lowered, (
            "The advisory must state that one watchdog cron covers the whole "
            "session, so a reword cannot quietly restore per-process creates."
        )

    def test_claude_md_agrees_with_the_advisory(self) -> None:
        claude_md = BackgroundProcessTrackerHandler().get_claude_md()
        assert claude_md is not None
        assert "CronList" in claude_md, (
            "Resident guidance is read before any advisory fires, so it must "
            "carry the same check-first instruction."
        )


class TestTheWatchdogPromptIsSuppliedVerbatim:
    """Plan 00388 option 2'. The watchdog was the one cron whose prompt the
    daemon never wrote, so no copy existed that could carry a sentinel -- and
    it was the cron observed wiping the `[awaiting-human]` marker. The daemon
    now hands over the exact text, exactly as it does for the failsafe cron."""

    def _advisory(self) -> str:
        handler = BackgroundProcessTrackerHandler()
        result = handler.handle(_bash("sleep 600 &", run_in_background=True))
        return "\n".join(result.context)

    def test_the_prompt_is_a_watchdog_tick_by_its_sentinel(self) -> None:
        assert classify_tick(watchdog_cron_prompt()) == DaemonTick(TickKind.WATCHDOG)

    def test_the_prompt_runs_the_harvester(self) -> None:
        assert "harvest-background" in watchdog_cron_prompt()

    def test_the_prompt_keeps_the_process_group_rule(self) -> None:
        assert "kill -- -<pgid>" in watchdog_cron_prompt()

    def test_the_advisory_carries_the_prompt_verbatim(self) -> None:
        assert watchdog_cron_prompt() in self._advisory()

    def test_the_advisory_says_to_paste_it_verbatim(self) -> None:
        assert "verbatim" in self._advisory().lower()

    def test_claude_md_names_the_sentinel(self) -> None:
        claude_md = BackgroundProcessTrackerHandler().get_claude_md()
        assert claude_md is not None
        assert "[tick:watchdog]" in claude_md


class TestWriteStateRecord:
    def test_appends_and_bounds_file(self, tmp_path):
        state = tmp_path / "bg.jsonl"
        for i in range(5):
            write_state_record(state, {"command": f"cmd{i} &"}, max_lines=3)
        lines = [ln for ln in state.read_text().splitlines() if ln.strip()]
        # Bounded to the last 3 records.
        assert len(lines) == 3
        commands = [json.loads(ln)["command"] for ln in lines]
        assert commands == ["cmd2 &", "cmd3 &", "cmd4 &"]


class TestMetadata:
    @pytest.fixture
    def handler(self):
        return BackgroundProcessTrackerHandler()

    def test_get_claude_md(self, handler):
        md = handler.get_claude_md()
        assert md is not None
        assert "background_process_tracker" in md
        assert "harvest-background" in md

    def test_get_acceptance_tests(self, handler):
        assert len(handler.get_acceptance_tests()) > 0


class TestADeclaredWatchdogIsNeverAskedForTwice:
    """Plan 00470 Task 2.4: a project that declares the watchdog under
    `persistent_crons` has it re-established at session start and required by
    the Stop enforcer, so the per-process advisory must not ask for a second."""

    @staticmethod
    def _config(*, declared: bool, section_enabled: bool = True) -> Config:
        jobs = (
            [
                PersistentCronConfig(
                    id="watchdog", schedule="53 * * * *", prompt=watchdog_cron_prompt()
                )
            ]
            if declared
            else []
        )
        return Config(persistent_crons=PersistentCronsConfig(enabled=section_enabled, jobs=jobs))

    def _advisory(self, monkeypatch: pytest.MonkeyPatch, config: Config) -> str:
        handler = BackgroundProcessTrackerHandler()
        monkeypatch.setattr(handler, "_load_config", lambda: config)
        result = handler.handle(_bash("sleep 600 &", run_in_background=True))
        assert result.context
        return "\n".join(result.context)

    def test_a_declared_watchdog_means_no_cron_create_instruction(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        text = self._advisory(monkeypatch, self._config(declared=True))
        assert "CronCreate" not in text
        assert watchdog_cron_prompt() not in text

    def test_a_declared_watchdog_is_named_as_the_one_that_covers_the_session(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        text = self._advisory(monkeypatch, self._config(declared=True))
        assert "persistent_crons" in text
        assert "harvest-background" in text

    def test_an_undeclared_watchdog_still_gets_the_create_instruction(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        text = self._advisory(monkeypatch, self._config(declared=False))
        assert "CronCreate" in text
        assert watchdog_cron_prompt() in text

    def test_a_declaration_under_a_disabled_section_does_not_count(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        text = self._advisory(monkeypatch, self._config(declared=True, section_enabled=False))
        assert "CronCreate" in text

    def test_no_declaration_at_all_keeps_the_create_instruction(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        text = self._advisory(monkeypatch, Config())
        assert "CronCreate" in text


class TestAnIdleWatchdogTickIsANoOp:
    """The declared job is required for the whole session, so no surface may tell
    the agent to delete it once background work ends."""

    def test_no_surface_says_to_delete_the_watchdog(self, monkeypatch: pytest.MonkeyPatch) -> None:
        handler = BackgroundProcessTrackerHandler()
        monkeypatch.setattr(handler, "_load_config", lambda: Config())
        advisory = "\n".join(handler.handle(_bash("sleep 600 &", run_in_background=True)).context)
        for text in (advisory, handler.get_claude_md() or "", watchdog_cron_prompt()):
            assert "once no backgrounded work remains" not in text
            assert "Delete this cron" not in text
            assert "Delete the watchdog cron" not in text

    def test_the_prompt_says_idle_is_a_no_op_and_not_to_delete(self) -> None:
        prompt = watchdog_cron_prompt()
        assert "no-op" in prompt
        assert "Do NOT delete this cron" in prompt

    def test_the_prompt_is_path_agnostic(self) -> None:
        """A declared prompt is committed, so it cannot carry the generating
        machine's absolute path (it is compared normalised against live crons)."""
        assert "/workspace" not in watchdog_cron_prompt()
        assert "harvest-background" in watchdog_cron_prompt()
