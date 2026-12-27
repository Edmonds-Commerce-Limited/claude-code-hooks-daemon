"""An unreadable command is a delete only when its text could carry a ref delete (#757, #851)."""

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import names_a_gh_delete

_PROSE = "printf '%s\\n' \"the merge's head sha gh run list\""

_NOT_DELETES = [
    "printf '%s\\n' \"the merge's head sha gh run list\" | cat >/dev/null",
    "printf '%s\\n' \"the merge's head sha gh run list\" | timeout 5 cat",
    "printf '%s\\n' \"the merge's head sha gh run list\" | cat",
    "printf '%s\\n' \"the merge head sha gh run list\" | cat >/dev/null",
    "printf '%s\\n' \"the merge's head sha run list\" | cat >/dev/null",
    'gh issue create --repo o/r --title "the branch\'s restart" --body-file f.md',
    'gh issue close 604 --comment "the play\'s own copy"',
    "gh api -X PATCH repos/a/b/issues/1 -f state=closed",
    "gh api 'repos/o/r/git/trees/abc?recursive=1' --jq "
    "'.truncated, (.tree[] | select(.path | test(\"^src/.*_(linux|windows)(_test)?\\\\.go$\")) | .path)'",
    "gh api repos/o/r/issues --jq '.[] | \"the default branch's name\"' >/dev/null; echo \"it's\"",
    "for p in 1 2; do gh api repos/o/r/pulls/$p --jq '.title' 2>&1; done; echo \"it's\"",
    "gh api repos/o/r/contents/$DIR --jq '.[0:9]' 2>/dev/null; echo \"it's\" | cat > /dev/null",
]

_NOT_DELETES += [
    "gh api -X GET repos/o/r/issues?per_page=5",
    "gh api -XGET repos/o/r/issues --jq .[].title",
    "gh api --method=GET repos/o/r/git/ref[s]/heads/b",
    "gh api repos/o/r/issues -f X=* -X GET",
]

_DOWNLOADS = 'for i in 1 2; do gh run download "$i" -D "out/$i"; done; '

_NOT_DELETES += [
    f"{_DOWNLOADS}find out -name '*.txt' | xargs ls",
    f"{_DOWNLOADS}find out -type f | xargs ls -l",
    f"{_DOWNLOADS}find out -type f -print0 | xargs -0 -r wc -l",
    f"{_DOWNLOADS}find out -type f | xargs -n 1 -P 2 /usr/bin/sha256sum",
    f"{_DOWNLOADS}find out -type f | xargs grep -h 'a b' 2>/dev/null | sort | head -n 5",
    "gh run list; ls out | xargs wc -l",
    "gh run list; ls out | xargs cat | sort -k 2,2 -u | uniq -c | sort -rn | wc -l",
    f"{_DOWNLOADS}find out -type f | xargs -I{{}} cat {{}}",
]

#: A message whose text is written in a heredoc that bash expands.
_SENT = "timeout 25 teamchat reply '$a' --team t <<EOF | cut -c 1-110\n"
_CLOCK = "$(date -u +%T)Z, load $(cut -d' ' -f1-3 /proc/loadavg)"

_NOT_DELETES += [
    f"{_SENT}{_CLOCK}. It's a gh loop beside an xargs, no delete.\nEOF",
    f"teamchat say --to s --team t <<EOF\n{_CLOCK}: gh pr merge 5 --delete-branch\nEOF",
]

_DELETES = [
    f"{_SENT}$(gh api -X DELETE repos/o/r/git/refs/heads/x)\nEOF",
    f"{_SENT}`gh api -X DELETE repos/o/r/git/refs/heads/x`\nEOF",
    f'{_SENT}$(echo "$(gh api -X DELETE repos/o/r/git/refs/heads/x)")\nEOF',
    f"{_SENT}it's $(gh api -X DELETE repos/o/r/git/refs/heads/x)\nEOF",
    f"{_SENT}text\nEOF\ngh api -X DELETE repos/o/r/git/refs/heads/x",
    "teamchat say --team t <<EOF | bash\ngh api -X DELETE repos/o/r/git/refs/heads/x\nEOF",
    "bash <<EOF\ngh api -X DELETE repos/o/r/git/refs/heads/x\nEOF",
    "teamchat() { bash; }\nteamchat say --team t <<EOF\n"
    "gh api -X DELETE repos/o/r/git/refs/heads/x\nEOF",
    "alias teamchat=bash\nteamchat say --team t <<EOF\n"
    "gh api -X DELETE repos/o/r/git/refs/heads/x\nEOF",
    "gh run list; ls d | xargs cat | sh",
    "gh run list; ls d | xargs cat | sort -o x; ./x",
    "gh run list; ls d | xargs cat | sort -uo x; ./x",
    "gh run list; ls d | xargs cat | sort --output=x; ./x",
    "gh run list; ls d | xargs cat | uniq - x; ./x",
    "gh run list; ls d | xargs cat | uniq -c - x; ./x",
    "gh run list; ls d | xargs cat | xargs gh api",
    "gh run list; ls d | xargs cat > x; sh x",
    "gh run list; ls d | xargs cat > x; . ./x",
    "gh run list; ls d | xargs grep -h y | bash",
    "gh run list; { ls d | xargs cat; } | sh",
    "gh run list; $(ls d | xargs cat)",
    'gh run list; eval "$(ls d | xargs cat)"',
    "gh run list; ls d | xargs -I{} {} x",
    "gh run list; ls d | xargs -I ls ls",
    "gh run list; ls d | xargs gh api; ls d | xargs ls",
    f"{_DOWNLOADS}cat args.txt | xargs gh api",
    f"{_DOWNLOADS}cat args.txt | xargs -0 gh",
    f"{_DOWNLOADS}cat args.txt | xargs env gh",
    f"{_DOWNLOADS}cat args.txt | xargs -I{{}} sh -c {{}}",
    f"{_DOWNLOADS}cat args.txt | xargs",
    f"{_DOWNLOADS}cat args.txt | xargs $P",
    f"{_DOWNLOADS}cat args.txt | xargs ./ls",
    f"{_DOWNLOADS}cat args.txt | xargs ls-all",
    f"{_DOWNLOADS}find out | xargs ls; cat args.txt | xargs gh api",
    "gh api -X DELETE repos/o/r/git/refs/heads/x",
    "gh api --method DELETE repos/o/r/git/refs/heads/x",
    "gh pr merge 5 --delete-branch",
    "timeout 5 gh api -X DELETE repos/o/r/git/refs/heads/x",
    "timeout 5 gh api --method DELETE repos/o/r/git/refs/heads/x",
    "timeout 5 gh pr merge 5 --delete-branch",
    "bash -c 'gh api -X DELETE repos/o/r/git/refs/heads/x'",
    "bash -c 'gh pr merge 5 --delete-branch'",
    f"{_PROSE}; gh api -X DELETE repos/o/r/git/refs/heads/x",
    f"{_PROSE}; gh api --method DELETE repos/o/r/git/refs/heads/x",
    f"{_PROSE}; gh pr merge 5 --delete-branch",
    'gh api -X DELETE "repos/o/r/git/refs/heads/$BRANCH"',
    'gh api --method DELETE "repos/o/r/git/refs/heads/$BRANCH"',
    "for b in $BRANCHES; do gh api -X DELETE repos/o/r/git/refs/heads/$b; done",
    "gh pr merge $N --delete-branch",
    # A quoted `-d` flag.
    'gh pr merge 5 "-d"',
    "gh pr merge 5 '-d'",
    'gh pr merge "$N" "-d"',
    # Arguments the guard cannot see.
    "xargs gh api < args.txt",
    "cat args.txt | xargs gh api",
    "xargs -a args.txt gh api",
    "cat cmds.txt | xargs -L1 gh",
    "gh $(cat args.txt)",
    "gh `cat args.txt`",
    # A variable endpoint or method anywhere, and -X inside an option cluster.
    'gh api --hostname github.com "$EP" -iX "$M"',
    'gh api --hostname github.com "$EP"',
    'gh api --hostname github.com repos/o/r/git/refs/heads/x -iX "$M"',
    # A method written as a pattern: the shell fills it in from the files that stand there (#837).
    "gh api -X DEL[E]TE repos/o/r/git/ref[s]/heads/b",
    "gh api -iX D* repos/o/r/git/ref?/heads/b",
    "gh api -XDEL?TE repos/o/r/git/ref[s]/heads/b",
    "gh api --method DEL[E]TE repos/o/r/git/ref[s]/heads/b",
    "gh api --method=DEL[E]TE repos/o/r/git/ref[s]/heads/b",
    # Triggers the earlier doubt path had.
    'gh api -X POST repos/o/r/branches/main/rename -f new_name=x; echo "it\'s"',
    'gh api -X PATCH repos/o/r/git/refs/heads/x -F force=true; echo "it\'s"',
]

_ALIAS_DELETES = [
    "gh mm 5",
    "gh rr",
    'echo "it\'s"; gh mm 5',
    "gh mm 5 > out.txt",
    "gh rr 2>&1",
    "gh sy > o",
    "TOK=x gh rr",
    "env gh rr",
    "timeout 5 gh mm 5",
    "timeout 5 gh rr",
    "bash -c 'gh rr'",
]

_ALIAS_ALLOWS = [
    "gh ok > o",
    "timeout 5 gh ok",
    "gh pr list | cat > o",
    "gh issue list > o",
    "gh api repos/o/r/pulls/1 --jq '.title' > o",
]


@pytest.fixture
def alias_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A gh config directory whose aliases delete a branch."""
    directory = tmp_path / "ghconfig"
    directory.mkdir()
    (directory / "config.yml").write_text(
        "aliases:\n"
        "  mm: pr merge --delete-branch\n"
        "  rr: api -X DELETE repos/o/r/git/refs/heads/x\n"
        "  sy: repo sync -f\n"
        "  ok: pr list\n"
    )
    monkeypatch.setenv("GH_CONFIG_DIR", str(directory))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.mark.parametrize("command", _ALIAS_DELETES)
def test_a_configured_alias_that_deletes_stays_a_delete(command: str, alias_config: None) -> None:
    assert names_a_gh_delete(command) is True


@pytest.mark.parametrize("command", _ALIAS_ALLOWS)
def test_a_harmless_alias_or_builtin_beside_a_redirect_is_no_delete(
    command: str, alias_config: None
) -> None:
    assert names_a_gh_delete(command) is False


@pytest.mark.parametrize("command", _NOT_DELETES)
def test_unreadable_text_without_delete_markers_is_no_delete(command: str) -> None:
    assert names_a_gh_delete(command) is False


@pytest.mark.parametrize("command", _DELETES)
def test_unreadable_text_with_delete_markers_stays_a_delete(command: str) -> None:
    assert names_a_gh_delete(command) is True
