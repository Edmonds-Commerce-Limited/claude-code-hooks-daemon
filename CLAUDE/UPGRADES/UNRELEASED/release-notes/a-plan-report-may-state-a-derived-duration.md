# Callout: a plan report may state a derived duration

**Plan**: 00672
**Audience**: everyone

**A file in a plan's `reports/` folder may state a duration that was measured or worked out, such as "the drive is spent in about 23 months" (issue #939).** `plan_time_estimates` refused it as an estimate of the work. An effort or schedule statement is still refused there, and nothing changes for other plan files.

The refusal now also quotes the text it matched and names its line, so a wrong match is easy to see.
