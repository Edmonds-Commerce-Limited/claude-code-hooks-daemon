# Callout: Agreed branch removals no longer wait for a window

**Plan**: 00672

**Audience**: everyone

**The default changed: a branch removal the vote agreed on now goes ahead at once, however many there were this week (issue #1045).** Until now, `branches.reject.refuse_after` was 10: after ten removals in seven days, every further agreed removal waited until the window cleared. It held up branch clean-up by days, and there was no value that turned it off.

The limit is still there for a stable repository where every removal should be paced. Turn it on in `.claude/hooks-daemon.yaml`:

```yaml
branches:
  reject:
    refuse_after: 10   # agreed removals in the window before the next one waits
    window_days: 7
```

A project that already sets `refuse_after` keeps its limit. One that set a large number, such as 1000, only to switch the limit off can delete the line. The vote itself is unchanged: a branch still goes only when the reviewers agree.
