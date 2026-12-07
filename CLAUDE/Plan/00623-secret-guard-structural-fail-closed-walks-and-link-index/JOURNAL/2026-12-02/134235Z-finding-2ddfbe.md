## 13:42 · finding · —

PR 314 review fixes (D-RULE and D-PATH reviews).

D-RULE: passing the protected-file index to the script route whenever a glob character appeared made the index-only grep/rg filter exemption reachable from a written script, so `ls *.md` + `grep -r --include=<protected> foo src/` and `rg -g '<protected>'` went from deny on main to allow. Fixed: the script route scans first without the index (main's behaviour) and runs the indexed scan only when that finds nothing, so the index only adds findings. Tests cover --include, -g, --glob (quoted and bare) and -name; they fail on the PR's first commit and pass now.

D-PATH: a glob whose matches lie outside the project, reached through no link, was judged by spelling. Every reported form (absolute `**`, `i**`, globstar; `/proj/k*/../../outside/*`; `../outside/*`, `../o*/*`; `cd keys && cat ../../outside/*`, `k*/../../outside/*`; `cd /out && cat s*/*`) was allowed on main too (checked by running the new tests against main's source). Same mechanism, so fixed: `_outside_glob_mention` expands any glob that can leave the project (absolute, holding `..`, or read from a cwd outside it) from each cwd, judges every match whose real path is outside the project, and fails closed on `**`, caps and unlistable directories.

Recorded, not changed: inside the project `*/*`, `**/*` and `<project>/*/*` stay allowed by the index's names-no-place exemption (protected_file_index.py glob_matches docstring); outside, `/x/*/*` is denied when a match is protected. Gap left: a computed `cd` (variable, substitution) to a directory outside the project is not tracked by effective_cwds, so a relative glob read there is still judged as if read from the project.
