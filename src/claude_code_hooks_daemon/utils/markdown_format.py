"""Shared markdown formatting transform (mdformat + mdformat-gfm).

Single source of truth for the canonical markdown reformat used by:

- the ``markdown_table_formatter`` PostToolUse handler (after Write/Edit of .md),
- the ``format-markdown`` CLI command, and
- the CLAUDE.md injector (after writing the ``<hooksdaemon>`` block).

Extracting the transform here keeps the frontmatter-preserving,
thematic-break-restoring reformat byte-for-byte identical across all three
call sites, so a file formatted by one is already canonical for the others
(no churn diff when a later Write/Edit triggers the PostToolUse formatter).

Those three rewrite a FILE, so they call :func:`format_markdown_document`,
which refuses a document holding merge-conflict markers.
"""

import functools
import hashlib
import importlib.metadata
import logging
import re
from collections.abc import Callable
from typing import Any, Final

import yaml

from claude_code_hooks_daemon.utils.conflict_markers import (
    ConflictMarker,
    describe_markers,
    find_conflict_markers_in_text,
)

logger = logging.getLogger(__name__)

# mdformat extensions: GFM tables, strikethrough, task lists, autolinks.
_BASE_MDFORMAT_EXTENSIONS: Final[frozenset[str]] = frozenset({"gfm"})

# Footnotes: without this extension mdformat escapes ``[^1]: text`` so GitHub
# renders it as literal text. Enabled only when the plugin is installed:
# asking mdformat for an unregistered extension raises, which would switch
# off ALL markdown formatting in a venv that has not re-synced yet.
_FOOTNOTE_EXTENSION: Final[str] = "footnote"
_PARSER_EXTENSION_GROUP: Final[str] = "mdformat.parser_extension"


def _registered_parser_extensions() -> frozenset[str]:
    """Names of the mdformat parser extensions installed in this environment."""
    return frozenset(
        entry.name for entry in importlib.metadata.entry_points(group=_PARSER_EXTENSION_GROUP)
    )


@functools.cache
def _mdformat_extensions() -> frozenset[str]:
    """The mdformat extensions to enable; cached so a missing plugin warns once."""
    if _FOOTNOTE_EXTENSION in _registered_parser_extensions():
        return _BASE_MDFORMAT_EXTENSIONS | {_FOOTNOTE_EXTENSION}
    logger.warning(
        "mdformat-footnote is not installed, so markdown footnotes will be escaped "
        "by the formatter; re-sync the daemon venv to install it"
    )
    return _BASE_MDFORMAT_EXTENSIONS


# Preserve consecutive ordered-list numbering (1. 2. 3.) instead of the
# default which renumbers every item to 1.
_MDFORMAT_OPTIONS: Final[dict[str, Any]] = {"number": True}

# mdformat hardcodes thematic breaks as 70 underscores. Post-process back to
# the more common ``---`` form.
_THEMATIC_BREAK_UNDERSCORES: Final[str] = "_" * 70
_THEMATIC_BREAK_DASHES: Final[str] = "---"

# YAML frontmatter: ``---`` on line 1, YAML body, then a closing ``---`` on
# its own line. mdformat does not understand frontmatter and would mangle it
# into a thematic break + heading, so we strip it before formatting and
# re-attach it byte-for-byte afterwards. Non-greedy body so nested ``---``
# thematic breaks in the document are never swallowed.
_FRONTMATTER_RE: Final[re.Pattern[str]] = re.compile(
    r"\A(---\r?\n.*?\r?\n---\r?\n)(.*)\Z",
    re.DOTALL,
)


#: The lenient frontmatter fallback's line shapes: an UNINDENTED
#: ``key: rest-of-line`` (the rest taken literally, colons and all), and an
#: indented ``- item`` under a key whose own value was empty.
_LENIENT_KEY_RE: Final[re.Pattern[str]] = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*:(.*)$")
_LENIENT_LIST_ITEM_RE: Final[re.Pattern[str]] = re.compile(r"^\s+-\s+(.*)$")
#: The shortest string that can be a quoted value: the two quotes alone.
_QUOTED_MIN_LENGTH: Final[int] = 2


def _restore_thematic_breaks(content: str) -> str:
    """Replace mdformat's 70-underscore thematic break with ``---``."""
    return "\n".join(
        _THEMATIC_BREAK_DASHES if line == _THEMATIC_BREAK_UNDERSCORES else line
        for line in content.split("\n")
    )


def split_frontmatter(content: str) -> tuple[str, str]:
    """Split leading YAML frontmatter from the document body.

    Public because it is the project's single frontmatter splitter: Plan
    00326's remote-docs provenance parser reuses it rather than adding a
    second, subtly different one.

    Returns ``("", content)`` when there is no frontmatter, otherwise
    ``(frontmatter_block, body)`` where ``frontmatter_block`` includes both
    ``---`` delimiters and the trailing newline so it can be concatenated
    with the formatted body directly.
    """
    match = _FRONTMATTER_RE.match(content)
    if match is None:
        return "", content
    return match.group(1), match.group(2)


def parse_frontmatter_yaml(content: str) -> dict[str, Any] | None:
    """Parse ``content``'s leading YAML frontmatter into a dict, or None.

    Public because more than one caller needs a frontmatter MAPPING rather
    than the raw block :func:`split_frontmatter` returns — Plan 00460's
    subagent tool resolver reads a `.claude/agents/*.md` file's `tools`/
    `disallowedTools` fields this way. Reuses :func:`split_frontmatter` (the
    project's one splitter) rather than adding a second one.

    Returns None whenever there is nothing safe to act on: no frontmatter
    block, invalid YAML, or YAML that parses to something other than a
    mapping (a list, a scalar). A caller that cannot tell "absent" from
    "malformed" apart from None would have to guess; every caller here wants
    the same fail-safe answer for both.
    """
    block, _body = split_frontmatter(content)
    if not block:
        return None
    inner = block.split("\n", 1)[1].rsplit("---", 1)[0]
    try:
        loaded = yaml.safe_load(inner)
    except yaml.YAMLError:
        return None
    return loaded if isinstance(loaded, dict) else None


def parse_frontmatter_lenient(content: str) -> dict[str, Any] | None:
    """Parse frontmatter as YAML, else by top-level ``key: rest-of-line`` lines.

    Claude Code loads agent and skill files that strict YAML rejects: a
    description holding ``: `` is enough (``mapping values are not allowed
    here``). Plan 00468 audit P6 found this repository's own
    ``code-reviewer.md`` invisible to the daemon for exactly that reason. So
    valid YAML is parsed exactly as :func:`parse_frontmatter_yaml` does, and
    only a failure falls back to reading each unindented ``key: value`` line
    with the value taken literally to the end of the line.

    The fallback also collects an indented ``- item`` list under an empty
    key, folds any other indented line into the value above it, strips one
    pair of matching quotes, and maps an empty value to None, as YAML does.

    Returns None when there is no frontmatter block, or when the block holds
    no key line at all.
    """
    strict = parse_frontmatter_yaml(content)
    if strict is not None:
        return strict
    block, _body = split_frontmatter(content)
    if not block:
        return None
    inner = block.split("\n", 1)[1].rsplit("---", 1)[0]

    parsed: dict[str, Any] = {}
    current: str | None = None
    for line in inner.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key_match = _LENIENT_KEY_RE.match(line)
        if key_match is not None:
            key = str(key_match.group(1))
            parsed[key] = _unquote(key_match.group(2).strip()) or None
            current = key
            continue
        if current is None or line[:1] not in (" ", "\t"):
            continue
        item_match = _LENIENT_LIST_ITEM_RE.match(line)
        existing = parsed[current]
        if item_match is not None and (existing is None or isinstance(existing, list)):
            parsed[current] = [*(existing or []), _unquote(item_match.group(1).strip())]
        elif isinstance(existing, str):
            parsed[current] = f"{existing} {stripped}"
    return parsed or None


def _unquote(value: str) -> str:
    """``value`` without one pair of matching surrounding quotes."""
    if len(value) >= _QUOTED_MIN_LENGTH and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def format_markdown_text(content: str) -> str:
    """Return ``content`` reformatted via mdformat+gfm, preserving frontmatter.

    The transform is: split off any YAML frontmatter, run mdformat (GFM tables,
    consecutive ordered-list numbering) on the body, restore ``---`` thematic
    breaks, then re-attach the frontmatter.

    May raise: mdformat can raise parser/IO/unicode errors. Callers decide how
    to handle — the handler and injector fail safe (allow/skip), the CLI
    reports the error per file.
    """
    # Imported here, not at module level: this module is imported by the daemon's
    # start path for its frontmatter helpers, and mdformat is only needed to format.
    import mdformat

    frontmatter, body = split_frontmatter(content)
    formatted_body = mdformat.text(
        body,
        extensions=_mdformat_extensions(),
        options=_MDFORMAT_OPTIONS,
    )
    formatted_body = _restore_thematic_breaks(formatted_body)
    # Ensure a blank line separates frontmatter from body — mdformat strips
    # leading whitespace, so without this the closing ``---`` delimiter would
    # butt directly against the first body line.
    if frontmatter and formatted_body and not formatted_body.startswith("\n"):
        formatted_body = "\n" + formatted_body
    return frontmatter + formatted_body


class UnresolvedConflictError(ValueError):
    """A document about to be reformatted still holds merge-conflict markers."""

    def __init__(self, markers: list[ConflictMarker]) -> None:
        self.markers = markers
        super().__init__(
            "holds unresolved merge-conflict markers, so it was NOT reformatted "
            "(formatting would disguise them as a heading and a blockquote that "
            f"no check recognises). Resolve these first:\n{describe_markers(markers)}\n\n"
            "Writing a DOCUMENTED example? A marker inside a fenced code block is "
            "refused too, because a real conflict can land there. Either shorten "
            "the marker run below seven characters, or keep the example in a file "
            "covered by "
            "`handlers.pre_tool_use.conflict_marker_commit_gate.options.exclude_paths` "
            "and accept that this formatter leaves that file as written."
        )


def format_markdown_document(content: str) -> str:
    """:func:`format_markdown_text` for a document that will be written back.

    Every caller that rewrites a FILE goes through here (Plan 00466 N211).
    mdformat escapes a conflict opener into a heading and turns a closer
    into a seven-deep blockquote, so formatting a conflicted file hides its
    markers from every later check. That is how two closers reached a
    committed ledger.

    Another tool's generated block is kept byte for byte (GitHub #920): see
    :func:`_generated_block_spans` for what counts as one.

    Raises:
        UnresolvedConflictError: ``content`` holds a conflict marker, raw or
            already disguised by an earlier format.
    """
    markers = find_conflict_markers_in_text(content)
    if markers:
        raise UnresolvedConflictError(markers)
    lines = content.split("\n")
    spans = _generated_block_spans(lines)
    if not spans:
        return format_markdown_text(content)
    nonce = hashlib.sha256(content.encode("utf-8")).hexdigest()[:_KEPT_NONCE_CHARS]
    kept: dict[str, str] = {}
    masked: list[str] = []
    cursor = 0
    for start, end in spans:
        placeholder = _KEPT_PLACEHOLDER.format(number=len(kept), nonce=nonce)
        masked.extend(lines[cursor:start])
        masked.append(placeholder)
        kept[placeholder] = "\n".join(lines[start : end + 1])
        cursor = end + 1
    masked.extend(lines[cursor:])
    formatted_lines = format_markdown_text("\n".join(masked)).split("\n")
    restored: list[str] = []
    for line in formatted_lines:
        original = kept.pop(line.strip(), None)
        restored.append(line if original is None else original)
    if kept:
        # mdformat leaves an HTML comment line as it is, so this is not
        # expected; were one lost, nothing is written over the block.
        logger.warning(
            "markdown formatter: %d kept generated block(s) did not survive formatting; "
            "the document is left unformatted",
            len(kept),
        )
        return content
    return "\n".join(restored)


# ── Other tools' generated blocks (GitHub #920) ──────────────────────────────
#: A line holding one HTML comment and nothing else, indented at most 3 spaces.
_COMMENT_LINE_RE: Final[re.Pattern[str]] = re.compile(r"^ {0,3}<!--(?P<body>.*?)-->\s*$")
#: ``begin``/``start`` as a word of its own (``BEGIN_TF_DOCS``, ``x:start``).
_OPENER_WORD_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9])(?:begin|start)(?![A-Za-z0-9])", re.IGNORECASE
)
_CLOSER_WORD_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9])end(?![A-Za-z0-9])", re.IGNORECASE
)
_FENCE_RE: Final[re.Pattern[str]] = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_NAMED_CLOSER_PREFIX: Final[str] = "/"
_KEPT_PLACEHOLDER: Final[str] = "<!-- hooks-daemon-kept-generated-block {number} {nonce} -->"
_KEPT_NONCE_CHARS: Final[int] = 16


def _comment_lines_outside_fences(lines: list[str]) -> list[tuple[int, str]]:
    """``(index, comment body)`` of each lone HTML comment line outside a code fence."""
    found: list[tuple[int, str]] = []
    fence: str | None = None
    for index, line in enumerate(lines):
        fence_match = _FENCE_RE.match(line)
        if fence is not None:
            stripped = line.strip()
            if fence_match and set(stripped) == {fence[0]} and len(stripped) >= len(fence):
                fence = None
            continue
        if fence_match:
            fence = fence_match.group(1)
            continue
        comment = _COMMENT_LINE_RE.match(line)
        if comment is not None:
            found.append((index, comment.group("body").strip()))
    return found


def _generated_block_spans(lines: list[str]) -> list[tuple[int, int]]:
    """The ``(first, last)`` line of each other tool's generated block in ``lines``.

    A block runs from a lone HTML comment line to the next one that closes it:
    an opener naming ``begin``/``start`` as a word (``<!-- BEGIN_TF_DOCS -->``,
    ``<!-- kotlin-qa:begin -->``) closes at the next comment naming ``end``;
    any other comment ``<!-- name -->`` closes at a later ``<!-- /name -->``.
    A block nested inside another never closes the outer one: the closer is
    the one whose name matches the opener (``BEGIN_A`` closes at ``END_A``),
    or, with no such name, the one at the same depth. Comment lines inside a
    code fence are examples, not markers. An opener with no closer protects
    nothing.
    """
    comments = _comment_lines_outside_fences(lines)
    spans: list[tuple[int, int]] = []
    position = 0
    while position < len(comments):
        start = comments[position][0]
        closer_at = _closer_of(comments, position)
        if closer_at is None:
            position += 1
            continue
        spans.append((start, comments[closer_at][0]))
        position = closer_at + 1
    return spans


def _closer_of(comments: list[tuple[int, str]], position: int) -> int | None:
    """The index in ``comments`` of the comment that closes the opener at ``position``."""
    body = comments[position][1]
    bodies = [text for _, text in comments[position + 1 :]]
    if _OPENER_WORD_RE.search(body) is None:
        found = _same_depth_closer(
            bodies, lambda text: text == body, lambda text: text == _NAMED_CLOSER_PREFIX + body
        )
    else:
        opener, named = body.casefold(), _OPENER_WORD_RE.sub("end", body).casefold()
        found = _same_depth_closer(
            bodies, lambda text: text.casefold() == opener, lambda text: text.casefold() == named
        )
        if found is None:
            found = _same_depth_closer(
                bodies,
                lambda text: _OPENER_WORD_RE.search(text) is not None,
                lambda text: _CLOSER_WORD_RE.search(text) is not None,
            )
    return None if found is None else position + 1 + found


def _same_depth_closer(
    bodies: list[str], opens: Callable[[str], bool], closes: Callable[[str], bool]
) -> int | None:
    """The index in ``bodies`` of the first closer not taken by a nested opener."""
    depth = 0
    for index, text in enumerate(bodies):
        if closes(text):
            if depth == 0:
                return index
            depth -= 1
        elif opens(text):
            depth += 1
    return None
