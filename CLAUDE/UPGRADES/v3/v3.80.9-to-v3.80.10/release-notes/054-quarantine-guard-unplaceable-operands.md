# Callout: the quarantine guard warns, not denies, on a script operand only the shell can place

**Plan**: none (GitHub #988)
**Audience**: operators

Reported as issue #988, a regression in v3.80.9 from the program-operand judgement (#911).

- **What broke.** With `quarantine_artefact_read_guard` enabled, every script or program run whose operand or redirect target held a shell expansion was denied with `R-QUARANTINE-ARTEFACT-READ`, even in a project holding no quarantined artefact. A redirect to `"$S/logs.txt"`, `scratch new "$N"`, a test script given `"$T"` and a `for f in ...; do bash "$f"; done` loop were all refused, so a seat could not run its scripts, commit or journal.
- **Unplaceable program operand: a warning, not a deny.** An operand of a script or program run that only the running shell can place (a variable, another expansion) is a doubt, not a proven reach. The run is now allowed with the guard's could-not-fully-judge advisory naming that operand, whether or not the project holds an artefact, as the owner's rule asks for an unknown (fall back to a warning, never fail closed). This reverses the #911 behaviour, which denied that doubt. The run's other operands are still judged: a placed operand that reaches an artefact is denied, and an operand that fails for another reason (an extended glob, a dot glob that can match `..` with no expansion beside it, a tilde after `HOME` is reassigned, a `/proc/self` or `/dev/fd` view, the search deadline) still fails closed.
- **Unchanged: other unplaceable search roots.** A recursive search whose root only the shell can place (a recursive grep given a variable directory) is still denied, as before v3.80.9; aligning it with the owner's rule is a separate change.
- **Redirect targets.** A file the run's output is redirected to (`> f`, `>> f`, `2> f`, `&> f`, `>&`) is written, never read, so it is no longer judged as an operand, placed or not. An input redirection (`< f`) is still judged.
