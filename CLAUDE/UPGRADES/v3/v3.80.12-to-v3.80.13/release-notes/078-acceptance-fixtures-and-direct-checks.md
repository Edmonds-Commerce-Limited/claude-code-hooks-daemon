# Callout: guard fixtures have one sanctioned route, and a dropped context test has a direct check

**Plan**: none (GitHub #1000)
**Audience**: operators

**`hooks-daemon acceptance-fixture setup|cleanup <N|title>`** performs one acceptance test's declared setup or cleanup. It names the test by its number in the generated playbook or by its exact title. Use it when the guard under test refuses its own fixture through the Bash tool. `secret_file_guard`'s vault probes are the case that needed it: they write a file at a protected name, which the guard denies. It is not a way around the guard:

- it takes only a phase and a test, so the commands and the content come from that test's block alone, and only a built-in handler's block is performed: a project handler or plugin is agent-writable, so its block is refused;
- it runs only the fixture shapes the playbook harness already accepts (`mkdir -p`, `rm -rf`, `printf`/`echo` `> path`), as plain filesystem operations with no shell;
- it refuses `..`, any path outside `untracked/acceptance/`, and a symlink anywhere below the project root, and writes do not follow a link;
- a write always creates a new file: an existing regular file is unlinked first, so a hard link to a file elsewhere is never written through, and a FIFO, directory or device at the name is refused rather than opened;
- it vets every command before the first one runs.

Reaching such a fixture any other way is still going around a refusal.

**A context test the session's own chain dropped can be checked directly.** The session-start chain can stop at its dispatch budget. The handlers it had not finished are named in a `did not finish: ... (their output is dropped)` notice, and their advisories never arrive. The playbook now tells the tester that such a test is not a FAIL. It also prints a **Direct check** for every context test on SessionStart or UserPromptSubmit: a `hooks-daemon probe <event> --json '...' --only <config key>` line that runs that one handler outside the chain. The JSON playbook carries the same command as `direct_probe`, or null.
