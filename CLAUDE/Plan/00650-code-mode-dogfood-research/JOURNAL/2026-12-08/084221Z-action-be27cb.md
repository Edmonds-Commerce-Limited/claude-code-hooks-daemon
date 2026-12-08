## 08:42 · action · — — Task 2.2 review fixes: onFailure version-gated

PR #501 review addressed. `onFailure` is now version-gated: `canonical_hook_entry`,
`build_hook_registration`, `validate_settings_hooks`, `merge_settings` and
`run_settings_merge` take `on_failure_supported` (default False), and the
`settings-merge` CLI sets it from `supports_on_failure(<claude --version>)`
using ContractStalenessHandler's cached probe. `MIN_CLAUDE_CODE_VERSION_FOR_ON_FAILURE`
= 2.1.295 cites vendored hooks.md L487/L973. Unknown or older version: the field
is omitted and the validator does not ask for it.

The version-blind emitters (`install.py`, the `install_version.sh` heredoc, the
tracked `.claude/settings.json`) no longer carry the field. Drift tests pin the
template and the heredoc to the field-less canonical entry.

Recovery in the callout is now `.claude/hooks-daemon/bin/hooks-daemon repair-install`
from an outside terminal (`repair` only rebuilds the venv). No forwarder message
named `repair` for this case: the `repair` strings in init.sh are the venv-missing
remedies, where `repair` is correct, and a crashing forwarder prints nothing of
its own (Claude Code prints the failure line itself), so no forwarder change.

Gap left for a decision: the tracked template is both the client copy and this
repo's live file, so a fresh install, an identical-file upgrade and this repo
never get the field.
