# Review r4: N954 and the last open items (45bfaf94d)

An independent `code-reviewer` reviewed 45bfaf94d and **approved** with two non-blocking findings. Its full reply was auto-saved outside git, under `untracked/agent-reports/auto/`. It also confirmed the following:

- No ledger, `Completed/` included, has a duplicate heading.
- No heading sits inside a code fence.
- The commit-scoped level is unchanged.
- The post-checkout hook still exits 0.

| #   | Finding                                                                                                                                       | Severity   | Outcome                                                                                                                                                                                                                                                                                  |
| --- | --------------------------------------------------------------------------------------------------------------------------------------------- | ---------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1   | `_committed_text` checked existence with `git cat-file -e`, so any failure there (a timeout, a lock, a corrupt object) still read as "absent" | important  | Fixed. Existence is now `git ls-tree --name-only HEAD -- <name>`: empty output means absent, and a non-zero exit raises. The test fails each of the two git steps in turn.                                                                                                               |
| 2   | The heading regex took only `### N<n> —`, so an ASCII hyphen, en dash, colon, missing space or `####` would hide a duplicate                  | suggestion | Fixed. Separators `— – : -` and levels `##` to `####` are accepted. The reviewer's suggested pattern would also have read a range heading (`N12–N15 —`, which the ledgers use) as one for N12, so a range is excluded and a test covers it. All 16 ledgers were rescanned: no duplicate. |
