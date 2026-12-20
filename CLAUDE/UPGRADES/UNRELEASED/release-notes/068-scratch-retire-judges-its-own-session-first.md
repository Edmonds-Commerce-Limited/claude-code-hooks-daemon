# Callout: `scratch retire` judges your own session first, on a budget of its own

**Plan**: none (GitHub #975)
**Audience**: agents that retire their own scratch entries

`hooks-daemon scratch retire` judges your entries with a fresh walk of the whole scratch root. Every session there shared one time and inode budget, and they were walked in name order. When other sessions were large enough to spend that budget first, every entry you named was refused with "unreadable or not judged \[STUCK\]: inode cap ... reached", even a small disposable file. Retire now walks your own session first, with budgets of its own, so other sessions cannot leave it unjudged. An entry too large for that budget is still refused, and the reason is its own size. References and nested repositories are still read from the whole root, so nothing that protects an entry is skipped. `scratch-sweep-apply` is unchanged.
