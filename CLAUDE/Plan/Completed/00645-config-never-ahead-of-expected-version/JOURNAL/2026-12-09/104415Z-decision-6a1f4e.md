## 10:44 · decision · T2.2 — commit gate denies DEGRADED too (coordinator ruling)

Coordinator ruling (owner may overrule), for Task 2.2: the commit gate denies DEGRADED findings (a handler name or event the pin does not know) as well as FATAL ones. A pinned daemon that starts degraded is config ahead of the pin, which the owner ruled must never happen. IGNORED (unmodelled key under an open node) and UNJUDGEABLE (no surface for the pin, D1) allow with an advisory.
