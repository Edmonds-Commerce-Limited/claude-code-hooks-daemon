"""``_kill_group`` never waits unbounded, even when the group kill is refused (Step 10 review N1)."""

import subprocess
from unittest.mock import MagicMock, patch

from claude_code_hooks_daemon.utils import teamchat_seat
from claude_code_hooks_daemon.utils.safe_signal import RefusedSignalTarget

_COMMAND = "teamchat whoami"


def _process() -> MagicMock:
    return MagicMock(spec=subprocess.Popen)


def test_refused_group_kill_kills_the_leader_and_bounds_the_wait() -> None:
    process = _process()
    with patch.object(teamchat_seat, "signal_own_session_group", side_effect=RefusedSignalTarget):
        teamchat_seat._kill_group(process)

    process.kill.assert_called_once_with()
    process.wait.assert_called_once_with(timeout=teamchat_seat.REAP_TIMEOUT_SECONDS)


def test_reap_timeout_is_swallowed() -> None:
    process = _process()
    process.wait.side_effect = subprocess.TimeoutExpired(
        cmd=_COMMAND, timeout=teamchat_seat.REAP_TIMEOUT_SECONDS
    )
    with patch.object(teamchat_seat, "signal_own_session_group"):
        teamchat_seat._kill_group(process)

    process.kill.assert_not_called()


def test_vanished_group_still_waits_bounded() -> None:
    process = _process()
    with patch.object(teamchat_seat, "signal_own_session_group", side_effect=ProcessLookupError):
        teamchat_seat._kill_group(process)

    process.wait.assert_called_once_with(timeout=teamchat_seat.REAP_TIMEOUT_SECONDS)
