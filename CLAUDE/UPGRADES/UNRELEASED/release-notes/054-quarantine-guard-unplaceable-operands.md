# Callout: the quarantine guard no longer denies script runs it cannot place when nothing is quarantined

**Plan**: none (GitHub #988)
**Audience**: operators

Reported as issue #988, a regression in v3.80.9 from the program-operand judgement (#911).

- **What broke.** With `quarantine_artefact_read_guard` enabled, every script or program run whose operand or redirect target held a shell expansion was denied with `R-QUARANTINE-ARTEFACT-READ`, even in a project holding no quarantined artefact. A redirect to `"$S/logs.txt"`, `scratch new "$N"`, a test script given `"$T"` and a `for f in ...; do bash "$f"; done` loop were all refused, so a seat could not run its scripts, commit or journal.
- **Unplaceable operand, nothing to reach.** When an operand or search root only the shell can place (a variable, another expansion) meets a project whose index holds no quarantined artefact, the command is now allowed with the guard's could-not-fully-judge advisory, as the owner's rule asks for an unknown. With an artefact in the project, the same doubt is still denied.
- **Redirect targets.** A file the run's output is redirected to (`> f`, `>> f`, `2> f`, `&> f`, `>&`) is written, never read, so it is no longer judged as an operand, placed or not. An input redirection (`< f`) is still judged.
