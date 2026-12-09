# Callout: the secret guard joins split variable names and reads brace spellings when its scan gives up

**Plan**: 00474
**Audience**: everyone

A protected name split across variables the command itself assigns (`x=<first part>; y=<rest>; cat $x$y`, also `${x}${y}`, `"$x$y"` and a part spelled in the word, `${x}<rest>`) is now judged as the joined word and denied. Only plain literal values are substituted; a name assigned more than once is judged with each value, and more than 16 combinations are denied as unresolved. When the full scan gives up on deep nesting (five or more `$(` levels, or `bash -c` nested past four), the literal re-check that follows now reads every brace spelling too, so a brace-spelled protected name beside the nesting is denied; a clean command still gets the not-judged advisory, and brace spellings past their cap are denied. The quarantine artefact read guard denies spans nested past the scanner's bound instead of re-checking literal paths only. Authored non-shell content nesting `${` past 64 levels stays denied, by intent. An ANSI-C quoted name inside `$(…)` was already denied on main and is now covered by tests. Addresses issue 484.
