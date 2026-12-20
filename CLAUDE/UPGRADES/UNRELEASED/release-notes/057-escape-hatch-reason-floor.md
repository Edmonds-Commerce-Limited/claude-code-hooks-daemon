# Callout: an escape-hatch reason needs at least three letters or digits

**Plan**: none (GitHub #936)
**Audience**: operators

- **A one- or two-character reason no longer opens a hatch.** The shared reason check behind the `MUST_*_BECAUSE` hatches (for example `MUST_EXCEED_COMMENT_SIZE_BECAUSE`) and any project handler that uses it, such as a `ci-urgent:` override, now refuses a reason with fewer than three letters or digits (`x`, `ab`, `q!`). As with a placeholder reason, the guard then applies as if no hatch had been written; nothing new is denied on its own.
- **A config exception with a short reason still loads.** An `exclude_paths` or `extra_whitelist` entry written as `{pattern: ..., reason: CI}` loads as before, and counts as an entry with no reason: under `daemon.strict_mode` it is reported as a config problem ("no usable reason"), never a load failure. The strict-mode warning now reads "has no usable reason" where it read "has no reason", so search the log for `no usable reason` (the v3.69 post-upgrade check names the old phrase). A placeholder reason (`tbd`, `because`) stays a config error, as before.
- **`log_and_continue` still logs a short reason.** The sanctioned log-and-carry-on helper keeps raising only on an empty or placeholder reason; raising on a short one inside an `except` block would turn a handled failure into a crash.
- **Write a real reason.** A hatch that used a one- or two-letter reason before now has to say why.
