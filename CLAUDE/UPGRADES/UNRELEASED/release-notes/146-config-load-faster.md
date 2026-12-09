# Callout: config loads cost less than half the CPU

**Plan**: 00652
**Audience**: operators

Validating the handler config no longer re-derives every handler's config key on every load: a load of a large
project config dropped from about 61 ms to 26 ms of CPU, which shortens daemon start and any config reload.
