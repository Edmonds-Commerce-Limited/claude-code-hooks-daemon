"""End-to-end: the cached index as link_reach consumes it (review only)."""

from __future__ import annotations

import os
import shutil
import time

from claude_code_hooks_daemon.utils import link_index
from claude_code_hooks_daemon.utils.link_reach import _Links

BASE = os.path.dirname(os.path.abspath(__file__))
root = os.path.join(BASE, "t-e2e")
if os.path.lexists(root):
    shutil.rmtree(root)
tree = os.path.join(root, "tree")
sub = os.path.join(tree, "sub")
os.makedirs(sub)
os.makedirs(os.path.join(root, "outside"))
target = os.path.join(root, "outside", "fake_protected.txt")
with open(target, "w", encoding="utf-8") as handle:
    handle.write("x")

link_index.link_scan_for(tree)
link_index.wait_for_link_index(timeout=20)
first = link_index.link_scan_for(tree)
print("built, complete:", first is not None and first.complete)

held = os.open(sub, os.O_RDONLY | os.O_DIRECTORY)  # stands in for a shell whose cwd is sub
os.rmdir(sub)
os.mkdir(sub)
os.symlink(target, os.path.join(sub, "x"))
for attempt in range(2):
    links = _Links(tree, time.monotonic() + 5).beneath(tree)
    print(f"reference held, verification {attempt}: links seen by link_reach = {links}")
os.close(held)

for attempt in range(3):
    links = _Links(tree, time.monotonic() + 5).beneath(tree)
    print(f"verification {attempt}: links seen by link_reach = {links}")
    link_index.wait_for_link_index(timeout=20)
