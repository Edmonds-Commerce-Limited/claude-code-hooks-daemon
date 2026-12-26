"""Doc corpus: inventory, link graph and quote refs (Plan 00284).

Per-document inventory (outbound plain-markdown links, :mod:`checks.pointer_resolves`
at SWEEP) plus a lightweight quote reference list (source_path, anchor) per
document — the REVERSE half of the ``ssot-quote`` mechanism
(:mod:`checks.quote_drift`, :mod:`checks.quote_source_stale`, DESIGN
§2.4): given a SOURCE file+anchor being edited, :meth:`DocCorpus.quoters_of`
answers "which documents quote this section" without re-scanning the whole
tree. The index deliberately does NOT store quote BODY text — only the
reference — so `quote-drift` verification always re-reads the quoting
file's actual content (EDIT: already in hand; SWEEP: read fresh from disk),
never a possibly-stale cached body.

The index is cached at a caller-supplied JSON path (the CLI/handler
resolves ``untracked/docs-qa/index.json`` via the daemon's untracked-dir
convention), invalidated per file by mtime+size (the ``lint_on_edit`` cache
pattern), and written with an atomic tmp-file + ``Path.replace`` (same
directory, so the replace stays on one filesystem). The index
is always built EXPLICITLY (:func:`build_and_save_corpus`, called from
SessionStart/CLI) — never lazily inside a cheap PreToolUse budget, which
instead calls :func:`load_or_cold_corpus` and gets a ``cold=True`` empty
corpus when no cache exists yet (Cold/stale-index rule, DESIGN §2.1).

The mtime+size invalidation applies on BOTH sides of a cross-document
comparison, not just to the file being looked at. :func:`load_or_cold_corpus`
returns the cache verbatim, so EDIT-stage callers go through
:func:`load_edit_corpus`, which revalidates every counterpart record before
any check consumes it — a cached record describing content that has since
changed makes ``duplicate-block`` cite a line span that no longer holds the
block it names, and hides a genuine duplicate against a file that gained one
(Plan 00354). Building the index remains explicit; revalidating it is a
``stat`` per document and re-parses only what disagrees.
"""

import json
import logging
import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.constants.layout import CORE_VENDORED_BUILD_DIR_NAMES
from claude_code_hooks_daemon.constants.paths import ProjectPath
from claude_code_hooks_daemon.docs_qa.policy import DocumentationPolicy
from claude_code_hooks_daemon.docs_qa.quotes import parse_quote_blocks
from claude_code_hooks_daemon.docs_qa.structured_blocks import (
    BlockLocation,
    extract_structured_block_locations,
)
from claude_code_hooks_daemon.utils.authored_paths import (
    authored_path,
    contained_authored_path,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.evaluation_clock import (
    check_evaluation_deadline,
    evaluation_deadline_passed,
)
from claude_code_hooks_daemon.utils.git_repo import (
    git_visible_ancestor_dirs,
    git_visible_paths,
    path_is_git_ignored,
    project_path_is_protected,
)
from claude_code_hooks_daemon.utils.markdown_links import extract_link_targets
from claude_code_hooks_daemon.utils.path_containment import path_relative_to
from claude_code_hooks_daemon.utils.path_exclusion import is_path_excluded
from claude_code_hooks_daemon.utils.repository_scope import owning_checkout
from claude_code_hooks_daemon.utils.vendor_paths import (
    VendorScope,
    is_vendored_path_in_scopes,
    may_contain_vendor_exception_in_scopes,
)

logger = logging.getLogger(__name__)

_MARKDOWN_SUFFIX: Final[str] = ".md"
_CHANGELOG_FILENAME: Final[str] = "CHANGELOG.md"
_RELEASES_DIR_NAME: Final[str] = "RELEASES"
_CLAUDE_DIR_NAME: Final[str] = ".claude"
_SATELLITE_DIR_NAMES: Final[tuple[str, ...]] = ("rules", "skills", "agents")

_INDEX_TMP_SUFFIX: Final[str] = ".tmp"

# Bumped whenever DocRecord gains/changes fields that a mtime+size-keyed
# reuse would otherwise silently carry forward empty from an older cache
# (Task 3.1h: 3.1e/3.1f added ``quotes``/``block_hashes`` with no version
# gate, so a warm cache from an older daemon reused stale records with both
# fields empty and every check depending on them reported clean). A missing
# or mismatched ``schema_version`` in the on-disk payload is treated the
# same as a corrupt cache: discard it and rebuild the whole index.
# v2 (Task 3.3 T1): added ``block_locations`` (line spans alongside
# ``block_hashes``) -- same reuse-carries-forward-empty hazard 3.1h fixed.
_CACHE_SCHEMA_VERSION: Final[int] = 2

# Task 3.3 T2: transient agent-worktree checkouts contain full copies of the
# tracked doc tree. Indexing them made sweep counts fluctuate with how many
# agents were live and drowned real findings in duplicate scans of the same
# 9 tracked files (54 of 61 module-doc-budget findings in the first dogfood
# audit run -- AUDIT-dogfood-run-1.md T2). Excluded the same way vendored
# content is excluded elsewhere in this codebase: by rel-path prefix.
_WORKTREE_ROOT_PREFIXES: Final[tuple[str, ...]] = (
    ProjectPath.CLAUDE_WORKTREES_DIR,
    ProjectPath.WORKTREES_DIR,
)

# Task 3.6: a CLIENT project's vendored daemon install (``.claude/hooks-daemon/``)
# contains a full copy of the daemon's own tracked docs. Scanning it reports the
# daemon's own module docs as the client's findings -- a client cannot act on
# vendored files. Empty/absent in self-install mode (see the constant's own
# docstring), so the exclusion is inert in this repo.
_HOOKS_DAEMON_INSTALL_PREFIX: Final[str] = ProjectPath.HOOKS_DAEMON_INSTALL_DIR

_CLAUDE_MD_FILENAME: Final[str] = "CLAUDE.md"

# F3 (Plan 00287): common vendored-dependency/build-output directory names.
# A client's configured `trees.human` (default ``docs/``) can be a
# Docusaurus/site root with its OWN `node_modules/`, `build/`, `.next/` --
# scanning those indexes and dead-link-scans every package README on the
# first corpus build. Shared with checks.module_doc_budget, which does its
# OWN rglob walk (Task 3.3 T2 note) rather than using this corpus, so the
# exclusion set has to be shared, not just the outcome.
#
# Plan 00288 Task 3.2: corpus's per-consumer verdict (see
# MEASUREMENT-vendored-dirs.md §3) is ACCEPT every delta from the canonical
# core with ZERO domain extras kept local -- so this name is a straight
# re-export of the core constant, not an independently-maintained set. Kept
# under its original name so existing in-package importers
# (``checks/module_doc_budget.py``) and the pinned membership tests need no
# change. ``core/project_layout.py`` imports ``CORE_VENDORED_BUILD_DIR_NAMES``
# directly from ``constants.layout`` instead (Plan 00295 Task 2.10) -- that
# module must never pull docs_qa (and transitively plan_qa) into core import
# time, so it cannot go through this re-export.
COMMON_VENDORED_BUILD_DIR_NAMES: Final[frozenset[str]] = CORE_VENDORED_BUILD_DIR_NAMES

# Directories heavy enough (or otherwise out of scope) that a walk should
# never descend into them. "untracked" already covers
# ProjectPath.WORKTREES_DIR ("untracked/worktrees"); "worktrees" is the shared
# basename of BOTH worktree roots -- ProjectPath.CLAUDE_WORKTREES_DIR is
# ".claude/worktrees", whose ".claude" segment is not otherwise excluded
# (Task 3.3 T2). A vendored daemon install is NOT here: its basename is not
# distinctive enough for a basename set (it also names this daemon's OWN
# tracked ``skills/hooks-daemon/`` source in self-install mode), so
# :func:`walk_into` excludes it by full path prefix instead (Task 3.6).
#
# These are the daemon's OWN basenames only, WITHOUT the vendored/build set:
# that half is configurable (``layout.vendor_dirs``), so unioning it in at
# module scope would freeze the prune to the BUILT-IN names and make a
# project's declaration inert (Plan 00331). It reaches :func:`walk_into` as a
# parameter instead.
OWN_EXCLUDED_DIR_NAMES: Final[frozenset[str]] = frozenset(
    {"untracked", ".git", Path(ProjectPath.CLAUDE_WORKTREES_DIR).name}
)

# Plan 00466 N9: ``.claude/ccy/CLAUDE.md`` is UNTRACKED and gitignored by
# design -- ``.claude/ccy/.gitignore`` ignores everything except a small
# whitelist, and that file's own comment there explains CLAUDE.md is
# deliberately kept off it (ccy's startup gate refuses to launch when it is
# tracked). Yet :func:`is_module_doc_path` names it, in its own docstring, as
# squarely in ``module-doc-budget``'s scope. The git-visibility filter below
# would otherwise drop it silently, indistinguishable from the vendored
# plugin markdown the filter exists to remove -- so the one deliberate
# inclusion is named here explicitly rather than left an accidental gap.
_GITIGNORED_MARKDOWN_INCLUDES: Final[frozenset[str]] = frozenset({".claude/ccy/CLAUDE.md"})


def is_module_doc_path(rel_path: str, agent_tree: str) -> bool:
    """True for any ``CLAUDE.md`` that is NOT a canonical root (repo or
    agent-tree). Deliberately WIDER than :func:`is_in_scope`'s tracked-corpus
    scope (``module-doc-budget``'s own contract, RULESET section 2 — a
    module doc like ``src/CLAUDE.md`` or ``.claude/ccy/CLAUDE.md`` sits
    outside every tree ``is_in_scope`` recognises, yet is squarely what the
    budget check exists to police)."""
    parts = rel_path.split("/")
    if parts[-1] != _CLAUDE_MD_FILENAME:
        return False
    if len(parts) == 1:
        return False  # repo-root CLAUDE.md
    agent_tree_norm = agent_tree.strip("/")
    if len(parts) == 2 and parts[0] == agent_tree_norm:
        return False  # {trees.agent}/CLAUDE.md
    return True


def _is_worktree_path(rel_parts: tuple[str, ...]) -> bool:
    """True for anything under a transient agent-worktree root (Task 3.3 T2).

    Both worktree roots are two path segments (``.claude/worktrees`` and
    ``untracked/worktrees``), so this compares the first two ``rel_parts``
    against each configured prefix rather than assuming a fixed depth.
    """
    rel_path = "/".join(rel_parts)
    return any(
        rel_path == prefix or rel_path.startswith(prefix + "/")
        for prefix in _WORKTREE_ROOT_PREFIXES
    )


def is_vendored_daemon_install_path(rel_parts: tuple[str, ...]) -> bool:
    """True for anything under the vendored daemon install dir (Task 3.6).

    Exported for reuse by :mod:`checks.module_doc_budget`, which does its
    OWN rglob walk rather than using this corpus (Task 3.3 T2 note) -- so the
    exclusion primitive has to be shared, not just the outcome.
    """
    rel_path = "/".join(rel_parts)
    return rel_path == _HOOKS_DAEMON_INSTALL_PREFIX or rel_path.startswith(
        _HOOKS_DAEMON_INSTALL_PREFIX + "/"
    )


def walk_into(
    rel_parts: tuple[str, ...],
    *,
    vendor_scopes: Sequence[VendorScope],
    also_prune: Callable[[tuple[str, ...]], bool] | None = None,
) -> bool:
    """Whether a tree walk must descend into this directory.

    Shared by every check that walks from the project root ITSELF rather than
    reading this corpus (``module-doc-budget``, ``source-tree-markdown``).
    It lives here, not privately in each check, because a copy per caller
    means every fix has to be written twice and the second one gets missed;
    each caller supplies only what genuinely differs, via ``also_prune``.

    A vendored directory that could CONTAIN a first-party exception must
    still be descended (Plan 00331 Phase 3): pruning it makes the exception
    unreachable, the same way git cannot re-include a file whose parent
    directory is excluded. The exception itself is then applied per-file by
    the caller -- descending is not including. That conservative fallback is
    scoped to VENDORED directories only: a ``vendor_exceptions`` entry names a
    repo-relative path, which can never resolve inside ``.git``, ``untracked``
    or a worktree root, so a leading-wildcard exception (no literal prefix,
    "could match anywhere") must not un-prune :data:`OWN_EXCLUDED_DIR_NAMES`
    (Plan 00335 finding I3).

    Takes the directory's PATH rather than its name (Plan 00332): with
    per-project vendor truth the same basename can be vendored in one project
    and ordinary in another, so the test is no longer set membership.

    ``also_prune`` ADDS a caller-specific exclusion (``module-doc-budget``
    passes its configured ``scope_exclude_globs``); it is consulted last and
    is never asked to overrule an exclusion decided above it.
    """
    if rel_parts[-1] in OWN_EXCLUDED_DIR_NAMES:
        return False
    rel_dir = "/".join(rel_parts)
    if is_vendored_path_in_scopes(
        rel_dir, vendor_scopes
    ) and not may_contain_vendor_exception_in_scopes(rel_dir, vendor_scopes):
        return False
    if is_vendored_daemon_install_path(rel_parts):
        return False
    return also_prune is None or not also_prune(rel_parts)


def matches_scope_exclude(rel_path: str, patterns: tuple[str, ...]) -> bool:
    """Whether ``rel_path`` matches a configured ``scope_exclude_globs``
    entry (Plan 00289) -- FROZEN historical records (a versioned upgrade
    guide, a self-labelled archived draft) or deliberate non-corpus payload
    (Plan 00288: the daemon's shipped skill/guide/template markdown under
    ``src/``) that must be invisible to every docs-qa path judgement, not
    merely capped at ADVISE the way ``grandfather_allowlist`` caps a
    still-indexed file. Public because ``source_tree_markdown`` applies the
    same exclusion to paths OUTSIDE the corpus's own scope.

    Checked against both the full ``rel_path`` (for a directory-scoped
    pattern like ``CLAUDE/UPGRADES/v[0-9]*/**``) AND the bare basename (for
    a filename-SHAPE pattern like ``PLAN-v[0-9]*.md``, which targets the
    file's own naming convention regardless of which directory it lives
    in -- a plain fnmatch of a slash-less pattern against the full path
    would never match a nested file at all, since fnmatch requires the
    whole string to match and a slash-less pattern has no wildcard to
    absorb the leading directory segments).
    """
    basename = rel_path.rsplit("/", 1)[-1]
    return any(fnmatch(rel_path, pattern) or fnmatch(basename, pattern) for pattern in patterns)


def dir_matches_scope_exclude(rel_parts: tuple[str, ...], patterns: tuple[str, ...]) -> bool:
    """Whether a DIRECTORY is inside a configured ``scope_exclude_globs`` entry.

    :func:`matches_scope_exclude` judges a FILE path. A pattern written to
    cover a subtree (``infra/roles/**``) does not match the directory
    ``infra/roles`` itself, so pruning a tree walk on the raw pattern alone
    would still descend it. Testing the directory against the pattern with a
    trailing ``/**`` stripped closes that, and keeps a walk's prune exactly
    equivalent to the file-level post-filter, never broader than it. Public,
    and the shared ``also_prune`` predicate for :func:`iter_markdown_paths`,
    so ``module-doc-budget`` and ``source-tree-markdown`` prune the same
    configured subtrees from the one walk they now share (Plan 00295).
    """
    rel_dir = "/".join(rel_parts)
    for pattern in patterns:
        subtree_root = pattern[:-3] if pattern.endswith("/**") else pattern
        if fnmatch(rel_dir, subtree_root) or fnmatch(rel_dir, pattern):
            return True
    return False


def iter_markdown_paths(
    project_root: Path,
    *,
    vendor_scopes: Sequence[VendorScope],
    also_prune: Callable[[tuple[str, ...]], bool] | None = None,
) -> list[str]:
    """Every ``.md`` path under ``project_root``, minus the walk exclusions.

    The single shared walk for every SWEEP-stage check that needs every
    on-disk markdown path (``module-doc-budget``, ``source-tree-markdown``) --
    reached via ``CheckContext.markdown_paths`` (built once by
    :func:`docs_qa.context.sweep_context`) so a sweep performs this walk
    exactly once rather than once per consumer (Plan 00295). Both checks
    previously carried a near-identical private ``os.walk`` loop each.

    Pruned ``os.walk`` (F3, Plan 00287), not ``Path.rglob``, which cannot
    skip a matched directory: it would physically descend a huge
    vendored/excluded tree even though the results are discarded a moment
    later. ``also_prune`` reaches :func:`walk_into` unchanged, so a caller's
    ``scope_exclude_globs`` (via :func:`dir_matches_scope_exclude`) prunes
    the shared walk exactly as it pruned each check's own walk before --
    safe for every consumer because every consumer already re-applies
    :func:`matches_scope_exclude` as a per-file post-filter too; this only
    changes whether an excluded subtree is physically entered, never which
    paths end up in the result.

    A path git does not consider part of the project -- untracked and
    matched by a ``.gitignore`` rule -- is excluded too (Plan 00466 N9): a
    Claude Code plugin install lands its vendored spec markdown under
    ``.claude/ccy/plugins/``, which is gitignored precisely so it is NOT
    project documentation, and this walk previously had no way to tell the
    two apart. See :func:`utils.git_repo.git_visible_paths` for the single
    git call this costs and its not-a-repository fallback, and
    :data:`_GITIGNORED_MARKDOWN_INCLUDES` for the one deliberate exception.
    """
    git_visible = git_visible_paths(project_root)
    descend_roots = (
        None
        if git_visible is None
        else git_visible_ancestor_dirs(git_visible | _GITIGNORED_MARKDOWN_INCLUDES)
    )
    matches: list[str] = []
    for dirpath, dirnames, filenames in os.walk(project_root):
        rel_dir_parts = path_relative_to(Path(dirpath), project_root).parts
        dirnames[:] = [
            name
            for name in dirnames
            if walk_into((*rel_dir_parts, name), vendor_scopes=vendor_scopes, also_prune=also_prune)
            and (descend_roots is None or "/".join((*rel_dir_parts, name)) in descend_roots)
        ]
        for filename in filenames:
            if not filename.endswith(_MARKDOWN_SUFFIX):
                continue
            rel_path = "/".join((*rel_dir_parts, filename))
            # Descending is not including: a file reached only because its
            # parent had to be walked for a vendor exception is still
            # vendored unless it IS the exception.
            if rel_dir_parts and is_vendored_path_in_scopes(rel_path, vendor_scopes):
                continue
            if (
                git_visible is not None
                and rel_path not in git_visible
                and rel_path not in _GITIGNORED_MARKDOWN_INCLUDES
            ):
                continue
            if project_path_is_protected(rel_path):
                continue
            matches.append(rel_path)
    return sorted(matches)


def _is_excluded(rel_parts: tuple[str, ...], policy: DocumentationPolicy) -> bool:
    """Corpus SCOPE exclusions (DESIGN §2.1): changelog, releases, plan
    archives, (Task 3.3 T2) transient agent-worktree checkouts, (Task 3.6) a
    vendored daemon install, (F3, Plan 00287) vendored-dependency or
    build-output directories inside the configured trees, and (Plan 00289)
    a project-configured ``scope_exclude_globs`` entry.

    The vendored/build test reads ``policy.vendor_scopes``, not the canonical
    constant directly (Plan 00331): the constant is only the BUILT-IN half,
    so testing it made a declared ``layout.vendor_dirs`` inert here — the
    config existed and could not reach the check. Scopes rather than one flat
    set (Plan 00332) so a monorepo sub-project's declaration governs its own
    tree and no one else's.

    The plan-archive test reads ``policy.plan_tree`` for the same reason
    (Plan 00419 N2): the archive directory names and the plan directory itself
    are ``plan_workflow`` config, and hardcoding ``CLAUDE/Plan/Completed`` here
    meant a project that configured either one had its LIVE plans excluded and
    its real archive indexed."""
    if len(rel_parts) == 1 and rel_parts[0] == _CHANGELOG_FILENAME:
        return True
    if rel_parts and rel_parts[0] == _RELEASES_DIR_NAME:
        return True
    if _is_worktree_path(rel_parts):
        return True
    if is_vendored_daemon_install_path(rel_parts):
        return True
    # The BASENAME is excluded from the vendored test -- `vendor_dirs` names
    # DIRECTORIES, so a file merely called `vendor` is not vendored.
    if rel_parts[:-1] and is_vendored_path_in_scopes(
        "/".join(rel_parts[:-1]), policy.vendor_scopes
    ):
        return True
    if policy.plan_tree.is_archived("/".join(rel_parts)):
        return True
    if matches_scope_exclude("/".join(rel_parts), policy.qa.scope_exclude_globs):
        return True
    return is_project_excluded("/".join(rel_parts), policy)


def is_project_excluded(rel_path: str, policy: DocumentationPolicy) -> bool:
    """Whether the project-wide ``daemon.exclude_paths`` covers ``rel_path``.

    Plan 00362 Task 2.9. The one place docs QA consults the project-wide
    exclusion, through the SAME matcher the content blockers use
    (:func:`utils.path_exclusion.is_path_excluded`), so a project learns one
    glob dialect. ``rel_path`` is project-relative and forward-slashed; the
    matcher also tries it as a raw path, so an unanchored pattern matches at
    any depth and a leading-``/`` pattern anchors to the project root.
    Public because the STAGED view and the sweep's markdown walk judge
    paths that never pass through :func:`is_in_scope`.
    """
    return is_path_excluded(rel_path, policy.exclude_paths, project_root="")


def is_in_scope(path: Path, project_root: Path, policy: DocumentationPolicy) -> bool:
    """Whether ``path`` is a documentation file the corpus tracks.

    In scope: a ``.md`` file directly at the project root, anywhere under
    either configured tree (``trees.agent``/``trees.human``), or under
    ``.claude/rules``, ``.claude/skills``, ``.claude/agents`` — minus the
    corpus SCOPE exclusions (changelog, releases, plan archive dirs).
    """
    if path.suffix.lower() != _MARKDOWN_SUFFIX:
        return False
    try:
        rel_parts = path_relative_to(path.resolve(), project_root.resolve()).parts
    except ValueError:
        return False
    if not rel_parts:
        return False
    if _is_excluded(rel_parts, policy):
        return False
    if len(rel_parts) == 1:
        return True  # root-level .md
    top = rel_parts[0]
    if top in (policy.trees.agent, policy.trees.human):
        return True
    if top == _CLAUDE_DIR_NAME and len(rel_parts) >= 2 and rel_parts[1] in _SATELLITE_DIR_NAMES:
        return True
    return False


def is_lintable_path(
    rel_path: str, path: Path, project_root: Path, policy: DocumentationPolicy
) -> bool:
    """Whether ``path`` is a file the docs QA EDIT stage will lint.

    Single source of truth for the scope union both surfaces that run the
    EDIT stage need to agree on: :class:`handlers.pre_tool_use.docs_qa_edit.
    DocsQaEditHandler` (Plan 00284 Task 3.4) and the ``docs-qa --lint`` CLI.
    Before this helper existed the two independently re-derived the same
    three-way union and drifted -- the CLI's copy omitted the
    :func:`is_module_doc_path` arm, so a registered module doc the EDIT
    handler happily linted was refused by the CLI as "not a documentation
    file" (``.claude/ccy/CLAUDE.md`` was the file that exposed the gap).

    In scope: the doc corpus's own scope (:func:`is_in_scope`), OR a path
    declared in the generated-docs manifest (which may legitimately name a
    path outside the corpus scope -- ``.claude/HOOKS-DAEMON.md`` is exactly
    this case), OR any module-scoped ``CLAUDE.md`` (:func:`is_module_doc_path`,
    deliberately wider than the corpus scope). The project-wide
    ``daemon.exclude_paths`` is judged FIRST, because the two wider arms
    bypass :func:`is_in_scope` and would otherwise re-admit an excluded path.

    Whatever those arms admit is then held to the boundary the SWEEP applies
    (Issue #80). A file in a nested clone, a submodule or another repository's
    linked worktree is not this project's document, so it is not judged against
    this project's budgets; this repository's OWN worktrees stay in scope. A
    gitignored file is out, as in :func:`iter_corpus_paths`, except the one
    deliberate inclusion :data:`_GITIGNORED_MARKDOWN_INCLUDES`. The ignore test
    is one ``git check-ignore`` for the one path (never a whole-tree listing,
    which would run on every Write), and fails open: if git cannot answer, the
    file stays in scope.
    """
    # Deferred: docs_qa.checks/__init__ imports checks.duplicate_block, which
    # imports DocCorpus from this module -- a module-level import here would
    # be circular.
    from claude_code_hooks_daemon.docs_qa.checks.generated_doc_hand_edit import (
        matched_manifest_entry,
    )

    if is_project_excluded(rel_path.replace("\\", "/"), policy):
        return False
    admitted = (
        is_in_scope(path, project_root, policy)
        or matched_manifest_entry(rel_path, policy.qa.generated_docs) is not None
        or is_module_doc_path(rel_path, policy.trees.agent)
    )
    if not admitted:
        return False
    checkout = owning_checkout(str(path), project_root)
    if checkout is None:
        return False
    if rel_path in _GITIGNORED_MARKDOWN_INCLUDES:
        return True
    return not path_is_git_ignored(checkout, path)


def iter_corpus_paths(project_root: Path, policy: DocumentationPolicy) -> list[Path]:
    """Every in-scope documentation file under ``project_root``, sorted.

    Filtered to what git considers part of the project the same way
    :func:`iter_markdown_paths` is (Plan 00466 N9): tracked files, plus
    untracked files no ``.gitignore`` rule excludes. ``candidates`` is
    collected first, as before -- these are targeted ``rglob`` calls under a
    handful of configured trees, not a project-wide walk, so there is no
    directory-level pruning to add here; the git-visibility test is applied
    once per candidate instead, from the SAME single ``git ls-files`` call
    :func:`utils.git_repo.git_visible_paths` makes.

    Also filtered through :func:`utils.git_repo.project_path_is_protected`
    (Plan 00412) -- unconditionally, not just when ``git_visible`` is
    available, so a protected file is excluded even when ``project_root`` is
    not a git repository.
    """
    candidates: set[Path] = set()
    for entry in project_root.glob("*.md"):
        if entry.is_file():
            candidates.add(entry)
    for tree_name in (policy.trees.agent, policy.trees.human):
        # CONFIG-derived, so contained rather than merely normalised: a tree
        # name is read from `.claude/hooks-daemon.yaml`, and nothing guards
        # writes to that file. Checked once per tree, not per document, so the
        # resolve() costs nothing measurable on a corpus of ~1,000 files.
        tree_dir = contained_authored_path(project_root, tree_name)
        if tree_dir is not None and tree_dir.is_dir():
            candidates.update(p for p in tree_dir.rglob("*.md") if p.is_file())
    for satellite in _SATELLITE_DIR_NAMES:
        satellite_dir = authored_path(project_root, f"{_CLAUDE_DIR_NAME}/{satellite}")
        if satellite_dir.is_dir():
            candidates.update(p for p in satellite_dir.rglob("*.md") if p.is_file())
    git_visible = git_visible_paths(project_root)
    kept: list[Path] = []
    for p in candidates:
        if not is_in_scope(p, project_root, policy):
            continue
        rel = str(path_relative_to(p, project_root))
        if git_visible is not None and rel not in git_visible:
            continue
        if project_path_is_protected(rel):
            continue
        kept.append(p)
    return sorted(kept)


@dataclass(frozen=True)
class QuoteRef:
    """A lightweight reference to one ``ssot-quote`` block's declared source.

    Deliberately carries no body text — see the module docstring for why.
    """

    source_path: str
    anchor: str


@dataclass(frozen=True)
class DocRecord:
    """One indexed document: identity, outbound links, and quote references."""

    rel_path: str
    mtime_ns: int
    size: int
    links: tuple[str, ...]
    quotes: tuple[QuoteRef, ...] = ()
    # Normalised sha256 hashes of this doc's structured blocks (R4 classes:
    # fences, tables, list-runs of 3+ items) at or above the length floor --
    # see docs_qa.structured_blocks. Consumed by checks.duplicate_block.
    block_hashes: tuple[str, ...] = ()
    # Same blocks as ``block_hashes``, same order, each carrying its
    # 1-indexed inclusive line span (Task 3.3 T1) -- lets
    # checks.duplicate_block cite ``path:start-end`` for both sides of a
    # duplicate instead of just a bare filename.
    block_locations: tuple[BlockLocation, ...] = ()


@dataclass(frozen=True)
class DocCorpus:
    """The doc inventory + link graph + quote reference index.

    ``cold`` is True when this corpus was NOT loaded from a valid on-disk
    cache (no cache file yet, or it failed to parse) — see the module
    docstring's cold/stale-index rule. A freshly BUILT corpus
    (:func:`build_and_save_corpus`) is never cold: it just did the real
    work and wrote a fresh cache.
    """

    project_root: Path
    documents: dict[str, DocRecord] = field(default_factory=dict)
    cold: bool = False

    def document_paths(self) -> tuple[str, ...]:
        """Every indexed relative path, sorted."""
        return tuple(sorted(self.documents))

    def quoters_of(self, source_path: str, anchor: str) -> tuple[str, ...]:
        """Every indexed document's rel_path that quotes ``source_path#anchor``.

        The REVERSE half of the quote index — used by ``quote-source-stale``
        to name which quoting files need re-checking when a source section
        changes. Linear scan: the corpus is a few hundred documents at most,
        and this is called at most once per edited source file, not per
        keystroke.
        """
        return tuple(
            sorted(
                rel_path
                for rel_path, record in self.documents.items()
                if any(
                    ref.source_path == source_path and ref.anchor == anchor for ref in record.quotes
                )
            )
        )


def load_cached_corpus(project_root: Path, index_path: Path) -> DocCorpus | None:
    """Load a persisted corpus index, or ``None`` if absent/corrupt.

    A corrupt or unreadable cache is treated as absent rather than raised —
    the caller (typically :func:`build_and_save_corpus`) falls back to a
    full rebuild, and :func:`load_or_cold_corpus` reports it as cold.
    """
    if not index_path.is_file():
        return None
    try:
        payload = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if payload.get("schema_version") != _CACHE_SCHEMA_VERSION:
        return None
    raw_documents = payload.get("documents", {})
    if not isinstance(raw_documents, dict):
        return None
    documents: dict[str, DocRecord] = {}
    try:
        for rel_path, entry in raw_documents.items():
            documents[rel_path] = DocRecord(
                rel_path=rel_path,
                mtime_ns=int(entry["mtime_ns"]),
                size=int(entry["size"]),
                links=tuple(entry["links"]),
                # A schema-current payload always carries this key once a
                # file has been indexed, but the ``.get`` default keeps a
                # per-record parse permissive rather than schema-rejecting
                # the whole cache over one field -- cross-schema gaps are
                # already ruled out above by the version check.
                quotes=tuple(
                    QuoteRef(source_path=ref["source_path"], anchor=ref["anchor"])
                    for ref in entry.get("quotes", [])
                ),
                block_hashes=tuple(entry.get("block_hashes", [])),
                block_locations=tuple(
                    BlockLocation(
                        block_hash=loc["block_hash"],
                        start_line=int(loc["start_line"]),
                        end_line=int(loc["end_line"]),
                    )
                    for loc in entry.get("block_locations", [])
                ),
            )
    except (KeyError, TypeError, ValueError):
        return None
    return DocCorpus(project_root=project_root, documents=documents, cold=False)


def load_or_cold_corpus(project_root: Path, index_path: Path) -> DocCorpus:
    """Load the cached corpus, or an empty ``cold=True`` corpus if unavailable.

    For cheap consumers (a future EDIT-stage handler) that must never
    trigger a filesystem scan inside a PreToolUse budget.
    """
    cached = load_cached_corpus(project_root, index_path)
    if cached is None:
        return DocCorpus(project_root=project_root, documents={}, cold=True)
    return cached


def _save_corpus(corpus: DocCorpus, index_path: Path) -> None:
    """Atomic-replace write: tmp file in the same directory, then ``os.replace``."""
    index_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": _CACHE_SCHEMA_VERSION,
        "documents": {
            rel: {
                "mtime_ns": record.mtime_ns,
                "size": record.size,
                "links": list(record.links),
                "quotes": [
                    {"source_path": ref.source_path, "anchor": ref.anchor} for ref in record.quotes
                ],
                "block_hashes": list(record.block_hashes),
                "block_locations": [
                    {
                        "block_hash": loc.block_hash,
                        "start_line": loc.start_line,
                        "end_line": loc.end_line,
                    }
                    for loc in record.block_locations
                ],
            }
            for rel, record in corpus.documents.items()
        },
    }
    tmp_path = index_path.with_suffix(index_path.suffix + _INDEX_TMP_SUFFIX)
    tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp_path.replace(index_path)


def _derive_record(rel_path: str, mtime_ns: int, size: int, text: str) -> DocRecord:
    """Derive every cached field of one document from its text.

    One definition shared by the three producers (:func:`build_and_save_corpus`,
    :func:`revalidate_corpus`, :func:`refresh_own_record`) so a record built
    on the EDIT path and one built by the sweep can never disagree about what
    a given document contains. A copy per producer means a new field is added
    in three places and missed in one -- exactly the reuse-carries-forward
    hazard ``_CACHE_SCHEMA_VERSION`` exists to catch after the fact.
    """
    block_locations = extract_structured_block_locations(text)
    return DocRecord(
        rel_path=rel_path,
        mtime_ns=mtime_ns,
        size=size,
        links=tuple(extract_link_targets(text)),
        quotes=tuple(
            QuoteRef(source_path=block.source_path, anchor=block.anchor)
            for block in parse_quote_blocks(text)
        ),
        block_hashes=tuple(loc.block_hash for loc in block_locations),
        block_locations=block_locations,
    )


def refresh_own_record(
    corpus: DocCorpus, project_root: Path, file_path: Path, content: str
) -> DocCorpus:
    """Return ``corpus`` with ``file_path``'s record replaced by one built
    fresh from ``content`` -- the content actually being linted, never
    whatever a possibly-stale on-disk cache last recorded for it.

    Without it, ``checks.duplicate_block``'s cross-document index requires
    TWO *distinct corpus entries* sharing a hash before it reports anything
    (``len(paths) >= 2`` in ``_hash_index``) -- so a block the edit just
    introduced, matching an EXISTING partner, stays invisible until a full
    sweep rebuilds the corpus, because the file's own stale record never
    carried the new hash (Plan 00284 Task 3.5).

    Handles the file being linted ONLY. ``content`` is the WOULD-BE content
    of a pending edit, which by definition is not on disk yet, so this
    cannot be derived by re-reading the file -- which is exactly why it is
    separate from :func:`revalidate_corpus` and must run AFTER it. EDIT-stage
    callers should use :func:`load_edit_corpus` rather than sequencing the
    two by hand.
    """
    rel_path = str(path_relative_to(file_path, project_root))
    documents = dict(corpus.documents)
    documents[rel_path] = _derive_record(rel_path, 0, len(content.encode("utf-8")), content)
    return DocCorpus(project_root=corpus.project_root, documents=documents, cold=corpus.cold)


def revalidate_corpus(corpus: DocCorpus, project_root: Path) -> DocCorpus:
    """Return ``corpus`` with every record re-checked against the filesystem.

    :func:`load_or_cold_corpus` returns the cache verbatim, so on the EDIT
    path a COUNTERPART record can describe content the last sweep saw and
    nothing since. That is wrong in both directions (Plan 00354):
    ``checks.duplicate_block`` cites a ``path:start-end`` span that no longer
    holds the block it names, and misses a genuine duplicate against a file
    that GAINED the block after the sweep; ``checks.quote_source_stale``
    reads its quoter list from the same records and inherits both.

    Same test :func:`build_and_save_corpus` already applies before reusing an
    entry -- ``mtime_ns`` plus ``size`` -- so the EDIT and SWEEP paths now
    agree about when a cached record may be trusted. A record whose file is
    gone is DROPPED rather than carried, since a citation to a deleted file
    is never actionable.

    Cost is one ``stat`` per indexed document, and a re-parse only of the
    records that actually disagree (usually none). Re-parsing everything
    unconditionally was measured at roughly 2000x the cost of the ``stat``
    pass and was rejected -- this runs inside a PreToolUse budget on every
    documentation edit. See the plan's MEASUREMENT-staleness.md.

    A file present on disk but ABSENT from the index cannot be revalidated:
    discovering it needs the directory walk this deliberately avoids, so a
    duplicate against a never-yet-swept file stays invisible until the next
    sweep (the existing cold-index contract).
    """
    if corpus.cold:
        return corpus  # nothing was loaded, so there is nothing to revalidate

    documents: dict[str, DocRecord] = {}
    for rel_path, record in corpus.documents.items():
        # A corpus key is daemon-enumerated, but it reaches here through a
        # CACHE FILE, so it is only as trustworthy as that file. Normalising
        # is what a revalidation inside a PreToolUse budget can afford --
        # resolving ~1,000 documents on every documentation edit is the cost
        # this function's own docstring exists to avoid.
        abs_path = authored_path(project_root, rel_path)
        try:
            stat = abs_path.stat()
        except OSError as exc:
            # Deleted or unreachable since the sweep. Dropping it is the
            # answer, not a failure to raise: the corpus is a cache of what
            # is on disk, and this file is not. At INFO rather than DEBUG,
            # which is off at the default level: an unexpected EACCES would
            # otherwise silently stop a document being checked with no trace
            # anywhere. Affordable because a steady-state revalidation never
            # reaches this branch at all.
            log_and_continue(
                logger,
                exc,
                reason="a file deleted or unreachable since the sweep is dropped from the corpus, which only caches what is on disk; logged at INFO so a persistent EACCES leaves a trace",
                level=logging.INFO,
            )
            continue
        if record.mtime_ns == stat.st_mtime_ns and record.size == stat.st_size:
            documents[rel_path] = record
            continue
        try:
            text = abs_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            # Mirrors build_and_save_corpus: keep the identity, drop the
            # derived fields, so both paths record an undecodable file the
            # same way rather than disagreeing at the next sweep.
            documents[rel_path] = DocRecord(
                rel_path=rel_path, mtime_ns=stat.st_mtime_ns, size=stat.st_size, links=()
            )
            continue
        documents[rel_path] = _derive_record(rel_path, stat.st_mtime_ns, stat.st_size, text)
    return DocCorpus(project_root=corpus.project_root, documents=documents, cold=corpus.cold)


def load_edit_corpus(
    project_root: Path, index_path: Path, file_path: Path, content: str
) -> DocCorpus:
    """The EDIT-stage corpus entry point: load, revalidate, refresh own record.

    Both EDIT-stage callers (``docs-qa --lint`` and
    :class:`handlers.pre_tool_use.docs_qa_edit.DocsQaEditHandler`) go through
    this rather than sequencing the three steps themselves, because the ORDER
    is load-bearing and silently wrong the other way round: revalidating
    AFTER :func:`refresh_own_record` would re-read the edited file from disk
    and discard the would-be content the EDIT stage exists to judge.
    """
    corpus = load_or_cold_corpus(project_root, index_path)
    corpus = revalidate_corpus(corpus, project_root)
    return refresh_own_record(corpus, project_root, file_path, content)


def build_and_save_corpus(
    project_root: Path,
    policy: DocumentationPolicy,
    index_path: Path,
) -> DocCorpus:
    """Rebuild the corpus from disk and persist it — the explicit-build entry point.

    Reuses a previous cache entry when a file's mtime+size are unchanged
    (skips re-parsing its links); re-parses anything new or modified;
    drops anything no longer on disk or no longer in scope. Called from
    SessionStart/CLI and after a merge, never from a cheap per-edit path.

    Raises:
        EvaluationDeadlineError: The bound evaluation deadline passed; what was read is saved.
    """
    previous = load_cached_corpus(project_root, index_path)
    previous_documents = previous.documents if previous is not None else {}

    documents: dict[str, DocRecord] = {}
    for abs_path in iter_corpus_paths(project_root, policy):
        if evaluation_deadline_passed():
            # What was read is kept beside the old entries, so the next build gets further.
            kept = {**previous_documents, **documents}
            _save_corpus(
                DocCorpus(project_root=project_root, documents=kept, cold=False), index_path
            )
        check_evaluation_deadline()
        rel_path = str(path_relative_to(abs_path, project_root))
        try:
            stat = abs_path.stat()
        except OSError as exc:
            # Removed or unreachable since enumeration: a concurrent git merge
            # or checkout moving the file. Dropped, as revalidate_corpus does;
            # INFO so a persistent EACCES still leaves a trace.
            log_and_continue(
                logger,
                exc,
                reason="a file removed or unreachable after enumeration is left out of the corpus, which only caches what is on disk",
                level=logging.INFO,
            )
            continue
        cached = previous_documents.get(rel_path)
        if (
            cached is not None
            and cached.mtime_ns == stat.st_mtime_ns
            and cached.size == stat.st_size
        ):
            documents[rel_path] = cached
            continue
        try:
            text = abs_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            # Mirrors revalidate_corpus: keep the identity, drop the derived
            # fields; a file gone since its stat is dropped at the next build.
            documents[rel_path] = DocRecord(
                rel_path=rel_path, mtime_ns=stat.st_mtime_ns, size=stat.st_size, links=()
            )
            continue
        documents[rel_path] = _derive_record(rel_path, stat.st_mtime_ns, stat.st_size, text)

    corpus = DocCorpus(project_root=project_root, documents=documents, cold=False)
    _save_corpus(corpus, index_path)
    return corpus
