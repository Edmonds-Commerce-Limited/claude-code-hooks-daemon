# Callout: a stale project link index no longer sits beside its rebuild

**Plan**: 00648
**Audience**: operators

The daemon keeps an in-memory index of the project's directories and links.
For a project with about 44,000 directories it holds about 24 MB. When the
index went stale or corrupt, the old copy stayed in memory while the
replacement was built, which roughly doubled the peak. The stale copy could
never verify again, so the daemon now drops its listings as soon as it is
found stale or corrupt. Until the rebuild lands, a check reports the same
stopped result it did before. An index that overflows its directory cap while
being verified also drops its listings. A verification that only misses its
deadline keeps its listings, because the next check can still succeed.
Nothing to configure.
