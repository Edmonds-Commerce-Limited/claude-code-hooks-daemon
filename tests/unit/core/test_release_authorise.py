"""Tests for the human-via-teamchat release authorisation (Plan 00643 Task 1.7)."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.core.release_authorise import (
    AUTHORISATION_FILE,
    GRANT_USES_FILE,
    LEDGER_FILE,
    MAX_AGE_MS,
    USED_AUTHORISATION_FILE,
    WITHDRAWALS_FILE,
    InvalidReleaseLine,
    ReleaseAuthoriseError,
    WithdrawLine,
    authorise,
    consume_authorisation,
    invoke_line,
    main_checkout_root,
    parse_grant,
    parse_release_args,
    parse_withdraw,
    run_teamchat_verify,
    withdraw,
)

NOW_MS = 1_796_700_000_000
EVENT_ID = "$Inqq-example"
TEAM = "hooks-daemon"
REAL_TEXT = "/release patch - \n\npatch level releases ..."


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _record(**overrides: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        "kind": "verified",
        "v": 1,
        "team": TEAM,
        "id": EVENT_ID,
        "item": "human",
        "from": "@joseph:hooks-daemon.teamchat.internal",
        "room": "questions",
        "text": REAL_TEXT,
        "body_sha256": None,
        "sent_ms": NOW_MS - 60_000,
        "human": True,
        "question": "none",
        "headline": None,
    }
    record.update(overrides)
    if "body_sha256" not in overrides:
        record["body_sha256"] = _sha(record["text"]) if isinstance(record["text"], str) else "x"
    return record


def _runner(record: dict[str, Any]) -> Callable[[str, str], str]:
    def run(event_id: str, team: str) -> str:
        return json.dumps(record)

    return run


def _authorise(
    root: Path,
    record: dict[str, Any] | None = None,
    allowed: tuple[str, ...] = (TEAM,),
    team: str = TEAM,
) -> Any:
    return authorise(
        event_id=EVENT_ID,
        team=team,
        allowed_teams=allowed,
        root=root,
        now_ms=NOW_MS,
        verify=_runner(record if record is not None else _record()),
    )


class TestParseReleaseArgs:
    """The first line's `/release` arguments."""

    def test_real_message_parses_to_patch(self) -> None:
        assert parse_release_args(REAL_TEXT) == ["patch"]

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("/release", []),
            ("/release minor", ["minor"]),
            ("/release 3.78.0", ["3.78.0"]),
            ("/release patch hotfix", ["patch", "hotfix"]),
            ("/release minor accept-wip", ["minor", "accept-wip"]),
            ("/release hotfix", ["hotfix"]),
            ("/release   major   accept-wip  ", ["major", "accept-wip"]),
            ("/release patch\nminor", ["patch"]),
            ("/release patch -", ["patch"]),
            ("/release patch — :", ["patch"]),
            ("/release - \n\nis blocked on X", []),
        ],
    )
    def test_accepted_shapes(self, text: str, expected: list[str]) -> None:
        assert parse_release_args(text) == expected

    @pytest.mark.parametrize(
        "text",
        [
            "/release is blocked on X",
            "/release majro",
            "/release please",
            "/release patch hotfix accept-wip",
            "/release major accept-wip trailing words",
            "/release patch urgent -",
            "/release 3.78",
            "/release accept-wip patch",
            "/release \N{ARABIC-INDIC DIGIT ONE}.\N{ARABIC-INDIC DIGIT TWO}"
            ".\N{ARABIC-INDIC DIGIT THREE}",
        ],
    )
    def test_unrecognised_first_line_word_refuses(self, text: str) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="unrecognised"):
            parse_release_args(text)

    @pytest.mark.parametrize("text", ["/release major hotfix", "/release minor hotfix"])
    def test_hotfix_with_major_or_minor_refuses(self, text: str) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="hotfix"):
            parse_release_args(text)

    @pytest.mark.parametrize(
        "text",
        [
            "",
            "release patch",
            " /release patch",
            "hi\n  /release patch",
            "/releases patch",
            "/releasepatch",
        ],
    )
    def test_a_message_with_no_release_line_refuses(self, text: str) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="/release"):
            parse_release_args(text)

    def test_the_no_release_line_refusal_names_the_line_to_send(self) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="on a line of its own"):
            parse_release_args("ok, go ahead")


class TestReleaseLineAnywhere:
    """#646 part A: the first line that parses fully as `/release` authorises."""

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("hi\n/release patch", ["patch"]),
            ("Approved, ship it.\n\n/release minor accept-wip\nthanks", ["minor", "accept-wip"]),
            ("/release the next minor once it lands\n/release minor", ["minor"]),
            ("/release minor\n/release minor", ["minor"]),
            ("/release minor accept-wip\r\nmore", ["minor", "accept-wip"]),
        ],
    )
    def test_a_later_line_parses(self, text: str, expected: list[str]) -> None:
        assert parse_release_args(text) == expected

    @pytest.mark.parametrize(
        "text",
        [
            "> /release major\n/release patch",
            "  > /release major\n/release patch",
            "```\n/release major\n```\n/release patch",
            "~~~text\n/release major\n~~~\n/release patch",
        ],
    )
    def test_quoted_and_fenced_lines_are_ignored(self, text: str) -> None:
        assert parse_release_args(text) == ["patch"]

    @pytest.mark.parametrize(
        "text",
        [
            "> /release patch",
            "```\n/release patch\n```",
            "```\n/release patch",
        ],
    )
    def test_only_a_quoted_or_fenced_release_line_refuses(self, text: str) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="on a line of its own"):
            parse_release_args(text)

    def test_two_parseable_lines_that_disagree_refuse_naming_both(self) -> None:
        with pytest.raises(ReleaseAuthoriseError) as caught:
            parse_release_args("/release patch\nactually\n/release minor accept-wip")
        message = str(caught.value)
        assert "/release patch" in message
        assert "/release minor accept-wip" in message

    def test_prose_only_release_lines_report_the_first_lines_reason(self) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="unrecognised word 'the'"):
            parse_release_args("/release the next minor\n/release please")

    def test_an_invalid_release_line_refuses_even_when_another_parses(self) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="hotfix"):
            parse_release_args("/release minor hotfix\n/release patch")


class TestRefusals:
    """Every way the route says no."""

    def test_team_not_allowlisted(self, tmp_path: Path) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="not allowed"):
            _authorise(tmp_path, allowed=())

    def test_team_other_than_allowlisted(self, tmp_path: Path) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="not allowed"):
            _authorise(tmp_path, allowed=("other",))

    @pytest.mark.parametrize(
        "override",
        [
            {"kind": "refused"},
            {"item": "agent"},
            {"human": False},
            {"human": "true"},
            {"id": "$other"},
            {"team": "other"},
            {"text": 5},
            {"sent_ms": "x"},
            {"from": 5},
            {"body_sha256": None},
        ],
    )
    def test_record_fields(self, tmp_path: Path, override: dict[str, Any]) -> None:
        with pytest.raises(ReleaseAuthoriseError):
            _authorise(tmp_path, _record(**override))

    def test_body_hash_mismatch(self, tmp_path: Path) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="hash"):
            _authorise(tmp_path, _record(body_sha256=_sha("something else")))

    def test_stale_message(self, tmp_path: Path) -> None:
        old = _record(sent_ms=NOW_MS - 24 * 3600 * 1000 - 1)
        with pytest.raises(ReleaseAuthoriseError, match="24"):
            _authorise(tmp_path, old)

    def test_message_from_the_future(self, tmp_path: Path) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="future"):
            _authorise(tmp_path, _record(sent_ms=NOW_MS + 3_600_000))

    def test_not_a_release_message(self, tmp_path: Path) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="/release"):
            _authorise(tmp_path, _record(text="hello"))

    def test_unparseable_answer(self, tmp_path: Path) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="JSON"):
            authorise(
                event_id=EVENT_ID,
                team=TEAM,
                allowed_teams=(TEAM,),
                root=tmp_path,
                now_ms=NOW_MS,
                verify=lambda e, t: "not json",
            )

    def test_answer_not_an_object(self, tmp_path: Path) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="object"):
            authorise(
                event_id=EVENT_ID,
                team=TEAM,
                allowed_teams=(TEAM,),
                root=tmp_path,
                now_ms=NOW_MS,
                verify=lambda e, t: "[1]",
            )

    def test_refusal_writes_nothing(self, tmp_path: Path) -> None:
        with pytest.raises(ReleaseAuthoriseError):
            _authorise(tmp_path, _record(human=False))
        assert not (tmp_path / LEDGER_FILE).exists()
        assert not (tmp_path / AUTHORISATION_FILE).exists()


class TestAcceptance:
    """A good message is recorded once."""

    def test_writes_state_and_ledger(self, tmp_path: Path) -> None:
        result = _authorise(tmp_path)
        assert result.args == ["patch"]
        state = json.loads((tmp_path / AUTHORISATION_FILE).read_text())
        assert state["event_id"] == EVENT_ID
        assert state["team"] == TEAM
        assert state["from"] == "@joseph:hooks-daemon.teamchat.internal"
        assert state["body_sha256"] == _sha(REAL_TEXT)
        assert state["args"] == ["patch"]
        assert state["authorised_by"] == f"teamchat:{EVENT_ID}"
        assert state["accepted_at"]
        assert state["sent_ms"] == _record()["sent_ms"]
        lines = (tmp_path / LEDGER_FILE).read_text().splitlines()
        assert len(lines) == 1
        assert json.loads(lines[0])["event_id"] == EVENT_ID

    def test_replay_refused(self, tmp_path: Path) -> None:
        _authorise(tmp_path)
        with pytest.raises(ReleaseAuthoriseError, match="already"):
            _authorise(tmp_path)
        assert len((tmp_path / LEDGER_FILE).read_text().splitlines()) == 1

    def test_ledger_with_other_ids_and_blank_lines(self, tmp_path: Path) -> None:
        ledger = tmp_path / LEDGER_FILE
        ledger.parent.mkdir(parents=True)
        ledger.write_text('{"event_id": "$older"}\n\n')
        _authorise(tmp_path)
        assert len(ledger.read_text().splitlines()) == 3

    def test_corrupt_ledger_refuses(self, tmp_path: Path) -> None:
        ledger = tmp_path / LEDGER_FILE
        ledger.parent.mkdir(parents=True)
        ledger.write_text("garbage\n")
        with pytest.raises(ReleaseAuthoriseError, match="ledger"):
            _authorise(tmp_path)

    def test_invoke_line_names_the_teamchat_route(self) -> None:
        assert invoke_line(["patch", "hotfix"], "$evt") == (
            "bash .claude/skills/release/invoke.sh patch hotfix 'teamchat:$evt'"
        )
        assert invoke_line([], "$evt") == "bash .claude/skills/release/invoke.sh 'teamchat:$evt'"

    def test_state_file_carries_valid_until(self, tmp_path: Path) -> None:
        result = _authorise(tmp_path)
        expected = _record()["sent_ms"] + MAX_AGE_MS
        assert result.valid_until_ms == expected
        state = json.loads((tmp_path / AUTHORISATION_FILE).read_text())
        assert state["valid_until_ms"] == expected
        assert json.loads((tmp_path / LEDGER_FILE).read_text())["valid_until_ms"] == expected

    def test_accepted_at_derives_from_injected_clock(self, tmp_path: Path) -> None:
        result = _authorise(tmp_path)
        assert result.accepted_at == datetime.fromtimestamp(NOW_MS / 1000, tz=UTC).isoformat()

    def test_failed_authorisation_write_does_not_burn_the_event(self, tmp_path: Path) -> None:
        with patch("pathlib.Path.replace", side_effect=OSError("disk full")):
            with pytest.raises(OSError, match="disk full"):
                _authorise(tmp_path)
        assert not (tmp_path / LEDGER_FILE).exists() or not (tmp_path / LEDGER_FILE).read_text()
        assert not (tmp_path / AUTHORISATION_FILE).exists()
        _authorise(tmp_path)
        assert (tmp_path / AUTHORISATION_FILE).exists()

    def test_failed_ledger_write_removes_the_authorisation_file(self, tmp_path: Path) -> None:
        with patch(
            "claude_code_hooks_daemon.core.release_authorise._append_ledger",
            side_effect=OSError("ledger disk full"),
        ):
            with pytest.raises(OSError, match="ledger disk full"):
                _authorise(tmp_path)
        assert not (tmp_path / AUTHORISATION_FILE).exists()
        _authorise(tmp_path)
        assert (tmp_path / AUTHORISATION_FILE).exists()
        assert len((tmp_path / LEDGER_FILE).read_text().splitlines()) == 1

    def test_a_write_that_fails_part_way_leaves_no_partial_ledger_line(
        self, tmp_path: Path
    ) -> None:
        real_write = os.write
        calls = {"n": 0}

        def half_then_fail(fd: int, data: bytes) -> int:
            calls["n"] += 1
            if calls["n"] == 1:
                return real_write(fd, data[: len(data) // 2])
            raise OSError("disk full mid-line")

        with patch("claude_code_hooks_daemon.core.release_authorise.os.write", half_then_fail):
            with pytest.raises(OSError, match="disk full mid-line"):
                _authorise(tmp_path)
        ledger = tmp_path / LEDGER_FILE
        assert not ledger.exists() or ledger.read_text() == ""
        assert not (tmp_path / AUTHORISATION_FILE).exists()
        _authorise(tmp_path)
        assert len(ledger.read_text().splitlines()) == 1

    def test_no_temp_file_left_behind(self, tmp_path: Path) -> None:
        _authorise(tmp_path)
        names = sorted(p.name for p in (tmp_path / "untracked").iterdir())
        assert names == ["release-authorisation.json", "release-authorisations.jsonl"]


def _git(cwd: Path, *argv: str) -> None:
    subprocess.run(["git", *argv], cwd=cwd, check=True, capture_output=True)


class TestMainCheckoutRoot:
    """The ledger lives at the main checkout, whichever worktree runs the verb."""

    def test_worktree_resolves_to_main_checkout(self, tmp_path: Path) -> None:
        main = tmp_path / "main"
        main.mkdir()
        _git(main, "init", "-q")
        _git(
            main,
            "-c",
            "user.email=a@b",
            "-c",
            "user.name=n",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "i",
        )
        tree = tmp_path / "tree"
        _git(main, "worktree", "add", "-q", str(tree), "-b", "wt")
        assert main_checkout_root(tree) == main.resolve()
        assert main_checkout_root(main) == main.resolve()

    def test_same_event_refused_from_another_worktree(self, tmp_path: Path) -> None:
        main = tmp_path / "main"
        main.mkdir()
        _git(main, "init", "-q")
        _git(
            main,
            "-c",
            "user.email=a@b",
            "-c",
            "user.name=n",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "i",
        )
        tree = tmp_path / "tree"
        _git(main, "worktree", "add", "-q", str(tree), "-b", "wt")
        _authorise(main_checkout_root(main))
        with pytest.raises(ReleaseAuthoriseError, match="already"):
            _authorise(main_checkout_root(tree))

    def test_not_a_repository_refused(self, tmp_path: Path) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="git"):
            main_checkout_root(tmp_path)


class TestRunTeamchatVerify:
    """The subprocess seam: argv list, bounded, never a shell."""

    def test_runs_argv_list(self) -> None:
        done = subprocess.CompletedProcess([], 0, stdout="{}", stderr="")
        with patch("subprocess.run", return_value=done) as run:
            assert run_teamchat_verify(EVENT_ID, TEAM) == "{}"
        argv = run.call_args.args[0]
        assert argv == ["teamchat", "verify", EVENT_ID, "--team", TEAM]
        assert run.call_args.kwargs["timeout"] == 30
        assert "shell" not in run.call_args.kwargs

    def test_non_zero_exit(self) -> None:
        done = subprocess.CompletedProcess([], 3, stdout="", stderr="boom")
        with patch("subprocess.run", return_value=done):
            with pytest.raises(ReleaseAuthoriseError, match="exited 3"):
                run_teamchat_verify(EVENT_ID, TEAM)

    def test_timeout(self) -> None:
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("teamchat", 30)):
            with pytest.raises(ReleaseAuthoriseError, match="timed out"):
                run_teamchat_verify(EVENT_ID, TEAM)

    def test_missing_binary(self) -> None:
        with patch("subprocess.run", side_effect=FileNotFoundError("teamchat")):
            with pytest.raises(ReleaseAuthoriseError, match="could not be run"):
                run_teamchat_verify(EVENT_ID, TEAM)

    @pytest.mark.parametrize(("event_id", "team"), [("-x", TEAM), (EVENT_ID, "-x"), ("", TEAM)])
    def test_option_shaped_arguments_refused(self, event_id: str, team: str) -> None:
        with patch("subprocess.run") as run:
            with pytest.raises(ReleaseAuthoriseError, match="argument"):
                run_teamchat_verify(event_id, team)
        run.assert_not_called()


class TestConsumeAuthorisation:
    """#646 part B: the authorisation is used up when Stage 0 passes, not before."""

    def _write(self, root: Path, event_id: str = EVENT_ID) -> Path:
        path = root / AUTHORISATION_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "event_id": event_id,
                    "args": ["patch"],
                    "sent_ms": NOW_MS - 60_000,
                    "valid_until_ms": NOW_MS + MAX_AGE_MS,
                }
            ),
            encoding="utf-8",
        )
        return path

    def test_renames_the_file_to_used(self, tmp_path: Path) -> None:
        path = self._write(tmp_path)
        consume_authorisation(tmp_path, EVENT_ID, now_ms=NOW_MS)
        assert not path.exists()
        used = tmp_path / USED_AUTHORISATION_FILE
        assert json.loads(used.read_text(encoding="utf-8"))["event_id"] == EVENT_ID

    def test_accepts_the_teamchat_token_form(self, tmp_path: Path) -> None:
        self._write(tmp_path)
        consume_authorisation(tmp_path, f"teamchat:{EVENT_ID}", now_ms=NOW_MS)
        assert (tmp_path / USED_AUTHORISATION_FILE).exists()

    def test_another_event_refuses_and_keeps_the_file(self, tmp_path: Path) -> None:
        path = self._write(tmp_path, "$someone-else")
        with pytest.raises(ReleaseAuthoriseError, match="another event"):
            consume_authorisation(tmp_path, EVENT_ID, now_ms=NOW_MS)
        assert path.exists()

    def test_a_missing_file_refuses(self, tmp_path: Path) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="missing"):
            consume_authorisation(tmp_path, EVENT_ID, now_ms=NOW_MS)

    def test_an_unreadable_file_refuses_and_keeps_it(self, tmp_path: Path) -> None:
        path = tmp_path / AUTHORISATION_FILE
        path.parent.mkdir(parents=True)
        path.write_text("not json", encoding="utf-8")
        with pytest.raises(ReleaseAuthoriseError, match="unreadable"):
            consume_authorisation(tmp_path, EVENT_ID, now_ms=NOW_MS)
        assert path.exists()

    def test_a_second_consume_refuses(self, tmp_path: Path) -> None:
        self._write(tmp_path)
        consume_authorisation(tmp_path, EVENT_ID, now_ms=NOW_MS)
        with pytest.raises(ReleaseAuthoriseError, match="missing"):
            consume_authorisation(tmp_path, EVENT_ID, now_ms=NOW_MS)


def _stamp(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=UTC).strftime("%Y-%m-%dT%H:%MZ")


_HOUR_MS = 3600 * 1000
#: Minute precision: the grant names its expiry to the minute.
_UNTIL_MS = (NOW_MS + 48 * _HOUR_MS) // 60_000 * 60_000


def _grant_text(spec: str = "minor accept-wip", until_ms: int = _UNTIL_MS) -> str:
    return f"Standing approval for the weekend.\n/release grant {spec} until {_stamp(until_ms)}"


def _authorise_grant(
    root: Path,
    args: list[str] | None,
    *,
    text: str | None = None,
    sent_ms: int = NOW_MS - 60_000,
    now_ms: int = NOW_MS,
) -> Any:
    return authorise(
        event_id=EVENT_ID,
        team=TEAM,
        allowed_teams=(TEAM,),
        root=root,
        now_ms=now_ms,
        verify=_runner(_record(text=text or _grant_text(), sent_ms=sent_ms)),
        requested_args=args,
    )


class TestParseGrant:
    """#646 part C: the standing-grant line."""

    def test_a_minimal_grant(self) -> None:
        grant = parse_grant(_grant_text())
        assert grant is not None
        assert grant.bumps == frozenset({"minor"})
        assert grant.accept_wip is True
        assert grant.until_ms == _UNTIL_MS
        assert grant.uses == 1

    def test_several_bumps_and_uses(self) -> None:
        grant = parse_grant(_grant_text("minor,patch uses 3"))
        assert grant is not None
        assert grant.bumps == frozenset({"minor", "patch"})
        assert grant.accept_wip is False
        assert grant.uses == 3

    def test_a_message_without_a_grant_line(self) -> None:
        assert parse_grant("/release minor accept-wip") is None

    def test_a_quoted_grant_line_does_not_count(self) -> None:
        assert parse_grant(f"> /release grant minor until {_stamp(_UNTIL_MS)}") is None

    @pytest.mark.parametrize(
        ("spec", "reason"),
        [
            ("minro accept-wip", "minor, patch"),
            ("minor acept-wip", "accept-wip"),
            ("major", "minor, patch"),
            ("minor hotfix", "accept-wip"),
            ("3.80.0", "minor, patch"),
            ("minor uses 0", "uses"),
            ("minor uses many", "uses"),
            ("minor uses 11", "uses"),
        ],
    )
    def test_a_misspelt_or_out_of_scope_grant_refuses_naming_the_spellings(
        self, spec: str, reason: str
    ) -> None:
        with pytest.raises(ReleaseAuthoriseError, match=reason):
            parse_grant(_grant_text(spec))

    @pytest.mark.parametrize(
        "line",
        [
            "/release grant minor",
            "/release grant minor until tomorrow",
            "/release grant minor until 2026-12-13",
            "/release grant until 2026-12-13T23:59Z",
        ],
    )
    def test_a_grant_without_a_valid_expiry_or_bump_refuses(self, line: str) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="until"):
            parse_grant(line)

    def test_until_withdrawn_has_no_end(self) -> None:
        grant = parse_grant("/release grant patch,minor until withdrawn")
        assert grant is not None
        assert grant.until_ms is None
        assert grant.uses == 1

    def test_until_withdrawn_allows_unlimited_uses(self) -> None:
        grant = parse_grant("/release grant patch until withdrawn uses unlimited")
        assert grant is not None
        assert grant.uses is None

    def test_unlimited_uses_need_until_withdrawn(self) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="until withdrawn"):
            parse_grant(f"/release grant patch until {_stamp(_UNTIL_MS)} uses unlimited")

    def test_a_grant_beside_a_withdraw_line_refuses(self) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="withdraw"):
            parse_grant("/release grant patch until withdrawn\n/release withdraw")


class TestParseWithdraw:
    """#768: the owner's withdraw line."""

    @pytest.mark.parametrize(
        "text", ["/release withdraw", "/release withdraw.", "Stop now.\n/release withdraw"]
    )
    def test_a_withdraw_line(self, text: str) -> None:
        assert parse_withdraw(text) is True

    @pytest.mark.parametrize(
        "text",
        [
            "/release patch",
            "> /release withdraw",
            "```\n/release withdraw\n```",
            "/release withdraw the minor one",
            "please /release withdraw",
        ],
    )
    def test_not_a_withdraw_line(self, text: str) -> None:
        assert parse_withdraw(text) is False


class TestStandingGrant:
    """#646 part C: each release under a grant names the grant and fits its scope."""

    def test_a_use_writes_the_usual_authorisation_file(self, tmp_path: Path) -> None:
        accepted = _authorise_grant(tmp_path, ["minor", "accept-wip"])
        state = json.loads((tmp_path / AUTHORISATION_FILE).read_text(encoding="utf-8"))
        assert accepted.args == ["minor", "accept-wip"]
        assert state["event_id"] == EVENT_ID
        assert state["args"] == ["minor", "accept-wip"]
        assert state["grant"] is True
        assert state["authorised_by"] == f"teamchat:{EVENT_ID}"
        assert state["sent_ms"] == NOW_MS
        assert state["valid_until_ms"] == min(_UNTIL_MS, NOW_MS + MAX_AGE_MS)

    def test_the_window_ends_at_the_grant_expiry_when_sooner(self, tmp_path: Path) -> None:
        until = (NOW_MS + 2 * _HOUR_MS) // 60_000 * 60_000
        _authorise_grant(tmp_path, ["minor"], text=_grant_text("minor", until))
        state = json.loads((tmp_path / AUTHORISATION_FILE).read_text(encoding="utf-8"))
        assert state["valid_until_ms"] == until

    def test_a_grant_needs_the_release_args(self, tmp_path: Path) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="--args"):
            _authorise_grant(tmp_path, None)

    @pytest.mark.parametrize(
        "args",
        [["patch"], ["major"], ["minor", "hotfix"], ["3.80.0"], [], ["accept-wip"]],
    )
    def test_args_outside_the_grant_refuse(self, tmp_path: Path, args: list[str]) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="grant"):
            _authorise_grant(tmp_path, args)
        assert not (tmp_path / AUTHORISATION_FILE).exists()

    def test_accept_wip_needs_the_grant_to_allow_it(self, tmp_path: Path) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="accept-wip"):
            _authorise_grant(tmp_path, ["minor", "accept-wip"], text=_grant_text("minor"))

    def test_an_expired_grant_refuses(self, tmp_path: Path) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="expired"):
            _authorise_grant(tmp_path, ["minor"], now_ms=_UNTIL_MS)

    def test_a_grant_older_than_a_day_still_authorises_before_its_expiry(
        self, tmp_path: Path
    ) -> None:
        accepted = _authorise_grant(tmp_path, ["minor"], sent_ms=NOW_MS - 30 * _HOUR_MS)
        assert accepted.args == ["minor"]

    def test_the_owner_may_choose_an_until_more_than_seven_days_out(self, tmp_path: Path) -> None:
        until = (NOW_MS + 60 * 24 * _HOUR_MS) // 60_000 * 60_000
        accepted = _authorise_grant(tmp_path, ["minor"], text=_grant_text("minor", until))
        state = json.loads((tmp_path / AUTHORISATION_FILE).read_text(encoding="utf-8"))
        assert accepted.args == ["minor"]
        assert state["valid_until_ms"] == NOW_MS + MAX_AGE_MS

    def test_an_old_grant_still_lapses_at_its_own_until(self, tmp_path: Path) -> None:
        """Lifting the window cap revives no earlier grant: each keeps its own expiry."""
        sent = NOW_MS - 3 * 24 * _HOUR_MS
        until = (NOW_MS - 24 * _HOUR_MS) // 60_000 * 60_000
        with pytest.raises(ReleaseAuthoriseError, match="expired"):
            _authorise_grant(tmp_path, ["minor"], text=_grant_text("minor", until), sent_ms=sent)
        assert not (tmp_path / AUTHORISATION_FILE).exists()

    def test_a_plain_release_message_still_lapses_after_a_day(self, tmp_path: Path) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="24 hours"):
            _authorise_grant(
                tmp_path, ["patch"], text="/release patch", sent_ms=NOW_MS - 25 * _HOUR_MS
            )

    def test_a_stopped_attempt_does_not_use_the_grant(self, tmp_path: Path) -> None:
        _authorise_grant(tmp_path, ["minor"], text=_grant_text("minor"))
        again = _authorise_grant(tmp_path, ["minor"], text=_grant_text("minor"))
        assert again.args == ["minor"]

    def test_a_consumed_use_counts_against_the_grant(self, tmp_path: Path) -> None:
        _authorise_grant(tmp_path, ["minor"], text=_grant_text("minor"))
        consume_authorisation(tmp_path, EVENT_ID, now_ms=NOW_MS)
        with pytest.raises(ReleaseAuthoriseError, match="used"):
            _authorise_grant(tmp_path, ["minor"], text=_grant_text("minor"))

    def test_a_grant_of_two_uses_allows_a_second_release(self, tmp_path: Path) -> None:
        text = _grant_text("minor uses 2")
        _authorise_grant(tmp_path, ["minor"], text=text)
        consume_authorisation(tmp_path, EVENT_ID, now_ms=NOW_MS)
        _authorise_grant(tmp_path, ["minor"], text=text)
        consume_authorisation(tmp_path, EVENT_ID, now_ms=NOW_MS)
        with pytest.raises(ReleaseAuthoriseError, match="used"):
            _authorise_grant(tmp_path, ["minor"], text=text)

    def test_a_plain_release_message_refuses_args_it_did_not_ask_for(self, tmp_path: Path) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="args"):
            _authorise_grant(tmp_path, ["minor"], text="/release patch")

    def test_a_plain_release_message_accepts_its_own_args(self, tmp_path: Path) -> None:
        accepted = _authorise_grant(tmp_path, ["patch"], text="/release patch")
        assert accepted.args == ["patch"]


WITHDRAW_ID = "$withdraw-example"


def _withdraw(root: Path, *, sent_ms: int, text: str = "/release withdraw", **kwargs: Any) -> Any:
    record = _record(id=WITHDRAW_ID, text=text, sent_ms=sent_ms, **kwargs)
    return withdraw(
        event_id=WITHDRAW_ID,
        team=TEAM,
        allowed_teams=(TEAM,),
        root=root,
        now_ms=NOW_MS,
        verify=_runner(record),
    )


class TestUntilWithdrawn:
    """#768: a grant with no end lasts until the owner withdraws it."""

    _TEXT = "/release grant patch,minor until withdrawn uses unlimited"

    def test_a_grant_months_old_still_authorises(self, tmp_path: Path) -> None:
        accepted = _authorise_grant(
            tmp_path, ["patch"], text=self._TEXT, sent_ms=NOW_MS - 90 * 24 * _HOUR_MS
        )
        state = json.loads((tmp_path / AUTHORISATION_FILE).read_text(encoding="utf-8"))
        assert accepted.args == ["patch"]
        assert state["valid_until_ms"] == NOW_MS + MAX_AGE_MS
        assert state["grant_uses"] is None

    def test_unlimited_uses_never_run_out(self, tmp_path: Path) -> None:
        for _ in range(12):
            _authorise_grant(tmp_path, ["minor"], text=self._TEXT)
            consume_authorisation(tmp_path, EVENT_ID, now_ms=NOW_MS)
        assert (tmp_path / USED_AUTHORISATION_FILE).exists()

    def test_counted_uses_still_run_out(self, tmp_path: Path) -> None:
        text = "/release grant patch until withdrawn uses 1"
        _authorise_grant(tmp_path, ["patch"], text=text)
        consume_authorisation(tmp_path, EVENT_ID, now_ms=NOW_MS)
        with pytest.raises(ReleaseAuthoriseError, match="used"):
            _authorise_grant(tmp_path, ["patch"], text=text)


class TestWithdraw:
    """#768: the owner's withdraw message ends every earlier approval."""

    _TEXT = "/release grant patch until withdrawn uses unlimited"

    def test_a_withdraw_is_recorded(self, tmp_path: Path) -> None:
        _withdraw(tmp_path, sent_ms=NOW_MS - 1000)
        lines = (tmp_path / WITHDRAWALS_FILE).read_text(encoding="utf-8").splitlines()
        entry = json.loads(lines[0])
        assert entry["event_id"] == WITHDRAW_ID
        assert entry["sent_ms"] == NOW_MS - 1000

    def test_recording_the_same_withdraw_twice_adds_one_line(self, tmp_path: Path) -> None:
        _withdraw(tmp_path, sent_ms=NOW_MS - 1000)
        _withdraw(tmp_path, sent_ms=NOW_MS - 1000)
        lines = (tmp_path / WITHDRAWALS_FILE).read_text(encoding="utf-8").splitlines()
        assert len(lines) == 1

    def test_an_earlier_grant_is_refused_after_a_withdraw(self, tmp_path: Path) -> None:
        _withdraw(tmp_path, sent_ms=NOW_MS - 1000)
        with pytest.raises(ReleaseAuthoriseError, match="withdrawn"):
            _authorise_grant(tmp_path, ["patch"], text=self._TEXT, sent_ms=NOW_MS - 5000)
        assert not (tmp_path / AUTHORISATION_FILE).exists()

    def test_an_earlier_plain_release_message_is_refused_after_a_withdraw(
        self, tmp_path: Path
    ) -> None:
        _withdraw(tmp_path, sent_ms=NOW_MS - 1000)
        with pytest.raises(ReleaseAuthoriseError, match="withdrawn"):
            _authorise_grant(tmp_path, ["patch"], text="/release patch", sent_ms=NOW_MS - 5000)

    def test_a_later_grant_authorises(self, tmp_path: Path) -> None:
        _withdraw(tmp_path, sent_ms=NOW_MS - 5000)
        accepted = _authorise_grant(tmp_path, ["patch"], text=self._TEXT, sent_ms=NOW_MS - 1000)
        assert accepted.args == ["patch"]

    def test_a_withdraw_after_authorise_refuses_the_stage_0_consume(self, tmp_path: Path) -> None:
        _authorise_grant(tmp_path, ["patch"], text=self._TEXT, sent_ms=NOW_MS - 5000)
        _withdraw(tmp_path, sent_ms=NOW_MS - 1000)
        with pytest.raises(ReleaseAuthoriseError, match="withdrawn"):
            consume_authorisation(tmp_path, EVENT_ID, now_ms=NOW_MS)
        assert (tmp_path / AUTHORISATION_FILE).exists()

    def test_a_withdraw_refuses_a_pending_plain_authorisation_at_consume(
        self, tmp_path: Path
    ) -> None:
        _authorise_grant(tmp_path, ["patch"], text="/release patch", sent_ms=NOW_MS - 5000)
        _withdraw(tmp_path, sent_ms=NOW_MS - 1000)
        with pytest.raises(ReleaseAuthoriseError, match="withdrawn"):
            consume_authorisation(tmp_path, EVENT_ID, now_ms=NOW_MS)

    def test_a_withdraw_from_an_agent_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="human"):
            _withdraw(tmp_path, sent_ms=NOW_MS - 1000, item="peer", human=False)
        assert not (tmp_path / WITHDRAWALS_FILE).exists()

    def test_a_message_without_a_withdraw_line_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="withdraw"):
            _withdraw(tmp_path, sent_ms=NOW_MS - 1000, text="/release patch")
        assert not (tmp_path / WITHDRAWALS_FILE).exists()

    def test_a_withdraw_from_a_team_not_allowed_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="not allowed"):
            withdraw(
                event_id=WITHDRAW_ID,
                team="other",
                allowed_teams=(TEAM,),
                root=tmp_path,
                now_ms=NOW_MS,
                verify=_runner(_record(id=WITHDRAW_ID, team="other", text="/release withdraw")),
            )

    def test_an_old_withdraw_is_still_recorded(self, tmp_path: Path) -> None:
        """A withdraw only removes authority, so its age never refuses it."""
        _withdraw(tmp_path, sent_ms=NOW_MS - 30 * 24 * _HOUR_MS)
        assert (tmp_path / WITHDRAWALS_FILE).exists()

    def test_a_corrupt_withdrawals_file_refuses_every_authorisation(self, tmp_path: Path) -> None:
        path = tmp_path / WITHDRAWALS_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("not json\n", encoding="utf-8")
        with pytest.raises(ReleaseAuthoriseError, match="corrupt"):
            _authorise_grant(tmp_path, ["patch"], text=self._TEXT)

    def test_authorise_hands_a_withdraw_message_back_to_be_recorded(self, tmp_path: Path) -> None:
        """#789 review 1: the one teamchat route must reach withdraw(), never refuse it."""
        with pytest.raises(WithdrawLine):
            _authorise(tmp_path, _record(text="/release withdraw"))
        assert not (tmp_path / AUTHORISATION_FILE).exists()

    def test_an_old_withdraw_message_is_still_handed_back(self, tmp_path: Path) -> None:
        """The 24-hour limit is for approvals; a withdraw only removes authority."""
        old = _record(text="/release withdraw", sent_ms=NOW_MS - 30 * 24 * _HOUR_MS)
        with pytest.raises(WithdrawLine):
            _authorise(tmp_path, old)

    def test_a_grant_sent_in_the_same_millisecond_as_a_withdraw_is_refused(
        self, tmp_path: Path
    ) -> None:
        """#789 review 3: a tie cannot be ordered, so it refuses."""
        _withdraw(tmp_path, sent_ms=NOW_MS - 1000)
        with pytest.raises(ReleaseAuthoriseError, match="withdrawn"):
            _authorise_grant(tmp_path, ["patch"], text=self._TEXT, sent_ms=NOW_MS - 1000)

    @pytest.mark.parametrize(
        "line",
        ['{"event_id": "$w"}', '{"sent_ms": "1"}', '{"sent_ms": true}', "[1]"],
    )
    def test_a_withdrawals_entry_without_an_integer_send_time_refuses(
        self, tmp_path: Path, line: str
    ) -> None:
        path = tmp_path / WITHDRAWALS_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(line + "\n", encoding="utf-8")
        with pytest.raises(ReleaseAuthoriseError, match="corrupt"):
            _authorise_grant(tmp_path, ["patch"], text=self._TEXT)

    def test_an_unreadable_withdrawals_file_refuses_with_a_reason(self, tmp_path: Path) -> None:
        """#789 review 4: an unreadable file refuses as a refusal, not a traceback."""
        (tmp_path / WITHDRAWALS_FILE).mkdir(parents=True)
        with pytest.raises(ReleaseAuthoriseError, match="unreadable"):
            _authorise_grant(tmp_path, ["patch"], text=self._TEXT)

    def test_a_withdrawals_file_that_is_not_utf8_refuses(self, tmp_path: Path) -> None:
        path = tmp_path / WITHDRAWALS_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\xff\xfe\n")
        with pytest.raises(ReleaseAuthoriseError, match="unreadable"):
            _authorise_grant(tmp_path, ["patch"], text=self._TEXT)

    def test_a_corrupt_withdrawals_file_refuses_the_stage_0_consume(self, tmp_path: Path) -> None:
        _authorise_grant(tmp_path, ["patch"], text=self._TEXT, sent_ms=NOW_MS - 5000)
        path = tmp_path / WITHDRAWALS_FILE
        path.write_text("not json\n", encoding="utf-8")
        with pytest.raises(ReleaseAuthoriseError, match="corrupt"):
            consume_authorisation(tmp_path, EVENT_ID, now_ms=NOW_MS)
        assert (tmp_path / AUTHORISATION_FILE).exists()


class TestHoldWordsOffLineOne:
    """#646 review ruling 3: a /release line off line 1 needs a message with no hold words."""

    def test_line_one_is_accepted_even_with_a_hold_word_later(self) -> None:
        assert parse_release_args("/release patch\nnot the hotfix, the normal one") == ["patch"]

    @pytest.mark.parametrize(
        "word",
        [
            "not",
            "NOT",
            "don't",
            "don\u2019t",
            "do not",
            "never",
            "Hold",
            "wait",
            "stop",
            "cancel",
            "abort",
            "later",
            "shouldn't",
            "won't",
            "isn\u2019t",
        ],
    )
    def test_a_later_release_line_with_a_hold_word_elsewhere_refuses(self, word: str) -> None:
        text = f"the agent suggested:\n/release major\nplease {word} run it"
        with pytest.raises(ReleaseAuthoriseError, match="line 1"):
            parse_release_args(text)

    def test_the_refusal_names_the_line_to_send(self) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="'/release major' as line 1"):
            parse_release_args("hmm\n/release major\ndo not")

    def test_a_bare_no_is_not_a_hold_word(self) -> None:
        assert parse_release_args("no rush, whenever you're ready:\n/release minor") == ["minor"]

    def test_a_hold_word_inside_another_word_does_not_count(self) -> None:
        text = "ok, nothing else is waiting:\n/release minor\nstopwatch notes"
        assert parse_release_args(text) == ["minor"]

    def test_a_later_grant_line_with_a_hold_word_refuses(self) -> None:
        text = f"thinking:\n/release grant minor until {_stamp(_UNTIL_MS)}\nwait for me"
        with pytest.raises(ReleaseAuthoriseError, match="line 1"):
            parse_grant(text)

    def test_a_question_mark_is_not_a_release(self) -> None:
        with pytest.raises(ReleaseAuthoriseError):
            parse_release_args("/release ?")


class TestGrantNits:
    def test_two_grant_lines_refuse(self) -> None:
        stamp = _stamp(_UNTIL_MS)
        with pytest.raises(ReleaseAuthoriseError, match="two"):
            parse_grant(f"/release grant minor until {stamp}\n/release grant patch until {stamp}")

    @pytest.mark.parametrize("extra", ["until 2026-12-20T00:00Z", "uses 2", "accept-wip"])
    def test_a_repeated_keyword_refuses(self, extra: str) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="more than once"):
            parse_grant(_grant_text(f"minor accept-wip uses 1 {extra}"))

    def test_the_grant_record_keeps_the_message_time(self, tmp_path: Path) -> None:
        _authorise_grant(tmp_path, ["minor"], text=_grant_text("minor"), sent_ms=NOW_MS - 5_000)
        state = json.loads((tmp_path / AUTHORISATION_FILE).read_text(encoding="utf-8"))
        assert state["message_sent_ms"] == NOW_MS - 5_000
        assert state["grant_uses"] == 1


class TestConsumeIsAtomic:
    """#646 review findings 2 and 3: consume re-checks the window and the uses, under one lock."""

    def test_an_expired_file_is_not_consumed(self, tmp_path: Path) -> None:
        _authorise(tmp_path)
        state = json.loads((tmp_path / AUTHORISATION_FILE).read_text(encoding="utf-8"))
        with pytest.raises(ReleaseAuthoriseError, match="window"):
            consume_authorisation(tmp_path, EVENT_ID, now_ms=state["valid_until_ms"])
        assert (tmp_path / AUTHORISATION_FILE).exists()

    def test_a_file_stamped_in_the_future_is_not_consumed(self, tmp_path: Path) -> None:
        _authorise(tmp_path)
        state = json.loads((tmp_path / AUTHORISATION_FILE).read_text(encoding="utf-8"))
        with pytest.raises(ReleaseAuthoriseError, match="window"):
            consume_authorisation(tmp_path, EVENT_ID, now_ms=state["sent_ms"] - 1)

    def test_two_consumes_of_a_one_use_grant_let_exactly_one_win(self, tmp_path: Path) -> None:
        _authorise_grant(tmp_path, ["minor"], text=_grant_text("minor"))
        pending = (tmp_path / AUTHORISATION_FILE).read_text(encoding="utf-8")
        consume_authorisation(tmp_path, EVENT_ID, now_ms=NOW_MS)
        # A second file written before the first consume landed (the race).
        (tmp_path / AUTHORISATION_FILE).write_text(pending, encoding="utf-8")
        with pytest.raises(ReleaseAuthoriseError, match="used up"):
            consume_authorisation(tmp_path, EVENT_ID, now_ms=NOW_MS)
        assert (tmp_path / AUTHORISATION_FILE).exists()

    def test_a_corrupt_grant_ledger_fails_closed(self, tmp_path: Path) -> None:
        _authorise_grant(tmp_path, ["minor"], text=_grant_text("minor"))
        (tmp_path / GRANT_USES_FILE).write_text("{not json\n", encoding="utf-8")
        with pytest.raises(ReleaseAuthoriseError, match="corrupt"):
            consume_authorisation(tmp_path, EVENT_ID, now_ms=NOW_MS)


class TestPendingApprovalIsKept:
    """#646 review finding 5: a live approval for another event is never overwritten."""

    def test_a_grant_use_does_not_overwrite_a_pending_plain_approval(self, tmp_path: Path) -> None:
        authorise(
            event_id="$plain",
            team=TEAM,
            allowed_teams=(TEAM,),
            root=tmp_path,
            now_ms=NOW_MS,
            verify=_runner(_record(id="$plain", text="/release patch")),
        )
        with pytest.raises(ReleaseAuthoriseError, match="pending"):
            _authorise_grant(tmp_path, ["minor"], text=_grant_text("minor"))
        state = json.loads((tmp_path / AUTHORISATION_FILE).read_text(encoding="utf-8"))
        assert state["event_id"] == "$plain"

    def test_an_expired_pending_file_may_be_replaced(self, tmp_path: Path) -> None:
        stale = {"event_id": "$old", "sent_ms": 1, "valid_until_ms": 2}
        (tmp_path / AUTHORISATION_FILE).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / AUTHORISATION_FILE).write_text(json.dumps(stale), encoding="utf-8")
        assert _authorise_grant(tmp_path, ["minor"], text=_grant_text("minor")).args == ["minor"]


class TestRefusalNamesTheClosestLine:
    """N964 (#658), the safe half: a refused argument's message names the line meant.

    Only the message changes. Every case here refused before and still refuses with
    the same error type. "auto" is accepted (N975) and has its own class below.
    """

    @pytest.mark.parametrize(
        ("message", "meant"),
        [
            ("/release majro", "/release major"),
            ("/release pacth", "/release patch"),
            ("/release MINOR", "/release minor"),
            ("/release 3.78", "/release 3.78.0"),
            ("/release accept-wip minor", "/release minor accept-wip"),
            ("/release minor accpet-wip", "/release minor accept-wip"),
        ],
    )
    def test_a_near_miss_names_the_line_meant(self, message: str, meant: str) -> None:
        with pytest.raises(ReleaseAuthoriseError) as caught:
            parse_release_args(message)
        assert not isinstance(caught.value, InvalidReleaseLine)
        assert "unrecognised word" in str(caught.value)
        assert f"did you mean '{meant}'" in str(caught.value)

    @pytest.mark.parametrize("message", ["/release please", "/release minor now please"])
    def test_a_word_far_from_any_argument_gets_no_guess(self, message: str) -> None:
        with pytest.raises(ReleaseAuthoriseError) as caught:
            parse_release_args(message)
        assert "did you mean" not in str(caught.value)

    def test_a_near_miss_of_auto_names_auto(self) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="did you mean '/release auto'"):
            parse_release_args("/release atuo")


class TestAutoMeansNoBump:
    """N975 (#658): "auto", the release skill's own default, is the same as no bump."""

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("/release auto", []),
            ("/release auto accept-wip", ["accept-wip"]),
            ("/release auto hotfix", ["hotfix"]),
            ("/release auto -", []),
        ],
    )
    def test_auto_parses_as_no_bump(self, text: str, expected: list[str]) -> None:
        assert parse_release_args(text) == expected

    def test_auto_and_no_bump_ask_for_the_same_release(self) -> None:
        assert parse_release_args("/release auto\n/release") == []

    @pytest.mark.parametrize(
        "text",
        ["/release AUTO", "/release auto minor", "/release auto auto", "/release minor auto"],
    )
    def test_auto_is_spelt_exactly_and_stands_alone_as_the_bump(self, text: str) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="unrecognised word"):
            parse_release_args(text)


class TestASymbolAfterTheArgumentsRefuses:
    """N976 (#658): a symbol or emoji after the arguments can ask, as "?" does.

    Only separator punctuation may follow the arguments; anything else refuses,
    naming the line to send. A false refusal costs one message, a false accept a
    release.
    """

    @pytest.mark.parametrize(
        "text",
        [
            "/release minor \N{THINKING FACE}",
            "/release minor :)",
            "/release minor ;)",
            "/release \N{THINKING FACE}",
            "/release patch accept-wip \N{PERSON WITH FOLDED HANDS}",
            "/release minor \N{WHITE QUESTION MARK ORNAMENT}",
            "/release minor \N{INTERROBANG}",
            "/release minor *",
        ],
    )
    def test_a_symbol_refuses(self, text: str) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="not punctuation") as caught:
            parse_release_args(text)
        assert not isinstance(caught.value, InvalidReleaseLine)

    def test_the_refusal_names_the_line_to_send(self) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="send '/release minor'"):
            parse_release_args("/release minor \N{THINKING FACE}")

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("/release minor .", ["minor"]),
            ("/release minor !", ["minor"]),
            ("/release patch \N{EN DASH}", ["patch"]),
            ("/release patch \N{EM DASH} :", ["patch"]),
        ],
    )
    def test_separator_punctuation_still_passes(self, text: str, expected: list[str]) -> None:
        assert parse_release_args(text) == expected

    def test_a_symbol_on_another_line_is_commentary(self) -> None:
        assert parse_release_args("/release minor\n\N{THINKING FACE} fingers crossed") == ["minor"]


class TestARefusedRequestBesideAnAuthorisingLineRefuses:
    """#899 review: a /release line refused for what follows its arguments is a request.

    Passing such a line over as commentary would let "/release major" then
    "/release patch" with an emoji authorise major, where the plain two lines refuse
    as disagreeing. A refused line that names an argument, a
    near-miss of one, or a symbol where an argument goes asks for a release, so the
    message no longer names one release and refuses (fail closed). A line whose first
    word is prose ("/release the next minor") is still commentary.
    """

    @pytest.mark.parametrize(
        "text",
        [
            "/release major\n/release patch \N{THINKING FACE}",
            "/release patch \N{THINKING FACE}\n/release major",
            "/release major\n/release patch ?",
            "/release major\n/release major \N{THINKING FACE}",
            "/release major\n/release majro",
            "/release major\n/release \N{THINKING FACE}",
            "/release minor\n/release auto :)",
            "/release patch\n/release 3.0.0,",
            "/release patch\n/release 3.0.0!",
            "/release major\n/release v1.2.3",
            "/release major\n/release V1.2.3",
            "/release major\n/release 1.2.3x",
            "/release major\n/release 2.0.0-rc1",
            "/release patch\n/release accept wip",
            "/release patch\n/release hot fix",
            "/release minor\n/release major,",
            "/release major\n/release \uff11.\uff12.\uff13",
            "/release major\n/release =1.2.3",
            "/release major\n/release (1.2.3)",
            "/release major\n/release 3",
            "/release major\n/release 3.",
            "/release patch\n/release \u0663.0.0",
        ],
    )
    def test_a_refused_request_beside_an_authorising_line_refuses(self, text: str) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="asks for a release but was refused"):
            parse_release_args(text)

    @pytest.mark.parametrize(
        "text",
        [
            "/release the next minor once it lands\n/release minor",
            "/release notes look good\n/release patch",
            "/release when ready, thanks\n/release patch",
            "/release 2 things to note\n/release patch",
            "/release 10 minutes ago\n/release patch",
            "/release 4 pm please\n/release patch",
            "/release 3rd party\n/release patch",
            "/release 2nd attempt\n/release patch",
        ],
    )
    def test_prose_first_words_stay_commentary(self, text: str) -> None:
        assert parse_release_args(text) in (["minor"], ["patch"])

    def test_a_prose_release_line_is_still_commentary(self) -> None:
        assert parse_release_args("/release the next minor once it lands\n/release minor") == [
            "minor"
        ]


class TestTheHintIsNeverNarrowerThanTheLine:
    """#899 review: a guess that drops the words after the bad one is not offered."""

    def test_no_guess_when_words_follow_the_near_miss(self) -> None:
        with pytest.raises(ReleaseAuthoriseError, match="unrecognised word") as caught:
            parse_release_args("/release majro accept-wip")
        assert "did you mean" not in str(caught.value)
