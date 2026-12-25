# Callout: Text printed into a note stays text beside other commands

**Plan**: 00672

**Audience**: everyone

**`printf '%s\n' '<text with a star>' > notes.txt && ls` is no longer refused by the secret guard (issue #842).** The guard takes quoted text that goes into a text file as text, as long as nothing else in the call can run that file. The list of commands that cannot was too short: with `ls` or `git status` in the same call, a star in the sentence was read as a file pattern.

The list now also holds `[`, `false`, `grep`, `head`, `ls`, `pwd`, `rm`, `sleep`, `stat`, `tail`, `test`, `touch` and `wc`, the subcommands `add`, `commit`, `diff`, `log`, `rm`, `show` and `status` of `git`, and `issue`, `pr` and `release` of `gh`. `git push`, `git fetch` and `git branch --show-current` are on it in their plain forms, and `git -C <folder>` may stand in front of any of these git commands.

**Still judged as before:** a call that may run the text. That is a shell or another program with the note, a move or copy of the note, a pipe, a command substitution, another option between `git` and its subcommand, and a `git push` or `git fetch` with an option that can name a program.
