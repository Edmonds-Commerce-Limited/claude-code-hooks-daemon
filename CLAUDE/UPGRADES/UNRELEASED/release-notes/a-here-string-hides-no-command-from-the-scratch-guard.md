# Callout: A here-string hides no command from the scratch guard

**Plan**: 00672
**Audience**: every project that uses the scratch folder

**A here-string (`<<<`) is not read as a heredoc by the scan behind R-SCRATCH-UNOWNED-ENTRY** (issue #733). The lines after `cat <<<'first line` were dropped as if they were a heredoc body, so a `mkdir` on a later line went unseen. Heredocs are found by the reader the other guards use, by the rules of bash.

A command in `"$(…)"` that holds quotes of its own, such as a search pattern with `"` in it, is read too. It made the rest of the command unreadable before.
