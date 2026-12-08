## 18:12 · decision · — — ccy layering learned; Code Mode switch goes in the tracked ccy.env

The owner asked (hooks-daemon questions room, verified human event `$yBdCgPshSflS5ylS38Q-lfJYwk1IDZTebFgVvAgsYa0`, verbatim): "ok - talk to fedora-desktop seat to understand ccy system how it handles "desktop" level config".

The fedora-desktop coordinator answered from that repository's `docs/ccy.md` ("State and the .claude/ccy/ Directory" and "2. ccy.env"); this is that seat's account, with the two checks below made here:

- Order, last wins: the host or launcher environment, then the tracked `.claude/ccy/ccy.env`, then the untracked `.claude/ccy/ccy.env.local`. The container entrypoint sources both files just before `claude` runs. `ccy.env` uses `${VAR:-default}`, so a host value beats it.
- One line in the tracked `ccy.env` reaches every ccy session of that repository and no other. `ccy.env.local` is placed by the install's IaC, is mounted read-only, and is not for an agent to write; `ccy.env.local.dist` is ccy's template and is never edited.
- `/root/.claude` is a symlink to `/workspace/.claude/ccy/`, so the "user" `settings.json` is this checkout's untracked `.claude/ccy/settings.json`. Checked here: `ls -ld /root/.claude` shows `/root/.claude -> /workspace/.claude/ccy`.
- Everything is a file in the checkout, so it survives a rebuild and a relaunch. Checked here: `.claude/ccy/ccy.env` is tracked and its exports use `${VAR:-default}`.

Decision (Task 3.1): the switch goes in the tracked `.claude/ccy/ccy.env` as `${CLAUDE_CODE_EXPERIMENTAL_CODE_MODE:-1}`. It is reviewed in a PR, scoped to this repository, overridable from the host with `0`, and reverted by removing one line. This settles the question the plan held for the owner, in line with their goal of dogfooding Code Mode in this repository.
