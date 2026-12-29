# Keeping the hooks daemon up to date

For whoever looks after one or more repositories that use the daemon: when to
move to a new release, who does it, what to report and how to go back.

This page holds the routine only. What each command does, step by step, is in
the upgrade guide, [CLAUDE/LLM-UPDATE.md](../../CLAUDE/LLM-UPDATE.md), and in
the skill's `upgrade.md` and `provision.md`.

## The rule

Run the latest published release everywhere. Whether to move is not a question
for each repository; only the quiet minute is chosen.

A new cost, a guard that judges more closely or an open issue is told with the
release and holds nobody back. The one exception is a release the maintainers
have withdrawn in writing: nobody moves to that one.

## When a release is out

A release is published only when its CI is green and a second reviewer has read
it. Its number, what changed and what to look at are in the release notes on
GitHub.

## The upgrade, once per repository

One named person or agent does it for the repository, and ends the work running
there first.

1. Start from a clean working tree.

2. Run the daemon's own command:

   ```claude-code
   /hooks-daemon upgrade
   ```

3. If it stops with a reading list, nothing has been deployed yet. Read what it
   lists, do what it says, then run it again with the
   `--skip-reading-confirmation=<digest>` it printed.

4. Check that the daemon is running, and do the follow-up tasks it lists:

   ```bash
   .claude/hooks-daemon/bin/hooks-daemon status
   ```

5. Review the configuration. This closes every upgrade, patch releases too:

   ```claude-code
   /hooks-daemon optimise
   ```

   It scores the handlers and proposes; nothing is changed until someone
   confirms.

6. Land the changed files as one commit, by the repository's normal way. The
   commit carries the new `daemon.expected_version`.

Every other checkout of the same repository pulls that commit and runs:

```claude-code
/hooks-daemon provision
```

It brings that checkout's daemon to the version the commit names and changes no
tracked file. A linked git worktree needs nothing: it uses the main checkout's
daemon, and `provision` refuses to run there.

## The report

One line per repository:

```text
<repository>: from <old> to <new>, running, commit <id>
<repository>: failed: <exact message>
```

A failure goes to the maintainers at once, so that it gets a fix release. It
stops that repository only; the others carry on.

## Going back

- **The upgrade fails before the new daemon starts.** The command puts the old
  state back itself and starts the old daemon again. Its output says whether
  both worked.

- **The new daemon does not start.** The new version stays installed. Report
  the exact message, then run the same command with the old number:

  ```claude-code
  /hooks-daemon upgrade <old number>
  ```

  An older daemon refuses a config that holds a setting it does not know. If it
  names one, take out the settings that came with the newer version.

- **The new version was already committed.** Go back the same way, and land the
  result as a commit, so that `daemon.expected_version` names the old number.
  Other checkouts then run `/hooks-daemon provision` by hand: a step back is
  never made by itself.

Going back lasts until the next release, not longer.

## Finding who is behind

`daemon.expected_version` in a repository's `.claude/hooks-daemon.yaml` names
the version it uses. Once a day, compare it with the latest release on GitHub;
reading is enough. A repository more than one day behind is a task for that
day.

The daemon also says so by itself, but only when a new session starts. A session
that runs for days, or is resumed, does not hear it.
