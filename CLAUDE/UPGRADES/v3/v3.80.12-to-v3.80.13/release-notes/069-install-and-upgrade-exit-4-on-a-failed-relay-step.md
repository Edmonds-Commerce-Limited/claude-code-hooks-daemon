# Callout: install and upgrade exit 4 when the relay binary step failed

**Plan**: none (GitHub #977)
**Audience**: operators

For operators and automated callers of install and upgrade: a failed relay binary step used to leave install and upgrade exiting 0, with only a printed banner as the signal. An automated caller saw success while hooks ran on an older relay or on the bash transport. Both now exit 4, as provision has since #968. Everything else in the run is still done: nothing is rolled back, the banner is repeated at the end with the reason and the fix, and the upgrade still emits its metadata block.

If you script around install or upgrade, treat exit 4 as "installed, relay not provisioned", not as a failed run. An unattended upgrade that ends with exit 4 is not recorded as a failed attempt, so it is not blocked from running again.

An upgrade TO v3.68.0 or v3.69.0 runs that release's own gate, which exits 4 when it stops for an owner's approval with nothing deployed. The upgrade script tells the two apart: it takes an exit 4 as "upgraded" only when the target's upgrader also recorded the failed relay step, so that older stop is still reported and recorded as a stop. The exit-code table in `CLAUDE/LLM-UPDATE.md` and the install guides now list exit 4.
