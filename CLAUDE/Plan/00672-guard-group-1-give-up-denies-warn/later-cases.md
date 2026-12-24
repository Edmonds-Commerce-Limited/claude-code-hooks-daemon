# Cases to judge before this group is done

Client cases that arrived after the red rows were written. Each needs a row in a test, and a protected file written out
in the same command must still refuse.

## Recursive reads and moved folders (#1075, #737)

- `mv <dir> <newdir> && git check-ignore <path>`, and the same with `git log -1`: refused with root `/`. Wanted:
  allowed, with the root worked out.
- A read of a protected file at its new place after the move: must refuse.
- `for s in a b; do mv scratch/$s kept/$s; done`: refused with the same root. The cause is not known.
- A glob `mv` followed by `find`.
- `for f in README.md CHANGELOG.md; do git grep -n '' HEAD -- $f; done`, the same with `"$f"`, and
  `q=qml/A.qml:10; f=${q%:*}; git grep -n '' HEAD -- $f`: refused. Every value is written in the command.
- A loop over a glob whose `echo` holds four substitutions, one of them `git rev-parse --git-common-dir`: refused.
- `grep` in one substitution and `--date=short` in a later one, inside one quoted `echo`: refused as a recursive read.
- `git grep -qF -- "$l" <remote>/<branch> -- "$f"` inside a `while read` loop in a `bash -c` body.
- `v='grep ...'; bash -c "$v"` and `eval "$v"` only warn. State this in the release note.

## Quarantine guard (#1033)

- `G=<literal> && cd $G/<dir> && ...; grep ... $G/<file>`, with its `;` and `export` variants.

## Remote branch delete (#757)

- `gh api -X PATCH repos/acme/widget/issues/comments/123 -f body="$(cat <file>)"`: refused. The endpoint is a comment, so
  a substitution in a field value must not decide.

## Scratch entry guard

- `echo x > untracked/scratch/ttl-60m/{<valid>-a,<valid>-b}/f`: refused as "no valid stamp", because the braces are read
  as part of the name. Wanted: advice.
- `touch untracked/scratch/f` and `mkdir $D` are not seen as writes.
