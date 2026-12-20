"""GitHub #927: a tar extraction or listing reads only its archive.

``-C``/``--directory`` and the member names of ``tar -x`` (and ``tar -t``) say where tar
writes or what it lists from the archive; neither is read from the filesystem. Creating,
appending, updating and comparing (``-d``) do read the paths they are given, and so does
a tar whose mode the hook cannot prove.
"""

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils import recursive_search as rs
from claude_code_hooks_daemon.utils.protected_file_index import build_index
from claude_code_hooks_daemon.utils.resolution_failure import UncertainReadRootError

PROTECTED_GLOB = "*.p927vault"
PATTERNS = (PROTECTED_GLOB,)
PROTECTED_NAME = "key.p927vault"


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    """``dest`` holds a protected file; ``rel.tgz`` is the archive."""
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True, capture_output=True)
    (tmp_path / "dest").mkdir()
    (tmp_path / "dest" / PROTECTED_NAME).write_text("x\n")
    (tmp_path / "rel.tgz").write_bytes(b"\0")
    (tmp_path / "list.txt").write_text("pkg/bin\n")
    return tmp_path


def _reach(command: str, tree: Path) -> str | None:
    reads = rs.search_reads(command, str(tree))
    index = build_index(tree, PATTERNS)
    assert index is not None
    found = rs.protected_reached(reads, index)
    return None if found is None else found[0]


def _roots(command: str, tree: Path) -> list[str]:
    return [read.root for read in rs.search_reads(command, str(tree))]


@pytest.mark.parametrize(
    "command",
    [
        "tar -xzf rel.tgz -C dest",
        "tar -xf rel.tgz --directory=dest",
        "tar --extract -f rel.tgz --directory=dest",
        "tar --get --file=rel.tgz -C dest",
        "tar -xzf rel.tgz -C dest pkg/bin",
        "tar xzf rel.tgz -C dest",
        "tar -x -z -f rel.tgz -C dest",
        "tar -C dest -xzf rel.tgz",
        "tar -tzf rel.tgz -C dest",
        "tar --list -f rel.tgz dest",
        "gtar -xf rel.tgz -Cdest",
        "bsdtar -xf rel.tgz -C dest",
    ],
)
def test_an_extraction_or_listing_reads_no_destination(tree: Path, command: str) -> None:
    assert _reach(command, tree) is None


def test_an_extraction_reads_its_archive(tree: Path) -> None:
    assert str(tree / "rel.tgz") in _roots("tar -xzf rel.tgz -C dest pkg/bin", tree)
    assert str(tree / "dest") not in _roots("tar -xzf rel.tgz -C dest pkg/bin", tree)
    assert str(tree / "dest" / "pkg" / "bin") not in _roots(
        "tar -xzf rel.tgz -C dest pkg/bin", tree
    )


def test_an_extractions_member_list_file_is_read(tree: Path) -> None:
    assert str(tree / "list.txt") in _roots("tar -xf rel.tgz -C dest -T list.txt", tree)
    assert str(tree / "list.txt") in _roots("tar -xf rel.tgz -C dest --files-from=list.txt", tree)


@pytest.mark.parametrize(
    "command",
    [
        "tar -czf out.tgz -C dest .",
        "tar czf out.tgz dest",
        "tar --create -f out.tgz dest",
        "tar -rf out.tar dest",
        "tar -uf out.tar dest",
        "tar -df rel.tgz -C dest",
        "tar --diff -f rel.tgz -C dest",
        "tar -xcf rel.tgz -C dest",
        "tar -f rel.tgz -C dest",
    ],
    ids=[
        "create-C",
        "create-bundle",
        "create-long",
        "append",
        "update",
        "diff",
        "diff-long",
        "two-modes",
        "no-mode",
    ],
)
def test_a_mode_that_reads_paths_or_is_unproven_still_reads_them(tree: Path, command: str) -> None:
    assert _reach(command, tree) == PROTECTED_GLOB


#: Options that make tar run a program: an extraction carrying one is not archive-only.
PROGRAM_OPTIONS = [
    "--to-command=cat",
    "--to-command cat",
    "-I zstd",
    "-Izstd",
    "--use-compress-program=zstd",
    "--use-compress-program zstd",
    "--checkpoint-action=exec=true",
    "--info-script=next.sh",
    "-F next.sh",
    "--new-volume-script=next.sh",
    "--rsh-command=/usr/bin/ssh",
    "--to-com=cat",
    "--checkpoint-action=echo",
]


@pytest.mark.parametrize("option", PROGRAM_OPTIONS)
def test_an_extraction_that_runs_a_program_is_not_archive_only(tree: Path, option: str) -> None:
    assert _reach(f"tar -xf rel.tgz -C dest {option}", tree) == PROTECTED_GLOB


@pytest.mark.parametrize(
    "option",
    [
        "--to-command='grep -r x dest'",
        "--to-command 'grep -r x dest'",
        "-I 'grep -r x dest'",
        "--use-compress-program='grep -r x dest'",
        "--checkpoint-action=exec='grep -r x dest'",
        "--info-script='grep -r x dest'",
        "-F 'grep -r x dest'",
        "--new-volume-script='grep -r x dest'",
        "--rsh-command='grep -r x dest'",
    ],
)
def test_a_program_options_value_is_judged_as_a_command(tree: Path, option: str) -> None:
    assert _reach(f"tar -xf rel.tgz {option}", tree) == PROTECTED_GLOB


@pytest.mark.parametrize(
    "command", ["tar $MODE -f rel.tgz -C dest", "tar -x $FLAGS -f rel.tgz -C dest"]
)
def test_a_mode_only_the_shell_knows_is_never_cleared(tree: Path, command: str) -> None:
    """An option word expanded at run time may be any mode, so the destination counts."""
    try:
        found = _reach(command, tree)
    except UncertainReadRootError:
        return
    assert found == PROTECTED_GLOB
