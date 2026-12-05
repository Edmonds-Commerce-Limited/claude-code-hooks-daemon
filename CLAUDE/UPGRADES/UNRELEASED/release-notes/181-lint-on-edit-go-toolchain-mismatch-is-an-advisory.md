# Callout: a Go toolchain mismatch no longer denies the edit as a lint failure

**Plan**: 00474
**Audience**: operators

- **What was wrong.** When `go.mod` asked for a newer Go than the installed one and `GOTOOLCHAIN=local` stopped a download, `go vet` printed `go: go.mod requires go >= 1.27 (running go 1.26.0; GOTOOLCHAIN=local)` and `lint_on_edit` denied the Go write with R-LINT-FAILURE, blaming the file for a fault in the environment.
- **What changed.** That message (also for a `go.work`, which Go names by its path relative to the module, such as `../go.work`, and `go: download go1.X for <os/arch>: toolchain not available`) is now recognised as the linter being unable to run. The write is allowed with an advisory saying the file was NOT checked and quoting the Go message. A real vet or compile finding in the file still denies.
- **Action.** None needed. To get Go linting back, install the Go version `go.mod` names or allow toolchain download.
