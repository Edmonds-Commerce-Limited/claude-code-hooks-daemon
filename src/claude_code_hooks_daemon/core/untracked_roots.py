"""Which directory a scratch sweep may judge, and with what TTL (Plan 00627 DESIGN.md section 4.1).

Every sweep root goes through :func:`resolve_sweep_root`. It refuses, before
anything is listed:

- ``untracked/repos``, every reference-repository root and the archive store
  (``untracked/scratch-archive``) and the hold store (``untracked/scratch-held``), whatever ``scratch.untracked_ttl`` says,
  and any path inside one of them;
- the project root, ``untracked/`` itself, and any path that holds the project;
- a directory whose TTL is ``"*"`` (never cleared), which is what an unlisted
  ``untracked/`` directory falls through to by default;
- any root that is not inside THIS project's ``untracked/`` (a tracked
  directory, a test tree, another checkout);
- any root whose path, literal or link-resolved, passes through an
  ``untracked/repos`` or ``untracked/scratch-archive`` of ANY checkout;
- a root at or inside a repository (a ``.git`` of any type, or the bare
  shape) below ``untracked/``: its parts would be judged as loose entries.
  A repository is judged whole, as one entry of the root that holds it.

A protected path that lies inside an accepted root is skipped as an entry and
named in a note. A root at any depth inside ``untracked/`` takes the TTL of
its first directory there (``untracked/logs/inner`` is ``logs``), but only a
first-level ``untracked/<key>`` root may be applied, expired or restored into
(``SweepRoot.apply_refusal``). Paths are compared both as
given and with links resolved, so a link cannot carry a root past the check.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from claude_code_hooks_daemon.config.models import ScratchConfig
from claude_code_hooks_daemon.utils.path_containment import (
    path_is_relative_to,
    path_relative_to,
)

#: ``untracked/`` directories never swept, whatever the config says. The last two are the old
#: archive and hold stores: nothing writes them now, and a project may still carry content in them.
NEVER_SWEPT: tuple[str, ...] = ("repos", "scratch-archive", "scratch-held")

#: The default sweep root's TTL key.
SCRATCH_KEY = "scratch"

_UNTRACKED = "untracked"


@dataclass(frozen=True)
class SweepRoot:
    """A root the sweep may judge, or why it may not."""

    path: Path
    #: Hours; None when the root is refused.
    ttl_hours: int | None
    #: Empty when the root may be swept.
    refusal: str
    #: Entry names that hold a protected path and are never judged.
    skip: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    #: Empty when ``--apply``, expiry and ``restore`` may act on this root: only
    #: a first-level ``untracked/<key>``, in every form. A deeper root is judged
    #: but never acted on, because protections whose source lies outside it (an
    #: alternates borrower beside it, a working directory above it) are invisible
    #: from inside it.
    apply_refusal: str = ""


def _forms(path: Path) -> tuple[Path, ...]:
    absolute = Path(path).absolute()
    resolved = absolute.resolve()
    return (absolute,) if resolved == absolute else (absolute, resolved)


def _within(path: Path, container: Path) -> bool:
    return path == container or path_is_relative_to(path, container)


def _is_repository(directory: Path) -> bool:
    """A ``.git`` of any type in ``directory``, or the bare shape; ``lstat`` only."""
    if os.path.lexists(directory / ".git"):
        return True
    try:
        return (
            stat.S_ISREG(os.lstat(directory / "HEAD").st_mode)
            and stat.S_ISDIR(os.lstat(directory / "objects").st_mode)
            and stat.S_ISDIR(os.lstat(directory / "refs").st_mode)
        )
    except OSError:
        return False


def _repository_at_or_above(form: Path, project_forms: Sequence[Path]) -> Path | None:
    """The first repository at ``form`` or above it, up to (not including) ``untracked/``."""
    for project in project_forms:
        untracked = project / _UNTRACKED
        if not path_is_relative_to(form, untracked):
            continue
        directory = form
        while directory != untracked:
            if _is_repository(directory):
                return directory
            directory = directory.parent
    return None


def resolve_sweep_root(
    root: Path,
    *,
    project_root: Path,
    config: ScratchConfig,
    reference_roots: Sequence[str],
) -> SweepRoot:
    """Resolve ``root`` against the never-swept set and its TTL; reads no directory listing."""
    project_forms = _forms(project_root)
    protected: list[Path] = []
    for project in project_forms:
        protected.extend(project / _UNTRACKED / name for name in NEVER_SWEPT)
        protected.extend(project / reference for reference in reference_roots)
    root_forms = _forms(root)

    def refused(reason: str) -> SweepRoot:
        return SweepRoot(Path(root), None, reason, apply_refusal=reason)

    for form in root_forms:
        parts = form.parts
        for index in range(len(parts) - 1):
            if parts[index] == _UNTRACKED and parts[index + 1] in NEVER_SWEPT:
                return refused(
                    f"{root} passes through an untracked/{parts[index + 1]} directory: never swept"
                )
        for project in project_forms:
            if form in (project, project / _UNTRACKED):
                return refused(f"{root} is the project or its untracked/ directory: never swept")
            if path_is_relative_to(project, form):
                return refused(f"{root} holds the project: never swept")
        for guarded in protected:
            if _within(form, guarded):
                return refused(f"{root} is or lies inside {guarded}: never swept")

    keys = {
        path_relative_to(form, project / _UNTRACKED).parts[0]
        for form in root_forms
        for project in project_forms
        if path_is_relative_to(form, project / _UNTRACKED)
    }
    if len(keys) > 1:
        return refused(f"{root} names more than one untracked/ directory once links are resolved")
    if not keys or not all(
        any(path_is_relative_to(form, project / _UNTRACKED) for project in project_forms)
        for form in root_forms
    ):
        return refused(f"{root} is not inside this project's untracked/ directory: never swept")
    key = keys.pop()
    for form in root_forms:
        holder = _repository_at_or_above(form, project_forms)
        if holder is not None:
            return refused(
                f"{root} is at or inside the repository {holder}: its parts would be judged "
                "as loose entries; never swept"
            )
    try:
        ttl = config.ttl_hours_for(key)
    except ValueError as exc:
        return refused(f"untracked/{key} has a malformed TTL, so it is never swept: {exc}")
    if ttl is None:
        return refused(f'untracked/{key} has the TTL "*": never swept')

    skip: set[str] = set()
    for form in root_forms:
        for guarded in protected:
            if path_is_relative_to(guarded, form):
                skip.add(path_relative_to(guarded, form).parts[0])
    ordered = tuple(sorted(skip))
    notes = tuple(f"entry {name} holds a never-swept path: not judged" for name in ordered)
    first_level = all(
        any(form.parent == project / _UNTRACKED for project in project_forms) for form in root_forms
    )
    apply_refusal = (
        ""
        if first_level
        else (
            f"{root} is below untracked/{key}: only a first-level untracked/<key> root may "
            "be applied, expired or restored into (a narrower root cannot see protections "
            f"whose source lies outside it); use --root untracked/{key}"
        )
    )
    return SweepRoot(Path(root), ttl, "", ordered, notes, apply_refusal)


def loose_restore_root(root: Path, *, project_root: Path) -> SweepRoot | None:
    """The project's ``untracked/`` itself as a ``restore`` target, or None for any other root.

    Plain files archived from a merged worktree's ``untracked/`` (N851) are recorded
    under ``untracked`` and come back there. The directory is never judged, applied
    to or expired (no TTL), so this is for ``restore`` only: the caller keeps
    every other action on :func:`resolve_sweep_root`'s refusal.
    """
    project = _forms(project_root)
    if not all(form in {p / _UNTRACKED for p in project} for form in _forms(root)):
        return None
    return SweepRoot(Path(root), 0, "")


__all__ = [
    "NEVER_SWEPT",
    "SCRATCH_KEY",
    "SweepRoot",
    "loose_restore_root",
    "resolve_sweep_root",
]
