#!/usr/bin/env python3
"""Refuse to tag a release commit that its pull request's CI did not pass.

``untracked/release-state.json`` carries a ``ci`` record of the release pull
request's CI run::

    "ci": {"pr_number": 12, "run_id": 987654,
           "head_sha": "<40-hex sha the run tested>", "conclusion": "success"}

Resuming ``/release`` runs this checker before tagging. It exits 0 only when the
record exists and is well formed, concluded ``success``, tested exactly the
commit currently at HEAD, and GitHub still reports the same conclusion and
head commit for the run. Anything else exits 1 with ONE line naming the reason
(``release-ci: <reason>: <detail>``). There is no fallback: a missing record, an
unknown field or an unreachable GitHub is a failure, never a pass.

Usage:
    check_release_ci.py [--state-file untracked/release-state.json]

Needs ``gh`` (authenticated) for the live lookup.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

DEFAULT_STATE_FILE: Final[str] = "untracked/release-state.json"
CI_KEY: Final[str] = "ci"
GREEN: Final[str] = "success"
SHA_PATTERN: Final[re.Pattern[str]] = re.compile(r"[0-9a-f]{40}")
INT_FIELDS: Final[tuple[str, ...]] = ("pr_number", "run_id")
STR_FIELDS: Final[tuple[str, ...]] = ("head_sha", "conclusion")
CI_FIELDS: Final[frozenset[str]] = frozenset(INT_FIELDS + STR_FIELDS)

#: Renamed to this by ``release-slate-check --consume`` when Stage 0 passed (#646).
USED_AUTHORISATION_FILE: Final[str] = "untracked/release-authorisation.used.json"
#: The approval ``release-authorise`` wrote and Stage 0 has not used up yet.
AUTHORISATION_FILE: Final[str] = "untracked/release-authorisation.json"
#: The route invoke.sh records itself at a fresh start (#657); the agent never writes it.
ROUTE_FILE: Final[str] = "untracked/release-route"
AUTHORISED_BY_KEY: Final[str] = "authorised_by"
TERMINAL_ROUTE: Final[str] = "terminal"
TEAMCHAT_PREFIX: Final[str] = "teamchat:"
#: The config surfaces of the tree this script belongs to: the tree being tagged.
SURFACES_DIR: Final[Path] = (
    Path(__file__).resolve().parents[2] / "src" / "claude_code_hooks_daemon" / "config_surfaces"
)
CURRENT_SURFACE: Final[str] = "current.json"
SURFACE_REGENERATE: Final[str] = "scripts/release/write_config_surface.py --release"

FetchRun = Callable[[int], Mapping[str, Any]]
HeadResolver = Callable[[], str]


class ReleaseCiError(Exception):
    """The release CI record does not authorise tagging; message is ``reason: detail``."""


@dataclass(frozen=True)
class CiRecord:
    """The release pull request's CI result as recorded in the state file."""

    pr_number: int
    run_id: int
    head_sha: str
    conclusion: str


def load_state(path: Path) -> dict[str, Any]:
    """Read the release state file; it must exist and hold a JSON object."""
    if not path.is_file():
        raise ReleaseCiError(f"no-state-file: {path} does not exist")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ReleaseCiError(f"unreadable-state-file: {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ReleaseCiError(f"unreadable-state-file: {path} is not a JSON object")
    return data


def _positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def parse_ci_record(state: Mapping[str, Any]) -> CiRecord:
    """Strictly validate the ``ci`` record: every field present, typed, none unknown."""
    if CI_KEY not in state:
        raise ReleaseCiError(f"no-ci-record: state file has no '{CI_KEY}' record")
    raw = state[CI_KEY]
    if not isinstance(raw, dict):
        raise ReleaseCiError(f"malformed-ci-record: '{CI_KEY}' is not an object")
    missing = sorted(CI_FIELDS - raw.keys())
    if missing:
        raise ReleaseCiError(f"malformed-ci-record: missing {', '.join(missing)}")
    unknown = sorted(str(key) for key in raw.keys() - CI_FIELDS)
    if unknown:
        raise ReleaseCiError(f"malformed-ci-record: unknown field {', '.join(unknown)}")
    for name in INT_FIELDS:
        if not _positive_int(raw[name]):
            raise ReleaseCiError(f"malformed-ci-record: {name} must be a positive integer")
    sha = raw["head_sha"]
    if not isinstance(sha, str) or not SHA_PATTERN.fullmatch(sha):
        raise ReleaseCiError("malformed-ci-record: head_sha must be 40 lowercase hex digits")
    conclusion = raw["conclusion"]
    if not isinstance(conclusion, str) or not conclusion:
        raise ReleaseCiError("malformed-ci-record: conclusion must be a non-empty string")
    return CiRecord(
        pr_number=raw["pr_number"],
        run_id=raw["run_id"],
        head_sha=sha,
        conclusion=conclusion,
    )


def fetch_live_run(run_id: int) -> dict[str, Any]:
    """Ask GitHub for the run's conclusion and head sha (the network seam)."""
    cmd = ["gh", "run", "view", str(run_id), "--json", "conclusion,headSha"]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    except OSError as exc:
        raise ReleaseCiError(f"live-run-unavailable: cannot run gh: {exc}") from exc
    if result.returncode != 0:
        raise ReleaseCiError(
            f"live-run-unavailable: gh exited {result.returncode}: {result.stderr.strip()}"
        )
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise ReleaseCiError(f"live-run-unavailable: gh printed non-JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise ReleaseCiError("live-run-unavailable: gh did not print a JSON object")
    return payload


def resolve_head() -> str:
    """The commit about to be tagged: the full sha at HEAD."""
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        raise ReleaseCiError(f"head-unresolvable: git exited {result.returncode}")
    return result.stdout.strip()


def verify(state: Mapping[str, Any], *, head_sha: str, fetch_run: FetchRun) -> CiRecord:
    """Raise ReleaseCiError unless CI passed on exactly ``head_sha``, recorded and live."""
    record = parse_ci_record(state)
    if record.conclusion != GREEN:
        raise ReleaseCiError(
            f"ci-not-green: run {record.run_id} concluded '{record.conclusion}', not '{GREEN}'"
        )
    if record.head_sha != head_sha:
        raise ReleaseCiError(f"head-not-tested: CI passed {record.head_sha} but HEAD is {head_sha}")
    live = fetch_run(record.run_id)
    for live_key, expected in (("conclusion", record.conclusion), ("headSha", record.head_sha)):
        actual = live.get(live_key)
        if actual != expected:
            raise ReleaseCiError(
                f"live-run-mismatch: run {record.run_id} {live_key} is {actual!r}, "
                f"state file records {expected!r}"
            )
    return record


def _refuse_pending(root: Path, route: str, event_id: str) -> None:
    """Refuse while this event's approval still waits to be used up.

    The used file keeps only the LAST consumed copy, so under a standing grant
    an earlier use's consume would otherwise vouch for a later use whose
    Stage 0 skipped ``--consume`` (#646 review). An unreadable pending file
    could be this event's, so it refuses too.
    """
    pending = root / AUTHORISATION_FILE
    if not pending.exists():
        return
    try:
        record = json.loads(pending.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ReleaseCiError(
            f"authorisation-not-consumed: {pending} is unreadable, so it may be {route}'s: {exc}"
        ) from exc
    if not isinstance(record, dict) or record.get("event_id") == event_id:
        raise ReleaseCiError(
            f"authorisation-not-consumed: {route} is still pending in {pending}; run "
            f"bin/hooks-daemon release-slate-check --consume '{route}'"
        )


def check_route_recorded(state: Mapping[str, Any], root: Path) -> None:
    """Refuse when the state file's route is not the one invoke.sh recorded (#657).

    ``authorised_by`` in the state file is written by the agent, so on its own it
    could present a teamchat-started release as a terminal one and skip the
    consume check. invoke.sh writes the route it judged to :data:`ROUTE_FILE` at
    every fresh start; a missing record refuses, as does any difference.

    Args:
        state: The release state file's contents.
        root: The main checkout, which holds the route record.
    """
    record = root / ROUTE_FILE
    try:
        recorded = record.read_text(encoding="utf-8").strip()
    except FileNotFoundError as exc:
        raise ReleaseCiError(
            f"no-route-record: {record} is missing; start the release through invoke.sh"
        ) from exc
    except OSError as exc:
        raise ReleaseCiError(f"no-route-record: {record} is unreadable: {exc}") from exc
    route = state.get(AUTHORISED_BY_KEY)
    if route != recorded:
        raise ReleaseCiError(
            f"route-mismatch: state file {AUTHORISED_BY_KEY} is {route!r} but invoke.sh "
            f"recorded {recorded!r}"
        )


def check_authorisation_consumed(state: Mapping[str, Any], root: Path) -> None:
    """Refuse a teamchat-started release whose Stage 0 never used the authorisation up.

    The teamchat route's approval is spent only by ``release-slate-check --consume``
    (#646); a release that ran Stage 0 without it would leave the approval live
    for another release. So tagging needs the used file to name this release's
    event. A terminal release has nothing to consume. Any other value, or none,
    refuses: the route is never guessed.

    Args:
        state: The release state file's contents.
        root: The main checkout, which holds the used file.
    """
    route = state.get(AUTHORISED_BY_KEY)
    if route == TERMINAL_ROUTE:
        return
    if not isinstance(route, str) or not route.startswith(TEAMCHAT_PREFIX):
        raise ReleaseCiError(
            f"no-authorised-by: state file {AUTHORISED_BY_KEY} is {route!r}, "
            f"not {TERMINAL_ROUTE!r} or {TEAMCHAT_PREFIX}<event-id>"
        )
    event_id = route.removeprefix(TEAMCHAT_PREFIX)
    if not event_id:
        raise ReleaseCiError(f"no-authorised-by: state file {AUTHORISED_BY_KEY} names no event")
    _refuse_pending(root, route, event_id)
    used = root / USED_AUTHORISATION_FILE
    if not used.exists():
        raise _not_consumed(route)
    try:
        record = json.loads(used.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ReleaseCiError(f"authorisation-not-consumed: {used} is unreadable: {exc}") from exc
    if not isinstance(record, dict) or record.get("event_id") != event_id:
        raise _not_consumed(route)


def _not_consumed(route: str) -> ReleaseCiError:
    """The error for an authorisation Stage 0 never used up."""
    return ReleaseCiError(
        f"authorisation-not-consumed: Stage 0 did not use up {route}; run "
        f"bin/hooks-daemon release-slate-check --consume '{route}' (add --accept "
        "if the release accepts in-flight work)"
    )


def _read_surface(path: Path) -> bytes:
    """The file's raw bytes, so the comparison really is byte for byte.

    An unreadable file is a refusal with a reason, never a traceback.
    """
    try:
        return path.read_bytes()
    except OSError as exc:
        raise ReleaseCiError(f"surface-unreadable: {path.name}: {exc.strerror or exc}") from exc


def check_release_surface(state: Mapping[str, Any], surfaces_dir: Path) -> None:
    """Raise ReleaseCiError unless the release's config surface is the tree's current one.

    After a release, main keeps the version while ``current.json`` follows new config,
    so the two can only be required to agree here, before tagging, while merges are
    frozen. A stale copy would judge every config pinned to this release by the
    previous release's keys.
    """
    version = state.get("version")
    if not isinstance(version, str) or not version:
        raise ReleaseCiError("surface-unchecked: the state file names no release version")
    name = f"v{version}.json"
    released = surfaces_dir / name
    if not released.is_file():
        raise ReleaseCiError(f"surface-missing: {name}; run {SURFACE_REGENERATE} {version}")
    released_bytes = _read_surface(released)
    if released_bytes != _read_surface(surfaces_dir / CURRENT_SURFACE):
        raise ReleaseCiError(
            f"surface-stale: {name} differs from {CURRENT_SURFACE}; "
            f"run {SURFACE_REGENERATE} {version}"
        )


def main(
    argv: Sequence[str] | None = None,
    *,
    head_resolver: HeadResolver = resolve_head,
    fetch_run: FetchRun = fetch_live_run,
    surfaces_dir: Path = SURFACES_DIR,
) -> int:
    """Exit 0 when CI authorises tagging HEAD; otherwise print one reason line, exit 1."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    parser.add_argument("--state-file", default=DEFAULT_STATE_FILE, type=Path)
    args = parser.parse_args(argv)
    try:
        state = load_state(args.state_file)
        # The state file is <main checkout>/untracked/release-state.json.
        root = args.state_file.resolve().parent.parent
        check_route_recorded(state, root)
        check_authorisation_consumed(state, root)
        check_release_surface(state, surfaces_dir)
        record = verify(state, head_sha=head_resolver(), fetch_run=fetch_run)
    except ReleaseCiError as exc:
        print(f"release-ci: {exc}", file=sys.stderr)
        return 1
    print(f"release-ci: ok: run {record.run_id} on PR #{record.pr_number} passed {record.head_sha}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
