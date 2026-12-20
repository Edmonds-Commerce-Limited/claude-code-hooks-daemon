# Callout: an escape-hatch reason needs at least three letters or digits

**Plan**: none (GitHub #936)
**Audience**: operators

- **A one- or two-character reason no longer opens a hatch.** The shared reason check behind the `MUST_*_BECAUSE` hatches (for example `MUST_EXCEED_COMMENT_SIZE_BECAUSE`) and any project handler that uses it, such as a `ci-urgent:` override, now refuses a reason with fewer than three letters or digits (`x`, `ab`, `q!`). As with a placeholder reason, the guard then applies as if no hatch had been written; nothing new is denied on its own.
- **Write a real reason.** A hatch that used a one- or two-letter reason before now has to say why.
