# Callout: a message may name `sed`

**Plan**: 00672
**Audience**: everyone whose agents report about the `sed` guard

**`sed_blocker` allows the word `sed` in text that nothing in the command can run** (issue #1153). It refused every message that only named the editor or the guard's own rule id, so a report about a refusal could not be sent.

Allowed: a heredoc with a quoted delimiter whose receivers only read text (`cat`, `wc`, a teamchat message verb), and literal `printf` or `echo` text piped into a teamchat message verb, also behind `timeout`, `nice` or `nohup`.

Judged as before: text given to a shell, written to a script, or given to a program the guard does not know, because such a program may run what it reads.
