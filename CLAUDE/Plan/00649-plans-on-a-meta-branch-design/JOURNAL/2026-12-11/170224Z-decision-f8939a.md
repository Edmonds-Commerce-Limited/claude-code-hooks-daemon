## 17:02 · decision · — — review r2: upgrade from HEAD, index-check before numbering

The seed upgrade now reads what to change from `HEAD`, not the work tree, after review r2 showed an interrupted upgrade would otherwise report `current` for ever. A work-tree file is accepted when it equals either `HEAD`'s text (clean) or the wanted text (an earlier upgrade wrote it), so a rerun finishes the commit and any other content is still refused as an uncommitted edit. A failed upgrade commit is reported as `manual` rather than raised, so a broken seed never stops `mount` from syncing links and installing hooks.

`mkplan.bash` asks `plans index-check` right after its first mount, so an index the row cannot go into stops it before a number is taken or a folder is made. A separate verb was chosen over a dry-run flag on `index-add` because the question needs no folder name.
