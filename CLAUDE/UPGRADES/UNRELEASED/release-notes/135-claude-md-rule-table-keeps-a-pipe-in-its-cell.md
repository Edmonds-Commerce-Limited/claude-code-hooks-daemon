# Callout: a rule with a `|` keeps its whole row in the CLAUDE.md rule table

**Plan**: 00644
**Audience**: everyone

In the "All other enforced rules" table of the injected CLAUDE.md block, a `|` in a rule's text split its row, even inside backticks, and the extra cells were dropped. So rules such as R-CURL-PIPE-SHELL, R-BASH-SAFE-MODE-PRELUDE-MISSING and R-VERIFICATION-RESULT-NOT-CONSUMED lost their Fix text, as did R-PIPE-TO-TAIL and R-ERROR-HIDING where their handlers are not promoted. Every cell now escapes `|` as `\|`, so each row keeps all four columns. The block is regenerated at the first daemon restart after the upgrade.
