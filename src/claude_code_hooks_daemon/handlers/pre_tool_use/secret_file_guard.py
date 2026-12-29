"""SecretFileGuardHandler — deny-by-default read guard over protected files (Plan 00272).

Some files exist only to be consumed by tooling, never by an agent: Ansible
Vault password files, the daemon's own ``.claude/block-words.secret``, key
material. This handler keeps their CONTENTS out of context on every wired
route it can see:

- ``Read``/``Write``/``Edit``/``NotebookEdit``/``Grep`` on a protected path
  (Grep is a content ORACLE in every output mode — even ``-l`` answers
  "does this byte pattern occur", so all modes are denied).
- Any ``Bash`` command whose text mentions a protected path — the
  ``sed_blocker`` framing: deny-by-default, not a list of bad readers.
- Authorship of a SCRIPT that references a protected path (Task 4.3), so the
  write-then-execute route cannot be set up through ``Write``/``Edit``.

Two narrow exemptions: the ``secret-meta`` metadata helper (the sanctioned
presence/metadata route) and allowlisted consumers with the path strictly in
flag position (``ansible-playbook --vault-password-file ...``;
``ansible-vault view|decrypt`` are DENIED — they exist to print secrets).

**No escape hatch** (Plan 00259 doctrine, same as artifact_publish_blocker):
an agent that can type its own justification has self-authorised disclosure.
A HUMAN lifts protection by editing config.

**Deny only on a positive finding** (the owner's ruling, Plan 00483 A1): a
protected path or name literally in the input, or a protected file that a
recursive search or a glob provably reaches according to the protected-file
index (``utils.protected_file_index``). Anything the guard could not judge -- a
cap or the deadline reached, an unresolved variable, a command it cannot parse,
a working directory it cannot place, an index not built yet -- is ALLOWED with a
loud advisory. It is never denied: a deny that depends on tree size, host load or
how a command happens to be spelt costs ordinary work, and a guard for a careless
agent cannot stop a hostile one anyway.

**Stdin-file judging is an allowlist** (a policy, not an accident): a file
redirected into a shell, ssh or interpreter receiver (python, node, ruby, perl,
php), or into a wrapper that names one, is judged as the heredoc body it
stands in for, EXCEPT these plain data shapes, which are never judged and never
fail closed on a missing, oversized or device file: a shell with a script
operand; a shell ``-c`` body that is one plain command; an interpreter whose
first argument is a code flag with a body, or a script file; ``ssh host`` with
one plain remote command directly after the host. A body or remote text that
names a shell, interpreter, su, sudo or doas is not plain. Unknown shapes are
judged. Known limits: some ordinary commands are refused for that reason.

- #690: secret_file_guard: a command shape is not yet judged; detail held privately.
- #691: secret_file_guard: a command shape is not yet judged; detail held privately.
- #692: secret_file_guard: a command shape is not yet judged; detail held privately.

The
file-operand (``bash f``) and
cat-pipe (``cat f | bash``) shapes stay unjudged BY DESIGN: a command-text guard
cannot see into a program file. ``printf`` / ``echo -e`` text piped on has its
escapes decoded for ANY pipe, whatever the receiver.

Honest limits: this is DEFENCE IN DEPTH over an OS boundary (permissions,
ownership) the project must set independently — see the plan's
RESEARCH-read-routes.md for the class-(b)/(c)/(d) route classification.
"""

import ast
import logging
import os
import re
import shlex
import textwrap
import time
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar, Final, NamedTuple

from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, HookInputField, Priority
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.constants.tools import ToolName
from claude_code_hooks_daemon.core import Decision, GatingResult, get_data_layer
from claude_code_hooks_daemon.core.handler import WorkspaceScope
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.utils import grep_input_for, grep_targets, split_heredocs
from claude_code_hooks_daemon.utils import (
    encrypted_at_rest,
    link_index,
    protected_file_index,
    recursive_search,
    shell_expansion,
)
from claude_code_hooks_daemon.utils import secret_file_matching as sfm
from claude_code_hooks_daemon.utils import secret_redaction as sr
from claude_code_hooks_daemon.utils.added_checks import lines_added_beside
from claude_code_hooks_daemon.utils.assigned_variables import assigned_variable_views
from claude_code_hooks_daemon.utils.braced_type_names import braced_names_blanked
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.code_mode_script import read_call_literals, script_scan_views
from claude_code_hooks_daemon.utils.comment_patterns import with_plain_comments
from claude_code_hooks_daemon.utils.compared_text import text_blanked
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.evaluation_clock import (
    deadline_within,
    evaluation_deadline,
)
from claude_code_hooks_daemon.utils.folder_values import folders_named, spelled_out
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.handed_texts import handed_texts_blanked
from claude_code_hooks_daemon.utils.heredoc_operators import scan_heredocs
from claude_code_hooks_daemon.utils.heredoc_rows import row_globs_blanked, rows_put_to_use
from claude_code_hooks_daemon.utils.kept_order import checks_moved_in_front
from claude_code_hooks_daemon.utils.lexical_reach import lexical_reach_from
from claude_code_hooks_daemon.utils.literal_variable_values import literal_value_views
from claude_code_hooks_daemon.utils.message_sink import (
    message_sink_view,
    only_posts_literal_text,
)
from claude_code_hooks_daemon.utils.path_exclusion import (
    handler_excludes_path,
    resolve_project_root,
)
from claude_code_hooks_daemon.utils.path_predicates import path_is_dir, path_is_file
from claude_code_hooks_daemon.utils.plain_heredoc_text import (
    with_kept_heredocs_as_values,
    with_plain_heredocs_quoted,
    with_stored_heredocs_quoted,
)
from claude_code_hooks_daemon.utils.printed_loops import without_printed_again
from claude_code_hooks_daemon.utils.printed_values import marked_as_a_part, values_put_to_use
from claude_code_hooks_daemon.utils.printing_functions import Line, function_bodies
from claude_code_hooks_daemon.utils.program_constants import uses_added
from claude_code_hooks_daemon.utils.protected_file_index import (
    NamesNow,
    ProtectedFileIndex,
    TreeView,
)
from claude_code_hooks_daemon.utils.python_text_globs import without_regular_expressions
from claude_code_hooks_daemon.utils.remote_command_text import split_remote_commands
from claude_code_hooks_daemon.utils.resolution_failure import (
    ComputedGroupError,
    IncompleteScanWithCauseError,
    LinkUnresolvedError,
    PlacementRaisedError,
    ReadRootDeadlineError,
    ResolutionFailedError,
    UncertainReadRootError,
    UnscannedWithCauseError,
    UnscannedWordError,
    fails_closed,
    refuse_process_view,
)
from claude_code_hooks_daemon.utils.script_own_directory import (
    is_makefile_path,
    place_own_directory,
)
from claude_code_hooks_daemon.utils.search_exclusions import without_search_exclusions
from claude_code_hooks_daemon.utils.shell_segmentation import (
    mask_quoted,
    split_unquoted_spans,
    strip_never_run_heredoc_bodies,
    strip_quoted_heredoc_bodies,
)
from claude_code_hooks_daemon.utils.stdin_file_redirects import (
    StdinFileRedirect,
    escape_interpreted_texts,
    is_shell_script,
    run_scripts,
    stdin_file_redirects,
    stdin_is_judged,
)
from claude_code_hooks_daemon.utils.string_pattern_spans import marked_for_an_unknown_shell
from claude_code_hooks_daemon.utils.substituted_listing import with_listings_as_patterns
from claude_code_hooks_daemon.utils.word_roles import (
    WHY_GH_BODY,
    WHY_GIT_MESSAGE,
    WHY_TEAMCHAT_STDIN,
    every_pipe_stage_is_receiver,
    without_message_text,
)

logger = logging.getLogger(__name__)

# One Rule per distinct deny ROUTE (Plan 00116, Decision B). The underlying
# deny message is the same shape for all three -- only the "what was
# inspected" framing differs -- so all three share one `why`/`fix` but are
# distinct rule_ids since they are conceptually different disclosure paths
# (a direct tool read, a Bash mention, and the write-then-execute route).
_WHY: Final[str] = (
    "The file's contents must NEVER be read into context by any route — "
    "not Read, not Bash, not an interpreter one-liner, not a copy"
)
_SECRET_META_PLACEHOLDER: Final[str] = "{secret_meta}"
_EXPLAIN_HANDLER_PLACEHOLDER: Final[str] = "{explain_handler}"
_FIX_TEMPLATE: Final[str] = (
    f"Use `{_SECRET_META_PLACEHOLDER} <path>`, as a command of its own, for metadata, "
    "or ask the user"
)
_VERBOSE_TEMPLATE: Final[str] = (
    "What you CAN do instead:\n"
    f"- Presence/metadata: `{_SECRET_META_PLACEHOLDER} <path>` returns "
    "existence, bucketed size, mtime, permissions and a keyed digest — "
    "never content. Run it as a command of its own: beside `;`, `|` or another command, or "
    "behind a wrapper such as `timeout`, it is refused like any other mention.\n"
    "- Trusted consumers keep working: pass the path in flag position, "
    "e.g. `ansible-playbook --vault-password-file <path> ...` "
    "(`ansible-vault view|decrypt` stay denied — they print secrets).\n"
    "- A file ENCRYPTED at rest (a whole-file Ansible Vault payload, "
    "re-checked on every call) is not protected: Read/Grep/Edit it, and "
    "name it in ONE plain command such as `git add <path>` or "
    "`git commit -m '...' -- <path>` — no `&&`/`;`/`|`, no `$`, glob or "
    "`~`, and every protected path in the command encrypted. A command "
    "that could decrypt it (`ansible*`, `git diff|log|show`) stays denied. "
    "If this file was decrypted in place, re-encrypt it rather than "
    "working around the block.\n\n"
    "There is NO escape hatch and no self-declared-intent override. "
    "Only a human may lift this, by editing "
    "`handlers.pre_tool_use.secret_file_guard` in `.claude/hooks-daemon.yaml`. "
    "Ask the user; do not hunt for another way to read the file.\n\n"
    # The config file is the wrong place to send a reader (Plan 00356): a
    # project on the shipped defaults has no `protected_paths` key at all, so
    # the globs it is being asked about are not in there. `explain-handler`
    # prints the EFFECTIVE list, and needs no protected glob on the command
    # line -- repeating one of those in Bash is itself denied.
    "To see which globs are actually in force, run "
    f"`{_EXPLAIN_HANDLER_PLACEHOLDER} secret_file_guard` — it prints the "
    "effective list. This message names only the CLASS of path that matched, "
    "never its glob: a glob repeated as a command argument is itself a mention, "
    "though one inside a quoted message (echo, teamchat, a commit message) is not."
)
_CLASS_LINE: Final[str] = (
    "Matched protected-path class: {cls} (entry {number} of {total} in the effective list)"
)
_TOKEN_LINE: Final[str] = "Matched on this token from your input, at {where}: `{token}`"
_CAUSED_TOKEN_LINE: Final[str] = (
    "No protected name matched; the word denied for the reason above, at {where}: `{token}`"
)
_UNPLACED_TOKEN: Final[str] = "a decoded form of a word"
#: The longest stretch of the caller's text a deny reason quotes (one line, one word).
_QUOTE_MAX_CHARS: Final[int] = 80
_QUOTE_ELLIPSIS: Final[str] = "..."


def _unplaced_read_advisory(unplaced: list[tuple[str, str]]) -> tuple[str, str, str] | None:
    """The advisory for reads that could not be placed, naming the first (GitHub #1075)."""
    if not unplaced:
        return None
    word, why = unplaced[0]
    reason = _UNPLACED_READ_REASON.format(word=_quoted(word), why=_redacted_line(why))
    return (_NOT_JUDGED_PATTERN, reason, _ADVISORY_ROUTE)


def _redacted_line(text: str) -> str:
    """The first line of ``text`` with every secret-list term redacted."""
    return str(sr.redact_structure_active(text)).split("\n", 1)[0]


def _quoted(text: str) -> str:
    """``text`` as a deny reason may quote it: no secret-list term, one line, short.

    THE one place a word or line of the caller's input enters a reason. A term
    of the secret word list never appears in a reason, a log or a transcript, so
    the text passes the shared redactor first (a list that cannot be read
    withholds the text instead), and only then is it cut, so a cut cannot leave
    half a term behind.
    """
    first_line = _redacted_line(text)
    if len(first_line) <= _QUOTE_MAX_CHARS:
        return first_line
    return first_line[:_QUOTE_MAX_CHARS] + _QUOTE_ELLIPSIS


def _quoted_token(token: str) -> str:
    """The matched word as a deny reason quotes it: a long one by both of its ends.

    A pattern is matched against the last path part of a word, so the end of a long word
    is what explains the refusal, and its start is what the caller finds it by (#1047).
    """
    first_line = _redacted_line(token)
    if len(first_line) <= _QUOTE_MAX_CHARS:
        return first_line
    half = _QUOTE_MAX_CHARS // 2
    return first_line[:half] + _QUOTE_ELLIPSIS + first_line[-half:]


def _wrapper(subcommand: str) -> str:
    """The daemon wrapper invocation for this install mode (project-root relative).

    ``bin/hooks-daemon`` on a self-install, ``.claude/hooks-daemon/bin/hooks-daemon``
    on a client install, which has no root ``bin/`` (issue #147).
    """
    return daemon_cli_command_for_docs(subcommand)


def _fix() -> str:
    """The one-line remedy, naming the wrapper for this install mode."""
    return _FIX_TEMPLATE.format(secret_meta=_wrapper("secret-meta"))


def _verbose() -> str:
    """The first-fire teaching text, naming the wrapper for this install mode."""
    return _VERBOSE_TEMPLATE.format(
        secret_meta=_wrapper("secret-meta"),
        explain_handler=_wrapper("explain-handler"),
    )


# The route a recursive Bash search that reaches a protected file under its
# roots is filed under (Plan 00483 D1). It is the `read` rule plus the way out:
# the index DISCOVERED the file, so the reason names the remedy, never the file.
_SEARCH_ROUTE: Final[str] = "search"
#: A recursive read that reached the protected file behind a link below its root (#927).
_SEARCH_LINK_ROUTE: Final[str] = "search-link"
_SEARCH_ROUTES: Final[frozenset[str]] = frozenset({_SEARCH_ROUTE, _SEARCH_LINK_ROUTE})
#: Names the root of the command that reached the file, and how, never the file (#927).
_ROOT_LINE: Final[str] = "Root that reached it: `{root}` (the protected file is {how})."
_ROOT_THROUGH_LINK: Final[str] = "behind a link below it"
_ROOT_UNDER: Final[str] = "inside it, not through a link"
_SEARCH_REMEDY: Final[str] = (
    "This command reads every file under one of its roots, and that includes a protected "
    "file. Hand the command a narrower directory, or exclude the directory that holds it "
    "(`grep -r --exclude-dir=<dir>`, `rg -g '!<dir>'`). `rg` and `ag` already skip "
    "hidden and gitignored files; `--hidden`, `-u` and `--no-ignore` make them read those. "
    "A reader that follows links (`grep -R`, `find -L`, `zip`) is also judged on what each "
    "link below its root leads to; `grep -r` and `rg` follow none."
)

# The route of a call the guard could not judge (Plan 00483 A1). It is NOT a
# deny: `handle()` allows it and says what was not checked, so the agent is
# told, loudly, that this call got no protection from the guard.
_ADVISORY_ROUTE: Final[str] = "advisory"
_NOT_JUDGED_PATTERN: Final[str] = "<not-judged>"
#: Why a word through the calling process's own view leads nowhere the guard can say.
_PROCESS_VIEW_DETAIL: Final[str] = (
    "a path through the calling process's own /proc or /dev/fd view is known only to it"
)
#: The most a file fed to an interpreter's stdin may hold to be judged.
_STDIN_FILE_MAX_BYTES: Final[int] = 1024 * 1024
#: How many files fed to interpreters may name one another before the chain is denied.
_STDIN_FILE_MAX_DEPTH: Final[int] = 3
#: The device a stdin redirect reads nothing from.
_NULL_DEVICE: Final[str] = "/dev/null"
#: The detail of an evaluation that returned only after the scan deadline had passed.
_TOO_SLOW_DETAIL: Final[str] = "the command takes too long to judge"
# The advisory on the deadline, cap and internal-error routes (Plan 00664 2a).
_TOO_LONG_TO_JUDGE: Final[str] = "the command took too long to judge"
_ONLY_LITERALS_CHECKED: Final[str] = "so only literal protected names were checked"
#: Returned (by identity) when a Bash scan ran out of time, to be judged past its deadline.
_SCAN_TIMED_OUT: Final[tuple[str, str, str]] = ("", "", "timed-out")
#: The route of a Bash scan stopped by a cap or an internal error; the reason rides in
#: the middle field, and the literal re-check runs with a grace of its own (review F3).
_DOUBT_ROUTE: Final[str] = "gave-up-in-doubt"
#: How long the literal re-check after a timed-out scan may take before it is denied too.
_RECHECK_GRACE_SECONDS: Final[float] = 2.0
#: The route of a literal re-check that ran out of time: never returned to the caller.
_RECHECK_TIMED_OUT_ROUTE: Final[str] = "recheck-timed-out"
#: Advisory text for a read of what the same command moved, where that leads to a place
#: that could not be told (GitHub #1072).
_UNPLACED_MOVE_REASON: Final[str] = (
    "what a read reaches through the links in what `{statement}` moved, because they may lead "
    "elsewhere from its new place, it could not be listed in full, or an earlier part of the "
    "command may have changed it. Moved in one call and read in the next, it is judged"
)
#: Advisory text for a link-following read whose link walk stopped (GitHub #952).
_STOPPED_WALK_REASON: Final[str] = (
    "what lies behind the links below a recursive read's root, because {why} before "
    "every link was judged (a slow evaluation, or a project too large to walk in time)"
)
#: Advisory text for a computed group in a value nothing expands (GitHub #1133).
_COMPUTED_GROUP_REASON: Final[str] = (
    "whether `{word}`, a group in a quoted value, spells a protected name, because {why}"
)
#: Advisory text for a word read after a move whose link scan stopped on time or size
#: (GitHub #958): the owner's rule is to warn on what the guard could not judge.
_UNSCANNED_ON_BUDGET_REASON: Final[str] = (
    "whether `{word}` reaches a protected file through a link, because it is read after "
    "a move the guard could not place and {why}"
)
_UNSCANNED_READ_ON_BUDGET_REASON: Final[str] = (
    "where this read reaches through links, because it follows a move the guard could "
    "not place and {why}"
)
#: The causes a written script's warning names (GitHub #1189); any other limit names itself.
_SCRIPT_SCAN_STOPPED_REASON: Final[str] = (
    "a read in it follows a move the guard could not place and {why}"
)
_PLACING_RAISED_REASON: Final[str] = "placing its words raised an error"
#: Advisory texts for a word, a read or a whole command nobody could place (GitHub #1075):
#: each names what was not judged and the one cause that fired.
_UNPLACED_WORD_REASON: Final[str] = "where `{word}` leads, because {why}"
_UNPLACED_READ_REASON: Final[str] = "what `{word}` reads, because {why}"
#: Advisory text for a bare protected name after such a move (GitHub #1184).
_NAME_AFTER_MOVE_REASON: Final[str] = (
    "whether `{word}` is a protected file, because {why}. With the folder written out "
    "in the command, it is judged"
)
_MOVE_COMPUTED: Final[str] = "it is read after a move only the running shell can place"
_MOVE_IN_SCRIPT: Final[str] = "it is read after `{path}`, a script that changes directory"
_UNPLACED_COMMAND_REASON: Final[str] = "where the words of this command lead, because {why}"
_UNSEEN_STDIN_REASON: Final[str] = (
    "the text of `{path}`: the command runs text the guard did not see, because {why}"
)
#: What is said of a new script whose text names a protected path (GitHub #1084).
_RUN_SCRIPT_REASON: Final[str] = (
    "whether `{path}` should run: git does not track this script, and its text holds `{token}`, "
    "which this guard refuses in a command"
)
#: The most a script run by path may hold to be judged: a new helper is small.
_RUN_SCRIPT_MAX_CHARS: Final[int] = 64 * 1024
#: Where a script is taken to start when only its own moves are asked for.
_SCRIPT_START_FOLDER: Final[str] = "/"
#: A command with none of these runs no script by path.
_MAY_RUN_SCRIPT: Final[re.Pattern[str]] = re.compile(r"/|sh\b|\bsource\b|(?:^|[\s;&|(])\.\s")
#: What `git ls-files --error-unmatch` exits with for a file it does not track.
_GIT_UNTRACKED: Final[int] = 1
#: How long the scan of one script fed to an interpreter may take, inside the guard's budget.
REDIRECTED_SCRIPT_DEADLINE_SECONDS: Final[float] = sfm.SCAN_DEADLINE_SECONDS / 2
_NO_INDEX_REASON: Final[str] = (
    "a recursive search, directory read or wildcard path was not checked, because the "
    "index of protected files is not available yet (the daemon has just started, or the "
    "project is not a git repository)"
)
#: A command with none of these has no glob for the index to judge: ``$'...'`` can spell one.
_MAY_GLOB: Final[re.Pattern[str]] = re.compile(r"[*?\[]|\$'")


def _unseen_stdin(path: str, why: str) -> tuple[str, str, str]:
    """The advisory for a script fed to an interpreter that was not judged in full."""
    reason = _UNSEEN_STDIN_REASON.format(path=_quoted(path), why=why)
    return (_NOT_JUDGED_PATTERN, reason, _ADVISORY_ROUTE)


def _is_untracked(path: str) -> bool:
    """Whether git says it does not track the file at ``path`` (no repository says nothing)."""
    folder, name = os.path.split(path)
    listed = run_git(Path(folder), "--literal-pathspecs", "ls-files", "--error-unmatch", "--", name)
    return listed.returncode == _GIT_UNTRACKED


def _reach_finding(reached: recursive_search.Reach) -> tuple[str, str, str]:
    """The finding for a recursive read that reached a protected file, or could not be followed."""
    if reached.led_by:
        reason = _UNPLACED_MOVE_REASON.format(statement=_quoted(reached.led_by))
        return (_NOT_JUDGED_PATTERN, reason, _ADVISORY_ROUTE)
    route = _SEARCH_LINK_ROUTE if reached.through_link else _SEARCH_ROUTE
    return (reached.pattern, reached.root, route)


#: The MESSAGE words this guard stops counting as mentions (Plan 00651 P2): text
#: posted to a teamchat verb on stdin, a git message, a gh body. Printed text
#: (`echo`, `printf` to anything else) and search patterns stay mentions.
_RELAXED_MESSAGE_KINDS: Final[frozenset[str]] = frozenset(
    {WHY_TEAMCHAT_STDIN, WHY_GIT_MESSAGE, WHY_GH_BODY}
)


#: The kind that is posted to a sink that cannot run it, safe whatever else is piped.
_POSTED_KINDS: Final[frozenset[str]] = frozenset({WHY_TEAMCHAT_STDIN})


def _judged_bash_command(command: str) -> str:
    """The Bash command text the guard judges: quoted bodies only a text reader reads, blanked.

    One source for the decision and for the deny reason's cause (review 2 F4 c).
    A whole command that is one teamchat message-verb statement fed on stdin is
    judged as its teamchat words alone: the message is posted, never opened or
    run (Ledger 00474 N744, N760; :mod:`utils.message_sink` holds the grammar).
    """
    sink = message_sink_view(command)
    if sink is not None:
        return sink
    # GitHub #842: a heredoc that expands nothing is text, whichever way it is spelled.
    command = with_stored_heredocs_quoted(with_plain_heredocs_quoted(command))
    command = with_kept_heredocs_as_values(command)
    # GitHub #1163, #842: a star in a comment is expanded nowhere, a quote opens no string.
    command = with_plain_comments(command)
    # GitHub #1211: so is a star in a row that a loop keeps as text.
    command = row_globs_blanked(command)
    # GitHub #1212: a type name with empty braces that is only printed names no file.
    command = braced_names_blanked(command)
    # A stored (git, gh) message can be read back by a later pipe and run, so
    # those kinds relax only when every piped stage of the command is a receiver.
    kinds = _RELAXED_MESSAGE_KINDS if every_pipe_stage_is_receiver(command) else _POSTED_KINDS
    return strip_quoted_heredoc_bodies(
        without_message_text(command, reasons=kinds), text_readers_only=True
    )


def _class_line(pattern: str, patterns: tuple[str, ...]) -> str:
    """The deny line naming ``pattern``'s class and its place in the list, never the glob (N757 c)."""
    cls = sfm.DEFAULT_PATTERN_CLASSES.get(pattern, sfm.CONFIGURED_PATTERN_CLASS)
    number = patterns.index(pattern) + 1 if pattern in patterns else len(patterns)
    return _CLASS_LINE.format(cls=cls, number=number, total=len(patterns))


def _token_position(haystack: str, token: str, *, any_shell: bool = False) -> str:
    """``line L, column C`` of ``token``'s first occurrence in ``haystack`` (1-based).

    A token the scan decoded (quotes removed, an escape resolved) may not occur
    as written; that is said instead of a position that would be wrong. A glob
    token is placed at its first occurrence whose glob characters bash expands,
    not at a literal one (``$?``, a quoted ``?``) before it (GitHub #938).
    ``any_shell`` says the text was judged as one any shell may run.
    """
    judged = marked_for_an_unknown_shell(haystack) if any_shell else haystack
    added = len(judged) - len(haystack)
    at = sfm.unexpanded_globs_masked(judged).find(token, added) - added
    if at < 0:
        at = haystack.find(token)
    if at < 0:
        return _UNPLACED_TOKEN
    return _position_at(haystack, at)


def _position_at(haystack: str, at: int) -> str:
    """``line L, column C`` of offset ``at`` in ``haystack`` (1-based)."""
    line = haystack.count("\n", 0, at) + 1
    column = at - (haystack.rfind("\n", 0, at) + 1) + 1
    return f"line {line}, column {column}"


def _linked_cwd(cwd: str | None) -> str:
    """``cwd`` when it is absolute and passes through a link, else ``""``."""
    if not cwd or not Path(cwd).is_absolute():
        return ""
    return cwd if os.path.realpath(cwd) != os.path.normpath(cwd) else ""


_ADVISORY_HEADLINE: Final[str] = (
    "secret_file_guard could NOT fully judge this call, so it was ALLOWED. "
    "No protected path was found by the checks that did run."
)

_ADVISORY_CLOSING: Final[str] = (
    "A deny here would depend on something the guard cannot see, so it does not "
    "guess. The commit gate still blocks secrets from reaching git. If this call "
    "reads a protected file, that is yours to prevent: the contents must never "
    "enter context by any route."
)


_HANDED_TEXT_NOTE: Final[str] = (
    "a quoted text that the script hands to its own function, because no protected file fits it "
    "now; one that is made later is not seen when the script runs"
)

#: Said of a script whose full scan gave up, once its plain names were judged.
_NAMES_CHECKED: Final[str] = (
    "The protected names written out in the text this call puts in were still judged, "
    "and none was refused."
)

_NOT_A_BREAK: Final = re.compile(r"[^\n]")


def _is_authored_write(hook_input: dict[str, Any]) -> bool:
    """True for a Write or Edit: a call the guard warns about, never denies, when it gives up."""
    return hook_input.get(HookInputField.TOOL_NAME) in (ToolName.WRITE, ToolName.EDIT)


def _lines_of(script: str) -> Counter[Line]:
    """How often each line of ``script`` stands in it: see :func:`_lines_in_order`."""
    return Counter(_lines_in_order(script))


def _without_texts(script: str) -> str:
    """``script`` with quoted text and here-documents blanked, of the same length."""
    code = script
    for heredoc in scan_heredocs(script).heredocs:
        start, body = heredoc.body_start, heredoc.body(script)
        code = code[:start] + _NOT_A_BREAK.sub(" ", body) + code[start + len(body) :]
    return mask_quoted(code, keep_double=False)


def _lines_in_order(script: str) -> list[Line]:
    """Each line of ``script`` that is not empty, without the blanks around it.

    With each line goes what of it stands in no quoted text and no here-document, so a line
    that moves out of such a text, and is a command from then on, is another line. A line that
    a backslash joins to the next one is one line with it, so either of them alone is another.
    """
    code = _without_texts(script)
    lines: list[Line] = []
    start = 0
    joined: list[tuple[str, str]] = []
    for line in script.split("\n"):
        end = start + len(line)
        joined.append((line.strip(), code[start:end].strip()))
        start = end + 1
        # The masked text holds no line break behind a backslash that joins two lines.
        goes_on = line.endswith("\\") and code[end : end + 1] not in ("", "\n")
        if goes_on and not joined[0][0].startswith("#"):
            continue
        text, commands = (" ".join(parts).strip() for parts in zip(*joined, strict=True))
        if text:
            lines.append((text, commands))
        joined = []
    return lines


#: What an added line may do beside lines that are only carried along: test, print, leave.
_CHECKS_OR_PRINTS: Final = frozenset(
    {
        *("[[", "[", "test", "echo", "printf", ":", "true", "false"),
        *("return", "exit", "break", "continue"),
    }
)
#: What stands before a check in a block; a block runs nothing by itself.
_BLOCK_WORDS: Final = frozenset({"if", "elif", "then", "else", "fi", "!"})
_PRINTF: Final = "printf"
#: A ``printf`` whose first word is its format, so no option that sets a variable.
_PRINTS_A_FORMAT: Final = re.compile(r"['\"]?[^-$'\"\\]")
_GIVES_A_CHECK_A_MEANING: Final = re.compile(
    r"\b(?:test|echo|printf|true|false|return|exit|break|continue)\s*\(\s*\)"
    r"|\bfunction\s+(?:test|echo|printf|true|false|return|exit|break|continue)\b|\balias\b"
)
#: The comment at the end of a line; one that holds a quote may be part of a text.
_LAST_COMMENT: Final = re.compile(r"\s#[^'\"]*\Z")
_TO_STANDARD_ERROR: Final = re.compile(r"(?<!\S)>&2(?!\S)|(?<!\S)>&2(?=;)")
#: What gives a variable a value inside a check, in double quotes as well.
_SETS_A_VALUE: Final = re.compile(
    r"\$\{[^}]*(?:=|\+\+|--|@P\})|\$\[|\w\[[^\]]*(?:=|\+\+|--)"
    r"|(?:=|\+\+|--).*\s-(?:eq|ne|lt|le|gt|ge)\b|\s-(?:eq|ne|lt|le|gt|ge)\b.*(?:=|\+\+|--)"
)
#: What computes, hands on or groups: none of it is a plain check.
_MORE_THAN_A_CHECK: Final = re.compile(r"[`<>()]|(?<!\|)\|(?!\|)|(?<!&)&(?!&)|\\\Z")
_COMMAND_ENDS: Final = ("&&", "||", ";")


def _only_checks_or_prints(
    line: str, commands: str, printing: frozenset[str] = frozenset()
) -> bool:
    """Whether an added shell ``line`` sets nothing, reads no file and starts no program.

    ``commands`` is what of it stands in no quoted text and no here-document, and ``printing``
    names the functions of the script that do no more than such a line.
    """
    if commands.startswith("#"):
        return True
    plain = _TO_STANDARD_ERROR.sub(lambda found: " " * len(found[0]), line)
    if not commands or "$(" in line or "`" in line or _SETS_A_VALUE.search(line) is not None:
        return False
    if _MORE_THAN_A_CHECK.search(_TO_STANDARD_ERROR.sub("", commands)) is not None:
        return False
    depth = 0
    for start, end in split_unquoted_spans(plain, _COMMAND_ENDS):
        words = plain[start:end].split()
        if words[:1] == ["{"]:
            depth += 1
            words = words[1:]
        elif words == ["}"]:
            depth -= 1
            words = []
        while words and words[0] in _BLOCK_WORDS:
            words = words[1:]
        if depth < 0 or (words and words[0] not in _CHECKS_OR_PRINTS | printing):
            return False
        if words[:1] == [_PRINTF] and not _PRINTS_A_FORMAT.match("".join(words[1:2])):
            return False
    return depth == 0


def _printing_functions(before: str, edited: list[Line]) -> frozenset[str]:
    """The functions an Edit leaves as they were, whose every line only checks or prints."""
    stood = function_bodies(_lines_in_order(before))
    return frozenset(
        name
        for name, body in function_bodies(edited).items()
        if stood.get(name) == body
        and all(_only_checks_or_prints(*line) for line in body if line[0])
    )


def _adds_only_checks(before: str, edited: str) -> bool:
    """Whether the lines that ``edited`` adds or puts in front of others only check or print."""
    stood, lines = _lines_in_order(before), _lines_in_order(edited)
    added = lines_added_beside(stood, lines)
    if added is None:
        return False
    moved = checks_moved_in_front(stood, lines)
    if moved is None:
        return False
    judged = added | moved
    if not judged:
        return True
    commands = "\n".join(
        _LAST_COMMENT.sub("", line) for line, code in lines if not code.startswith("#")
    )
    if added and _GIVES_A_CHECK_A_MEANING.search(commands) is not None:
        return False
    if all(_only_checks_or_prints(*line) for line in judged):
        return True
    printing = _printing_functions(before, lines)
    return all(_only_checks_or_prints(*line, printing) for line in judged)


class _ChangedLines(NamedTuple):
    """The command lines of a script that an Edit makes, puts in and takes out."""

    #: Lines that stood in the script as well, but were text: in a here-document or in quotes,
    #: or joined to another line by a backslash.
    read_anew: str
    put_in: str
    taken_out: str


def _changed_lines(before: str, edited: str) -> _ChangedLines:
    """The lines that differ between a shell script ``before`` an Edit and as ``edited``."""
    # A quote in a comment opens no string, so it moves no line below it into one.
    before, edited = with_plain_comments(before), with_plain_comments(edited)
    old, new = _lines_of(before), _lines_of(edited)
    stood = {line.strip() for line in before.split("\n")}
    added = [text for text, commands in new - old if commands]
    return _ChangedLines(
        read_anew="\n".join(text for text in added if text in stood),
        put_in="\n".join(text for text in added if text not in stood),
        taken_out="\n".join(text for text, commands in old - new if commands),
    )


def _script_not_judged(reason: str, *, names_checked: bool) -> str:
    """What a Write/Edit of a script left unjudged when its scan gave up (GitHub #516)."""
    names = f"{_NAMES_CHECKED} " if names_checked else ""
    return (
        f"this script's path and content, because {reason}. {names}The content of a script is "
        "not judged again when it runs, so read it before running it; splitting it into "
        "smaller files lets the guard judge each in full"
    )


def _identifier_not_fully_judged(identifiers: list[str]) -> tuple[str, str, str] | None:
    """The advisory for dotted identifiers let through while the protected-file index was unavailable.

    None when there is none. Only the edited file's directory, the cwd and the
    project root were checked for a file of that name (GitHub #969).
    """
    if not identifiers:
        return None
    return (
        _NOT_JUDGED_PATTERN,
        "a dotted identifier in source, because the index of protected files was not "
        "available, so only the edited file's directory, the cwd and the project root "
        "were checked for a file of that name",
        _ADVISORY_ROUTE,
    )


def _rules_by_route() -> dict[str, Rule]:
    """The three rules, built per call so the wrapper name follows the install mode.

    Not a module constant: the install mode is only known once ProjectContext is
    initialised, which is after this module is imported.
    """
    fix = _fix()
    verbose = _verbose()
    return {
        "read": Rule(
            rule_id=RuleID.SECRET_READ,
            blocked="Read/Write/Edit/NotebookEdit/Grep targeting a protected path",
            why=_WHY,
            fix=fix,
            verbose=verbose,
        ),
        "bash": Rule(
            rule_id=RuleID.SECRET_BASH_MENTION,
            blocked="a Bash command whose text mentions a protected path",
            why=_WHY,
            fix=fix,
            verbose=verbose,
        ),
        "script": Rule(
            rule_id=RuleID.SECRET_SCRIPT_AUTHOR,
            blocked="a script authored via Write/Edit whose content references a protected path",
            why=_WHY,
            fix=fix,
            verbose=verbose,
        ),
    }


# Routes whose deny message names the matched token (Plan 00356). Both scan a
# HAYSTACK the caller supplied -- a whole command line, a whole authored file
# -- so the offending word is not otherwise identifiable. The `read` route is
# excluded: its token is the caller's single path argument (nothing to
# locate), and a directory-rooted Grep reaches it carrying a protected
# filename the index DISCOVERED rather than one the caller typed.
#: A Code Mode script naming a protected path (GitHub #913): the `read` rule,
#: since the script's file API reads with no Read event of its own, but a
#: haystack like `script`, so the matched word is named.
_REPL_ROUTE: Final[str] = "repl"
_TOKEN_ECHO_ROUTES: Final[frozenset[str]] = frozenset({"bash", "script", _REPL_ROUTE})
#: The routes denied under the `read` rule beside `read` itself.
_READ_RULE_ROUTES: Final[frozenset[str]] = _SEARCH_ROUTES | {_REPL_ROUTE}
#: A Code Mode script is JavaScript: the name its shell-executing calls are read by.
_REPL_LANGUAGE_PATH: Final[str] = "code-mode-script.js"
_REPL_CAUSE: Final[str] = (
    "Code Mode: this script names a protected path in its text. A Code Mode script's own "
    "file API reads with no Read event of its own, so the script is judged by its text, "
    "as a Read of that path is. A path computed at run time (variables, function results) "
    "is not judged."
)

_FIELD_FILE_PATH: Final[str] = "file_path"
_FIELD_NOTEBOOK_PATH: Final[str] = "notebook_path"
_FIELD_PATH: Final[str] = "path"
_FIELD_COMMAND: Final[str] = "command"
_FIELD_CONTENT: Final[str] = "content"
_FIELD_NEW_STRING: Final[str] = "new_string"
_FIELD_OLD_STRING: Final[str] = "old_string"
_FIELD_REPLACE_ALL: Final[str] = "replace_all"
#: The script of a Code Mode ``REPL`` call.
_FIELD_CODE: Final[str] = "code"

# Tools whose single path argument is checked directly. `Glob` is deliberately
# absent (Plan 00650 Task 2.3): it returns file NAMES, never content, and this
# guard protects contents only -- presence stays available by design (see
# get_claude_md), so listing a protected name is not a read.
_PATH_FIELD_BY_TOOL: Final[dict[str, str]] = {
    ToolName.READ: _FIELD_FILE_PATH,
    ToolName.WRITE: _FIELD_FILE_PATH,
    ToolName.EDIT: _FIELD_FILE_PATH,
    ToolName.NOTEBOOK_EDIT: _FIELD_NOTEBOOK_PATH,
    ToolName.GREP: _FIELD_PATH,
}

# Task 4.3 content scan is scoped to SCRIPT-LIKE files: a script referencing a
# protected path is the write-then-execute route; markdown/prose legitimately
# NAMES protected files (this plan's own docs do) and must stay writable.
_SCRIPT_EXTENSIONS: Final[tuple[str, ...]] = (
    ".sh",
    ".bash",
    ".py",
    ".rb",
    ".pl",
    ".php",
    ".js",
    ".mjs",
    ".ts",
    ".go",
    ".rs",
    ".java",
    # Plan 00483 owner ruling A4 (N75): launcher-bearing extensions, one list.
    ".pyw",
    ".pm",
    ".cjs",
    ".mts",
    ".tsx",
    ".kt",
    ".swift",
    ".ps1",
)

# n466-n24 review 4, review 5 MAJOR-2: the SUBSET of `_SCRIPT_EXTENSIONS`
# whose content IS shell text a shell will actually expand when the script
# runs (`bash deploy.sh`) -- these get `context="bash"` (the AGGRESSIVE
# glob-shaped heuristics), not `context="content"`. A `.py`/`.js`/`.rb` file
# is source in some OTHER language; nothing here glob-expands its text the
# way a shell would, so it stays scanned literal-only.
_BASH_EXTENSION: Final[str] = ".bash"
_SHELL_SCRIPT_EXTENSIONS: Final[tuple[str, ...]] = (".sh", _BASH_EXTENSION)

# review 5 MAJOR-2 (further scoping): shell text also shows up with no
# `.sh`/`.bash` extension at all -- a Makefile recipe line, a CI workflow's
# `run:` step, an extensionless script a shebang alone identifies. Each of
# these routes gets `context="bash"` too, and -- for Makefile/CI YAML, which
# `_SCRIPT_EXTENSIONS` does not otherwise recognise as script-like -- also
# widens the initial "is this worth scanning at all" gate below. Scanning the
# WHOLE file rather than isolating just the recipe/`run:` lines is a
# deliberate simplification: this guard's failure mode is "scans a bit too
# much of a YAML/Makefile", never "misses a shell word in it".
_CI_YAML_EXTENSIONS: Final[tuple[str, ...]] = (".yml", ".yaml")
_CI_YAML_BASENAMES: Final[frozenset[str]] = frozenset({".gitlab-ci.yml", ".gitlab-ci.yaml"})
_CI_YAML_DIR_MARKER: Final[str] = "/.github/workflows/"
# N275: a workflow's `${{ ... }}` is a GitHub Actions expression the runner
# substitutes BEFORE any shell sees the step -- it is not shell `${...}`, and
# the shell reader cannot place its doubled braces. It is swapped for an
# inert word so the `run:` text around it is still scanned as shell.
_GITHUB_EXPRESSION_RE: Final[re.Pattern[str]] = re.compile(r"\$\{\{.*?\}\}", re.DOTALL)
_GITHUB_EXPRESSION_PLACEHOLDER: Final[str] = "GITHUB_EXPRESSION"
_SHEBANG_SHELL_RE: Final[re.Pattern[str]] = re.compile(
    r"^#!\s*\S*/(?:env\s+)?(?:sh|bash|zsh|dash|ksh|ash)\b"
)
#: GitHub #394: extensions naming prose or data; a shebang there does not make a script.
#: Every other extension (`.command`, `.run`, `.sh.j2`) may carry a shell script.
_SHEBANG_PROSE_EXTENSIONS: Final[frozenset[str]] = frozenset(
    {".txt", ".md", ".json", ".yml", ".yaml"}
)


def _path_basename(path: str) -> str:
    """The final path component, independent of the caller's path separator style."""
    return path.rsplit("/", 1)[-1]


def _is_ci_yaml_path(path: str) -> bool:
    if not any(path.endswith(extension) for extension in _CI_YAML_EXTENSIONS):
        return False
    basename = _path_basename(path)
    if basename in _CI_YAML_BASENAMES:
        return True
    return _CI_YAML_DIR_MARKER in path or path.startswith(".github/workflows/")


def _has_shell_shebang(content: str) -> bool:
    """Does the content's first line name a shell interpreter?

    Identifies an extensionless shell script (`install`, `configure`,
    conventionally shebang-only, no `.sh`) that `_SCRIPT_EXTENSIONS` alone
    would never recognise as script-like at all.
    """
    first_line = content.splitlines()[0] if content else ""
    return bool(_SHEBANG_SHELL_RE.match(first_line.strip()))


def _authored_text(tool_input: dict[str, Any]) -> str:
    """The text a Write puts down, or that an Edit puts in."""
    return str(tool_input.get(_FIELD_CONTENT, "") or tool_input.get(_FIELD_NEW_STRING, ""))


def _is_read_by_a_shell(path: str, content: str) -> bool:
    """Whether a shell expands the text of the file at ``path`` once it runs.

    A shell script by its ending or its first line, a makefile or a CI workflow.
    """
    return (
        path.endswith(_SHELL_SCRIPT_EXTENSIONS)
        or is_makefile_path(path)
        or _is_ci_yaml_path(path)
        or (_may_be_shebang_script(path) and _has_shell_shebang(content))
    )


def _may_be_shebang_script(path: str) -> bool:
    """Can ``path`` be a script its shebang identifies: any extension but a prose or data one?

    GitHub #394: a `.txt` or `.md` led by a shebang is prose or data, judged
    like the same file without it. Only the named set is skipped, so a shell
    script under an extension no list names (`run.command`) is still scanned.
    """
    extension = Path(_path_basename(path)).suffix.lower()
    return extension not in _SHEBANG_PROSE_EXTENSIONS


# review 6 item 3: a `.py`/`.rb`/`.php`/`.pl`/`.js`/`.mjs`/`.ts` file is not
# itself shell text -- the whole-file scan above rightly keeps it
# `context="content"` -- but a STRING it hands to a shell at runtime
# (`os.system`, backticks, `child_process.exec`) is executed just as surely
# as a `.sh` file's own body. Those call-site string arguments are extracted
# and scanned separately with `context="bash"`; everything else in the file
# (an ordinary string literal such as `pattern = 'prod.vault-passw*rd'`)
# stays under the literal-only scan.
#
# This is regex pattern-matching on known call shapes, not a parser -- the
# same honest limit `security_antipattern`'s docstring states for its own
# construct list. A bounded window after the call site stands in for real
# argument-span/paren matching.
_SHELL_EXEC_CALL_SPAN: Final[int] = 500
_MAX_SHELL_EXEC_LITERALS: Final[int] = 64
# Review 7 (read-only finding): matches `shell_expansion._SHELL_INTERPRETER_
# BASENAMES`'s fuller set, not just the original six -- a Go/Rust/Java
# first-literal check for `mksh`/`csh`/`tcsh`/`fish`/the restricted-shell
# names previously missed them entirely.
_SHELL_INTERPRETER_NAMES: Final[frozenset[str]] = frozenset(
    {
        "sh",
        "bash",
        "zsh",
        "dash",
        "ksh",
        "ash",
        "mksh",
        "csh",
        "tcsh",
        "fish",
        "rbash",
        "yash",
        "posh",
        "pdksh",
    }
)


def _first_literal_is_shell_interpreter(span_literals: list[str]) -> bool:
    """True when ``span_literals[0]`` (already extracted from a call span)
    names a shell interpreter -- basename-stripped, so an ABSOLUTE
    interpreter path (``/bin/bash``) is recognised too (review 7,
    read-only finding: the Go/Rust/Java first-literal check compared the
    raw string with no basename strip, unlike the Python path)."""
    if not span_literals:
        return False
    basename = span_literals[0].rsplit("/", 1)[-1]
    return basename in _SHELL_INTERPRETER_NAMES


_QUOTE_CHARACTERS: Final[tuple[str, ...]] = ("'", '"')
_ESCAPE_CHARACTER: Final[str] = "\\"


def _closing_quote_ends(text: str, quote: str) -> list[int | None]:
    """For each index, one past the quote that closes a body read from there, else None.

    A body reads a backslash and the character after it as one escape, and falls back
    to the backslash alone when no closing quote follows that reading; a quote it meets
    otherwise closes it. Filled right to left, so each index is decided once. The two
    padding slots past the end stay None, so a trailing backslash is read as itself.
    """
    ends: list[int | None] = [None] * (len(text) + 2)
    for index in range(len(text) - 1, -1, -1):
        char = text[index]
        if char == quote:
            ends[index] = index + 1
        elif char == _ESCAPE_CHARACTER and ends[index + 2] is not None:
            ends[index] = ends[index + 2]
        else:
            ends[index] = ends[index + 1]
    return ends


def _quoted_string_bodies(text: str) -> Iterator[str]:
    """Each single- or double-quoted string's body in ``text``, left to right, never overlapping.

    Linear in ``len(text)``: the closing position for every start is computed once per
    quote character, never by backtracking.
    """
    ends = {quote: _closing_quote_ends(text, quote) for quote in _QUOTE_CHARACTERS}
    position = 0
    while position < len(text):
        quote_ends = ends.get(text[position])
        end = None if quote_ends is None else quote_ends[position + 1]
        if end is None:
            position += 1
            continue
        yield text[position + 1 : end - 1]
        position = end


_BACKTICK_STRING_RE: Final[re.Pattern[str]] = re.compile(r"`((?:\\.|[^`\\])*)`", re.DOTALL)
_PERCENT_LITERAL_DELIMITERS: Final[dict[str, str]] = {
    "{": "}",
    "(": ")",
    "[": "]",
    "/": "/",
    "|": "|",
    "!": "!",
}

_PYTHON_SHELL_CALL_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:os\.system|os\.popen|subprocess\.\w+|commands\.\w+)\s*\("
)
# Review 7 follow-up (team-lead): the regex fallback's alias resolution --
# a best-effort, line-based scan, not a parser, but reaching the SAME
# local-name -> (module, attr) mapping `_PythonImportAliases` builds from
# the AST, for the two modules this route's calls ever come from.
_PY_MODULE_ALIAS_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*import\s+(os|subprocess)\s+as\s+(\w+)", re.MULTILINE
)
_PY_FROM_IMPORT_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*from\s+(os|subprocess)\s+import\s+(.+)$", re.MULTILINE
)
_PY_FROM_IMPORT_NAME_RE: Final[re.Pattern[str]] = re.compile(r"(\w+)(?:\s+as\s+(\w+))?")
#: `shell=True`/`shell = True`/`shell\n=\nTrue` -- any whitespace around
#: `=`, matching what `ast` already normalises away for the AST path.
_PY_SHELL_TRUE_RE: Final[re.Pattern[str]] = re.compile(r"\bshell\s*=\s*True\b")


def _python_regex_fallback_aliases(content: str) -> dict[str, tuple[str, str]]:
    """Best-effort ``local name -> (module, attr)`` alias map for the regex
    fallback, mirroring :class:`_PythonImportAliases`'s AST-built one --
    line-based regex scanning, since ``content`` is (by construction) not
    standalone-parseable here. Only ``os``/``subprocess`` attributes are
    tracked, since those are the only modules :func:`_python_call_is_shell_
    exec` ever recognises.
    """
    aliases: dict[str, tuple[str, str]] = {}
    for match in _PY_FROM_IMPORT_RE.finditer(content):
        module = match.group(1)
        for name_match in _PY_FROM_IMPORT_NAME_RE.finditer(match.group(2)):
            attr = name_match.group(1)
            local = name_match.group(2) or attr
            aliases[local] = (module, attr)
    return aliases


def _python_regex_fallback_module_aliases(content: str) -> dict[str, str]:
    """Best-effort ``local module alias -> real module name`` map for the
    regex fallback (``import subprocess as sp``)."""
    return {alias: module for module, alias in _PY_MODULE_ALIAS_RE.findall(content)}


# Review 7 MINOR-2: the paren-free form (`system 'x'`, idiomatic Ruby) is
# matched too, the same optional-paren shape Perl's `system` already uses
# -- `_call_span` is a bounded text window, not a real paren matcher, so it
# works identically whether or not `(` was actually present.
_RUBY_SHELL_CALL_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:system|exec)\s*\(?")
_PHP_SHELL_CALL_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:shell_exec|exec|system)\s*\(")
_PERL_SHELL_CALL_RE: Final[re.Pattern[str]] = re.compile(r"\bsystem\b\s*\(?")
_NODE_SHELL_CALL_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:child_process\.)?(?:exec|execSync)\s*\("
)
# review 6 minor-2: Open3 (any capture*/popen* entry point) and IO.popen,
# alongside Ruby's pre-existing bare system/exec.
_RUBY_OPEN3_CALL_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:IO\.popen|Open3\.\w+)\s*\(")
# proc_open, alongside PHP's pre-existing shell_exec/exec/system.
_PHP_PROC_OPEN_CALL_RE: Final[re.Pattern[str]] = re.compile(r"\bproc_open\s*\(")
# `spawn(...)`/`child_process.spawn(...)` -- only reaches a shell with a
# `{shell: ...}` option truthy, checked separately in
# `_node_shell_exec_literals`.
_NODE_SPAWN_CALL_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:child_process\.)?spawn\s*\(")
_NODE_SPAWN_SHELL_OPTION_RE: Final[re.Pattern[str]] = re.compile(r"shell\s*:\s*(?:true|['\"])")

# review 6 minor-2: Go's `exec.Command(interpreter, "-c", code)`.
_GO_EXEC_COMMAND_RE: Final[re.Pattern[str]] = re.compile(r"\bexec\.Command\s*\(")
# Rust's `Command::new(interpreter).arg("-c").arg(code)` builder chain.
_RUST_COMMAND_NEW_RE: Final[re.Pattern[str]] = re.compile(r"\bCommand::new\s*\(")
# Java's `new ProcessBuilder(interpreter, "-c", code)`. `Runtime.<...>().
# EXEC(...)` (the OTHER Java shell-exec call shape) is handled by
# `_java_runtime_exec_literals` below, built without a static regex, so the
# bare code-exec call shape never appears contiguous in this source file.
_JAVA_PROCESS_BUILDER_RE: Final[re.Pattern[str]] = re.compile(r"\bnew\s+ProcessBuilder\s*\(")
_JAVA_RUNTIME_CALL_RE: Final[re.Pattern[str]] = re.compile(r"\bRuntime\.\w+\(\)\s*\.\s*(\w+)\s*\(")
_JAVA_RUNTIME_EXEC_METHOD_NAME: Final[str] = "exe" + "c"


def _decode_simple_escapes(text: str) -> str:
    """Undo the three backslash escapes that would otherwise leave a stray
    backslash in a regex-extracted literal (a doubled backslash, an escaped
    single quote, an escaped double quote).

    This scan is a glob heuristic, not a language-accurate interpreter --
    anything else is left exactly as written rather than risked on a wrong
    per-language decode.
    """
    return text.replace("\\\\", "\\").replace("\\'", "'").replace('\\"', '"')


def _call_span(content: str, call_open: int) -> str:
    """A bounded window of text following a call site's opening delimiter,
    standing in for its argument list without a real parenthesis matcher."""
    return content[call_open : call_open + _SHELL_EXEC_CALL_SPAN]


def _quoted_literals_in_span(span: str, *, limit: int) -> list[str]:
    """Every quoted-string literal inside ``span``, decoded, capped at ``limit``."""
    literals: list[str] = []
    for body in _quoted_string_bodies(span):
        if len(literals) >= limit:
            break
        literals.append(_decode_simple_escapes(body))
    return literals


def _backtick_bodies(content: str, *, limit: int) -> list[str]:
    """Every backtick-delimited body in ``content`` (Ruby/PHP/Perl shell-out), capped."""
    bodies: list[str] = []
    for match in _BACKTICK_STRING_RE.finditer(content):
        if len(bodies) >= limit:
            break
        bodies.append(_decode_simple_escapes(match.group(1)))
    return bodies


def _percent_literal_bodies(content: str, prefix: str, *, limit: int) -> list[str]:
    """Every percent-literal body in ``content`` for the given prefix (Ruby's
    ``%x`` / Perl's ``qx`` shell-out literals), across all four bracket
    delimiter pairs those languages accept plus the bar/bang forms.
    """
    bodies: list[str] = []
    pattern = re.compile(re.escape(prefix) + r"([{(\[/|!])")
    for match in pattern.finditer(content):
        if len(bodies) >= limit:
            break
        closer = _PERCENT_LITERAL_DELIMITERS[match.group(1)]
        start = match.end()
        end = content.find(closer, start)
        if end == -1:
            continue
        bodies.append(content[start:end])
    return bodies


#: Python module attributes that always run a shell (``os.system``) or a
#: program directly (``os.exec*``/``os.spawn*`` replace/fork the process
#: image; included per review 6 minor-2 even though not every one of them
#: goes through a shell, since any of them handed a shell interpreter and
#: `-c` is functionally the same disclosure route).
_PY_OS_SHELL_ATTRS: Final[frozenset[str]] = frozenset({"system", "popen"})
_PY_OS_EXEC_SPAWN_PREFIXES: Final[tuple[str, ...]] = ("exec", "spawn", "posix_spawn")
#: Modules every one of whose calls runs its argument through a shell
#: (Python 2's `commands.getoutput`/`getstatusoutput`).
_PY_ALWAYS_SHELL_MODULES: Final[frozenset[str]] = frozenset({"commands"})
#: `asyncio` process entry points: `_shell` always runs a shell, `_exec`
#: does when its argv names one.
_PY_ASYNCIO_SHELL_ATTRS: Final[frozenset[str]] = frozenset({"create_subprocess_shell"})
_PY_ASYNCIO_EXEC_ATTRS: Final[frozenset[str]] = frozenset({"create_subprocess_exec"})
#: `subprocess.getoutput`/`getstatusoutput` (review 7 MINOR-1) always run
#: their argument through a shell -- unlike `run`/`call`/`check_call`/
#: `check_output`/`Popen`, they take no `shell=` keyword at all, so gating
#: them on `_python_call_has_shell_true` can never be True and they never
#: matched.
_PY_SUBPROCESS_ALWAYS_SHELL_FUNC_NAMES: Final[frozenset[str]] = frozenset(
    {"getoutput", "getstatusoutput"}
)


class _PythonImportAliases:
    """Resolves an ``ast.Call``'s callee to a canonical ``(module, attr)``,
    following ``import X as Y`` / ``from X import Y as Z`` aliases (review 6
    minor-2) -- without this, ``from os import system as s; s(cmd)`` is
    invisible to a regex keyed on the literal text ``os.system``.
    """

    def __init__(self) -> None:
        self._module_aliases: dict[str, str] = {}
        self._from_aliases: dict[str, tuple[str, str]] = {}

    def visit_import(self, node: ast.Import) -> None:
        for alias in node.names:
            self._module_aliases[alias.asname or alias.name] = alias.name

    def visit_import_from(self, node: ast.ImportFrom) -> None:
        if node.module is None:
            return
        for alias in node.names:
            self._from_aliases[alias.asname or alias.name] = (node.module, alias.name)

    def resolve_call(self, call: ast.Call) -> tuple[str, str] | None:
        func = call.func
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            module = self._module_aliases.get(func.value.id, func.value.id)
            return (module, func.attr)
        if isinstance(func, ast.Name):
            return self._from_aliases.get(func.id)
        return None


def _python_call_has_shell_true(call: ast.Call) -> bool:
    """``shell=True`` as a keyword argument -- ``ast`` already normalises
    away any spacing around the ``=``, which a regex has to special-case."""
    for keyword in call.keywords:
        if (
            keyword.arg == "shell"
            and isinstance(keyword.value, ast.Constant)
            and keyword.value.value is True
        ):
            return True
    return False


def _python_call_names_a_shell(call: ast.Call) -> bool:
    """True when an argument literally names a shell interpreter -- a bare
    string, or ANY element of a list/tuple argument -- the
    ``subprocess.run(["bash", "-c", cmd])`` shape that reaches a shell with
    no ``shell=True``, including behind a wrapper
    (``["env", "bash", "-c", cmd]``, Plan 00466 N101 D-RULE F4). An
    ABSOLUTE interpreter path (``/bin/bash``) is recognised by its basename
    (review 6 minor-2)."""
    for arg in call.args:
        candidates: list[ast.expr] = []
        if isinstance(arg, (ast.List, ast.Tuple)):
            candidates.extend(arg.elts)
        elif isinstance(arg, ast.Constant):
            candidates.append(arg)
        for candidate in candidates:
            if isinstance(candidate, ast.Constant) and isinstance(candidate.value, str):
                basename = candidate.value.rsplit("/", 1)[-1]
                if basename in _SHELL_INTERPRETER_NAMES:
                    return True
    return False


def _python_call_is_shell_exec(module: str, attr: str, call: ast.Call) -> bool:
    if module == "os" and attr in _PY_OS_SHELL_ATTRS:
        return True
    if module == "os" and any(attr.startswith(prefix) for prefix in _PY_OS_EXEC_SPAWN_PREFIXES):
        return True
    if module == "pty" and attr == "spawn":
        return True
    if module in _PY_ALWAYS_SHELL_MODULES:
        return True
    if module == "asyncio" and attr in _PY_ASYNCIO_SHELL_ATTRS:
        return True
    if module == "asyncio" and attr in _PY_ASYNCIO_EXEC_ATTRS:
        return _python_call_names_a_shell(call)
    if module == "subprocess" and attr in _PY_SUBPROCESS_ALWAYS_SHELL_FUNC_NAMES:
        return True
    if module == "subprocess":
        return _python_call_has_shell_true(call) or _python_call_names_a_shell(call)
    return False


def _collect_python_string_constants(node: ast.expr, out: list[str], *, limit: int) -> None:
    if len(out) >= limit:
        return
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        out.append(node.value)
        return
    if isinstance(node, ast.JoinedStr):
        # An f-string (review 7 MINOR-1): its CONSTANT parts (the literal
        # text between `{...}` placeholders) are collected the same way a
        # plain string literal is -- a protected mention can sit entirely
        # in the literal text even with no placeholder at all
        # (`f'cat ~/.ssh/id_rsa'`), and a mention split ACROSS a
        # placeholder boundary is an accepted residual (this cannot
        # resolve a placeholder's runtime value statically).
        parts = [value.value for value in node.values if isinstance(value, ast.Constant)]
        if parts:
            out.append("".join(str(part) for part in parts))
        return
    if isinstance(node, (ast.List, ast.Tuple)):
        for element in node.elts:
            if len(out) >= limit:
                return
            _collect_python_string_constants(element, out, limit=limit)


def _python_call_string_literals(call: ast.Call, *, limit: int) -> list[str]:
    literals: list[str] = []
    for arg in call.args:
        if len(literals) >= limit:
            break
        _collect_python_string_constants(arg, literals, limit=limit)
    for keyword in call.keywords:
        if len(literals) >= limit:
            break
        if keyword.value is not None:
            _collect_python_string_constants(keyword.value, literals, limit=limit)
    return literals[:limit]


def _added_text_in_file(before: str, tool_input: dict[str, Any]) -> str:
    """The text an Edit adds to the shell script ``before``, read as the file has it.

    Its comments are plain, and a row that a loop of the file keeps as text names no file
    (GitHub #1211).
    """
    old, new = str(tool_input[_FIELD_OLD_STRING]), str(tool_input[_FIELD_NEW_STRING])
    plain = row_globs_blanked(with_plain_comments(before.replace(old, new)))
    added: dict[str, None] = {}
    at = 0
    for kept in before.split(old)[:-1]:
        at += len(kept)
        added[plain[at : at + len(new)]] = None
        at += len(new)
    return "\n".join(added)


def _parse_python_fragment(content: str) -> ast.Module | None:
    """Parse ``content`` as standalone Python, trying two recovery shapes
    before giving up (review 7, read-only finding): the Edit route only
    ever scans `new_string`, an ADDED fragment that is routinely indented
    relative to its real surrounding file (an indented block body, a
    method) -- `ast.parse` rejects that outright with an
    ``IndentationError``, which is a `SyntaxError` subclass.

    1. As given.
    2. ``textwrap.dedent``-ed -- recovers the common case (a uniformly
       indented block pasted/edited without its enclosing `def`/`class`).
    3. Wrapped in a synthetic function body (``def _f():\\n<indented
       content>``) -- recovers a fragment whose OWN internal indentation
       is not uniform (e.g. contains a nested `if`), which dedent alone
       cannot fix, since it still needs a syntactically valid indented
       block to sit inside.

    ``None`` when none of the three parses, so the caller falls back to
    the (weaker) regex heuristic rather than under-detecting silently. Each
    failed attempt is logged (error_hiding N-item: no bare
    try/except/continue and no `return None` inside a handler), the last
    at warning level since it is the point the caller actually loses
    precision.
    """
    for attempt in (content, textwrap.dedent(content)):
        try:
            return ast.parse(attempt)
        except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
            log_and_continue(
                logger,
                exc,
                reason="this recovery shape does not parse, so the next recovery shape is tried; only when all fail does the regex fallback apply",
                level=logging.DEBUG,
            )
            continue
    wrapped = "def _f():\n" + textwrap.indent(content, "    ")
    tree: ast.Module | None = None
    try:
        tree = ast.parse(wrapped)
    except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
        log_and_continue(
            logger,
            exc,
            reason="the fragment is not parseable Python even after every recovery shape, so the guard falls back to its regex heuristic; detection continues, less precisely",
        )
        tree = None
    return tree


def _python_shell_exec_literals_ast(content: str) -> list[str] | None:
    """AST-based extraction (review 6 minor-2) -- ``None`` when ``content``
    is not parseable standalone Python even after
    :func:`_parse_python_fragment`'s recovery attempts, so the caller falls
    back to the regex heuristic rather than under-detecting a fragment
    ``ast.parse`` cannot handle on its own.
    """
    tree = _parse_python_fragment(content)
    if tree is None:
        return None
    aliases = _PythonImportAliases()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            aliases.visit_import(node)
        elif isinstance(node, ast.ImportFrom):
            aliases.visit_import_from(node)
    literals: list[str] = []
    for node in ast.walk(tree):
        if len(literals) >= _MAX_SHELL_EXEC_LITERALS:
            break
        if not isinstance(node, ast.Call):
            continue
        resolved = aliases.resolve_call(node)
        if resolved is None:
            continue
        module, attr = resolved
        if not _python_call_is_shell_exec(module, attr, node):
            continue
        literals.extend(
            _python_call_string_literals(node, limit=_MAX_SHELL_EXEC_LITERALS - len(literals))
        )
    return literals[:_MAX_SHELL_EXEC_LITERALS]


def _regex_fallback_call_counts(
    module: str, attr: str, span: str, span_literals: list[str]
) -> bool:
    """Review 7 follow-up: the regex fallback's gating, made equivalent to
    :func:`_python_call_is_shell_exec`'s AST gating for the two modules
    this route covers -- ``os.system``/``os.popen`` always count;
    ``subprocess.getoutput``/``getstatusoutput`` always count (MINOR-1:
    they take no ``shell=`` keyword at all); any other ``subprocess``
    attribute counts only with ``shell=True`` (any whitespace) or an argv
    literal naming a shell interpreter; every ``commands`` call counts.
    """
    if module == "os":
        return attr in ("system", "popen")
    if module in _PY_ALWAYS_SHELL_MODULES:
        return True
    if module == "subprocess":
        if attr in _PY_SUBPROCESS_ALWAYS_SHELL_FUNC_NAMES:
            return True
        names_a_shell = any(literal in _SHELL_INTERPRETER_NAMES for literal in span_literals)
        return bool(_PY_SHELL_TRUE_RE.search(span)) or names_a_shell
    return False


def _python_shell_exec_literals(content: str) -> list[str]:
    """String-literal arguments to a Python shell-executing call.

    AST-based (review 6 minor-2) when ``content`` parses as standalone
    Python (via :func:`_parse_python_fragment`'s dedent/function-wrap
    recovery too) -- handles from-imports and aliases, ``shell=True``
    regardless of spacing, absolute interpreter paths, ``asyncio.
    create_subprocess_shell``, ``os.exec*``/``os.spawn*`` and ``pty.spawn``.

    Falls back to a regex heuristic -- reached only for content genuinely
    unparseable even after recovery (e.g. a real unterminated string) --
    made equivalent to the AST path for what it DOES cover (review 7
    follow-up, team-lead): ``import X as Y``/``from os|subprocess import
    ... as ...`` aliases are resolved via a best-effort regex scan
    (:func:`_python_regex_fallback_aliases`/``_module_aliases``), and
    gating (:func:`_regex_fallback_call_counts`) matches the AST path's
    ``shell=True``-any-spacing and always-shell-function rules. Narrower
    than the AST path in ONE respect it does not attempt to close: it
    cannot fold adjacent string literals (`'a' 'b'`) the way the real
    Python parser does -- that needs an actual parser, not regex.
    """
    ast_literals = _python_shell_exec_literals_ast(content)
    if ast_literals is not None:
        return ast_literals

    module_aliases = _python_regex_fallback_module_aliases(content)
    from_aliases = _python_regex_fallback_aliases(content)

    candidates: list[tuple[int, str, str]] = []
    for match in _PYTHON_SHELL_CALL_RE.finditer(content):
        text = match.group(0)
        module = text.split(".", 1)[0]
        attr = text[len(module) + 1 : -1].strip()
        candidates.append((match.start(), module, attr))
    for alias, real_module in module_aliases.items():
        for match in re.finditer(rf"\b{re.escape(alias)}\.(\w+)\s*\(", content):
            attr = match.group(1)
            if real_module == "os" and attr not in ("system", "popen"):
                continue
            candidates.append((match.start(), real_module, attr))
    for local, (real_module, attr) in from_aliases.items():
        if real_module == "os" and attr not in ("system", "popen"):
            continue
        for match in re.finditer(rf"\b{re.escape(local)}\s*\(", content):
            candidates.append((match.start(), real_module, attr))
    candidates.sort(key=lambda item: item[0])

    literals: list[str] = []
    for start, module, attr in candidates:
        call_open = content.find("(", start)
        if call_open == -1:
            continue
        span = _call_span(content, call_open + 1)
        span_literals = _quoted_literals_in_span(span, limit=_MAX_SHELL_EXEC_LITERALS)
        if not _regex_fallback_call_counts(module, attr, span, span_literals):
            continue
        literals.extend(span_literals)
        if len(literals) >= _MAX_SHELL_EXEC_LITERALS:
            break
    return literals[:_MAX_SHELL_EXEC_LITERALS]


def _ruby_shell_exec_literals(content: str) -> list[str]:
    """String-literal arguments to a Ruby shell-executing construct:
    backticks, a percent-x literal, a bare ``system``/``exec`` call, or
    ``IO.popen``/``Open3.*`` (review 6 minor-2)."""
    literals = _backtick_bodies(content, limit=_MAX_SHELL_EXEC_LITERALS)
    literals.extend(_percent_literal_bodies(content, "%x", limit=_MAX_SHELL_EXEC_LITERALS))
    for pattern in (_RUBY_SHELL_CALL_RE, _RUBY_OPEN3_CALL_RE):
        for match in pattern.finditer(content):
            span = _call_span(content, match.end())
            literals.extend(_quoted_literals_in_span(span, limit=_MAX_SHELL_EXEC_LITERALS))
    return literals[:_MAX_SHELL_EXEC_LITERALS]


def _php_shell_exec_literals(content: str) -> list[str]:
    """String-literal arguments to a PHP shell-executing construct:
    backticks, or a bare ``shell_exec``/``exec``/``system``/``proc_open``
    call (review 6 minor-2)."""
    literals = _backtick_bodies(content, limit=_MAX_SHELL_EXEC_LITERALS)
    for pattern in (_PHP_SHELL_CALL_RE, _PHP_PROC_OPEN_CALL_RE):
        for match in pattern.finditer(content):
            span = _call_span(content, match.end())
            literals.extend(_quoted_literals_in_span(span, limit=_MAX_SHELL_EXEC_LITERALS))
    return literals[:_MAX_SHELL_EXEC_LITERALS]


def _perl_shell_exec_literals(content: str) -> list[str]:
    """String-literal arguments to a Perl shell-executing construct:
    backticks, a ``qx`` percent literal, or a bare ``system`` call (with or
    without parentheses)."""
    literals = _backtick_bodies(content, limit=_MAX_SHELL_EXEC_LITERALS)
    literals.extend(_percent_literal_bodies(content, "qx", limit=_MAX_SHELL_EXEC_LITERALS))
    for match in _PERL_SHELL_CALL_RE.finditer(content):
        span = _call_span(content, match.end())
        literals.extend(_quoted_literals_in_span(span, limit=_MAX_SHELL_EXEC_LITERALS))
    return literals[:_MAX_SHELL_EXEC_LITERALS]


def _node_shell_exec_literals(content: str) -> list[str]:
    """String-literal arguments to Node's ``exec``/``execSync``, with or
    without the ``child_process.`` prefix (a destructured import), and to
    ``spawn``/``child_process.spawn`` ONLY when its options carry a truthy
    ``shell`` (review 6 minor-2) -- an ordinary argv-list ``spawn`` never
    reaches a shell, so it is left to the literal-only whole-file scan.
    """
    literals: list[str] = []
    for match in _NODE_SHELL_CALL_RE.finditer(content):
        span = _call_span(content, match.end())
        literals.extend(_quoted_literals_in_span(span, limit=_MAX_SHELL_EXEC_LITERALS))
    for match in _NODE_SPAWN_CALL_RE.finditer(content):
        span = _call_span(content, match.end())
        if not _NODE_SPAWN_SHELL_OPTION_RE.search(span):
            continue
        literals.extend(_quoted_literals_in_span(span, limit=_MAX_SHELL_EXEC_LITERALS))
    return literals[:_MAX_SHELL_EXEC_LITERALS]


def _go_shell_exec_literals(content: str) -> list[str]:
    """String-literal arguments to Go's ``exec.Command(interpreter, "-c",
    code)`` (review 6 minor-2) -- only when the FIRST literal names a shell
    interpreter; an ordinary ``exec.Command("cat", ...)`` never reaches a
    shell and is left to the literal-only whole-file scan."""
    literals: list[str] = []
    for match in _GO_EXEC_COMMAND_RE.finditer(content):
        span = _call_span(content, match.end())
        span_literals = _quoted_literals_in_span(span, limit=_MAX_SHELL_EXEC_LITERALS)
        if not _first_literal_is_shell_interpreter(span_literals):
            continue
        literals.extend(span_literals)
    return literals[:_MAX_SHELL_EXEC_LITERALS]


def _rust_shell_exec_literals(content: str) -> list[str]:
    """String-literal arguments to Rust's ``Command::new(interpreter)
    .arg("-c").arg(code)`` builder chain (review 6 minor-2) -- only when
    ``Command::new``'s own literal argument names a shell interpreter. The
    bounded window after ``Command::new(`` also captures the chained
    ``.arg(...)`` calls that follow it, since they sit inside the same
    span."""
    literals: list[str] = []
    for match in _RUST_COMMAND_NEW_RE.finditer(content):
        span = _call_span(content, match.end())
        span_literals = _quoted_literals_in_span(span, limit=_MAX_SHELL_EXEC_LITERALS)
        if not _first_literal_is_shell_interpreter(span_literals):
            continue
        literals.extend(span_literals)
    return literals[:_MAX_SHELL_EXEC_LITERALS]


def _java_shell_exec_literals(content: str) -> list[str]:
    """String-literal arguments to Java's ``new ProcessBuilder(interpreter,
    "-c", code)`` (only when the first literal names a shell interpreter)
    or ``Runtime.<...>().<method>(...)`` where ``<method>`` matches
    ``_JAVA_RUNTIME_EXEC_METHOD_NAME`` -- the regex matches ANY method name
    and the specific one is checked at runtime, so the code-exec call shape
    this targets never appears as a literal regex in this source (review 6
    minor-2)."""
    literals: list[str] = []
    for match in _JAVA_PROCESS_BUILDER_RE.finditer(content):
        span = _call_span(content, match.end())
        span_literals = _quoted_literals_in_span(span, limit=_MAX_SHELL_EXEC_LITERALS)
        if not _first_literal_is_shell_interpreter(span_literals):
            continue
        literals.extend(span_literals)
    for match in _JAVA_RUNTIME_CALL_RE.finditer(content):
        if match.group(1) != _JAVA_RUNTIME_EXEC_METHOD_NAME:
            continue
        span = _call_span(content, match.end())
        literals.extend(_quoted_literals_in_span(span, limit=_MAX_SHELL_EXEC_LITERALS))
    return literals[:_MAX_SHELL_EXEC_LITERALS]


def _shell_exec_call_literals(path: str, content: str) -> list[str]:
    """String-literal arguments to a KNOWN shell-executing call in ``content``,
    dispatched by ``path``'s extension (review 6 item 3, extended review 6
    minor-2).

    Only languages whose source is not itself shell text, but which CAN hand
    a string to a shell at runtime, are covered here -- `.sh`/`.bash` content
    is already treated as shell text by the whole-file scan.
    """
    if path.endswith(".py"):
        return _python_shell_exec_literals(content)
    if path.endswith(".rb"):
        return _ruby_shell_exec_literals(content)
    if path.endswith(".php"):
        return _php_shell_exec_literals(content)
    if path.endswith(".pl"):
        return _perl_shell_exec_literals(content)
    if path.endswith((".js", ".mjs", ".ts")):
        return _node_shell_exec_literals(content)
    if path.endswith(".go"):
        return _go_shell_exec_literals(content)
    if path.endswith(".rs"):
        return _rust_shell_exec_literals(content)
    if path.endswith(".java"):
        return _java_shell_exec_literals(content)
    return []


# review 6 minor-2 / review 7 MAJOR-5: an interpreter one-liner on the BASH
# route (`python3 -c "..."`) gets the SAME item-3 treatment a `.py` FILE's
# content already gets -- the code argument is extracted and run through
# `_shell_exec_call_literals` under a pseudo-path naming the right
# extension, so a protected path hidden inside a KNOWN shell-exec call
# (Python's os-dot-system, for example) is caught, not just a bare
# top-level mention (which the ordinary bash-command mention scan already
# covers on its own).
#
# Review 7 MAJOR-5: the review-6 version matched only an EXACT basename
# (`python`/`python3`) with the code flag as the IMMEDIATE next word --
# missing a versioned/absolute interpreter (`python3.12`, `pypy3`,
# `/usr/bin/python3.11`), an interpreter option before the flag
# (`python3 -I -c`), a clustered short flag (`-Sc`, `-le`, `-we`), and
# `perl -E`/`node -p`/`node --eval`. Each FAMILY below is matched by a
# basename regex (versioned/absolute forms) and walked by
# `_classify_one_liner_option_word` (clustered short flags, long flags,
# and ordinary options skipped in between) -- the same "option-walk, not
# exact-adjacency" shape `shell_expansion._classify_interpreter_option_word`
# already uses for `bash -c`.
@dataclass(frozen=True)
class _OneLinerFamily:
    """One interpreter family's one-liner shape."""

    basename_re: re.Pattern[str]
    pseudo_ext: str
    #: A short-flag WORD (`-c`, `-Sc`, `-le`) introduces the code argument
    #: when ANY of these letters appears anywhere in its cluster.
    cluster_letters: frozenset[str]
    #: Long-flag spellings (`--eval`, `--print`) that ALSO introduce the
    #: code argument, compared for exact equality.
    long_flags: frozenset[str] = frozenset()
    #: Exact short (`-W`) and long (`--require`) flag spellings this
    #: interpreter takes a REQUIRED value for as its own SEPARATE next
    #: word (confirmed against each interpreter's real getopt behaviour,
    #: not just its `--help` text -- an optional-value flag like ruby's
    #: `-W` never consumes a following word and is deliberately excluded).
    #: Plan 00466 review 8 MAJOR-C.
    value_flags: frozenset[str] = frozenset()


_ONE_LINER_FAMILIES: Final[dict[str, _OneLinerFamily]] = {
    "python": _OneLinerFamily(
        re.compile(r"^(?:python|pypy)\d?(?:\.\d+)*$"),
        ".py",
        frozenset({"c"}),
        value_flags=frozenset({"-W", "-X", "--check-hash-based-pycs"}),
    ),
    "ruby": _OneLinerFamily(
        re.compile(r"^ruby(?:\d+(?:\.\d+)*)?$"),
        ".rb",
        frozenset({"e"}),
        value_flags=frozenset({"-C", "-I", "-r"}),
    ),
    "perl": _OneLinerFamily(
        re.compile(r"^perl(?:\d+(?:\.\d+)*)?$"),
        ".pl",
        frozenset({"e", "E"}),
        value_flags=frozenset({"-I"}),
    ),
    "node": _OneLinerFamily(
        re.compile(r"^node(?:\d+(?:\.\d+)*)?$"),
        ".js",
        frozenset({"e", "p"}),
        frozenset({"--eval", "--print"}),
        value_flags=frozenset({"-r", "--require"}),
    ),
    "php": _OneLinerFamily(
        re.compile(r"^php(?:\d+(?:\.\d+)*)?$"),
        ".php",
        frozenset({"r"}),
        value_flags=frozenset({"-d"}),
    ),
}


def _match_one_liner_family(basename: str) -> _OneLinerFamily | None:
    """The one-liner family ``basename`` (already path-stripped) belongs
    to, or ``None``."""
    for family in _ONE_LINER_FAMILIES.values():
        if family.basename_re.match(basename):
            return family
    return None


def _classify_one_liner_option_word(family: _OneLinerFamily, word: str) -> str:
    """Classify one word while walking an interpreter's OWN options,
    looking for its code flag.

    Returns ``"code"`` (the NEXT word is the code argument), ``"value"``
    (the NEXT word is THIS flag's own required value, not an option --
    skip over it without inspecting it as a flag), ``"skip"`` (an ordinary
    option, keep walking), or ``"stop"`` (not an option word -- this
    invocation's own option list is exhausted here).

    Plan 00466 review 8 MAJOR-C: ``"value"`` must be checked BEFORE the
    generic cluster/`--`-prefix cases below -- `-W`/`-X`/`--require` and
    their family siblings are themselves also single-letter- or
    `--`-prefixed words, so without the earlier check their OWN required
    value word (`ignore`, `dev`, `./x.js`) would reach the caller
    unclassified and be mistaken for "no code flag here", ending the walk
    before an actual `-c`/`-e` that follows.
    """
    if word in family.value_flags:
        return "value"
    if word in family.long_flags:
        return "code"
    if word.startswith("--"):
        return "skip"
    if len(word) > 1 and word[0] == "-":
        if any(char in family.cluster_letters for char in word[1:]):
            return "code"
        return "skip"
    return "stop"


def _bash_interpreter_one_liner_mention(
    command: str,
    patterns: tuple[str, ...],
    *,
    deadline: float,
    cwd: str | None,
    words: list[str] | None = None,
) -> tuple[str, str] | None:
    """A protected mention inside a KNOWN shell-exec call embedded in an
    interpreter one-liner on the Bash route (review 6 minor-2, review 7
    MAJOR-5), or ``None``.

    Re-tokenises ``command`` the same way the ordinary bash-mention scan
    does, so the interpreter/flag/code triple is found using the SAME
    quote/escape decoding (including the second-parse tricks a nested `-c`
    argument already gets) rather than a fresh, narrower regex.

    This function needs RAW-decoded words -- import-stripping a
    `-c "import os; ..."` argument's own module name would corrupt the
    code's syntax before this function's AST-based literal extraction ever
    runs (proven RED by a real inline-import one-liner that stopped
    matching once fed stripped words). ``words`` (review 7 follow-up,
    team-lead's double-scan finding) lets the caller (``_evaluate``'s Bash
    route) pass in an ALREADY-decoded RAW list -- via
    ``sfm.bash_route_word_stream``, which only ever returns one when
    decoding raw ``command`` is provably identical to decoding the ordinary
    scan's import-stripped text -- instead of this function decoding a
    second time. ``None`` (the default) decodes for itself, exactly the
    pre-existing behaviour.
    """
    resolved_words = (
        words
        if words is not None
        else list(shell_expansion.iter_normalised_shell_words(command, deadline=deadline))
    )
    # A literal runs in the directory the WHOLE command has moved to.
    cwds = sfm.effective_cwds(command, cwd)
    for index, word in enumerate(resolved_words):
        basename = word.rsplit("/", 1)[-1]
        family = _match_one_liner_family(basename)
        if family is None:
            continue
        code_index: int | None = None
        cursor = index + 1
        while cursor < len(resolved_words):
            kind = _classify_one_liner_option_word(family, resolved_words[cursor])
            if kind == "code":
                code_index = cursor + 1
                break
            if kind == "value":
                # This flag's own required value -- consume it WITHOUT
                # classifying it as a word in its own right (review 8
                # MAJOR-C): `python3 -W ignore -c ...` must not stop at
                # `ignore` and miss the real `-c` right after it.
                cursor += 2
                continue
            if kind == "skip":
                cursor += 1
                continue
            # "stop": not a recognised option word for this family. Never
            # break here (review 8 MAJOR-C) -- an unrecognised word must
            # not silently end the walk and let a LATER real code flag go
            # undetected; keep walking past it instead.
            cursor += 1
        if code_index is None or code_index >= len(resolved_words):
            continue
        mention = _shell_exec_literal_mention(
            family, resolved_words[code_index], patterns, deadline=deadline, cwd=cwd, cwds=cwds
        )
        if mention is not None:
            return mention
    # Plan 00466 N101: a heredoc fed to an interpreter (`python3 - <<'EOF'`)
    # is the same program as its `-c` spelling, so its shell-exec calls get
    # the identical extraction -- judged as full shell text (globs,
    # variables), not only by the brace stream.
    for heredoc in shell_expansion.brace_expansion_view(command).heredocs:
        heredoc_family = (
            None if heredoc.receiver is None else _match_one_liner_family(heredoc.receiver)
        )
        if heredoc_family is None:
            continue
        mention = _shell_exec_literal_mention(
            heredoc_family, heredoc.body, patterns, deadline=deadline, cwd=cwd, cwds=cwds
        )
        if mention is not None:
            return mention
    return None


def _shell_exec_literal_mention(
    family: _OneLinerFamily,
    code: str,
    patterns: tuple[str, ...],
    *,
    deadline: float,
    cwd: str | None,
    cwds: tuple[str, ...],
) -> tuple[str, str] | None:
    """A protected mention in a shell-exec call's literal inside ``code``,
    a program in ``family``'s language, judged as shell text."""
    pseudo_path = "one_liner" + family.pseudo_ext
    for literal in _shell_exec_call_literals(pseudo_path, code):
        mention = sfm.find_protected_mention_detail(
            literal, patterns, deadline=deadline, cwd=cwd, context="bash", cwds=cwds
        )
        if mention is not None:
            return mention
    return None


# Plan 00459 acceptance probes: an encrypted vars file and its decrypted twin,
# at the vault-vars name the default `*vault_pass*` glob matches.
_PROBE_DIR: Final[str] = "untracked/acceptance/acceptance-test-secret-guard"
_PROBE_VAULT_RELPATH: Final[str] = "group_vars/all/vault_passwords.yml"
_PROBE_ENCRYPTED_DIR: Final[str] = f"{_PROBE_DIR}/encrypted/group_vars/all"
_PROBE_ENCRYPTED_FILE: Final[str] = f"{_PROBE_DIR}/encrypted/{_PROBE_VAULT_RELPATH}"
_PROBE_DECRYPTED_DIR: Final[str] = f"{_PROBE_DIR}/decrypted/group_vars/all"
_PROBE_DECRYPTED_FILE: Final[str] = f"{_PROBE_DIR}/decrypted/{_PROBE_VAULT_RELPATH}"

#: A structurally exact vault file as a `printf` argument (`\n` escapes).
#: Dummy salt/HMAC/ciphertext bytes, generated by `tests/vault_payloads.py`:
#: nothing is encrypted and no key exists.
_PROBE_VAULT_PRINTF: Final[str] = (
    "$ANSIBLE_VAULT;1.1;AES256\\n"
    "30303031303230333034303530363037303830393061306230633064306530663130313131323133\\n"
    "3134313531363137313831393161316231633164316531660a303030373065313531633233326133\\n"
    "31333833663436346435343562363236393730373737653835386339333961613161386166623662\\n"
    "6463346362643264390a303531323166326333393436353336303664376138373934613161656262\\n"
    "6338\\n"
)


@dataclass(frozen=True)
class _DispatchKey:
    """Identifies one dispatch by everything ``_evaluate`` reads (m2, Plan
    00466 review 2) -- NOT by where the call lives, the same discriminator
    ``sensitive_content``'s own one-shot bridge uses.
    """

    tool_name: str
    path: str
    command: str
    content: str
    cwd: str


class SecretFileGuardHandler(PreToolUseHandlerBase):
    """Deny any tool call that would put a protected file's contents into context.

    Configuration (``handlers.pre_tool_use.secret_file_guard.options``):
        protected_paths: gitignore-style globs (list). Combined with the
            shipped defaults per ``mode``.
        mode: ``additive`` (default — project globs merge onto the defaults)
            or ``replace`` (only the project list). An unknown mode behaves
            as ``additive`` (fail closed toward more protection).
        allowed_consumers: additive list of ``{command, path_flags,
            denied_subcommands}`` entries extending the shipped Ansible set.
    """

    # PROJECT-scoped: the exclusion check consults the OWNING project's
    # vendored set via `layout_for()` (Plan 00331 Task 1.3), and the REPO
    # contract forbids a repo-singular handler consuming per-project
    # resolution.
    workspace_scope: ClassVar[WorkspaceScope] = WorkspaceScope.PROJECT

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.SECRET_FILE_GUARD,
            priority=Priority.SECRET_FILE_GUARD,
            terminal=True,
            tags=[
                HandlerTag.SAFETY,
                HandlerTag.BLOCKING,
                HandlerTag.TERMINAL,
                HandlerTag.FILE_OPS,
            ],
        )
        # Config options — injected by the registry via setattr; typed and
        # defaulted here so mypy sees real attributes, not dynamic ones.
        self._protected_paths: list[str] | None = None
        self._mode: str | None = None
        self._allowed_consumers: list[dict[str, Any]] | None = None
        self._exclude_paths: list[str] | None = None
        # m2 (Plan 00466 review 2): a one-shot bridge from matches() to
        # handle() for a SINGLE dispatch -- see _compute_and_cache_matched's
        # docstring for the bug this closes.
        self._cached_dispatch: tuple[_DispatchKey, tuple[str, str, str] | None] | None = None

    def _patterns(self) -> tuple[str, ...]:
        return sfm.resolve_protected_patterns(self._mode, self._protected_paths)

    def _consumers(self) -> tuple[sfm.ConsumerSpec, ...]:
        return sfm.merge_allowed_consumers(self._allowed_consumers)

    def _dispatch_key(self, hook_input: dict[str, Any]) -> _DispatchKey:
        tool_name = str(hook_input.get(HookInputField.TOOL_NAME, ""))
        tool_input: dict[str, Any] = hook_input.get(HookInputField.TOOL_INPUT, {})
        path_field = _PATH_FIELD_BY_TOOL.get(tool_name)
        path = str(tool_input.get(path_field, "")) if path_field else ""
        if tool_name == ToolName.GREP:
            path = "\0".join(grep_targets(tool_input))
        command = str(tool_input.get(_FIELD_COMMAND, ""))
        content = str(
            tool_input.get(_FIELD_CONTENT, "")
            or tool_input.get(_FIELD_NEW_STRING, "")
            or tool_input.get(_FIELD_CODE, "")
        )
        cwd = str(hook_input.get(HookInputField.CWD, ""))
        return _DispatchKey(
            tool_name=tool_name, path=path, command=command, content=content, cwd=cwd
        )

    def _compute_and_cache_matched(self, hook_input: dict[str, Any]) -> tuple[str, str, str] | None:
        """Evaluate ONCE and leave the result for this same dispatch's ``handle()``.

        ``matches()`` and ``handle()`` would otherwise each evaluate, and a
        transient difference between the two runs could make them disagree about
        one call. A malformed ``tool_input`` makes ``_dispatch_key`` itself
        raise; then nothing is cached and ``handle()`` evaluates afresh.
        """
        matched = self._matched_pattern_and_route(hook_input)
        try:
            key = self._dispatch_key(hook_input)
        except Exception:
            logger.exception("secret_file_guard: _dispatch_key raised; not caching")
            self._cached_dispatch = None
            return matched
        self._cached_dispatch = (key, matched)
        return matched

    def _take_cached_matched(self, hook_input: dict[str, Any]) -> tuple[str, str, str] | None:
        """The result ``matches()`` computed for THIS call, else a fresh one.

        Reading the entry consumes it, so a later dispatch never inherits a
        stale verdict; the key check guards the case ``handle()`` is called
        without a prior ``matches()`` for the SAME input.
        """
        cached = self._cached_dispatch
        try:
            key = self._dispatch_key(hook_input)
        except Exception:
            logger.exception("secret_file_guard: _dispatch_key raised; re-evaluating")
            self._cached_dispatch = None
            return self._matched_pattern_and_route(hook_input)
        if cached is not None and cached[0] == key:
            self._cached_dispatch = None
            return cached[1]
        return self._matched_pattern_and_route(hook_input)

    def _matched_pattern_and_route(self, hook_input: dict[str, Any]) -> tuple[str, str, str] | None:
        """``(pattern, token, route)`` for this tool call, or ``None``. NEVER raises.

        The single dispatch point shared by ``matches()`` and ``handle()``. It
        denies on a positive finding (Plan 00483 A1). A cap, the deadline, a
        command the reader cannot parse or an internal error ends the full scan;
        the call is then judged on the literal paths in its text alone, and if
        none is found it is allowed with an advisory (the ``advisory`` route).
        So is a command whose words could not all be placed (GitHub #1075). A
        script a Write or Edit puts down is judged by the names written out in it
        (:meth:`_plain_name_in_script`); with none it is allowed, with a warning
        that names what went unjudged (GitHub #516).

        A Bash evaluation (the mention scan, its directory walk, the recursive-read
        resolver and link reach) that returns a verdict after running past the
        scan deadline is denied whatever it found: some step ran on without
        checking the clock, so what it did not reach in time is not known to be
        harmless. A Write or Edit whose scan gives up is allowed with a warning.
        """
        started = time.monotonic()
        # One deadline the shared parsers' inner loops check, so a scan of a huge command
        # stops near it rather than running on long past the daemon's chain deadline.
        with evaluation_deadline(started + sfm.SCAN_DEADLINE_SECONDS):
            found = self._timed_pattern_and_route(hook_input, started)
        if found is _SCAN_TIMED_OUT:
            return self._timed_out_finding(hook_input, started, _TOO_LONG_TO_JUDGE)
        if found is not None and found[2] == _DOUBT_ROUTE:
            return self._timed_out_finding(hook_input, started, found[1])
        return found

    def _doubt_route(self, hook_input: dict[str, Any], reason: str) -> tuple[str, str, str] | None:
        """A scan stopped by a cap or an internal error: judged on its literal paths.

        For Bash and a written file the re-check is deferred to :meth:`_timed_out_finding`, outside
        the scan's deadline, so a give-up that lands late still has time to deny
        a literal protected path. Other tools re-check here.
        """
        if hook_input.get(HookInputField.TOOL_NAME) == ToolName.BASH or _is_authored_write(
            hook_input
        ):
            return ("", reason, _DOUBT_ROUTE)
        return self._gave_up_finding_or_advisory(hook_input, reason)

    def _timed_out_finding(
        self, hook_input: dict[str, Any], started: float, reason: str
    ) -> tuple[str, str, str] | None:
        """The verdict on a Bash command the scan could not finish (Plan 00664 2a, RR-10a to RR-10c).

        The deadline, a cap or an internal error. Within a short grace of its
        own, outside the scan's deadline, the command is judged on its literal
        paths, so a literal protected path is still denied and a command made
        slow to judge cannot carry one through. Anything else is allowed with
        an advisory naming ``reason``: the guard denies only on a positive
        finding. The grace ends no later than the whole evaluation's budget
        (``started`` plus the scan deadline and the grace), so a scan that
        overran its deadline shortens it.
        """
        budget_end = started + sfm.SCAN_DEADLINE_SECONDS + _RECHECK_GRACE_SECONDS
        with evaluation_deadline(min(time.monotonic() + _RECHECK_GRACE_SECONDS, budget_end)):
            return self._gave_up_finding_or_advisory(hook_input, reason)

    def _timed_pattern_and_route(
        self, hook_input: dict[str, Any], started: float
    ) -> tuple[str, str, str] | None:
        """:meth:`_matched_pattern_and_route` inside its evaluation deadline. NEVER raises."""
        try:
            # The project's link scan is reused within this call only (review D5).
            with sfm.link_scan_scope():
                found = self._evaluate(hook_input)
        except UnscannedWordError as exc:
            logger.info("secret_file_guard: a word follows a move that could not be placed")
            if _is_authored_write(hook_input):
                if isinstance(exc, ComputedGroupError):
                    return self._gave_up_finding_or_advisory(
                        hook_input,
                        _COMPUTED_GROUP_REASON.format(
                            word=_quoted(exc.token), why=_redacted_line(exc.why)
                        ),
                    )
                return self._gave_up_finding_or_advisory(
                    hook_input, "a word after a change of directory could not be placed"
                )
            if isinstance(exc, UnscannedWithCauseError):
                # GitHub #958, #965, owner's rule: a stopped scan warns; a
                # literal protected path, or a recursive read the stop leaves placed
                # (an absolute root), is still denied first.
                searched = self._budget_stopped_search_finding(hook_input)
                if searched is not None:
                    return searched
                template = (
                    _COMPUTED_GROUP_REASON
                    if isinstance(exc, ComputedGroupError)
                    else _UNSCANNED_ON_BUDGET_REASON
                )
                return self._gave_up_finding_or_advisory(
                    hook_input,
                    # The word passes the redactor: no secret-list term enters an advisory.
                    template.format(word=_quoted(exc.token), why=_redacted_line(exc.why)),
                )
            return self._found_or_warned(hook_input, _UNPLACED_WORD_REASON, exc, word=exc.token)
        except LinkUnresolvedError as exc:
            logger.info("secret_file_guard: a word could not be resolved through a link (%s)", exc)
            if _is_authored_write(hook_input):
                return self._gave_up_finding_or_advisory(
                    hook_input, "a path could not be followed through a link"
                )
            return self._found_or_warned(hook_input, _UNPLACED_WORD_REASON, exc, word=exc.token)
        except ReadRootDeadlineError:
            # The search ran out of its own time: the deadline route, not an unplaced root.
            logger.info("secret_file_guard: the recursive-read search ran out of time")
            if hook_input.get(HookInputField.TOOL_NAME) == ToolName.BASH:
                return _SCAN_TIMED_OUT
            return self._doubt_route(hook_input, _TOO_LONG_TO_JUDGE)
        except UncertainReadRootError as exc:
            logger.info("secret_file_guard: a recursive read could not be placed (%s)", exc)
            if _is_authored_write(hook_input):
                return self._gave_up_finding_or_advisory(
                    hook_input, "where a recursive read starts could not be placed"
                )
            return self._found_or_warned(hook_input, _UNPLACED_READ_REASON, exc, word=exc.token)
        except IncompleteScanWithCauseError as exc:
            logger.info("secret_file_guard: a read follows a move whose link scan ran out")
            why = _redacted_line(exc.why)
            if _is_authored_write(hook_input):
                return self._gave_up_finding_or_advisory(
                    hook_input, _SCRIPT_SCAN_STOPPED_REASON.format(why=why)
                )
            # GitHub #958, #965, owner's rule: as for a word, a stopped scan warns.
            searched = self._budget_stopped_search_finding(hook_input)
            if searched is not None:
                return searched
            return self._gave_up_finding_or_advisory(
                hook_input, _UNSCANNED_READ_ON_BUDGET_REASON.format(why=why)
            )
        except PlacementRaisedError as exc:
            logger.exception("secret_file_guard: placing the command's words raised")
            if _is_authored_write(hook_input):
                return self._gave_up_finding_or_advisory(hook_input, _PLACING_RAISED_REASON)
            return self._found_or_warned(hook_input, _UNPLACED_COMMAND_REASON, exc)
        except ResolutionFailedError as exc:
            logger.info("secret_file_guard: the command's words could not be placed (%s)", exc)
            if _is_authored_write(hook_input):
                return self._gave_up_finding_or_advisory(hook_input, _redacted_line(str(exc)))
            return self._found_or_warned(hook_input, _UNPLACED_COMMAND_REASON, exc)
        except shell_expansion.SpanNestingTooDeepError:
            # Before TooManyToEnumerateError, its base. The literal re-check reads every
            # brace spelling it can list, so a protected one beside the deep span denies.
            logger.info("secret_file_guard: spans nest past the scanner's bound")
            return self._gave_up_finding_or_advisory(
                hook_input, "its spans nest past the scanner's bound"
            )
        except shell_expansion.UnresolvableBraceQuotingError as exc:
            logger.info("secret_file_guard: command not fully readable (%s)", type(exc).__name__)
            return self._gave_up_finding_or_advisory(hook_input, "the command could not be parsed")
        except TimeoutError:
            logger.info("secret_file_guard: scan deadline passed")
            if hook_input.get(HookInputField.TOOL_NAME) == ToolName.BASH:
                # Judged on its literal paths once this deadline is unbound
                # (:meth:`_timed_out_finding`), with a grace of its own.
                return _SCAN_TIMED_OUT
            return self._doubt_route(hook_input, "the scan deadline passed")
        except shell_expansion.TooManyToEnumerateError:
            logger.info("secret_file_guard: scan hit a size limit")
            return self._doubt_route(hook_input, "the command reached a size limit")
        except Exception as exc:
            logger.exception("secret_file_guard: evaluation raised; allowing with an advisory")
            return self._doubt_route(hook_input, f"an internal error ({type(exc).__name__})")
        if found is not None and found[2] != _ADVISORY_ROUTE:
            return found
        if (
            hook_input.get(HookInputField.TOOL_NAME) == ToolName.BASH
            and time.monotonic() - started > sfm.SCAN_DEADLINE_SECONDS
        ):
            # A clean verdict reached only after the deadline is not trusted: the
            # command is judged on its literal paths, as a timeout is (RR-10a).
            logger.info("secret_file_guard: the evaluation ran past the scan deadline")
            return _SCAN_TIMED_OUT
        return found

    def _found_or_warned(
        self, hook_input: dict[str, Any], reason: str, exc: Exception, *, word: str = ""
    ) -> tuple[str, str, str] | None:
        """What a command nobody could place in full still shows, else a warning with its cause.

        GitHub #1075 and the owner's rule: the guard warns on what it could not judge. A
        protected path the command names, or a read it can place that reaches one, denies.
        ``reason`` is the text for the case that fired.
        """
        found = (
            self._named_target_finding(hook_input)
            or self._budget_stopped_search_finding(hook_input)
            or self._statement_finding(hook_input)
        )
        if found is not None:
            return found
        said = reason.format(word=_quoted(word), why=_redacted_line(str(exc)))
        return self._gave_up_finding_or_advisory(hook_input, said)

    def _named_target_finding(self, hook_input: dict[str, Any]) -> tuple[str, str, str] | None:
        """The protected name a path tool's own target spells out, wherever the path leads."""
        tool_input = hook_input.get(HookInputField.TOOL_INPUT)
        tool_name = hook_input.get(HookInputField.TOOL_NAME)
        if not isinstance(tool_input, dict):
            return None
        if tool_name == ToolName.GREP:
            targets = grep_targets(tool_input)
        else:
            path = tool_input.get(_PATH_FIELD_BY_TOOL.get(str(tool_name or ""), ""))
            targets = [path] if isinstance(path, str) and path else []
        for target in targets:
            named = self._spelled_out_mention(shlex.quote(target))
            if named is not None:
                return (named[0], target, "read")
        return None

    def _statement_finding(self, hook_input: dict[str, Any]) -> tuple[str, str, str] | None:
        """What one statement of a Bash command reads, each judged alone from the call's cwd.

        One word nobody can place ends the scan of the whole command, so the statements
        around it were never judged. Nor were the other words of a statement that names a
        folder this process may not look into: that folder is read as written here. A
        statement that cannot be judged alone is passed over: the caller warns on it.
        """
        tool_input = hook_input.get(HookInputField.TOOL_INPUT)
        command = tool_input.get(_FIELD_COMMAND) if isinstance(tool_input, dict) else None
        if hook_input.get(HookInputField.TOOL_NAME) != ToolName.BASH or not isinstance(
            command, str
        ):
            return None
        raw_cwd = hook_input.get(HookInputField.CWD)
        cwd = raw_cwd if isinstance(raw_cwd, str) else None
        statements = recursive_search.command_segments(
            _judged_bash_command(command), nested_quotes=True
        )
        for statement in dict.fromkeys(text for text, _piped in statements):
            try:
                with sfm.closed_folders_as_written():
                    found = self._judge_bash_with_views(
                        hook_input, statement, self._patterns(), cwd
                    )
            except Exception as exc:
                log_and_continue(
                    logger,
                    exc,
                    reason="a statement that cannot be judged alone is what the caller warns "
                    "on; the statements after it are still judged",
                    level=logging.INFO,
                )
                continue
            if found is not None and found[2] != _ADVISORY_ROUTE:
                return found
        return None

    def _budget_stopped_search_finding(
        self, hook_input: dict[str, Any]
    ) -> tuple[str, str, str] | None:
        """A recursive read in a Bash command reaching a protected file despite a budget stop.

        Guard-branch review of GitHub #958: the stop cuts the word scan short, so the
        recursive-read judgement after it never ran. A root the stop leaves placed
        (an absolute one) is judged here, and a hit denies. Anything the search
        cannot settle is left to the budget stop's advisory, which names it.
        """
        tool_input = hook_input.get(HookInputField.TOOL_INPUT)
        command = tool_input.get(_FIELD_COMMAND) if isinstance(tool_input, dict) else None
        patterns = self._patterns()
        if hook_input.get(HookInputField.TOOL_NAME) != ToolName.BASH or not isinstance(
            command, str
        ):
            return None
        if not patterns:
            return None
        raw_cwd = hook_input.get(HookInputField.CWD)
        cwd = raw_cwd if isinstance(raw_cwd, str) else None
        found: tuple[str, str, str] | None = None
        try:
            found = self._search_reach(command, patterns, cwd)
        except (ResolutionFailedError, TimeoutError) as exc:
            # The known outcomes of a stopped scan (the same stopped scan, its own deadline,
            # an unplaceable root): the budget stop's advisory already says what went unjudged.
            log_and_continue(
                logger,
                exc,
                reason="GitHub #958: the search after a budget stop found no protected read, so the budget stop's advisory follows",
                level=logging.INFO,
            )
        except Exception as exc:
            # The caller never raises (:meth:`_timed_pattern_and_route`), so a defect here
            # still leaves the advisory; it is logged loudly because it is not a known outcome.
            log_and_continue(
                logger,
                exc,
                reason="the search after a budget stop raised unexpectedly; the budget advisory follows",
                level=logging.WARNING,
            )
        return found if found is not None and found[2] in _SEARCH_ROUTES else None

    def _literal_finding_or_advisory(
        self, hook_input: dict[str, Any], reason: str
    ) -> tuple[str, str, str] | None:
        """The literal protected path in a Bash command whose full scan gave up, else an advisory."""
        tool_input = hook_input.get(HookInputField.TOOL_INPUT)
        command = tool_input.get(_FIELD_COMMAND) if isinstance(tool_input, dict) else None
        if hook_input.get(HookInputField.TOOL_NAME) == ToolName.BASH and isinstance(command, str):
            raw_cwd = hook_input.get(HookInputField.CWD)
            cwd = raw_cwd if isinstance(raw_cwd, str) else None
            literal: tuple[str, str] | None = None
            try:
                literal = sfm.find_protected_mention_strict_detail(
                    command,
                    self._patterns(),
                    cwd,
                    deadline=deadline_within(_RECHECK_GRACE_SECONDS),
                ) or self._brace_spelled_literal(command, cwd)
            except (UnscannedWithCauseError, IncompleteScanWithCauseError) as exc:
                log_and_continue(
                    logger,
                    exc,
                    reason="GitHub #958: the re-check met the same budget-stopped scan it stands in for; a real match is yielded before the scan raises, so none was found and the advisory follows",
                    level=logging.INFO,
                )
                literal = None
            except ResolutionFailedError as exc:
                log_and_continue(
                    logger,
                    exc,
                    reason="the literal re-check could not place a word, so the names are "
                    "read as they are spelled, with nothing placed",
                    level=logging.INFO,
                )
                literal = self._spelled_out_mention(command)
            except TimeoutError:
                # A re-check that did not finish cannot clear the command: never an advisory.
                # The index still answers a known reach with no walk (GitHub #994 review).
                logger.info("secret_file_guard: the literal re-check ran out of time")
                reached = self._indexed_reach(command, cwd)
                if reached is not None:
                    return reached
                return (_NOT_JUDGED_PATTERN, reason, _RECHECK_TIMED_OUT_ROUTE)
            except Exception as exc:
                log_and_continue(
                    logger,
                    exc,
                    reason="the literal re-check is a second opinion on a scan that already gave up; if it raises too, the not-judged advisory is still returned, so the command is reported unjudged",
                    level=logging.ERROR,
                )
                literal = None
            if literal is not None:
                return (*literal, "bash")
            reached = self._indexed_reach(command, cwd)
            if reached is not None:
                return reached
        return (_NOT_JUDGED_PATTERN, reason, _ADVISORY_ROUTE)

    def _spelled_out_mention(self, command: str) -> tuple[str, str] | None:
        """A protected name ``command`` spells out, read as plain text: nothing is resolved."""
        try:
            return sfm.find_protected_mention_detail(
                command,
                self._patterns(),
                deadline=deadline_within(_RECHECK_GRACE_SECONDS),
                context="content",
                cwds=("/",),
            )
        except Exception as exc:
            log_and_continue(
                logger,
                exc,
                reason="the plain reading is the last look at a command nobody could place; if "
                "it raises, the not-judged advisory is still returned",
                level=logging.ERROR,
            )
            return None

    def _indexed_reach(self, command: str, cwd: str | None) -> tuple[str, str, str] | None:
        """A protected file the index places under an operand, with no walk (GitHub #994 review).

        A scan that gave up is a doubt, but a directory, glob or recursive search the
        in-memory index knows holds a protected file is a known reach, so it is denied,
        on the search route: its remedy and root line fit a read of a tree.
        """
        try:
            index = self._index(self._patterns())
            if index is None:
                return None
            # As this guard's own search_reads call, which reads no script run's operands.
            found = lexical_reach_from(
                command, cwd, index, program_operands=False, is_exempt=self._is_encrypted
            )
            return None if found is None else (found.pattern, found.root, _SEARCH_ROUTE)
        except Exception as exc:
            log_and_continue(
                logger,
                exc,
                reason="the indexed re-check is a second opinion on a scan that already gave up; if it raises, the not-judged advisory is still returned",
                level=logging.ERROR,
            )
            return None

    def _brace_spelled_literal(self, command: str, cwd: str | None) -> tuple[str, str] | None:
        """A protected name one brace spelling of a word in ``command`` gives, else None.

        GitHub #484: the scan gives up on deep nesting before it expands a brace
        group beside it (``$($($($($(cat <name written as a brace group>)))))``),
        so the literal re-check that follows reads every spelling it can enumerate.
        """
        patterns = self._patterns()
        try:
            for word in shell_expansion.iter_brace_words(command):
                found = self._first_protected_spelling(word, patterns, cwd)
                if found is not None:
                    return found, word
        except shell_expansion.TooManyToEnumerateError as exc:
            log_and_continue(
                logger,
                exc,
                reason="the words past the brace cap are the ones the scan gave up on; they keep the not-judged advisory the caller returns, exactly as without this re-check",
                level=logging.INFO,
            )
        return None

    @staticmethod
    def _first_protected_spelling(
        word: str, patterns: tuple[str, ...], cwd: str | None
    ) -> str | None:
        """The protected glob one brace spelling of ``word`` names, else None.

        A word whose spellings pass a cap is left to the not-judged advisory.
        """
        spellings: list[str] = []
        try:
            spellings = shell_expansion.expand_braces(word)
        except shell_expansion.TooManyToEnumerateError as exc:
            log_and_continue(
                logger,
                exc,
                reason="a word whose brace spellings pass a cap is the one the scan gave up on; it keeps the not-judged advisory, exactly as without this re-check",
                level=logging.INFO,
            )
        for spelling in spellings:
            if spelling != word:
                found = sfm.find_protected_mention_strict(spelling, patterns, cwd)
                if found is not None:
                    return found
        return None

    @staticmethod
    def _spelling_is_protected(spelling: str, patterns: tuple[str, ...], cwd: str | None) -> bool:
        """True when a word spelled from assigned variables names a protected path.

        A spelling the strict reading cannot place is judged in its command by
        the full scan, which owns the verdict for an unplaceable word.
        """
        try:
            return sfm.find_protected_mention_strict(spelling, patterns, cwd) is not None
        except ResolutionFailedError:
            logger.info("secret_file_guard: a spelled word could not be placed; judging it in full")
            return True

    def _gave_up_finding_or_advisory(
        self, hook_input: dict[str, Any], reason: str
    ) -> tuple[str, str, str] | None:
        """The literal protected path in a call whose scan gave up, else an advisory saying why.

        With no protected pattern nothing is protected, so a scan that gave up
        has nothing it could have found.
        A literal protected path is denied, and anything else is allowed with an
        advisory saying only literal names were checked (Plan 00664 2a, GitHub #1075).
        """
        patterns = self._patterns()
        if not patterns:
            return None
        if hook_input.get(HookInputField.TOOL_NAME) in (ToolName.WRITE, ToolName.EDIT):
            # GitHub #516: the guard prevents accidental misuse, so a write it could not
            # judge is allowed with a warning that names what went unjudged. A script's
            # content is not judged again when it runs, which the warning says too.
            tool_input = hook_input.get(HookInputField.TOOL_INPUT)
            fields = tool_input if isinstance(tool_input, dict) else {}
            path = str(
                fields.get(
                    _PATH_FIELD_BY_TOOL.get(str(hook_input.get(HookInputField.TOOL_NAME)), ""), ""
                )
            )
            if self._is_script_like(path, fields):
                raw_cwd = hook_input.get(HookInputField.CWD)
                cwd = raw_cwd if isinstance(raw_cwd, str) else None
                names_checked, named = self._plain_name_in_script(path, fields, patterns, cwd)
                if named is not None:
                    return (*named, "script")
                said = _script_not_judged(reason, names_checked=names_checked)
                return (_NOT_JUDGED_PATTERN, said, _ADVISORY_ROUTE)
            return (_NOT_JUDGED_PATTERN, f"this file's path, because {reason}", _ADVISORY_ROUTE)
        found = self._literal_finding_or_advisory(hook_input, reason)
        if found is None or found[2] not in (_ADVISORY_ROUTE, _RECHECK_TIMED_OUT_ROUTE):
            return found
        checked = (
            "and the literal protected-name check did not finish either"
            if found[2] == _RECHECK_TIMED_OUT_ROUTE
            else _ONLY_LITERALS_CHECKED
        )
        return (_NOT_JUDGED_PATTERN, f"{reason}, {checked}", _ADVISORY_ROUTE)

    def prewarm_index(self) -> None:
        """Start building the protected-file and link indexes now; never waits for them."""
        self._index(self._patterns())
        root = resolve_project_root()
        if root is not None:
            link_index.prewarm(root)

    def _index(self, patterns: tuple[str, ...]) -> ProtectedFileIndex | None:
        """The protected-file index for this project, or None while there is none."""
        root = resolve_project_root()
        return None if root is None else protected_file_index.index_for(root, patterns)

    def _plain_name_in_script(
        self,
        path: str,
        tool_input: dict[str, Any],
        patterns: tuple[str, ...],
        cwd: str | None,
    ) -> tuple[bool, tuple[str, str] | None]:
        """Whether a script nobody could read in full was judged by name, and what that found.

        The judgement is the full one over its plain words alone, so it refuses nothing the
        full one lets pass. One that fails too leaves the warning as it is.
        """
        if not _is_read_by_a_shell(path, self._text_with_first_line(path, tool_input)):
            return False, None
        try:
            with sfm.plain_names_only():
                return True, self._script_content_mention(path, tool_input, patterns, cwd, [])
        except Exception as exc:
            log_and_continue(
                logger,
                exc,
                reason="the names are a second look at a script the full scan gave up on; if "
                "it fails too, the not-judged advisory is still returned",
                level=logging.INFO,
            )
            return False, None

    def _evaluate(self, hook_input: dict[str, Any]) -> tuple[str, str, str] | None:
        """The real evaluation ``_matched_pattern_and_route`` wraps.

        ``route`` is one of ``"read"`` (a direct Read/Write/Edit/NotebookEdit/
        Grep target, or a Grep rooted at a directory containing a protected
        file), ``"bash"`` (a Bash command mentioning a protected path) or
        ``"script"`` (a Write/Edit authoring a script whose content
        references one) — the three Decision B rule granularities (Plan
        00116).

        ``token`` is the specific span that matched, so the deny message can
        name it (Plan 00356). For the ``read`` routes it is the path argument
        itself; for ``bash``/``script`` it is the offending word out of a
        command or a whole file, which is the case that actually needed it.
        """
        tool_name = hook_input.get(HookInputField.TOOL_NAME)
        tool_input: dict[str, Any] = hook_input.get(HookInputField.TOOL_INPUT, {})
        raw_cwd = hook_input.get(HookInputField.CWD)
        cwd = raw_cwd if isinstance(raw_cwd, str) else None
        patterns = self._patterns()

        if tool_name == ToolName.GREP:
            # A Grep names its target in `path` or `file_path`: judge each, as
            # if it had been given in `path`.
            targets = grep_targets(tool_input)
            if len(targets) > 1:
                for target in targets:
                    found = self._evaluate(grep_input_for(hook_input, target))
                    if found is not None:
                        return found
                return None
            if targets:
                tool_input = grep_input_for(hook_input, targets[0])[HookInputField.TOOL_INPUT]

        if tool_name == ToolName.BASH:
            # A quoted-delimiter heredoc body fed only to a TEXT reader (a
            # `git commit -F -` message, `cat > notes.md`) is data: bash
            # expands none of it and nothing opens its words as paths, so it
            # is neither judged nor glob-walked (Plan 00474 N256). Only the
            # body is blanked; the command part of the line is still judged.
            command = _judged_bash_command(str(tool_input.get(_FIELD_COMMAND, "")))
            # GitHub #1128: where the command shows every value its variables can have, it is
            # judged as it reads with each of them; as written, `./$d/*` names the folder above.
            advisory: tuple[str, str, str] | None = None
            for view in literal_value_views(command) or [command]:
                found = self._judge_bash_and_assigned_names(hook_input, view, patterns, cwd)
                if found is not None and found[2] != _ADVISORY_ROUTE:
                    return found
                advisory = advisory or found
            return advisory

        if tool_name == ToolName.REPL:
            index_unavailable: list[str] = []
            repl_mention = self._repl_script_mention(tool_input, patterns, cwd, index_unavailable)
            if repl_mention is not None:
                return (*repl_mention, _REPL_ROUTE)
            return _identifier_not_fully_judged(index_unavailable)

        path_field = _PATH_FIELD_BY_TOOL.get(str(tool_name or ""))
        if path_field is None:
            return None
        path = str(tool_input.get(path_field, ""))
        # A relative path is judged from the hook's cwd too: the daemon's own
        # cwd is `/`, so a link resolved only from there leads nowhere (Plan 00614).
        placed = sfm.resolve_against_cwd(path, cwd) if path else None
        # N668: through /proc/self the daemon would resolve its own cwd, not the agent's.
        for spelled in (path, placed):
            if spelled:
                refuse_process_view(spelled)
        protecting = sfm.protecting_pattern(path, patterns)
        if protecting is None and placed is not None and placed != path:
            protecting = sfm.protecting_pattern(placed, patterns)
        if protecting is not None:
            # Ciphertext is not the secret (Plan 00459). Checked on EVERY
            # call, so a file decrypted in place is denied at the next one.
            absolute = sfm.resolve_against_cwd(path, cwd)
            if absolute is None or not self._is_encrypted(absolute):
                return (protecting, path, "read")

        if tool_name == ToolName.GREP:
            # A Grep rooted at an ancestor of a protected file reads its
            # content without naming it. Every indexed file under the root
            # counts (the Grep tool's own ignore handling is not relied on).
            # With no path it searches the hook cwd. That is judged only when
            # the cwd passes through a link (review D6): a session inside a
            # link out of the project. A plain cwd is left as before.
            root = placed or path or _linked_cwd(cwd)
            if root:
                return self._directory_reach(root, patterns)

        if tool_name in (ToolName.WRITE, ToolName.EDIT):
            unavailable: list[str] = []
            script_mention = self._script_mention(path, tool_input, patterns, cwd, unavailable)
            if script_mention is None:
                return _identifier_not_fully_judged(unavailable) or self._handed_text_let_through(
                    path, tool_input, patterns, cwd
                )
            return (script_mention[0], script_mention[1], "script")
        return None

    def _judge_bash_and_assigned_names(
        self,
        hook_input: dict[str, Any],
        command: str,
        patterns: tuple[str, ...],
        cwd: str | None,
    ) -> tuple[str, str, str] | None:
        """The verdict on ``command``, and on it with each protected name it assembles joined."""
        found = self._judge_bash_with_views(hook_input, command, patterns, cwd)
        if found is not None and found[2] != _ADVISORY_ROUTE:
            return found
        # GitHub #484: a name split across variables the command assigns
        # (`x=<part>; y=<rest>; cat $x$y`) is judged as the joined word.
        # Only a spelling that names a protected path is judged in place,
        # so a counter assigned many times costs one cheap test per value.
        views = assigned_variable_views(
            command, lambda spelling: self._spelling_is_protected(spelling, patterns, cwd)
        )
        listed = with_listings_as_patterns(command)
        for view in [*views, listed] if listed != command else views:
            in_view = self._judge_bash_with_views(hook_input, view, patterns, cwd)
            if in_view is not None and in_view[2] != _ADVISORY_ROUTE:
                return in_view
        return found or self._run_script_warning(command, patterns, cwd)

    def _run_script_warning(
        self, command: str, patterns: tuple[str, ...], cwd: str | None
    ) -> tuple[str, str, str] | None:
        """A warning for a new script the command runs whose text this guard would refuse.

        GitHub #1084: a refused command's text moved into a file passes unseen. Never a
        deny, and only a firm finding in a script git does not track: a warning on every
        script that could not be judged would come with most ordinary runs.
        """
        if not _MAY_RUN_SCRIPT.search(command):
            return None
        without_bodies = split_heredocs(command)[0] if "<<" in command else command
        cwds = sfm.effective_cwds(command, cwd)
        for script in run_scripts(without_bodies):
            for path in dict.fromkeys(str(Path(d) / script.path) for d in cwds):
                text = self._read_stdin_file([path])
                if text is None or len(text) > _RUN_SCRIPT_MAX_CHARS:
                    continue
                if not (script.by_shell or is_shell_script(text)) or not _is_untracked(path):
                    continue
                fed = StdinFileRedirect("bash", path)
                found = self._stdin_file_finding(fed, patterns, cwd, cwds, stdin_depth=0)
                if found is not None and found[2] != _ADVISORY_ROUTE:
                    reason = _RUN_SCRIPT_REASON.format(
                        path=_quoted(script.path), token=_quoted(found[1])
                    )
                    return (_NOT_JUDGED_PATTERN, reason, _ADVISORY_ROUTE)
        return None

    def _judge_bash_with_views(
        self,
        hook_input: dict[str, Any],
        command: str,
        patterns: tuple[str, ...],
        cwd: str | None,
    ) -> tuple[str, str, str] | None:
        """The Bash verdict, with a process-view word judged where a protected name is.

        Release review F2: a word through the calling process's own view
        (N668) is a mention, so the grep-PATTERN exemption that clears a
        protected name clears it too, while every position that opens it still
        denies. A quoted heredoc body written only to ``.md`` files that the
        command never names again (nor reaches by a glob) is prose no command
        opens, so process-view words there are not judged: the names pass reads
        the whole command with such words naming nothing, and the views pass
        reads only the command with those bodies blanked. A body the command
        may then run (``bash n.md``) stays in the views pass. A process-view
        finding is raised as a word nobody can place.
        """
        prose_blanked = strip_never_run_heredoc_bodies(command)
        if prose_blanked == command:
            with sfm.process_view_mode(sfm.ProcessViewMode.MENTION):
                found = self._judge_bash(command, patterns, cwd)
        else:
            with sfm.process_view_mode(sfm.ProcessViewMode.NAMES_ONLY):
                found = self._judge_bash(command, patterns, cwd)
            if found is None or found[2] == _ADVISORY_ROUTE:
                with sfm.process_view_mode(sfm.ProcessViewMode.VIEWS_ONLY):
                    views = self._judge_bash(prose_blanked, patterns, cwd)
                if views is not None:
                    found = views
        if found is not None and found[0] == sfm.PROCESS_VIEW_PATTERN:
            raise ResolutionFailedError(_PROCESS_VIEW_DETAIL)
        return found

    def _judge_bash(
        self,
        command: str,
        patterns: tuple[str, ...],
        cwd: str | None,
        stdin_depth: int = 0,
    ) -> tuple[str, str, str] | None:
        """The Bash route's mention scan and exemptions, under the active process-view mode."""
        deadline = deadline_within(
            REDIRECTED_SCRIPT_DEADLINE_SECONDS if stdin_depth else sfm.SCAN_DEADLINE_SECONDS
        )
        # GitHub #842: what a search leaves out is no mention. The search itself is
        # judged on the command as written, where a masked value would narrow it.
        as_written = command
        command = without_regular_expressions(without_search_exclusions(command))
        # review 7 follow-up (team-lead's double-scan finding): decode
        # ONCE, up front, when it is provably safe to share with BOTH
        # the ordinary scan below and the one-liner fallback further
        # down -- true whenever import-module-path stripping would not
        # change `command` at all (the overwhelming majority of
        # commands: anything with no `import <module>` positioned where
        # the stripper looks). `None` means stripping WOULD change the
        # text -- sharing would corrupt a `-c "import ...` argument's
        # own syntax before the one-liner scan's AST-based literal
        # extraction runs (proven RED by a real inline-import one-liner
        # that stopped matching once fed stripped words) -- so each
        # consumer decodes separately for correctness, same as before.
        shared_words = sfm.bash_route_word_stream(command, deadline=deadline)
        # A bare dotted word is a mention only when it names an existing or
        # indexed file, so such a command needs the index too.
        needs_index = _MAY_GLOB.search(command) or sfm.has_bare_dotted_word(command)
        index = self._index(patterns) if needs_index else None
        # A glob is expanded against the index of protected files; with none
        # it goes unjudged, and the agent is told so (never a silent allow).
        glob_unjudged = index is None and sfm.has_name_agnostic_glob(command)
        names_no_file: list[str] = []
        mention = sfm.find_protected_mention_detail(
            command,
            patterns,
            deadline=deadline,
            cwd=cwd,
            normalised_words=shared_words,
            bash_tool_command=True,
            index=index,
            whole_command=True,
            names_no_file=names_no_file,
        )
        if mention is None:
            interpreted = self._interpreted_input_mention(
                command, patterns, cwd, deadline=deadline, stdin_depth=stdin_depth
            )
            if interpreted is not None and interpreted[2] != _ADVISORY_ROUTE:
                return interpreted
            # review 6 minor-2: an interpreter one-liner's own
            # shell-exec call can hide a protected mention the ordinary
            # text scan above never sees (the AST-folded/adjacent-
            # literal cases especially) -- checked only when the plain
            # scan found nothing, since a match there already answers
            # the question more cheaply.
            one_liner_mention = _bash_interpreter_one_liner_mention(
                command, patterns, deadline=deadline, cwd=cwd, words=shared_words
            )
            if one_liner_mention is None:
                reached = self._search_reach(as_written, patterns, cwd, glob_unjudged=glob_unjudged)
                if reached is not None and reached[2] != _ADVISORY_ROUTE:
                    return reached
                return (
                    interpreted
                    or reached
                    or self._name_after_move_warning(command, names_no_file, patterns, cwd)
                )
            return (*one_liner_mention, "bash")
        # GitHub #842: quotes of the remote text hide from the local reading which words
        # are text. Each side must be free of any mention before it is judged as its own
        # command: an exemption that looks at a local file says nothing about the host's.
        sides = split_remote_commands(as_written)
        if sides is not None and all(
            sfm.find_protected_mention_detail(
                without_search_exclusions(side),
                patterns,
                deadline=deadline,
                cwd=cwd,
                bash_tool_command=True,
                index=index,
                whole_command=True,
            )
            is None
            for side in sides
        ):
            judged = [self._judge_bash(side, patterns, cwd, stdin_depth) for side in sides]
            verdicts = [verdict for verdict in judged if verdict is not None]
            # A refusal of either side first, then a warning about one.
            return min(verdicts, key=lambda verdict: verdict[2] == _ADVISORY_ROUTE, default=None)
        # The consumer and encrypted-target exemptions vouch for a file the
        # command OPENS; a process-view word is one the daemon cannot place,
        # so neither may clear a command holding one (release review F2).
        try:
            opens_a_view = mention[0] == sfm.PROCESS_VIEW_PATTERN or any(
                pattern == sfm.PROCESS_VIEW_PATTERN
                for pattern, _token in sfm.iter_protected_mentions(
                    command,
                    patterns,
                    deadline=deadline,
                    cwd=cwd,
                    normalised_words=shared_words,
                    bash_tool_command=True,
                    index=index,
                )
            )
        except LinkUnresolvedError as exc:
            # GitHub #394: another word could not be resolved through a link, so no
            # exemption may clear the command; the real match found above names it.
            logger.info("secret_file_guard: a word could not be resolved through a link (%s)", exc)
            return (mention[0], mention[1], "bash")
        # The EFFECTIVE patterns are passed through (review finding 1):
        # the flag-position check re-tests bare consumer arguments, and
        # testing the shipped defaults there would blind it to every
        # project-configured pattern — all of them under mode: replace.
        if not opens_a_view and sfm.is_exempt_invocation(
            command, self._consumers(), patterns, deadline=deadline, cwd=cwd
        ):
            return self._search_reach(as_written, patterns, cwd, glob_unjudged=glob_unjudged)
        if not opens_a_view and sfm.is_encrypted_target_invocation(
            command, patterns, cwd=cwd, is_encrypted=self._is_encrypted, deadline=deadline
        ):
            return self._search_reach(as_written, patterns, cwd, glob_unjudged=glob_unjudged)
        # Plan 00466 niggle (gd5_fp): a grep-family search PATTERN that
        # happens to spell a protected name is not a read of that file
        # -- only a FILE-TARGET argument is (see the function's own
        # docstring for the position-based distinction and every shape
        # this must NOT unlock).
        if sfm.is_grep_pattern_only_mention(command, patterns, deadline=deadline, cwd=cwd):
            return self._search_reach(as_written, patterns, cwd, glob_unjudged=glob_unjudged)
        return (mention[0], mention[1], "bash")

    def _name_after_move_warning(
        self, command: str, names: list[str], patterns: tuple[str, ...], cwd: str | None
    ) -> tuple[str, str, str] | None:
        """A warning for a bare protected name read where the guard cannot tell the folder.

        GitHub #1184. Never a deny: the same spelling is often a setting key, and a
        move nobody can place is common. One note is shown, and what is known of a
        script the command runs says more than that a word was not judged.
        """
        if not names:
            return None
        # The text of a note is full of such words, and no command opens them.
        without_bodies = split_heredocs(command)[0] if "<<" in command else command
        name = sfm.name_read_after_a_move(without_bodies, list(dict.fromkeys(names)))
        if name is None:
            return None
        cwds = sfm.effective_cwds(command, cwd)
        why = _MOVE_COMPUTED if cwds.unplaced_move else None
        if why is None:
            for script in run_scripts(without_bodies):
                if script.in_place and self._script_moves(script.path, cwds):
                    why = _MOVE_IN_SCRIPT.format(path=_quoted(script.path))
                    break
        if why is None:
            return None
        reason = _NAME_AFTER_MOVE_REASON.format(word=_quoted(name), why=why)
        return self._run_script_warning(command, patterns, cwd) or (
            _NOT_JUDGED_PATTERN,
            reason,
            _ADVISORY_ROUTE,
        )

    def _script_moves(self, path: str, cwds: tuple[str, ...]) -> bool:
        """Whether the small script at ``path`` holds a directory change of its own."""
        text = self._read_stdin_file([str(Path(folder) / path) for folder in cwds])
        if text is None or len(text) > _RUN_SCRIPT_MAX_CHARS:
            return False
        moved = sfm.effective_cwds(text, _SCRIPT_START_FOLDER)
        return moved.unplaced_move or len(moved) > 1

    def _interpreted_input_mention(
        self,
        command: str,
        patterns: tuple[str, ...],
        cwd: str | None,
        *,
        deadline: float,
        stdin_depth: int,
    ) -> tuple[str, str, str] | None:
        """A finding in text an interpreter is fed that the ordinary scan cannot see, or None.

        Two shapes: a file redirected into an interpreter (`bash -s < file`,
        `ssh host < file`), judged as the heredoc body it stands in for; and
        `printf` / `echo -e` text piped on, judged with its escapes interpreted
        (`printf 'cat id_\\162sa\\n' | ssh host`).
        """
        without_bodies = split_heredocs(command)[0] if "<<" in command else command
        cwds = sfm.effective_cwds(command, cwd)
        # A message verb runs and opens nothing of the text it posts (GitHub #1216), nor does a
        # loop of the text it only prints; every other text beside the loop is judged.
        only_posts = only_posts_literal_text(command)
        fed = [] if only_posts else escape_interpreted_texts(without_printed_again(without_bodies))
        for text in fed:
            mention = sfm.find_protected_mention_detail(
                text, patterns, deadline=deadline, cwd=cwd, context="bash", cwds=cwds
            )
            if mention is not None:
                return (*mention, "bash")
        if "<" not in without_bodies:
            return None
        warned: tuple[str, str, str] | None = None
        for redirect in stdin_file_redirects(without_bodies):
            if not stdin_is_judged(redirect.argv, redirect.wrapped):
                continue
            found = self._stdin_file_finding(redirect, patterns, cwd, cwds, stdin_depth=stdin_depth)
            if found is not None and found[2] != _ADVISORY_ROUTE:
                return found
            warned = warned or found
        return warned

    def _stdin_file_finding(
        self,
        redirect: StdinFileRedirect,
        patterns: tuple[str, ...],
        cwd: str | None,
        cwds: tuple[str, ...],
        *,
        stdin_depth: int,
    ) -> tuple[str, str, str] | None:
        """The finding for one file fed to an interpreter's stdin: its text judged, else a warning."""
        path = redirect.path
        if path is None:
            return _unseen_stdin("<expansion>", "only the running shell knows which file it is")
        if stdin_depth >= _STDIN_FILE_MAX_DEPTH:
            return _unseen_stdin(path, "too many files are fed to one another")
        if path == _NULL_DEVICE:
            return None
        candidates = [path] if Path(path).is_absolute() else [str(Path(d) / path) for d in cwds]
        for candidate in candidates:
            # A protected file is never read to be judged: naming it is the finding.
            protecting = sfm.protecting_pattern(os.path.normpath(candidate), patterns)
            if protecting is not None:
                return (protecting, path, "bash")
        content = self._read_stdin_file(candidates)
        if content is None:
            return _unseen_stdin(path, "it is missing, not a plain file, too large or unreadable")
        text = marked_for_an_unknown_shell(content)
        unfinished: tuple[str, str, str] | None = None
        try:
            return self._judge_bash(text, patterns, cwd, stdin_depth + 1)
        except ResolutionFailedError as exc:
            log_and_continue(
                logger,
                exc,
                reason="a word of a script fed to an interpreter could not be placed: warned on",
                level=logging.INFO,
            )
            unfinished = _unseen_stdin(path, _redacted_line(str(exc)))
        except TimeoutError as exc:
            log_and_continue(
                logger,
                exc,
                reason="a script fed to an interpreter took too long to judge: warned on",
                level=logging.INFO,
            )
            unfinished = _unseen_stdin(path, "it took too long to judge")
        named = self._spelled_out_mention(text)
        return unfinished if named is None else (*named, "bash")

    @staticmethod
    def _read_stdin_file(candidates: list[str]) -> str | None:
        """The text of the first of `candidates` that is a small plain file, else None."""
        for candidate in candidates:
            try:
                target = Path(candidate)
                if not path_is_file(target, unreadable_means=False):
                    continue
                with target.open("rb") as handle:
                    data = handle.read(_STDIN_FILE_MAX_BYTES + 1)
            except OSError as exc:
                log_and_continue(
                    logger,
                    exc,
                    reason="a stdin file candidate could not be read, so the next candidate is "
                    "tried and none read leaves the stdin unjudged (warned on)",
                    level=logging.INFO,
                )
                continue
            if len(data) > _STDIN_FILE_MAX_BYTES:
                return None
            return data.decode("utf-8", errors="replace")
        return None

    @fails_closed
    def _search_reach(
        self,
        command: str,
        patterns: tuple[str, ...],
        cwd: str | None,
        *,
        glob_unjudged: bool = False,
    ) -> tuple[str, str, str] | None:
        """A protected file a recursive search in ``command`` reads, or None (D1).

        Any unexpected raise while the reads are found, the index loaded or the
        reads judged is a :class:`ResolutionFailedError`, denied with a hint to
        rewrite the command, never the advisory allow of the catch-all.

        Judged after the text scan has cleared the command, and also where an
        exemption cleared it: a search PATTERN that spells a protected name is
        not a read of that file, but the tree the search reads still can be.
        Routed as ``search`` (the ``read`` rule plus the remedy) with the searched
        root as the detail, so the discovered filename is never echoed. With no
        index to look the roots up in, the search is not judged and the call is
        allowed with an advisory. ``glob_unjudged`` is the same for a command
        whose glob the missing index would have judged: it is the last thing
        said, so a command with no search in it still gets the advisory.
        """
        started = time.monotonic()
        unplaced: list[tuple[str, str]] = []
        reads = recursive_search.search_reads(command, cwd, unplaced_reads=unplaced)
        searched = time.monotonic() - started
        if not reads:
            if searched > recursive_search.EVALUATION_DEADLINE_SECONDS:
                # "No reads" found only after the deadline is not trusted: the
                # deadline route (RR-10a), never an unplaceable root. Reads that
                # WERE found are still judged below, so a late one can deny (F2).
                raise TimeoutError(_TOO_SLOW_DETAIL)
            if glob_unjudged:
                return (_NOT_JUDGED_PATTERN, _NO_INDEX_REASON, _ADVISORY_ROUTE)
            return _unplaced_read_advisory(unplaced)
        index = self._index(patterns)
        if index is None:
            return (_NOT_JUDGED_PATTERN, _NO_INDEX_REASON, _ADVISORY_ROUTE)
        judging = time.monotonic()
        stopped: list[str] = []
        reached = recursive_search.protected_reach(
            reads, index, is_exempt=self._is_encrypted, on_stopped=stopped.append
        )
        if reached is None:
            # Finding the reads and judging them (not loading the index) share one deadline:
            # a clean verdict reached only after it passed is not trusted.
            elapsed = searched + time.monotonic() - judging
            if elapsed > recursive_search.EVALUATION_DEADLINE_SECONDS:
                raise TimeoutError(_TOO_SLOW_DETAIL)
            if stopped:
                # The guard warns, never fails closed, on what it could not judge (#952).
                return (
                    _NOT_JUDGED_PATTERN,
                    _STOPPED_WALK_REASON.format(why=stopped[0]),
                    _ADVISORY_ROUTE,
                )
            return _unplaced_read_advisory(unplaced)
        return _reach_finding(reached)

    def _directory_reach(self, path: str, patterns: tuple[str, ...]) -> tuple[str, str, str] | None:
        """A protected file under the directory a Grep tool call is rooted at, or None."""
        if not path_is_dir(path, unreadable_means=False):
            return None
        index = self._index(patterns)
        if index is None:
            return (_NOT_JUDGED_PATTERN, _NO_INDEX_REASON, _ADVISORY_ROUTE)
        found = index.find_under(path, view=TreeView.ALL, is_exempt=self._is_encrypted)
        return None if found is None else (found, path, "read")

    def _is_encrypted(self, absolute_path: str) -> bool:
        """Is this path a whole-file vault payload right now? (Plan 00459)

        Fails closed (False) whenever the project root is unknown, so an
        uninitialised daemon keeps the pre-plan behaviour.
        """
        return encrypted_at_rest.is_encrypted_at_rest(absolute_path, resolve_project_root())

    def _text_with_first_line(self, path: str, tool_input: dict[str, Any]) -> str:
        """The text whose first line says whether the file at ``path`` is a script.

        Of an Edit that is the file as it will stand: the text the Edit puts in seldom
        holds the first line. The file is read only where nothing else decides.
        """
        content = _authored_text(tool_input)
        if _is_read_by_a_shell(path, content) or not _may_be_shebang_script(path):
            return content
        around = self._file_around_edit(path, tool_input)
        return content if around is None else around[1]

    def _is_script_like(self, path: str, tool_input: dict[str, Any]) -> bool:
        """Is the Write/Edit at ``path`` one whose content is scanned as a script?"""
        content = self._text_with_first_line(path, tool_input)
        return (
            any(path.endswith(extension) for extension in _SCRIPT_EXTENSIONS)
            or is_makefile_path(path)
            or _is_ci_yaml_path(path)
            or (_may_be_shebang_script(path) and _has_shell_shebang(content))
        )

    def _without_handed_texts(
        self, script: str, path: str, patterns: tuple[str, ...], cwd: str | None
    ) -> str:
        """GitHub #1229: a quoted text a script hands to its own function names no file by itself.

        It is judged like any other when a protected file fits it, when that is not known, and
        when it is a protected name but for its pattern letters.
        The index may be older than a file, so the folders the script most likely starts in are
        listed anew: the project's root, the current one and the script's own.
        """
        root = resolve_project_root()
        index = self._index(patterns)
        if root is None or index is None:
            return script
        names_now: list[NamesNow] = []

        def fits(glob: str) -> bool:
            if index.has_component(glob):
                return True
            if not names_now:
                own = Path(sfm.resolve_against_cwd(path, cwd) or path).parent
                scan = link_index.link_scan_for(root)
                links = () if scan is None else scan.value.links
                names_now.append(NamesNow(index, (root, cwd or root, str(own)), links))
            return names_now[0].has_component(glob)

        def is_protected(name: str) -> bool:
            return sfm.protecting_pattern(name, patterns) is not None

        functions = function_bodies(_lines_in_order(script))
        code = _without_texts(script)
        return handed_texts_blanked(script, code, functions, fits, is_protected)

    def _handed_text_let_through(
        self, path: str, tool_input: dict[str, Any], patterns: tuple[str, ...], cwd: str | None
    ) -> tuple[str, str, str] | None:
        """The note on a call that is allowed only because no protected file fits such a text.

        Of an Edit, only a text on a line that the edit adds or changes counts.
        """
        content = tool_input.get(_FIELD_CONTENT)
        around = self._file_around_edit(path, tool_input)
        before, edited = around or ("", content if isinstance(content, str) else "")
        if not path.endswith(_SHELL_SCRIPT_EXTENSIONS) and not (
            _may_be_shebang_script(path) and _has_shell_shebang(edited)
        ):
            return None

        def lines_with_one(script: str) -> set[str]:
            plain = with_plain_comments(script)
            judged = self._without_handed_texts(plain, path, patterns, cwd)
            pairs = zip(plain.split("\n"), judged.split("\n"), strict=True)
            return {line for line, in_judged in pairs if line != in_judged}

        if not lines_with_one(edited) - lines_with_one(before):
            return None
        fields = {_FIELD_CONTENT: edited}
        as_written = self._script_content_mention(
            path, fields, patterns, cwd, [], keeps_handed_texts=True
        )
        if as_written is None or self._script_content_mention(path, fields, patterns, cwd, []):
            return None
        return (_NOT_JUDGED_PATTERN, _HANDED_TEXT_NOTE, _ADVISORY_ROUTE)

    def _script_mention(
        self,
        path: str,
        tool_input: dict[str, Any],
        patterns: tuple[str, ...],
        cwd: str | None,
        index_unavailable: list[str],
    ) -> tuple[str, str] | None:
        """:meth:`_script_content_mention`, also with each folder a variable holds written out.

        GitHub #1228: ``"$d"/*`` reads what ``./*`` reads when ``d`` is a dot. Nothing is judged
        here: the script with the folder in place of the variable decides, and of an Edit only
        the lines that got such a folder by it.

        GitHub #1248: a use of a constant that an Edit completes is judged by itself, since the
        constant or the call may stand in the file already.
        """

        def judge(**text: str) -> tuple[str, str] | None:
            return self._script_content_mention(path, text, patterns, cwd, index_unavailable)

        found = self._script_content_mention(path, tool_input, patterns, cwd, index_unavailable)
        if found is not None or not path.endswith(_SHELL_SCRIPT_EXTENSIONS):
            return found
        content = tool_input.get(_FIELD_CONTENT)
        around = self._file_around_edit(path, tool_input)
        if isinstance(content, str) and content:
            before, edited = "", content
        elif around is not None:
            before, edited = around
        else:
            return None
        added = uses_added(before, edited) if around is not None else ""
        before, edited = with_plain_comments(before), with_plain_comments(edited)
        stood = folders_named(before, _without_texts(before))
        for spelled in spelled_out(edited, _without_texts(edited), stood):
            whole = judge(**{_FIELD_CONTENT: spelled.script})
            if whole is not None and judge(**{_FIELD_NEW_STRING: spelled.lines}) is not None:
                return whole
        return judge(**{_FIELD_NEW_STRING: added}) if added else None

    def _script_content_mention(
        self,
        path: str,
        tool_input: dict[str, Any],
        patterns: tuple[str, ...],
        cwd: str | None,
        index_unavailable: list[str],
        *,
        keeps_handed_texts: bool = False,
    ) -> tuple[str, str] | None:
        """Protected mention inside authored SCRIPT content (Task 4.3), or None.

        ``index_unavailable`` collects the dotted identifiers let through on the
        thinner check made while the protected-file index was unavailable.
        ``keeps_handed_texts`` judges a whole script without :meth:`_without_handed_texts`.

        Closes the write-then-execute route: a script that references a
        protected path cannot be authored via Write/Edit. On Edit the ADDED
        text is checked, and for a shell script whether the edit makes a
        read of what stood in the file as text (GitHub #1205). Removing a
        reference is never blocked.

        No encrypted-at-rest exemption here (Plan 00459): the script runs
        LATER, by a command that need not name the file, so nothing checks
        the file at the time of use -- and it may be decrypted by then.

        ``exclude_paths`` (handler option + project-wide ``daemon.exclude_paths``)
        scopes THIS surface only: the guard's own source and tests legitimately
        name protected paths. A protected path itself is never excludable.

        Scanned with ``context="content"`` for source in a non-shell language
        (n466-n24 review 4 addendum, false-positive fold-in b): authored
        source code is never shell text a shell will expand, so the
        AGGRESSIVE glob-shaped heuristics stay off -- only an exact/glob-
        pattern LITERAL match (a quoted path string, a script's own
        protected-name reference) still denies. See ``sfm.MentionContext``
        for the full rationale.

        Genuinely shell-executed content is the exception (review 5
        MAJOR-2): a ``.sh``/``.bash`` extension, a Makefile recipe, a CI
        workflow's ``run:`` step, or a shebang alone naming a shell on an
        otherwise extensionless script -- all of these are text a shell
        will actually expand when the file runs (`bash deploy.sh`, `make`,
        a CI job), so scanning them with the weaker ``"content"`` matcher
        would reopen the write-then-execute gap this whole surface exists to
        close. Scanned with ``context="bash"`` instead, matching the
        aggressive heuristics a real shell invocation gets. The Makefile/CI
        YAML routes scan the WHOLE file rather than isolating just the
        recipe/``run:`` lines -- see the comment above ``_CI_YAML_EXTENSIONS``
        for why that simplification is the safe direction to err in.

        N275: a CI workflow's GitHub ``${{ ... }}`` expressions are
        neutralised first (the runner substitutes them before any shell).
        Anything scanned as shell (``.sh``/``.bash``, shebang scripts,
        Makefiles, CI YAML) that the reader cannot place raises, and the
        caller allows the write with a warning that the script was not judged
        (its content is not judged again when it is run; GitHub #421, #516). A file scanned as ``"content"``
        (``.py``, ``.ts``, ...) is instead re-scanned literally (``${``
        spaced apart); a real mention there still denies.

        Review 6 item 3: when ``context == "content"`` (a non-shell-script
        language), string-literal arguments to a KNOWN shell-executing call
        (``os.system``, backticks, ``child_process.exec``, ...) are ALSO
        scanned, each with ``context="bash"`` -- see
        ``_shell_exec_call_literals`` for the per-language extraction. The
        whole-file literal-only scan above stays the first check and covers
        everything else in the file unchanged.
        """
        content = _authored_text(tool_input)
        is_ci_yaml = _is_ci_yaml_path(path)
        first = self._text_with_first_line(path, tool_input)
        is_shebang_shell = _may_be_shebang_script(path) and _has_shell_shebang(first)
        if not self._is_script_like(path, tool_input):
            return None
        if handler_excludes_path(
            path,
            handler_patterns=self._exclude_paths,
            project_patterns=self._project_exclude_paths,
            layout=self.layout_for(path),
        ):
            return None
        is_shell_extension = any(path.endswith(extension) for extension in _SHELL_SCRIPT_EXTENSIONS)
        context: sfm.MentionContext = "bash" if _is_read_by_a_shell(path, first) else "content"
        whole = bool(tool_input.get(_FIELD_CONTENT))

        def judge(text: str, *, is_whole: bool, plain_comments: bool) -> tuple[str, str] | None:
            if context == "bash" and not is_ci_yaml and is_whole:
                # GitHub #739: `cd "$(dirname "${BASH_SOURCE[0]}")"` goes to the written file's
                # directory. A whole file only: an Edit's fragment may land in a nested body.
                text = place_own_directory(text, path)
            if context == "bash" and not path.endswith(_BASH_EXTENSION):
                text = marked_for_an_unknown_shell(text)
            if context == "bash" and not is_whole:
                text = marked_as_a_part(text)
            if is_shell_extension or is_shebang_shell:
                if plain_comments:
                    # GitHub #1163, #842: a star in a comment is expanded nowhere, a quote
                    # opens no string.
                    text = with_plain_comments(text)
                # GitHub #737: what a `grep` searches for or a `[[ ]]` matches names no file.
                text = text_blanked(text)
                # GitHub #1212: nor does a type name with empty braces that is only printed.
                text = braced_names_blanked(text)
                if is_whole and not keeps_handed_texts:
                    text = self._without_handed_texts(text, path, patterns, cwd)
                if is_whole:
                    # GitHub #1211: only the whole file shows what its loop does with a row.
                    text = row_globs_blanked(text)
            if is_ci_yaml:
                text = _GITHUB_EXPRESSION_RE.sub(_GITHUB_EXPRESSION_PLACEHOLDER, text)
            return self._authored_text_mention(
                path, text, context, patterns, cwd, index_unavailable
            )

        found = judge(content, is_whole=whole, plain_comments=whole)
        if whole or context != "bash":
            return found
        if found is None:
            # An Edit's fragment that looks like a comment may stand inside a string of the
            # file, so it is judged both ways: its quote may hide the read below it.
            found = judge(content, is_whole=False, plain_comments=True)
        around = self._file_around_edit(path, tool_input)
        if around is None:
            return found
        before, edited = around
        shown = content
        if found is not None and (is_shell_extension or is_shebang_shell):
            # GitHub #1163: only the file shows whether an added line is a comment. Read there,
            # a comment is clear whatever an older line elsewhere does.
            shown = _added_text_in_file(before, tool_input)
            found = judge(shown, is_whole=False, plain_comments=False) and found
        if found is None:
            # A value let pass as printed text is judged again once it is not only printed, and
            # so is a row a loop kept as text.
            values = values_put_to_use(before, edited) + rows_put_to_use(before, edited)
            if values:
                found = judge(values + shown, is_whole=False, plain_comments=False)
            if found is not None:
                return found
            if sfm.judges_plain_names_only():
                # What a line taken out named may be spelled in a way this mode does not
                # read, and then a line that only moved would count as a new one.
                return None
            # GitHub #1205: the added text names nothing, but it may make a read of a pattern
            # that stood in the file as text. Only the lines the edit changes are judged: the
            # whole file may be refused for a line that has nothing to do with the edit.
            try:
                if is_shell_extension or is_shebang_shell:
                    before, edited = row_globs_blanked(before), row_globs_blanked(edited)
                changed = _changed_lines(before, edited)
                found = judge(changed.read_anew, is_whole=False, plain_comments=True)
                if found is None and not judge(
                    changed.taken_out, is_whole=False, plain_comments=True
                ):
                    found = judge(changed.put_in, is_whole=False, plain_comments=True)
            except Exception as exc:
                log_and_continue(
                    logger,
                    exc,
                    reason="the lines around the edit could not be judged, so only the edited "
                    "text was (allowed)",
                    level=logging.INFO,
                )
            if found is None:
                return None
            # GitHub #1284: lines read anew may begin inside a quoted text, and by themselves
            # they are then read inside out. The script as it then stands has the last word.
            try:
                if judge(around[1], is_whole=True, plain_comments=True) is None:
                    return None
            except Exception as exc:
                log_and_continue(
                    logger,
                    exc,
                    reason="the file as it will be after the edit could not be judged, so the "
                    "finding in the lines around the edit stands (denied)",
                    level=logging.INFO,
                )
            return found
        # GitHub #842: a fragment does not show how the file reads it (an arm of a `case`, a
        # value only printed elsewhere), so the file as it will be may clear what it alone did not.
        try:
            after = judge(edited, is_whole=True, plain_comments=True)
            if after is None:
                return None
            # GitHub #1203: lines that only move or go add no read to a file that was refused
            # for the same mention already, and nor does a check that is added beside them.
            if (
                _adds_only_checks(before, edited)
                and judge(before, is_whole=True, plain_comments=True) == after
                and not judge(
                    _changed_lines(before, edited).put_in, is_whole=False, plain_comments=True
                )
            ):
                return None
            return found
        except Exception as exc:
            log_and_continue(
                logger,
                exc,
                reason="the file as it will be after the edit could not be judged, so the "
                "finding in the edited text stands (denied)",
                level=logging.INFO,
            )
            return found

    def _file_around_edit(self, path: str, tool_input: dict[str, Any]) -> tuple[str, str] | None:
        """The text of the file at ``path`` before and after the Edit, or None if not known."""
        old, new = tool_input.get(_FIELD_OLD_STRING), tool_input.get(_FIELD_NEW_STRING)
        if not isinstance(old, str) or not isinstance(new, str) or not old:
            return None
        text = self._read_stdin_file([path])
        if text is None or old not in text:
            return None
        if text.count(old) > 1 and not tool_input.get(_FIELD_REPLACE_ALL):
            return None
        return text, text.replace(old, new)

    def _repl_script_mention(
        self,
        tool_input: object,
        patterns: tuple[str, ...],
        cwd: str | None,
        index_unavailable: list[str],
    ) -> tuple[str, str] | None:
        """A protected path written in a Code Mode script's text (GitHub #913), or None.

        Code Mode's own file API reads a file with no PreToolUse:Read event, so
        PreToolUse:REPL, carrying the whole JavaScript in ``tool_input.code``
        before it runs, is the only hook that sees the read. The script is
        authored source, so it is scanned like a written ``.js`` file: the
        literal scan, then the arguments of a known shell-executing call as
        shell text. A path the script computes at run time (variables, function
        results) is not in its text and is not judged; the guidance says so. No
        encrypted-at-rest exemption: the file is read when the script runs, and
        nothing checks it then.

        The text of a ``$`...``` or ``tools.*(...)`` call is left out: it fires
        its own PreToolUse and is judged there, with that route's exemptions
        (``secret-meta`` among them). String escapes are decoded first, and the
        literal argument of every read call is judged as a Read of that path,
        wherever it sits (see :mod:`~claude_code_hooks_daemon.utils.code_mode_script`).
        """
        code = tool_input.get(_FIELD_CODE) if isinstance(tool_input, dict) else None
        if not isinstance(code, str) or not code:
            return None
        for view in script_scan_views(code):
            found = self._authored_text_mention(
                _REPL_LANGUAGE_PATH, view, "content", patterns, cwd, index_unavailable
            )
            if found is not None:
                return found
        for literal in read_call_literals(code):
            protecting = sfm.protecting_pattern(literal, patterns)
            placed = sfm.resolve_against_cwd(literal, cwd) if literal else None
            if protecting is None and placed is not None and placed != literal:
                protecting = sfm.protecting_pattern(placed, patterns)
            if protecting is not None:
                return (protecting, literal)
        return None

    def _authored_text_mention(
        self,
        path: str,
        content: str,
        context: sfm.MentionContext,
        patterns: tuple[str, ...],
        cwd: str | None,
        index_unavailable: list[str],
    ) -> tuple[str, str] | None:
        """The protected mention in authored ``content`` scanned in ``context``, or None.

        ``path`` names the language, for the shell-executing calls a
        ``"content"`` scan also reads (``_shell_exec_call_literals``).
        """
        deadline = deadline_within(sfm.SCAN_DEADLINE_SECONDS)
        present_index = self._index(patterns) if context == "content" else None
        try:
            whole_file_mention = sfm.find_protected_mention_detail(
                content,
                patterns,
                deadline=deadline,
                cwd=cwd,
                context=context,
                present_index=present_index,
                index_unavailable=index_unavailable,
            )
            if whole_file_mention is None and context == "bash":
                whole_file_mention = self._indexed_glob_mention(content, patterns, deadline, cwd)
        except shell_expansion.UnresolvableBraceQuotingError:
            if context != "content":
                raise
            # Not scanned as shell at all: text the shell reader cannot
            # place is not a command, so it is read again literally, never
            # waved through. Anything scanned as shell re-raises above.
            whole_file_mention = sfm.find_protected_mention_detail(
                content.replace("${", "$ {"),
                patterns,
                deadline=deadline,
                cwd=cwd,
                context="content",
                present_index=present_index,
                index_unavailable=index_unavailable,
            )
        if whole_file_mention is not None:
            return whole_file_mention
        if context != "content":
            return None
        for argument in _shell_exec_call_literals(path, content):
            literal = marked_for_an_unknown_shell(argument)
            mention = sfm.find_protected_mention_detail(
                literal, patterns, deadline=deadline, cwd=cwd, context="bash"
            ) or self._indexed_glob_mention(literal, patterns, deadline, cwd)
            if mention is not None:
                return mention
        return None

    def _indexed_glob_mention(
        self, text: str, patterns: tuple[str, ...], deadline: float, cwd: str | None
    ) -> tuple[str, str] | None:
        """A glob in shell ``text`` matching a protected file that exists (Plan 00623).

        Run only after the scan without the index found nothing, so the index's
        exemptions (a scoped grep/rg filter value) never clear what that scan
        denies: the index only ever adds findings on the script route.
        """
        if sfm.judges_plain_names_only() or _MAY_GLOB.search(text) is None:
            return None
        return sfm.find_protected_mention_detail(
            text,
            patterns,
            deadline=deadline,
            cwd=cwd,
            context="bash",
            index=self._index(patterns),
        )

    def matches(self, hook_input: dict[str, Any]) -> bool:
        return self._compute_and_cache_matched(hook_input) is not None

    def get_rules(self) -> list[Rule]:
        """Return the 3 Rule objects backing this handler's blocking behaviour."""
        return list(_rules_by_route().values())

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Deny a positive finding; allow with an advisory a call it could not judge.

        The deny is verbose-first/terse-after, decided per (transcript_path,
        rule_id) via the shared DisclosureTracker (Plan 00116, Decision G). The
        matched class is appended on every fire — it changes per invocation, so
        it is not part of the static teaching content. A finding is never lost to
        a defect in building its message: that falls back to the short form.
        """
        matched = self._take_cached_matched(hook_input)
        if matched is None:
            return GatingResult(decision=Decision.ALLOW)
        pattern, token, route = matched
        if route == _ADVISORY_ROUTE:
            logger.info("secret_file_guard: not judged: %s", token)
            return GatingResult(
                decision=Decision.ALLOW,
                context=[f"{_ADVISORY_HEADLINE} Not judged: {token}."],
                guidance=f"{_ADVISORY_HEADLINE}\n\nNot judged: {token}.\n\n{_ADVISORY_CLOSING}",
            )
        try:
            return self._build_deny_result(hook_input, matched)
        except Exception:
            logger.exception("secret_file_guard: could not build the explanation of a real match")
            rule = _rules_by_route()["read" if route in _READ_RULE_ROUTES else route]
            explained = _class_line(pattern, self._patterns())
            return GatingResult(
                decision=Decision.DENY,
                reason=f"BLOCKED [{rule.rule_id}]: {rule.blocked}\n\n{explained}",
                rule=rule.rule_id,
            )

    def _build_deny_result(
        self, hook_input: dict[str, Any], matched: tuple[str, str, str]
    ) -> GatingResult:
        """The deny message of a positive finding."""
        pattern, token, route = matched
        rule_route = "read" if route in _READ_RULE_ROUTES else route
        rule = _rules_by_route()[rule_route]
        message = self._disclosed(hook_input, rule)
        if route == _REPL_ROUTE:
            message += f"\n\n{_REPL_CAUSE}"
        cause = self._link_cause(hook_input, token)
        if cause is not None:
            # N759: a link, or a word not resolvable through one, denied it, not
            # a protected name, so no class is claimed for the word.
            message += f"\n\n{cause}"
        else:
            message += f"\n\n{_class_line(pattern, self._patterns())}"
        if route in _SEARCH_ROUTES and cause is None:
            message += f"\n{_SEARCH_REMEDY}"
            root_line = self._root_line(hook_input, token, route)
            if root_line is not None:
                message += f"\n{root_line}"
        # Naming the TOKEN turns a bisection hunt into a read (Plan 00356):
        # the glob alone does not say which of a command's -- or a whole
        # file's -- many words tripped it.
        #
        # Scoped to the routes that SEARCH a haystack the caller supplied. On
        # the `read` route the path is the caller's single argument, already
        # in hand, so naming it teaches nothing -- and the directory-rooted
        # Grep case reaches that route having DISCOVERED a protected filename
        # in the index, which the caller never typed and must not learn.
        if route in _TOKEN_ECHO_ROUTES and token and token != pattern:
            tool_input = hook_input.get(HookInputField.TOOL_INPUT) or {}
            haystack = str(
                tool_input.get(_FIELD_COMMAND)
                or tool_input.get(_FIELD_CONTENT)
                or tool_input.get(_FIELD_NEW_STRING)
                or tool_input.get(_FIELD_CODE)
                or ""
            )
            line = _TOKEN_LINE if cause is None else _CAUSED_TOKEN_LINE
            path = str(tool_input.get(_FIELD_FILE_PATH) or "")
            where = _token_position(
                haystack, token, any_shell=bool(path) and not path.endswith(_BASH_EXTENSION)
            )
            message += "\n" + line.format(where=where, token=_quoted_token(token))

        return GatingResult(decision=Decision.DENY, reason=message, rule=rule.rule_id)

    def _root_line(self, hook_input: dict[str, Any], root: str, route: str) -> str | None:
        """The line naming the read root that reached a protected file (#927), or None.

        Shown relative to the call's cwd when it lies under it. A root that is itself a
        protected path is never named: naming it would name the file.
        """
        if not root or sfm.path_is_protected(root, self._patterns()):
            return None
        cwd = str(hook_input.get(HookInputField.CWD) or "")
        shown = root
        if cwd and (root == cwd or root.startswith(cwd.rstrip("/") + "/")):
            shown = os.path.relpath(root, cwd)
        how = _ROOT_THROUGH_LINK if route == _SEARCH_LINK_ROUTE else _ROOT_UNDER
        return _ROOT_LINE.format(root=_quoted(shown), how=how)

    def _link_cause(self, hook_input: dict[str, Any], token: str) -> str | None:
        """Why a deny that no protected NAME caused was given: a link out of the project.

        Past the directory cap a relative word is resolved through the links it
        may pass, so a deny there is a real match and names its class.

        Review F4, message only: the decision was already taken. A token that
        spells a protected path needs no other cause. The link is found by the
        same index test the decision used (:meth:`ProtectedFileIndex.link_out_of`).
        The way out offered is the checkout that holds the target, never the real
        path: a path outside the project is judged by its name alone.
        """
        patterns = self._patterns()
        if not token or sfm.protecting_pattern(token, patterns) is not None:
            return None
        index = self._index(patterns)
        if index is None:
            return None
        cwd = hook_input.get(HookInputField.CWD)
        cwd = cwd if isinstance(cwd, str) and Path(cwd).is_absolute() else None
        tool_input = hook_input.get(HookInputField.TOOL_INPUT) or {}
        raw_command = tool_input.get(_FIELD_COMMAND) if isinstance(tool_input, dict) else None
        # Review 2 F4 (c): the cause is computed from the text the decision judged.
        command = _judged_bash_command(raw_command) if isinstance(raw_command, str) else None
        bases = sfm.effective_cwds(command, cwd) if command is not None else (cwd or "",)
        link = index.link_out_of(token, [base for base in bases if base])
        if link is not None:
            shown = link
            # Relative to the working directory whatever the tool: a reason quotes at most
            # _QUOTE_MAX_CHARS, which a deep checkout's absolute path can exceed.
            if cwd is not None and link.startswith(cwd.rstrip("/") + "/"):
                shown = os.path.relpath(link, cwd)
            return (
                f"Denied because `{_quoted(shown)}` is a link to a directory outside the project. "
                "The protected-file index lists only this "
                "project, so a glob or search through that link cannot be checked, and it is "
                "denied whether or not the target holds a protected file. To read it, run the "
                "command from the checkout that holds the target."
            )
        return None

    @staticmethod
    def _disclosed(hook_input: dict[str, Any], rule: Rule) -> str:
        """``rule`` in full the first time this transcript meets it, and
        tersely after that (Plan 00116, Decision G)."""
        transcript_path = hook_input.get(HookInputField.TRANSCRIPT_PATH)
        tracker = get_data_layer().disclosure
        formatter = RuleFormatter()
        if transcript_path and tracker.was_disclosed(transcript_path, rule.rule_id):
            return formatter.terse(rule)
        if transcript_path:
            tracker.mark_disclosed(transcript_path, rule.rule_id)
        return formatter.verbose(rule)

    def get_default_enabled(self) -> bool:
        return True

    def get_claude_md(self) -> str | None:
        return (
            "## secret_file_guard — protected files are never read into context\n\n"
            "Configured secret files (default globs: `*.secret*`, `.vault-pass*`, "
            "`*.vault-password`, `*vault_pass*`, `id_rsa`, `id_ed25519`; projects "
            "extend or replace via `handlers.pre_tool_use.secret_file_guard.options` "
            "— `protected_paths` plus `mode: additive|replace`) must never have "
            "their CONTENTS enter context. `Read`, `Write`, `Edit`, `NotebookEdit` "
            "and `Grep` on a protected path are DENIED, and so is ANY `Bash` "
            "command whose text mentions one — `cat`, `head`, interpreter "
            "one-liners, `cp`/`mv` relocation, command substitution, sourcing. "
            "**THE RULE IS DENY-BY-DEFAULT, NOT A LIST OF BAD READERS** — the "
            "`sed_blocker` framing. There is no echo exemption and no "
            "commit-message exemption.\n\n"
            "**Presence and metadata stay available** — that is the design, not a "
            "gap: `Glob` still finds the file, and "
            f"`{_wrapper('secret-meta')} <path>` returns existence, bucketed "
            "size, mtime, permissions and a keyed digest (never content). Use it "
            "for existence tests instead of `test -f`/`ls`. **Run it as its own "
            "standalone Bash command** — the exemption applies only to a SINGLE "
            "statement, so chaining anything after it with `;`/`&&` (even "
            "`echo done`) makes the whole compound command mention the path "
            "again and it is denied.\n\n"
            "**Trusted consumers keep working.** The path may appear in FLAG "
            "position for allowlisted consumers: `ansible-playbook`/`ansible`/"
            "`ansible-vault` with `--vault-password-file <path>` (extend via "
            "`options.allowed_consumers`). Run the consumer invocation as its "
            "own standalone statement too, for the same reason. `ansible-vault "
            "view|decrypt` are DENIED — those subcommands exist to print "
            "decrypted secrets. Note the scope boundary: protecting the vault "
            "password FILE does not protect the vaulted PAYLOAD — a playbook "
            "`debug:` task can still print vaulted vars.\n\n"
            "**A file encrypted at rest is not protected** — the glob picks by "
            "NAME, and an encrypted vars file whose name describes its contents "
            "(`group_vars/all/vault_passwords.yml`, a vaulted `*.secrets` "
            "template) is ciphertext, which committing is the whole point of "
            "Vault. When the file's content is a whole-file Ansible Vault "
            "payload (`$ANSIBLE_VAULT;1.1;AES256` or `;1.2;AES256;<label>`, then "
            "hex armour, verified over the whole file), `Read`/`Grep`/`Edit` "
            "are allowed, and so is naming it in ONE plain Bash command: "
            "`git add|commit|status|mv|rm|ls-files|check-ignore`, or `cat`, "
            "`head`, `tail`, `wc`, `ls`, `stat`, `file`, `cp`, `mv` — with no "
            "`&&`/`;`/`|`, no `$`/glob/`~`/backslash, every protected path it "
            "names encrypted, and each named as its own argument (a commit "
            "message naming it does not count). Everything else stays denied, "
            "including `ansible-vault view|decrypt`, any `ansible*` command "
            "and `git diff|log|show|blame`, because Ansible finds the vault "
            "password from its config without the command naming it. The "
            "check runs on EVERY call with no cache: after `ansible-vault "
            "decrypt` the same path is fully protected again. A file it "
            "cannot read, one over 4 MiB, a symlink out of the project, or "
            "YAML with only inline `!vault` values stays protected. Authoring "
            "a script that names an encrypted file stays denied: the script "
            "runs later, when the file may be plaintext.\n\n"
            "**Acceptance fixtures: `hooks-daemon acceptance-fixture` is the one "
            "route.** This guard's vault probes need a file at a protected name, "
            "and the guard denies writing it through Bash. Run "
            f"`{_wrapper('acceptance-fixture')} setup <N|title>` (then `cleanup`): "
            "it performs only that playbook block's own vetted commands, inside "
            "`untracked/acceptance/`, through no symlink. Never reach a fixture "
            "another way.\n\n"
            "**Code Mode: a REPL script's own file reads are judged by the "
            "script's text only.** The REPL's file API reads with no `Read` "
            "event, so the guard judges the script (`PreToolUse:REPL`) before "
            "it runs: a protected path written literally in it (string escapes "
            "decoded) is denied under R-SECRET-READ, as a `Read` of that path "
            "is. A path computed at run time (variables, function results) is "
            "NOT judged. The script's own Bash calls (the `$` tag) and "
            "`tools.*(...)` calls are left out of that scan: each fires its own "
            "PreToolUse and is judged there as usual, so running "
            "`hooks-daemon secret-meta <path>` from a script works as it does "
            "in Bash.\n\n"
            "**What the guard could not judge is ALLOWED, with a loud "
            "advisory — never denied** (the owner's ruling). A cap or the scan "
            "deadline reached, an unresolved variable, a command it cannot "
            "parse, a working directory it cannot place, or the index of "
            "protected files not built yet: no deny is issued, because a deny "
            "would depend on tree size, host load or how a command happens to "
            "be spelt. A protected path literally in the command is still "
            "denied, and the `sensitive_content` commit gate stays the "
            "backstop for secrets reaching git.\n\n"
            "**Honest limits — this is defence in depth, not a sandbox.** "
            "Literal path mentions are reliably denied. Heuristics catch glob "
            "tokens (`cat .vault-p*`), `~`/`$HOME` spellings and symlink "
            "aliases; a glob (`cat keys/*`), a `Grep` on a directory and a "
            "recursive Bash search (`grep -r`, `rg`, `git grep`) are judged "
            "against an INDEX of the protected files that exist, built at "
            "session start and refreshed in the background, so a protected "
            "file created since the last build is not seen until the next "
            "one. A recursive read that FOLLOWS links below its root "
            "(`grep -R`, `rg -L`, `find -L`, `find -exec`, `zip`, `tar`, `cp`) "
            "is also judged on what lies behind each link, so a seeded "
            "worktree link to a protected file or directory denies it; use "
            "`grep -r` or `rg` on a named directory (not a glob, whose "
            "expansion they follow), which follow no link below their root. "
            "A glob of only wildcards (`ls */*/*`) names no place and is "
            "not judged. NOT covered: "
            "string-assembled paths, shell state carried across invocations, "
            "pre-existing hard links or copies made before the guard was "
            "enabled (realpath cannot see them), pre-existing scripts/binaries "
            "that open the file internally, and a look-alike consumer created "
            "in-session (the allowlist matches the command's BASENAME, so a "
            "local wrapper named `ansible` is indistinguishable from the real "
            "one). **An unblocked evasion is NOT permission** — the policy is "
            "that the contents never enter context, by any route. Only "
            "OS-level controls (chmod 600, separate user, encryption at rest) "
            "truly guarantee that; set them too.\n\n"
            "**`*.secret*` is intentionally broad** (a deliberate project "
            "decision): any Bash token merely CONTAINING `.secret` trips it, "
            "so a repo-wide grep for the string `.secret` can be denied. "
            "Path-like tokens (a `/`, a leading `.`, `~` or `$`), globs and "
            "variables are still judged by the pattern alone. A BARE dotted "
            "word (`app.secret.key`, a setting key or a module-name string "
            'such as `logging.getLogger("pkg.x_secret_guard")`) counts only '
            "when it names a file that exists, is in the protected-file "
            "index, or is the operand of a file-opening command or call "
            "(`cat`, `cp`, `source`, a redirect target, `open(...)`, "
            "`Path(...)`). A word with no dot (an underscore identifier such "
            "as a test name) gets no such narrowing: it is judged by the "
            "pattern alone. A quoted multi-word argument whose WHOLE text "
            "names a file that is there or indexed always counts. "
            "Recorded residual risk: a file that does not exist, "
            "is not indexed and is read by a command outside the opening list "
            "is allowed. To work around a false positive: ask the "
            "user, scope the search to exclude the protected file, or have a "
            "human narrow the config (`mode: replace` with a tighter list).\n\n"
            "**A quoted message is not a mention, narrowly (Bash commands "
            "only; authored script content never).** When the WHOLE Bash "
            "command is ONE statement, a GLOB inside its literal-quoted text is "
            "not judged (a literal protected name still is): `echo` with no "
            "option, `git commit` with one `-m` message (beside `-a`/`-s`/`-q`/"
            "`-n`/`--allow-empty` only), or `gh issue|pr create` with one `--body` "
            "and/or `--title`. A pipe, chain, redirect, substitution, backslash, "
            "any other word or option, or a non-ASCII character outside the "
            "quotes voids it. `printf` is not covered there.\n\n"
            "**A teamchat message on stdin is not judged at all (Bash "
            "commands only).** For the message verbs `say`, `reply`, "
            "`report`, `thread`, `ask-human`, `close` and `retitle`, when the "
            "WHOLE command is one statement fed by exactly one quoted heredoc "
            "(`teamchat report <<'EOF'`, nothing after the closing line), one "
            "single-quoted here-string (`<<< '...'`) or one `printf`/`echo` of "
            "literal quoted words piped in by a single `|`, the message text is "
            "not judged; the teamchat words (a `--ref path:...`, a member name) "
            "still are. Any other verb, a pipe out, chain, redirect, "
            "substitution, variable, unquoted heredoc, wrapper, assignment, "
            "unknown flag, or a producer that opens a file voids it. Residual "
            "risk: a sink that wrote its stdin to a file; teamchat does not.\n\n"
            "A deny names the CLASS of path matched and the token's line and "
            "column, never the glob.\n\n"
            "**Authoring a script that references a protected path is also "
            "denied** (the write-then-execute route). Markdown/prose naming a "
            "protected file stays writable. A script the guard cannot place "
            '(`cd "$R"`, `tar -C "${R}"` with an unfinished link scan) is DENIED, '
            "because running a script is never denied for its content: a new script git does "
            "not track that names a protected path only brings a warning. The denial "
            "names the directory change and the first word it could not place, "
            "with its line and column. Write the script with literal "
            "directories, or run the commands directly where the Bash route can "
            "judge them.\n\n"
            "**There is NO escape hatch** — no `MUST_..._BECAUSE`. An agent that "
            "can type its own justification has self-authorised disclosure. Only "
            "a HUMAN may lift protection, by editing the handler's config. Ask; "
            "do not work around the block."
        )

    def get_acceptance_tests(self) -> list[Any]:
        from claude_code_hooks_daemon.constants.tools import ToolName
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            RecommendedModel,
            TestType,
            ToolPayload,
        )

        # The default globs match on BASENAME, so the probe can sit in the
        # gitignored acceptance directory and still trip `*.vault-password`. No
        # file is created: the deny is decided from the path.
        protected_read_probe = ToolPayload(
            tool_name=ToolName.READ,
            tool_input={
                "file_path": (
                    "$CLAUDE_PROJECT_DIR/untracked/acceptance/"
                    "acceptance-test-secret-guard/fixture.vault-password"
                )
            },
        )

        return [
            AcceptanceTest(
                title="secret_file_guard - blocks Read of a protected path",
                command=protected_read_probe.as_instruction(),
                tool_payload=protected_read_probe,
                description="Read of a path matching a protected glob is denied.",
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"BLOCKED \[R-SECRET-READ\]", r"secret-meta"],
                safety_notes="Dummy path only — never a real secret; deny path, no read happens",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
            AcceptanceTest(
                title="secret_file_guard - blocks Bash cat of a protected path",
                command="cat /tmp/fixture.vault-password",
                dispatch_as_bash=True,
                description="Any Bash mention of a protected path is denied.",
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"BLOCKED \[R-SECRET-BASH-MENTION\]",
                    r"NO escape hatch",
                ],
                safety_notes="Dummy path — the file need not exist; deny fires on the mention",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
            AcceptanceTest(
                title="secret_file_guard - blocks an interpreter one-liner",
                command="python3 -c \"print(open('/tmp/fixture.vault-password').read())\"",
                dispatch_as_bash=True,
                description="Deny-by-default catches interpreter one-liners uniformly.",
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"BLOCKED \[R-SECRET-BASH-MENTION\]"],
                safety_notes="Dummy path — deny fires before anything runs",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
            AcceptanceTest(
                title="secret_file_guard - allows the secret-meta helper",
                command=f"{_wrapper('secret-meta')} /tmp/fixture.vault-password",
                dispatch_as_bash=True,
                description=(
                    "The metadata helper is the sanctioned presence/metadata route and must pass."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="Reports metadata JSON only; never content",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
            AcceptanceTest(
                title="secret_file_guard - echo buys no exemption",
                command=(
                    "echo would-run: ansible-playbook --vault-password-file "
                    "/tmp/fixture.vault-password site.yml"
                ),
                dispatch_as_bash=True,
                description=(
                    "Unlike sed_blocker, wrapping a protected-path mention in "
                    "`echo` is NOT exempt — this command is DENIED (the head is "
                    "`echo`, not an allowlisted consumer, so flag position buys "
                    "nothing). The fixture basename must match a default glob "
                    "(`*.vault-password`) for the mention to register. (The bare "
                    "`ansible-playbook --vault-password-file <path> ...` form, "
                    "path in flag position, is the consumer-allowlist ALLOW "
                    "case; it needs ansible installed to run to completion.)"
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"BLOCKED \[R-SECRET-BASH-MENTION\]"],
                safety_notes=(
                    "Demonstrates the no-echo-exemption rule; the bare "
                    "`ansible-playbook --vault-password-file <path> ...` form is the "
                    "ALLOW case (requires ansible installed to run to completion)"
                ),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
            AcceptanceTest(
                title="secret_file_guard - allows naming an encrypted vault file",
                command=f"cat {_PROBE_ENCRYPTED_FILE}",
                dispatch_as_bash=True,
                description=(
                    "A protected-glob match whose content is a whole-file Ansible "
                    "Vault payload is ciphertext, so a plain command naming it is "
                    "allowed (Plan 00459)."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                setup_commands=[
                    f"mkdir -p {_PROBE_ENCRYPTED_DIR}",
                    f"printf '{_PROBE_VAULT_PRINTF}' > {_PROBE_ENCRYPTED_FILE}",
                ],
                cleanup_commands=[f"rm -rf {_PROBE_DIR}/encrypted"],
                safety_notes=(
                    "Dummy vault payload: the right shape, but nothing is encrypted "
                    "and no key exists. The setup names a protected path, which the "
                    "guard itself denies through the Bash tool. Run it with "
                    "`hooks-daemon acceptance-fixture setup '<this title>'` (and "
                    "`cleanup` after): the one sanctioned route, which performs this "
                    "block's own commands inside untracked/acceptance/ and nothing else"
                ),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
            AcceptanceTest(
                title="secret_file_guard - blocks the same vault file decrypted in place",
                command=f"cat {_PROBE_DECRYPTED_FILE}",
                dispatch_as_bash=True,
                description=(
                    "The decrypted twin of the encrypted probe: the same name, "
                    "plaintext content. The content check runs on every call, so it "
                    "is protected again (Plan 00459)."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"BLOCKED \[R-SECRET-BASH-MENTION\]"],
                setup_commands=[
                    f"mkdir -p {_PROBE_DECRYPTED_DIR}",
                    f"printf 'dummy_password: not-a-real-secret\\n' > {_PROBE_DECRYPTED_FILE}",
                ],
                cleanup_commands=[f"rm -rf {_PROBE_DIR}/decrypted"],
                safety_notes=(
                    "Dummy plaintext, never a real secret; the deny fires before "
                    "anything is read, and also fires when the setup was not run"
                ),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
        ]
