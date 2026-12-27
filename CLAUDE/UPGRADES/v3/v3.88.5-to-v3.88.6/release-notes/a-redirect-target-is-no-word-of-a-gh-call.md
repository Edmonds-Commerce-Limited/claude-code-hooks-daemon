# Callout: a file named with a variable does not make a `gh api` read a remote delete

**Plan**: 00672

**Audience**: everyone who saves the answer of `gh api` in a file, as in
`gh api repos/O/R/actions/jobs/1/logs > "$d/job.txt" && tail -n 40 "$d/job.txt"`

`destructive_git` took the name behind `>` for a word of the call when it held a variable in
quotes, and refused the read as a possible delete of a remote branch (GitHub #851). A plain GET
stays one, whatever file its output goes to, and also with `--allow-escape-sequences`. A
variable in the method, or a word behind the file name, is judged as before.
