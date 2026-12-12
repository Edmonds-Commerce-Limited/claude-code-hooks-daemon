"""Second security review driver for the link watch (Plan 00652 Task 2.8).

Run: unshare -Urm <python> -P drive.py <case>...   (mount cases need the user namespace)
Every protected target here is a FAKE path under BASE/outside.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from claude_code_hooks_daemon.utils import link_index, link_watch

BASE = Path(__file__).resolve().parent / "t"
FAKE = str(BASE / "outside" / "fake-protected.txt")


def fresh(name: str) -> Path:
    d = BASE / name
    if d.exists():
        subprocess.run(["umount", "-R", str(d)], check=False, capture_output=True)
        shutil.rmtree(d)
    (BASE / "outside").mkdir(parents=True, exist_ok=True)
    Path(FAKE).write_text("fake\n")
    d.mkdir(parents=True)
    return d


def full_scan(root: str) -> list[str]:
    out: list[str] = []
    queue = [root]
    while queue:
        p = queue.pop()
        with os.scandir(p) as it:
            for e in it:
                if e.is_symlink():
                    out.append(e.path)
                elif e.is_dir(follow_symlinks=False):
                    queue.append(e.path)
    return sorted(out)


def rel(xs: list[str], root: Path) -> list[str]:
    return [os.path.relpath(x, root) for x in xs]


def report(case: str, idx: link_index.LinkIndex, root: Path, step: str) -> bool:
    r = idx.verify()
    links = sorted(r.value.links)
    truth = full_scan(str(root))
    verdict = "LEAK" if r.complete and set(truth) - set(links) else "ok"
    print(f"{case} {step}: {verdict} watched={rel(links, root)} complete={r.complete} "
          f"watching={idx.watching} reason={r.reason} full_scan={rel(truth, root)}")
    return verdict == "ok"


def sh(*args: str) -> None:
    subprocess.run(list(args), check=True)


# ── the five fixes ───────────────────────────────────────────────────────────

def case_l1() -> None:
    t = fresh("l1")
    (t / "sub").mkdir()
    idx = link_index.build_link_index(str(t))
    report("L1", idx, t, "built")
    fd = os.open(t / "sub", os.O_RDONLY | os.O_DIRECTORY)
    os.rmdir(t / "sub")
    (t / "sub").mkdir()
    os.symlink(FAKE, t / "sub" / "x")
    report("L1", idx, t, "replaced-held")
    os.close(fd)
    report("L1", idx, t, "fd-closed")
    os.symlink(FAKE, t / "sub" / "y")
    report("L1", idx, t, "later-link")
    child = subprocess.Popen(["sleep", "30"], cwd=t / "sub")
    time.sleep(0.1)
    shutil.rmtree(t / "sub")
    (t / "sub").mkdir()
    report("L1", idx, t, "cwd-held-replaced")
    os.symlink(FAKE, t / "sub" / "z")
    report("L1", idx, t, "cwd-held-link")
    child.kill()
    child.wait()
    report("L1", idx, t, "cwd-released")
    os.symlink(FAKE, t / "sub" / "w")
    report("L1", idx, t, "cwd-released-link")


def case_r1() -> None:
    t = fresh("r1")
    (t / "sub").mkdir()
    idx = link_index.build_link_index(str(t))
    report("R1", idx, t, f"built watching={idx.watching}")
    sh("mount", "-t", "tmpfs", "none", str(t / "sub"))
    os.symlink(FAKE, t / "sub" / "x")
    report("R1", idx, t, "tmpfs-over-sub")
    sh("umount", str(t / "sub"))
    t2 = fresh("r1b")
    (t2 / "sub").mkdir()
    (t2 / "other").mkdir()
    os.symlink(FAKE, t2 / "other" / "x")
    idx2 = link_index.build_link_index(str(t2))
    report("R1", idx2, t2, f"bind-built watching={idx2.watching}")
    sh("mount", "--bind", str(t2 / "other"), str(t2 / "sub"))
    report("R1", idx2, t2, "bind-over-sub")


def case_poll() -> None:
    t = fresh("poll")
    fd = link_watch._open_mount_table()
    print("POLL fresh fd:", link_watch._mount_table_changed(fd))
    sh("mount", "-t", "tmpfs", "none", str(t))
    print("POLL after mount:", link_watch._mount_table_changed(fd))
    print("POLL again (consumed?):", link_watch._mount_table_changed(fd))
    fd2 = link_watch._open_mount_table()
    print("POLL fd opened after the mount:", link_watch._mount_table_changed(fd2))
    sh("umount", str(t))
    print("POLL fd2 after umount:", link_watch._mount_table_changed(fd2))
    os.close(fd)
    os.close(fd2)


def overlay(base: Path) -> tuple[Path, Path]:
    for n in ("lower", "upper", "work", "merged"):
        (base / n).mkdir()
    (base / "upper" / "tree" / "sub").mkdir(parents=True)
    sh("mount", "-t", "overlay", "overlay",
       "-o", f"lowerdir={base/'lower'},upperdir={base/'upper'},workdir={base/'work'}",
       str(base / "merged"))
    return base / "merged", base / "upper"


def case_r2() -> None:
    b = fresh("r2")
    merged, _upper = overlay(b)
    root = merged / "tree"
    print("R2 watchable(direct overlay root):", link_watch.watchable_filesystem(str(root)))
    idx = link_index.build_link_index(str(root))
    print("R2 build watching:", idx.watching)


def case_n1() -> None:
    t = fresh("n1")
    idx = link_index.build_link_index(str(t))
    report("N1", idx, t, "built")
    old = link_index.VERIFY_RELIST_CAP
    link_index.VERIFY_RELIST_CAP = 5
    try:
        for i in range(20):
            (t / f"d{i}").mkdir()
        os.symlink(FAKE, t / "d19" / "x")
        report("N1", idx, t, "20-new-dirs-cap5")
    finally:
        link_index.VERIFY_RELIST_CAP = old


def case_n2() -> None:
    t = fresh("n2")
    (t / "sub").mkdir()
    idx = link_index.build_link_index(str(t))
    os.chmod(t / "sub", 0)
    report("N2", idx, t, "chmod000 (root: still listable)")
    os.chmod(t / "sub", 0o755)


# ── new leak hunts ───────────────────────────────────────────────────────────

def case_ancestor() -> None:
    """Root reached through a link to an overlay: the filesystem check reads the text."""
    b = fresh("anc")
    merged, upper = overlay(b)
    via = b / "via"
    os.symlink(merged, via)
    root = via / "tree"
    print("ANC watchable(text path through link):", link_watch.watchable_filesystem(str(root)))
    print("ANC watchable(real path):", link_watch.watchable_filesystem(os.path.realpath(root)))
    idx = link_index.build_link_index(str(root))
    report("ANC", idx, root, f"built watching={idx.watching}")
    os.symlink(FAKE, upper / "tree" / "sub" / "x")
    report("ANC", idx, root, "layer-write")
    report("ANC", idx, root, "again")
    print("ANC visible through root:", os.path.lexists(root / "sub" / "x"))


def case_toctou() -> None:
    """A mount between the filesystem check and the mount-table descriptor's open."""
    b = fresh("toc")
    root = b / "tree"
    (root / "sub").mkdir(parents=True)
    ob = b / "ov"
    ob.mkdir()
    for n in ("lower", "upper", "work"):
        (ob / n).mkdir()
    real_open = link_watch.DirectoryWatch.open.__func__

    def racing_open(cls: type) -> object:
        sh("mount", "-t", "overlay", "overlay",
           "-o", f"lowerdir={ob/'lower'},upperdir={ob/'upper'},workdir={ob/'work'}",
           str(root / "sub"))
        return real_open(cls)

    link_watch.DirectoryWatch.open = classmethod(racing_open)
    try:
        idx = link_index.build_link_index(str(root))
    finally:
        link_watch.DirectoryWatch.open = classmethod(real_open)
    report("TOC", idx, root, f"built watching={idx.watching}")
    os.symlink(FAKE, ob / "upper" / "x")
    report("TOC", idx, root, "layer-write")
    report("TOC", idx, root, "again")


def case_reuse() -> None:
    """Child replaced between drain and the identity check, old inode number reused (simulated)."""
    t = fresh("reuse")
    (t / "sub").mkdir()
    idx = link_index.build_link_index(str(t))
    old_stat = os.lstat(t / "sub")
    real_list, real_lstat = link_index._list, link_index._lstat
    fired: list[int] = []

    def hooked_list(path: str, st: os.stat_result | None) -> object:
        if path == str(t) and not fired:
            fired.append(1)
            os.rmdir(t / "sub")
            (t / "sub").mkdir()
            os.symlink(FAKE, t / "sub" / "x")
        return real_list(path, st)

    def hooked_lstat(path: str) -> object:
        if path == str(t / "sub") and len(fired) == 1:
            return old_stat
        return real_lstat(path)

    (t / "newdir").mkdir()
    link_index._list, link_index._lstat = hooked_list, hooked_lstat
    try:
        report("REUSE", idx, t, "verify-during-race (TOCTOU class)")
    finally:
        link_index._list, link_index._lstat = real_list, real_lstat
        fired.append(2)
    report("REUSE", idx, t, "next-verify")
    report("REUSE", idx, t, "next-verify-2")


def case_between() -> None:
    t = fresh("between")
    (t / "a").mkdir()
    idx = link_index.build_link_index(str(t))
    real = link_index.LinkIndex._result_from_listings

    def hooked(self: link_index.LinkIndex, empty: object, deadline: float) -> object:
        os.symlink(FAKE, t / "a" / "x")
        return real(self, empty, deadline)

    link_index.LinkIndex._result_from_listings = hooked
    try:
        report("BETWEEN", idx, t, "link-after-drain (TOCTOU class)")
    finally:
        link_index.LinkIndex._result_from_listings = real
    report("BETWEEN", idx, t, "next-verify")


def case_relist() -> None:
    t = fresh("relist")
    idx = link_index.build_link_index(str(t))
    real = link_index._list
    fired: list[int] = []

    def hooked(path: str, st: os.stat_result | None) -> object:
        res = real(path, st)
        if path.endswith("/new/deep") and not fired:
            fired.append(1)
            os.symlink(FAKE, Path(path) / "x")
            os.mkdir(Path(path) / "deeper")
            os.symlink(FAKE, Path(path) / "deeper" / "y")
        return res

    (t / "new" / "deep").mkdir(parents=True)
    link_index._list = hooked
    try:
        report("RELIST", idx, t, "link-during-own-list (TOCTOU class)")
    finally:
        link_index._list = real
    report("RELIST", idx, t, "next-verify")


def case_movein() -> None:
    t = fresh("movein")
    src = BASE / "movein-outside"
    if src.exists():
        shutil.rmtree(src)
    (src / "inner").mkdir(parents=True)
    os.symlink(FAKE, src / "inner" / "x")
    idx = link_index.build_link_index(str(t))
    report("MOVEIN", idx, t, "built")
    os.rename(src, t / "came")
    report("MOVEIN", idx, t, "dir-moved-in")
    idx = link_index.build_link_index(str(t))
    if os.path.lexists(BASE / "lnk-out"):
        os.unlink(BASE / "lnk-out")
    os.symlink(FAKE, BASE / "lnk-out")
    os.rename(BASE / "lnk-out", t / "came" / "inner" / "came2")
    report("MOVEIN", idx, t, "link-moved-in")


def case_cycle() -> None:
    t = fresh("cycle")
    (t / "a").mkdir()
    (t / "b").mkdir()
    idx = link_index.build_link_index(str(t))
    os.rename(t / "a", t / "tmp")
    os.rename(t / "b", t / "a")
    os.rename(t / "tmp", t / "b")
    os.symlink(FAKE, t / "b" / "x")
    report("CYCLE", idx, t, "dir-swap")
    idx = link_index.build_link_index(str(t))
    os.symlink(FAKE, t / "l1")
    os.rename(t / "l1", t / "l2")
    os.rename(t / "l2", t / "a" / "l3")
    report("CYCLE", idx, t, "link-renames")


def case_wd() -> None:
    t = fresh("wd")
    w = link_watch.DirectoryWatch.open()
    assert w is not None
    wds = []
    for i in range(5):
        d = t / f"d{i}"
        d.mkdir()
        w.arm(str(d))
        wds.append(w._wds[str(d)])
        w.forget(str(d))
        d.rmdir()
    print("WD sequence after forget/rmdir:", wds, "distinct:", len(set(wds)) == 5)
    w.close()


def case_hard() -> None:
    t = fresh("hard")
    (t / "sub").mkdir()
    os.symlink(FAKE, t / "orig")
    idx = link_index.build_link_index(str(t))
    os.link(t / "orig", t / "sub" / "hl", follow_symlinks=False)
    report("HARD", idx, t, "hardlink-of-symlink")


def case_threads() -> None:
    t = fresh("threads")
    for i in range(30):
        (t / f"d{i}").mkdir()
    key = str(t)
    link_index.reset_link_indexes()
    link_index.link_scan_for(key)
    link_index.wait_for_link_index(10)
    stop = threading.Event()
    errors: list[str] = []
    leaks: list[str] = []
    answered = [0]

    def builder() -> None:
        while not stop.is_set():
            link_index._start_build(key)
            link_index.wait_for_link_index(5)

    th = threading.Thread(target=builder)
    th.start()
    try:
        for i in range(300):
            target = t / f"d{i % 30}" / f"x{i}"
            os.symlink(FAKE, target)
            for _ in range(2):
                try:
                    r = link_index.link_scan_for(key)
                except Exception as exc:
                    errors.append(repr(exc))
                    continue
                if r is not None and r.complete:
                    answered[0] += 1
                    if str(target) not in r.value.links:
                        leaks.append(str(target))
    finally:
        stop.set()
        th.join()
    print(f"THREADS answered={answered[0]} errors={len(errors)} {errors[:2]} "
          f"leaks={len(leaks)} {leaks[:3]}")
    link_index.reset_link_indexes()


def case_exc() -> None:
    """An unexpected exception mid-apply: does a later verify trust consumed events?"""
    t = fresh("exc")
    (t / "a").mkdir()
    idx = link_index.build_link_index(str(t))
    os.symlink(FAKE, t / "a" / "x")
    real = link_index._list

    def boom(path: str, st: os.stat_result | None) -> object:
        raise RuntimeError("injected")

    link_index._list = boom
    try:
        idx.verify()
    except RuntimeError as exc:
        print("EXC raised out of verify:", exc, "watching after:", idx.watching)
    finally:
        link_index._list = real
    report("EXC", idx, t, "after-injected-exception")


CASES = {n[5:]: f for n, f in list(globals().items()) if n.startswith("case_")}

if __name__ == "__main__":
    for name in sys.argv[1:] or list(CASES):
        print(f"== {name}")
        CASES[name]()
