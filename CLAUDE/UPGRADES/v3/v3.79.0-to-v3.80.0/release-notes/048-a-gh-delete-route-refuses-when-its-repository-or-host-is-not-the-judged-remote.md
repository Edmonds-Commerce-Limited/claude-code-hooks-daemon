# Callout: a gh delete route refuses when the repository or host it acts on cannot be shown to be the judged remote

**Plan**: 00665
**Audience**: operators

A `gh` command that deletes a remote branch is judged against one configured remote. It now refuses when the repository or host `gh` would act on cannot be shown to be that remote: a pull request URL selector whose host, owner and name differ from the remote's, an `--hostname` or API URL host that differs, a `--hostname` on a `gh pr` route, or an assignment or export of `GH_REPO` or `GH_HOST` anywhere in the same command. A remote's repository is read from the URLs git resolves for it, with `url.<base>.insteadOf` and `pushInsteadOf` rewrites applied, and a remote whose rewritten fetch or push URL names a different host, owner or repository than its configured URL is refused as ambiguous. Each refusal names the cause and prints the canonical form of the judged remote, with its host written out (`-R <host>/<owner>/<name>`, or `--hostname <host>` for `gh api`).
