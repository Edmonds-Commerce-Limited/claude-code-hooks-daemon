# Fact check, N887 status edit (diff: untracked/plan-fact-check/00474-niggles-ledger-seventeen.diff)

| #   | Claim                                                             | Verdict  | Evidence                                                                                                                                                                                    |
| --- | ----------------------------------------------------------------- | -------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1   | model_context no longer shows a percentage                        | VERIFIED | model_context.py:45 "No percentage is shown"; :423 token count, not a percentage                                                                                                            |
| 2   | neither model_context nor the context sidecar judges a percentage | VERIFIED | context_sidecar.py handle(): red/critical/compact_urgent/tier computed from absolute `tokens` via is_red/is_critical/classify_context; module comment "flags are judged on absolute tokens" |
| 3   | the sidecar still records the derived full-window share as `pct`  | VERIFIED | context_sidecar.py: `window_share_pct = tokens * 100 / window_size`; payload `"pct": window_share_pct`                                                                                      |

No REFUTED claims.
