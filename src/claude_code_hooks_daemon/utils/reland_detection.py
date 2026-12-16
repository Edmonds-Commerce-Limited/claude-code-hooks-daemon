"""A topic re-landed on the default branch under new commit ids (Plan 00655 Task 2.7).

Owner rule (issue #629): work lands on the default branch only by merging its
ORIGINAL commits. A cherry-pick, or a rebased copy pushed as another branch and
merged, lands the same change under a new id: the branch holding the original
never reads as merged, and no merge records where the work came from. The
direct-commit reading cannot see this when the copy arrives behind a
``--no-ff`` merge, because the copy is then on a merge's second parent.

The reading, shared by the PreToolUse push guard and the git pre-push hook:

* **New commits**: every non-merge commit a push makes reachable from the
  default branch (``base..tip``, all parents), less the commits the owner's
  rulings exempt (:func:`...default_branch_landing.exempt_commit`).
* **Candidates**: the non-merge commits other branch refs hold (local branches
  and remote-tracking refs, never the default branch or a remote's ``HEAD``)
  that the pushed tip does NOT hold. That is the unmerged work on other
  branches, newest first, capped at ``cap``; a capped window is reported, never
  passed over in silence: in the refusal when something matched, otherwise in
  the advisory (:func:`reland_advisory`) the push guard and pre-push hook give.
* **Match**: a new commit whose ``git patch-id --stable`` equals a candidate's,
  and whose author name, email and author date equal the candidate's too, is a
  re-landing of that candidate. ``git cherry-pick`` and ``git rebase`` keep all
  three; the same change written separately on two branches carries a different
  author date, so it is not mistaken for a copy. A candidate committed after the
  new commit and KNOWN to be a cherry-pick of it (its ``-x`` trailer, or a local
  branch's reflog) is the copy, not the original (issue #793), so a later probe
  copy does not refuse landing the originals. Commit order alone excuses
  nothing: an original rebased after its copy was made is newer too. Patch-ids are computed only for commits
  whose changed-path set some commit on the other side shares (equal patches
  change equal paths), by ONE ``git diff-tree --stdin`` fed to ONE
  ``git patch-id``, not a process per commit.

* **Stacked branch**: when every ref holding an original is a branch stacked
  on it (the originals at its base, its own work above them), the push is a
  correct landing of the rebased topic: it is not refused, and those branches
  are named in an advisory (:func:`reland_advisory`) to rebase before landing.
  That holds only when a branch landing the copy once held the original (its
  reflog or its remote-tracking ref): a branch's oldest commit cherry-picked
  forward leaves the same shape, and is refused.
* **Own stale copy**: a candidate held only by ``<remote>/<X>`` while the local
  branch ``<X>`` is held by the pushed tip AND carries the copy is passed over.
  That is the topic itself, pushed, then rebased and merged: its remote-tracking
  ref still names the pre-rebase commits until the next push or fetch. A local
  ``<X>`` that landed earlier, or never held work, excuses nothing.

HEAD's own branch is NOT excluded from the candidates: a branch the pushed tip
holds contributes nothing anyway, and an original checked out while its copy
is pushed is exactly the case to catch.

Fails open on a git that cannot answer (no reading, a debug log line): the
direct-commit reading still stands, and a broken git must not brick pushes.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass, replace
from functools import cached_property
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.utils.default_branch_landing import (
    DefaultResolver,
    LandingPolicy,
    LoggedCommit,
    PushedRange,
    exempt_commit,
    log_commits,
    pushed_default_ranges,
)
from claude_code_hooks_daemon.utils.git_repo import run_git

logger = logging.getLogger(__name__)

#: How many commits each side of the comparison reads before the window is capped.
RELAND_WINDOW: Final[int] = 1000

_HEADS: Final[str] = "refs/heads/"
_REMOTES: Final[str] = "refs/remotes/"
_SHORT_SHA: Final[int] = 12
_LISTED: Final[int] = 10
_FIELD: Final[str] = "\x1f"
#: The line ``git cherry-pick -x`` appends, followed by the source sha and ``)``.
_PICKED_FROM: Final[str] = "(cherry picked from commit "
#: The reflog subject git records for a commit a cherry-pick made.
_CHERRY_PICK_REFLOG: Final[str] = "cherry-pick"
_CAPPED_UNMATCHED: Final[str] = (
    f"The re-landing check found no copied commit, but its window was capped: only the "
    f"newest {RELAND_WINDOW:,} commits on each side were compared, older ones were not "
    f"compared, so a copy among them would not have been seen."
)


@dataclass(frozen=True)
class Relanding:
    """A pushed commit carrying the same patch as a commit another ref holds."""

    sha: str
    subject: str
    #: The commit it copies, held by ``ref`` and not by the pushed tip.
    original: str
    #: The short name of a ref holding ``original`` (a local or remote-tracking branch).
    ref: str


@dataclass(frozen=True)
class RelandReading:
    """What one or more pushes re-land, and whether a window was capped."""

    relandings: tuple[Relanding, ...] = ()
    #: Copies a correct landing makes of commits a branch stacked on them still holds;
    #: ``ref`` names that branch, which should be rebased before it lands.
    stale: tuple[Relanding, ...] = ()
    window_capped: bool = False

    def combined(self, other: RelandReading) -> RelandReading:
        """Both readings as one, each re-landed commit (and each stale copy) listed once."""
        seen = {relanding.sha for relanding in self.relandings}
        extra = tuple(r for r in other.relandings if r.sha not in seen)
        seen_stale = {(r.sha, r.ref) for r in self.stale}
        extra_stale = tuple(r for r in other.stale if (r.sha, r.ref) not in seen_stale)
        return RelandReading(
            relandings=self.relandings + extra,
            stale=self.stale + extra_stale,
            window_capped=self.window_capped or other.window_capped,
        )


def _candidate_revisions(default: str) -> list[str]:
    """Every branch ref but the default branch's copies, as ``git log`` revisions."""
    return [
        f"--exclude={default}",
        "--branches",
        f"--exclude=*/{default}",
        "--exclude=*/HEAD",
        "--remotes",
    ]


def _windowed(commits: list[LoggedCommit], cap: int) -> tuple[list[LoggedCommit], bool]:
    """The first ``cap`` commits, and whether there were more (read with ``cap + 1``)."""
    return commits[:cap], len(commits) > cap


def _patch_ids(repo: Path, shas: Sequence[str]) -> dict[str, str]:
    """``{sha: patch-id}`` for every commit in ``shas`` with a non-empty diff.

    One ``git diff-tree --stdin`` (binary-safe, renames off) piped to one
    ``git patch-id --stable``. Empty when git cannot answer.
    """
    diff = run_git(
        repo,
        "diff-tree",
        "-p",
        "--binary",
        "--full-index",
        "--no-renames",
        "--no-color",
        "--no-ext-diff",
        "--stdin",
        stdin_text="".join(f"{sha}\n" for sha in shas),
    )
    if diff.returncode != 0:
        logger.debug("reland reading skipped: git diff-tree failed: %s", diff.stderr.strip())
        return {}
    ids = run_git(repo, "patch-id", "--stable", stdin_text=diff.stdout)
    if ids.returncode != 0:
        logger.debug("reland reading skipped: git patch-id failed: %s", ids.stderr.strip())
        return {}
    found: dict[str, str] = {}
    for line in ids.stdout.splitlines():
        words = line.split()
        if len(words) == 2:
            found[words[1]] = words[0]
    return found


@dataclass(frozen=True)
class _Authorship:
    """A commit's author identity (name, email, raw author date) and its commit time."""

    identity: str
    committed: int


def _authorship(repo: Path, shas: Sequence[str]) -> dict[str, _Authorship]:
    """``{sha: author identity and committer time}`` from ONE ``git log --no-walk``.

    Empty when git cannot answer, so nothing matches: the reading fails open.
    """
    result = run_git(
        repo,
        "log",
        "--no-walk=unsorted",
        "--date=raw",
        f"--format=%H{_FIELD}%ct{_FIELD}%an{_FIELD}%ae{_FIELD}%ad",
        "--stdin",
        stdin_text="".join(f"{sha}\n" for sha in shas),
    )
    if result.returncode != 0:
        logger.debug("reland reading skipped: git log of authors failed: %s", result.stderr.strip())
        return {}
    found: dict[str, _Authorship] = {}
    for line in result.stdout.splitlines():
        sha, _, rest = line.partition(_FIELD)
        committed, _, identity = rest.partition(_FIELD)
        if committed.isdigit():
            found[sha] = _Authorship(identity=identity, committed=int(committed))
    return found


def _picked_from_trailer(repo: Path, held: str, pushed: str) -> bool:
    """Whether ``held``'s message records ``git cherry-pick -x`` of ``pushed``."""
    message = run_git(repo, "log", "-1", "--format=%B", held)
    return message.returncode == 0 and f"{_PICKED_FROM}{pushed})" in message.stdout


def _picked_by_reflog(repo: Path, held: str, default: str) -> bool:
    """Whether a local branch holding ``held`` recorded it as made by a cherry-pick."""
    for refname in _holding_refs(repo, held, default):
        if not refname.startswith(_HEADS):
            continue
        entries = run_git(repo, "reflog", "show", f"--format=%H{_FIELD}%gs", refname)
        if entries.returncode != 0:
            continue
        for line in entries.stdout.splitlines():
            sha, _, subject = line.partition(_FIELD)
            if sha == held and subject.startswith(_CHERRY_PICK_REFLOG):
                return True
    return False


def _known_copy_of(repo: Path, held: str, pushed: str, default: str) -> bool:
    """Whether there is positive evidence that ``held`` was made by copying ``pushed``."""
    return _picked_from_trailer(repo, held, pushed) or _picked_by_reflog(repo, held, default)


def _copied_from(
    repo: Path, sha: str, shas: Sequence[str], authors: dict[str, _Authorship], default: str
) -> str | None:
    """The held commit ``sha`` re-lands: same patch and author identity, and not its copy.

    Patch-id and author identity match both ways round, so the copy is told from
    the original by evidence, not by assumption. A held commit made AFTER ``sha``
    that is KNOWN to be a cherry-pick of it (a ``cherry picked from commit``
    trailer naming ``sha``, or a local branch whose reflog records a cherry-pick
    making it) is the copy (issue #793): pushing ``sha``, the original, re-lands
    nothing. Commit order alone is never enough, since a rebase or amend of the
    original after the copy was made leaves the original newer; without evidence
    the held commit counts as the original, as it always did, and so does one
    made in the same second. Evidence git cannot read counts as absent.
    """
    pushed = authors.get(sha)
    if pushed is None:
        return None
    for other in shas:
        held = authors.get(other)
        if other == sha or held is None or held.identity != pushed.identity:
            continue
        if held.committed <= pushed.committed or not _known_copy_of(repo, other, sha, default):
            return other
    return None


def _is_default_copy(refname: str, default: str) -> bool:
    if refname == f"{_HEADS}{default}":
        return True
    if not refname.startswith(_REMOTES):
        return False
    leaf = refname.rsplit("/", 1)[-1]
    return leaf in (default, "HEAD")


def _holding_refs(repo: Path, sha: str, default: str) -> list[str]:
    """The full names of the branch refs holding ``sha``, the default branch's copies aside."""
    listed = run_git(
        repo, "for-each-ref", "--contains", sha, "--format=%(refname)", _HEADS, _REMOTES
    )
    if listed.returncode != 0:
        return []
    return [name for name in listed.stdout.split() if not _is_default_copy(name, default)]


def _short_ref(refs: Sequence[str], sha: str) -> str:
    """The short name of one of ``refs``, a local branch first; ``sha`` shortened if none."""
    for prefix in (_HEADS, _REMOTES):
        for name in refs:
            if name.startswith(prefix):
                return name.removeprefix(prefix)
    return sha[:_SHORT_SHA]


class _TipView:
    """What the pushed tip already lands, read lazily: nothing until a match asks.

    Every read is cached, so each git call runs at most once per branch or per
    copied commit in one reading: the cost grows with the matches, not with
    the repository's branch count.
    """

    def __init__(self, repo: Path, tip: str, base: str) -> None:
        self._repo = repo
        self._tip = tip
        self._base = base
        self._carried: dict[str, frozenset[str]] = {}
        self._landers: dict[str, tuple[str, ...]] = {}
        self._old_copies: dict[str, frozenset[str]] = {}

    @cached_property
    def landed_branches(self) -> frozenset[str]:
        """Short names of the local branches the pushed tip holds."""
        merged = run_git(
            self._repo, "for-each-ref", "--merged", self._tip, "--format=%(refname)", _HEADS
        )
        landed = merged.stdout.split() if merged.returncode == 0 else []
        return frozenset(name.removeprefix(_HEADS) for name in landed)

    @cached_property
    def remotes(self) -> tuple[str, ...]:
        """The repository's remote names, longest first, to split a remote-tracking ref."""
        listed = run_git(self._repo, "remote")
        names = listed.stdout.split() if listed.returncode == 0 else []
        return tuple(sorted(names, key=len, reverse=True))

    def _rev_set(self, *args: str, stdin_text: str | None = None) -> frozenset[str]:
        listed = run_git(self._repo, "rev-list", *args, stdin_text=stdin_text)
        return frozenset(listed.stdout.split()) if listed.returncode == 0 else frozenset()

    def _carried_by(self, branch: str) -> frozenset[str]:
        """The commits landed ``branch`` adds over the pushed range's base (part of the push)."""
        if branch not in self._carried:
            self._carried[branch] = self._rev_set(f"{_HEADS}{branch}", "--not", self._base)
        return self._carried[branch]

    def is_own_stale_copy(self, refname: str, copy: str) -> bool:
        """Whether ``refname`` is ``<remote>/<X>`` while landed local ``<X>`` carries ``copy``.

        That remote-tracking ref still holds the commits ``X`` had before it was
        rebased; the push lands ``X`` itself, with the rebased copy on it, so its
        old copy is no re-land source. A local ``X`` that does not carry the copy
        (it landed earlier, or never held work) excuses nothing: the copy came
        from somewhere else.
        """
        tracked = refname.removeprefix(_REMOTES)
        if tracked == refname:
            return False
        for remote in self.remotes:
            if tracked.startswith(f"{remote}/"):
                branch = tracked.removeprefix(f"{remote}/")
                return branch in self.landed_branches and copy in self._carried_by(branch)
        return False

    def _landing_branches(self, copy: str, default: str) -> tuple[str, ...]:
        """The landed local branches (the default branch aside) that carry ``copy``."""
        if copy not in self._landers:
            listed = run_git(
                self._repo,
                "for-each-ref",
                "--contains",
                copy,
                "--merged",
                self._tip,
                "--format=%(refname)",
                _HEADS,
            )
            names = listed.stdout.split() if listed.returncode == 0 else []
            self._landers[copy] = tuple(
                name.removeprefix(_HEADS) for name in names if name != f"{_HEADS}{default}"
            )
        return self._landers[copy]

    def _old_copy_of(self, branch: str) -> frozenset[str]:
        """The commits ``branch``'s old tips hold that the pushed tip does not.

        Old tips are its reflog entries and its remote-tracking refs: where its
        pre-rebase commits still are after a rebase lands it.
        """
        if branch not in self._old_copies:
            reflog = run_git(self._repo, "log", "-g", "--format=%H", f"{_HEADS}{branch}")
            tips = reflog.stdout.split() if reflog.returncode == 0 else []
            patterns = [f"{_REMOTES}{remote}/{branch}" for remote in self.remotes]
            if patterns:
                tracked = run_git(self._repo, "for-each-ref", "--format=%(objectname)", *patterns)
                if tracked.returncode == 0:
                    tips.extend(tracked.stdout.split())
            stdin = "".join(f"{sha}\n" for sha in tips) + f"^{self._tip}\n"
            self._old_copies[branch] = self._rev_set("--stdin", stdin_text=stdin)
        return self._old_copies[branch]

    def landed_by_rebase(self, copy: str, original: str, default: str) -> bool:
        """Whether a branch landing ``copy`` once held ``original`` itself (before a rebase).

        Separates a rebased topic, whose stacked branches only need rebasing, from
        a commit cherry-picked off the bottom of a longer branch, which no landing
        branch ever held.
        """
        return any(
            original in self._old_copy_of(branch)
            for branch in self._landing_branches(copy, default)
        )


def _path_key(paths: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(sorted(set(paths)))


def relanded_commits(
    repo: Path,
    tip: str,
    base: str | None,
    default: str,
    policy: LandingPolicy,
    cap: int = RELAND_WINDOW,
) -> RelandReading:
    """The commits ``base..tip`` adds that copy a commit another branch still holds.

    ``base`` None (the remote's default branch is unknown here) reads nothing:
    the git pre-push hook, which always has the remote's sha, reads it then.
    """
    if base is None:
        return RelandReading()
    logged, new_capped = _windowed(
        log_commits(repo, [tip, "--not", base], no_merges=True, limit=cap + 1), cap
    )
    new = [
        commit
        for commit in logged
        if commit[3] and not exempt_commit(commit[1], commit[2], commit[3], policy)
    ]
    if not new:
        return RelandReading(window_capped=new_capped)
    held, held_capped = _windowed(
        log_commits(
            repo,
            [*_candidate_revisions(default), "--not", tip],
            no_merges=True,
            limit=cap + 1,
        ),
        cap,
    )
    capped = new_capped or held_capped
    new_keys = {_path_key(commit[3]) for commit in new}
    candidates = [commit for commit in held if commit[3] and _path_key(commit[3]) in new_keys]
    held_keys = {_path_key(commit[3]) for commit in candidates}
    new = [commit for commit in new if _path_key(commit[3]) in held_keys]
    if not new:
        return RelandReading(window_capped=capped)
    ids = _patch_ids(repo, [commit[0] for commit in (*new, *candidates)])
    originals: dict[str, list[str]] = {}
    for commit in candidates:
        patch_id = ids.get(commit[0])
        if patch_id is not None:
            originals.setdefault(patch_id, []).append(commit[0])
    pairs = [(commit, originals.get(ids.get(commit[0], ""), [])) for commit in new]
    pairs = [(commit, shas) for commit, shas in pairs if shas]
    if not pairs:
        return RelandReading(window_capped=capped)
    authors = _authorship(repo, [sha for commit, shas in pairs for sha in (commit[0], *shas)])
    view = _TipView(repo, tip, base)
    matched: list[tuple[Relanding, list[str]]] = []
    for (sha, _parents, subject, _paths), shas in pairs:
        original = _copied_from(repo, sha, shas, authors, default)
        if original is None:
            continue
        holding = _holding_refs(repo, original, default)
        if holding:
            holding = [ref for ref in holding if not view.is_own_stale_copy(ref, sha)]
            if not holding:
                continue
        matched.append((Relanding(sha=sha, subject=subject, original=original, ref=""), holding))
    return _classified(repo, tip, matched, capped, view, default)


def _stacked_on_copies(repo: Path, refname: str, tip: str, copied: frozenset[str]) -> bool:
    """Whether ``refname``'s unlanded commits are copied commits with its own work on top.

    Oldest first, the branch must hold one or more of ``copied`` and then one
    or more commits that are not, with no copied commit above its own work: the
    shape a branch stacked on a topic keeps after that topic is rebased and lands.
    A copied commit sitting above the branch's own work was picked off it instead.
    """
    listed = run_git(
        repo, "rev-list", "--reverse", "--topo-order", "--no-merges", refname, "--not", tip
    )
    if listed.returncode != 0:
        return False
    shas = listed.stdout.split()
    base = 0
    while base < len(shas) and shas[base] in copied:
        base += 1
    own = shas[base:]
    return base > 0 and bool(own) and not any(sha in copied for sha in own)


def _classified(
    repo: Path,
    tip: str,
    matched: Sequence[tuple[Relanding, list[str]]],
    capped: bool,
    view: _TipView,
    default: str,
) -> RelandReading:
    """Split matched copies into re-landings and stale copies a stacked branch carries.

    A copy is a re-landing when any ref holding its original is a source: a
    branch whose unlanded work is the original itself (or holds no ref at all).
    When every holding ref is stacked on the originals, the push is a correct
    landing of the rebased topic, and those refs only need rebasing; but only
    when a branch landing the copy once held the original itself (its reflog or
    remote-tracking ref), since a branch's oldest commit cherry-picked forward
    leaves the same shape behind.
    """
    copied = frozenset(relanding.original for relanding, _refs in matched)
    stacked: dict[str, bool] = {}
    relandings: list[Relanding] = []
    stale: list[Relanding] = []
    for relanding, holding in matched:
        for ref in holding:
            if ref not in stacked:
                stacked[ref] = _stacked_on_copies(repo, ref, tip, copied)
        sources = [ref for ref in holding if not stacked[ref]]
        rebased = not sources and bool(holding)
        if rebased and not view.landed_by_rebase(relanding.sha, relanding.original, default):
            sources = list(holding)
        if sources or not holding:
            relandings.append(replace(relanding, ref=_short_ref(sources, relanding.original)))
        else:
            stale.extend(
                replace(relanding, ref=_short_ref([ref], relanding.original)) for ref in holding
            )
    return RelandReading(relandings=tuple(relandings), stale=tuple(stale), window_capped=capped)


def relandings_in_ranges(ranges: Sequence[PushedRange], policy: LandingPolicy) -> RelandReading:
    """The re-landings of every pushed range, combined."""
    reading = RelandReading()
    for pushed in ranges:
        reading = reading.combined(
            relanded_commits(pushed.repo, pushed.tip, pushed.base, pushed.default, policy)
        )
    return reading


def relanded_commits_pushed(
    command: str,
    cwd: Path,
    default_for: DefaultResolver,
    remote: str,
    policy: LandingPolicy,
) -> RelandReading:
    """The re-landings ``command``'s pushes to a default branch would carry."""
    return relandings_in_ranges(pushed_default_ranges(command, cwd, default_for, remote), policy)


def reland_advisory(reading: RelandReading, default: str) -> str | None:
    """What a push that is let through should still hear, or None.

    Names each branch stacked on pre-rebase commits this push lands, which
    should be rebased onto ``default`` before it lands, and says when a capped
    window found no re-landing (a refusal says so in its own text instead).
    """
    parts: list[str] = []
    by_ref: dict[str, list[Relanding]] = {}
    for relanding in reading.stale:
        by_ref.setdefault(relanding.ref, []).append(relanding)
    lines = [
        f"  {ref} carries a stale copy of {len(carried)} commit(s) this push lands under "
        f"new ids ({', '.join(r.original[:_SHORT_SHA] for r in carried[:_LISTED])}): "
        f"rebase {ref} onto {default} before it lands, so the old copies drop out"
        for ref, carried in by_ref.items()
    ]
    if lines:
        header = "Branches stacked on pre-rebase commits of the work this push lands:"
        parts.append(header + "\n" + "\n".join(lines))
    if reading.window_capped and not reading.relandings:
        parts.append(_CAPPED_UNMATCHED)
    return "\n\n".join(parts) if parts else None


def describe_relandings(reading: RelandReading) -> str:
    """One line per re-landed commit for a refusal; says when a window was capped."""
    lines = [
        f"  {r.sha[:_SHORT_SHA]} re-lands {r.original[:_SHORT_SHA]} from {r.ref} "
        f"under a new id: merge {r.ref} instead ({r.subject})"
        for r in reading.relandings[:_LISTED]
    ]
    hidden = len(reading.relandings) - _LISTED
    if hidden > 0:
        lines.append(f"  ... and {hidden} more")
    text = "Commits this push lands as copies of another branch's commits:\n" + "\n".join(lines)
    if reading.window_capped:
        text += (
            "\n\nThe comparison window was capped (the newest commits on each side were "
            "compared, older ones were not), so this list may be incomplete."
        )
    return text
