"""Reads and deletes through ``gh api`` in lines of several statements."""

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import names_a_gh_delete

_ALLOWED = {
    "text-01": "cd sub && R=o/n && for s in 0123abc 4567def; do gh api repos/$R/commits/$s --jq '.sha'; done",
    "text-02": "cd sub && R=o/n && for s in 0123abc 4567def; do gh api \"repos/$R/commits/$s\" --jq '.sha'; done",
    "text-03": "R=o/n; for s in 0123abc 4567def; do gh api repos/$R/commits/$s --jq '.sha'; done",
    "text-04": "R=o/n; for s in 0123abc 4567def; do gh api \"repos/$R/commits/$s\" --jq '.sha'; done",
    "text-05": "K=repos/o/n; for s in 0123abc 4567def; do gh api $K/commits/$s --jq '.sha'; done",
    "text-06": "K=repos/o/n; for s in 0123abc 4567def; do gh api \"$K/commits/$s\" --jq '.sha'; done",
    "text-07": "cd sub && K=repos/o/n && for s in 0123abc 4567def; do gh api $K/commits/$s --jq '.sha'; done",
    "text-08": "cd sub && K=repos/o/n && for s in 0123abc 4567def; do gh api \"$K/commits/$s\" --jq '.sha'; done",
    "text-09": "for s in 0123abc 4567def; do gh api repos/o/n/commits/$s --jq '.sha'; done",
    "text-10": "for s in 0123abc 4567def; do gh api \"repos/o/n/commits/$s\" --jq '.sha'; done",
    "text-11": "cd sub && for s in 0123abc 4567def; do gh api repos/o/n/commits/$s --jq '.sha'; done",
    "text-12": "cd sub && for s in 0123abc 4567def; do gh api \"repos/o/n/commits/$s\" --jq '.sha'; done",
    # Known limit: nothing in the line sets the name in the address.
    "text-13-known-limit": "for s in 0123abc 4567def; do gh api repos/$R/commits/$s --jq '.sha'; done",
    "other-name-known-limit": "for s in 0123abc 4567def; do gh api repos/$X/commits/$s --jq '.sha'; done",
    "text-14": "for s in 0123abc 4567def; do gh api \"repos/$R/commits/$s\" --jq '.sha'; done",
    "text-15": 'gh api repos/o/n/tarball/0123abc > a.tgz && tar -xzf a.tgz && echo "$(ls | wc -l)"',
    "text-16": 'R=o/n; gh api repos/$R/tarball/0123abc > a.tgz && tar -xzf a.tgz && echo "$(ls | wc -l)"',
    "text-17": 'R=o/n; gh api "repos/$R/tarball/0123abc" > a.tgz && tar -xzf a.tgz && echo "$(ls | wc -l)"',
    "text-18": "cd sub && K=repos/o/n && gh api $K/tarball/0123abc > a.tgz && tar -xzf a.tgz",
    "text-19": 'cd sub && K=repos/o/n && gh api "$K/tarball/0123abc" > a.tgz && tar -xzf a.tgz',
    "text-20": "D=$(mktemp -d); gh api repos/o/n/tarball/0123abc > $D/a.tgz && tar -xzf $D/a.tgz",
    "text-21": "S=$(git rev-parse HEAD); gh api repos/o/n/tarball/$S > a.tgz && tar -xzf a.tgz",
    "text-22": 'S=$(git rev-parse HEAD); gh api "repos/o/n/tarball/$S" > a.tgz && tar -xzf a.tgz',
    "text-23": "gh api repos/o/n/tarball/$(git rev-parse HEAD) > a.tgz && tar -xzf a.tgz",
    "text-28": "cd sub && K=repos/o/n; gh api $K/git/matching-refs/heads/main --jq '.[].ref'",
    "text-29": "cd sub && K=repos/o/n; gh api \"$K/git/matching-refs/heads/main\" --jq '.[].ref'",
    "text-30": "cd sub && K=repos/o/n; gh api $K/git/matching-refs/heads/main --jq '.[] | \"\\(.ref)\"'",
    "text-31": 'cd sub && K=repos/o/n; gh api "$K/git/matching-refs/heads/main" --jq \'.[] | "\\(.ref)"\'',
    "text-32": "sleep 240; cd sub && K=repos/o/n; timeout 60 gh api $K/git/matching-refs/heads/main --jq '.[].ref'",
    "text-33": "sleep 240; cd sub && K=repos/o/n; timeout 60 gh api \"$K/git/matching-refs/heads/main\" --jq '.[].ref'",
    "text-34": "cd sub && K=repos/o/n; gh api $K/git/matching-refs/heads/main",
    "text-35": 'cd sub && K=repos/o/n; gh api "$K/git/matching-refs/heads/main"',
    "text-36": "cd sub && K=repos/o/n && gh api $K/git/matching-refs/heads/main",
    "text-37": 'cd sub && K=repos/o/n && gh api "$K/git/matching-refs/heads/main"',
    "text-38": "cd /srv/x && K=repos/o/n; gh api $K/git/matching-refs/heads/main",
    "text-39": 'cd /srv/x && K=repos/o/n; gh api "$K/git/matching-refs/heads/main"',
    "text-40": "cd . && K=repos/o/n && gh api $K/git/matching-refs/heads/main",
    "text-41": 'cd . && K=repos/o/n && gh api "$K/git/matching-refs/heads/main"',
    "text-42": "cd . && gh api repos/o/n/git/matching-refs/heads/main",
    "text-45": "sleep 240; cd sub && K=repos/o/n; gh api $K/git/matching-refs/heads/main --jq '.[0].object.sha'",
    "text-46": "sleep 240; cd sub && K=repos/o/n; gh api \"$K/git/matching-refs/heads/main\" --jq '.[0].object.sha'",
    "text-47": "cd sub && K=repos/o/n; gh api $K/git/matching-refs/heads/main --jq '.[0].object.sha'",
    "text-48": "cd sub && K=repos/o/n; gh api \"$K/git/matching-refs/heads/main\" --jq '.[0].object.sha'",
    "text-49": "cd sub && S=sc && R=repos/o/n && mkdir -p $S && gh api --allow-escape-sequences $R/tarball/0123abc > $S/file.tgz && tar -xzf $S/file.tgz && D=$(ls -d $S/dir/*/) && echo $D && grep -c x $D/a",
    "text-50": 'cd sub && S=sc && R=repos/o/n && mkdir -p $S && gh api --allow-escape-sequences "$R/tarball/0123abc" > $S/file.tgz && tar -xzf $S/file.tgz && D=$(ls -d $S/dir/*/) && echo $D && grep -c x $D/a',
    "text-51": "cd sub && S=sc && R=repos/o/n && mkdir -p $S && gh api --allow-escape-sequences $R/tarball/0123abc > $S/file.tgz && tar -xzf $S/file.tgz && echo a",
    "text-52": 'cd sub && S=sc && R=repos/o/n && mkdir -p $S && gh api --allow-escape-sequences "$R/tarball/0123abc" > $S/file.tgz && tar -xzf $S/file.tgz && echo a',
    "text-53": "cd sub && S=sc && R=repos/o/n && gh api --allow-escape-sequences $R/tarball/0123abc > $S/file.tgz && tar -xzf $S/file.tgz && D=$(ls -d $S/dir/*/) && echo $D",
    "text-54": 'cd sub && S=sc && R=repos/o/n && gh api --allow-escape-sequences "$R/tarball/0123abc" > $S/file.tgz && tar -xzf $S/file.tgz && D=$(ls -d $S/dir/*/) && echo $D',
    "text-56": "cd sub && for s in 0123abc 4567def; do gh api --allow-escape-sequences \"$R/commits/$s\" --jq '.sha' | cut -c1-220; done",
    "text-57": "cd sub && R=repos/o/n && for s in 0123abc 4567def; do gh api --allow-escape-sequences $R/commits/$s --jq '.sha' | cut -c1-220; done",
    "text-58": "cd sub && R=repos/o/n && for s in 0123abc 4567def; do gh api --allow-escape-sequences \"$R/commits/$s\" --jq '.sha' | cut -c1-220; done",
    "text-59": "cd sub && S=sc && R=repos/o/n && gh api --allow-escape-sequences $R/compare/a...b --jq '.files' > $S/file.json",
    "text-60": "cd sub && S=sc && R=repos/o/n && gh api --allow-escape-sequences \"$R/compare/a...b\" --jq '.files' > $S/file.json",
    "text-61": "sleep 240; cd sub && K=repos/o/n && gh api $K/git/matching-refs/heads/main --jq '.[0].object.sha'",
    "text-62": "sleep 240; cd sub && K=repos/o/n && gh api \"$K/git/matching-refs/heads/main\" --jq '.[0].object.sha'",
    "text-63": "cd sub && R=repos/o/n; gh api $R/actions/runs/7 --jq '.status'; for j in 11 22; do gh api --allow-escape-sequences $R/actions/jobs/$j/logs | grep -c FAIL; done; gh api $R/commits/0123abc --jq '.sha' | cut -c1-9",
    "text-64": 'cd sub && R=repos/o/n; gh api "$R/actions/runs/7" --jq \'.status\'; for j in 11 22; do gh api --allow-escape-sequences "$R/actions/jobs/$j/logs" | grep -c FAIL; done; gh api "$R/commits/0123abc" --jq \'.sha\' | cut -c1-9',
    "text-66": "cd sub && R=repos/o/n; gh api $R/actions/runs/7 --jq '.status'; gh api $R/commits/0123abc --jq '.sha' | cut -c1-9",
    "text-67": "cd sub && R=repos/o/n; gh api \"$R/actions/runs/7\" --jq '.status'; gh api \"$R/commits/0123abc\" --jq '.sha' | cut -c1-9",
    "text-68": "sleep 200; cd sub && R=repos/o/n; gh api $R/compare/a...b --jq '.x' | cut -c1-9; gh api $R/compare/c...d --jq '.x' | awk '{print $1}'; gh api \"$R/actions/runs?head_sha=0123abc\" --jq '.x'",
    "text-69": "cd sub && R=repos/o/n; gh api $R/compare/a...b --jq '.x' | cut -c1-9; gh api $R/compare/c...d --jq '.x' | awk '{print $1}'; gh api \"$R/actions/runs?head_sha=0123abc\" --jq '.x'",
    "text-70": "sleep 200; cd sub && R=repos/o/n; gh api \"$R/compare/a...b\" --jq '.x' | cut -c1-9; gh api \"$R/compare/c...d\" --jq '.x' | awk '{print $1}'; gh api \"$R/actions/runs?head_sha=0123abc\" --jq '.x'",
    "text-71": "sleep 200; cd sub && R=repos/o/n; gh api $R/compare/a...b --jq '.x' | cut -c1-9",
}
_REFUSED = {
    "text-24": "R=o/n; for s in a b; do gh api -X DELETE repos/$R/git/refs/heads/$s; done",
    "text-25": 'R=o/n; for s in a b; do gh api -X DELETE "repos/$R/git/refs/heads/$s"; done',
    "text-26": "cd sub && M=DELETE && gh api -X $M repos/o/n/git/refs/heads/a",
    "text-27": "gh api $(cat opts) repos/o/n/git/refs/heads/a",
    "text-43": "cd sub && K=repos/o/n; gh api -X DELETE $K/git/refs/heads/x",
    "text-44": 'cd sub && K=repos/o/n; gh api -X DELETE "$K/git/refs/heads/x"',
    "text-65": "cd sub && R=repos/o/n; gh api $R/actions/runs/7 --jq '.status'; for j in 11 22; do gh api --allow-escape-sequences -X DELETE $R/git/refs/heads/$j | grep -c FAIL; done; gh api $R/commits/0123abc --jq '.sha' | cut -c1-9",
    "text-72": "sleep 200; cd sub && R=repos/o/n; gh api $R/compare/a...b --jq '.x' | cut -c1-9; gh api $R/compare/c...d --jq '.x' | awk '{print $1}'; gh api \"$R/actions/runs?head_sha=0123abc\" --jq '.x'; gh api -X DELETE $R/git/refs/heads/x",
}


@pytest.mark.parametrize("command", _ALLOWED.values(), ids=_ALLOWED)
def test_a_line_that_only_reads_is_no_delete(command: str) -> None:
    assert names_a_gh_delete(command) is False


@pytest.mark.parametrize("command", _REFUSED.values(), ids=_REFUSED)
def test_no_delete_that_was_refused_is_allowed_now(command: str) -> None:
    assert names_a_gh_delete(command) is True


def test_known_limit_a_bare_name_that_nothing_sets_is_refused() -> None:
    """Text 55: a bare name in the address may hold more than an address."""
    command = "cd sub && for s in 0123abc 4567def; do gh api --allow-escape-sequences $R/commits/$s --jq '.sha' | cut -c1-220; done"
    assert names_a_gh_delete(command) is True
