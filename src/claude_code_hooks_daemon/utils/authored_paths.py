"""Resolving a path an AUTHOR wrote in a document (Plan 00412).

The single place the daemon answers "does this relative target exist?" for a
path it did not choose itself — a markdown link, a path quoted in a plan.

:meth:`pathlib.Path.exists` stats the path exactly as written, which makes
``..`` a FILESYSTEM operation: every directory along the way has to exist for
the answer to be about the target at all. So::

    (Path("CLAUDE/Security") / "../Routine/x.md").exists()

is False whenever ``CLAUDE/Security/`` does not exist yet — which is precisely
the state of the first document written into a new directory, with the target
sitting on disk the whole time. In the edit-time docs gate a new dead link is
BLOCK severity, so that write was denied and no retry could succeed: the
directory only comes into being by the write being allowed.

Normalising ``..`` lexically first is not a workaround for that; it is the more
faithful answer. A markdown renderer resolves a link by text, never by
following the filesystem, so the lexical result is the one a reader of the
rendered document will actually experience. The two readings differ only when a
symlink sits on the path, and there the renderer's answer is the one a docs
check is trying to predict.

Enforced by ``scripts/qa/check_authored_path_stat.py``, which fails the build
on a stat predicate applied to a join anywhere in the trees that resolve
authored paths.
"""

from __future__ import annotations

import os
from pathlib import Path

from claude_code_hooks_daemon.utils.git_repo import meta_worktree_for_checkout
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to


def authored_path(base: Path, target: str | Path) -> Path:
    """``target``, written relative to ``base``, normalised LEXICALLY.

    No filesystem access at all: ``..`` is resolved by text, so no directory
    along the way has to exist and no symlink is followed.

    Args:
        base: The directory ``target`` is written relative to.
        target: The path as the author wrote it.

    Returns:
        The normalised path. Nothing is asserted about it existing, or about
        it staying under ``base`` — see :func:`contained_authored_path` for
        the second question.
    """
    return Path(os.path.normpath(base / target))


def contained_authored_path(
    base: Path, target: str | Path, within: Path | None = None
) -> Path | None:
    """``target`` resolved, but only when the result stays inside ``base``.

    A DIFFERENT question from :func:`authored_path_exists`, and the one to ask
    before OPENING a path a document named. Normalising makes
    ``src/../../etc/passwd`` resolve faithfully to a real file; that is not the
    same as it being a file the daemon may read. Reading it would make the
    daemon a content oracle over anything the filesystem can reach, and
    ``secret_file_guard`` cannot help — that guard judges the path an AGENT
    names, and nothing an agent typed names the file when the daemon follows a
    marker inside a document.

    Three vectors escape ``base``, and they need two different tests:

    - a ``..`` hop, and an ABSOLUTE target (which discards ``base`` entirely,
      by pathlib's own rule) — both caught lexically;
    - a SYMLINK pointing out, caught only by resolving.

    Resolving is right here and wrong in :func:`authored_path_exists`, which
    stays lexical on purpose: that function predicts what a markdown renderer
    will show a reader, and a renderer resolves a link by text. This one
    predicts where an ``open()`` will land, and ``open()`` follows the link.
    Same input, two correct answers, because the questions differ.

    Args:
        base: The directory ``target`` is written relative to.
        target: The path as the author wrote it.
        within: The directory the result must stay inside. Defaults to
            ``base``, which is right whenever the two coincide; pass it
            explicitly when the author's path is relative to a DOCUMENT but
            must stay inside the REPOSITORY.

    Returns:
        The normalised path, or ``None`` when it escapes ``base``. A contained
        path that does not EXIST is still returned: containment is about where
        the path lands, and folding the two answers together would report an
        escape as a missing file.
    """
    # The join base and the containment boundary are DIFFERENT questions, and
    # every caller wanting one value for both was luck rather than design. A
    # markdown link resolves relative to its own DOCUMENT but must stay inside
    # the REPOSITORY: `../sibling.md` from a nested page leaves the page's
    # directory and is perfectly contained.
    boundary = base if within is None else within
    candidate = authored_path(base, target)
    if not path_is_relative_to(candidate, Path(os.path.normpath(boundary))):
        return None
    # `base` itself may be reached through a symlink (a worktree, a container
    # mount), so its real path is the one to compare against -- measuring a
    # resolved candidate against an unresolved base would refuse every file in
    # such a checkout. `strict=False` keeps a not-yet-existing target
    # answerable: it resolves the parts that do exist.
    real = candidate.resolve(strict=False)
    if path_is_relative_to(real, boundary.resolve(strict=False)):
        return candidate
    # Hybrid plan storage (Plan 00649): a mounted plan folder is a link into the
    # meta worktree, which sits under the MAIN checkout and so outside this one
    # (and outside every linked worktree). It is the one second allowed root;
    # `tree` storage has none, so containment there is exactly as above.
    spec = meta_worktree_for_checkout(boundary)
    if spec is not None and path_is_relative_to(real, spec.worktree.resolve(strict=False)):
        return candidate
    return None


def authored_path_exists(base: Path, target: str) -> bool:
    """Whether ``target``, written relative to ``base``, names something on disk.

    **This normalises; it does NOT contain, and that has bitten twice.** The
    answer is about wherever the normalised path lands, including outside the
    repository — ``target`` may be absolute, and pathlib discards ``base`` for
    an absolute right operand, so no ``..`` is even needed to leave.

    For a value an AUTHOR wrote, a bare existence answer is therefore an
    ORACLE: a caller that reports its result tells the reader whether a named
    host path is there. Both members of Plan 00412's authored-path category
    had this shape — a markdown link target and a PLAN.md span — and BOTH
    passed the ``authored-path-stat`` Detector green, because reaching a
    sanctioned helper is the whole of what a chokepoint rule can check.

    Use this only where the value is daemon-chosen or already bounded. Where it
    is authored, use :func:`contained_authored_path` (whose ``within`` argument
    lets the containment boundary differ from the join base) and treat an
    escape as "not found" rather than probing it.

    Args:
        base: The directory ``target`` is written relative to — the containing
            document's folder, or the repository root.
        target: The path as the author wrote it. May contain ``..``, may be
            absolute (in which case ``base`` is ignored, as pathlib does).

    Returns:
        True when the normalised path names an existing file or directory.
        A genuine dead link stays False: ``..`` is resolved, not discarded.
    """
    return Path(os.path.normpath(base / target)).exists()
