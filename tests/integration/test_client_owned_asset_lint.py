"""Guard: daemon-owned assets in CLIENT-owned paths stay clean under DEFAULT rules.

DBF (``CLAUDE.md`` Core Standard 15). Plan 00217's field report is a defect
whose *symptom* was three ruff findings in `.claude/ccy/claude-supervise.py`.
The bug worth fixing is that **nothing was looking**: the daemon deploys four
kinds of lintable artifact — around 39 files in a typical install — outside its
own git-ignored vendor directory, straight into directories a client owns,
commits and runs quality gates over, and no check anywhere asserted that any of
them was clean under the tooling a client would actually point at them.

That blindness is invisible by construction. This repository's own ruff config
selects `E,W,F,I,B,C4,UP,ARG,SIM,TCH,PTH,RUF`, and its shellcheck run uses a
`.shellcheckrc`. Both are perfectly reasonable *for us*, and both are the wrong
question for a deployed asset: what matters is what the asset looks like to
someone who did not choose our configuration. So this guard deliberately throws
our configuration away — `ruff --isolated`, `shellcheck --norc` — and asks only
whether the shipped artifact is clean under the tool's own defaults.

The contract this pins down, stated the same way in ``CLAUDE/LLM-INSTALL.md``:

* Upstream GUARANTEES every deployed asset is clean under its language's
  default rule set, apart from exceptions the asset DECLARES in
  `accepted_default_rules` with a reason. An undeclared finding here is an
  upstream bug, and this test is how it gets caught before a client sees it.
* Upstream CANNOT guarantee cleanliness under rules a client *chooses*, which
  is unpredictable from here. That case is served by the documented exclusion,
  not by this test.

A default rule set is a MOVING TARGET, and that is the reason declared
exceptions exist at all. ruff 0.16 promoted `DTZ` and `BLE` into its defaults,
so `.claude/ccy/claude-supervise.py` began failing this guard with no change to
the asset: the two `DTZ` findings had behaviour-preserving fixes and were fixed,
while `BLE001` flags a documented safety net whose whole purpose is to catch the
unexpected. Without a way to declare that one, the only options were to defeat
the safety net or to stop checking the file.

Deliberately NOT asserted: formatting (`black --check`). Line length and quote
style are project preferences, not findings a client can mistake for a defect.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Final

import pytest

from claude_code_hooks_daemon.install.client_owned_assets import (
    CLIENT_BOUNDARY_DOC,
    AssetLanguage,
    ClientOwnedAsset,
    resolve_sources,
)
from claude_code_hooks_daemon.utils.markdown_format import format_markdown_text
from tests.load_scaling import scaled_seconds

_REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[2]

_RUFF_MODULE: Final[str] = "ruff"
_SHELLCHECK_BINARY: Final[str] = "shellcheck"
_LINT_TIMEOUT_SECONDS: Final[int] = 120
_CLEAN_EXIT_CODE: Final[int] = 0

# `--isolated` makes ruff ignore every pyproject.toml / ruff.toml on disk,
# including ours, so it applies its own default select (E4, E7, E9, F).
_RUFF_DEFAULT_ARGS: Final[tuple[str, ...]] = ("check", "--isolated", "--output-format", "concise")

# `--norc` discards this repo's .shellcheckrc for the same reason.
#
# `-x --source-path=SCRIPTDIR` is source RESOLUTION, not rule suppression, and
# the distinction matters. Our scripts source siblings through a computed path
# (`source "$(dirname "$0")/_resolve-venv.sh"`). Shellcheck cannot evaluate
# `$0`, so without these flags it does not follow the source and then reports
# the consequences of not having looked: SC1091 "not following", plus a
# spurious SC2034 "DAEMON_DIR appears unused" for a variable the sourced file
# uses. Both vanish once shellcheck can see the sourced file — they describe
# the invocation, not the script. Its own SC1091 message recommends `-x`, and
# `CLAUDE/LLM-INSTALL.md` gives clients the same one-line setting.
_SHELLCHECK_DEFAULT_ARGS: Final[tuple[str, ...]] = ("--norc", "-x", "--source-path=SCRIPTDIR")

# Markdown assets are checked with the daemon's OWN formatter
# (``format_markdown_text``), not with a bare ``mdformat --check``.
#
# This is not a convenience: bare mdformat does not understand YAML
# frontmatter and rewrites a leading ``---`` block into a thematic break plus
# a setext heading — which destroys an agent definition, since Claude Code
# resolves the agent by that frontmatter. Verified the hard way while writing
# this guard: the naive check "fixed" the asset by breaking it.
#
# The daemon's formatter strips and re-attaches frontmatter byte-for-byte, so
# checking against it asks the only question that matters — is this file
# stable under what the daemon will actually do to it in a client project?


def _assets_for(language: AssetLanguage) -> list[tuple[ClientOwnedAsset, Path]]:
    """Manifest entries of one language, resolved to concrete repository files."""
    return [
        (asset, path) for asset, path in resolve_sources(_REPO_ROOT) if asset.language is language
    ]


#: Variables that make a linter emit ANSI colour even when its output is a
#: pipe. ``FORCE_COLOR`` OVERRIDES ``NO_COLOR``, so setting the latter is not
#: enough — these have to be removed. Both are commonly exported by terminal
#: multiplexers and container images (this project's own dev container sets
#: ``FORCE_COLOR=1``), which would otherwise leave escape codes wrapped around
#: every path and rule code and make the output unparseable on some machines
#: and fine on others (Plan 00245).
_COLOUR_FORCING_VARS: Final[tuple[str, ...]] = ("FORCE_COLOR", "CLICOLOR_FORCE")


def _run(argv: list[str]) -> subprocess.CompletedProcess[str]:
    """Run a linter from the repository root and return its completed process."""
    env = {k: v for k, v in os.environ.items() if k not in _COLOUR_FORCING_VARS}
    env["NO_COLOR"] = "1"
    # SECURITY: fixed argv built from a repo-internal manifest; no shell, no user input.
    return subprocess.run(
        argv,
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        # A hang guard, not an assertion: scaled by host load so a gate running
        # three legs at once does not time out a lint that would pass (N376).
        timeout=scaled_seconds(_LINT_TIMEOUT_SECONDS),
        check=False,
        env=env,
    )


#: A concise-format ruff line is ``path:line:col: CODE message``. Anchored on
#: the ``line:col:`` shape so a Windows drive letter or a colon in a message
#: cannot be mistaken for the separator.
_CONCISE_FINDING: Final[re.Pattern[str]] = re.compile(
    r"^(?P<path>.+?):\d+:\d+: (?P<code>[A-Z]+\d+)"
)


def _ruff_version() -> str:
    """Report the ruff actually being used, for failure messages.

    A default rule set is a property of the INSTALLED ruff, not of this repo, so
    the same tree passes here and fails on a machine with a newer one. Naming
    the version turns 'cannot reproduce it locally' into one line of output.
    """
    result = _run([sys.executable, "-m", _RUFF_MODULE, "--version"])
    return result.stdout.strip() or "unknown"


def _rule_codes(output: str) -> set[str]:
    """Every distinct rule code appearing in concise-format ruff output."""
    return {
        match.group("code")
        for line in output.splitlines()
        if (match := _CONCISE_FINDING.match(line.strip()))
    }


def _findings_not_accepted(output: str, assets: list[tuple[ClientOwnedAsset, Path]]) -> list[str]:
    """Return the finding lines no asset declares as correct-as-written.

    Matching is per FILE as well as per rule: one asset accepting ``BLE001``
    must not silence the same code in a different asset that never justified it.
    """
    accepted: dict[str, set[str]] = {}
    for asset, path in assets:
        accepted.setdefault(str(path), set()).update(
            code for code, _why in asset.accepted_default_rules
        )

    unexpected: list[str] = []
    for raw in output.splitlines():
        line = raw.strip()
        match = _CONCISE_FINDING.match(line)
        if match is None:
            continue
        resolved = str((_REPO_ROOT / match.group("path")).resolve())
        if match.group("code") in accepted.get(resolved, set()):
            continue
        unexpected.append(line)
    return unexpected


def _remediation(paths: list[Path], output: str) -> str:
    """Explain what a failure here means, since the fix is counter-intuitive."""
    names = ", ".join(str(path.relative_to(_REPO_ROOT)) for path in paths)
    return (
        f"Daemon-owned asset(s) deployed into client-owned paths are not clean "
        f"under their language's DEFAULT rule set:\n\n{output}\n\n"
        f"Files: {names}\n\n"
        f"These ship into directories the client owns, commits and lints. A "
        f"client cannot fix a finding here (the next upgrade overwrites the "
        f"file) and cannot suppress it (the daemon's own qa_suppression handler "
        f"denies writing a directive), so it reaches them as permanent noise "
        f"they must independently diagnose.\n\n"
        f"Fix the code. Do NOT add a suppression directive: this repo selects "
        f"RUF but not BLE/DTZ, so a directive for a non-enabled rule is itself "
        f"a RUF100 violation of our own gate (Plan 00217, EVIDENCE.md E2). If "
        f"the finding is genuinely correct-as-written, it belongs in the "
        f"exclusion documented in {CLIENT_BOUNDARY_DOC}, not in the source."
    )


class TestPythonAssetsAreCleanUnderRuffDefaults:
    """`ruff check --isolated` — no project config, ruff's own default select."""

    def test_manifest_has_python_assets(self) -> None:
        """Control: an empty set would make the check below pass vacuously."""
        assert _assets_for(AssetLanguage.PYTHON), (
            "No PYTHON assets resolved from the manifest. The ccy supervisor is "
            "one; if it stopped resolving, this guard is checking nothing."
        )

    def test_python_assets_are_clean(self) -> None:
        """Every deployed Python asset passes ruff's defaults.

        Findings whose rule the asset DECLARES in ``accepted_default_rules`` do
        not fail this test — the manifest records why each is correct as
        written, and the boundary document repeats it to the client. Everything
        else does.
        """
        assets = _assets_for(AssetLanguage.PYTHON)
        paths = [path for _asset, path in assets]
        argv = [sys.executable, "-m", _RUFF_MODULE, *_RUFF_DEFAULT_ARGS, *map(str, paths)]
        result = _run(argv)

        unexpected = _findings_not_accepted(result.stdout + result.stderr, assets)
        assert not unexpected, _remediation(paths, "\n".join(unexpected))

    def test_every_accepted_rule_still_fires(self) -> None:
        """An accepted rule the asset no longer trips is a stale promise.

        Each entry costs a client a line in their own lint config, so it has to
        keep earning it. A guard that only asserts the ABSENCE of findings
        cannot see an exclusion that is no longer needed — which is how two DTZ
        codes stayed in the boundary document's snippet after the asset was
        changed to satisfy them (Plan 00245).

        The declared codes are SELECTED explicitly rather than read out of a
        default-rule run, because a default rule set is a moving target: ruff
        0.15 does not have BLE in its defaults and 0.16 does, so a default-run
        comparison would call a live exception stale on the older ruff and be
        right by accident on the newer. Explicit selection asks the question
        that actually matters — does this asset still trip this rule?
        """
        assets = [
            (asset, path)
            for asset, path in _assets_for(AssetLanguage.PYTHON)
            if asset.accepted_default_rules
        ]
        if not assets:
            pytest.skip("no accepted rules declared for PYTHON assets")

        for asset, path in assets:
            declared = sorted(code for code, _why in asset.accepted_default_rules)
            argv = [
                sys.executable,
                "-m",
                _RUFF_MODULE,
                "check",
                "--isolated",
                "--output-format",
                "concise",
                "--select",
                ",".join(declared),
                str(path),
            ]
            observed = _rule_codes(_run(argv).stdout)
            stale = sorted(set(declared) - observed)
            assert not stale, (
                f"{asset.source} declares accepted_default_rules {stale}, but ruff "
                f"({_ruff_version()}) reports no such finding even with those rules "
                f"selected explicitly. The asset was presumably fixed — remove the "
                f"entry from src/claude_code_hooks_daemon/install/client_owned_assets.py "
                f"and from the snippet in {CLIENT_BOUNDARY_DOC}, so clients stop "
                f"carrying an exclusion they do not need."
            )


class TestShellAssetsAreCleanUnderShellcheckDefaults:
    """`shellcheck --norc -x` — no project rc, every severity level."""

    def test_shellcheck_is_available(self) -> None:
        """Fail rather than skip: a guard that opts out is the blindness again.

        ``scripts/qa/run_shell_check.sh`` already treats a missing shellcheck as
        a hard failure, so this matches the gate it complements.
        """
        assert shutil.which(_SHELLCHECK_BINARY), (
            f"{_SHELLCHECK_BINARY} is not installed, so the shell half of this "
            f"guard cannot run. Install it (apt-get install shellcheck) — "
            f"skipping would leave the deployed forwarders and skill scripts "
            f"unexamined, which is the condition this test exists to end."
        )

    def test_manifest_has_shell_assets(self) -> None:
        """Control: guards the assertion below against an empty resolution."""
        assert _assets_for(AssetLanguage.SHELL), (
            "No SHELL assets resolved from the manifest, yet the daemon "
            "deploys init.sh, the hook forwarders and the skill scripts."
        )

    def test_shell_assets_are_clean(self) -> None:
        """Every deployed shell asset passes shellcheck with no rc."""
        if not shutil.which(_SHELLCHECK_BINARY):
            pytest.fail(f"{_SHELLCHECK_BINARY} missing; see test_shellcheck_is_available")

        paths = [path for _asset, path in _assets_for(AssetLanguage.SHELL)]
        # One shellcheck per asset, so the hang guard bounds one file's lint and
        # not the serial sum of all of them: about 5 s each on a slow arm host,
        # where the 42 assets together ran past the whole budget on a clean result.
        failures: list[str] = []
        for path in paths:
            result = _run([_SHELLCHECK_BINARY, *_SHELLCHECK_DEFAULT_ARGS, str(path)])
            if result.returncode != _CLEAN_EXIT_CODE:
                failures.append(result.stdout + result.stderr)
        assert not failures, _remediation(paths, "".join(failures))


class TestMarkdownAssetsAreCleanUnderMdformatDefaults:
    """``mdformat --check`` — the same formatter the daemon's own
    ``markdown_table_formatter`` handler applies to client markdown.

    A deployed markdown asset that is not mdformat-canonical would be
    reformatted the first time a client's tooling (or this daemon's own
    handler) touched it, producing a spurious diff in a file the client is
    told not to edit — and on the next upgrade that diff is silently
    discarded. Checking it here keeps the deployed copy stable in place.

    Added WITH the MARKDOWN language, never after it: the manifest documents
    that a language the guard cannot lint passes by omission.
    """

    def test_manifest_has_markdown_assets(self) -> None:
        """Control: an empty set would make the check below pass vacuously."""
        assert _assets_for(AssetLanguage.MARKDOWN), (
            "No MARKDOWN assets resolved from the manifest, yet the daemon "
            "deploys the plan-dedupe scout agent definition."
        )

    def test_markdown_assets_are_stable_under_the_daemons_own_formatter(self) -> None:
        """A deployed markdown asset must be a FIXED POINT of the formatter the
        daemon applies to client markdown, or the first Write/Edit anywhere near
        it rewrites a file the client was told not to edit — and the next
        upgrade silently discards that rewrite."""
        unstable = [
            str(path)
            for _asset, path in _assets_for(AssetLanguage.MARKDOWN)
            if format_markdown_text(path.read_text(encoding="utf-8"))
            != path.read_text(encoding="utf-8")
        ]
        assert not unstable, _remediation(
            [Path(p) for p in unstable],
            "Not stable under format_markdown_text(). Run the daemon's own "
            "formatter over them: `hooks-daemon format-markdown <path>`. Do NOT "
            "run bare `mdformat` — it does not understand YAML frontmatter and "
            "will rewrite the agent's `---` block into a thematic break, which "
            "destroys the definition.",
        )

    def test_frontmatter_survives_the_daemons_formatter(self) -> None:
        """The reason the check above uses the daemon's formatter at all.

        Bare mdformat mangles a leading `---` block; Claude Code resolves an
        agent by exactly that block. This pins the mitigation the formatter
        already implements, so removing it fails here rather than in the field.
        """
        for _asset, path in _assets_for(AssetLanguage.MARKDOWN):
            text = path.read_text(encoding="utf-8")
            if not text.startswith("---\n"):
                continue
            assert format_markdown_text(text).startswith("---\n"), (
                f"{path} loses its YAML frontmatter when formatted; an agent "
                f"definition without frontmatter is undispatchable."
            )
