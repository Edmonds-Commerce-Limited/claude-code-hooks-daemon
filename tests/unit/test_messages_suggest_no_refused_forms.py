"""Pin: no refusal, advice or guidance text tells an agent to run a form the daemon refuses.

A message that says "use X" when the daemon denies X sends the agent into a loop
it cannot leave. The forms refused on this branch, and what each is replaced by:

* a typed local branch delete (`git branch -d/-D/--delete`): `hooks-daemon delete-branch`;
* a typed remote delete (`git push --delete`, `gh pr merge|close --delete-branch`):
  `hooks-daemon delete-branch --remote-only`;
* any `git stash`: a WIP commit on a branch;
* a squash or rebase landing (`merge --squash`, `gh pr merge --squash|--rebase`,
  `git pull --rebase`): a merge commit that keeps ancestry (`merge --no-ff`).

Text that DESCRIBES a refused form ("a typed `git branch -d` is not run") is
fine; only text that SUGGESTS one is a failure.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Final

import pytest

SRC_ROOT: Final[Path] = Path(__file__).resolve().parents[2] / "src" / "claude_code_hooks_daemon"

_LEAD: Final[str] = r"(?:\buse|\btry|\brun|\boffers?)\s+[`'(]*"
_NOT_RECOVERY: Final[str] = r"(?!\s+(?:pop|apply|list|show|drop|clear))"
#: Wordings that suggest a refused form as something to run.
SUGGESTS_REFUSED: Final[re.Pattern[str]] = re.compile(
    "|".join(
        [
            rf"{_LEAD}git stash\b{_NOT_RECOVERY}",
            rf"(?m:^(?:\s*-\s+|\s{{2,}})git stash\b{_NOT_RECOVERY})",
            r"\bcommit(?:ting)? (?:or|and) stash\b",
            r"\bgit branch -[dD]\b[^.\n]{0,30}\bsafe\b",
            r"\bsafe\b[^.\n]{0,30}\bgit branch -[dD]\b",
            rf"{_LEAD}git branch (?:-[dD]\b|--delete)",
            rf"{_LEAD}git push\b[^`'\n]*(?:--delete|\s-d\b|\s:\w)",
            rf"{_LEAD}gh pr (?:merge|close)\b[^`'\n]*--delete-branch",
            rf"{_LEAD}git pull --rebase",
            r"(?m:^\s*git pull --rebase)",
            rf"{_LEAD}git merge --squash",
            rf"{_LEAD}gh pr merge\b[^`'\n]*--(?:squash|rebase)",
        ]
    ),
    re.IGNORECASE,
)


def _docstring_nodes(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                ids.add(id(body[0].value))
    return ids


def _joined(node: ast.expr) -> str | None:
    """A string literal's text, with a placeholder for each f-string field."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(
            part.value if isinstance(part, ast.Constant) and isinstance(part.value, str) else "{}"
            for part in node.values
        )
    return None


def suggestions_in_python(path: Path) -> list[str]:
    """Suggestions of a refused form in the non-docstring string literals of ``path``."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    skip = _docstring_nodes(tree)
    found: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.expr) or id(node) in skip:
            continue
        text = _joined(node)
        if text is None:
            continue
        for match in SUGGESTS_REFUSED.finditer(text):
            found.append(f"{path.relative_to(SRC_ROOT)}:{node.lineno}: {match.group(0).strip()}")
    return found


def suggestions_in_markdown(path: Path) -> list[str]:
    """Suggestions of a refused form in a guidance file under src."""
    text = path.read_text(encoding="utf-8")
    return [
        f"{path.relative_to(SRC_ROOT)}: {match.group(0).strip()}"
        for match in SUGGESTS_REFUSED.finditer(text)
    ]


def test_the_pin_recognises_a_suggestion_and_spares_a_description() -> None:
    """The detector fires on the old advice and stays quiet on descriptions."""
    suggested = [
        "  - git stash        (save changes, can recover later)",
        "Use `git stash` or ask the user",
        "so git branch -d (the safe, battle-tested delete) will refuse",
        "(try 'git branch -d' first)",
        "Commit or stash them, then run `git pull`",
        "or use `git pull --rebase` once you understand",
        "  git pull --rebase",
        "run `git push origin --delete topic`",
        "use `gh pr merge --squash 12`",
    ]
    for text in suggested:
        assert SUGGESTS_REFUSED.search(text), text
    described = [
        "A typed local branch delete (`git branch -d`, `-D`) is not run.",
        "`git stash pop`, `git stash apply` and `git stash list` are allowed",
        "git stash drop permanently destroys stashed changes",
        "Blocks git stash - use git commit instead",
        "Run `hooks-daemon delete-branch <name>` instead.",
    ]
    for text in described:
        assert not SUGGESTS_REFUSED.search(text), text


def test_no_message_suggests_a_refused_form() -> None:
    """No refusal, advice or guidance string names a refused form as something to run."""
    offenders: list[str] = []
    for path in sorted(SRC_ROOT.rglob("*.py")):
        offenders.extend(suggestions_in_python(path))
    for path in sorted(SRC_ROOT.rglob("*.md")):
        offenders.extend(suggestions_in_markdown(path))
    if offenders:
        pytest.fail("text that suggests a refused form:\n" + "\n".join(offenders))


def test_no_source_text_mentions_a_stash_override() -> None:
    """Nothing under src (strings, comments, docstrings, guidance) names MUST_STASH_BECAUSE."""
    offenders = [
        path.relative_to(SRC_ROOT).as_posix()
        for pattern in ("*.py", "*.md")
        for path in sorted(SRC_ROOT.rglob(pattern))
        if "MUST_STASH" in path.read_text(encoding="utf-8")
    ]
    assert not offenders, offenders


def test_the_stash_handler_advertises_no_escape_hatch() -> None:
    """The stash refusal and its guidance name no ``MUST_STASH_BECAUSE`` override."""
    from claude_code_hooks_daemon.handlers.pre_tool_use import git_stash

    handler = git_stash.GitStashHandler()
    texts = [git_stash._RULE_VERBOSE, handler.get_claude_md() or ""]
    texts.extend(rule.verbose or "" for rule in handler.get_rules())
    for text in texts:
        assert "MUST_STASH" not in text
