# Callout: A scratch entry made with mktemp is judged

**Plan**: 00672
**Audience**: every project that uses the scratch folder

**`mktemp` in the scratch folder is judged like `mkdir`** (issue #1143). `mktemp -d -p untracked/scratch` made an entry with a random name and no time limit, and the guard was silent: it looked at the folder, not at the entry made in it. It is refused now under R-SCRATCH-UNOWNED-ENTRY, for a file as well as a directory, with `-p`, `--tmpdir=` or a template, and also inside `"$(…)"`. The same goes for any other command in a substitution that makes a directory there.

A template with a current stamp in a time-limit folder is allowed, as in `mktemp -d untracked/scratch/ttl-60m/<unix time>-name.XXXX`, and so is `mktemp` inside an entry that exists. A brace list whose entries are all valid is allowed too.
