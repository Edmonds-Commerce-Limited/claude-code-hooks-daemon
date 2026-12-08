# Refreshing the vendored Claude Code hooks contract

The JSON files in `contracts/claude-code-hooks/` are a tracked, vendored
statement of the Claude Code hooks OUTPUT contract, one file per documented
event, plus `META.json` (provenance) and `ALLOWLIST.yaml` (recorded, reasoned
capability gaps). The QA check `scripts/qa/check_hook_contract.py` diffs the
daemon's sources of truth against these files on every QA run — network-free.

(This procedure lives under `docs/guides/` rather than beside the JSON because
the repository's markdown-organisation policy confines `.md` files to the
documentation trees; `META.json.refresh_procedure` points here.)

Refresh the vendored copy when the `contract_staleness` SessionStart advisory
fires (installed Claude Code version newer than
`META.json.last_audited_claude_code_version`), or whenever hook behaviour is
suspected to have changed.

**This procedure belongs to the daemon repository only.** In a client install
the vendored contract sits under `.claude/hooks-daemon/`, which every upgrade
overwrites, so a refresh performed there is discarded and never reaches
anyone. A client whose advisory fires should upgrade the daemon, or report it
upstream if already current — which is what the client-mode advisory says.

## The one non-negotiable rule: RAW fetch only

**Fetch the docs as raw markdown and read the raw text. Never trust a
summarising fetch layer.** During the Plan 00271 audit, a summarised fetch of
the same URL FABRICATED contract detail — it invented a
`permissionDecision: "escalate"` value that appears nowhere in the raw text.
A fabricated enum value vendored here would be enforced against the daemon as
if documented. Every claim written into a contract JSON must be found
VERBATIM in the raw markdown before it is recorded.

## Step 0: ask whether anything changed

```bash
bin/hooks-daemon contract-status --save untracked/hooks-raw.md
```

That is the mechanised half of this procedure (Plan 00327): a plain https
GET of `META.json.docs_url` — the exact bytes, no summarising layer — hashed
and compared with `META.json.docs_sha256`. The verdict is the exit code:

| Exit | Verdict     | What to do                                                                                                                   |
| ---- | ----------- | ---------------------------------------------------------------------------------------------------------------------------- |
| 0    | `unchanged` | Upstream matches the last audit. Bump only `last_audited_claude_code_version` and `fetch_date` in `META.json`; done.         |
| 1    | `CHANGED`   | Upstream moved. `--save` has left the RAW body on disk (keep it untracked); continue with the manual steps below.            |
| 2    | error       | `META.json` unreadable/incomplete, or the fetch failed. Nothing has been compared — fix the cause, do not guess the verdict. |

Everything after this point is judgement, and stays manual by design.

## Manual steps for a CHANGED verdict

1. Diff the saved RAW text against the previously audited text and read the
   changed sections (the "#### Decision control" table and each event's
   "decision control" / "output" section). Update the affected per-event JSON
   files. For every changed claim, locate the exact supporting sentence in
   the raw markdown and record it in the plan's audit document. Extraction is
   a verified manual/agent step by design — never an automated summarisation
   (Plan 00271 Decision 3).

2. A newly documented event gets a new `<Event>.json` file (the checker treats
   a documented event missing from the daemon's catalogue as a finding, which
   is the intended pressure).

3. Update `META.json`: `fetch_date`, `docs_bytes`, `docs_sha256` (the values
   `contract-status` printed for the upstream body),
   `last_audited_claude_code_version` (the installed Claude Code version
   audited against), `event_count`. Re-run `contract-status` and expect
   exit 0.

   **TWO test files pin these values, and missing the second is easy.**
   `TestMetaProvenance` in `tests/unit/qa/test_check_hook_contract.py` pins
   the sha256, the byte count and the version; and
   `tests/unit/handlers/session_start/test_contract_staleness.py` pins
   `last_audited_claude_code_version` a second time, because the staleness
   advisory's whole contract is "silent on the audited version". Move all of
   them in the same commit as `META.json`. Grepping the OLD version string
   across `tests/` before you finish is the reliable check — a refresh that
   updates only the first file leaves a failure that looks unrelated to the
   refresh when it surfaces later.

4. Re-run the guard: `./scripts/qa/llm_qa.py hook_contract`. Triage every new
   finding into either a fix task (preferred) or an `ALLOWLIST.yaml` entry
   carrying a reason and a linked plan/task. Stale allowlist entries FAIL the
   check — delete entries whose drift no longer exists.

5. Re-triage the INPUT side (Plan 00273): run
   `./scripts/qa/llm_qa.py input_contract`, and diff the refreshed
   `input_example`s against the daemon's current read surface
   (`scripts/qa/check_input_contract.py --inventory`). Triage every new
   finding into a fix task (preferred) or an `INPUT-ALLOWLIST.yaml` entry with
   a reason and linked plan/task, and triage any NEWLY documented input field
   into consumed vs recorded-gap (append the verdict to
   `CLAUDE/Plan/00273-hook-input-payload-validation/INVENTORY.md` or its
   successor). Note the superset rule cannot see a rename where BOTH the old
   and new names appear across examples — this manual diff is the guard for
   that case. Without this step the input half rots exactly as the output
   half did.

   Re-derive each event's `conditional_input_fields` in the same pass — see
   [`conditional_input_fields`](#conditional_input_fields-what-the-example-cannot-say).
   A newly conditional field is invisible to the diff above, because the
   example that would have shown it never did.

## Contract JSON shape

Each `<Event>.json` records: `block_mechanism` (named token or null),
`can_block`, `ask_capable`, `top_level_output_fields` (the five universal
fields plus any documented top-level decision fields),
`top_level_decision_enum`, `hook_specific_output_fields` (with `enum` where
the docs enumerate values), `discarded_fields` (fields the docs say Claude
Code discards for this event), optional `conditional_input_fields` (below),
`notes`, and a VERBATIM `input_example` lifted from the docs. `hookEventName`
is implied for every event with `hook_specific_output_fields` and is not
listed per file.

### `conditional_input_fields`: what the example CANNOT say

An `input_example` depicts ONE call. A field that arrives only under some
condition is therefore simply missing from it, and reading that absence as
"never delivered" is a confident false negative — the example is correct and
the inference is not.

That is not hypothetical. `agent_id` is documented as arriving at `PreToolUse`
inside a subagent call, explicitly "to distinguish subagent hook calls from
main-thread calls", yet no `PreToolUse` example can ever show it, because
every example depicts a main-thread call where it is absent by definition.
Reading the example as authoritative produced the wrong answer, twice, and
left GitHub issue #14 parked for months on a capability the product already
had.

So map the field to the CONDITION under which it arrives:

```json
"conditional_input_fields": {
  "agent_id": "Present ONLY when the hook fires inside a subagent call. ..."
}
```

Two kinds of entry belong here, and the condition text should make clear
which: a field ABSENT from the example that may arrive (`agent_id`,
`agent_type`), and a field PRESENT in it that may be absent at runtime
(`prompt_id`, `scratchpad_dir`, `effort`). Both mislead a reader who treats
the example as a schema.

Rules the checker enforces (`scripts/qa/check_input_contract.py`):

- A name with no condition is REJECTED. "May arrive" without "when" is not a
  contract and leaves the next reader guessing, which is the whole failure.
- The declaration is PER-EVENT, never global. Upstream says outright that not
  all events receive `permission_mode`, so a field declared conditional on one
  event must not become known on every other.
- Declared fields count as known, so a legitimate read of one is not reported
  as `unknown-input-field` and does not need an `INPUT-ALLOWLIST.yaml` entry.
  An allowlist entry records a KNOWN GAP; a documented conditional field is
  not a gap, and filing it as one would misrecord it.

**`permission_mode` deliberately gets no entry.** Upstream resolves it by
telling you to check each event's JSON example — so the per-event example IS
the contract for that field, and slotting it would add noise where the
existing convention already gives the right answer.

When refreshing, walk the two common-input-field tables (the second is headed
"When running with `--agent` or inside a subagent") and re-derive every
condition. A condition that has changed upstream is drift like any other.

### `measured_tool_shapes`: shapes the docs do not show

A per-event file may carry a `measured_tool_shapes` object (Plan 00650): payload
shapes seen on a live Claude Code run that no docs example depicts, today the
Code Mode `REPL` tool and its inner calls (`tool_use_id` prefixed `repl_`).
Each entry records `status` (`MEASURED`), `claude_code_version`, `source`,
`notes` and an `input_example` with placeholder ids. It is NOT docs-verbatim and
is never read by the contract checkers; the verbatim `input_example` stays the
docs' own. Re-measure it when the audited Claude Code version moves.

### The one exception to VERBATIM: session UUIDs

Upstream examples use real-looking session UUIDs as `transcript_path`
placeholders. This project's `sensitive_content` handler blocks writing one —
its `session-uuid` pattern — so every vendored `input_example` substitutes an
all-same-digit placeholder (all zeros; all-`a`/all-`b` where two UUIDs must
stay distinguishable, as in `MessageDisplay.json`). `UserPromptExpansion.json`
matches upstream exactly only because upstream truncates that UUID to eight
characters, which the pattern does not match.

**This divergence is REQUIRED and is not drift.** Do not "restore" the
upstream UUIDs: the write is denied, mid-refresh, and the correct value was
the placeholder all along. An auditor quoting one verbatim into a report hits
the same block — write it as `<upstream-session-uuid>` instead.

## Refreshing the instruction-loading contract

`contracts/claude-code-instructions/` (Plan 00532) pins how Claude Code loads
`CLAUDE.md`, `@` imports and `.claude/rules/`. It shares this guide's
procedure and its RAW-fetch rule. Its loader is
`src/claude_code_hooks_daemon/docs_qa/instructions_contract.py`.

- `META.json` carries the same provenance keys as the hooks contract. The
  source is the vendored `remote-docs/code.claude.com/docs/en/memory.md`
  (`vendored_path`); `docs_sha256` is that file's `source_sha256` frontmatter
  (the upstream bytes the capture converted) and `docs_bytes` is the vendored
  file's size.
- `FACTS.json` holds the facts (groups G1 to G5) and the `unmodelled` list
  (the G6 inputs the footprint ignores). Every fact carries an `anchor`: the
  heading slug in the vendored page and a quote that appears verbatim under
  that heading.

To refresh:

1. Re-capture the page with `hooks-daemon remote-docs` (never edit it by
   hand), then read the changed sections of the new text.
2. Update each affected fact's statement and quote; add a fact for each newly
   documented loading behaviour and a `min_claude_code_version` where the page
   names one. Do not widen the contract into G6 without a plan.
3. Set `last_audited_claude_code_version` to the installed Claude Code version
   audited against, and move `fetch_date`, `docs_bytes` and `docs_sha256` to
   the new capture.
4. Run `pytest tests/unit/docs_qa/test_instructions_contract.py`: it fails on
   any anchor the page no longer supports. Then
   `tests/integration/test_claude_code_version_record.py`, which ties the
   audited version to the hooks contract and to
   `CLAUDE/development/claude-code-versions.yaml`.
