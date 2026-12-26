# Callout: The merge report keeps to its time

**Plan**: 00672

**Audience**: everyone

**The report on plans and documents after a merge, pull or rebase takes five seconds at most, and says when it is incomplete.** It then names the commands that run every check.

In a new installation it also runs behind the other handlers of the event, such as the one that says the daemon needs a restart. A configuration that names a priority for `merge_qa_report` keeps it; set it to 45 for the new order.
