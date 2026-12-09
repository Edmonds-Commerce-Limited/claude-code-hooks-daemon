# Callout: a failed transport toggle no longer strands the project with the relay on

**Plan**: 00474
**Audience**: everyone

`transport off` that cannot be verified (for example because the daemon is down) now stays off and reports the failure, instead of reverting itself to relay-on. A failed `transport on` is still rolled back to the prior config and hook scripts. Each toggle now writes a pending marker before it changes anything and removes it only after a verified success or a verified revert; `transport status` shows a WARNING while the marker remains, so a toggle that was killed or left unverified is no longer silent. Addresses issue 383.
