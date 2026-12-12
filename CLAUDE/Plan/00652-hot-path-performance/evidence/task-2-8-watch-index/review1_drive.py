"""Adversarial driver for link_watch / link_index (review only)."""

from __future__ import annotations

import os
import shutil
import sys

from claude_code_hooks_daemon.utils.link_index import LinkIndex, build_link_index

BASE = os.path.dirname(os.path.abspath(__file__))


def fresh(name: str) -> tuple[str, str]:
    root = os.path.join(BASE, "t-" + name)
    if os.path.lexists(root):
        shutil.rmtree(root)
    os.makedirs(os.path.join(root, "tree", "sub"))
    os.makedirs(os.path.join(root, "outside"))
    target = os.path.join(root, "outside", "fake_protected.txt")
    with open(target, "w", encoding="utf-8") as handle:
        handle.write("x")
    return os.path.join(root, "tree"), target


def full_scan_links(tree: str) -> set[str]:
    reference = LinkIndex(tree, {}, overflowed=False)
    return set(reference.verify().value.links)


def links_of(index: LinkIndex) -> set[str]:
    return set(index.verify().value.links)


def report(name: str, index: LinkIndex, tree: str) -> None:
    watched = index.watching
    got = links_of(index)
    truth = full_scan_links(tree)
    verdict = "OK" if truth <= got else "LEAK"
    print(f"{name}: {verdict} watching_before={watched} watching_after={index.watching} "
          f"watched_answer={sorted(os.path.relpath(p, tree) for p in got)} "
          f"full_scan={sorted(os.path.relpath(p, tree) for p in truth)}")


def case_held_reference() -> None:
    tree, target = fresh("held")
    sub = os.path.join(tree, "sub")
    index = build_link_index(tree)
    assert index.watching, "watch did not arm"
    links_of(index)
    held = os.open(sub, os.O_RDONLY | os.O_DIRECTORY)
    os.rmdir(sub)
    os.mkdir(sub)
    links_of(index)  # drains: parent changed, child's DELETE_SELF delayed
    os.symlink(target, os.path.join(sub, "l"))
    report("A1 rmdir+mkdir with fd held, link after", index, tree)
    os.close(held)
    report("A2 same, after fd closed", index, tree)
    os.symlink(target, os.path.join(sub, "l2"))
    report("A3 same, second link later", index, tree)


def case_held_cwd() -> None:
    tree, target = fresh("cwd")
    sub = os.path.join(tree, "sub")
    index = build_link_index(tree)
    links_of(index)
    pid = os.fork()
    if pid == 0:
        os.chdir(sub)
        os.read(rfd, 1)
        os._exit(0)
    import time
    time.sleep(0.2)
    os.rmdir(sub)
    os.mkdir(sub)
    links_of(index)
    os.symlink(target, os.path.join(sub, "l"))
    report("B1 rmdir+mkdir while a process has cwd inside", index, tree)
    os.write(wfd, b"x")
    os.waitpid(pid, 0)
    report("B2 after that process exits", index, tree)


def case_control() -> None:
    tree, target = fresh("control")
    sub = os.path.join(tree, "sub")
    index = build_link_index(tree)
    links_of(index)
    os.rmdir(sub)
    os.mkdir(sub)
    links_of(index)
    os.symlink(target, os.path.join(sub, "l"))
    report("C control rmdir+mkdir, no reference held", index, tree)


def case_new_subdir() -> None:
    tree, target = fresh("newsub")
    index = build_link_index(tree)
    links_of(index)
    deep = os.path.join(tree, "a", "b", "c")
    os.makedirs(deep)
    os.symlink(target, os.path.join(deep, "l"))
    report("D new nested dirs with a link", index, tree)
    os.symlink(target, os.path.join(tree, "a", "b", "l2"))
    report("D2 link added later in new dir", index, tree)


def case_move_in_link() -> None:
    tree, target = fresh("movein")
    outside = os.path.dirname(target)
    index = build_link_index(tree)
    links_of(index)
    os.symlink(target, os.path.join(outside, "lnk"))
    os.rename(os.path.join(outside, "lnk"), os.path.join(tree, "sub", "lnk"))
    report("E link moved in from outside", index, tree)


def case_retarget() -> None:
    tree, target = fresh("retarget")
    index = build_link_index(tree)
    benign = os.path.join(os.path.dirname(target), "benign")
    os.mkdir(benign)
    link = os.path.join(tree, "sub", "l")
    os.symlink(benign, link)
    links_of(index)
    os.rmdir(benign)
    os.symlink(target, benign)  # first link now leads (via a chain) to the protected file
    result = index.verify().value
    print(f"F chained retarget: watching={index.watching} links={len(result.links)} "
          f"dir_links={len(result.directory_links)}")


def case_dir_replaced_by_rename_with_held() -> None:
    tree, target = fresh("renameheld")
    sub = os.path.join(tree, "sub")
    index = build_link_index(tree)
    links_of(index)
    held = os.open(sub, os.O_RDONLY | os.O_DIRECTORY)
    os.rmdir(sub)
    os.mkdir(sub)
    os.symlink(target, os.path.join(sub, "l"))  # link before the drain
    report("G rmdir+mkdir+link before one drain, fd held", index, tree)
    os.close(held)


if __name__ == "__main__":
    rfd, wfd = os.pipe()
    for case in (case_control, case_held_reference, case_held_cwd, case_new_subdir,
                 case_move_in_link, case_retarget, case_dir_replaced_by_rename_with_held):
        try:
            case()
        except Exception as exc:  # report and keep going
            print(f"{case.__name__}: EXCEPTION {type(exc).__name__}: {exc}")
    sys.stdout.flush()
