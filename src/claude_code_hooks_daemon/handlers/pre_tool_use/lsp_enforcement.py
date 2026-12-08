"""LspEnforcementHandler - steers LLMs toward LSP tools instead of Grep/Bash grep.

Claude Code has LSP tools (goToDefinition, findReferences, hover, documentSymbol,
workspaceSymbol) providing semantic ~50ms code intelligence. But LLMs default to
Grep/Glob/Bash(grep/rg) for code navigation — slow, imprecise text searches.

This handler detects Grep and Bash(grep/rg) patterns that look like symbol lookups
and steers the LLM toward LSP tools instead.

Modes:
    block_once (default): Block first symbol grep with DENY, allow retries
    advisory: Always ALLOW with LSP guidance
    strict: Always DENY

LSP counts as available only where an enabled Claude Code plugin declares a
language server for the searched file type (Plan 00468 P5): Claude Code keeps
the LSP tool inactive until a code intelligence plugin for the language is
installed. The file type comes from the Grep ``glob``/``type``/``path`` or a
grep/rg command's ``--include``/``-g``/``-t`` flags and file targets; when
none names one and every target is a directory, a bounded survey of the files
those directories hold decides (a YAML-only tree is not covered by a Python
server); otherwise any enabled server counts.

No-LSP modes (when no enabled plugin serves the searched file type):
    advisory (default): Allow, and advise installing a code intelligence plugin
    block: Block anyway, with the same advice
    disable: Handler doesn't match
"""

import logging
import os
import re
import shlex
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final, NamedTuple

from claude_code_hooks_daemon.constants import (
    HandlerID,
    HandlerTag,
    HookInputField,
    Priority,
    ToolName,
)
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision, GatingResult, get_data_layer
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.relevance import Relevance, RelevanceContext
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.utils import GREP_TARGET_FIELDS, get_bash_command
from claude_code_hooks_daemon.utils import linear_shlex
from claude_code_hooks_daemon.utils.claude_config import session_config_dir
from claude_code_hooks_daemon.utils.claude_plugins import resolve_enabled_plugins
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_commit_parsing import SimpleCommand, simple_commands
from claude_code_hooks_daemon.utils.path_predicates import path_is_dir, path_is_file
from claude_code_hooks_daemon.utils.scratch_dir import acceptance_path

logger = logging.getLogger(__name__)

# --- Mode constants ---


class LspEnforcementMode:
    """Handler mode options."""

    BLOCK_ONCE = "block_once"
    ADVISORY = "advisory"
    STRICT = "strict"


class NoLspMode:
    """Behavior when LSP is not configured."""

    BLOCK = "block"
    ADVISORY = "advisory"
    DISABLE = "disable"


# --- Which file types a search covers ---

_GREP_GLOB_KEY: Final[str] = "glob"
_GREP_TYPE_KEY: Final[str] = "type"

#: ripgrep ``--type`` names (``rg --type-list``) for languages that code
#: intelligence plugins serve. An unlisted type names no file type.
_RG_TYPE_EXTENSIONS: Final[Mapping[str, tuple[str, ...]]] = {
    "c": (".c", ".h"),
    "cpp": (".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx", ".h"),
    "cs": (".cs",),
    "go": (".go",),
    "java": (".java",),
    "js": (".js", ".jsx", ".mjs", ".cjs"),
    "kotlin": (".kt", ".kts"),
    "lua": (".lua",),
    "php": (".php",),
    "py": (".py", ".pyi"),
    "ruby": (".rb",),
    "rust": (".rs",),
    "swift": (".swift",),
    "ts": (".ts", ".tsx", ".mts", ".cts"),
}

# A glob or path ending in one suffix (``*.ts``, ``src/a.py``) or a brace set
# of them (``*.{ts,tsx}``).
_BRACE_SUFFIXES = re.compile(r"\.\{([^{}]+)\}$")
_ONE_SUFFIX = re.compile(r"\.([A-Za-z0-9_+-]+)$")

# grep/rg options whose value names the searched files, and whether it is a
# glob or an rg type name.
_GLOB_OPTIONS: Final[frozenset[str]] = frozenset({"--include", "--glob", "-g"})
_TYPE_OPTIONS: Final[frozenset[str]] = frozenset({"--type", "-t"})
_REDIRECT_PREFIXES: Final[tuple[str, ...]] = (">", "<", "1>", "2>", "&>")

#: Directory entries a search target's survey reads before it gives up and
#: counts the search as covered by any enabled server.
_DIRECTORY_SURVEY_LIMIT: int = 2000

_CODE_INTELLIGENCE_ADVICE = (
    "Install a code intelligence plugin for the language (`/plugin`, Discover tab; "
    "https://code.claude.com/docs/en/discover-plugins#code-intelligence) and its "
    "language server binary."
)


def _suffixes(glob_or_path: str) -> frozenset[str]:
    """The file suffixes a glob or path ends in, lower-cased; empty if none."""
    braces = _BRACE_SUFFIXES.search(glob_or_path)
    if braces:
        return frozenset(
            f".{part.strip().lower()}" for part in braces.group(1).split(",") if part.strip()
        )
    single = _ONE_SUFFIX.search(glob_or_path)
    return frozenset({f".{single.group(1).lower()}"}) if single else frozenset()


def _type_suffixes(type_name: str) -> frozenset[str]:
    return frozenset(_RG_TYPE_EXTENSIONS.get(type_name.strip().lower(), ()))


def _grep_tool_suffixes(tool_input: Mapping[str, Any]) -> frozenset[str]:
    found: set[str] = set()
    for key in (_GREP_GLOB_KEY, *GREP_TARGET_FIELDS):
        value = tool_input.get(key)
        if isinstance(value, str):
            found |= _suffixes(value)
    type_name = tool_input.get(_GREP_TYPE_KEY)
    if isinstance(type_name, str):
        found |= _type_suffixes(type_name)
    return frozenset(found)


def _split_invocation(invocation: str) -> list[str]:
    try:
        return linear_shlex.split(invocation)
    except ValueError as exc:
        logger.debug("lsp_enforcement: unquoted split of %r: %s", invocation, exc)
        return invocation.split()


def _invocation_positionals(invocation: str) -> list[str]:
    """The pattern and file targets of one grep/rg invocation, options removed."""
    positionals: list[str] = []
    skip_value = False
    for token in _split_invocation(invocation)[1:]:
        if skip_value:
            skip_value = False
        elif token.startswith(_REDIRECT_PREFIXES):
            break
        elif token in _GLOB_OPTIONS | _TYPE_OPTIONS:
            skip_value = True
        elif not token.startswith("-"):
            positionals.append(token)
    return positionals


#: grep/rg options that take a separate value, so the token after one is not a
#: file target. The first group also supplies the search pattern itself.
_PATTERN_OPTIONS: Final[frozenset[str]] = frozenset({"-e", "-f", "--regexp", "--file"})
_VALUE_OPTIONS: Final[frozenset[str]] = _PATTERN_OPTIONS | frozenset(
    {
        "-m",
        "-A",
        "-B",
        "-C",
        "-d",
        "-D",
        "--max-count",
        "--after-context",
        "--before-context",
        "--context",
        "--exclude",
        "--exclude-dir",
        "--directories",
        "--devices",
    }
)

_PIPE_OPERATORS: Final[frozenset[str]] = frozenset({"|", "|&"})


def _reads_only_stdin(simple: SimpleCommand) -> bool:
    """True for a grep/rg that names no file and is fed by a pipe or an input redirect."""
    if not (simple.operator in _PIPE_OPERATORS or simple.reads_input):
        return False
    invocation = " ".join(simple.words)
    # grep -r with no target searches the cwd, whatever is piped in.
    if _RECURSIVE_SCAN_FLAG.search(invocation):
        return False
    return not _stdin_filter_file_targets(shlex.join(simple.words))


def _stdin_filter_file_targets(invocation: str) -> list[str]:
    """File targets of a grep/rg invocation: positionals minus option values and the pattern."""
    targets: list[str] = []
    skip_value = False
    pattern_seen = False
    for token in _split_invocation(invocation)[1:]:
        if skip_value:
            skip_value = False
        elif token.startswith(_REDIRECT_PREFIXES):
            break
        elif token in _VALUE_OPTIONS:
            skip_value = True
            pattern_seen = pattern_seen or token in _PATTERN_OPTIONS
        elif token.startswith("-"):
            pattern_seen = pattern_seen or token.startswith(("--regexp=", "--file="))
        elif token in _GLOB_OPTIONS | _TYPE_OPTIONS:
            skip_value = True
        elif pattern_seen:
            targets.append(token)
        else:
            pattern_seen = True
    return targets


def _has_lookup_grep(command: str) -> bool:
    """False when every grep in ``command`` is a stdin filter or a ``git grep``.

    A command with no grep this reading recognises (``xargs grep``, a grep inside
    ``$( )``) stays a lookup, as does any command holding one real grep/rg.
    """
    skipped = False
    for simple in simple_commands(command):
        if simple.git is not None and simple.git.subcommand == "grep":
            skipped = True
        elif simple.words and Path(simple.words[0]).name in ("grep", "rg"):
            if not _reads_only_stdin(simple):
                return True
            skipped = True
        elif any(word in ("grep", "rg") for word in simple.words):
            return True
    return not skipped


class _DirectorySurvey(NamedTuple):
    """What a bounded walk of a search's directory targets found."""

    decided: bool
    suffixes: frozenset[str]


_UNDECIDED: Final[_DirectorySurvey] = _DirectorySurvey(decided=False, suffixes=frozenset())


def _survey_directory_suffixes(directory: Path, served: frozenset[str]) -> _DirectorySurvey:
    """The file suffixes under ``directory``; undecided when the walk cannot tell.

    Stops early with the first served suffix found (the search is covered), and
    gives up at ``_DIRECTORY_SURVEY_LIMIT`` entries so a hook never walks a
    large tree. Hidden directories are skipped, as rg skips them by default.
    """
    found: set[str] = set()
    pending = [directory]
    seen = 0
    while pending:
        try:
            entries = list(os.scandir(pending.pop()))
        except OSError as exc:
            log_and_continue(
                logger,
                exc,
                reason=(
                    "an unreadable directory leaves the survey undecided, which keeps the "
                    "conservative answer: any enabled server covers the search"
                ),
            )
            return _UNDECIDED
        for entry in entries:
            seen += 1
            if seen > _DIRECTORY_SURVEY_LIMIT:
                return _UNDECIDED
            if entry.is_dir(follow_symlinks=False):
                if not entry.name.startswith("."):
                    pending.append(Path(entry.path))
                continue
            suffix = Path(entry.name).suffix.lower()
            if suffix:
                found.add(suffix)
                if suffix in served:
                    return _DirectorySurvey(decided=True, suffixes=frozenset(found))
    return _DirectorySurvey(decided=True, suffixes=frozenset(found))


def _invocation_suffixes(invocation: str) -> frozenset[str]:
    """File suffixes one grep/rg invocation's options and file targets name."""
    tokens = _split_invocation(invocation)
    found: set[str] = set()
    pending: str | None = None
    for token in tokens[1:]:
        if pending is not None:
            found |= _type_suffixes(token) if pending in _TYPE_OPTIONS else _suffixes(token)
            pending = None
            continue
        option, has_value, value = token.partition("=")
        if option in _GLOB_OPTIONS | _TYPE_OPTIONS:
            if not has_value:
                pending = option
            elif option in _TYPE_OPTIONS:
                found |= _type_suffixes(value)
            else:
                found |= _suffixes(value)
        elif token.startswith(_REDIRECT_PREFIXES):
            break
        elif not token.startswith("-"):
            found |= _suffixes(token)
    return frozenset(found)


# --- Pattern detection constants ---

# Definition keywords that precede a symbol name
_DEFINITION_KEYWORDS = re.compile(
    r"^(class|def|func|function|interface|struct|enum|type|trait|impl)\s+[A-Za-z_]\w*$"
)

# Import pattern: 'import SomeSymbol' or 'from X import Y'
_IMPORT_PATTERN = re.compile(r"^(import|from)\s+\w+")

# PascalCase identifier (at least two capital segments, e.g., FrontController)
_PASCAL_CASE = re.compile(r"^[A-Z][a-z]+(?:[A-Z][a-z0-9]*)+$")

# snake_case identifier with at least one underscore (e.g., get_bash_command)
_SNAKE_CASE = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)+$")

# Regex metacharacters that indicate a regex pattern rather than a symbol
_REGEX_METACHAR_PATTERN = re.compile(r"[.*+?{}()|\\^\[\]$]")

# Comment markers / annotation patterns (not symbols)
_COMMENT_MARKERS = frozenset(
    {
        "TODO",
        "FIXME",
        "HACK",
        "XXX",
        "NOTE",
        "WARN",
        "WARNING",
        "DEPRECATED",
        "BUG",
        "REVIEW",
    }
)

# Single-segment capitalised identifier (e.g. 'Path', 'HandlerID') used to
# classify a name imported via 'import X'. Distinct from _PASCAL_CASE, which
# requires at least two capitalised segments; a one-word capitalised import
# target (e.g. 'import Path') is still a symbol lookup worth steering to LSP.
_IMPORTED_SYMBOL = re.compile(r"^[A-Z][a-zA-Z0-9]+$")

# Bash grep/rg command pattern
#
# A single required separator CHARACTER, not a class-then-quantified-class
# pair (Plan 00466 N40 review 2 MA2): the previous
# `(?:^|\s|&&|\|\||;)\s*` had a lone `\s` alternative directly beside `\s*`,
# and both can claim the same run of whitespace -- quadratic on a long run
# with no eventual match (99 KB froze a live daemon for 73.5s). `re.search`
# tries every starting position, so a run of N separator characters before
# "grep"/"rg" still matches at the LAST one without needing the whole run
# consumed by one alternative -- correctness is unchanged, only the
# backtracking ambiguity is gone.
_BASH_GREP_PATTERN = re.compile(r"(?:^|[\s;&|])(?:grep|rg)\s+")

# Flag-skip group consumed before the search pattern in a grep/rg command.
# Handles, in priority order:
#   - long flag with attached value:   --type=py
#   - long flag with separate value:   --type py   (value skipped, not the symbol)
#   - clustered/short flag(s):         -rn  -e  -r
# The negative lookahead on the separate-value branch stops the flag-skip from
# swallowing a quoted search term as if it were a flag value.
_FLAG_SKIP = (
    r"(?:" r"--[A-Za-z][\w-]*=\S+\s+" r"|--[A-Za-z][\w-]*\s+(?![\"'])\S+\s+" r"|-[A-Za-z]+\s+" r")*"
)

# Extract the search pattern from a bash grep/rg command. Group 1 captures a
# quoted pattern, group 2 captures an unquoted token.
#
# The command word must start a word: ``(?<![\w-])`` stops ``semgrep shell_check``
# (an argument list) from reading as ``grep shell_check``.
_BASH_GREP_EXTRACT = re.compile(
    rf"(?<![\w-])(?:grep|rg)\s+{_FLAG_SKIP}[\"']([^\"']+)[\"']"
    rf"|(?<![\w-])(?:grep|rg)\s+{_FLAG_SKIP}(\S+)"
)

# Recursive-scan indicators for a Bash grep/rg command. Only the SHORT-flag
# branch admits any cluster containing r/R (grep's only letter meaning
# "recursive" — no other GNU grep short option overlaps with it); the
# negative lookahead after the leading '-' stops that branch from reaching
# into a LONG flag name that merely happens to contain the letter (e.g.
# --color). Long flags are matched by exact name only.
_RECURSIVE_SCAN_FLAG = re.compile(r"(?<![\w-])-(?:-recursive\b|(?!-)[A-Za-z]*[rR][A-Za-z]*\b)")

# Shell segment terminators — a Bash grep/rg invocation's positional
# arguments stop at the first one of these (or end of string).
#
# A NEWLINE belongs here for the same reason ``;`` does: bash treats both as
# top-level command separators. Omitting it (Plan 00234/00236) meant every
# subsequent LINE of a multi-line script was counted as another positional
# argument to the grep, so the single-file exemption survived only in
# one-liners.
_SEGMENT_TERMINATOR = re.compile(r"&&|\|\||[;|\n]")

# --- LSP operation mapping ---

_LSP_OP_DEFINITION = "goToDefinition"
_LSP_OP_REFERENCES = "findReferences"
_LSP_OP_WORKSPACE_SYMBOL = "workspaceSymbol"

# --- Acceptance-test plugin fixtures (hermeticity: CI has no Claude Code
# plugin enabled at all; a dev container may have one enabled for its own
# work. Two of this handler's own probes must DENY only because THEY declare
# an LSP plugin, never because the container answering them happens to have
# one -- so each carries its own fixture Claude config, pointed at through
# `transcript_path` (`AcceptanceTest.extra_hook_input`), the same seam
# `LspEnforcementHandler._hook_config_dir` reads via `session_config_dir`.

_LSP_FIXTURE_ROOT: Final[str] = "acceptance-test-lsp-enforcement"
_LSP_FIXTURE_WITH_PLUGIN: Final[str] = f"{_LSP_FIXTURE_ROOT}/with-plugin"
_LSP_FIXTURE_WITHOUT_PLUGIN: Final[str] = f"{_LSP_FIXTURE_ROOT}/without-plugin"
_LSP_FIXTURE_CLEANUP: Final[list[str]] = [f"rm -rf untracked/acceptance/{_LSP_FIXTURE_ROOT}"]

#: A minimal plugin manifest declaring an LSP server INLINE (no separate
#: `.lsp.json`): `command`/`extensionToLanguage` are read straight off it by
#: `claude_plugins._ComponentCollector.lsp_servers`.
_LSP_FIXTURE_MANIFEST_JSON: Final[str] = (
    '{"name": "lsptest", "lspServers": {"pyright": '
    '{"command": "pyright-langserver", "extensionToLanguage": {".py": "python"}}}}'
)
_LSP_FIXTURE_SETTINGS_JSON: Final[str] = '{"enabledPlugins": {"lsptest@lsptest-mkt": true}}'


def _lsp_fixture_installed_plugins_json(install_path: str) -> str:
    """`installed_plugins.json` content for one `scope: user` install record.

    `scope: user` (not `project`/`local`) so `claude_plugins._choose_install`
    takes the record unconditionally -- it never has to match a `projectPath`
    against whichever checkout is running the probe.
    """
    return (
        '{"plugins": {"lsptest@lsptest-mkt": [{"scope": "user", "installPath": "'
        + install_path
        + '", "version": "1.0.0"}]}}'
    )


def _lsp_fixture_with_plugin() -> tuple[list[str], str]:
    """Setup commands and `transcript_path` for a fixture WITH an LSP plugin."""
    base = f"untracked/acceptance/{_LSP_FIXTURE_WITH_PLUGIN}"
    install_path = acceptance_path(_LSP_FIXTURE_WITH_PLUGIN, "plugins", "lsptest")
    setup = [
        f"mkdir -p {base}/plugins/lsptest/.claude-plugin",
        f"printf '{_LSP_FIXTURE_SETTINGS_JSON}' > {base}/settings.json",
        (
            f"printf '{_lsp_fixture_installed_plugins_json(install_path)}' > "
            f"{base}/plugins/installed_plugins.json"
        ),
        (
            f"printf '{_LSP_FIXTURE_MANIFEST_JSON}' > "
            f"{base}/plugins/lsptest/.claude-plugin/plugin.json"
        ),
    ]
    transcript_path = acceptance_path(
        _LSP_FIXTURE_WITH_PLUGIN, "projects", "lspfixture", "lspsession.jsonl"
    )
    return setup, transcript_path


def _lsp_fixture_without_plugin() -> tuple[list[str], str]:
    """Setup commands and `transcript_path` for a fixture with NO LSP plugin.

    An empty, otherwise-untouched config dir: `resolve_enabled_plugins` reads
    an absent `settings.json`/`installed_plugins.json` as "nothing enabled"
    (`claude_plugins._read_json_object` returns None for a missing file), so
    no plugin files are needed here, only the directory itself.
    """
    base = f"untracked/acceptance/{_LSP_FIXTURE_WITHOUT_PLUGIN}"
    setup = [f"mkdir -p {base}"]
    transcript_path = acceptance_path(
        _LSP_FIXTURE_WITHOUT_PLUGIN, "projects", "lspfixture", "lspsession.jsonl"
    )
    return setup, transcript_path


# Single rule: block_once/advisory/strict is a VERBOSITY/CADENCE knob on the
# same concept, "use LSP instead of grep for a symbol lookup" -- not a
# different violation per mode.
_LSP_RULE = Rule(
    rule_id=RuleID.LSP_SYMBOL_LOOKUP,
    blocked="a symbol-like Grep/Bash grep lookup",
    why="LSP tools give semantic ~50ms code intelligence; grep is slow and imprecise",
    fix="Use goToDefinition/findReferences/workspaceSymbol/hover/documentSymbol instead",
    verbose=(
        "Available LSP operations:\n"
        "  - goToDefinition: Find where a symbol is defined\n"
        "  - findReferences: Find all references to a symbol\n"
        "  - workspaceSymbol: Search for symbols across the workspace\n"
        "  - hover: Get type info and documentation for a symbol\n"
        "  - documentSymbol: Get all symbols in a file"
    ),
)


class LspEnforcementHandler(PreToolUseHandlerBase):
    """Enforce LSP tool usage instead of Grep/Bash grep for symbol lookups.

    Detects patterns like 'class ClassName', 'def func_name', PascalCase identifiers,
    and snake_case identifiers in Grep tool and Bash grep/rg commands.
    """

    # Opt-in: many projects have no LSP configured (Plan 00133). Must stay
    # consistent with the template's `enabled: false`
    # (test_default_enabled_template_consistency).
    default_enabled = False

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.LSP_ENFORCEMENT,
            priority=Priority.LSP_ENFORCEMENT,
            tags=[HandlerTag.WORKFLOW, HandlerTag.BLOCKING, HandlerTag.TERMINAL],
        )
        self._formatter = RuleFormatter()
        # Claude Code's config and managed-settings dirs; None means the
        # resolver's defaults (test seams).
        self._config_dir: Path | None = None
        self._managed_dir: Path | None = None

    def _get_mode(self) -> str:
        """Get configured mode (set by registry via setattr)."""
        return getattr(self, "_mode", LspEnforcementMode.BLOCK_ONCE)

    def _get_no_lsp_mode(self) -> str:
        """Get configured no_lsp_mode (set by registry via setattr)."""
        return getattr(self, "_no_lsp_mode", NoLspMode.ADVISORY)

    def get_relevance(self, context: RelevanceContext) -> Relevance:
        """Relevant only where an enabled plugin declares a language server."""
        available = bool(self._served_suffixes(context.project_root, None))
        return Relevance.when(
            available,
            present="an enabled Claude Code plugin provides a language server",
            absent=(
                "no enabled Claude Code plugin provides a language server "
                "(install a code intelligence plugin)"
            ),
        )

    def _project_root(self) -> Path:
        root = getattr(self, "_workspace_root", None)
        if root is not None:
            return Path(root)
        try:
            return ProjectContext.project_root()
        except RuntimeError as exc:
            logger.debug("lsp_enforcement: no project context, using cwd: %s", exc)
            return Path.cwd()

    def _hook_config_dir(self, hook_input: dict[str, Any] | None) -> Path | None:
        """The Claude config dir to resolve plugins from for this request.

        ``self._config_dir`` is the pure test seam (set by a unit test); when
        it is unset, the calling SESSION's own config dir -- read from the
        hook payload's ``transcript_path`` (Plan 00468 G10) -- takes
        precedence over the DAEMON's ambient one. That is what makes
        ``get_acceptance_tests``' probes hermetic: a probe declares its own
        fixture config via ``transcript_path`` (``AcceptanceTest.
        extra_hook_input``), so the answer no longer depends on whatever
        plugin the CONTAINER this daemon happens to run in has enabled.
        ``None`` (no hook_input, or no resolvable session) falls through to
        :func:`resolve_enabled_plugins`'s own default.
        """
        if self._config_dir is not None:
            return self._config_dir
        if hook_input is None:
            return None
        return session_config_dir(hook_input.get(HookInputField.TRANSCRIPT_PATH))

    def _served_suffixes(
        self, project_root: Path, hook_input: dict[str, Any] | None
    ) -> frozenset[str]:
        """Every file suffix an enabled plugin's language server declares."""
        inventory = resolve_enabled_plugins(
            project_root,
            config_dir=self._hook_config_dir(hook_input),
            managed_dir=self._managed_dir,
        )
        return frozenset(
            suffix.lower() for server in inventory.lsp_servers() for suffix in server.extensions
        )

    @staticmethod
    def _searched_suffixes(hook_input: dict[str, Any]) -> frozenset[str]:
        """The file suffixes this search names; empty when it names none."""
        tool_name = hook_input.get(HookInputField.TOOL_NAME)
        if tool_name == ToolName.GREP:
            tool_input = hook_input.get(HookInputField.TOOL_INPUT)
            return _grep_tool_suffixes(tool_input) if isinstance(tool_input, dict) else frozenset()
        command = get_bash_command(hook_input) or ""
        found: set[str] = set()
        for match in _BASH_GREP_EXTRACT.finditer(command):
            invocation = command[match.start() :]
            terminator = _SEGMENT_TERMINATOR.search(invocation)
            found |= _invocation_suffixes(
                invocation[: terminator.start()] if terminator else invocation
            )
        return frozenset(found)

    def _searched_targets(self, hook_input: dict[str, Any]) -> list[Path]:
        """The search's file/directory targets, resolved against the hook cwd."""
        if hook_input.get(HookInputField.TOOL_NAME) == ToolName.GREP:
            tool_input = hook_input.get(HookInputField.TOOL_INPUT)
            targets = (
                [
                    tool_input[key]
                    for key in GREP_TARGET_FIELDS
                    if isinstance(tool_input.get(key), str)
                ]
                if isinstance(tool_input, dict)
                else []
            )
        else:
            command = get_bash_command(hook_input) or ""
            targets = []
            for match in _BASH_GREP_EXTRACT.finditer(command):
                invocation = command[match.start() :]
                terminator = _SEGMENT_TERMINATOR.search(invocation)
                # The first positional is the search pattern, not a target.
                targets += _invocation_positionals(
                    invocation[: terminator.start()] if terminator else invocation
                )[1:]
        base = self._search_base(hook_input)
        return [base / target for target in targets]

    def _judged_targets(self, hook_input: dict[str, Any]) -> tuple[list[Path], list[Path]] | None:
        """The search's (directories, files), or None when any target cannot be judged.

        Every target must be an existing directory or regular file. A missing
        or unreadable target, or no target at all, cannot say what is searched.
        """
        targets = self._searched_targets(hook_input)
        if not targets:
            return None
        directories = [t for t in targets if path_is_dir(t, unreadable_means=False)]
        files = [t for t in targets if t not in directories]
        if not all(path_is_file(f, unreadable_means=False) for f in files):
            return None
        return directories, files

    def _lsp_coverage(self, hook_input: dict[str, Any]) -> tuple[bool, frozenset[str]]:
        """Whether an enabled server covers this search, and the suffixes it names.

        A search that names no file type is judged by its existing targets: a
        named file by its own suffix (none means unserved) and a directory by
        what a bounded survey finds. When a target cannot be judged (missing,
        unreadable, or none named) any enabled server covers it.
        """
        searched = self._searched_suffixes(hook_input)
        served = self._served_suffixes(self._project_root(), hook_input)
        if searched:
            return bool(searched & served), searched
        judged = self._judged_targets(hook_input) if served else None
        if judged is None:
            return bool(served), searched
        directories, files = judged
        # A named file is judged by its own suffix; no suffix means unserved.
        surveyed: set[str] = {f.suffix.lower() for f in files if f.suffix}
        if surveyed & served:
            return True, frozenset(surveyed)
        for directory in directories:
            survey = _survey_directory_suffixes(directory, served)
            if not survey.decided:
                return True, searched
            surveyed |= survey.suffixes
        return bool(surveyed & served), frozenset(surveyed)

    def _get_block_count(self, session_id: str | None = None) -> int:
        """Get number of previous blocks by this handler in ``session_id``.

        A ``None`` session falls back to the daemon-wide count (an
        unattributed event cannot be scoped better than that).

        Returns 0 when the data layer is unavailable (RuntimeError raised by
        ProjectContext resolution). The failure is logged rather than silently
        swallowed so a persistently unavailable/corrupt history is observable.
        Unexpected exceptions propagate (FAIL FAST) instead of degrading the
        block_once gate to permanently-allow.
        """
        try:
            return get_data_layer().history.count_blocks_by_handler(
                self.name, session_id=session_id
            )
        except RuntimeError as exc:
            log_and_continue(
                logger,
                exc,
                reason=(
                    "unreadable block history counts as zero prior blocks, so the session is "
                    "treated as fresh; the enforcement advice itself is unaffected"
                ),
            )
            return 0

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Check if this is a symbol-like grep that LSP could handle better."""
        tool_name = hook_input.get(HookInputField.TOOL_NAME)

        # Only intercept Grep and Bash tools
        if tool_name not in (ToolName.GREP, ToolName.BASH):
            return False

        # A Bash grep/rg already scoped to ONE named file is a literal-string
        # check on a file the caller already knows about, not a project-wide
        # symbol lookup — LSP's goToDefinition/findReferences/workspaceSymbol
        # have nothing extra to offer over just reading that one file.
        if tool_name == ToolName.BASH:
            command = get_bash_command(hook_input)
            if command and self._is_single_file_bash_grep(command, self._search_base(hook_input)):
                return False
            # A grep that filters stdin, and `git grep` (content git holds, at a
            # ref or not), search no file a language server indexes.
            if command and not _has_lookup_grep(command):
                return False

        # Extract the search pattern
        pattern = self._extract_search_pattern(hook_input, tool_name)
        if not pattern or not self._is_symbol_like(pattern):
            return False

        # Last, because it reads the plugin inventory: with no_lsp_mode=disable,
        # stay out of a search no enabled language server covers.
        if self._get_no_lsp_mode() == NoLspMode.DISABLE:
            return self._lsp_coverage(hook_input)[0]
        return True

    def _search_base(self, hook_input: dict[str, Any]) -> Path:
        """The directory relative search targets resolve against: the hook cwd."""
        cwd = hook_input.get(HookInputField.CWD)
        return Path(cwd) if isinstance(cwd, str) and cwd else self._project_root()

    def _is_single_file_bash_grep(self, command: str, base: Path) -> bool:
        """True when EVERY grep/rg invocation in the command names one file.

        The exemption describes the whole command, so one narrow grep must not
        buy cover for a project-wide one later in the same call — with only the
        first invocation inspected, ``grep -n x a.py`` followed by
        ``grep -rn x src/`` was exempt on the strength of its first line.
        """
        matches = list(_BASH_GREP_EXTRACT.finditer(command))
        if not matches:
            return False
        return all(self._invocation_targets_one_file(command, match, base) for match in matches)

    def _invocation_targets_one_file(self, command: str, match: re.Match[str], base: Path) -> bool:
        """True when a single grep/rg invocation's target is exactly one named file.

        False (i.e. "still enforce") whenever the scan could plausibly touch
        more than one file: a recursive flag, a directory target (trailing
        ``/``, ``.``/``..``, or an existing directory resolved against
        ``base``), a glob, more than one positional argument, or NO target at
        all (defaults to the whole cwd/stdin).
        """
        invocation = command[match.start() : match.end()]
        if _RECURSIVE_SCAN_FLAG.search(invocation):
            return False

        tail = command[match.end() :]
        terminator = _SEGMENT_TERMINATOR.search(tail)
        if terminator:
            tail = tail[: terminator.start()]
        targets = tail.split()

        if len(targets) != 1:
            return False
        target = targets[0]
        if target in (".", ".."):
            return False
        if target.endswith("/"):
            return False
        if any(glob_char in target for glob_char in ("*", "?", "[")):
            return False
        # rg searches a bare directory recursively. An unreadable target
        # cannot be shown to be a directory, so it keeps the one-file answer.
        if path_is_dir(base / target, unreadable_means=False):
            return False
        return True

    def _extract_search_pattern(
        self, hook_input: dict[str, Any], tool_name: str | None
    ) -> str | None:
        """Extract the search pattern from Grep tool or Bash grep/rg command."""
        if tool_name == ToolName.GREP:
            tool_input = hook_input.get(HookInputField.TOOL_INPUT)
            if not isinstance(tool_input, dict):
                return None
            return tool_input.get("pattern")

        if tool_name == ToolName.BASH:
            command = get_bash_command(hook_input)
            if not command:
                return None
            # Only match if this is a grep/rg command
            if not _BASH_GREP_PATTERN.search(command):
                return None
            return self._extract_bash_grep_pattern(command)

        return None

    def _extract_bash_grep_pattern(self, command: str) -> str | None:
        """Extract the search pattern from a bash grep/rg command string."""
        match = _BASH_GREP_EXTRACT.search(command)
        if not match:
            return None
        # Group 1 is quoted pattern, group 2 is unquoted
        return match.group(1) or match.group(2)

    def _is_symbol_like(self, pattern: str) -> bool:
        """Determine if a search pattern looks like a symbol lookup vs text search.

        Returns True if pattern appears to be a symbol name (identifier).
        Returns False if pattern appears to be a regex/text search.
        """
        pattern = pattern.strip()
        if not pattern:
            return False

        # Comment markers are not symbols
        if pattern in _COMMENT_MARKERS:
            return False

        # Definition keywords: 'class Foo', 'def bar', 'interface Baz'
        if _DEFINITION_KEYWORDS.match(pattern):
            return True

        # Import pattern: 'import X'
        if _IMPORT_PATTERN.match(pattern):
            # Only if the imported name looks like a symbol
            parts = pattern.split()
            if len(parts) >= 2:
                last_part = parts[-1]
                if _PASCAL_CASE.match(last_part) or _SNAKE_CASE.match(last_part):
                    return True
                # Short single-segment capitalised import target is still a symbol
                if _IMPORTED_SYMBOL.match(last_part):
                    return True
            return False

        # If pattern contains regex metacharacters, it's a regex search
        if _REGEX_METACHAR_PATTERN.search(pattern):
            return False

        # PascalCase identifier (e.g., FrontController, HookResult)
        if _PASCAL_CASE.match(pattern):
            return True

        # snake_case identifier with underscores (e.g., get_bash_command)
        if _SNAKE_CASE.match(pattern):
            return True

        # Anything else (multi-word text, bare lowercase words, etc.) is a text
        # search, not a symbol lookup.
        return False

    def _suggest_lsp_operation(self, pattern: str) -> str:
        """Map a grep pattern to the most appropriate LSP operation."""
        pattern = pattern.strip()

        # Definition patterns -> goToDefinition + workspaceSymbol
        if _DEFINITION_KEYWORDS.match(pattern):
            return _LSP_OP_DEFINITION

        # Import patterns -> findReferences
        if _IMPORT_PATTERN.match(pattern):
            return _LSP_OP_REFERENCES

        # Plain identifiers -> workspaceSymbol (broad search) or findReferences
        return _LSP_OP_WORKSPACE_SYMBOL

    def get_rules(self) -> list[Rule]:
        """Return the single Rule backing this handler's blocking behaviour."""
        return [_LSP_RULE]

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Handle a symbol-like grep, steering toward LSP tools.

        block_once/advisory/strict is a cadence knob on ONE concept, so the
        rule ID is fixed regardless of mode -- unlike destructive_git's
        DisclosureTracker ladder, this handler already self-limits its own
        way (block_once's session-scoped block count), which this migration
        preserves unchanged; only the surrounding message now leads with
        the rule ID via RuleFormatter.
        """
        tool_name = hook_input.get(HookInputField.TOOL_NAME)
        pattern = self._extract_search_pattern(hook_input, tool_name) or ""
        lsp_available, searched = self._lsp_coverage(hook_input)
        mode = self._get_mode()
        no_lsp_mode = self._get_no_lsp_mode()

        # If LSP not available and no_lsp_mode=advisory, downgrade to advisory
        if not lsp_available and no_lsp_mode == NoLspMode.ADVISORY:
            mode = LspEnforcementMode.ADVISORY

        suggested_op = self._suggest_lsp_operation(pattern)
        dynamic_detail = self._build_dynamic_detail(pattern, suggested_op, lsp_available, searched)

        # Determine decision based on mode
        if mode == LspEnforcementMode.ADVISORY:
            return GatingResult(decision=Decision.ALLOW, context=[dynamic_detail])

        deny_reason = f"{self._formatter.verbose(_LSP_RULE)}\n\n{dynamic_detail}"

        if mode == LspEnforcementMode.STRICT:
            return GatingResult(decision=Decision.DENY, reason=deny_reason)

        # block_once: deny first time IN THIS SESSION, allow subsequent.
        # The daemon is shared across sessions (Plan 00127), so the count
        # must be session-scoped or one session's block consumes every
        # other session's one-time deny (Plan 00277 Task 2.1).
        block_count = self._get_block_count(hook_input.get(HookInputField.SESSION_ID))
        if block_count == 0:
            return GatingResult(decision=Decision.DENY, reason=deny_reason)
        return GatingResult(decision=Decision.ALLOW, context=[dynamic_detail])

    @staticmethod
    def _build_dynamic_detail(
        pattern: str, suggested_op: str, lsp_available: bool, searched: frozenset[str]
    ) -> str:
        """Build the per-invocation guidance (pattern, suggestion, availability)."""
        if lsp_available:
            return (
                f"LSP tool available for this lookup: pattern '{pattern}' looks like a "
                f"symbol search.\n\nSuggested LSP operation: {suggested_op}"
            )
        files = f"{', '.join(sorted(searched))} files" if searched else "this project"
        return (
            f"Pattern '{pattern}' looks like a symbol search, but no enabled Claude Code "
            f"plugin provides a language server for {files}, so the LSP tool cannot "
            f"answer it.\n\n{_CODE_INTELLIGENCE_ADVICE}"
        )

    def get_claude_md(self) -> str | None:
        return (
            "## lsp_enforcement — use LSP tools for code symbol lookups\n\n"
            "Using `Grep` or `Bash` (grep/rg) to find class definitions, function "
            "signatures, or symbol references is blocked or redirected to LSP tools, "
            "which are faster and semantically accurate.\n\n"
            "**Prefer LSP tools for**:\n"
            "- Finding where a class or function is defined → `goToDefinition`\n"
            "- Finding all usages of a symbol → `findReferences`\n"
            "- Getting type information or documentation → `hover`\n"
            "- Listing all symbols in a file → `documentSymbol`\n"
            "- Searching symbols across the project → `workspaceSymbol`\n\n"
            "**Grep/Bash grep is still appropriate for**: text patterns in content, "
            "log searching, finding strings in config files. A grep that filters "
            "another command's output (`cmd | grep x`, or fed by `<` or `<<<`) and "
            "`git grep` are never judged: they search no file a language server "
            "indexes.\n\n"
            "Default mode (`block_once`): the first symbol-lookup grep in a session "
            "is denied with guidance; subsequent retries are allowed.\n\n"
            "It enforces only where an enabled Claude Code plugin provides a language "
            "server for the searched file type (from the glob, type or path; for a "
            "bare directory target, from the files the directory holds). "
            "Elsewhere the default `no_lsp_mode: advisory` only suggests installing "
            "a code intelligence plugin."
        )

    def get_acceptance_tests(self) -> list[Any]:
        """Return acceptance tests for LSP enforcement handler."""
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            RecommendedModel,
            TestType,
            ToolPayload,
        )

        # Stated once; the prose is rendered from it (Plan 00243). Scoped to
        # `src` so a project's flaggable-directory guard, which denies an
        # unscoped Grep before this handler is reached, does not decide them.
        class_lookup_probe = ToolPayload(
            tool_name=ToolName.GREP,
            tool_input={"pattern": "class FrontController", "path": "src"},
        )
        regex_search_probe = ToolPayload(
            tool_name=ToolName.GREP,
            tool_input={"pattern": "log.*Error", "path": "src"},
        )
        with_plugin_setup, with_plugin_transcript = _lsp_fixture_with_plugin()
        without_plugin_setup, without_plugin_transcript = _lsp_fixture_without_plugin()

        return [
            AcceptanceTest(
                title="Block Grep for class definition",
                command=class_lookup_probe.as_instruction(),
                tool_payload=class_lookup_probe,
                description=(
                    "When using Grep to search for a class definition like "
                    "'class FrontController', the handler should block and suggest "
                    "using LSP goToDefinition or workspaceSymbol instead. Declares "
                    "its own fixture plugin (via transcript_path) so the DENY holds "
                    "regardless of whether this container's own Claude config "
                    "enables an LSP plugin."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"LSP",
                    r"goToDefinition|workspaceSymbol",
                ],
                safety_notes=(
                    "Uses Grep tool - safe, read-only operation. A project denying "
                    'Grep at source (`permissions.deny: ["Grep"]` in '
                    "`.claude/settings.json` -- the same generic mechanism "
                    "artifact_publish_blocker documents for Artifact/enableArtifact) "
                    "removes the tool entirely; a runner without it available "
                    "records a valid SKIP rather than attempting this test."
                ),
                test_type=TestType.BLOCKING,
                setup_commands=with_plugin_setup,
                cleanup_commands=_LSP_FIXTURE_CLEANUP,
                extra_hook_input={HookInputField.TRANSCRIPT_PATH: with_plugin_transcript},
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
            AcceptanceTest(
                title="Advisory Grep for class definition with no LSP plugin enabled",
                command=class_lookup_probe.as_instruction(),
                tool_payload=class_lookup_probe,
                description=(
                    "The mirror of 'Block Grep for class definition': the identical "
                    "symbol-like pattern, but its fixture Claude config enables no "
                    "plugin at all, so no_lsp_mode's default (advisory) must allow "
                    "it instead of denying."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes=(
                    "Uses Grep tool - safe, read-only operation. A project denying "
                    'Grep at source (`permissions.deny: ["Grep"]` in '
                    "`.claude/settings.json` -- the same generic mechanism "
                    "artifact_publish_blocker documents for Artifact/enableArtifact) "
                    "removes the tool entirely; a runner without it available "
                    "records a valid SKIP rather than attempting this test."
                ),
                test_type=TestType.ADVISORY,
                setup_commands=without_plugin_setup,
                cleanup_commands=_LSP_FIXTURE_CLEANUP,
                extra_hook_input={HookInputField.TRANSCRIPT_PATH: without_plugin_transcript},
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
            AcceptanceTest(
                title="Allow Grep for regex pattern",
                command=regex_search_probe.as_instruction(),
                tool_payload=regex_search_probe,
                description=(
                    "When using Grep to search for a regex pattern like "
                    "'log.*Error', the handler should NOT trigger because "
                    "this is a legitimate text search that LSP cannot do."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes=(
                    "Uses Grep tool - safe, read-only operation. A project denying "
                    'Grep at source (`permissions.deny: ["Grep"]` in '
                    "`.claude/settings.json` -- the same generic mechanism "
                    "artifact_publish_blocker documents for Artifact/enableArtifact) "
                    "removes the tool entirely; a runner without it available "
                    "records a valid SKIP rather than attempting this test."
                ),
                test_type=TestType.ADVISORY,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
            AcceptanceTest(
                title="Block Bash rg for function definition",
                command='rg "def get_bash_command" src/',
                dispatch_as_bash=True,
                description=(
                    "When using Bash to run rg searching for a function definition, "
                    "the handler should block and suggest LSP tools instead. Declares "
                    "its own fixture plugin (via transcript_path) so the DENY holds "
                    "regardless of whether this container's own Claude config "
                    "enables an LSP plugin."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"LSP",
                    r"goToDefinition|workspaceSymbol",
                ],
                safety_notes="Uses rg - safe, read-only operation",
                test_type=TestType.BLOCKING,
                setup_commands=with_plugin_setup,
                cleanup_commands=_LSP_FIXTURE_CLEANUP,
                extra_hook_input={HookInputField.TRANSCRIPT_PATH: with_plugin_transcript},
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
            AcceptanceTest(
                title="Advisory Bash rg for function definition with no LSP plugin enabled",
                command='rg "def get_bash_command" src/',
                dispatch_as_bash=True,
                description=(
                    "The mirror of 'Block Bash rg for function definition': the "
                    "identical symbol-like rg command, but its fixture Claude config "
                    "enables no plugin at all, so no_lsp_mode's default (advisory) "
                    "must allow it instead of denying."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="Uses rg - safe, read-only operation",
                test_type=TestType.ADVISORY,
                setup_commands=without_plugin_setup,
                cleanup_commands=_LSP_FIXTURE_CLEANUP,
                extra_hook_input={HookInputField.TRANSCRIPT_PATH: without_plugin_transcript},
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
            AcceptanceTest(
                title="Allow Bash grep scoped to one named file",
                command='grep -n "hook_input" src/claude_code_hooks_daemon/core/hook_result.py',
                dispatch_as_bash=True,
                description=(
                    "A grep already scoped to a single named file is a literal-"
                    "string check on a file the caller already knows about, not "
                    "a project-wide symbol lookup — must NOT be blocked. "
                    "Regression test for a dogfooding false positive (Plan 00200)."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="Uses grep - safe, read-only operation",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
        ]
