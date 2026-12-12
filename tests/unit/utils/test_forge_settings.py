"""Tests for forge_settings: repository settings that defeat merge-commit landings (issue #629).

Owner rule: history is kept as it happened. A repository that allows squash or
rebase merges, requires a linear history on the default branch, or lets the
default branch be force-pushed undoes the daemon's landing guards from the
forge side. These tests pin the pure reading of the GitHub API answers, the
cached, fail-open fetch, and the recognition of agent commands that would
switch those settings on.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils.forge_settings import (
    CACHE_TTL_SECONDS,
    api_merge_method,
    api_ref_writes,
    enabling_command,
    forge_findings,
    read_forge_settings,
)

_CLEAN_REPO = {"default_branch": "main", "allow_squash_merge": False, "allow_rebase_merge": False}
_PROTECTED = {
    "required_linear_history": {"enabled": False},
    "allow_force_pushes": {"enabled": False},
}


class TestForgeFindings:
    def test_a_clean_protected_repository_has_no_findings(self) -> None:
        assert forge_findings(_CLEAN_REPO, _PROTECTED, []) == []

    def test_squash_and_rebase_merges_are_flagged(self) -> None:
        repo = {**_CLEAN_REPO, "allow_squash_merge": True, "allow_rebase_merge": True}
        findings = forge_findings(repo, _PROTECTED, [])
        assert any("allow_squash_merge" in finding for finding in findings)
        assert any("allow_rebase_merge" in finding for finding in findings)

    def test_required_linear_history_in_protection_is_flagged(self) -> None:
        protection = {**_PROTECTED, "required_linear_history": {"enabled": True}}
        assert any(
            "required_linear_history" in f for f in forge_findings(_CLEAN_REPO, protection, [])
        )

    def test_required_linear_history_in_a_ruleset_is_flagged(self) -> None:
        rules = [{"type": "required_linear_history"}, {"type": "non_fast_forward"}]
        assert any("required_linear_history" in f for f in forge_findings(_CLEAN_REPO, None, rules))

    def test_force_pushes_allowed_by_protection_are_flagged(self) -> None:
        protection = {**_PROTECTED, "allow_force_pushes": {"enabled": True}}
        assert any("force push" in f for f in forge_findings(_CLEAN_REPO, protection, []))

    def test_no_protection_and_no_ruleset_allows_force_pushes(self) -> None:
        assert any("force push" in f for f in forge_findings(_CLEAN_REPO, None, []))

    def test_a_non_fast_forward_ruleset_prevents_force_pushes(self) -> None:
        assert forge_findings(_CLEAN_REPO, None, [{"type": "non_fast_forward"}]) == []


class _FakeGh:
    def __init__(self, answers: dict[str, tuple[int, str, str]]) -> None:
        self.answers = answers
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, args: Sequence[str]) -> tuple[int, str, str]:
        self.calls.append(tuple(args))
        endpoint = args[-1]
        for suffix, answer in self.answers.items():
            if endpoint.endswith(suffix):
                return answer
        return 1, "", f"unexpected endpoint {endpoint}"


def _answers(
    repo: dict[str, object] = _CLEAN_REPO,
    protection: tuple[int, str, str] | None = None,
    rules: list[dict[str, str]] | None = None,
) -> dict[str, tuple[int, str, str]]:
    return {
        "/protection": protection or (0, json.dumps(_PROTECTED), ""),
        "/rules/branches/main": (0, json.dumps(rules or []), ""),
        "{repo}": (0, json.dumps(repo), ""),
    }


class TestReadForgeSettings:
    def test_findings_are_read_and_cached(self, tmp_path: Path) -> None:
        gh = _FakeGh(_answers(repo={**_CLEAN_REPO, "allow_squash_merge": True}))
        cache = tmp_path / "forge.json"
        first = read_forge_settings(gh, cache, now=1000.0)
        assert first.findings and "allow_squash_merge" in first.findings[0]
        calls = len(gh.calls)
        second = read_forge_settings(gh, cache, now=1000.0 + CACHE_TTL_SECONDS - 1)
        assert second.findings == first.findings
        assert len(gh.calls) == calls

    def test_an_expired_cache_is_refreshed(self, tmp_path: Path) -> None:
        gh = _FakeGh(_answers())
        cache = tmp_path / "forge.json"
        read_forge_settings(gh, cache, now=1000.0)
        calls = len(gh.calls)
        read_forge_settings(gh, cache, now=1000.0 + CACHE_TTL_SECONDS + 1)
        assert len(gh.calls) > calls

    def test_an_unprotected_branch_is_read_as_no_protection(self, tmp_path: Path) -> None:
        unprotected = (1, "", "gh: Branch not protected (HTTP 404)")
        gh = _FakeGh(_answers(protection=unprotected))
        reading = read_forge_settings(gh, tmp_path / "forge.json", now=1.0)
        assert reading.reason is None
        assert any("force push" in finding for finding in reading.findings)

    @pytest.mark.parametrize(
        "answer",
        [
            (1, "", "gh: Not Found (HTTP 404)"),
            (1, "", "gh: Must have admin rights to Repository. (HTTP 403)"),
            (1, "", "gh: Resource not accessible by integration (HTTP 403)"),
        ],
    )
    def test_unreadable_protection_is_not_read_as_no_protection(
        self, tmp_path: Path, answer: tuple[int, str, str]
    ) -> None:
        gh = _FakeGh(_answers(protection=answer))
        reading = read_forge_settings(gh, tmp_path / "forge.json", now=1.0)
        assert reading.reason is None
        assert not any("not prevented" in finding for finding in reading.findings)
        assert any("cannot read" in finding for finding in reading.findings)

    def test_unreadable_protection_still_reports_the_repository_settings(
        self, tmp_path: Path
    ) -> None:
        repo = {**_CLEAN_REPO, "allow_squash_merge": True}
        gh = _FakeGh(_answers(repo=repo, protection=(1, "", "gh: Not Found (HTTP 404)")))
        reading = read_forge_settings(gh, tmp_path / "forge.json", now=1.0)
        assert any("allow_squash_merge" in finding for finding in reading.findings)

    def test_gh_failure_fails_open_with_a_reason(self, tmp_path: Path) -> None:
        def broken(_args: Sequence[str]) -> tuple[int, str, str]:
            return 127, "", "gh: command not found"

        reading = read_forge_settings(broken, tmp_path / "forge.json", now=1.0)
        assert reading.findings == []
        assert reading.reason is not None
        assert "command not found" in reading.reason
        assert not (tmp_path / "forge.json").exists()

    def test_unparseable_answer_fails_open_with_a_reason(self, tmp_path: Path) -> None:
        gh = _FakeGh({"{repo}": (0, "not json", "")})
        reading = read_forge_settings(gh, tmp_path / "forge.json", now=1.0)
        assert reading.findings == []
        assert reading.reason is not None

    def test_a_corrupt_cache_is_ignored(self, tmp_path: Path) -> None:
        cache = tmp_path / "forge.json"
        cache.write_text("{not json", encoding="utf-8")
        reading = read_forge_settings(_FakeGh(_answers()), cache, now=1.0)
        assert reading.reason is None
        assert reading.findings == []


class TestEnablingCommand:
    @pytest.mark.parametrize(
        "command",
        [
            "gh repo edit --enable-squash-merge",
            "gh repo edit owner/repo --enable-rebase-merge",
            "gh repo edit --enable-squash-merge=true",
            "gh api -X PATCH repos/o/r -F allow_squash_merge=true",
            "gh api --method PATCH repos/o/r -f allow_rebase_merge=true",
            "gh api -X PUT repos/o/r/branches/main/protection -F required_linear_history=true",
            "gh api -X PUT repos/o/r/branches/main/protection -F allow_force_pushes=true",
            "gh api -X PATCH repos/o/r --input - <<< '{\"allow_squash_merge\": true}'",
            "gh api -X POST repos/o/r/rulesets -f 'rules[][type]=required_linear_history'",
            "gh api graphql -f query='mutation { updateRepository(input: "
            '{repositoryId: "R", squashMergeAllowed: true}) { clientMutationId } }\'',
            "gh api graphql -f query='mutation { updateRepository(input: "
            '{repositoryId: "R", rebaseMergeAllowed:true}) { clientMutationId } }\'',
            "gh api graphql -f query='mutation { updateBranchProtectionRule(input: "
            '{branchProtectionRuleId: "B", requiresLinearHistory: true}) { clientMutationId } }\'',
            "gh api graphql -f query='mutation { updateBranchProtectionRule(input: "
            '{branchProtectionRuleId: "B", allowsForcePushes: true}) { clientMutationId } }\'',
            "gh api repos/o/r -X GET && gh api -X PATCH repos/o/r -F allow_squash_merge=true",
        ],
    )
    def test_enabling_commands_are_recognised(self, command: str) -> None:
        assert enabling_command(command) is not None

    @pytest.mark.parametrize(
        "command",
        [
            "gh repo edit --enable-merge-commit",
            "gh repo edit --enable-squash-merge=false",
            "gh api -X PATCH repos/o/r -F allow_squash_merge=false",
            "gh api repos/o/r",
            "gh api -X GET repos/o/r -F allow_squash_merge=true",
            "gh api -X PATCH repos/o/r -F allow_merge_commit=true",
            'gh api graphql -f query=\'query { repository(owner: "o", name: "r") '
            "{ squashMergeAllowed } }'",
            "echo gh repo edit --enable-squash-merge",
            "git commit -m 'never run gh repo edit --enable-squash-merge'",
        ],
    )
    def test_other_commands_are_not_recognised(self, command: str) -> None:
        assert enabling_command(command) is None


class TestApiMergeMethod:
    @pytest.mark.parametrize(
        ("command", "method"),
        [
            ("gh api -X PUT repos/o/r/pulls/12/merge -f merge_method=squash", "squash"),
            ("gh api --method PUT repos/o/r/pulls/12/merge -f merge_method=rebase", "rebase"),
            ("gh api -X PUT repos/o/r/pulls/12/merge -f 'merge_method=squash'", "squash"),
            (
                "gh api -X PUT repos/o/r/pulls/12/merge --input - <<< "
                '\'{"merge_method": "rebase"}\'',
                "rebase",
            ),
            (
                "gh api graphql -f query='mutation { mergePullRequest(input: "
                '{pullRequestId: "P", mergeMethod: SQUASH}) { clientMutationId } }\'',
                "squash",
            ),
            (
                "gh api graphql -f query='mutation { enablePullRequestAutoMerge(input: "
                '{pullRequestId: "P", mergeMethod:REBASE}) { clientMutationId } }\'',
                "rebase",
            ),
            (
                "gh api repos/o/r -X GET && "
                "gh api -X PUT repos/o/r/pulls/12/merge -f merge_method=squash",
                "squash",
            ),
        ],
    )
    def test_squash_and_rebase_api_merges_are_recognised(self, command: str, method: str) -> None:
        assert api_merge_method(command) == method

    @pytest.mark.parametrize(
        "command",
        [
            "gh api -X PUT repos/o/r/pulls/12/merge",
            "gh api -X PUT repos/o/r/pulls/12/merge -f merge_method=merge",
            "gh api repos/o/r/pulls/12/merge",
            "gh api -X PATCH repos/o/r -f merge_method=squash",
            "echo gh api -X PUT repos/o/r/pulls/12/merge -f merge_method=squash",
            "gh api graphql -f query='mutation { mergePullRequest(input: "
            '{pullRequestId: "P", mergeMethod: MERGE}) { clientMutationId } }\'',
        ],
    )
    def test_merge_commit_and_read_calls_are_not_recognised(self, command: str) -> None:
        assert api_merge_method(command) is None


class TestApiRefWrites:
    @pytest.mark.parametrize(
        ("command", "branches"),
        [
            ("gh api -X PATCH repos/o/r/git/refs/heads/main -f sha=abc -F force=true", ["main"]),
            ("gh api repos/o/r/git/refs/heads/main -f sha=abc", ["main"]),
            ("gh api --method POST 'repos/o/r/git/refs/heads/release/1'", ["release/1"]),
            ("gh api -X DELETE repos/o/r/git/refs/heads/main", ["main"]),
            (
                "gh api repos/o/r -X GET && gh api -X PATCH repos/o/r/git/refs/heads/main "
                "-f sha=abc",
                ["main"],
            ),
        ],
    )
    def test_non_get_ref_calls_name_their_branch(self, command: str, branches: list[str]) -> None:
        assert api_ref_writes(command) == branches

    @pytest.mark.parametrize(
        "command",
        [
            "gh api repos/o/r/git/refs/heads/main",
            "gh api -X GET repos/o/r/git/refs/heads/main",
            "gh api repos/o/r/git/refs/heads/main --jq .object.sha",
            "echo gh api -X PATCH repos/o/r/git/refs/heads/main",
            "gh api -X PATCH repos/o/r -F allow_merge_commit=true",
        ],
    )
    def test_reads_and_other_endpoints_name_nothing(self, command: str) -> None:
        assert api_ref_writes(command) == []
