#!/usr/bin/env python3
"""Build each released tag's config surface from that tag's own models (Plan 00645 Task 1.3).

A config is judged against the release its ``daemon.expected_version`` pins, so
every release a client may pin needs its surface shipped in
``config_surfaces/``. Releases from before Task 1.2 never wrote one; this
writes them. For each tag it extracts the tag's ``src/`` with ``git archive``
into a throwaway directory, copies THIS tree's ``config/surface.py`` over the
tag's, and runs this script with ``--emit`` against that tree, so the
models, the handler registry and the validator are the tag's own.

A tag gets no file when its tree cannot be imported, or when its models carry a
coercing validator this walker has not reviewed (the surface could then be
stricter than the release). Each is reported and the run exits 1.

Usage:
    scripts/release/backfill_config_surfaces.py [--floor vX.Y.Z] [--tags vA.B.C ...] [--dir PATH]
    scripts/release/backfill_config_surfaces.py --emit   # internal: run inside a tag's tree

Exit codes:
    0 - every tag written
    1 - at least one tag got no file
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.config.surface import SURFACES_DIR, surface_file_name

#: The first release whose models have ``daemon.expected_version``: an older
#: release has no pin to judge a config against.
DEFAULT_FLOOR: Final[str] = "v3.68.0"

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[2]
_SURFACE_MODULE: Final[Path] = Path("src/claude_code_hooks_daemon/config/surface.py")
_RELEASE_TAG: Final[re.Pattern[str]] = re.compile(r"v(\d+)\.(\d+)\.(\d+)")
_EXIT_UNREVIEWED: Final[int] = 3


def _version_key(tag: str) -> tuple[int, int, int]:
    match = _RELEASE_TAG.fullmatch(tag)
    if match is None:
        raise ValueError(f"not a release tag: {tag!r}")
    major, minor, patch = (int(part) for part in match.groups())
    return (major, minor, patch)


def release_tags(tags: list[str], *, floor: str) -> list[str]:
    """The release tags (``vX.Y.Z``) at or above ``floor``, in version order."""
    lowest = _version_key(floor)
    releases = [tag for tag in tags if _RELEASE_TAG.fullmatch(tag)]
    return sorted((t for t in releases if _version_key(t) >= lowest), key=_version_key)


def emit() -> int:
    """Print the surface of the tree on ``PYTHONPATH`` (the tag's models, this walker)."""
    from claude_code_hooks_daemon.config import models
    from claude_code_hooks_daemon.config.surface import (
        HANDLER_TAG_FILTER_KEYS,
        REVIEWED_COERCIONS,
        build_surface,
        coercing_validators,
        release_handler_names,
        release_retired_handler_names,
        render_surface,
    )

    unreviewed = coercing_validators(models.Config) - set(REVIEWED_COERCIONS)
    if unreviewed:
        print(f"unreviewed coercing validators: {sorted(unreviewed)}", file=sys.stderr)
        return _EXIT_UNREVIEWED
    models_source = Path(models.__file__).read_text(encoding="utf-8")
    tag_filter_keys = HANDLER_TAG_FILTER_KEYS if "enable_tags" in models_source else ()
    surface = build_surface(
        models.Config,
        handler_tag_filter_keys=tag_filter_keys,
        handler_names=release_handler_names(),
        retired_handler_names=release_retired_handler_names(),
    )
    sys.stdout.write(render_surface(surface))
    return 0


def _surface_of_tag(tag: str, workdir: Path) -> subprocess.CompletedProcess[str]:
    archive = workdir / "src.tar"
    subprocess.run(
        ["git", "archive", "--output", str(archive), tag, "--", "src"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
    )
    with tarfile.open(archive) as bundle:
        bundle.extractall(workdir, filter="data")
    shutil.copyfile(REPO_ROOT / _SURFACE_MODULE, workdir / _SURFACE_MODULE)
    env = {**os.environ, "PYTHONPATH": str(workdir / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--emit"],
        cwd=workdir,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _all_tags() -> list[str]:
    listed = subprocess.run(
        ["git", "tag", "--list", "v*"], cwd=REPO_ROOT, check=True, capture_output=True, text=True
    )
    return listed.stdout.split()


def main(argv: list[str]) -> int:
    """Write one surface file per release tag; 1 when any tag got none."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--emit", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--floor", default=DEFAULT_FLOOR, help="oldest release to build")
    parser.add_argument("--tags", nargs="+", help="build exactly these tags")
    parser.add_argument("--dir", type=Path, default=SURFACES_DIR, help="surfaces directory")
    args = parser.parse_args(argv)
    if args.emit:
        return emit()
    tags: list[str] = args.tags or release_tags(_all_tags(), floor=args.floor)
    target: Path = args.dir
    failed: list[str] = []
    for tag in tags:
        with tempfile.TemporaryDirectory(prefix="surface-backfill-") as scratch:
            try:
                result = _surface_of_tag(tag, Path(scratch))
            except subprocess.CalledProcessError as exc:
                print(f"{tag}: no file, git archive failed: {exc.stderr!r}", file=sys.stderr)
                failed.append(tag)
                continue
        if result.returncode != 0:
            print(f"{tag}: no file, {result.stderr.strip()[-400:]}", file=sys.stderr)
            failed.append(tag)
            continue
        target.mkdir(parents=True, exist_ok=True)
        (target / surface_file_name(tag)).write_text(result.stdout, encoding="utf-8")
        print(target / surface_file_name(tag))
    if failed:
        print(f"no surface for: {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
