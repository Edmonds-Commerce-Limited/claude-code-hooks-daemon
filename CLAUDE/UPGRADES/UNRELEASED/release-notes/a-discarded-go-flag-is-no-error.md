# Callout: a discarded Go flag is no error

**Plan**: 00672
**Audience**: client projects

**`error_hiding_blocker` allows `x, _ := f()` in Go when it knows that the last result is no error** (issue #335). `i, _ := slices.BinarySearch(xs, v)` throws a found flag away, not an error, and was refused.

The guard has no type checker, so it knows two things: a list of standard library functions (`strings.Cut`, `os.LookupEnv`, `utf8.DecodeRune`, `filepath.Split` and others), and the functions and methods declared in the folder of the file.

Every other call is refused as before: a function of an imported package, a name declared twice with an error once, and a type whose name speaks of an error. A method counts only when the function around the call shows that the variable is of the type that declares it: a parameter, the receiver, a `var` with its type, or a literal such as `c := &Cache{}`. Every other method call is refused as before.
