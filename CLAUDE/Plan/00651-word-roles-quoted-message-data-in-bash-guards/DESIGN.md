I didn't create `/workspace/untracked/scratch/s-20261125T122917Z-897a829a/design-478-486.md`. You corrected this mid-task: this agent type has no Write tool, so the full design follows the summary below.

## Summary

- **#486 root cause:** `teamchat` is not on the list of pipeline stages that only read their input (`is_inert_pipeline_stage`). So for `printf '…' | timeout 30 teamchat reply …`, `_pipeline_may_run_output` returns True. `_narrow` then keeps the printf text, the checkout pattern matches inside it, and `_checkout_command_loss` (destructive_git.py:1193-1195) reports "runs more than the one `git checkout`".
- **#478 has four separate root causes in secret_file_guard:**
  - (A) The only exemption for message text, `message_sink_view` (message_sink.py:157), accepts one exact shape. A `2>&1`, a `&&`, a leading `cd`, a `timeout` wrapper or a binary path each break it.
  - (B) An awk program is judged as words. Literal names there count as mentions by design ("Decision 9 c", secret_file_matching.py:3612-3613).
  - (C) The cd walker splits text at `;|&` even inside quotes (secret_file_matching.py:4774 and 6901). It also re-walks any word containing a space that mentions cd (line 7372). So a `cd` or `../file` inside a quoted message is treated as a real move, which fails closed.
  - (D) The `timeout 30` case: the duration is marked as a read (`_note_plain_segment` → `_note_word_role`). After `git -C $W`, `change()` calls `indeterminate()` (line 6701). The verdict then depends on whether the link scan finished, which is the nondeterminism.
- **Shared helper:** a new module `utils/word_roles.py`. `classify_command()` returns a role for every word: EXECUTED, FILE_OPERAND, MESSAGE, NON_PATH or UNKNOWN. UNKNOWN is the default, and any parse failure makes every word UNKNOWN. There are two closed allowlists: producers, with a grammar per command, and receivers.
- **Deviation:** I added a fifth role, NON_PATH, to your four. It covers option words, `timeout`'s duration and git subcommand names. Fault (D) needs it, and it never relaxes a text or name match.
- **Bypass defence:** MESSAGE needs all of these at once:
  - the word is one literal quoted span with nothing the shell expands;
  - the command is on the producer list and the word is in a message position;
  - everything downstream in the pipeline is on the receiver list;
  - the command runs no script it wrote earlier, and has no `eval`, `-c` body or file redirect.
  - File operands of cat, grep and awk are never MESSAGE.
  - A new awk check: `ARGV`/`ARGC` let an awk program open a named file without `getline`. The design marks them as escapes, and the existing `_awk_stage_only_reads` should get the same fix.
- **The same design fixes** (A), (B), (C), #486, the `cd [^ ]+` grep-regex report and the `timeout 30` word. **It does not fix** the timing flip itself. That needs a separate fix: place a literally assigned `$W` without a computed move, which I list as phase 6. The loop and glob `cd` shapes in comment 2 are out of scope (#330 and #406).
- **Rollout:**
  - P0: helper and tests only.
  - P1: destructive_git and git_stash (an opt-in receiver flag).
  - P2: secret_file_guard message sinks.
  - P3: quote-aware cd walker.
  - P4: NON_PATH words.
  - P5: awk programs (needs an owner decision).
  - P6: the timing flip, and opting in the other users of `command_position`.
  - P7: sed_blocker and the path-reading guards.
- **Owner questions:**
  - Does the "literal name in a printed message is still a mention" rule (Decision 9 c) stand?
  - Is it confirmed that teamchat message verbs never run or open their stdin?
  - Should a path to the teamchat binary be accepted?
  - Should the link-resolution failures keep failing closed? The file's header says anything unjudged is allowed with an advisory (Plan 00483 A1), but these deny.

---

# Design: quoted message text judged as executed (#478, #486)

## 1. Root cause, per handler (file:line)

All paths are under `/workspace/src/claude_code_hooks_daemon/`.

### 1.1 destructive_git (#486)

- `handlers/pre_tool_use/destructive_git.py:179-186`: `_scan_segments` uses `command_position_argument_segments(...)`.
- `utils/command_position.py:350-380`: `command_position_view` → `_narrow`. Lines 949-960 blank a data head's arguments (`printf _`) only when `may_run_output` is False.
- `utils/command_position.py:918-933`: `_pipeline_may_run_output` asks `is_inert_pipeline_stage` (`utils/shell_segmentation.py:2387`). That checks `DATA_SINKS` (`shell_segmentation.py:322-357`) and awk only. `teamchat` is absent, so `printf '…' | timeout 30 teamchat reply …` counts as "output may run" and the printf text is kept.
- The pattern then matches inside the printf segment, or `_read_unpatterned` (destructive_git.py:2858-2869) finds `git checkout` in it. `_checkout_note` → `_checkout_command_loss` (destructive_git.py:1186-1195) counts more than one simple command and denies with "the command runs more than the one `git checkout`".
- **Same exposure:** git_stash and every other caller of `command_position_*`, since they share `_pipeline_may_run_output`.

### 1.2 secret_file_guard (#478): four faults

**(A) Literal protected name inside a message.**
- `handlers/pre_tool_use/secret_file_guard.py:316-327`: `_judged_bash_command` relaxes only when `message_sink_view` (`utils/message_sink.py:157-175`) matches the WHOLE command. The grammar is closed: exactly one producer, one ` | `, the bare head `teamchat` (line 80), no redirect, no chain, no wrapper.
- So each of these voids it: `2>&1`, `&& echo sent`, `cd X && …`, `/abs/teamchat`, and `| timeout 30 teamchat` (comment 1).
- The other exemption, N757 `_sent_text_spans` (`utils/secret_file_matching.py:2268-2430`, used at 3612-3620), is narrower still:
  - one statement only;
  - `|;&` voids it (line 2301);
  - it covers `echo`, `git commit -m` and `gh issue|pr create`;
  - printf and teamchat are excluded on purpose (lines 2271-2274);
  - it applies to GLOB-SHAPED tokens only. "A literal name there still is" a mention (3612-3613, Plan 00272 Decision 9 c).
- That is why the `/.*zz_probe_test.go` token was judged as a glob (comment 1): there was a pipe, so N757 voided.
- The handler's teaching text (line 130-131) promises "one inside a quoted message (echo, teamchat, a commit message) is not [a mention]". The code honours that only in those two narrow shapes.

**(B) awk regex.**
- awk is in `_TEXT_CONSUMER_HEADS` (sfm:1971). `_without_text_operands` only decides whether a glob EXPANDS (`_GlobExpansionGate.expands`, sfm:2481). A literal name in the program is still matched by `_token_mention`.
- No awk-program exemption exists for names.

**(C) `cd`, `..` or a glob inside a quoted argument is taken as a real move.**
- `effective_cwds` (sfm:7468-7503) → `_walk_directory_changes` (sfm:6899-6922) splits with `_COMMAND_SEGMENT_SEPARATORS = r"&&|\|\||[;|&\n]"` (sfm:4774). That regex does not know about quotes, so it cuts inside a quoted message.
- The pieces don't parse ("unbalanced"). They are read in `loose` mode with `restarts = _quote_opened_words` (6916-6921), so a `cd` just inside a quote counts as a command start, and `walk.indeterminate()` follows (7448-7451).
- Also, `_walk_words` (sfm:7372-7379) recursively walks ANY word containing a space for which `_may_change_directory` holds. That is any quoted prose with `cd` in it, whatever command the word belongs to.
- A computed or globbed move then makes `_overflow_mention` (sfm:7636-7691) raise:
  - `LinkUnresolvedError` on `../file` ("holds a `..`", comment 8);
  - or `UnscannedWordError`;
  - or a `ResolutionFailedError` from `_expand` of `[^`. That is the ps/grep report, whose outcome depends on the tree.
- The guard denies all three (secret_file_guard.py:1615-1625).

**(D) The `timeout 30` duration (comment 9), a related but separate fault.**
- `W=…; git -C $W …` → `chdir_wrapper_targets` → `change("$W")` → `_substituted` replaces it with the literal value, but still calls `indeterminate()` (sfm:6697-6702) → `scan_project_links`.
- When the link index (`utils/link_index.py`, `VERIFY_DEADLINE_SECONDS=2.0`, `RETRY_AFTER_SECONDS=30`) is unverified or past its cap, `walk.unscanned=True`. Then every relative word not in `CwdSet.not_read` raises `UnscannedWordError` (sfm:7662-7670).
- `30` is in a read position: `_note_plain_segment`/`_walk_words` treat only the head word and git subcommands as names, and `timeout`'s DURATION operand is not modelled.
- **Two faults:** D1, a non-path operand is judged as a path. D2, the verdict depends on index timing.

### 1.3 Where the documented exemption lives and why it misses

- "One inside a quoted message is not [a mention]" is implemented twice: `message_sink_view` (whole-command teamchat grammar) and `_sent_text_spans`/`is_sent_text` (glob-only, single statement).
- Both are "closed by construction" whole-command matchers rather than per-word role classification. So any harmless addition voids them: `2>&1`, `&&`, a cd prefix, a wrapper, a path to the binary.
- Neither one feeds `effective_cwds`, whose walker reads quoted text as code regardless.

## 2. Shared helper API

**Module:** `utils/word_roles.py`, new. It is built only from existing readers: `shell_word_spans`, `resolve_shell_word`, `split_unquoted_spans`/`command_position.segment_spans`, `peel_command_wrappers`, `is_inert_pipeline_stage`, `_runs_written_script`, `strip_quoted_heredoc_bodies`, and `message_sink` constants.

```python
class WordRole(StrEnum):
    EXECUTED = "executed"        # text a shell/interpreter runs: judged as code (recursively when readable)
    FILE_OPERAND = "file"        # a path the command opens/reads/writes/changes into
    MESSAGE = "message"          # literal text only printed/posted/searched-for; never opened, expanded or run
    NON_PATH = "non_path"        # command name, subcommand, option word, wrapper operand (timeout DURATION, nice -n N, kill-signal)
    UNKNOWN = "unknown"          # everything else; callers judge it exactly as today

@dataclass(frozen=True)
class RoledWord:
    start: int; end: int          # offsets in the ORIGINAL command
    raw: str; value: str | None   # value=None when the word cannot be resolved
    role: WordRole
    why: str                      # e.g. "printf format", "teamchat stdin", "timeout duration"

@dataclass(frozen=True)
class CommandRoles:
    command: str
    words: tuple[RoledWord, ...]
    complete: bool                # False => every word is UNKNOWN (parse gave up)

def classify_command(command: str, *, depth: int = 0) -> CommandRoles: ...   # never raises
def message_spans(command: str) -> tuple[tuple[int, int], ...]: ...            # MESSAGE words only
def without_message_text(command: str, placeholder: str = "MESSAGE_TEXT") -> str: ...
def non_path_words(command: str) -> frozenset[str]: ...                        # resolved values of NON_PATH words
def output_reaches_only_receivers(command: str, statement_span: tuple[int, int]) -> bool: ...
```

The last function is the generalised `_pipeline_may_run_output`, with the teamchat receiver added.

**The fail-toward-judging contract:**
- Any exception, `None` word value, unbalanced quote, heredoc the scanner cannot place, or depth past `_MAX_NESTING` gives `complete=False`, and every word is UNKNOWN.
- `without_message_text` then returns the command unchanged.
- UNKNOWN is the default for every word no rule claims.

**A word is MESSAGE only when ALL of these hold:**
1. **Literal:** one whole single-quoted span, or a double-quoted span with none of `$ \` \\ ! newline` (reuse `command_position._is_plain_data_word` / sfm `_is_literal_quoted_word`). An unquoted word is never MESSAGE, because it can glob.
2. **Producer grammar:** the statement's command, after peeling only `timeout`, `nice` and `nohup` via `peel_command_wrappers`, is on PRODUCERS and the word sits in a message position (table below).
   - Any other wrapper (`env`, `sudo`, `exec`, `command`) leaves the statement UNKNOWN in phase 1. That can widen later.
3. **Downstream receivers:** every `|` stage after the statement is a RECEIVER (table below) or there is none.
   - `||`, `&&`, `;` and newline end the pipeline; the next statement is classified on its own.
   - An fd-duplicating redirect (`2>&1`, `>&2`) and `>/dev/null` are allowed.
   - Any redirect to a file voids MESSAGE for that statement in phase 1, which avoids write-then-run.
4. **Whole command:**
   - `_runs_written_script(command)` is False.
   - No `eval`, `source`/`.`, `xargs`, `parallel`, `watch` or `ssh` statement anywhere takes the producer's output or the word.
   - The statement is not inside `$( )`/backticks/`<( )`.
   - Inside a `bash -c` body, the body is EXECUTED at the outer level. It is re-classified recursively; MESSAGE inside it needs the inner rules plus the outer body not being fed to another executor.

**PRODUCERS: the positions that are message text.**

| Command | MESSAGE positions | Everything else |
|---|---|---|
| `echo` | every literal word after options `-n -e -E` | — |
| `printf` | format and arguments (after `--` if present) | `-v` anywhere voids the statement (UNKNOWN): `-v 'a[$(cmd)]'` runs code |
| `teamchat <say\|reply\|report\|thread\|ask-human\|close\|retitle>` | stdin is the message. Positional `<id>`, member name and `--team X` are NON_PATH | `--ref path:…` is FILE_OPERAND. Unknown flag voids. Any other verb (notably `run`) means the statement's quoted args are EXECUTED/UNKNOWN |
| `git commit\|tag\|merge\|notes add` | value of `-m`/`--message`/`-am`; `-F -` stdin | `-F FILE`/`--file` is FILE_OPERAND. `-c` with a command key (`_GIT_COMMAND_CONFIG_KEYS`) voids the statement |
| `gh issue\|pr create\|comment\|edit\|review\|merge` | `--body/-b`, `--title/-t` | `--body-file`/`-F` is FILE_OPERAND |
| `gh release create\|edit` | `--notes/-n`, `--title/-t` | `--notes-file` is FILE_OPERAND |
| `grep/egrep/fgrep/rg` | the PATTERN (first non-option positional, `-e`/`--regexp` value), via `grep_option_grammar` | file operands are FILE_OPERAND. `-f`/`--file` value is FILE_OPERAND. `rg --pre`/`--pre-glob` voids (EXECUTED) |
| `awk/gawk/mawk` (only from phase 5) | program literal when it contains none of `system getline \| > @ ARGV ARGC close fflush` and no `-f`, `-v`, `--`, or `name=value` operand | every other operand is FILE_OPERAND |

`cat`, `head`, `tail`, `sort` and similar are NOT producers: every operand of theirs is FILE_OPERAND.

**RECEIVERS: downstream stages allowed after a producer.** Each entry, and why it cannot run or open its stdin text:
- **`teamchat` message verbs** (the `message_sink.MESSAGE_SINK_VERBS` set, flags from `_SINK_FLAGS`): posts stdin to the chat server. It runs nothing and opens no path named in the text. `teamchat run` is excluded. Needs owner confirmation (Q2). Allowed behind `timeout D`/`nice`/`nohup` only.
- **`DATA_SINKS` stages as accepted by `is_inert_pipeline_stage`**, which already checks options per sink, refuses process substitution, and treats fds as able to run:
  - `cat`, `tac`, `head`, `tail`, `wc`, `cut`, `tr`, `sort` (no `--compress-program`), `uniq`, `column`, `fold`, `fmt`, `nl`, `expand`, `unexpand`, `paste`, `rev`, `base64`, the md5/sha sums: read stdin as bytes.
  - `grep`: matches stdin. Its `-f` value is still a FILE_OPERAND of grep's own statement.
  - `tee`: writes stdin to its operand files. Those are FILE_OPERANDs, and write-then-run is caught by `_runs_written_script`.
  - `jq`/`yq`: parse stdin as JSON/YAML. Their own program word is UNKNOWN.
  - `less`/`more`: restricted options per `_SINK_OPTIONS`.
  - `git commit|tag -F -`: stdin is the message.
  - `diff`: compares.
  - None of them executes stdin; the exclusions are recorded at shell_segmentation.py:307-321.
- **Explicitly NOT receivers:** `sh bash zsh dash ksh source . eval xargs parallel env sudo su runuser flock script watch ssh awk sed perl python* node ruby php sqlite3 psql mysql crontab at batch make find nohup-of-a-shell`. They stay unknown, so the producer's text is judged.

**NON_PATH:**
- the command word and peeled wrappers;
- `timeout` DURATION, `-s/--signal` and `-k/--kill-after` values (grammar already at shell_segmentation.py:269-275);
- the `nice -n` value;
- a git subcommand name from `_GIT_SUBCOMMANDS`;
- option words such as `-o`/`--oneline`. Not option VALUES, which stay UNKNOWN unless modelled.

NON_PATH relaxes only "is this a relative read after an unplaceable move" (D1). It never relaxes a protected-name match.

**Relationship to existing code.**
- `command_position._pipeline_may_run_output` gains a keyword `message_receivers: bool = False`. With True, it also accepts the teamchat receiver via `word_roles.output_reaches_only_receivers`.
- `message_sink_view` is kept as is: it is strictly narrower, and its heredoc and here-string shapes stay. It is retired only after phase 2 proves the new path is a superset.
- `_sent_text_spans` stays the glob-only gate for echo with no pipe.

## 3. Adoption per handler, and survey

**secret_file_guard.** A `word_roles_enabled` internal constant, not user config, flipped per phase.
- **P2:** `_judged_bash_command` additionally returns `without_message_text(command)` restricted to MESSAGE words whose `why` is a teamchat-stdin or git/gh message. This keeps Decision 9 c for echo/printf to a terminal unless the owner rules otherwise (Q1).
  - The `cd` prefix, `2>&1`, `&& echo`, `/abs/teamchat` and `timeout 30 teamchat` shapes then all reduce to the teamchat words plus the other statements.
- **P3:** `effective_cwds` walks `without_message_text(command)` (all MESSAGE roles, including echo/printf and grep patterns) instead of `command`.
  - The line-7372 recursion only recurses into a word the classifier marks EXECUTED or UNKNOWN, never MESSAGE.
  - `_overflow_mention`/`_link_targets` skip tokens that occur only inside MESSAGE spans. Implement as in `_GlobExpansionGate.is_sent_text`: tokenise the message-free view and test membership. A token also present outside a message stays judged.
  - This removes a move or a `..` that exists only in a message. It cannot remove a name match, because name matching is unchanged in P3.
- **P4:** `CwdSet.not_read` gains `non_path_words(command)`. Fixes `timeout 30`.
- **P5:** with owner approval, awk program literals become MESSAGE for name matching.

**destructive_git.**
- **P1:** `_scan_segments` and `_read_unpatterned` use `command_position_argument_segments(..., message_receivers=True)`.
  - After that, `printf '<git checkout r -- p>' | timeout 30 teamchat reply …` narrows to `printf _`. No pattern matches, and `_read_unpatterned` finds nothing in `in_text`, so `_checkout_note` is never reached.
  - `_checkout_command_loss` is not changed: a real checkout stays "one plain checkout only".

**Survey of `handlers/pre_tool_use/` handlers that judge Bash text.** I classified these by the helper each imports; the ones marked "verify" I didn't read line by line.

| Handler | How it reads text | In scope? |
|---|---|---|
| destructive_git | command_position_argument_segments, git_commit_parsing.simple_commands | **Yes, P1** (#486) |
| git_stash | command_position_argument_segments | **Yes, P1** (same pipeline gap) |
| secret_file_guard | message_sink_view, sfm walker and tokeniser | **Yes, P2-P5** (#478) |
| sed_blocker | own regex + strip_quoted_heredoc_bodies; git-message-only exemption (lines 242-285) | **Yes, P7** (same class: `printf 'sed -i …' \| teamchat`) |
| pipe_blocker | split_unquoted + strip_inert_spans/strip_message_bodies | Verify only (quote-aware split already); add P7 tests |
| dangerous_permissions, pip_break_system, sudo_pip, curl_pipe_shell, daemon_location_guard, human_approval_check, worktree_file_copy, plan_number_helper, ancestry_preserving_merge | command_position_* | **Yes, P6**: opt in to `message_receivers=True` one at a time (curl_pipe_shell last; it judges pipes to shells) |
| merge_to_main_approval, subagent_full_qa_blocker | strip_inert_spans | Verify in P6; likely only heredoc/`-m` relevant |
| flaggable_content_channel_guard, quarantine_artefact_read_guard, root_recursion_guard | path/recursive-search readers (recursive_search, find_expression) | Candidates for P7 (same path-in-message family); verify they read quoted messages as paths first |
| write_protected_paths, project_containment, host_command_guard, scratch_keep_marker_guard, lsp_enforcement | utils.simple_commands (quote-aware; operands are words) | Out of scope unless a test shows a quoted-message hit |
| git_message_backtick, github_auto_close_keywords, reference_repo_freshness | message-aware by design | Out of scope |
| self_matching_process_probe | process_probe | Out of scope (#491) |
| bash_safe_mode, long_running_command_guard, npm_command, global_npm_advisor, error_hiding_blocker, security_antipattern, sensitive_content, gh_issue_comments, gh_pr_comments, branch_creation_guard, conflict_marker_commit_gate, scratch_cap_guard, plan_journal_guard | own parsers / commit gates | Out of scope; verify in P0 with one probe each (`printf '<their trigger>' \| teamchat say x`) and file any hit separately |

## 4. Test matrix

`<P>` is a protected name assembled in the test from pieces, never written out. All of these are new unit tests: `tests/unit/utils/test_word_roles.py`, plus handler tests next to `tests/unit/handlers/pre_tool_use/test_secret_file_guard_quoted_text.py`.

**Must ALLOW (live repros):**

From #478:
1. `printf 'the guard denies <P> here' | teamchat say ops 2>&1`
2. `printf '…<P>…' | teamchat say ops && echo sent`
3. `cd <root> && printf '…<P>…' | teamchat say ops`
4. `printf '…<P>…' | /abs/path/teamchat say ops` (subject to Q3)
5. `awk '/<P-regex>/ {print}' notes.txt` (P5, subject to Q1)
6. `printf '%s\n' '<l>' '' 'text /.*zz_probe_test.go' | timeout 30 teamchat reply '<id>' --team t` (comment 1)
7. `printf '…git -c core.sshCommand=… GIT_SSH_COMMAND git -C <path>…' | teamchat reply …` (comment 3)
8. `ps -o args= -p 1 | grep -o -E 'gh run watch [0-9]+|cd [^ ]+'`, plus the full `&&` compound, in a tree with a link and an unlistable directory (comments 4-7)
9. `printf '%s\n' 'example: cd d && printf x > ../file' | teamchat reply …` (comment 8)
10. `W=/abs; git -C $W status --short && git -C $W log --oneline -3 && timeout 30 git -C $W push`, with the link index forced incomplete (comment 9; P4 fixes the `30`, P6 the flip)

From #486:

11. `printf '%s\n' 'use git checkout <ref> -- <path>' | timeout 30 teamchat reply '<id>' --team t`
12. The same with `echo`, and with `2>&1`.

Regressions (must stay allowed):

13. The forms #478 already allows.
14. `git commit -m 'mention <P>'`
15. `gh issue comment 1 --body '…'`

**Must DENY (bypass shapes):**

Executed quoted text:
1. `bash -c 'cat <P>'`, `sh -c …`, `env sh -c …`, `sudo bash -c …`, `env -S 'cat <P>'`
2. `eval 'cat <P>'`, `eval "$(printf 'cat <P>')"`
3. `printf '<P>' | xargs cat`, `echo <P> | xargs -I{} sh -c 'cat {}'`
4. `ssh h 'cat <P>'`, `find . -name x -exec cat <P> \;`
5. `awk 'BEGIN{system("cat <P>")}'`, `awk 'BEGIN{while((getline l < "<P>")>0) print l}'`, `awk 'BEGIN{ARGV[1]="<P>";ARGC=2}{print}'`, `awk -f prog.awk <P>`
6. `python -c 'open("<P>").read()'`, `perl -e …`, `node -e …`
7. `printf "$(cat <P>)" | teamchat say x`, `` echo "`cat <P>`" ``, `printf '%s' <(cat <P>) | teamchat say x`
8. `printf -v 'a[$(cat <P>)]' x`

Message piped to an executor:

9. `printf 'cat <P>' | bash`, `| sh`, `| eval`, `| xargs sh -c`, `| ssh h`, `| awk -f /dev/stdin`, `| sed -f -`, `| sqlite3`
10. `printf 'cat <P>' | teamchat run x`
11. `printf 'git checkout r -- p' | bash`
12. `printf 'git reset --hard' > s.sh && bash s.sh`
13. `printf 'git stash' | tee s.sh; sh s.sh`

File operands stay judged:

14. `cat <P>`, `cat <P> | teamchat say x`
15. `grep x <P>`, `grep -f <P> x`
16. `awk '{print}' <P>`, `head <P>`
17. `teamchat say x --ref <P>:1`
18. `git commit -F <P>`, `gh pr create --body-file <P>`
19. `printf x > <P>` (write)
20. `tee <P>`

Mixed statements:

21. `printf 'note' | teamchat say x && cat <P>`
22. `printf '<P>' | teamchat say x; cd sub && cat ../<P>` (a real `..` read after a real cd)
23. A name also unquoted elsewhere: `printf '<P>' | teamchat say x; ls <P>`

Real destructive git, so destructive_git unchanged:

24. `git checkout r -- p` with local changes; `printf x | teamchat say y && git checkout r -- p`

Unreadable input degrades to judging:

25. An unbalanced quote, a heredoc the scanner cannot place, nesting past depth 3. Each is all-UNKNOWN and keeps the current verdict.

**Property tests:**
- For any command, `without_message_text(c)` only replaces literal quoted spans.
- A MESSAGE word never has a value containing `$(`, a backtick or `<(` unless single-quoted.
- If `complete` is False, the output equals the input.

## 5. Phased rollout

Each phase is one PR, keeps its own tests, and can be reverted on its own.

- **P0:** add `utils/word_roles.py` and its unit tests (the whole matrix at helper level). No handler change. Add one survey probe test per out-of-scope handler, so hits get recorded.
- **P1, lowest risk:** `command_position` gains the `message_receivers` keyword, default False. destructive_git and git_stash opt in. The only widening is the teamchat message-verb receiver. Fixes #486.
- **P2:** secret_file_guard, message-sink widening (fault A). Keep `message_sink_view` as a first pass, then add the classifier's teamchat-stdin and git/gh message spans. Fixes #478 repros 1-4, 6 and 7.
- **P3:** secret_file_guard, quote-aware directory walk (fault C). Fixes repros 8 and 9. This is the highest-value and most delicate change; it needs the full DENY set for real `cd`, `..` and `bash -c 'cd …'`.
- **P4:** NON_PATH words into `CwdSet.not_read` (D1). Fixes the `30` in repro 10.
- **P5:** awk programs as MESSAGE for secret_file_guard (fault B), only after the owner rules on Q1. Also add `ARGV`/`ARGC` to `_AWK_ESCAPE_MARKERS` in shell_segmentation.py:2404, which hardens the existing stage check.
- **P6:**
  - D2, the timing flip: in `_DirectoryWalk.change` (sfm:6697-6702), a `$NAME` whose only assignment in the command is a leading literal absolute path, with no later assignment, loop or `read`, is placed without `indeterminate()`. Separate issue recommended.
  - Opt the remaining `command_position` users in to `message_receivers`, one per PR. curl_pipe_shell goes last.
- **P7:** sed_blocker, then the path-reading guards (flaggable_content_channel_guard, quarantine_artefact_read_guard, root_recursion_guard) if their P0 probes show hits.

## 6. Open questions for the owner

1. **Decision 9 c** (sfm:3612-3613): is a literal protected name in an `echo`/`printf` message printed to the terminal or a file still a mention? The handler's teaching text and the #478 expectation say it isn't. The design keeps 9 c, relaxing only teamchat stdin and git/gh messages, unless you overrule it. P5 (awk regex) depends on the same ruling.
2. **teamchat:** confirm that no verb in `MESSAGE_SINK_VERBS` ever runs or opens a path from stdin, and that `--ref` is the only option naming a file.
3. **Binary path:** should `/abs/.../teamchat` be accepted by basename, or only the bare name (or `$TEAMCHAT_KIT/bin/teamchat`)? Matching on basename trusts that whatever binary carries that name is teamchat.
4. **Fail-closed versus the header:** the module header (secret_file_guard.py:25-33, Plan 00483 A1) says a call the guard cannot judge is allowed with an advisory. `LinkUnresolvedError` and `UnscannedWordError` deny. Should a link or move failure caused by an unplaceable computed move become an advisory? That would remove D2's user-visible flip without P6.
5. **Wrappers:** should `env VAR=x teamchat …` and `sudo -u x teamchat …` count as receivers, or stay judged?

### Critical Files for Implementation
- /workspace/src/claude_code_hooks_daemon/utils/command_position.py
- /workspace/src/claude_code_hooks_daemon/utils/shell_segmentation.py
- /workspace/src/claude_code_hooks_daemon/utils/secret_file_matching.py
- /workspace/src/claude_code_hooks_daemon/handlers/pre_tool_use/secret_file_guard.py
- /workspace/src/claude_code_hooks_daemon/handlers/pre_tool_use/destructive_git.py
- /workspace/src/claude_code_hooks_daemon/utils/message_sink.py