"""An authorised release is never refused by the branch pool (Plan 00665 C3).

The release branch ``release/<version>`` is cut by a human-authorised release, so a full
pool must not stop it. The exemption is narrow and read from on-disk state, never from
the command's text alone: the name must be exactly ``release/N.N.N`` AND either
``untracked/release-state.json`` records that version, or a release authorisation that
``release-authorise`` accepted has an open window (pending, or already used) that no
``/release withdraw`` has cancelled.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Final

from claude_code_hooks_daemon.core.release_authorise import (
    AUTHORISATION_FILE,
    USED_AUTHORISATION_FILE,
    ReleaseAuthoriseError,
    _refuse_withdrawn,
    _window_open,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import run_git

logger = logging.getLogger(__name__)

RELEASE_STATE_FILE: Final = "untracked/release-state.json"
#: ``git rev-parse --verify --quiet`` exits 1 for a ref that does not exist; any other
#: non-zero code is git failing, which proves nothing.
_GIT_REF_ABSENT: Final = 1
_EXPLICIT_VERSION: Final = re.compile(r"\d+\.\d+\.\d+")
_RELEASE_NAME: Final = re.compile(r"release/(\d+\.\d+\.\d+)")


class ReleaseFileUnreadable(Exception):
    """A release state or authorisation file exists but is not a readable JSON object."""


def _is_absent(path: Path) -> bool:
    """True when nothing exists at ``path``; any other failure to look raises OSError."""
    try:
        path.stat()
    except FileNotFoundError:
        return True
    return False


def _read_object(path: Path) -> dict[str, Any] | None:
    """The JSON object at ``path``, or None when the file is absent.

    Raises:
        ReleaseFileUnreadable: If the file exists but cannot be read, is not JSON, or is
            not an object, so the caller never mistakes it for an absent file.
    """
    try:
        if _is_absent(path):
            return None
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ReleaseFileUnreadable(f"{path} is unreadable: {exc}") from exc
    if not isinstance(document, dict):
        raise ReleaseFileUnreadable(f"{path} does not hold a JSON object")
    return document


def _requested_version(window: dict[str, Any]) -> str | None:
    """The explicit X.Y.Z the authorisation asked for; None for a bump keyword (any version)."""
    args = window.get("args")
    first = args[0] if isinstance(args, list) and args else None
    if isinstance(first, str) and _EXPLICIT_VERSION.fullmatch(first):
        return first
    return None


def _withdrawn(root: Path, window: dict[str, Any]) -> bool:
    """Whether the owner's ``/release withdraw`` cancels this authorisation (#768).

    Judged exactly as Stage 0 judges it: a grant by its message's send time, anything
    else by ``sent_ms``. A withdrawals file that cannot be read cancels it too.
    """
    sent = window.get("message_sent_ms" if window.get("grant") is True else "sent_ms")
    try:
        _refuse_withdrawn(root, sent)
    except ReleaseAuthoriseError as exc:
        log_and_continue(
            logger,
            exc,
            reason="release_branch_exemption: a withdrawn or unjudgeable authorisation grants nothing",
        )
        return True
    return False


def release_in_flight_reason(root: Path) -> str | None:
    """Why a release is in flight, or None (#780).

    The state file is written only once a human-authorised release passes its first
    gate, so a readable state naming an ``N.N.N`` version is an authorised release in
    flight. An unreadable state proves nothing and exempts nothing, and nor does a
    stale one: once ``v<version>`` is tagged (Step 14) the release is finished, whether
    or not Step 15 has removed the state yet. A tag lookup git cannot answer exempts
    nothing either.
    """
    try:
        state = _read_object(root / RELEASE_STATE_FILE)
    except ReleaseFileUnreadable as exc:
        log_and_continue(
            logger,
            exc,
            reason="release_branch_exemption: an unreadable release state proves no release",
        )
        return None
    version = None if state is None else state.get("version")
    if not isinstance(version, str) or not _EXPLICIT_VERSION.fullmatch(version):
        return None
    tag = run_git(root, "rev-parse", "--verify", "--quiet", f"refs/tags/v{version}")
    if tag.returncode != _GIT_REF_ABSENT:
        return None
    return f"{RELEASE_STATE_FILE} records the authorised release of {version} in flight"


def authorised_release_reason(root: Path, name: str | None, now_ms: int) -> str | None:
    """Why creating branch ``name`` is an authorised release, or None when it is not.

    Args:
        root: The checkout root whose ``untracked/`` holds the release state.
        name: The branch being created.
        now_ms: The clock in milliseconds, for the authorisation window.
    """
    match = _RELEASE_NAME.fullmatch(name or "")
    if match is None:
        return None
    version = match.group(1)
    state_unreadable = False
    try:
        state = _read_object(root / RELEASE_STATE_FILE)
    except ReleaseFileUnreadable as exc:
        log_and_continue(
            logger,
            exc,
            reason="release_branch_exemption: an unreadable release state counts as present, "
            "so the used authorisation window does not unlock and no state exempts",
        )
        state, state_unreadable = None, True
    if state is not None and state.get("version") == version:
        return f"{RELEASE_STATE_FILE} records the authorised release of {version}"
    # A finished release's used window must not exempt a different version later the
    # same day: it counts only while no release state exists, readable or not.
    used = [] if state is not None or state_unreadable else [USED_AUTHORISATION_FILE]
    for relative in [AUTHORISATION_FILE, *used]:
        try:
            window = _read_object(root / relative)
        except ReleaseFileUnreadable as exc:
            log_and_continue(
                logger,
                exc,
                reason=f"release_branch_exemption: {relative} is unreadable, so it grants nothing",
            )
            continue
        if window is None or not _window_open(window, now_ms):
            continue
        if _requested_version(window) not in (None, version):
            continue
        if _withdrawn(root, window):
            continue
        return f"{relative} holds an open release authorisation"
    return None
