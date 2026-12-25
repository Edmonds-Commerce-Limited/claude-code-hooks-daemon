"""Lint Strategy Protocol - interface for language-specific lint enforcement."""

from typing import Any, NamedTuple, Protocol, runtime_checkable


@runtime_checkable
class LintStrategy(Protocol):
    """Strategy interface for language-specific lint enforcement.

    Each implementation encapsulates ALL language-specific logic for:
    - Default lint command (built-in linter, e.g., bash -n, python -m py_compile)
    - Extended lint command (optional extra tool, e.g., shellcheck, ruff)
    - File extensions handled
    - Paths to skip (vendor, build, etc.)

    Commands use {file} placeholder, replaced at runtime with actual file path.

    To add a new language: implement this Protocol and register in LintStrategyRegistry.
    """

    @property
    def language_name(self) -> str:
        """Human-readable language name for error messages."""
        ...

    @property
    def extensions(self) -> tuple[str, ...]:
        """File extensions handled by this strategy (e.g., ('.py',))."""
        ...

    @property
    def default_lint_command(self) -> str:
        """Default lint command template with {file} placeholder.

        This should be a built-in linter that is commonly available
        (e.g., 'bash -n {file}', 'python -m py_compile {file}').
        """
        ...

    @property
    def extended_lint_command(self) -> str | None:
        """Optional extended lint command template with {file} placeholder.

        This is an extra tool that may or may not be installed
        (e.g., 'shellcheck {file}', 'ruff check {file}').
        Returns None if no extended linter is available.
        """
        ...

    @property
    def skip_paths(self) -> tuple[str, ...]:
        """Paths to skip (vendor, dist, node_modules, etc.)."""
        ...

    def get_acceptance_tests(self) -> list[Any]:
        """Return acceptance tests for this language strategy."""
        ...


@runtime_checkable
class NarrowsByPath(Protocol):
    """Optional capability: a strategy that does not want every file it matches.

    The registry maps a file to a strategy by extension suffix alone, which is
    the right answer for a language that OWNS its extension — a ``.py`` file is
    Python. It is the wrong answer for YAML, where the same extension covers
    CI workflows, this daemon's own config, inventories and Compose files as
    well as Ansible playbooks. Claiming all of them would report failures the
    author cannot act on, which is how a handler earns itself a
    ``enabled: false``.

    Deliberately SEPARATE from :class:`LintStrategy` rather than added to it
    (Interface Segregation, and Plan 00268 DESIGN §2): eight strategies have no
    use for this, and because ``LintStrategy`` is ``runtime_checkable`` — where
    ``isinstance`` tests member PRESENCE — folding it in would break every
    existing ``isinstance(strategy, LintStrategy)`` assertion until all eight
    carried a ``return True`` stub. Mirrors ``HasClaudeMd`` in
    ``core/claude_md_injector.py``, which expresses the same "some objects can
    also do X" shape.
    """

    def handles_file(self, file_path: str) -> bool:
        """Whether this strategy really wants a file its extension matched.

        Args:
            file_path: The file the registry is about to hand over. It may not
                exist — the registry runs before the handler's existence check,
                and a Bash-predicted target may never have been written — so an
                implementation must decide from the path alone in that case.

        Returns:
            True to accept the file, False to leave it unlinted.
        """
        ...


@runtime_checkable
class ProvidesCommandValues(Protocol):
    """Optional capability: a strategy whose command depends on the file linted.

    A command template normally carries only ``{file}``. Rust also needs the
    edition declared by the crate that OWNS the file, which differs per file
    and cannot be a constant on the strategy. A strategy implementing this
    returns a value per placeholder name (``{"edition": "2024"}`` fills
    ``{edition}``).

    The handler substitutes a placeholder only where it is a WHOLE whitespace-
    separated element of the template, as one argv element, exactly as it does
    ``{file}`` -- so a value can never add or split an argument. The strategy
    owns validating what it returns. A template that does not mention a
    placeholder (a user ``command_overrides`` entry) is unaffected.

    Separate from :class:`LintStrategy` for the same Interface Segregation
    reason as :class:`NarrowsByPath`.
    """

    def command_values(self, file_path: str) -> dict[str, str]:
        """Placeholder values for linting ``file_path``, keyed by placeholder name."""
        ...


@runtime_checkable
class ClassifiesToolUnavailable(Protocol):
    """Optional capability: a strategy that can recognise its own tool as absent.

    ``_run_lint_command`` treats a linter as "not installed" only when
    ``resolve_lint_executable`` (its ``lint_search_dirs``) fails to find it, or the resolved
    executable itself raises ``FileNotFoundError``. Neither test catches a
    LAUNCHER that resolves and runs successfully but reports, in its own
    non-zero output, that the real tool behind it is missing — e.g. rustup's
    ``clippy-driver`` shim, which stays on ``PATH`` even when the ``clippy``
    component was never installed and exits non-zero with "is not installed
    for the toolchain" instead of failing to launch at all. Without this hook
    that output reads exactly like a genuine lint failure and denies every
    valid file the language strategy is asked to check.

    Deliberately SEPARATE from :class:`LintStrategy` for the same Interface
    Segregation reason as :class:`NarrowsByPath`: most strategies have no
    launcher-vs-tool distinction to make, and ``LintStrategy`` being
    ``runtime_checkable`` means folding this in would force every existing
    strategy to grow a stub.
    """

    def is_tool_unavailable_output(self, output: str) -> bool:
        """Whether a non-zero lint run's combined stdout+stderr means "not installed".

        Args:
            output: The lint command's stdout and stderr, concatenated as
                ``_run_lint_command`` builds its failure report.

        Returns:
            True to degrade this run to an advisory ALLOW instead of a DENY,
            False to treat the non-zero exit as a genuine lint failure.
        """
        ...


@runtime_checkable
class NamesUnavailableCause(Protocol):
    """Optional capability: names WHY the tool could not judge a file.

    For a strategy whose tool may print other lines, such as a deprecation warning, above
    the one that stopped it (GitHub #1068).
    """

    def tool_unavailable_cause(self, output: str) -> str:
        """The cause in an output :class:`ClassifiesToolUnavailable` recognised, on one line."""
        ...


@runtime_checkable
class ClassifiesMidEditOutput(Protocol):
    """Optional capability: a strategy that can tell "half an edit" from "wrong".

    A package-level checker judges the edited file against its siblings, so a
    change that needs two edits (a call, then its import) is reported as a
    failure after the first. The finding is real but not yet an error, and
    denying it teaches the author nothing. A strategy implementing this names
    the output that is expected mid-edit; the handler then ALLOWS with the
    output attached as an advisory.

    Separate from :class:`ClassifiesToolUnavailable` because the question is
    different (the tool DID analyse the file) and it needs the edited path.
    """

    def is_mid_edit_output(self, output: str, file_path: str) -> bool:
        """Whether every finding in ``output`` is expected mid-edit.

        Args:
            output: The lint command's combined stdout and stderr.
            file_path: The file that was just edited.

        Returns:
            True to degrade this run to an advisory ALLOW, False to DENY.
        """
        ...


@runtime_checkable
class GradesFindings(Protocol):
    """Optional capability: a strategy whose linter marks how serious each finding is.

    The handler asks only for the strategy's own extended command: a project that sets a
    command of its own chose the level that fails (GitHub #1081).
    """

    def is_advice_only(self, output: str) -> bool:
        """Whether ``output`` holds findings and each one is below a warning."""
        ...


class LintFinding(NamedTuple):
    """One finding of a linter: its rule, what it says, and the line it is about.

    ``is_advice`` marks one below a warning, which alone refuses no write (GitHub #1081).
    """

    rule: str
    message: str
    line: int
    is_advice: bool = False


@runtime_checkable
class ListsFindingsOfText(Protocol):
    """Optional capability: a strategy whose linter can list the findings of a text.

    With it the text a file held before an edit is linted without being written anywhere, so
    ``lint_on_edit`` can tell a finding the edit brought in from one that was there. Only for a
    linter that judges a file alone: one that reads the package around it would see the edited
    file beside the old text.
    """

    def text_lint_command(self, command: str, *, of_file: bool = False) -> str | None:
        """``command`` changed to list the findings of standard input, or ``of_file`` itself.

        None when ``command`` is not one this strategy knows how to change.
        """
        ...

    def read_findings(self, output: str) -> list[LintFinding] | None:
        """The findings such a run printed, or None when ``output`` is no such list."""
        ...


@runtime_checkable
class DeclaresFindingsExitCodes(Protocol):
    """Optional capability: a strategy whose tool separates findings from faults.

    Without it every non-zero exit is a finding and DENIES. An external linter
    that documents several exit codes (``actions-qa``: 1 findings; 2, 3 and 4
    faults of the command line, the toolchain, or reaching a verdict) names the
    codes that are findings here; any other non-zero exit is a fault about the
    run, not about the file, and the write is ALLOWED with a "NOT checked"
    advisory. Naming the findings codes, rather than the fault codes, makes an
    undocumented exit fail open.

    Separate from :class:`LintStrategy` for the same Interface Segregation
    reason as :class:`NarrowsByPath`.
    """

    @property
    def findings_exit_codes(self) -> frozenset[int]:
        """The non-zero exit codes that mean "the tool found problems in the file"."""
        ...


@runtime_checkable
class DeclaresOptionalTool(Protocol):
    """Optional capability: a strategy whose tool most projects will not have.

    The handler normally prints "lint tool not found, install it" when a tool
    cannot be resolved. For an optional external linter that line would appear
    on every edit of its files in every project that has not adopted it, so a
    strategy declaring its tool optional is skipped SILENTLY when the tool is
    absent. Suggesting the tool is some other component's job (Plan 00621: a
    session-start advisory).
    """

    @property
    def lint_tool_is_optional(self) -> bool:
        """True to skip silently, with no advisory, when the tool is not installed."""
        ...


@runtime_checkable
class HasPrecheckCommands(Protocol):
    """Optional capability: cheap commands run before the default one.

    A syntax check (``gofmt -l -e``) needs no module and no sibling files, so
    it can run per file and deny a broken file before the package-level
    default is even asked. The default and extended tiers stay overridable by
    ``command_overrides``; prechecks are the strategy's own floor.
    """

    @property
    def precheck_lint_commands(self) -> tuple[str, ...]:
        """Command templates with ``{file}``, run in order before the default."""
        ...
