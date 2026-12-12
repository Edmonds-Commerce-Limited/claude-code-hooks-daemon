# #629 guard fixes, slice B: I5, protection reading, I7 (Plan 00655)

Branch: agent-ac87f7563b669d3d7-faf8ef18 (draft PR #634).

## I5: GitHub merge and ref routes

- `gh pr merge -s` / `-r`, and bool clusters of `[dmrs]` (`-ds`, `-rd`), deny under
  R-GH-PR-MERGE-SQUASH / R-GH-PR-MERGE-REBASE. Short flags match case-sensitively, as gh does;
  `-t 'subject -s'` stays allowed.
- `utils/forge_settings.py`: `_written_api_calls` reads each `gh api` call inside its own
  command segment and decides its method (explicit `-X`/`--method`; else POST when a field or
  `--input` is given; else GET). Built on it:
  - `api_merge_method`: `pulls/<n>/merge` with `merge_method` squash|rebase, or GraphQL
    `mergeMethod: SQUASH|REBASE`. Maps to the gh pr merge rules.
  - `api_ref_writes`: branches named by a non-GET call to `git/refs/heads/<branch>`. The handler
    denies under the new R-GH-API-DEFAULT-REF-WRITE when one is the cwd repository's default branch
    (state check, so it needs a cwd).
  - `enabling_command` now scans per call, so `-X GET` elsewhere no longer disables it, and
    `_SETTING_ON` takes the GraphQL names.
- claude_md: the API routes are listed; `--input <file>` is in "Not covered".

## Suggestion: non-admin protection reading

`_query_protection`: only a "Branch not protected" answer means unprotected. Any other failure
(403, bare 404) gives a "cannot read the branch protection" finding and no force-push claim; the
repository settings are still reported.

## I7: manifest and callout

- `CLAUDE/UPGRADES/UNRELEASED/config-changes/v3.80.0.yaml`: added `allow_direct_commits` (dormant)
  and `handlers.session_start.forge_settings_advisor` (recommended), changed entry for the widened
  handler and the removed hatch.
- `config_surfaces/current.json` regenerated (it lacked forge_settings_advisor, which the
  manifest-surfaces test requires).
- Release callout renamed to `002-merge-commit-landings-enforced.md`, `**Plan**: 00655`.

## Open

- The ref-write check compares against the cwd repository's default branch, not the `repos/o/r`
  named in the endpoint.
