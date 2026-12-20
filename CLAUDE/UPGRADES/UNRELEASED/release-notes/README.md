# Release Notes — Pending Callouts

This directory holds **one short release-notes callout per plan**, written by
the plan that made the change, at the moment the plan closes. The release
folds every callout into `RELEASES/vX.Y.Z.md` and empties this directory.

It exists because the commit log cannot supply the sentence an operator
needs ("the upgrade resolves the host-a scenario, so the workaround can go"),
and because a plan must never wait for a release to say it — a plan is done
when its work is merged into main (`CLAUDE/core/PlanWorkflow.core.md`,
"Definition of done"). Writing the callout here IS the plan's last step.

## What belongs here

A callout for any merged change a **reader of the release notes** should
hear about in the author's own words: a new command or gate, a security fix
and what it closed, a behaviour an operator will notice, a workaround that
can be retired. Not every plan needs one — pure CI, test-only and internal
refactors usually do not, and the plan's last Success Criterion then says
"no release-bound consequences".

## What does NOT belong here

- Anything a user must **act on** after upgrading — that is a
  `../post-upgrade-tasks/` task, which has a schema for detection and action.
- Config-key or truth changes — `../config-changes/`, `../truth-changes/`.
- Changelog entries. `CHANGELOG.md` is generated from commits at release time.

## File naming

```
kebab-case-slug.md
```

The slug alone, starting with a letter, says what the callout is about
without opening the file. There is no number: pull requests open at the same
time each took the next free number from the same `main` and collided on it
(GitHub #929), and the release groups callouts by audience, so an arrival
order bought nothing. Two open pull requests that pick the same slug meet as
an ordinary add/add conflict, which is a reason to make the slug specific.
A name that already carries a three-digit prefix from before this rule stays
valid until the release folds it in. Never name a callout `readme.md`, in any
case: only the exact `README.md` is set apart, so a lowercase one would be
folded in as a callout.

## File structure (mandatory schema)

```markdown
# Callout: [short human title]

**Plan**: NNNNN | none (GitHub #N[, #M])
**Audience**: operators | handler authors | client projects | everyone

One to three sentences, in the voice of the release notes: what changed,
what it means for the reader, and what (if anything) they can now stop doing.
```

A fix that answers a GitHub issue has no plan, yet
[IssueSdlc.md](../../../development/IssueSdlc.md) Step 6 still asks for a
callout when the change is user-visible. Its plan line names the issue or
issues instead: `**Plan**: none (GitHub #N[, #M])`, for example
`**Plan**: none (GitHub #799)`. A bare `none` names nothing and is rejected,
and a callout carries exactly one plan line.

A change that answers an externally-reported GitHub issue credits it in the
callout as `(reported as issue #N)`, so every such issue in a release is
credited the same way.

## How the release handles this directory

At release time the release agent reads every callout, folds each into the
release notes under the audience-matching heading, moves the files with
`git mv` into the versioned upgrade directory beside `post-upgrade-tasks/`
so provenance survives, and leaves only this README behind. A callout still
here after the notes are written aborts the release (Plan 00360).
