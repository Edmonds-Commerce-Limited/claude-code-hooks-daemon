# Callout: a gh delete route refuses when the repository or host it acts on cannot be shown to be the judged remote

**Plan**: 00665
**Audience**: operators

A typed `gh` command that deletes a remote branch is always refused (callout 164); it is read against one configured remote only to name the branch in that refusal. It is refused as unjudgeable, naming no branch, when the repository or host `gh` would act on cannot be shown to be that remote: a pull request URL selector whose host, owner and name differ from the remote's, an `--hostname` or API URL host that differs, a `--hostname` on a `gh pr` route, or an assignment or export of `GH_REPO` or `GH_HOST` anywhere in the same command. A remote's repository is read from the URLs git resolves for it, with `url.<base>.insteadOf` and `pushInsteadOf` rewrites applied, and a remote whose rewritten fetch or push URL names a different host, owner or repository than its configured URL is refused as ambiguous. The refusal then prints `hooks-daemon delete-branch --remote-only <name>` with the branch name left for you to fill in.
