"""SensitiveContentHandler - block Write/Edit content matching configured
sensitive patterns or a gitignored secret word list (Plan 00201).

Two independent sources:

- **Public patterns** (``options.public_patterns``): named regexes declared
  in ``.claude/hooks-daemon.yaml`` (paths, non-placeholder home dirs, session
  UUIDs, profanity, ...). The reason names the PATTERN and WHERE it matched
  (path, line, git field, ``gh`` body) but never WHAT matched: the reason is
  written to the transcript, so echoing the match would put the value there.
- **Secret word list** (``options.secret_word_list_path``, default
  ``.claude/block-words.secret``): plain text, one gitignored term per line.
  A match here must NEVER reveal the term or its surrounding context — only
  a 1-based index into the (gitignored, hence meaningless-without-it) file.
  All loading/matching for this source is delegated to
  ``utils/secret_redaction.py``, the ONE place the raw terms are ever read.

Threat model: a deny ``reason`` is shown to the user, written to the session
transcript, and may be pasted into a bug report — so it is exactly as public
as this repo's own source code.

Surfaces, all judged by the same two sources (Plan 00362 Task 2.4 made the
last two part of this ONE guard rather than a sibling):

- ``Write``/``Edit`` — the path and the added text.
- ``git`` metadata commands — the command line (messages, refs, identity).
- ``git commit`` — the ADDED lines of what the commit would record (Plan
  00252 Phase 3). A file that arrived by ``mv``/``cp`` and was staged never
  passed a Write/Edit; the commit is the last moment it can be stopped
  without a history rewrite. Only the path and the entry index are ever
  reported, never a line.
- ``gh issue|pr comment|create|edit`` — the body, inline or from
  ``--body-file``/``-F`` (Plan 00264 Question 7). A GitHub comment is more
  public than a commit and nothing can retract it.
"""

import logging
import os
import re
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any, ClassVar, Final, NamedTuple

from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, HookInputField, Priority
from claude_code_hooks_daemon.constants.dbf import DefectClass
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.constants.tools import ToolName
from claude_code_hooks_daemon.core import Decision, GatingResult, get_data_layer
from claude_code_hooks_daemon.core.dispatch_cancellation import is_dispatch_cancelled
from claude_code_hooks_daemon.core.handler import WorkspaceScope
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.scratch_ttl import path_without_session_dir_name
from claude_code_hooks_daemon.core.utils import split_heredocs
from claude_code_hooks_daemon.remote_docs.provenance import (
    is_faithful_vendored_copy,
    is_remote_tree_document,
)
from claude_code_hooks_daemon.utils import linear_shlex
from claude_code_hooks_daemon.utils import secret_file_matching as sfm
from claude_code_hooks_daemon.utils import secret_redaction as sr
from claude_code_hooks_daemon.utils.command_evasion import (
    OPTIONAL_PATH,
    git_subcommand_index,
    normalise_line_continuations,
)
from claude_code_hooks_daemon.utils.commit_location import (
    ALTERNATE_LOCATION_REPHRASE,
    alternate_git_location,
    alternate_location_cause,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.fake_values import (
    REGISTRY_RELATIVE_PATH,
    FakeValuesError,
    FakeValuesRegistry,
    load_fake_values,
)
from claude_code_hooks_daemon.utils.git_commit_parsing import (
    COMMIT_TREE,
    MAX_EVAL_NESTING,
    CommitForm,
    CommitReading,
    command_words,
    commit_tree_runs,
    commits_working_tree,
    evaluated_string,
    git_invocations,
    read_commit_form,
    shell_input_texts,
    with_plumbing_commit,
)
from claude_code_hooks_daemon.utils.git_facts import (
    NO_RELATIVE,
    GitFactsBase,
    commit_directory,
    commit_facts,
)
from claude_code_hooks_daemon.utils.git_repo import GitRepo, run_git
from claude_code_hooks_daemon.utils.message_files import (
    COMMAND_SEPARATORS,
    STATEMENT_SEPARATORS,
    MessageFile,
    message_file_writers,
    message_places,
    pipeline_input_names,
    read_message_files,
    read_message_input_files,
    read_named_files,
)
from claude_code_hooks_daemon.utils.path_containment import path_relative_to
from claude_code_hooks_daemon.utils.path_exclusion import (
    handler_excludes_path,
    resolve_project_root,
)
from claude_code_hooks_daemon.utils.path_predicates import read_text_or_reason
from claude_code_hooks_daemon.utils.realpath import has_symlink_loop, realpath
from claude_code_hooks_daemon.utils.scratch_dir import acceptance_path
from claude_code_hooks_daemon.utils.shell_segmentation import split_unquoted
from claude_code_hooks_daemon.utils.simple_commands import substitution_bodies
from claude_code_hooks_daemon.utils.staging_simulation import (
    INCOMPLETE_SIMULATION_REPHRASE,
    SimulationIncompleteError,
    simulated_staging,
)
from claude_code_hooks_daemon.utils.unknown_verdict import (
    unknown_verdict_allow,
    with_unknown_verdict,
)

_LOGGER = logging.getLogger(__name__)

# Two independent rules (Plan 00116, Decision B). Both withhold the matched
# text; they differ in what they may name instead -- a public-pattern deny
# names the pattern and the location, a secret-word-list deny names only an
# entry index. `Rule.verbose` for both is STATIC boilerplate only; the actual
# diagnostic is invocation-specific and is appended in `handle()`, never baked
# into a Rule, so that append path is where the no-echo contract is enforced.
_RULE_PUBLIC_PATTERN = Rule(
    rule_id=RuleID.SENSITIVE_PUBLIC_PATTERN,
    blocked="content matching a configured public pattern",
    why="The pattern is a named signal; what it matched is withheld so the value never reaches the transcript",
    fix="Find the content at the cited location, then remove or replace what the named pattern matches",
    verbose=(
        "Public patterns are named regexes declared in `.claude/hooks-daemon.yaml`. "
        "The pattern name and where it matched are shown below; the matched text is "
        "deliberately never shown, because this reason is written to the transcript."
    ),
)

_RULE_SECRET_TERM = Rule(
    rule_id=RuleID.SENSITIVE_SECRET_TERM,
    blocked="content matching a configured blocked term",
    why="A gitignored secret word list term was found in what this call would record",
    fix="Ask the user what the cited entry covers, then remove the matching text",
    verbose=(
        "The term is deliberately not shown, and the word list file "
        f"(`{sr.DEFAULT_SECRET_WORD_LIST_PATH}`) is itself read-protected by "
        "secret_file_guard — do not try to open it. Only an entry INDEX is cited "
        "below, which is meaningless without the gitignored file itself."
    ),
)

_FIELD_FILE_PATH: Final[str] = "file_path"

# Public-safe location labels for a public-pattern deny. A match is never
# named -- only the pattern and where it was found (owner ruling, issue #92).
_EDITED_TEXT_SCOPE: Final[str] = "of the edited text"
_UNLOCATED: Final[str] = "the text this call would record"
_LOCATION_FILE_PATH: Final[str] = "the file path of this write"
_LOCATION_COMMAND_TEXT: Final[str] = "text written by this command (message or body file content)"
_LOCATION_GH_BODY: Final[str] = "the inline `gh` body, title or description on the command line"
_GIT_FIELD_BY_SUBCOMMAND: Final[dict[str, str]] = {
    "commit": "the commit message",
    "tag": "the tag name or message",
    "branch": "the branch name",
    "checkout": "the branch name",
    "switch": "the branch name",
    "config": "the author identity",
    "merge": "the merge message",
}
_LOCATION_WITHHELD: Final[str] = "a path whose own name also matches the pattern (not shown)"
_OFFSET_KEY: Final[str] = "_offset"

# Headline wording for the NUL-byte deny, which cannot say "matched a
# pattern" because nothing was matched: the write could not be checked.
_NUL_BYTE_BLOCKED: Final[str] = "a write whose file_path embeds a NUL byte"
_WORD_LIST_REPHRASE: Final[str] = (
    "To have it checked, restore read access to the secret word list (or remove it to opt out)."
)
_STAGED_TREE_SUBJECT: Final[str] = "the staged tree"
_FIELD_CONTENT: Final[str] = "content"
_FIELD_NEW_STRING: Final[str] = "new_string"
_FIELD_COMMAND: Final[str] = "command"

# Neutral label for the offending thing named in a deny reason: a file path for
# Write/Edit, a command line for Bash. It was "File:" while only file writes
# were guarded, which now reads as a lie half the time.
_SUBJECT_LABEL: Final[str] = "Offending input"
_WORD_LIST_UNREADABLE_FINDING: Final[str] = (
    "cannot be checked: the secret word list exists but cannot be read"
)

# Git METADATA write surfaces. Contents and paths are only two of the seven
# places a term can enter a repository; the other five are metadata, and every
# one of them arrives as a Bash `git` invocation:
#
#   commit   -> commit messages          (filter-repo: --replace-message)
#   config   -> author/committer identity(filter-repo: --mailmap)
#   tag      -> tag names AND messages   (filter-repo: manual re-tag)
#   branch   -> branch names             (filter-repo: manual rename)
#   checkout -> `-b` creates a branch
#   switch   -> `-c` creates a branch
#   merge    -> `-m` writes a merge commit message
#
# Gated on a `git` invocation, never on the bare subcommand word: "commit",
# "tag" and "branch" are ordinary English, so matching them alone would deny
# any sentence mentioning a branch.
_GIT_EXECUTABLE: Final[str] = "git"
_GIT_METADATA_WRITE_SUBCOMMANDS: Final[tuple[str, ...]] = (
    "commit",
    "config",
    "tag",
    "branch",
    "checkout",
    "switch",
    "merge",
)

# Read-only git operations that TAKE a ref/pattern as an operand, so a term on
# the command line means the caller is INSPECTING one, not creating one. These
# must stay allowed: searching for a term and removing it are exactly the work
# of cleaning a repository, and a guard that blocks its own remedy gets
# switched off.
#
# Only the subcommands that have a LISTING form honour these. A flag word inside
# a commit message (`git commit -m 'add --list'`) is a message, not a listing,
# so `commit`, `checkout`, `switch` and `merge` never take the exemption.
_GIT_READ_ONLY_FLAGS: Final[tuple[str, ...]] = ("--grep", "--list", "-l")
_GIT_LISTING_SUBCOMMANDS: Final[tuple[str, ...]] = ("tag", "branch")

# `git config` records an identity only when it ASSIGNS a value. These flags
# read or remove, and removal puts nothing into a repository.
_GIT_CONFIG_SUBCOMMAND: Final[str] = "config"
_GIT_CONFIG_NON_ASSIGNING_FLAGS: Final[tuple[str, ...]] = (
    "--get",
    "--get-all",
    "--get-regexp",
    "--get-urlmatch",
    "--list",
    "-l",
    "--show-origin",
    "--show-scope",
    "--unset",
    "--unset-all",
    "--remove-section",
    "--rename-section",
)
_GIT_CONFIG_ASSIGNING_FLAGS: Final[tuple[str, ...]] = ("--add", "--replace-all")
# `git config <key> <value>`: a key and a value are two operands.
_GIT_CONFIG_ASSIGNMENT_OPERANDS: Final[int] = 2

# `git branch -d <name>` / `git tag -d <name>` remove a ref: the name already
# exists and nothing new is recorded, so deleting a term-bearing branch or tag
# is the remedy, not a leak.
_GIT_REF_DELETE_FLAGS: Final[tuple[str, ...]] = ("-d", "-D", "--delete")

_GIT_COMMIT_SUBCOMMAND: Final[str] = "commit"

# Everything after `--` is an operand, so a pathspec named `-a` is a file.
_END_OF_OPTIONS: Final[str] = "--"

# Staged-content bounds (Plan 00252 Task 3.2: decide the limit here rather
# than meet it as a timeout in the field). A single file whose ADDED lines
# exceed the per-file bound is stood down and logged by path; once the
# running total passes the whole-commit bound, the remaining files are stood
# down too. Neither is scanned partially: either a file was judged in full
# or the log says it was not. 512 KiB is far above any prose or source file
# and well inside what the term matcher handles in milliseconds; a generated
# artefact or vendored bundle past it is what the bound is for.
MAX_STAGED_FILE_BYTES: Final[int] = 512 * 1024
MAX_STAGED_TOTAL_BYTES: Final[int] = 4 * 1024 * 1024

# `git diff --diff-filter=ACMT`: Added, Copied, Modified, Type-changed (a
# symlink becoming a regular file or the reverse). A deleted path
# introduces no content. `--no-renames` turns a rename into a delete plus an
# add, so a renamed file's destination is an addition and all its lines are
# scanned (rename status `R` is not in ACM). `--no-ext-diff` and
# `--no-textconv` keep the patch the raw blob text rather than a configured
# driver's rendering of it. `--unified=0` drops context lines so only the
# ADDED lines (`+`) are ever read -- removing a term must never be blocked,
# and unchanged neighbours are not this commit's doing.
_DIFF_FILTER: Final[str] = "ACMT"
# `--text` stops a `-diff`/`binary` attribute turning a text file into
# "Binary files differ"; the explicit prefixes make the patch headers the same
# whatever `diff.noprefix` or `diff.mnemonicPrefix` say.
_DIFF_FLAGS: Final[tuple[str, ...]] = (
    "--no-renames",
    "--no-ext-diff",
    "--no-textconv",
    "--text",
    "--src-prefix=a/",
    "--dst-prefix=b/",
)
_DIFF_HUNK_PREFIX: Final[str] = "@@"

# What a commit records, as a `git diff` target: the index for a plain
# commit, the working tree against HEAD for `git commit -a`.
_INDEX_TARGET: Final[str] = "--cached"
_WORKING_TREE_TARGET: Final[str] = "HEAD"
# How a parent's line starts in the header of a commit object.
_PARENT_LINE: Final[str] = "parent "
# What an amending commit keeps of the commit it replaces: that commit against its parent.
_REPLACED_COMMIT_TARGET: Final[str] = "replaced"
_DIFF_HEADER_PREFIX: Final[str] = "diff --git "
_DIFF_ADDED_PREFIX: Final[str] = "+"
_DIFF_FILE_HEADER_PREFIX: Final[str] = "+++ "
_DIFF_PATH_PREFIX: Final[str] = "b/"

# `git diff --numstat -z`: one `<added>\t<deleted>\t<path>\0` record per path,
# line counts only and no content at all. This is the SIZING question the
# bounds above are decided from, asked before any file's text is fetched.
_NUMSTAT_FLAG: Final[str] = "--numstat"
_NUL_TERMINATED_FLAG: Final[str] = "-z"
_NUMSTAT_FIELD_SEPARATOR: Final[str] = "\t"
_NUMSTAT_FIELD_COUNT: Final[int] = 3
_NUMSTAT_BINARY_COUNT: Final[str] = "-"
_UNKNOWN_LINE_COUNT: Final[int] = -1
_PER_FILE_BOUND_REASON: Final[str] = "over the per-file size bound"
_COMMIT_BOUND_REASON: Final[str] = "past the whole-commit size bound"
_POINTER_REASON: Final[str] = "a large-file pointer: its content is stored outside the commit"
# The added lines of a new or changed large-file pointer, and nothing else. A change
# leaves the version line, and sometimes the size, as it was (GitHub #1086).
_LARGE_FILE_POINTER: Final[re.Pattern[str]] = re.compile(
    r"(?:version https://\S+\n)?(?:ext-\d\S* \S+\n)*oid sha256:[0-9a-f]{64}\n?(?:size \d+\n?)?"
)
_STAND_DOWN_NAMED_PATHS: Final[int] = 3
_STAND_DOWN_REPHRASE: Final[str] = (
    "Review the unscanned files by hand, or commit those over a size bound separately; "
    "this guard warns about a file it did not scan and never blocks on it."
)
# A commit made with plumbing (GitHub #1087).
_PLUMBING_SUBJECT: Final[str] = "git commit-tree"
_PLUMBING_UNCHECKED: Final[str] = (
    "the content of the commit `git commit-tree` makes, whose tree this command does not write"
)
_PLUMBING_REPHRASE: Final[str] = "Make the commit with `git commit`, so its content is scanned."
_BLOB_SIZE_ARGS: Final[tuple[str, ...]] = ("cat-file", "-s")
_NUL: Final[str] = "\0"
_UNIFIED_ZERO_FLAG: Final[str] = "--unified=0"

# A staged path is handed straight back to git as a pathspec, so git must not
# read any of it as pathspec MAGIC: a file genuinely named `:(icase)x` or
# `*.log` is a name, not a pattern.
_LITERAL_PATHSPECS_FLAG: Final[str] = "--literal-pathspecs"

# One diff invocation can only carry so many pathspecs before the kernel
# refuses the exec, and `run_git` reports that as a non-zero return code --
# which this handler reads as "no staged diff". Chunking keeps every call far
# inside any ARG_MAX, so a commit staging thousands of files is judged rather
# than silently standing the guard down.
_MAX_PATHSPEC_ARGV_BYTES: Final[int] = 64 * 1024

# The size a path counts for when it cannot be read: non-zero, so the path is
# fetched and judged rather than dropped.
_UNREADABLE_SIZE_BYTES: Final[int] = 1

# `run_git` decodes git's output with ``errors="replace"``, so a path carrying
# a byte that is not valid UTF-8 comes back bearing this character and can no
# longer be handed to git as a pathspec — it would match nothing, and the file
# would go unscanned with no record. Narrowing the question is an
# optimisation; the guard is not, so such a commit asks the unrestricted
# question instead.
_REPLACEMENT_CHARACTER: Final[str] = "�"

# The C escapes git writes when it quotes a path (`quote_c_style`), plus its
# three-digit octal form for any byte outside printable ASCII. Decoding is a
# byte operation: `\303\251` is ONE character in UTF-8, not two.
_C_QUOTE_ESCAPES: Final[dict[str, int]] = {
    "a": 0x07,
    "b": 0x08,
    "f": 0x0C,
    "n": 0x0A,
    "r": 0x0D,
    "t": 0x09,
    "v": 0x0B,
    "\\": 0x5C,
    '"': 0x22,
}
_OCTAL_ESCAPE_DIGITS: Final[int] = 3
_OCTAL_DIGITS: Final[str] = "01234567"

# `gh` subcommands that PUBLISH a body to GitHub. `view`/`list`/`checkout`
# read; `gh api` is deliberately outside this surface (its `-F` means a
# field, and a body there is one generic parameter among many), so it is
# documented as uncovered rather than half-covered.
_GH_EXECUTABLE: Final[str] = "gh"
# `OPTIONAL_PATH` because `/usr/bin/gh issue create` publishes exactly what
# `gh issue create` publishes, and this is the surface no history rewrite can
# retract. The LEFT boundary is kept rather than relaxed to `\b`: `\b` matches
# inside `foo-gh`, which would have the guard judging a command that is not
# `gh`. Path-qualified, not loosely-anchored.
# The declared inventory of `gh` surfaces that PUBLISH a body, as
# `<noun> <verb>` pairs. A hand-maintained list, and deliberately so: no rule
# can read `gh`'s help and decide which verbs are irreversible, so the honest
# form is a table a human owns. Plan 00412 class 10 —
# `irreversible-publication-surface-inventory`.
#
# `release`/`gist`/`repo` were absent while `issue`/`pr` were covered, so
# `gh release create --notes` published unscanned. Adding a publishing verb to
# `gh` means adding it here; the pairing is asserted by
# `TestGhBodySurface::test_every_irreversible_publication_surface_is_scanned`.
#
# `repo edit` is here for `--description`, and `pr review` for `--body`. Both
# carry prose to a public page. The read-only verbs (`list`, `view`, `status`)
# are absent by construction rather than by exclusion: reading is never blocked.
_GH_PUBLISHING_SURFACES: Final[tuple[tuple[str, str], ...]] = (
    ("issue", "comment"),
    ("issue", "create"),
    ("issue", "edit"),
    ("pr", "comment"),
    ("pr", "create"),
    ("pr", "edit"),
    ("pr", "review"),
    ("release", "create"),
    ("release", "edit"),
    ("gist", "create"),
    ("repo", "edit"),
)

#: The flags that carry the published prose. A surface invoked with NONE of
#: them publishes no text — `gh pr review --approve` records an approval, and
#: denying it would refuse a command that has nothing to leak. `--title`/`-t`
#: is here because a title is prose on the same irretractable public page a
#: body is (`gh issue create --title <term>` publishes it with no `--body`
#: at all); `-d` is the short form of `--desc` (`gh gist create -d <term>`).
_GH_BODY_FLAGS: Final[str] = (
    r"--body|-b\b|--notes|--desc(?:ription)?|--title|-t\b|-d\b" r"|--body-file|-F\b|--notes-file"
)

_GH_SURFACE_ALTERNATION: Final[str] = "|".join(
    noun + r"\s+" + verb for noun, verb in _GH_PUBLISHING_SURFACES
)

_GH_BODY_PATTERN: Final[re.Pattern[str]] = re.compile(
    rf"(?:^|[\s;&|(]){OPTIONAL_PATH}gh\s+"
    rf"(?:{_GH_SURFACE_ALTERNATION})"
    # `[\s\S]*` rather than `.*`: a backslash-continued `gh` command puts the
    # body flag on the NEXT line, and `.` stops at a newline. Narrowing the
    # surface list by requiring a body flag must not simultaneously narrow it
    # by line — that would let a multi-line publish escape a guard the
    # single-line form still trips.
    rf"\b(?=[\s\S]*(?:{_GH_BODY_FLAGS}))"
)
# `--body-file <path>` / `--body-file=<path>` / `-F <path>`, bare or quoted.
_GH_BODY_FILE_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"(?:--body-file|-F)(?:\s+|=)(?:\"([^\"]+)\"|'([^']+)'|(\S+))"
)
_STDIN_BODY_FILE: Final[str] = "-"
# A body file larger than this is skipped rather than read (the same bound
# `github_auto_close_keywords` applies to its message files).
_MAX_BODY_FILE_BYTES: Final[int] = 65_536
_BODY_FILE_ENCODING: Final[str] = "utf-8"
_BODY_FILE_DECODE_ERRORS: Final[str] = "replace"

_PATTERN_KEY_NAME: Final[str] = "name"
_PATTERN_KEY_PATTERN: Final[str] = "pattern"
_PATTERN_KEY_DESCRIPTION: Final[str] = "description"


class _DispatchKey(NamedTuple):
    """What tells one tool call's haystacks apart from another's.

    Derived from the call's own CONTENT, never from the address of the dict
    carrying it. ``id()`` is unique only among LIVE objects, and the daemon
    frees each event's dict when its dispatch ends -- so a later dict
    allocated at that address compares equal to an address-derived key and
    the handler answers the new event from the previous event's text. The
    daemon also dispatches on a thread pool, so one handler instance is
    genuinely shared between concurrently allocating events.

    ``cwd`` is part of the key because the staged-diff surface belongs to a
    REPOSITORY: the same commit command in another worktree is a different
    call with different content.
    """

    session_id: str
    cwd: str
    tool_name: str
    subject: str
    body: str


class _StagedSelection(NamedTuple):
    """Which staged paths are worth fetching, decided from line counts alone.

    ``not_scanned`` lists every path a bound kept out of the fetch with the
    bound that did it, so the scan reports ONE advisory naming how many files
    it did not judge and the first few -- whether the sizing pass or the exact
    byte count is what stopped them.

    ``narrowable`` is False when some selected path cannot be handed back to
    git as a pathspec, in which case the whole diff is fetched and filtered
    here instead. That costs the peak this selection exists to bound, and is
    the deliberate trade: a narrower question is an optimisation, judging
    every staged path is not.
    """

    paths: list[str]
    not_scanned: list[tuple[str, str]]
    narrowable: bool


class _ScanPass(NamedTuple):
    """One question put to git about what a commit records.

    ``target`` is the ``git diff`` target the added lines are taken against.
    ``pathspecs`` restrict the question to the paths a pathspec commit names,
    asked from ``directory`` because those are relative to the command's own
    directory. ``skip`` leaves out paths another pass answers for: under
    ``--include`` the index pass must not read a named path's staged content,
    which the commit replaces with the working tree's. ``env`` points git at the
    index a same-command ``git add`` leaves (ledger 00474 N246). ``base`` is the
    tree the commit is compared with: HEAD, or for an amending commit the parent
    of the commit it replaces (#1089).
    """

    target: str
    pathspecs: tuple[str, ...] = ()
    directory: Path | None = None
    skip: frozenset[str] = frozenset()
    env: Mapping[str, str] | None = None
    base: str | None = None

    def diff_target(self) -> tuple[str, ...]:
        """The ``git diff`` words that ask for this pass."""
        if self.base is None:
            return (self.target,)
        if self.target == _INDEX_TARGET:
            return (_INDEX_TARGET, self.base)
        if self.target == _REPLACED_COMMIT_TARGET:
            return (self.base, _WORKING_TREE_TARGET)
        return (self.base,)


def _amended_base(repo_root: Path) -> str | None:
    """The tree an amended commit of ``repo_root`` adds to; None to compare with HEAD.

    HEAD's parent, or the empty tree when HEAD is the first commit. A merge is compared
    with HEAD: against one parent it would show everything the other one brought. So is a
    commit whose parent this clone lacks. The parents are read from the commit itself, since
    in a shallow clone git lists none for the oldest commit it holds.
    """
    commit = run_git(repo_root, "cat-file", "commit", "HEAD")
    if commit.returncode != 0:
        return None
    header = commit.stdout.partition("\n\n")[0].splitlines()
    parents = [line.split()[1] for line in header if line.startswith(_PARENT_LINE)]
    if parents:
        held = run_git(repo_root, "cat-file", "-e", f"{parents[0]}^{{commit}}")
        return parents[0] if len(parents) == 1 and held.returncode == 0 else None
    empty = run_git(repo_root, "hash-object", "-t", "tree", os.devnull)
    return (empty.stdout.strip() or None) if empty.returncode == 0 else None


class _Haystack(NamedTuple):
    """One piece of text a tool call would introduce, and what to call it.

    ``subject`` is what the deny reason names as the offending thing. It is
    itself redacted before it reaches a secret-term reason (a path or a
    command line can carry the term), and it is NEVER the text -- for a
    staged blob or a body file the text stays where it is and only the path
    is cited.

    ``location`` is what a PUBLIC-pattern deny names as where the match is. It
    is chosen at construction and never derived from ``text`` or ``subject``,
    because a command line or a file path can itself carry the match. With
    ``report_line`` the deny also cites the 1-based line inside ``text``.

    ``public_patterns_apply`` is False only for the body of a faithful
    vendored copy (``is_faithful_vendored_copy``): upstream's bytes cannot
    carry this project's material. The secret word list judges every
    haystack regardless.
    """

    subject: str
    text: str
    public_patterns_apply: bool = True
    location: str = _UNLOCATED
    report_line: bool = False
    # Set when ``text`` is only a fragment of the file (an Edit's new_string):
    # its line numbers are not the file's, so the deny says what they count in.
    line_scope: str = ""
    # A marker rather than text: why part of what this call introduces could not
    # be read. It carries no text to scan, so the rest is still judged, and the
    # unknown part is then reported as an advisory (Plan 00478).
    unchecked: str = ""
    unchecked_rephrase: str = INCOMPLETE_SIMULATION_REPHRASE
    # Whether a deny found in ANOTHER haystack still carries this advisory: true
    # for the location one, whose point is that the judgement beside it may not
    # be the one the commit needs.
    advise_on_deny: bool = False


def _shell_tokens(command: str) -> list[str]:
    """Shell tokens of ``command``, falling back to whitespace splitting.

    An unbalanced quote is not something the shell would run either, so
    ``shlex`` raising means there is no correct tokenisation to be had. The
    naive split still locates the subcommand, and reading an extra flag out of
    it scans MORE than the commit records rather than less -- the safe
    direction for a guard.
    """
    try:
        return linear_shlex.split(command)
    except ValueError:
        return command.split()


def _commit_options(command: str) -> list[str] | None:
    """The arguments after ``commit`` of the first ``git commit`` in ``command``, else None.

    Locates the subcommand exactly as
    :meth:`SensitiveContentHandler._writes_git_metadata` does, but over SHELL
    tokens: this function also reads option VALUES, and a value is only
    distinguishable from a flag once quoting is applied. Splitting on
    whitespace made every dashed word of a quoted message an option, so
    ``git commit -m 'fix the -a flag handling'`` diffed the whole dirty
    working tree and let an UNSTAGED file deny a commit that never included
    it.
    """
    tokens = _shell_tokens(command)
    for position, token in enumerate(tokens[:-1]):
        if token != _GIT_EXECUTABLE and not token.endswith(f"/{_GIT_EXECUTABLE}"):
            continue
        subcommand_index = git_subcommand_index(tokens, position)
        if subcommand_index is None or tokens[subcommand_index] != _GIT_COMMIT_SUBCOMMAND:
            continue
        return tokens[subcommand_index + 1 :]
    # A string another shell runs (`bash -c 'git commit …'`) is one token above.
    return next(
        (
            list(run.arguments)
            for run in git_invocations(command)
            if run.subcommand == _GIT_COMMIT_SUBCOMMAND
        ),
        None,
    )


def _records_nothing(subcommand: str, arguments: list[str]) -> bool:
    """True when this metadata-capable git invocation only reads or removes.

    ``git tag -l <pattern>`` / ``git branch --list <pattern>`` take a ref pattern
    as an operand and create nothing, and ``git branch -d <name>`` removes a
    name that already exists: inspecting and cleaning, not adding. ``git config``
    records an identity only when it assigns, so any read flag, or a lone key,
    is a read. ``arguments`` are SHELL tokens, so a flag word inside a quoted
    message is part of that message and exempts nothing.
    """
    if subcommand in _GIT_LISTING_SUBCOMMANDS:
        return any(flag in arguments for flag in (*_GIT_READ_ONLY_FLAGS, *_GIT_REF_DELETE_FLAGS))
    if subcommand != _GIT_CONFIG_SUBCOMMAND:
        return False
    if any(flag in arguments for flag in _GIT_CONFIG_ASSIGNING_FLAGS):
        return False
    if any(flag in arguments for flag in _GIT_CONFIG_NON_ASSIGNING_FLAGS):
        return True
    operands = [argument for argument in arguments if not argument.startswith("-")]
    return len(operands) < _GIT_CONFIG_ASSIGNMENT_OPERANDS


def _is_git_commit(command: str) -> tuple[bool, bool]:
    """``(is a git commit, commits the working tree via -a/--all)``."""
    options = _commit_options(command)
    if options is None:
        return False, False
    return True, commits_working_tree(options)


def _is_octal_escape(text: str) -> bool:
    """True when ``text`` is a complete three-digit octal escape body."""
    return len(text) == _OCTAL_ESCAPE_DIGITS and all(digit in _OCTAL_DIGITS for digit in text)


def _unquote_diff_path(raw: str) -> str:
    """Decode git's C-quoted header path back to the real name.

    ``core.quotePath`` defaults to true, so a path carrying a non-ASCII byte,
    a quote, a backslash or a tab arrives as ``"b/caf\\303\\251.md"``: octal
    escapes, and the ``b/`` prefix INSIDE the quotes where ``removeprefix``
    cannot reach it. An undecoded key then matches no exclude glob and no
    secret-list path, so an allowlist stops working on a file-name property
    nobody would connect to it.

    An unquoted path is returned untouched: a backslash there is a literal
    character of the name, not an escape.
    """
    if len(raw) < 2 or not raw.startswith('"') or not raw.endswith('"'):
        return raw
    body = raw[1:-1]
    decoded = bytearray()
    index = 0
    while index < len(body):
        char = body[index]
        index += 1
        if char != "\\":
            decoded.extend(char.encode(_BODY_FILE_ENCODING))
            continue
        if index >= len(body):
            # A trailing lone backslash is not an escape git would emit.
            decoded.extend(b"\\")
            break
        escape = body[index]
        octal = body[index : index + _OCTAL_ESCAPE_DIGITS]
        if escape in _C_QUOTE_ESCAPES:
            decoded.append(_C_QUOTE_ESCAPES[escape])
            index += 1
        elif _is_octal_escape(octal):
            decoded.append(int(octal, 8))
            index += _OCTAL_ESCAPE_DIGITS
        else:
            decoded.extend(f"\\{escape}".encode(_BODY_FILE_ENCODING))
            index += 1
    return decoded.decode(_BODY_FILE_ENCODING, errors=_BODY_FILE_DECODE_ERRORS)


def _added_lines_by_path(diff_output: str) -> dict[str, str]:
    """Map each path in a ``--unified=0`` diff to its ADDED lines only.

    The diff is requested with ``--text``, so git prints a file's added lines
    whatever its attributes say or its first bytes hold: binary or not, every
    file's added bytes are scanned, bounded only by size.

    Structure is told from content by position, never by prefix: a ``+++ ``
    line is a file header only between a ``diff --git`` line and the first
    hunk, because inside a hunk an added line that itself begins ``++ `` prints
    as ``+++ ``. The output is split on newlines only, since
    :meth:`str.splitlines` would also split on a form feed or other separator
    inside an added line and drop the rest of it.
    """
    added: dict[str, str] = {}
    current: str | None = None
    in_file_header = False
    for line in diff_output.split("\n"):
        if line.startswith(_DIFF_HEADER_PREFIX):
            current = None
            in_file_header = True
            continue
        if line.startswith(_DIFF_HUNK_PREFIX):
            in_file_header = False
            continue
        if in_file_header and line.startswith(_DIFF_FILE_HEADER_PREFIX):
            # Git ends the header of a name holding a space with ONE tab. That
            # tab is the only thing to remove: a space is part of the name.
            target = line[len(_DIFF_FILE_HEADER_PREFIX) :].removesuffix("\t")
            current = _unquote_diff_path(target).removeprefix(_DIFF_PATH_PREFIX)
            added.setdefault(current, "")
            continue
        if current is not None and not in_file_header and line.startswith(_DIFF_ADDED_PREFIX):
            added[current] += line[len(_DIFF_ADDED_PREFIX) :] + "\n"
    return added


def configured_scanner(project_root: Path) -> Callable[[str], str | None]:
    """The project's configured text scanner (``scan_text``), built outside the hook chain.

    The handler gets ``project_root``'s configured options exactly as the
    registry would give them, and its word list is anchored to ``project_root``
    because a CLI need not have initialised the project context.

    Raises:
        ImportError, RuntimeError, OSError, ValueError, yaml.YAMLError: The
            handler or its config cannot be built; callers refuse to proceed
            unscanned.
    """
    # Imported here: the registry imports the handlers, this module among them.
    from claude_code_hooks_daemon.config.models import Config, handler_options
    from claude_code_hooks_daemon.handlers.registry import apply_handler_options

    config = Config.load_or_default(Config.project_config_path(project_root))
    options = handler_options(
        config.handlers.pre_tool_use.get(HandlerID.SENSITIVE_CONTENT.config_key)
    )
    handler = SensitiveContentHandler()
    apply_handler_options(handler, {**options, "project_root_override": project_root})
    return handler.scan_text


def _diff_additions(
    repo_root: Path, scan_text: Callable[[str], str | None], *target: str
) -> list[str]:
    """Findings for the lines a ``git diff <target>`` adds in ``repo_root``.

    Raises:
        RuntimeError: git could not produce the diff, so nothing was judged.
    """
    result = run_git(
        repo_root,
        _LITERAL_PATHSPECS_FLAG,
        "diff",
        "--no-color",
        _UNIFIED_ZERO_FLAG,
        *_DIFF_FLAGS,
        f"--diff-filter={_DIFF_FILTER}",
        NO_RELATIVE,
        *target,
    )
    if result.returncode != 0:
        raise RuntimeError(f"git diff {' '.join(target)} failed: {result.stderr.strip()}")
    findings: list[str] = []
    for relpath, added in _added_lines_by_path(result.stdout).items():
        if scan_text(relpath) is not None:
            findings.append("an added file path matches a sensitive-content rule (not shown)")
            continue
        reason = scan_text(added) if added else None
        if reason is not None:
            findings.append(f"added content of {relpath} {reason}")
    return findings


def scan_range_additions(
    repo_root: Path, scan_text: Callable[[str], str | None], base: str
) -> list[str]:
    """Findings for everything ``base..HEAD`` adds, commit messages included.

    The check ``plans push`` runs on the commits about to leave the clone, which
    catches a commit made with raw git that never met the commit gate.

    Raises:
        RuntimeError: git could not produce the diff or the log, so nothing was judged.
    """
    findings = _diff_additions(repo_root, scan_text, f"{base}..HEAD")
    log = run_git(repo_root, "log", "--format=%B%x00", f"{base}..HEAD")
    if log.returncode != 0:
        raise RuntimeError(f"git log {base}..HEAD failed: {log.stderr.strip()}")
    for message in log.stdout.split("\x00"):
        reason = scan_text(message) if message.strip() else None
        if reason is not None:
            findings.append(f"a commit message {reason}")
    return findings


def scan_index_additions(
    repo_root: Path, scan_text: Callable[[str], str | None], message: str
) -> list[str]:
    """Findings for what the index in ``repo_root`` would add, plus a commit message.

    This is the check the ``plans`` verbs call before committing on the meta
    branch, whose commits never pass through this handler's PreToolUse hook.
    ``scan_text`` is :meth:`SensitiveContentHandler.scan_text`. Each finding names
    WHERE the text matched and which rule, never the matched text, a secret word
    list term or a path that itself matches.

    Raises:
        RuntimeError: git could not produce the staged diff, so nothing was judged.
    """
    findings = _diff_additions(repo_root, scan_text, _INDEX_TARGET)
    reason = scan_text(message)
    if reason is not None:
        findings.append(f"the commit message {reason}")
    return findings


def _numstat_added_lines(numstat_output: str) -> dict[str, int]:
    """Map each path in a ``--numstat -z`` diff to its ADDED-LINE count.

    ``-z`` writes ``<added>\\t<deleted>\\t<path>\\0`` and never quotes the
    path, which is exactly what makes the name usable as a pathspec
    afterwards -- the C-quoting :func:`_unquote_diff_path` has to undo in the
    patch format never appears here.

    A rename or copy leaves the path field EMPTY and appends two further
    NUL-terminated fields, source then destination; only the destination
    carries content. Reading straight through would take the source for a
    whole record and mis-frame every record after it.

    A path git calls binary reports ``-`` for both counts, and ``--numstat``
    ignores ``--text``, so a ``-diff`` or ``binary`` attribute makes a plain
    text file report it too. The count is then unknown
    (:data:`_UNKNOWN_LINE_COUNT`): the caller sizes the blob and the patch
    pass, which does honour ``--text``, decides whether it holds a NUL byte.
    """
    added: dict[str, int] = {}
    fields = numstat_output.split(_NUL)
    index = 0
    while index < len(fields):
        record = fields[index]
        index += 1
        parts = record.split(_NUMSTAT_FIELD_SEPARATOR, _NUMSTAT_FIELD_COUNT - 1)
        if len(parts) != _NUMSTAT_FIELD_COUNT:
            continue
        count, _deleted, path = parts
        if not path:
            if index + 1 >= len(fields):
                break
            path = fields[index + 1]
            index += 2
        if count.isdigit():
            added[path] = int(count)
        elif count == _NUMSTAT_BINARY_COUNT:
            added[path] = _UNKNOWN_LINE_COUNT
    return added


def _pathspec_chunks(paths: list[str], *, narrowable: bool) -> Iterator[list[str]]:
    """``paths`` split into pathspec runs that fit comfortably in one argv.

    An EMPTY chunk means "ask about every path", which is what a name git
    cannot be given back forces. No paths at all means there is no question
    worth asking, so no chunk is yielded and no subprocess is spawned.
    """
    if not paths:
        return
    if not narrowable:
        yield []
        return
    chunk: list[str] = []
    used = 0
    for path in paths:
        cost = len(path.encode(_BODY_FILE_ENCODING, errors=_BODY_FILE_DECODE_ERRORS)) + 1
        if chunk and used + cost > _MAX_PATHSPEC_ARGV_BYTES:
            yield chunk
            chunk = []
            used = 0
        chunk.append(path)
        used += cost
    if chunk:
        yield chunk


# Compiled-pattern cache: the same handful of client public_patterns are
# matched on every Write/Edit, so translating + compiling once is worth it.
# An invalid regex is cached as None so it is never re-attempted per event.
_COMPILED_PATTERN_CACHE: dict[str, "re.Pattern[str] | None"] = {}


def compile_public_pattern(pattern: str) -> "re.Pattern[str]":
    """Compile ``pattern`` (case-insensitive), caching successes by source string.

    The strict form: a pattern that does not compile raises ``re.error``.
    Public because the ``remote-docs`` capture swapper must judge a page with
    the very regexes the guard will, yet refuse (not drop) one it cannot read.

    Raises:
        re.error: ``pattern`` is not a valid regular expression.
    """
    cached = _COMPILED_PATTERN_CACHE.get(pattern)
    if cached is not None:
        return cached
    compiled = re.compile(pattern, re.IGNORECASE)
    _COMPILED_PATTERN_CACHE[pattern] = compiled
    return compiled


def compiled_public_pattern(pattern: str) -> "re.Pattern[str] | None":
    """The guard's lenient form of :func:`compile_public_pattern`.

    A pattern that fails to compile is a documented no-match (never crashes
    the handler) — cached as ``None`` so a broken client config is not
    re-attempted on every event, and logged at WARNING once, when it is
    cached, because the guard is then narrower than its config says.
    """
    if pattern in _COMPILED_PATTERN_CACHE:
        return _COMPILED_PATTERN_CACHE[pattern]
    try:
        compiled: re.Pattern[str] | None = compile_public_pattern(pattern)
    except re.error as exc:
        log_and_continue(
            _LOGGER,
            exc,
            reason=(
                f"public pattern {pattern!r} does not compile and will never match; it is "
                "dropped, the other patterns still apply, and this warning names it"
            ),
        )
        compiled = None
    _COMPILED_PATTERN_CACHE[pattern] = compiled
    return compiled


class SensitiveContentHandler(PreToolUseHandlerBase):
    """Block Write/Edit content matching configured public patterns or a secret word list.

    Configuration options (``handlers.pre_tool_use.sensitive_content.options``):
        public_patterns: list of ``{name, pattern, description}`` dicts —
            safe-to-name regexes. Default empty (config is truth; no
            hardcoded patterns ship for client projects).
        secret_word_list_path: path to the gitignored secret word list,
            relative to the project root (a leading ``{REPO_ROOT}`` token is
            optional sugar). An absolute value is logged and replaced by the
            default (``secret_redaction.DEFAULT_SECRET_WORD_LIST_PATH``).
            Missing file = feature inert. Resolved by ``secret_redaction``,
            shared with every redaction sink.
        exclude_paths: glob patterns exempted from scanning, additive with
            the project-wide ``daemon.exclude_paths``.
    """

    # PROJECT-scoped: the exclusion check consults the OWNING project's
    # vendored set via `layout_for()` (Plan 00331 Task 1.3), and the REPO
    # contract forbids a repo-singular handler consuming per-project
    # resolution.
    workspace_scope: ClassVar[WorkspaceScope] = WorkspaceScope.PROJECT

    defect_class: ClassVar[DefectClass | None] = DefectClass.SENSITIVE_CONTENT

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.SENSITIVE_CONTENT,
            priority=Priority.SENSITIVE_CONTENT,
            tags=[
                HandlerTag.SAFETY,
                HandlerTag.BLOCKING,
                HandlerTag.TERMINAL,
                HandlerTag.FILE_OPS,
                HandlerTag.CONTENT_QUALITY,
            ],
        )
        # Config options — injected by the registry via setattr; typed and
        # defaulted here so mypy sees real attributes, not dynamic ones.
        self._public_patterns: list[dict[str, str]] = []
        self._secret_word_list_path: str | None = None
        self._exclude_paths: list[str] | None = None
        # Anchor for the word list when no ProjectContext is initialised: a CLI
        # that builds this handler itself (``remote-docs add``) names its root.
        self._project_root_override: Path | None = None
        # The parsed approved-fakes registry with the file stamp it was parsed at,
        # so a matching write does not re-read an unchanged file. One attribute
        # (stamp and value together) so a concurrent write never pairs them wrongly.
        self._fake_values_cache: tuple[tuple[Path, tuple[int, int]], FakeValuesRegistry] | None = (
            None
        )
        # Per-dispatch bridge: matches() and handle() see the same call, so
        # the staged diff costs ONE subprocess and a body file ONE read. Key
        # and value live in a SINGLE attribute so a concurrent dispatch can
        # never pair one call's key with another call's haystacks -- one
        # assignment is atomic, two are not.
        self._cached_dispatch: tuple[_DispatchKey, list[_Haystack]] | None = None

    def _get_content(self, hook_input: dict[str, Any]) -> str:
        """Content to check: full content for Write, only the ADDED text for Edit.

        Edit's ``old_string`` is deliberately never checked — removing
        sensitive text must never itself be blocked.
        """
        tool_name = hook_input.get(HookInputField.TOOL_NAME)
        tool_input: dict[str, Any] = hook_input.get(HookInputField.TOOL_INPUT, {})
        if tool_name == ToolName.EDIT:
            return str(tool_input.get(_FIELD_NEW_STRING, ""))
        return str(tool_input.get(_FIELD_CONTENT, ""))

    def _is_excluded(self, file_path: str) -> bool:
        """Return True if file_path matches a client-configured exclude glob."""
        return handler_excludes_path(
            file_path,
            handler_patterns=self._exclude_paths,
            project_patterns=self._project_exclude_paths,
            layout=self.layout_for(file_path),
        )

    def _find_public_pattern_match(self, content: str) -> dict[str, str] | None:
        """First configured public pattern whose regex matches ``content``, else None.

        Returns the ORIGINAL pattern dict with the match's character offset
        under a synthetic ``_offset`` key, so the caller can cite a line
        number. The matched TEXT is deliberately never carried out of this
        method: a deny reason, a log line or a finding built from it would put
        the value into the transcript.
        """
        fake_values: FakeValuesRegistry | None = None
        # Client YAML, so an entry can be any shape: skip what is not a mapping
        # rather than crash the hook, and say so.
        entries: list[object] = list(self._public_patterns)
        for entry in entries:
            if not isinstance(entry, dict):
                _LOGGER.warning(
                    "sensitive_content: a public_patterns entry is not a mapping and is "
                    "skipped (%r)",
                    entry,
                )
                continue
            pattern = entry.get(_PATTERN_KEY_PATTERN, "")
            if not pattern:
                continue
            compiled = compiled_public_pattern(pattern)
            if compiled is None:
                continue
            for match in compiled.finditer(content):
                # The registry is read only once something has matched, so a
                # clean write never touches it.
                if fake_values is None:
                    fake_values = self._fake_values()
                if fake_values.allows(entry.get(_PATTERN_KEY_NAME, ""), match.group(0)):
                    continue
                return {**entry, _OFFSET_KEY: str(match.start())}
        return None

    def _fake_values(self) -> FakeValuesRegistry:
        """The project's approved-fakes registry (Plan 00492).

        An unreadable registry allows nothing: the guard stays as strict as it
        was before the registry existed, and the defect is logged.
        """
        resolved_root = resolve_project_root()
        project_root = self._project_root_override or (
            Path(resolved_root) if resolved_root is not None else None
        )
        if project_root is None:
            return FakeValuesRegistry()
        stamp = (project_root, self._registry_stamp(project_root))
        cached = self._fake_values_cache
        if cached is not None and cached[0] == stamp:
            return cached[1]
        try:
            registry = load_fake_values(project_root)
        except FakeValuesError as error:
            _LOGGER.warning("sensitive_content: fake-values registry ignored: %s", error)
            registry = FakeValuesRegistry()
        self._fake_values_cache = (stamp, registry)
        return registry

    @staticmethod
    def _registry_stamp(project_root: Path) -> tuple[int, int]:
        """(mtime_ns, size) of the registry file; ``(0, 0)`` when it cannot be stat'd.

        Known limit: a rewrite of the same size within the filesystem's timestamp
        resolution keeps the previous parse until the file next changes.
        """
        try:
            stat = (project_root / REGISTRY_RELATIVE_PATH).stat()
        except OSError as exc:
            log_and_continue(
                _LOGGER,
                exc,
                reason="a registry file that cannot be stat'd (usually: absent) gets the (0, 0) stamp, so it is loaded and an absent or unreadable file allows nothing",
                level=logging.DEBUG,
            )
            return (0, 0)
        return (stat.st_mtime_ns, stat.st_size)

    def scan_text(self, content: str) -> str | None:
        """Reason ``content`` must not be written, or None when it is clean.

        Public because content can enter the repository by routes this
        handler's own hook never sees. Plan 00326's ``remote-docs`` capture
        writes a fetched upstream page straight to disk from a CLI, so
        without this it could vendor an authenticated page's secrets with no
        check at all.

        The secret-word arm deliberately reports only an INDEX, never the
        term (the same disclosure rule the deny path follows).
        """
        public_match = self._find_public_pattern_match(content)
        if public_match is not None:
            name = public_match.get(_PATTERN_KEY_NAME, "unnamed pattern")
            return f"matches the sensitive-content pattern `{name}`"

        try:
            terms = self._secret_terms()
        except sr.SecretWordListUnreadableError:
            return _WORD_LIST_UNREADABLE_FINDING
        for index, term in enumerate(terms, start=1):
            if sr.find_first_match_index(content, (term,)) is not None:
                return f"matches entry {index} of {len(terms)} in the secret word list"
        return None

    def _nul_byte_file_path_reason(self, hook_input: dict[str, Any]) -> str | None:
        """Deny reason when a Write/Edit ``file_path`` embeds a NUL byte, else None.

        Plan 00466 N24 follow-up (guard-defects review 2, m3): every path
        operation this handler reaches for a Write/Edit call — starting with
        ``_is_excluded``'s ``layout_for()`` call — ultimately calls the
        platform's own realpath, which RAISES rather than resolving a
        NUL-bearing path; no real filesystem path can ever contain one. That
        makes it a classic path-truncation attack shape (many older API
        layers silently stop reading at the NUL), not merely text this
        handler cannot scan — so it is denied outright here, explicitly,
        rather than left to fall through to "not excluded, not the secret
        list, scan whatever haystacks come back" (now safe, since
        ``core/workspace.py``'s resolution never raises, but still the wrong
        verdict for a path this malformed) or the chain's generic
        strict-mode/SAFETY+BLOCKING "evaluation error" catch-all.
        """
        tool_name = hook_input.get(HookInputField.TOOL_NAME)
        if tool_name not in (ToolName.WRITE, ToolName.EDIT):
            return None
        tool_input: dict[str, Any] = hook_input.get(HookInputField.TOOL_INPUT, {})
        file_path = str(tool_input.get(_FIELD_FILE_PATH, ""))
        if "\x00" not in file_path:
            return None
        return (
            "file_path contains an embedded NUL byte, which no real filesystem "
            f"path can: {file_path!r}"
        )

    def matches(self, hook_input: dict[str, Any]) -> bool:
        if self._nul_byte_file_path_reason(hook_input) is not None:
            return True

        haystacks = self._compute_and_cache(hook_input)
        if not haystacks:
            return False

        # A part that could not be read is reported by handle(), as an advisory.
        if any(hay.unchecked for hay in haystacks):
            return True

        if any(
            self._find_public_pattern_match(hay.text) is not None
            for hay in haystacks
            if hay.public_patterns_apply
        ):
            return True

        try:
            terms = self._secret_terms()
        except sr.SecretWordListUnreadableError:
            # Nothing can be checked: handle() allows it, with an advisory.
            return True
        return any(sr.find_first_match_index(hay.text, terms) is not None for hay in haystacks)

    def _dispatch_key(self, hook_input: dict[str, Any]) -> _DispatchKey:
        """Identify this tool call by what it carries, never by where it lives."""
        tool_input: dict[str, Any] = hook_input.get(HookInputField.TOOL_INPUT, {})
        command = str(tool_input.get(_FIELD_COMMAND, ""))
        return _DispatchKey(
            session_id=str(hook_input.get(HookInputField.SESSION_ID, "")),
            cwd=str(hook_input.get(HookInputField.CWD, "")),
            tool_name=str(hook_input.get(HookInputField.TOOL_NAME, "")),
            subject=command or str(tool_input.get(_FIELD_FILE_PATH, "")),
            body=self._get_content(hook_input),
        )

    def _compute_and_cache(self, hook_input: dict[str, Any]) -> list[_Haystack]:
        """Compute this call's haystacks, leaving them for its own ``handle()``.

        Deliberately never READS the cache. The entry is a one-shot bridge
        across a single dispatch, not a memo across calls: the index can be
        restaged between two textually identical commit commands, so a second
        dispatch pays for its own diff rather than inheriting a stale one.

        Plan 00466 N40 m2: skips the WRITE (still returns the haystacks to
        this call's own ``matches()``, whose boolean result is harmless) when
        ``is_dispatch_cancelled()`` -- a straggling ``matches()`` call whose
        own chain dispatch the caller already gave up waiting on. Caching
        secret-bearing haystack text on an instance that lives for the whole
        daemon process, for a verdict nobody will ever see, is exactly the
        retained-text leak ``commit_side_effects`` exists to prevent, just
        reached by an abandoned dispatch instead of a delivered one.
        """
        haystacks = self._compute_haystacks(hook_input)
        if not is_dispatch_cancelled():
            self._cached_dispatch = (self._dispatch_key(hook_input), haystacks)
        return haystacks

    def _take_cached_haystacks(self, hook_input: dict[str, Any]) -> list[_Haystack]:
        """The haystacks ``matches()`` computed for THIS call, else fresh ones.

        ``matches()`` and ``handle()`` must never disagree about what was
        inspected — a divergence there denies with a reason derived from text
        the match was not based on — but agreement is only worth having when
        the two are looking at the SAME call, which is what the key check
        establishes. Reading the entry consumes it: ``handle()`` is its last
        reader, and the text it holds (staged file content, a body file) is
        exactly what this handler exists to keep out of sight.
        """
        cached = self._cached_dispatch
        if cached is not None and cached[0] == self._dispatch_key(hook_input):
            self._cached_dispatch = None
            return cached[1]
        return self._compute_haystacks(hook_input)

    def commit_side_effects(self, hook_input: dict[str, Any], chain_decision: Decision) -> None:
        """Release the text this call introduced, whatever the chain decided.

        ``matches()`` can be the last method a dispatch calls here — another
        terminal handler denies first, so ``handle()`` never runs and never
        consumes the entry. The chain's post-decision hook is then the only
        place that retained content is dropped from an instance that lives
        for the whole daemon process.
        """
        self._cached_dispatch = None

    def _compute_haystacks(self, hook_input: dict[str, Any]) -> list[_Haystack]:
        tool_name = hook_input.get(HookInputField.TOOL_NAME)
        if tool_name == ToolName.BASH:
            return self._bash_haystacks(hook_input)
        if tool_name not in (ToolName.WRITE, ToolName.EDIT):
            return []

        tool_input: dict[str, Any] = hook_input.get(HookInputField.TOOL_INPUT, {})
        file_path = str(tool_input.get(_FIELD_FILE_PATH, ""))
        if not file_path or self._is_excluded(file_path):
            return []
        if self._is_secret_list_itself(file_path):
            return []
        return self._haystacks(hook_input, file_path)

    def _bash_haystacks(self, hook_input: dict[str, Any]) -> list[_Haystack]:
        """The Bash surfaces: git metadata, staged content, and ``gh`` bodies.

        Deliberately NOT every Bash command. A term legitimately appears on the
        command line when searching for it, reading a file containing it, or
        running the tooling that REMOVES it. Denying those blocks the remedy,
        and a guard that obstructs its own cleanup gets switched off — which
        costs more than the leak it prevents.
        """
        tool_input: dict[str, Any] = hook_input.get(HookInputField.TOOL_INPUT, {})
        command = str(tool_input.get(_FIELD_COMMAND, ""))
        if not command:
            return []
        haystacks: list[_Haystack] = []
        # Git metadata: five of the seven surfaces that can carry a term
        # into a repository, none of them a file write -- one
        # `git commit -m "<term>"` re-contaminates a history that was
        # just rewritten clean. A `gh` body inline on the command line
        # is judged the same way, as the command that records it.
        cwd = hook_input.get(HookInputField.CWD)
        place = cwd if isinstance(cwd, str) else None
        recordings = self._metadata_commands(command, place)
        folders = message_places(command, place)
        haystacks.extend(self._file_haystacks(read_message_input_files(command, recordings, place)))
        for recording in recordings:
            haystacks.append(
                _Haystack(
                    subject=recording, text=recording, location=self._metadata_location(recording)
                )
            )
            # Both surfaces can put the text in a FILE instead, and the file
            # route is read under the SAME condition as the inline one. A
            # reader placed under the `gh` branch alone is how `git commit -F`
            # went unscanned while `git commit -m` was denied (Plan 00412,
            # D-PUB-2).
            for folder in folders:
                haystacks.extend(self._message_file_haystacks(recording, folder))
        plumbing = commit_tree_runs(command)
        haystacks.extend(
            _Haystack(
                subject=_PLUMBING_SUBJECT,
                text=" ".join(run.arguments),
                location=_PLUMBING_SUBJECT,
            )
            for run in plumbing
        )
        if plumbing:
            haystacks.extend(self._plumbing_messages(command, hook_input))
        command = with_plumbing_commit(command)
        is_commit, commits_all = _is_git_commit(command)
        if plumbing and not is_commit:
            haystacks.append(
                _Haystack(
                    subject=_PLUMBING_SUBJECT,
                    text="",
                    public_patterns_apply=False,
                    unchecked=_PLUMBING_UNCHECKED,
                    unchecked_rephrase=_PLUMBING_REPHRASE,
                )
            )
        alternate = alternate_git_location(command) if is_commit else None
        if alternate is not None:
            # The commit is judged from where it runs all the same; this only
            # says that may not be the tree it records.
            haystacks.append(
                _Haystack(
                    subject="alternate git location",
                    text="",
                    public_patterns_apply=False,
                    unchecked=alternate_location_cause(alternate, "scanned"),
                    unchecked_rephrase=ALTERNATE_LOCATION_REPHRASE,
                    advise_on_deny=True,
                )
            )
        if is_commit:
            reading = read_commit_form(command)
            try:
                haystacks.extend(
                    self._staged_content_haystacks(
                        hook_input, commits_all or reading.commits_all, reading
                    )
                )
            except SimulationIncompleteError as incomplete:
                # The staged tree is unknown, but the command text gathered above
                # is not: it is still judged, so only the unknown part warns.
                haystacks.append(
                    _Haystack(
                        subject=_STAGED_TREE_SUBJECT,
                        text="",
                        public_patterns_apply=False,
                        unchecked=str(incomplete),
                    )
                )
        return haystacks

    def _plumbing_messages(self, command: str, hook_input: dict[str, Any]) -> Iterator[_Haystack]:
        """What each ``git commit-tree`` of ``command`` takes as its message, beside ``-m``.

        ``-F`` names a file as it does for ``git commit``. With no message option the
        message is the input: a heredoc, a here-string, a file or the pipe before it.
        """
        cwd = hook_input.get(HookInputField.CWD)
        place = cwd if isinstance(cwd, str) else None
        without_bodies, heredocs = split_heredocs(command)
        texts = [heredoc.body for heredoc in heredocs if COMMIT_TREE in heredoc.opener_line]
        pipelines: list[str] = []
        pending = [without_bodies]
        while pending:
            text = pending.pop()
            pending.extend(body for body in substitution_bodies(text) if COMMIT_TREE in body)
            pipelines.extend(
                piece
                for piece in split_unquoted(text, STATEMENT_SEPARATORS)
                if COMMIT_TREE in piece
            )
        texts += [*pipelines, *message_file_writers(command, pipelines, place)]
        for text in texts:
            yield _Haystack(subject=_PLUMBING_SUBJECT, text=text, location=_PLUMBING_SUBJECT)
        names = [name for pipeline in pipelines for name in pipeline_input_names(pipeline)]
        for folder in message_places(command, place, inputs=True):
            yield from self._file_haystacks(read_named_files(names, folder))
        for folder in message_places(command, place):
            for pipeline in pipelines:
                yield from self._message_file_haystacks(pipeline, folder)

    def _message_file_haystacks(self, command: str, folder: str | None) -> list[_Haystack]:
        """Content of every readable message/body file named in ``command``, run in ``folder``.

        A missing, unreadable, stdin (``-``) or oversized file cannot be
        judged and is skipped by the shared reader: ``git`` and ``gh`` each
        fail on a missing file themselves, and a body that big is not a
        message a human wrote.

        The subject names the FILE and the reader hands back its path for
        exactly that reason -- a deny reports which file carried a term, never
        the line that did.
        """
        return self._file_haystacks(read_message_files(command, folder))

    @staticmethod
    def _file_haystacks(files: list[MessageFile]) -> list[_Haystack]:
        """One haystack per message file, named by its path."""
        return [
            _Haystack(
                subject=f"message file {found.path}",
                text=found.text,
                location=f"message file {found.path}",
            )
            for found in files
        ]

    @staticmethod
    def _read_body_file(path: Path) -> str:
        """Text of ``path``, or ``""`` when there is nothing to judge.

        ``path_is_file(unreadable_means=False)`` answers False only when the
        STAT fails, and statting a file is not reading it: a file whose own
        mode denies read stats perfectly well, and so does one unlinked
        between that check and this read. Letting either raise takes the
        WHOLE guard down for the command -- ``_compute_haystacks`` never
        returns, so the inline ``--body`` goes unjudged too -- which is why
        this degrades per file, the way a non-zero ``git diff`` already does.

        An empty string is the same answer for an unreadable file, an
        oversized one and an empty one: no text this call would publish, so
        nothing for the caller to scan. The failure is logged with the path
        and the error, never swallowed.
        """
        try:
            if path.stat().st_size > _MAX_BODY_FILE_BYTES:
                _LOGGER.info("sensitive_content: gh body file %s exceeds the size bound", path)
                return ""
            raw = path.read_bytes()
        except OSError as error:
            log_and_continue(
                _LOGGER,
                error,
                reason="an unreadable gh body file is treated as having no content to scan (empty string); only that file's scan is lost",
                level=logging.DEBUG,
            )
            return ""
        return raw.decode(_BODY_FILE_ENCODING, errors=_BODY_FILE_DECODE_ERRORS)

    def _staged_content_haystacks(
        self, hook_input: dict[str, Any], commits_all: bool, reading: CommitReading
    ) -> list[_Haystack]:
        """The ADDED lines of every file this commit would record.

        Run in the repository the command targets (the hook's ``cwd``, else
        the project root), so a worktree or nested repo judges its own index.
        No repository, or a git failure, means nothing to judge -- git owns
        that failure.

        Two questions per pass, cheapest first. ``--numstat`` returns one line
        count per path and no content whatever, which is enough to drop a binary
        blob, an excluded path and anything the bounds already exclude BEFORE
        git is asked for a byte of it. The patch call then names only the
        survivors, so ``MAX_STAGED_FILE_BYTES``/``MAX_STAGED_TOTAL_BYTES``
        bound what this process HOLDS and not merely what it searches.
        """
        start = self._commit_directory(hook_input)
        if start is None:
            return []
        # Where the commit RUNS: the hook's directory after any `cd`/`-C` move
        # before it. A `cd` that may not have taken effect leaves two places.
        moved = commit_directory(reading, start)
        places = [moved if moved is not None else start]
        if not reading.moves_certain and start not in places:
            places.append(start)
        haystacks: list[_Haystack] = []
        judged: set[Path] = set()
        for directory in places:
            repo = GitRepo.resolve_for(directory)
            if repo is None or repo.root in judged:
                continue
            judged.add(repo.root)
            # The facts layer applies the moves itself, from where the hook runs.
            haystacks.extend(self._repo_staged_haystacks(repo.root, start, commits_all, reading))
        return haystacks

    def _repo_staged_haystacks(
        self, repo_root: Path, directory: Path, commits_all: bool, reading: CommitReading
    ) -> list[_Haystack]:
        """The added lines of what the commit records in ``repo_root``, run from ``directory``."""
        haystacks: list[_Haystack] = []
        with simulated_staging(reading, directory, repo_root) as env:
            facts = commit_facts(reading, repo_root, directory, index_env=env)
            passes = self._recorded_passes(commits_all, reading.form, facts)
            base = _amended_base(repo_root) if reading.form.amend else None
            if base is not None:
                passes = [scan._replace(base=base) for scan in passes]
                if all(scan.target == _WORKING_TREE_TARGET and scan.pathspecs for scan in passes):
                    # The paths it does not name stay as the replaced commit has them.
                    named = facts.named_paths() or frozenset()
                    passes.append(_ScanPass(target=_REPLACED_COMMIT_TARGET, skip=named, base=base))
            for scan in passes:
                haystacks.extend(
                    self._scan_staged_paths(
                        repo_root, scan, self._select_staged_paths(repo_root, scan)
                    )
                )
            if not commits_all:
                haystacks.extend(self._resurrected_haystacks(repo_root, facts))
        return haystacks

    def _resurrected_haystacks(self, repo_root: Path, facts: GitFactsBase) -> list[_Haystack]:
        """The whole file of each named path the index lacks but the disk has.

        ``git rm --cached p`` then an edit: ``git commit p`` records the working
        tree's ``p``, which a diff against HEAD can only call deleted, so the
        passes above see no added line in it. The same exclusions and per-file
        bound apply as to any other recorded path.
        """
        haystacks: list[_Haystack] = []
        protected_patterns = sfm.resolve_configured_patterns()
        for relpath in sorted(facts.resurrected_paths() or ()):
            abs_path = str(repo_root / relpath)
            if (
                self._is_excluded(abs_path)
                or self._is_secret_list_itself(abs_path)
                or sfm.path_is_protected(abs_path, protected_patterns)
            ):
                continue
            text = read_text_or_reason(abs_path, errors=_BODY_FILE_DECODE_ERRORS).text
            if not text or len(text.encode(_BODY_FILE_ENCODING)) > MAX_STAGED_FILE_BYTES:
                continue
            haystacks.append(
                _Haystack(
                    subject=f"staged content of {relpath}",
                    text=text,
                    location=f"staged content of {relpath}",
                )
            )
        return haystacks

    @staticmethod
    def _recorded_passes(
        commits_all: bool, form: CommitForm, facts: GitFactsBase
    ) -> list[_ScanPass]:
        """The questions that, together, cover every line the commit records.

        * ``-a``: the working tree against HEAD.
        * bare: the index against HEAD.
        * ``git commit <pathspec>``: HEAD with the named paths' working-tree
          content, so only the named paths' working tree against HEAD. A term
          staged in a path it does not name never lands, and one in a named
          path's unstaged edit does (ledger 00474 N245).
        * ``--include``: the same, plus the index for every path NOT named.
        * a pathspec held in a file, which this guard cannot read: the index
          and the working tree both, each over everything, a superset of any
          form the file could select.

        A reading that is not certain (a second commit, a ``cd`` or ``-C``
        before it, a pathspec the shell builds, one that matches nothing, or a
        git that cannot answer) is judged as the index PLUS the named paths'
        working tree, never less than the index alone; every commit of the
        command and every directory it may run in is one more scope of that
        (ledger 00474 N306, N307).

        Every pass reads the index a same-command ``git add`` leaves, when there
        is one (``facts.index_env``, ledger 00474 N246).
        """
        env = facts.index_env
        index = _ScanPass(target=_INDEX_TARGET, env=env)
        everything = _ScanPass(target=_WORKING_TREE_TARGET, env=env)
        if commits_all:
            return [everything]
        if form.pathspec_from_file:
            return [index, everything]
        if not form.pathspecs:
            return [index]
        if facts.union:
            return [
                index,
                *(
                    _ScanPass(
                        target=_WORKING_TREE_TARGET,
                        pathspecs=scope.pathspecs,
                        directory=scope.directory,
                        env=env,
                    )
                    for scope in facts.scopes
                ),
            ]
        named = facts.named_paths()
        if not named:
            return [index]
        recorded = _ScanPass(
            target=_WORKING_TREE_TARGET,
            pathspecs=form.pathspecs,
            directory=facts.scopes[0].directory,
            env=env,
        )
        if form.include:
            return [_ScanPass(target=_INDEX_TARGET, skip=named, env=env), recorded]
        return [recorded]

    def _select_staged_paths(self, repo_root: Path, scan: _ScanPass) -> _StagedSelection:
        """The staged paths worth fetching, from ``--numstat`` line counts.

        An added line costs at least the newline that ends it, so a line COUNT
        already past a BYTE bound settles the question: that file cannot fit,
        and git is never asked for it. The counts only ever UNDER-state bytes,
        so everything surviving here is still measured exactly in
        :meth:`_scan_staged_paths` once its text is in hand -- this pass can
        drop a file early, never admit one the bounds exclude.

        A pathspec pass asks from the command's own directory, where its
        pathspecs mean what the commit takes them to mean; ``--numstat`` names
        paths from the repository root either way, so the rest of the scan,
        which names them back to git literally, runs from ``repo_root``.
        """
        pathspec_args = (_END_OF_OPTIONS, *scan.pathspecs) if scan.pathspecs else ()
        result = run_git(
            scan.directory or repo_root,
            "diff",
            "--no-color",
            _NUMSTAT_FLAG,
            _NUL_TERMINATED_FLAG,
            *_DIFF_FLAGS,
            f"--diff-filter={_DIFF_FILTER}",
            NO_RELATIVE,
            *scan.diff_target(),
            *pathspec_args,
            env=scan.env,
        )
        if result.returncode != 0:
            _LOGGER.debug("sensitive_content: staged diff unavailable in %s", repo_root)
            return _StagedSelection(paths=[], not_scanned=[], narrowable=True)

        paths: list[str] = []
        not_scanned: list[tuple[str, str]] = []
        narrowable = True
        budget = 0
        over_budget = False
        # Resolved once for the whole selection rather than per path: the
        # pattern set is the same for every file in one commit.
        protected_patterns = sfm.resolve_configured_patterns()
        # Sorted, so which files fit the commit bound never depends on the
        # order git lists them in (`diff.orderFile` and friends).
        for relpath, lines in sorted(_numstat_added_lines(result.stdout).items()):
            if lines == 0 or relpath in scan.skip:
                continue
            abs_path = str(repo_root / relpath)
            if self._is_excluded(abs_path) or self._is_secret_list_itself(abs_path):
                continue
            # A protected file must never have its content read here, let alone
            # echoed. `git add -A` names no path, so nothing earlier in the
            # chain saw one to object to, and this handler's own deny reason
            # quotes the matched bytes -- so without this the guard would be the
            # thing that discloses them (Plan 00412 class 9). Mirrors
            # staged_lint_gate.py, which excludes the same set for the same
            # reason.
            if sfm.path_is_protected(abs_path, protected_patterns):
                continue
            if lines == _UNKNOWN_LINE_COUNT:
                # Git calls it binary: size the blob so a large one is never
                # fetched. Binary or not, its bytes are scanned within the bound.
                lines = self._binary_looking_size(repo_root, scan, relpath)
            if lines > MAX_STAGED_FILE_BYTES:
                _LOGGER.info(
                    "sensitive_content: staged %s exceeds the per-file bound; not scanned",
                    relpath,
                )
                not_scanned.append((relpath, _PER_FILE_BOUND_REASON))
                continue
            if over_budget or budget + lines > MAX_STAGED_TOTAL_BYTES:
                over_budget = True
                not_scanned.append((relpath, _COMMIT_BOUND_REASON))
                continue
            budget += lines
            narrowable = narrowable and _REPLACEMENT_CHARACTER not in relpath
            paths.append(relpath)
        return _StagedSelection(paths=paths, not_scanned=not_scanned, narrowable=narrowable)

    @staticmethod
    def _binary_looking_size(repo_root: Path, scan: _ScanPass, relpath: str) -> int:
        """Bytes the commit records for a path git reports as binary.

        The index blob for a staged target, the file on disk for a working-tree
        one. A size that cannot be read counts as one byte, so the path is
        fetched and judged rather than silently dropped.
        """
        if scan.target == _INDEX_TARGET:
            # `git cat-file -s ":<relpath>"` reads a path that starts "<digit>:"
            # (a file named "1:x.txt") as a stage number, so the lookup can fail
            # for it. The failure fallback below is size 1: the path is fetched
            # and judged anyway, which is the safe direction.
            result = run_git(repo_root, *_BLOB_SIZE_ARGS, f":{relpath}", env=scan.env)
            if result.returncode == 0 and result.stdout.strip().isdigit():
                return int(result.stdout.strip())
            return _UNREADABLE_SIZE_BYTES
        try:
            return (repo_root / relpath).stat().st_size
        except OSError as exc:
            log_and_continue(
                _LOGGER,
                exc,
                reason=f"{relpath}: size unreadable; fetched and scanned anyway",
                level=logging.INFO,
            )
            return _UNREADABLE_SIZE_BYTES

    def _staged_added_lines(
        self, repo_root: Path, scan: _ScanPass, selection: _StagedSelection
    ) -> Iterator[tuple[str, str]]:
        """Yield ``(path, added lines)`` for the selected paths, chunk by chunk.

        Lazily, so the whole-commit bound can stop the walk BEFORE the next
        git call is made rather than after its output is already in hand. A
        chunk can report a path the selection dropped, so each one is checked
        against the selection: a chunk is a pathspec-restricted diff, and the
        selection is the only authority on which paths are scanned.
        """
        wanted = set(selection.paths)
        for chunk in _pathspec_chunks(selection.paths, narrowable=selection.narrowable):
            args = [
                _LITERAL_PATHSPECS_FLAG,
                "diff",
                "--no-color",
                _UNIFIED_ZERO_FLAG,
                *_DIFF_FLAGS,
                f"--diff-filter={_DIFF_FILTER}",
                NO_RELATIVE,
                *scan.diff_target(),
            ]
            if chunk:
                args += [_END_OF_OPTIONS, *chunk]
            result = run_git(repo_root, *args, env=scan.env)
            if result.returncode != 0:
                _LOGGER.debug("sensitive_content: staged diff unavailable in %s", repo_root)
                return
            for relpath, added in sorted(_added_lines_by_path(result.stdout).items()):
                if added and relpath in wanted:
                    yield relpath, added

    def _scan_staged_paths(
        self, repo_root: Path, scan: _ScanPass, selection: _StagedSelection
    ) -> list[_Haystack]:
        """Measure each fetched file exactly, stopping at the whole-commit bound.

        Neither bound is applied partially: either a file was judged in full
        or the stand-down line says it was not. That line fires once, naming
        the first path left unjudged -- the sizing pass and this exact count
        can each be what stopped the walk, and reporting both would name two
        files for one truncation.
        """
        haystacks: list[_Haystack] = []
        total = 0
        not_scanned = list(selection.not_scanned)
        for relpath, added in self._staged_added_lines(repo_root, scan, selection):
            size = len(added.encode(_BODY_FILE_ENCODING, errors=_BODY_FILE_DECODE_ERRORS))
            if size > MAX_STAGED_FILE_BYTES:
                _LOGGER.info(
                    "sensitive_content: staged %s exceeds the per-file bound; not scanned",
                    relpath,
                )
                not_scanned.append((relpath, _PER_FILE_BOUND_REASON))
                continue
            if total + size > MAX_STAGED_TOTAL_BYTES:
                not_scanned.append((relpath, _COMMIT_BOUND_REASON))
                continue
            total += size
            if _LARGE_FILE_POINTER.fullmatch(added):
                not_scanned.append((relpath, _POINTER_REASON))
            haystacks.append(
                _Haystack(
                    subject=f"staged content of {relpath}",
                    text=added,
                    location=f"staged content of {relpath}",
                    public_patterns_apply=not self._records_faithful_copy(repo_root, scan, relpath),
                )
            )
        if not_scanned:
            haystacks.append(self._stand_down_haystack(not_scanned))
        return haystacks

    @staticmethod
    def _stand_down_haystack(not_scanned: list[tuple[str, str]]) -> _Haystack:
        """The advisory marker for files whose content was kept out of the scan.

        Carries no text, so everything that WAS read is still judged and a
        finding is never hidden behind it. The paths are named the way a
        public-pattern deny names a location, withheld when a path itself
        matches a rule is handled by the caller's ``_safe_location``.
        """
        named = ", ".join(
            f"{path} ({reason})" for path, reason in not_scanned[:_STAND_DOWN_NAMED_PATHS]
        )
        more = len(not_scanned) - _STAND_DOWN_NAMED_PATHS
        tail = f" and {more} more" if more > 0 else ""
        return _Haystack(
            subject="staged content bounds",
            text="",
            public_patterns_apply=False,
            unchecked=f"{len(not_scanned)} staged file(s) were NOT scanned: {named}{tail}",
            unchecked_rephrase=_STAND_DOWN_REPHRASE,
        )

    def _records_faithful_copy(self, repo_root: Path, scan: _ScanPass, relpath: str) -> bool:
        """Whether the version of ``relpath`` this commit records is a faithful vendored copy.

        Judged on the WHOLE recorded file, never the added lines: the hash
        covers the body, and a faithful working copy cannot vouch for an
        edited index blob. Only a markdown file in the remote tree costs a
        read. A read that fails answers False, so the file is scanned.
        """
        remote_tree = self.layout_for(str(repo_root / relpath)).remote_docs_dir
        if not is_remote_tree_document(relpath, remote_tree):
            return False
        if scan.target == _WORKING_TREE_TARGET:
            try:
                content = (repo_root / relpath).read_text(encoding=_BODY_FILE_ENCODING)
            except (OSError, UnicodeDecodeError) as error:
                log_and_continue(
                    _LOGGER,
                    error,
                    reason="a staged file that cannot be read or decoded is skipped in the commit-time scan; only that file's scan is lost and False says it matched nothing",
                    level=logging.DEBUG,
                )
                return False
        else:
            result = run_git(repo_root, "show", f":{relpath}", env=scan.env)
            if result.returncode != 0:
                _LOGGER.debug("sensitive_content: staged %s could not be read", relpath)
                return False
            content = result.stdout
        return is_faithful_vendored_copy(relpath, content, remote_tree)

    @staticmethod
    def _commit_directory(hook_input: dict[str, Any]) -> Path | None:
        """The directory the command runs in: the hook's ``cwd``, else the project root."""
        cwd = hook_input.get(HookInputField.CWD)
        if isinstance(cwd, str) and cwd:
            return Path(cwd)
        project_root = resolve_project_root()
        return Path(project_root) if project_root is not None else None

    @classmethod
    def _commit_repo_root(cls, hook_input: dict[str, Any]) -> Path | None:
        start = cls._commit_directory(hook_input)
        if start is None:
            return None
        repo = GitRepo.resolve_for(start)
        return repo.root if repo is not None else None

    @staticmethod
    def _writes_git_metadata(command: str) -> bool:
        """True when ``command`` invokes git in a way that records metadata.

        Token-based, not substring: ``git`` must appear as its own token
        followed by a metadata subcommand, so neither a sentence about a branch
        nor a path like ``untracked/git-notes`` qualifies.

        The subcommand is located via ``git_subcommand_index`` rather than by
        reading the very next token, because git accepts GLOBAL OPTIONS first.
        Reading ``tokens[position + 1]`` blindly meant ``git -C /path commit``
        offered up ``-C`` as the subcommand, matched nothing, and let a blocked
        term through into a commit message — the one leak surface that cannot
        be undone without rewriting published history.
        """
        # A string another shell runs (`bash -c 'git tag …'`) is one token of the line.
        return SensitiveContentHandler._words_write_git_metadata(command) or any(
            run.subcommand in _GIT_METADATA_WRITE_SUBCOMMANDS
            and not _records_nothing(run.subcommand, list(run.arguments))
            for run in git_invocations(command)
        )

    @staticmethod
    def _words_write_git_metadata(command: str) -> bool:
        """:meth:`_writes_git_metadata` for the words of the line itself, no nested string."""
        tokens = _shell_tokens(command)
        # A subshell opener glues to the word (`(git commit ...)`); the command
        # is still git.
        if tokens:
            tokens = [tokens[0].lstrip("({"), *tokens[1:]]
        for position, token in enumerate(tokens[:-1]):
            if token != _GIT_EXECUTABLE and not token.endswith(f"/{_GIT_EXECUTABLE}"):
                continue
            subcommand_index = git_subcommand_index(tokens, position)
            if subcommand_index is None:
                continue
            subcommand = tokens[subcommand_index]
            if subcommand not in _GIT_METADATA_WRITE_SUBCOMMANDS:
                continue
            if _records_nothing(subcommand, tokens[subcommand_index + 1 :]):
                continue
            return True
        return False

    @classmethod
    def _metadata_commands(cls, command: str, cwd: str | None = None, depth: int = 0) -> list[str]:
        """The text of each command in ``command`` that records metadata.

        A metadata value is judged within its OWN command. Scanning the whole
        line meant a term in an unrelated ``cd <path>`` (or a ``grep`` for it)
        denied a ``git switch -c`` that carried none (ledger 00474 N364, N341).

        A heredoc body belongs to the command whose line opens it, so it is
        kept when that command qualifies (``git commit -F - <<'EOF'``) and
        dropped with the unrelated command otherwise.

        A segment that WRITES a message or body file a recording command names
        (``-F``/``--file``/``--body-file``) is kept too, with its heredoc body:
        the file does not exist yet at PreToolUse time, so its text is only
        visible in the segment that creates it.

        The string a command gives another shell (``bash -c '…'``, ``bash <<'EOF'``) is
        split into its own commands the same way, ``depth`` counting the shells.
        """
        whole = normalise_line_continuations(command)
        without_bodies, heredocs = split_heredocs(whole)
        commands = [
            found
            for piece in split_unquoted(without_bodies, COMMAND_SEPARATORS)
            if cls._is_metadata_command(piece)
            for found in cls._nested_metadata_commands(piece, cwd, depth) or [piece.strip()]
        ]
        for text in shell_input_texts(whole) if depth < MAX_EVAL_NESTING else []:
            found_there = cls._metadata_commands(text, cwd, depth + 1)
            commands.extend(found_there)
            if any("$" in found for found in found_there):
                commands.append(whole)
        writers = message_file_writers(command, commands, cwd)
        for heredoc in heredocs:
            opener = heredoc.opener_line.strip()
            if any(opener in found or found in opener for found in commands):
                commands.append(heredoc.body)
        return [*commands, *writers]

    @classmethod
    def _nested_metadata_commands(cls, piece: str, cwd: str | None, depth: int) -> list[str]:
        """The metadata commands in the string ``piece`` has another shell run.

        Empty when it runs none, or records metadata by its own words too: ``piece`` is
        then judged whole. So it is when one of them is given a parameter: the value may
        stand beside the string (``MSG=… bash -c 'git commit -m "$MSG"'``).
        """
        if depth >= MAX_EVAL_NESTING or cls._words_write_git_metadata(piece):
            return []
        body = evaluated_string(command_words(piece))
        found = [] if body is None else cls._metadata_commands(body, cwd, depth + 1)
        return [] if any("$" in command for command in found) else found

    @classmethod
    def _is_metadata_command(cls, command: str) -> bool:
        """True for a git metadata write or a ``gh`` body publication."""
        return cls._writes_git_metadata(command) or bool(_GH_BODY_PATTERN.search(command))

    def _haystacks(self, hook_input: dict[str, Any], file_path: str) -> list[_Haystack]:
        """Every piece of text this write would introduce: its PATH and its body.

        The path matters independently of the body. This repository's own
        history rewrite needed ``--path-rename`` for three files whose NAMES
        carried an identifier — ``--replace-text`` never touches a filename,
        and neither did this handler, so a file could be created with an
        identifier in its name and sail through on a clean body.

        Only a ``Write`` can be a faithful vendored copy: it carries the whole
        file, where an ``Edit`` carries a fragment this project authored.
        """
        relative = self._relative_path_text(file_path)
        body = self._get_content(hook_input)
        haystacks: list[_Haystack] = []
        if relative:
            session_id = hook_input.get(HookInputField.SESSION_ID)
            chosen = (
                path_without_session_dir_name(relative, session_id)
                if isinstance(session_id, str) and session_id
                else relative
            )
            haystacks.append(
                _Haystack(subject=file_path, text=chosen, location=_LOCATION_FILE_PATH)
            )
        if body:
            faithful = (
                hook_input.get(HookInputField.TOOL_NAME) == ToolName.WRITE
                and bool(relative)
                and is_faithful_vendored_copy(
                    relative, body, self.layout_for(file_path).remote_docs_dir
                )
            )
            haystacks.append(
                _Haystack(
                    subject=file_path,
                    text=body,
                    public_patterns_apply=not faithful,
                    location=file_path,
                    report_line=True,
                    line_scope=(
                        _EDITED_TEXT_SCOPE
                        if hook_input.get(HookInputField.TOOL_NAME) == ToolName.EDIT
                        else ""
                    ),
                )
            )
        return haystacks

    @staticmethod
    def _relative_path_text(file_path: str) -> str:
        """``file_path`` relative to the project root, or ``""``.

        Deliberately NOT the absolute path. A project whose own root sits
        under a listed directory (a home directory on the secret list, say)
        would otherwise have EVERY write denied — a false positive so total
        it would force the handler to be switched off. Only the portion of
        the path the author actually chose is checked.
        """
        project_root = resolve_project_root()
        if project_root is None:
            return ""
        if has_symlink_loop(file_path):
            # Plan 00466 N24 review 4 (team-lead follow-up on R4-B1): once a
            # loop is hit, os.path.realpath's own answer for the rest of the
            # path is version-dependent, so relative_to below cannot be
            # trusted to say "outside the root" consistently. Fail closed by
            # scanning the path AS SPELLED rather than skipping it outright.
            return file_path
        try:
            return str(path_relative_to(Path(realpath(file_path)), realpath(project_root)))
        except ValueError:
            # Outside the project root: not ours to judge.
            return ""

    def _secret_terms(self) -> tuple[str, ...]:
        """Terms from this handler's configured secret word list.

        A handler-level ``secret_word_list_path`` override always wins over
        the daemon-wide resolution in ``secret_redaction.get_active_secret_terms``
        (which has no handler-option visibility) so unit tests and per-handler
        overrides never depend on ``ProjectContext``/daemon config being
        initialised.
        """
        path = self._resolved_secret_list_path()
        if path is not None:
            return sr.get_cached_secret_terms(path)
        return sr.get_active_secret_terms()

    def _resolved_secret_list_path(self) -> Path | None:
        """Absolute path of this handler's secret word list, if one can be located.

        Resolved by ``secret_redaction.resolve_secret_word_list_path``, the one
        resolver every reader of the list shares, so the guard and the
        redaction sinks always look at the same file (N254). Every tool call
        carries an absolute ``file_path``, so both sides must be resolved
        before they can be compared (see ``_is_secret_list_itself``).

        With neither an initialised project nor a configured value there is
        nothing to anchor the default to, so ``None`` is returned and the
        caller falls back to the daemon-wide resolution.
        """
        resolved_root = resolve_project_root()
        project_root = self._project_root_override or (
            Path(resolved_root) if resolved_root is not None else None
        )
        if project_root is None and not self._secret_word_list_path:
            return None
        return sr.resolve_secret_word_list_path(
            self._secret_word_list_path, project_root or Path.cwd()
        )

    def _is_secret_list_itself(self, file_path: str) -> bool:
        """True when the write targets the word list that defines the terms.

        The list is the one file that MUST be allowed to contain its own
        terms. Without this the handler bricks its own configuration: the
        first write lands (nothing is configured yet, so nothing matches),
        and every later edit to add, remove or correct an entry is denied by
        the very terms the file exists to declare -- reported only as an
        opaque index, with no way to act on it. Found by dogfooding.

        Deliberately scoped to the resolved list path alone. The tracked
        ``.example`` seed is NOT exempt: it ships in the repo, so a real term
        pasted into it would be published -- exactly what this handler is for.
        """
        configured = self._resolved_secret_list_path()
        if configured is None:
            return False
        if has_symlink_loop(file_path) or has_symlink_loop(configured):
            # Plan 00466 N24 review 4 (team-lead follow-up on R4-B1): once a
            # loop is hit, os.path.realpath's own answer is version-
            # dependent, so an equality test built on it cannot be trusted
            # either way. Never grant the "this IS the list itself"
            # exemption on an unreliable comparison -- fail closed by
            # falling through to normal scanning.
            return False
        try:
            return realpath(file_path) == realpath(configured)
        except (OSError, ValueError):
            # An unresolvable path is simply not the list; fall through to
            # normal scanning rather than failing open on the whole check.
            return False

    def get_rules(self) -> list[Rule]:
        """Return the 2 Rule objects backing this handler's blocking behaviour."""
        return [_RULE_PUBLIC_PATTERN, _RULE_SECRET_TERM]

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        nul_byte_reason = self._nul_byte_file_path_reason(hook_input)
        if nul_byte_reason is not None:
            return GatingResult(decision=Decision.DENY, reason=nul_byte_reason).under_rule(
                _RULE_PUBLIC_PATTERN, blocked=_NUL_BYTE_BLOCKED
            )

        haystacks = self._take_cached_haystacks(hook_input)
        # What could not be read warns; what WAS read is still judged below, so a
        # positive finding never hides behind a gap (Plan 00478).
        # (cause, rephrase) pairs: each advisory remedy matches its own cause.
        unchecked = [(hay.unchecked, hay.unchecked_rephrase) for hay in haystacks if hay.unchecked]
        transcript_path = hook_input.get(HookInputField.TRANSCRIPT_PATH)

        for hay in haystacks:
            if not hay.public_patterns_apply:
                continue
            public_match = self._find_public_pattern_match(hay.text)
            if public_match is not None:
                return self._advised(
                    self._deny_public_pattern(
                        transcript_path,
                        self._safe_location(hay.location),
                        public_match,
                        self._line_of(hay, public_match),
                    ),
                    haystacks,
                )

        try:
            terms = self._secret_terms()
        except sr.SecretWordListUnreadableError as exc:
            # The path is named; the message carries no content or term. With no
            # terms to compare against, no positive finding is possible.
            unchecked.append(
                (
                    f"this call was NOT checked against the secret word list: {exc}",
                    _WORD_LIST_REPHRASE,
                )
            )
            terms = ()
        for hay in haystacks:
            index = sr.find_first_match_index(hay.text, terms)
            if index is not None:
                # The subject is echoed back in the deny reason, and the
                # subject is itself a thing that can MATCH — a file path, or
                # a whole git command line. Printing it raw would put the
                # term straight into the message the no-echo contract exists
                # to keep it out of: moving the leak, not closing it. The
                # TEXT is never echoed at all.
                return self._advised(
                    self._deny_secret_term(
                        transcript_path, sr.redact_text(hay.subject, terms), index, len(terms)
                    ),
                    haystacks,
                )

        if unchecked:
            return unknown_verdict_allow(
                HandlerID.SENSITIVE_CONTENT.config_key,
                "; ".join(cause for cause, _ in unchecked),
                " ".join(dict.fromkeys(rephrase for _, rephrase in unchecked)),
            )
        return GatingResult(decision=Decision.ALLOW)

    @staticmethod
    def _advised(denial: GatingResult, haystacks: list[_Haystack]) -> GatingResult:
        """``denial`` with the advisories of the haystacks that ask to ride along with a deny."""
        for hay in haystacks:
            if hay.advise_on_deny and hay.unchecked:
                denial = with_unknown_verdict(
                    denial,
                    HandlerID.SENSITIVE_CONTENT.config_key,
                    hay.unchecked,
                    hay.unchecked_rephrase,
                )
        return denial

    def _safe_location(self, location: str) -> str:
        """``location``, unless the label itself carries a pattern match (a path can)."""
        if self._find_public_pattern_match(location) is None:
            return location
        return _LOCATION_WITHHELD

    @staticmethod
    def _line_of(hay: _Haystack, match: dict[str, str]) -> str | None:
        """1-based line of ``match`` inside ``hay.text``, when the haystack reports lines.

        Qualified with its scope when ``text`` is a fragment of the file, so an
        Edit's line is never presented as a line of the file.
        """
        if not hay.report_line:
            return None
        line = str(hay.text.count("\n", 0, int(match[_OFFSET_KEY])) + 1)
        return f"{line} {hay.line_scope}" if hay.line_scope else line

    @classmethod
    def _metadata_location(cls, recording: str) -> str:
        """Which field of a git/gh command a metadata haystack came from."""
        tokens = _shell_tokens(recording)
        if tokens:
            tokens = [tokens[0].lstrip("({"), *tokens[1:]]
        for position, token in enumerate(tokens[:-1]):
            if token != _GIT_EXECUTABLE and not token.endswith(f"/{_GIT_EXECUTABLE}"):
                continue
            index = git_subcommand_index(tokens, position)
            if index is not None and tokens[index] in _GIT_FIELD_BY_SUBCOMMAND:
                return _GIT_FIELD_BY_SUBCOMMAND[tokens[index]]
        if _GH_BODY_PATTERN.search(recording):
            return _LOCATION_GH_BODY
        return _LOCATION_COMMAND_TEXT

    @staticmethod
    def _deny_public_pattern(
        transcript_path: str | None, location: str, match: dict[str, str], line: str | None
    ) -> GatingResult:
        """Deny a public-pattern match with a verbose-first/terse-after message.

        Verbosity is decided per (transcript_path, rule_id) via the shared
        DisclosureTracker (Plan 00116, Decision G). Only the pattern name and
        WHERE it matched are disclosed. The matched text, a snippet of it and
        the raw subject (a command line or path that may itself carry the
        match) never appear: a deny reason lands in the transcript.
        """
        name = match.get(_PATTERN_KEY_NAME, "unnamed")
        description = match.get(_PATTERN_KEY_DESCRIPTION, "")

        formatter = RuleFormatter()
        tracker = get_data_layer().disclosure
        if transcript_path and tracker.was_disclosed(
            transcript_path, RuleID.SENSITIVE_PUBLIC_PATTERN
        ):
            message = formatter.terse(_RULE_PUBLIC_PATTERN)
        else:
            if transcript_path:
                tracker.mark_disclosed(transcript_path, RuleID.SENSITIVE_PUBLIC_PATTERN)
            message = formatter.verbose(_RULE_PUBLIC_PATTERN)

        message += (
            f"\n\nLocation: {location}" + (f", line {line}" if line is not None else "") + "\n"
            f"Pattern: {name}" + (f" — {description}" if description else "") + "\n"
            "The matched text is deliberately not shown."
        )

        return GatingResult(
            decision=Decision.DENY, reason=message, rule=_RULE_PUBLIC_PATTERN.rule_id
        )

    @staticmethod
    def _deny_secret_term(
        transcript_path: str | None, subject: str, index: int, total: int
    ) -> GatingResult:
        """Deny a secret-word-list match with a verbose-first/terse-after message.

        Verbosity is decided per (transcript_path, rule_id) via the shared
        DisclosureTracker (Plan 00116, Decision G). ``subject`` is ALREADY
        redacted by the caller — this method never sees the raw term, so the
        no-echo security property holds regardless of verbosity. Only the
        entry index/total are appended, never the term itself.
        """
        formatter = RuleFormatter()
        tracker = get_data_layer().disclosure
        if transcript_path and tracker.was_disclosed(transcript_path, RuleID.SENSITIVE_SECRET_TERM):
            message = formatter.terse(_RULE_SECRET_TERM)
        else:
            if transcript_path:
                tracker.mark_disclosed(transcript_path, RuleID.SENSITIVE_SECRET_TERM)
            message = formatter.verbose(_RULE_SECRET_TERM)

        message += (
            f"\n\nMatched: entry {index} of {total} in the secret word list.\n"
            f"{_SUBJECT_LABEL}: {subject}"
        )

        return GatingResult(decision=Decision.DENY, reason=message, rule=_RULE_SECRET_TERM.rule_id)

    def get_claude_md(self) -> str | None:
        return (
            "## sensitive_content — blocked patterns and secret terms are never written\n\n"
            "A `Write`/`Edit` whose content matches a configured public pattern or a "
            "gitignored secret word list is blocked. Two sources, two different "
            "disclosure rules:\n\n"
            "**Public patterns** (`handlers.pre_tool_use.sensitive_content.options."
            "public_patterns`): named regexes. The deny reason names the pattern and "
            "WHERE it matched (file path and line, the git field, or the `gh` body) but "
            "never the matched text, because the reason is written to the transcript.\n\n"
            "**Secret word list** (`options.secret_word_list_path`, default "
            "`.claude/block-words.secret`, gitignored): a term never appears anywhere — "
            "not in the deny reason, not in any log, not in payload capture, not in a "
            "transcript archive. The deny reason names only an index "
            "(`entry N of M in the secret word list`), which is meaningless without the "
            "gitignored file. **Do NOT try to guess or work around the block, and do NOT "
            "open the secret word list file** — it is itself read-protected by "
            "`secret_file_guard` (Plan 00272); ask the user what the entry covers. "
            "Only the ADDED text is checked on `Edit` (`new_string`) — removing "
            "sensitive content is never blocked.\n\n"
            "**Git metadata is checked too.** File contents and file PATHS are only "
            "two of the seven places a term can enter a repository — the other five are "
            "git metadata, and none of them is a file write. So a `Bash` command that "
            "records metadata is also checked: `git commit` (messages), `git tag` "
            "(names and messages), `git branch` / `checkout -b` / `switch -c` (branch "
            "names), `git config user.name|user.email` (author identity), `git merge -m`. "
            "A match denies the command.\n\n"
            "**A Bash command that writes a FILE is NOT checked at write time; the "
            "`git commit` that would RECORD it is.** A Bash "
            "command that writes a file (`cat > f <<EOF`, `>`, `>>`, `tee`, `mv`, `cp`) "
            "reaches disk unexamined — no block, no advisory, no record — so the commit "
            "is the gate: the ADDED lines of every staged file (the working tree for "
            "`git commit -a`) are scanned at commit time, and a match denies the "
            "commit naming only the file path and the pattern name or entry index, "
            "never the line. Removing a term is never blocked (only added lines "
            "count), binary blobs are skipped, and a file whose added lines exceed "
            "512 KiB — or a commit past 4 MiB in total — is stood down with a log "
            "line rather than scanned partially. `git push` is NOT a surface: it "
            "carries nothing a commit did not, and a denied commit is never pushed. "
            "Still prefer `Write`/`Edit` for file content so the block lands before "
            "the bytes do.\n\n"
            "**A `gh` body is checked like a commit message.** `gh issue comment`, "
            "`gh pr comment`, `gh issue|pr create` and `gh issue|pr edit` publish a "
            "body to GitHub, which no history rewrite can retract, so an inline "
            "`--body`/`-b` value and the content of a `--body-file`/`-F <file>` are "
            "both scanned. A body file is named by path only. `gh api` is not "
            "covered (its `-F` is a field), and a body piped on stdin (`-F -`) cannot "
            "be judged — write it to a file instead.\n\n"
            "**Reading is never blocked.** Only commands that WRITE metadata are "
            "candidates, so `grep`, `cat`, `git log --grep=`, `git show`, "
            "`git branch --list` and `git tag -l` stay allowed even when the term is "
            "right there on the command line — searching for a term and removing it "
            "are exactly the work of cleaning a repository.\n\n"
            "If a compound command is denied because an unrelated part of it carries "
            "a term (`grep <term> f && git commit -m 'clean'`), split it into two "
            "calls rather than trying to disguise the term.\n\n"
            "Missing/empty/comments-only secret file = this source is inert. A list "
            "the config names but which is missing is reported once at SessionStart "
            "by `secret_file_hygiene_checker`."
        )

    def get_acceptance_tests(self) -> list[Any]:
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            RecommendedModel,
            TestType,
            ToolPayload,
        )

        # Plan 00243: only the PUBLIC-pattern probes can declare a payload.
        #
        # The secret-word-list probes below deliberately do NOT get one, and
        # that is a ruling rather than an omission. A declared payload has to
        # CONTAIN the content it sends, so giving one to a secret-list probe
        # would mean committing a live blocked term into tracked source -- the
        # one outcome the word list exists to prevent, and irreversible once
        # pushed. Their `command` therefore stays an instruction telling a
        # human tester to supply the term at test time, where it reaches no
        # file. Do not "finish the job" by inventing a payload for them.
        # `acceptance_path` rather than a bare relative string: a relative
        # `file_path` never reaches this handler at all, because
        # `absolute_path` sits ahead of it and denies the write first. Both
        # probes then report on a guard neither of them is about -- and the
        # ALLOW one reports a DENY, which looks like a defect here.
        public_pattern_probe = ToolPayload(
            tool_name=ToolName.WRITE,
            tool_input={
                "file_path": acceptance_path("sensitive-public-pattern-probe.txt"),
                "content": "deploy target: /var/www/vhosts/example",
            },
        )
        clean_probe = ToolPayload(
            tool_name=ToolName.WRITE,
            tool_input={
                "file_path": acceptance_path("sensitive-clean-probe.txt"),
                "content": "The quick brown fox jumps over the lazy dog.\n",
            },
        )

        return [
            AcceptanceTest(
                title="sensitive_content - blocks a configured public pattern",
                command=(
                    f"{public_pattern_probe.as_instruction()} "
                    "-- with public_patterns configured to match `/var/www/vhosts`"
                ),
                tool_payload=public_pattern_probe,
                description=(
                    "Content matching a configured public pattern is denied with a "
                    "reason naming the pattern and the location, never the matched text."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    rf"BLOCKED \[{RuleID.SENSITIVE_PUBLIC_PATTERN}\]",
                    r"Pattern:",
                ],
                safety_notes="Deny path — no file is written",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
            AcceptanceTest(
                title="sensitive_content - blocks a secret-list term without revealing it",
                command=(
                    "Use the Write tool to write content containing a term from "
                    "`.claude/block-words.secret` to a scratch file"
                ),
                harness_cannot_produce=(
                    "A dispatchable payload would have to CONTAIN a term from the "
                    "project's gitignored secret word list, which would then live "
                    "in this handler's own tracked source — the disclosure the "
                    "feature exists to prevent. The list is read-protected, so "
                    "nothing automated can obtain a term to embed; the attempt to "
                    "write this very reason was itself refused, for naming the "
                    "list's path. A permanent boundary, and a correct one. Covered "
                    "by tests/unit/handlers/pre_tool_use/test_sensitive_content.py, "
                    "which points the handler at a temporary list holding a "
                    "throwaway term."
                ),
                description=(
                    "Content matching a secret-list term is denied with a reason "
                    "naming only an entry index — never the term itself."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"entry \d+ of \d+", r"deliberately not shown"],
                safety_notes=(
                    "Deny path — no file is written. Verify manually that the deny "
                    "reason does not contain the actual secret term.\n"
                    "NEVER write to the operational secret list to set this test up. "
                    "Point `secret_word_list_path` at a TEMP file with a throwaway "
                    "term, restart, test, then restore the path. Overwriting the real "
                    "list fails silently: the guard simply stops guarding and the QA "
                    "scanner starts reporting a cleaner tree than reality, which is "
                    "exactly how a redaction gets declared finished with identifiers "
                    "still in it."
                ),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
            AcceptanceTest(
                title="sensitive_content - blocks a secret-list term in a commit message",
                command=(
                    'Use the Bash tool to run `git commit -m "<term>"` where <term> '
                    "comes from `.claude/block-words.secret`"
                ),
                harness_cannot_produce=(
                    "Same boundary as the Write case above: the command a payload "
                    "would dispatch has to carry the term itself. Covered by "
                    "tests/unit/handlers/pre_tool_use/test_sensitive_content.py."
                ),
                description=(
                    "Git METADATA is a leak surface no file write can reach. A term in "
                    "a commit message is denied with an entry index only, never the term."
                ),
                expected_decision=Decision.DENY,
                # Plan 00319 Task 4.2: NOT "deliberately not shown" -- this test
                # and its Write-probe sibling above share ONE per-transcript
                # verbose-disclosure budget for RuleID.SENSITIVE_SECRET_TERM. A
                # tester runs the playbook top-to-bottom in one session, so the
                # sibling fires first and spends the budget; this test then
                # genuinely sees the TERSE form, which never carries the verbose
                # rationale sentence. The index-only pattern below still holds on
                # every fire, verbose or terse, and is the substantive contract
                # this test exists to check (see the safety_notes leak check).
                expected_message_patterns=[r"entry \d+ of \d+"],
                safety_notes=(
                    "Deny path — no commit is made. Verify the deny reason contains "
                    "neither the term nor the raw command line."
                ),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
            AcceptanceTest(
                title="sensitive_content - blocks a secret-list term in staged content",
                command=(
                    "Copy a scratch file containing a term from the project's secret "
                    "word list into the tree with `cp`, `git add` it, then use the Bash "
                    'tool to run `git commit -m "clean message"`'
                ),
                harness_cannot_produce=(
                    "The staged file would have to CONTAIN a term from the gitignored "
                    "list, the same boundary as every secret-list probe. Covered by "
                    "tests/unit/handlers/pre_tool_use/test_sensitive_content.py, which "
                    "stages a throwaway term in a temporary repository and asserts the "
                    "deny reason carries the path and index but never the line."
                ),
                description=(
                    "A file that arrived by `cp`/`mv` never passed a Write/Edit; the "
                    "commit is the last gate before a history rewrite is the only "
                    "remedy. The deny names the staged PATH and an entry index only."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"entry \d+ of \d+", r"staged content of"],
                safety_notes=(
                    "Deny path — no commit is made. Verify the deny reason contains "
                    "neither the term nor any line of the staged file. Unstage and "
                    "delete the probe file afterwards."
                ),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
            AcceptanceTest(
                title="sensitive_content - blocks a public pattern in a gh comment body",
                command=(
                    "gh issue comment 1 --body 'deploy target: /var/www/vhosts/example' "
                    "-- with public_patterns configured to match `/var/www/vhosts`"
                ),
                dispatch_as_bash=True,
                description=(
                    "A GitHub comment is more public than a commit and cannot be "
                    "retracted by a rewrite, so a `gh` body is judged like a message."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    rf"BLOCKED \[{RuleID.SENSITIVE_PUBLIC_PATTERN}\]",
                    r"Pattern:",
                ],
                safety_notes="Denied before bash runs, so nothing is posted to GitHub.",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
            AcceptanceTest(
                title="sensitive_content - allows a read command naming a term",
                command=(
                    "Use the Bash tool to run `git log --grep=<term>` where <term> "
                    "comes from `.claude/block-words.secret`"
                ),
                harness_cannot_produce=(
                    "Same boundary as its two deny siblings — the command carries "
                    "the term — and worse as an automated probe: with no term in "
                    "it, an ALLOW would pass whether or not the handler ran, which "
                    "is the vacuous-pass shape this plan exists to remove. Covered "
                    "by tests/unit/handlers/pre_tool_use/test_sensitive_content.py."
                ),
                description=(
                    "Searching for a term must stay allowed — a guard that blocks its "
                    "own remedy gets switched off, which costs more than the leak."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="Allow path — read-only git command, nothing is written",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
            AcceptanceTest(
                title="sensitive_content - allows clean content",
                command=clean_probe.as_instruction(),
                tool_payload=clean_probe,
                description="Content matching neither source passes silently.",
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="Allow path",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
        ]
