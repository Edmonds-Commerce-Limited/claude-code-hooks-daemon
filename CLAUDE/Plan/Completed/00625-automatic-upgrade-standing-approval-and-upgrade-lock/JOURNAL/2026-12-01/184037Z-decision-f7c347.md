## 18:40 · decision · — — owner ruling: progressive rollout, ships off

Owner ruling on rollout, relayed by the coordinator and recorded verbatim. It was not verified by event id:

> "ah right - auto upgrade hooks daemon - yes lets get seats auto upgrading - but you can roll it out progressively"

Applied in the port onto main (merge `aadb177b0`):

- `daemon-auto-upgrade` now ships OFF, like every other standing authorisation. The default-on machinery is removed: `_DEFAULT_ON_IDS`, the shipped-default texts and `_EntryState`.
- An id is on only when every entry naming it says exactly `enabled: true`. `auto_upgrade_authorised` returns False for an absent block, an empty config, a wrong shape or a conflicting second entry.
- This repository lists it `enabled: false`. The canary switch-on is a separate step after the PR merges. After it, the rollout order is fedora-desktop, then lts-infra, then the Ballicom repos. Each step waits until the previous project has taken one real unattended upgrade cleanly.
- Open point: `check_eligibility` refuses self-install, so switching the entry on in this checkout does nothing while it runs in self-install mode. The canary step has to name a seat that runs an installed daemon.
- Task 9.15 (only one default-on id, the Plan 00223 amendment) and the "shipped default" wording in 9.14 are superseded.
