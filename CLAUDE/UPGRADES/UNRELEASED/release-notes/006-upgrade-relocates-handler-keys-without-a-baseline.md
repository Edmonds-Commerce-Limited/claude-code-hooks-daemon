# Callout: the upgrade relocates handler keys when the installed version is unknown and on a rerun

**Plan**: none (GitHub #896)
**Audience**: operators

The config merge that moves relocated handler keys (for example `handlers.stop.hedging_language_detector` and `handlers.stop.dismissive_language_detector`, which now live under `pseudo_events.nitpick`) used to run only when the upgrade had the previous version's default config to diff against. A project with a config but no previous daemon checkout, and any rerun of an upgrade whose checkout was already at the target, skipped it: the summary said "no config changes" and `config-validate` warned that both detectors did nothing. Both paths now merge the new default onto itself, which needs no baseline and still moves the keys. If you upgraded this way before, rerun the upgrade, or move the keys by hand after `hooks-daemon check-config-migrations` names them.
