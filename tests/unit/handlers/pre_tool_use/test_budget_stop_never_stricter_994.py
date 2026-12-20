"""A budget stop never makes a guard stricter than its full evaluation (GitHub #994 review).

Owner rule 41: budget and unknown cases warn, a real protected link denies. After a
scan stops on time, a guard still denies a reach its in-memory index answers with no
walk, but that give-up re-check must never deny a command the full evaluation allows:
that is #994 itself, a loaded host refusing ordinary work. Each guard judges one shared
corpus of command shapes twice, with time to spare and with the deadline spent, and a
spent DENY is allowed only where the in-time verdict is DENY too.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.evaluation_deadlines import lengthen_deadlines
from tests.indexed_project import index_project
from tests.unit.handlers.pre_tool_use.test_quarantine_artefact_read_guard import (
    _fresh_index_cache,
    _hook_input,
    _host_independent_deadlines,
    _indexed,
    _reset_disclosure_tracker,
    handler,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_unscanned_plain_words import (
    _PROTECTED,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as secret_module
from claude_code_hooks_daemon.handlers.pre_tool_use.quarantine_artefact_read_guard import (
    QuarantineArtefactReadGuardHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import path_exclusion, protected_file_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

_ = (_fresh_index_cache, _host_independent_deadlines, _reset_disclosure_tracker, handler)

#: Short enough that every evaluation passes its deadline before it places a word.
_SPENT: float = 1e-9

#: ``{d}`` is a directory holding the protected file, ``{c}`` a clean one, ``{s}`` a script.
_CORPUS: tuple[str, ...] = (
    "grep x {d}",
    "grep -r x {d}",
    "grep -R x {d}",
    "grep -a x {d}",
    "grep -rl x -- {d}",
    "grep -r x .",
    "egrep -r x {d}",
    "rg x",
    "rg x {d}",
    "rg x {c}",
    "find {d}",
    "find {d} -name '*'",
    "find . -type f",
    "cat {d}",
    "cat {d}/*",
    "head -n1 {d}/*",
    "cat {c}/*",
    "ls {d}",
    "ls -R {d}",
    "wc -l {d}/*",
    "tar -cf out.tar {d}",
    "cp -r {d} copy",
    "cp -a {d} copy",
    "cp {c}/notes.txt b.txt",
    "zip -r out.zip {d}",
    "rsync -a {d} copy",
    "diff -r {d} {c}",
    "mv {d} elsewhere",
    "git add {d}",
    "git -C . status",
    "echo {d}",
    "bash {s} {d}",
    "sh {s} {d}",
    "./{s} {d}",
    "source {s} {d}",
    ". {s} {d}",
    "python3 {s} {d}",
    "python3 -m pytest {d}",
    "python3 -Im pytest {d}",
    "python3 -c 'print(1)' {d}",
    "bash -c 'echo hi' {d}",
    "node -e '1' {d}",
    "timeout 5 grep -r x {d}",
    "env A=1 grep -r x {d}",
    "X=1 cat {d}/*",
    "(grep -r x {d})",
    "{{ grep -r x {d}; }}",
    "! grep -r x {d}",
    "cd {d} && grep -r x .",
    "cd {c} && grep -r x .",
    "cd - && grep -r x .",
    'cd "$D" && grep -r x .',
    "true; grep -R x {d} | wc -l",
    "grep -r x {c} && cat {c}/notes.txt",
    "/usr/bin/grep -r x {d}",
    "/bin/cat {d}/*",
    "/usr/bin/ls {d}",
    "find {d} -exec cat {{}} +",
    "find {d} -type f -exec grep x {{}} \\;",
    "find {d} -execdir head {{}} \\;",
    "find {d} -exec ls {{}} +",
    "find {c} -exec cat {{}} +",
    "find -exec cat {{}} +",
)


def _verdicts(
    judge: Any, monkeypatch: pytest.MonkeyPatch, command: str
) -> tuple[Decision, Decision]:
    lengthen_deadlines(monkeypatch)
    in_time = judge(command)
    lengthen_deadlines(monkeypatch, _SPENT)
    spent = judge(command)
    return in_time, spent


def _assert_never_stricter(in_time: Decision, spent: Decision, command: str) -> None:
    assert not (
        spent is Decision.DENY and in_time is not Decision.DENY
    ), f"{command!r}: allowed in time but denied with the deadline spent"


class TestTheQuarantineGuard:
    _PLAN = "CLAUDE/Plan/00001-topic"

    @pytest.fixture
    def project(
        self,
        tmp_path: Path,
        handler: QuarantineArtefactReadGuardHandler,
        monkeypatch: pytest.MonkeyPatch,
    ) -> Path:
        (tmp_path / self._PLAN).mkdir(parents=True)
        (tmp_path / self._PLAN / "topic-opus-security-DETAIL.md").write_text("raw")
        (tmp_path / "clean").mkdir()
        (tmp_path / "clean" / "notes.txt").write_text("x")
        script = tmp_path / "run.sh"
        script.write_text("#!/bin/sh\necho ok\n")
        script.chmod(0o755)
        _indexed(handler, tmp_path, monkeypatch)
        return tmp_path

    @pytest.mark.parametrize("shape", _CORPUS)
    def test_a_spent_deadline_denies_only_what_the_full_evaluation_denies(
        self,
        handler: QuarantineArtefactReadGuardHandler,
        project: Path,
        monkeypatch: pytest.MonkeyPatch,
        shape: str,
    ) -> None:
        command = shape.format(d="CLAUDE/Plan", c="clean", s="run.sh")

        def judge(text: str) -> Decision:
            hook_input = _hook_input("Bash", {"command": text}, cwd=project)
            if not handler.matches(hook_input):
                return Decision.ALLOW
            return handler.handle(hook_input).decision

        _assert_never_stricter(*_verdicts(judge, monkeypatch, command), command)


class TestTheSecretGuard:
    @pytest.fixture
    def project(self, tmp_path: Path) -> Iterator[Path]:
        root = tmp_path.resolve() / "proj"
        (root / "keys").mkdir(parents=True)
        (root / "keys" / _PROTECTED).write_bytes(b"DUMMY\n")
        (root / "clean").mkdir()
        (root / "clean" / "notes.txt").write_text("x")
        script = root / "run.sh"
        script.write_text("#!/bin/sh\necho ok\n")
        script.chmod(0o755)
        protected_file_index.reset_index_cache()
        with (
            patch.object(secret_module, "resolve_project_root", return_value=str(root)),
            patch.object(sfm, "resolve_project_root", return_value=str(root)),
            patch.object(path_exclusion, "resolve_project_root", return_value=str(root)),
        ):
            index_project(root, SecretFileGuardHandler()._patterns())
            yield root
        protected_file_index.reset_index_cache()

    @pytest.mark.parametrize("shape", _CORPUS)
    def test_a_spent_deadline_denies_only_what_the_full_evaluation_denies(
        self, project: Path, monkeypatch: pytest.MonkeyPatch, shape: str
    ) -> None:
        command = shape.format(d="keys", c="clean", s="run.sh")

        def judge(text: str) -> Decision:
            hook_input: dict[str, Any] = {
                "tool_name": "Bash",
                "tool_input": {"command": text},
                "cwd": str(project),
            }
            guard = SecretFileGuardHandler()
            if not guard.matches(hook_input):
                return Decision.ALLOW
            return guard.handle(hook_input).decision

        _assert_never_stricter(*_verdicts(judge, monkeypatch, command), command)
