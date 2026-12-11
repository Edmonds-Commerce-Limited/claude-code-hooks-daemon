## 16:05 · decision · Task 2.4 — Task 2.4 commit link; reachability in the pre-push hook

Task 2.4 (the commit link) is built TDD: `plans_link.py` with `stamp_message`, `plan_state` and `publish_stamped_plans`; a `commit-msg` hook installed by `plans mount`; the verbs `plans stamp` and `plans state`.

Decision: the push-reachability check sits in the existing git `pre-push` hook (Plan 00655), not in a new PreToolUse handler as DESIGN.md first said. Two reasons. A git hook covers every push, including one a human or a script makes, whereas PreToolUse sees only an agent's typed `git push`. And it never refuses: it runs `plans push` first and turns any failure into one warning line. That keeps it outside the "coordinator-level gating" the owner reserved for the coordinator-behaviour review. It applies to every seat equally and blocks nothing.

Decision: the read-back verb is `plans state`, not `plan-state`, so that all plan-branch verbs share one parser.

`_install_hook` is generalised to take a name, text and marker, so `commit-msg` follows the same rules as `post-checkout`: it installs only into the clone's own hooks directory, chains any existing hook as `<name>.local`, and never overwrites a `.local`. A test that wrapped `_install_hook` with a one-argument probe had to accept the new arguments.

Open: when the hooks directory is inside the work tree, `mount` reports `manual` and commits go unstamped with nothing reporting it. DESIGN.md had said the reachability check would report such commits; that was not built, and the design now says so.
