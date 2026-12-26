"""Tests for the shared ``git commit`` command-line tokenising helpers.

Extracted from ``docs_qa_commit_gate`` and ``plan_qa_commit_gate``, which had
copied the identical ~60-line helper table (Plan 00293, release-review
finding): the duplication is how a combined short-flag cluster like ``-am``
went unrecognised as message-taking in BOTH gates at once. ``-am`` falls into
the boolean-flag branch, so the commit MESSAGE is misread as a pathspec — a
``git commit -am "wip docs"`` then diffs against a nonexistent path,
``staged_documents``/the plan-QA staged context comes back empty, and every
STAGED check silently passes on a commit it never actually examined.
"""

from __future__ import annotations

import shlex

import pytest

from claude_code_hooks_daemon.utils import git_commit_parsing
from claude_code_hooks_daemon.utils.git_commit_parsing import (
    MAX_EVAL_NESTING,
    CommitForm,
    command_words,
    commits_working_tree,
    extract_commit_form,
    extract_commit_message,
    extract_commit_pathspecs,
    git_invocations,
    is_git_commit,
    is_shell_resolved,
    read_commit_form,
    simple_commands,
    tokenise_command,
)


class TestTokeniseCommand:
    def test_unparseable_command_returns_empty_list(self) -> None:
        assert tokenise_command("git commit -m 'unterminated") == []

    def test_simple_command_splits_on_whitespace(self) -> None:
        assert tokenise_command("git commit -m hello") == ["git", "commit", "-m", "hello"]


class TestIsGitCommit:
    def test_true_when_commit_follows_git(self) -> None:
        assert is_git_commit(["git", "commit", "-m", "x"]) is True

    def test_false_for_unrelated_command(self) -> None:
        assert is_git_commit(["git", "status"]) is False


class TestExtractCommitMessage:
    def test_dash_m_separate_token(self) -> None:
        assert extract_commit_message(["git", "commit", "-m", "hello"]) == "hello"

    def test_equals_form(self) -> None:
        assert extract_commit_message(["git", "commit", "--message=hello"]) == "hello"

    def test_multiple_dash_m_joined(self) -> None:
        tokens = ["git", "commit", "-m", "title", "-m", "body"]
        assert extract_commit_message(tokens) == "title\n\nbody"

    def test_absent_returns_none(self) -> None:
        assert extract_commit_message(["git", "commit"]) is None

    def test_dash_a_dash_m_separate_flags_unchanged(self) -> None:
        tokens = ["git", "commit", "-a", "-m", "wip"]
        assert extract_commit_message(tokens) == "wip"

    def test_dash_m_path_unchanged(self) -> None:
        tokens = ["git", "commit", "-m", "x", "path.md"]
        assert extract_commit_message(tokens) == "x"

    def test_combined_short_flag_cluster_dash_a_m_consumes_next_token(self) -> None:
        """The bug: `-am "wip"` must read the message, not swallow it as a path."""
        tokens = ["git", "commit", "-am", "wip"]
        assert extract_commit_message(tokens) == "wip"

    def test_cluster_dash_m_a_is_attached_form_not_next_token(self) -> None:
        """`-ma` means message "a" (git's attached-value semantics), and must
        NOT consume the following token the way `-am` does."""
        tokens = ["git", "commit", "-ma", "path.md"]
        assert extract_commit_message(tokens) == "a"

    def test_attached_message_form_dash_m_msg(self) -> None:
        tokens = ["git", "commit", "-mmsg", "path.md"]
        assert extract_commit_message(tokens) == "msg"


class TestExtractCommitPathspecs:
    def test_no_commit_token_returns_empty(self) -> None:
        assert extract_commit_pathspecs("git status") == []

    def test_skips_value_flags(self) -> None:
        assert extract_commit_pathspecs("git commit -m msg CLAUDE/A.md") == ["CLAUDE/A.md"]

    def test_after_separator(self) -> None:
        assert extract_commit_pathspecs("git commit -- CLAUDE/A.md") == ["CLAUDE/A.md"]

    def test_boolean_flag_skipped(self) -> None:
        assert extract_commit_pathspecs("git commit --amend CLAUDE/A.md") == ["CLAUDE/A.md"]

    def test_dash_a_dash_m_separate_flags_unchanged(self) -> None:
        assert extract_commit_pathspecs("git commit -a -m wip") == []

    def test_combined_short_flag_cluster_dash_am_yields_no_pathspecs(self) -> None:
        """The bug: `-am "wip"` must not read the message as a pathspec."""
        assert extract_commit_pathspecs('git commit -am "wip"') == []

    def test_combined_cluster_dash_am_with_trailing_path(self) -> None:
        assert extract_commit_pathspecs("git commit -am wip CLAUDE/A.md") == ["CLAUDE/A.md"]

    def test_cluster_dash_ma_attached_form_only_consumes_own_token(self) -> None:
        """`-ma` carries its value attached ("a"), so the FOLLOWING token is a
        real pathspec, unlike `-am` which consumes it as the message."""
        assert extract_commit_pathspecs("git commit -ma path.md") == ["path.md"]


class TestNoShellSyntaxIsAPathspec:
    """Ledger 00466 N226: a redirection, a heredoc, ``&`` or an option's value
    read as a pathspec made every commit gate judge a path that matches
    nothing, and so judge nothing at all."""

    @pytest.mark.parametrize(
        "command",
        [
            "git commit -m x 2>&1",
            "git commit -m x 2>&1 | bin/echd-capture 20",
            "git commit -m x > /dev/null",
            "git commit -m x>/dev/null",
            "git commit -m x &>log.txt",
            "git commit -m x 2> err.txt",
            "git commit -m x {fd}>log",
            'git commit -m x <<<"body"',
            "git commit -F- <<'EOF'\nbody line\nEOF",
            'git commit -F - <<"EOF"\nIt\'s a body\nEOF',
            "git commit -F- <<-EOF\n\tbody\n\tEOF",
            "git commit -m x &",
            "git commit -m x; git status",
            "git commit -m x && git log",
            "git commit -m x\ngit status",
            "(git commit -m x)",
            "git commit -t tmpl -m x",
            "git commit --template tmpl -m x",
            "git commit --cleanup strip -m x",
            "git commit --trailer 'Co-authored-by: A <a@b>' -m x",
            "git commit --author 'A <a@b>' -m x",
            "git commit --auth 'A <a@b>' -m x",
            "git commit --date now -m x",
            "git commit -C HEAD",
            "git commit -c HEAD",
            "git commit --fixup HEAD",
            "git commit --squash HEAD",
            "git commit --reuse-message HEAD",
            "git commit -S -m x",
            "git commit -Skey -m x",
            "git commit --gpg-sign=key -m x",
        ],
    )
    def test_is_not_read_as_a_pathspec(self, command: str) -> None:
        assert extract_commit_pathspecs(command) == []

    @pytest.mark.parametrize(
        ("command", "expected"),
        [
            ("git commit -m x a.md 2>&1", ["a.md"]),
            ("git commit -m x a.md > out.log", ["a.md"]),
            ("git commit -u a.md -m x", ["a.md"]),
            ("git commit -au -m x a.md", ["a.md"]),
            ("git commit -t tmpl a.md", ["a.md"]),
            ("git commit -F- a.md <<'EOF'\nbody\nEOF", ["a.md"]),
            ("git commit --no-edit a.md", ["a.md"]),
            ("git commit -m x -- -odd.md", ["-odd.md"]),
            ("git commit -m 'a;b' a.md; git status", ["a.md"]),
        ],
    )
    def test_a_real_pathspec_is_kept(self, command: str, expected: list[str]) -> None:
        assert extract_commit_pathspecs(command) == expected

    def test_an_ambiguous_abbreviation_consumes_nothing(self) -> None:
        """``--re`` is reedit-message, reuse-message or reset-author: git refuses it."""
        assert extract_commit_pathspecs("git commit --re a.md") == ["a.md"]


class TestGitInvocations:
    """The shared walker: every ``git`` a command runs, and where."""

    @pytest.mark.parametrize(
        "command",
        [
            "git commit -m x",
            "sudo git commit -m x",
            "command git commit -m x",
            "exec git commit -m x",
            "nice -n 5 git commit -m x",
            "xargs git commit -m x",
            "env -i git commit -m x",
            "env -u X git commit -m x",
            "eval 'git commit -m x'",
            "eval git commit -m x",
            "sh -c 'git commit -m x'",
            "bash -lc 'git commit -m x'",
            "(git commit -m x)",
            "{ git commit -m x; }",
            "/usr/bin/git commit -m x",
            "if true; then git commit -m x; fi",
        ],
    )
    def test_finds_the_commit(self, command: str) -> None:
        assert [run.subcommand for run in git_invocations(command)] == ["commit"]

    def test_echo_mentioning_a_commit_runs_none(self) -> None:
        assert git_invocations("echo 'git commit -m x'") == []

    @pytest.mark.parametrize(
        ("command", "directory"),
        [
            ("cd sub && git commit -m x", ("sub",)),
            ("cd -P sub && git commit -m x", ("sub",)),
            ("cd -- sub && git commit -m x", ("sub",)),
            ("cd && git commit -m x", ("~",)),
            ("cd - && git commit -m x", (None,)),
            ("cd a b && git commit -m x", (None,)),
            ("popd && git commit -m x", (None,)),
            ('cd "$WT" && git commit -m x', ("$WT",)),
            ("(cd sub && git commit -m x)", ("sub",)),
            ("(cd sub); git commit -m x", ()),
            ("sh -c 'cd sub && git commit -m x'", ("sub",)),
            ("cd a; cd b; git commit -m x", ("a", "b")),
        ],
    )
    def test_records_the_directory(self, command: str, directory: tuple[str | None, ...]) -> None:
        (run,) = git_invocations(command)
        assert run.directory == directory

    def test_records_global_options_and_assignments(self) -> None:
        (run,) = git_invocations("GIT_INDEX_FILE=i git -C wt --no-pager commit -m x 2>&1")
        assert run.global_options == ("-C", "wt", "--no-pager")
        assert run.assignments == ("GIT_INDEX_FILE=i",)
        assert run.arguments == ("-m", "x")


class TestCommitForm:
    """Ledger 00474 N245: which tree a commit records is decided by its form."""

    @pytest.mark.parametrize(
        ("command", "pathspecs", "include"),
        [
            ("git commit -m x", (), False),
            ("git commit -m x a.py b.py", ("a.py", "b.py"), False),
            ("git commit -m x --only a.py", ("a.py",), False),
            ("git commit -m x -i a.py", ("a.py",), True),
            ("git commit -m x --include a.py", ("a.py",), True),
            ("git commit --inc -m x a.py", ("a.py",), True),
            ("git commit -im x a.py", ("a.py",), True),
            ("git commit -m x -- a.py", ("a.py",), False),
            ("git commit -m x -i -- a.py", ("a.py",), True),
            ("git -C /r commit -m x -i a.py", ("a.py",), True),
        ],
    )
    def test_reads_pathspecs_and_include(
        self, command: str, pathspecs: tuple[str, ...], include: bool
    ) -> None:
        form = extract_commit_form(command)

        assert form.pathspecs == pathspecs
        assert form.include is include
        assert form.pathspec_from_file is False

    @pytest.mark.parametrize(
        "command",
        [
            "git commit -m 'about the -i flag'",
            "git commit -m 'about --include' a.py",
            "git commit --message=--include a.py",
            "git commit -m x -- -i",
            "git commit -mi a.py",
        ],
    )
    def test_an_include_flag_inside_a_value_or_after_the_separator_is_not_one(
        self, command: str
    ) -> None:
        assert extract_commit_form(command).include is False

    @pytest.mark.parametrize(
        "command",
        [
            "git commit -m x --pathspec-from-file=list.txt",
            "git commit -m x --pathspec-from-file list.txt",
        ],
    )
    def test_a_pathspec_file_is_flagged_since_its_paths_cannot_be_read(self, command: str) -> None:
        form = extract_commit_form(command)

        assert form.pathspec_from_file is True
        assert form.pathspecs == ()

    def test_no_commit_in_the_command_is_the_bare_form(self) -> None:
        assert extract_commit_form("git status") == CommitForm()


class TestCommitsWorkingTree:
    """Does this ``git commit`` record the WORKING TREE rather than the index?

    Promoted here from ``sensitive_content`` (Plan 00412 class 2a) because a
    second caller now needs it, and this module's own docstring records what
    copying such a helper cost the last time: an identical bug in two gates at
    once. A third copy of short-flag cluster parsing is that bug's next
    instalment.

    Load-bearing rather than cosmetic for the caller that prompted the move. A
    guard-config commit gate that reads only the INDEX sees nothing when the
    config is edited and committed with ``-a`` -- which is precisely the route
    class 2 is about.

    Takes the options AFTER the subcommand, not the whole command: callers
    locate ``commit`` with the rigorous ``git_subcommand_index`` (which handles
    ``git -C path commit``), and taking the full token list here would tempt a
    caller into a weaker locator.
    """

    def test_bare_commit_records_the_index(self) -> None:
        assert commits_working_tree(["-m", "msg"]) is False

    def test_short_all_flag(self) -> None:
        assert commits_working_tree(["-a", "-m", "msg"]) is True

    def test_long_all_flag(self) -> None:
        assert commits_working_tree(["--all", "-m", "msg"]) is True

    def test_cluster_carrying_all_before_the_value_letter(self) -> None:
        assert commits_working_tree(["-am", "msg"]) is True

    def test_a_inside_an_attached_value_is_not_the_all_flag(self) -> None:
        """`-ma` is a message whose attached value is "a" -- no ``-a`` flag.

        The cluster ends at the first value-taking letter; reading straight
        through the token instead mines the MESSAGE for flags.
        """
        assert commits_working_tree(["-ma", "path.md"]) is False

    def test_the_letter_a_in_a_quoted_message_is_not_a_flag(self) -> None:
        """The defect this parsing exists to prevent, at the helper level.

        ``git commit -m 'fix the -a flag handling'`` must not be read as
        committing the working tree: doing so diffed the whole dirty tree and
        let an UNSTAGED file deny a commit that never included it.
        """
        assert commits_working_tree(["-m", "fix the -a flag handling"]) is False

    def test_all_after_the_end_of_options_separator_is_a_pathspec(self) -> None:
        """After ``--`` every token is an operand, including one spelled `-a`."""
        assert commits_working_tree(["-m", "msg", "--", "-a"]) is False

    def test_a_long_flags_value_is_not_scanned_for_flags(self) -> None:
        assert commits_working_tree(["--author", "-a", "-m", "msg"]) is False

    def test_a_trailer_value_is_not_scanned_for_flags(self) -> None:
        """``--trailer`` and ``--pathspec-from-file`` take separate values too.

        Both were in the handler's long-flag set and absent from the one this
        function first used -- so a trailer value beginning with a dash was
        walked as options and its leading ``a`` read as ``--all``.
        """
        assert commits_working_tree(["--trailer", "-ack: someone", "-m", "msg"]) is False

    def test_a_pathspec_from_file_value_is_not_scanned_for_flags(self) -> None:
        assert commits_working_tree(["--pathspec-from-file", "-argh.txt"]) is False

    def test_untracked_files_flag_does_not_swallow_a_following_all(self) -> None:
        """``-u`` takes an OPTIONAL value, so ``-a`` after it is a real flag.

        ``VALUE_FLAGS`` lists ``-u`` because the pathspec reader must not file
        its value as a path, but that set does not distinguish required from
        optional values. Reusing it here consumed the next token and lost an
        ``-a`` -- a commit recording the working tree read as recording the
        index, which is the wrong direction for a guard.
        """
        assert commits_working_tree(["-u", "-a", "-m", "msg"]) is True

    def test_no_options_at_all(self) -> None:
        assert commits_working_tree([]) is False

    def test_template_flags_attached_value_is_not_the_all_flag(self) -> None:
        """`-ta` is ``--template a``, not ``-t -a``.

        ``-t`` takes a REQUIRED value, so the ``a`` after it is the template
        path. This is the divergence that made the promotion worth doing
        carefully: the shared module's value-letter set did not carry ``t``,
        so a straight lift would have read an ``-a`` flag here that the
        handler's own copy correctly did not.
        """
        assert commits_working_tree(["-ta", "path.md"]) is False

    def test_template_flag_consumes_its_separate_value(self) -> None:
        assert commits_working_tree(["-t", "-a", "-m", "msg"]) is False

    def test_gpg_sign_does_not_consume_the_following_token(self) -> None:
        """``-S`` takes an OPTIONAL value, so the next token is NOT its value.

        Treating it like a required-value flag would swallow the following
        token -- and if that token were ``-a``, the commit would be read as
        recording the index when it records the working tree.
        """
        assert commits_working_tree(["-S", "-a", "-m", "msg"]) is True

    def test_gpg_sign_with_an_attached_key_still_ends_the_cluster(self) -> None:
        """The key id deliberately CONTAINS an ``a``.

        A key id without one passes whether or not the cluster is terminated
        correctly, so it proves nothing -- the first version of this test used
        ``keyid`` and was green against an implementation that scans the whole
        token.
        """
        assert commits_working_tree(["-Skeya", "-m", "msg"]) is False


class TestReadCommitFormCertainty:
    """A pathspec view may be trusted only for the plain shape a careless agent types."""

    @pytest.mark.parametrize(
        "command",
        [
            "git commit -m x a.txt",
            "git commit -m x a.txt b.txt && git push",
            "git commit -m x -- a.txt",
            "git commit -m x",
        ],
    )
    def test_one_plain_commit_is_certain(self, command: str) -> None:
        assert read_commit_form(command).certain is True

    @pytest.mark.parametrize(
        "command",
        [
            "cd sub && git commit -m x a.txt",
            "pushd sub && git commit -m x a.txt",
            "(cd sub; git commit -m x a.txt)",
            "git -C sub commit -m x a.txt",
            "git --git-dir=other/.git commit -m x a.txt",
            "git --work-tree other commit -m x a.txt",
            "GIT_DIR=other/.git git commit -m x a.txt",
            "git commit -m x a.txt && git commit -m y",
            "git commit -m x a.txt $F",
            "git commit -m x a.txt $(echo b.txt)",
            "git commit -m x a.txt `echo b.txt`",
            "git commit -m x {a,b}.txt",
            "git commit -m x ~/a.txt",
        ],
    )
    def test_any_other_shape_is_not_certain(self, command: str) -> None:
        assert read_commit_form(command).certain is False

    def test_a_subshell_cd_that_has_ended_does_not_move_a_later_commit(self) -> None:
        assert read_commit_form("(cd sub; ls); git commit -m x a.txt").certain is True

    def test_the_form_is_the_first_commits(self) -> None:
        assert read_commit_form("git commit -m x --include a.txt").form.include is True


class TestEveryCommitOfACommandIsRead:
    """Ledger 00474 N307: each ``git commit`` has its own form, moves and ``-a``."""

    def test_each_commit_has_its_own_form(self) -> None:
        reading = read_commit_form("git commit -m a x.txt; git commit -m b --include y.txt")

        assert [run.form.pathspecs for run in reading.runs] == [("x.txt",), ("y.txt",)]
        assert [run.form.include for run in reading.runs] == [False, True]

    def test_the_combined_form_names_every_pathspec_once(self) -> None:
        reading = read_commit_form(
            "git commit -m a x.txt y.txt; git commit -m b y.txt --pathspec-from-file=list"
        )

        assert reading.form.pathspecs == ("x.txt", "y.txt")
        assert reading.form.include is False
        assert reading.form.pathspec_from_file is True
        assert reading.certain is False

    def test_a_bare_commit_followed_by_a_pathspec_commit_is_not_certain(self) -> None:
        reading = read_commit_form("git commit -m a && git commit -m b y.txt")

        assert reading.form.pathspecs == ("y.txt",)
        assert reading.certain is False

    def test_two_bare_commits_are_certain(self) -> None:
        assert read_commit_form("git commit -m a; git commit -m b").certain is True

    def test_any_commit_with_a_flag_commits_the_working_tree(self) -> None:
        assert read_commit_form("git commit -m a x.txt; git commit -a -m b").commits_all is True
        assert read_commit_form("git commit -m a x.txt; git commit -m b").commits_all is False

    def test_a_commit_carries_the_moves_it_runs_after(self) -> None:
        reading = read_commit_form(
            "cd sub && git commit -m a x.txt; cd .. && git commit -m b y.txt"
        )

        assert [run.moves for run in reading.runs] == [("sub",), ("sub", "..")]

    def test_the_moves_that_may_not_take_effect_are_the_leading_cd_chain(self) -> None:
        reading = read_commit_form("cd sub || cd x; git -C d commit -m a f.txt")

        (run,) = reading.runs
        assert run.moves == ("sub", "x", "d")
        assert run.optional_moves == 2

    def test_a_certain_move_has_no_optional_moves(self) -> None:
        (run,) = read_commit_form("cd sub && git commit -m a f.txt").runs

        assert run.optional_moves == 0

    def test_a_command_with_no_commit_has_no_runs(self) -> None:
        assert read_commit_form("git status").runs == ()


class TestTheAddsBeforeTheLastCommitAreRead:
    """Ledger 00474 N246: what an add stages is part of what the commit records."""

    def test_an_add_before_the_commit_is_a_staging(self) -> None:
        reading = read_commit_form("git add -f leak.txt && git commit -m x")

        (staging,) = reading.stagings
        assert staging.arguments == ("-f", "leak.txt")

    def test_an_add_after_the_last_commit_is_not(self) -> None:
        assert read_commit_form("git commit -m x; git add leak.txt").stagings == ()

    def test_an_add_between_two_commits_is(self) -> None:
        reading = read_commit_form("git commit -m a; git add a.txt; git commit -m b")

        assert [staging.arguments for staging in reading.stagings] == [("a.txt",)]

    def test_an_add_carries_the_moves_it_runs_after(self) -> None:
        reading = read_commit_form("cd sub; git add leak.txt; git commit -m x")

        (staging,) = reading.stagings
        assert staging.moves == ("sub",)
        assert staging.optional_moves == 1

    def test_gits_other_name_for_add_is_an_add(self) -> None:
        """``git stage`` is a synonym git documents for ``git add``."""
        (staging,) = read_commit_form("git stage -f leak.txt && git commit -m x").stagings
        assert staging.subcommand == "add"
        assert staging.arguments == ("-f", "leak.txt")

    def test_a_command_with_no_commit_has_no_stagings(self) -> None:
        assert read_commit_form("git add leak.txt").stagings == ()


class TestShellResolvedWords:
    @pytest.mark.parametrize("word", ["$F", "a$(b)", "`x`", "{a,b}", "~/x"])
    def test_a_word_the_shell_builds_is_resolved(self, word: str) -> None:
        assert is_shell_resolved(word) is True

    @pytest.mark.parametrize("word", ["a.txt", "dir/*.py", "-f"])
    def test_a_literal_word_is_not(self, word: str) -> None:
        assert is_shell_resolved(word) is False


class TestCommentsEndAtTheirOwnLine:
    """A `#` comment ends at its newline; `#` inside a word is not a comment."""

    def test_a_trailing_comment_does_not_hide_the_next_line(self) -> None:
        form = read_commit_form("git add new.txt  # stage it\ngit commit -m x")
        assert len(form.runs) == 1
        assert [staging.arguments for staging in form.stagings] == [("new.txt",)]

    def test_a_leading_comment_line_does_not_hide_the_commit(self) -> None:
        form = read_commit_form("# commit the fix\ngit commit -m x -- a.py")
        assert len(form.runs) == 1
        assert form.form.pathspecs == ("a.py",)

    def test_every_forced_delete_after_a_comment_is_seen(self) -> None:
        command = "git branch -D a  # merged\ngit branch -D b"
        assert [g.arguments for g in git_invocations(command)] == [("-D", "a"), ("-D", "b")]

    def test_a_hash_inside_a_word_is_kept(self) -> None:
        seen = [g.arguments for g in git_invocations("git push origin x#y")]
        assert seen == [("origin", "x#y")]


class TestEvalNestingIsCapped:
    """A string run by ``eval``/``sh -c`` is inlined only to a fixed nesting depth."""

    def test_nesting_within_the_cap_is_inlined(self) -> None:
        steps = simple_commands("eval " * MAX_EVAL_NESTING + "true")
        assert [step.words for step in steps] == [("true",)]

    def test_nesting_past_the_cap_is_kept_as_one_ordinary_command(self) -> None:
        steps = simple_commands("eval " * (MAX_EVAL_NESTING + 2) + "true")
        assert [step.words for step in steps] == [("eval", "eval", "true")]

    def test_git_inside_nesting_within_the_cap_is_still_found(self) -> None:
        command = "eval " * MAX_EVAL_NESTING + "git commit -m x"
        assert [run.subcommand for run in git_invocations(command)] == ["commit"]

    def test_sh_c_nesting_past_the_cap_is_not_inlined(self) -> None:
        command = "true"
        for _ in range(MAX_EVAL_NESTING + 1):
            command = "sh -c " + shlex.quote(command)
        steps = simple_commands(command)
        assert len(steps) == 1
        assert steps[0].words[:2] == ("sh", "-c")

    def test_nesting_work_grows_linearly_not_quadratically(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        lexed = 0
        original = git_commit_parsing.command_words

        def counting(text: str) -> list[str]:
            nonlocal lexed
            words = original(text)
            lexed += len(words)
            return words

        monkeypatch.setattr(git_commit_parsing, "command_words", counting)
        simple_commands("eval " * 20 + "true")
        shallow = lexed
        lexed = 0
        simple_commands("eval " * 160 + "true")
        assert lexed < shallow * 10


class TestSimpleCommandsKeepTheirFileRedirections:
    """A command's `> file` is kept with the directory it runs in (ledger N403)."""

    @pytest.mark.parametrize(
        ("command", "expected"),
        [
            ("echo x > out", ((">", "out"),)),
            ("echo x >> log", ((">>", "log"),)),
            ("echo x 2> err", ((">", "err"),)),
            ("echo x &> all", (("&>", "all"),)),
            ("echo x >& all", ((">&", "all"),)),
            ("echo x >| out", ((">|", "out"),)),
            ('echo x > "a b"', ((">", "a b"),)),
        ],
    )
    def test_a_file_writing_redirection_is_kept(
        self, command: str, expected: tuple[tuple[str, str], ...]
    ) -> None:
        (step,) = simple_commands(command)
        assert step.redirects == expected

    @pytest.mark.parametrize(
        "command", ["echo hi > >(cat)", "echo hi > >(cat -n) && ls", "cat < <(ls)"]
    )
    def test_a_process_substitution_is_not_a_file_target(self, command: str) -> None:
        assert all(step.redirects == () for step in simple_commands(command))

    @pytest.mark.parametrize(
        "command", ["echo x 2>&1", "echo x >&2", "echo x >&-", "echo x < in", "echo x"]
    )
    def test_anything_else_is_not(self, command: str) -> None:
        (step,) = simple_commands(command)
        assert step.redirects == ()

    @pytest.mark.parametrize(
        "command",
        [
            "{ cd /tmp && make; } > x",
            "if true; then cd /tmp && make; fi > x",
            "while false; do cd /tmp; done > x",
        ],
    )
    def test_a_group_redirect_keeps_the_directory_before_the_group(self, command: str) -> None:
        closer = simple_commands(command)[-1]
        assert closer.redirects == ((">", "x"),)
        assert closer.directory == ()

    @pytest.mark.parametrize(
        "command",
        [
            "for i in 1; do cd /tmp; { true; } done > x",
            "if true; then cd /tmp; { true; } fi > x",
        ],
    )
    def test_a_combined_closer_pops_one_group_per_closer_word(self, command: str) -> None:
        closer = simple_commands(command)[-1]
        assert closer.redirects == ((">", "x"),)
        assert closer.directory == ()

    def test_the_stack_stays_balanced_after_a_combined_closer(self) -> None:
        last = simple_commands("{ { true; } } > a; cd /tmp; { true; } > b")[-1]
        assert last.redirects == ((">", "b"),)
        assert last.directory == ("/tmp",)

    def test_the_directory_after_a_group_still_carries_the_cd(self) -> None:
        last = simple_commands("{ cd /tmp; }; echo x > y")[-1]
        assert last.directory == ("/tmp",)

    @pytest.mark.parametrize(
        ("command", "expected"),
        [
            ("case x in x) cd /tmp;; esac > x", ()),
            ("case x in a|b) cd /tmp;; esac > x", ()),
            ("case x in a) cd /tmp;& b) true;; esac > x", ()),
            ("case x in a) cd /tmp;;& b) true;; esac > x", ()),
            ("( cd sub && case x in a) true;; esac > x )", ("sub",)),
            ("x=$(case y in y) cd /tmp;; esac > z)", ()),
        ],
    )
    def test_a_case_redirect_is_read_where_the_case_opened(
        self, command: str, expected: tuple[str, ...]
    ) -> None:
        closer = [s for s in simple_commands(command) if s.redirects][-1]
        assert closer.directory == expected

    def test_a_case_in_a_command_substitution_keeps_the_directory_after_it(self) -> None:
        last = simple_commands("cd sub && x=$(case y in y) true;; esac); echo x > y")[-1]
        assert last.directory == ("sub",)

    def test_a_pipe_in_a_case_pattern_does_not_lose_the_directory(self) -> None:
        last = simple_commands("cd /tmp && case x in a|b) true;; esac; echo x > y")[-1]
        assert last.directory == ("/tmp",)

    @pytest.mark.parametrize(
        "command",
        [
            "arr=()\n{ cd /tmp; ls; }\necho x > out.txt",
            "arr=()\n{ cd /tmp; }\necho x > x",
            "arr=(); { cd /tmp; }; echo x > x",
            "arr=(); { cd /tmp; }\necho x > x",
            "$f() { cd /tmp; }; echo x > x",
            "'f=x'() { cd /tmp; }; echo x > x",
        ],
    )
    def test_a_non_function_word_before_empty_parens_is_not_a_definition(
        self, command: str
    ) -> None:
        assert simple_commands(command)[-1].directory == ("/tmp",)

    def test_a_definition_does_not_leak_to_a_later_group(self) -> None:
        last = simple_commands("f() { true; }; { cd /tmp; }; echo x > x")[-1]
        assert last.directory == ("/tmp",)

    def test_a_function_keyword_body_that_opens_a_group_keeps_its_frames(self) -> None:
        last = simple_commands("function f { if true; then cd /tmp; fi; }; echo x > x")[-1]
        assert last.directory == ()

    def test_a_called_function_keyword_body_that_opens_a_group_still_moves(self) -> None:
        last = simple_commands("function f { if true; then cd /tmp; fi; }; f; echo x > x")[-1]
        assert last.directory == ("/tmp",)

    @pytest.mark.parametrize(
        "command",
        [
            "ls | { cd /tmp; cat > y; }",
            "true | { cd /tmp; echo x > y; }",
            "true | { cd /tmp && echo x > y; }",
            "true | { cd /tmp\necho x > y\n}",
            "true |(cd /tmp; echo x > y)",
            "true | (cd /tmp; echo x > y)",
            "true | { cd /tmp; echo a | cat; echo x > y; }",
            "true | { cd /tmp; { true; }; echo x > y; }",
            "true | { cd /tmp; (true); echo x > y; }",
            "true | if true; then cd /tmp; echo x > y; fi",
            "true | while true; do cd /tmp; echo x > y; done",
        ],
    )
    def test_a_cd_inside_a_compound_last_stage_is_in_effect_within_it(self, command: str) -> None:
        step = [s for s in simple_commands(command) if s.redirects][-1]
        assert "/tmp" in step.directory

    @pytest.mark.parametrize(
        "command",
        [
            "x | cd /tmp && echo x > y",
            "x | cd /tmp; echo x > y",
            "x | cd /tmp\necho x > y",
            "x | y | cd /tmp && echo x > y",
            "x |& cd /tmp && echo x > y",
            "x | { cd /tmp; }; echo x > y",
            "x | { cd /tmp && true; } && echo x > y",
            "x |(cd /tmp); echo x > y",
            "x | if true; then cd /tmp; fi; echo x > y",
            "x | { y | cd /tmp; }; echo x > y",
        ],
    )
    def test_a_cd_in_the_last_stage_ends_with_the_pipeline(self, command: str) -> None:
        step = [s for s in simple_commands(command) if s.redirects][-1]
        assert step.directory == ()

    @pytest.mark.parametrize(
        "command",
        [
            "case a in a|b) cd /tmp; echo x > y;; esac",
            "case a in b) true;; a|b) cd /tmp; echo x > y;; esac",
            "true | case a in a|b) cd /tmp; echo x > y;; esac",
        ],
    )
    def test_a_case_pattern_bar_is_not_a_pipeline(self, command: str) -> None:
        step = [s for s in simple_commands(command) if s.redirects][-1]
        assert "/tmp" in step.directory

    @pytest.mark.parametrize(
        "command",
        [
            "(cd src && ls | cat)&& echo x > ../y",
            "(cd src && ls | cat) && echo x > ../y",
            "(cd src; git status | cat); echo x > ../y",
            "(cd src; git status | cat);echo x > ../y",
            "echo $(cd src && ls | wc -l) > ../y",
            "{ cd src && ls | cat; } > ../y",
        ],
    )
    def test_a_pipeline_inside_a_subshell_does_not_replace_the_subshells_restore(
        self, command: str
    ) -> None:
        step = [s for s in simple_commands(command) if s.redirects][-1]
        assert step.directory == ()

    def test_a_pipeline_inside_a_subshell_keeps_the_directory_before_it(self) -> None:
        last = simple_commands("cd /tmp && (cd /workspace && git status | cat) && echo x > y")[-1]
        assert last.directory == ("/tmp",)

    def test_a_subshell_pipeline_leaves_the_commit_where_it_began(self) -> None:
        assert [
            i.directory for i in git_invocations("(cd sub && git log | cat)&& git commit -m x")
        ][-1] == ()
        assert [
            i.directory for i in git_invocations("(cd sub && git log | cat) && git commit -m x")
        ][-1] == ()

    def test_a_subshell_pipeline_inside_a_cd_keeps_that_cd(self) -> None:
        *_, commit = git_invocations("cd sub && (cd .. && git log | cat) && git commit -m x")
        assert commit.directory == ("sub",)

    def test_a_pipeline_after_a_cd_restores_that_directory(self) -> None:
        last = simple_commands("cd sub && x | cd /tmp && echo x > y")[-1]
        assert last.directory == ("sub",)

    def test_a_last_stage_cd_in_a_group_ends_at_the_pipeline_in_that_group(self) -> None:
        last = simple_commands("{ x | cd /tmp; echo a > b; }; echo x > y")[-1]
        assert last.directory == ()

    def test_a_cd_in_a_last_stage_still_moves_a_git_commit_inside_its_group(self) -> None:
        (invocation,) = git_invocations("echo hi | { cd sub && git commit -m x; }")
        assert invocation.directory == ("sub",)
        assert invocation.moves_certain is False

    @pytest.mark.parametrize(
        "command",
        [
            "f() { cd /tmp; }; g=f; $g; echo x > x",
            "f() { cd /tmp; }; ${g}; echo x > x",
            'f() { cd /tmp; }; "$@"; echo x > x',
            'f() { cd /tmp; }; "$1"; echo x > x',
            "f() { cd /tmp; }; FOO=1 $g; echo x > x",
            "f() { cd /tmp; }; true && $g; echo x > x",
            "function f { cd /tmp; }; $g; echo x > x",
        ],
    )
    def test_a_function_called_through_an_expansion_may_have_moved(self, command: str) -> None:
        last = simple_commands(command)[-1]
        assert last.directory == ("/tmp",)
        assert last.moves_certain is False

    @pytest.mark.parametrize(
        "command",
        [
            "f() { cd /tmp; }; echo $g; echo x > x",
            'f() { cd /tmp; }; echo "$@"; echo x > x',
            "f() { cd /tmp; }; g=$h; echo x > x",
            "f() { cd /tmp; }; echo x > x",
        ],
    )
    def test_an_expansion_that_is_not_a_command_word_is_not_a_call(self, command: str) -> None:
        assert simple_commands(command)[-1].directory == ()

    def test_an_and_if_pipeline_keeps_the_directory_before_it(self) -> None:
        last = simple_commands("cd sub && a |& b && echo x > y")[-1]
        assert last.directory == ("sub",)

    def test_a_case_pattern_paren_does_not_close_the_enclosing_subshell(self) -> None:
        last = simple_commands("(cd /tmp && case x in a) true;; esac; echo x > y)")[-1]
        assert last.directory == ("/tmp",)

    def test_the_cd_a_case_reached_still_carries_on(self) -> None:
        last = simple_commands("case x in x) cd /tmp;; esac; echo x > y")[-1]
        assert last.directory == ("/tmp",)

    @pytest.mark.parametrize(
        "command",
        ["{ cd /tmp; } | cat > x", "( cd /tmp ) | cat > x", "cd /tmp | cat > x"],
    )
    def test_a_pipeline_stage_does_not_carry_its_cd_to_the_next(self, command: str) -> None:
        last = simple_commands(command)[-1]
        assert last.redirects == ((">", "x"),)
        assert last.directory == ()

    def test_a_pipeline_stage_keeps_the_directory_it_started_in(self) -> None:
        last = simple_commands("cd /tmp && { cd sub; } | cat > x")[-1]
        assert last.directory == ("/tmp",)

    def test_a_pipeline_does_not_carry_a_cd_past_its_end(self) -> None:
        last = simple_commands("{ cd /tmp; } | cat; echo x > y")[-1]
        assert last.directory == ()

    @pytest.mark.parametrize(
        "command",
        [
            "f() { cd /tmp; }; echo x > x",
            "f () { cd /tmp; }; echo x > x",
            "function f { cd /tmp; }; echo x > x",
            "function f() { cd /tmp; }; echo x > x",
        ],
    )
    def test_a_function_definition_does_not_run_its_cd(self, command: str) -> None:
        last = simple_commands(command)[-1]
        assert last.redirects == ((">", "x"),)
        assert last.directory == ()

    @pytest.mark.parametrize(
        "command", ["f() { cd /tmp; }; f; echo x > x", "f() { cd /tmp; }; g && f; echo x > x"]
    )
    def test_a_function_that_is_called_keeps_its_cd(self, command: str) -> None:
        assert simple_commands(command)[-1].directory == ("/tmp",)

    def test_each_command_keeps_its_own(self) -> None:
        first, second = simple_commands("cd sub && echo x > ../x")
        assert first.redirects == ()
        assert second.redirects == ((">", "../x"),)
        assert second.directory == ("sub",)


class TestAStagingRunsStdinIsFedOnlyByItsOwnInput:
    """``stdin_fed`` is a real input redirect, heredoc or here-string on the run's own
    segment, or a pipe into it (ledger 00474 N414 item 3)."""

    @pytest.mark.parametrize(
        "command",
        [
            "git update-index --index-info < entries.txt && git commit -m x",
            "git update-index --index-info <<EOF\nEOF\ngit commit -m x",
            "git update-index --index-info <<< 'x' && git commit -m x",
            "git update-index --index-info 0< entries.txt && git commit -m x",
            "git update-index --index-info < <(cat e) && git commit -m x",
            "printf '' | git update-index --index-info && git commit -m x",
        ],
    )
    def test_a_real_input_feed_is_fed(self, command: str) -> None:
        (staging,) = read_commit_form(command).stagings
        assert staging.stdin_fed is True

    @pytest.mark.parametrize(
        "command",
        [
            "git update-index --index-info && git commit -m 'a < b'",
            "git update-index --index-info && git commit -m 'a <<< b'",
            "git update-index --index-info && git commit -m x < in.txt",
            "cat < in.txt; git update-index --index-info && git commit -m x",
            "git update-index --index-info; wc -l <<< x; git commit -m x",
            "git update-index --index-info > out.txt && git commit -m x",
            "git update-index --index-info 2>&1 && git commit -m x",
        ],
    )
    def test_text_and_other_commands_inputs_do_not_feed_it(self, command: str) -> None:
        (staging,) = read_commit_form(command).stagings
        assert staging.stdin_fed is False


class TestCompoundBodiesFollowACertainCd:
    """GitHub #195: the opt-in reading of a body no `cd` of its own has moved."""

    @pytest.mark.parametrize(
        "command",
        [
            "cd sub && for x in a; do echo hi > ../x; done",
            "cd sub && if true; then echo hi > ../x; fi",
            "cd sub && ( echo hi > ../x )",
        ],
    )
    def test_the_body_is_certain_only_when_asked(self, command: str) -> None:
        default = [s for s in git_commit_parsing.simple_commands(command) if s.redirects]
        opted_in = [
            s
            for s in git_commit_parsing.simple_commands(command, bodies_follow_cd=True)
            if s.redirects
        ]
        assert [s.moves_certain for s in default] == [False]
        assert [s.moves_certain for s in opted_in] == [True]

    def test_a_cd_inside_the_body_keeps_the_doubt(self) -> None:
        command = "cd sub && for x in a; do cd ..; echo hi > y; done"
        steps = git_commit_parsing.simple_commands(command, bodies_follow_cd=True)
        assert [s.moves_certain for s in steps if s.redirects] == [False]


class TestTheInputOfAShell:
    """The text a shell reads as its input is read as commands, where the shell runs."""

    def test_it_runs_where_the_shell_does(self) -> None:
        runs = git_invocations("cd sub && bash <<'EOF'\ncd deep && git commit -m x\nEOF\ngit push")
        assert [(run.subcommand, run.directory) for run in runs] == [
            ("commit", ("sub", "deep")),
            ("push", ("sub",)),
        ]

    def test_a_message_that_names_a_shell_is_a_message(self) -> None:
        runs = git_invocations("git commit -m bash -F - <<'EOF'\ngit push\nEOF")
        assert [run.subcommand for run in runs] == ["commit"]

    @pytest.mark.parametrize(
        "reader", ["cat", "bash s.sh", "bash -c cat", "grep bash", "ssh h bash"]
    )
    def test_the_input_of_another_program_runs_nothing(self, reader: str) -> None:
        assert git_invocations(f"{reader} <<'EOF'\ngit commit -m x\nEOF") == []

    def test_text_no_shell_can_split_keeps_the_line_as_it_was(self) -> None:
        line = "bash <<'EOF' && echo it's\ngit commit -m x\nEOF"
        assert git_commit_parsing._words_with_shell_input(line) == command_words(line)

    def test_the_words_of_the_line_do_not_hold_it(self) -> None:
        assert "git" not in command_words("bash <<'EOF'\ngit commit -m x\nEOF")


@pytest.mark.parametrize(
    ("command", "certain"),
    [
        ("cd sub || exit 1; git push", True),
        ("cd sub || exit\ngit push", True),
        ("true && cd sub || exit 1; ls; ls | cat; git push", True),
        ("(cd sub || exit 1; git push)", True),
        ("cd sub || exit 1; for f in a; do ls; done; git push", True),
        ("cd sub || exit 1; cd deep && git push", True),
        ("cd sub || exit 1; cd deep; git push", False),
        ("cd sub || exit 1 & git push", False),
        ("cd sub || exit 1 | cat; git push", False),
        ("cd sub || echo exit; git push", False),
        ("cd sub || ls || exit 1; git push", False),
        ("! cd sub || exit 1; git push", False),
        ("false || cd sub || exit 1; git push", False),
        ("if x; then cd sub || exit 1; fi; git push", False),
        ("case x in a) cd sub || exit 1; ls;; b) git push;; esac", False),
        ("(cd sub || exit 1; ls); cd sub; git push", False),
        ("cd sub; git push", False),
    ],
)
def test_a_move_the_line_ends_without_is_certain(command: str, certain: bool) -> None:
    [run] = git_invocations(command)
    assert run.directory[:1] == ("sub",)
    assert run.moves_certain is certain


@pytest.mark.parametrize(
    "command",
    [
        "cd sub && bash -c 'cd deep && ls' > o.txt",
        "cd sub && bash <<'EOF' > o.txt\ncd deep && ls\nEOF",
        "cd sub && bash <<< 'cd deep && ls' > o.txt",
    ],
)
def test_the_redirections_of_a_shell_stay_where_it_starts(command: str) -> None:
    steps = simple_commands(command)
    [writer] = [step for step in steps if step.redirects]
    assert (writer.directory, writer.moves_certain) == (("sub",), True)
    assert writer.redirects == ((">", "o.txt"),)
    assert [step.directory for step in steps if step.words == ("ls",)] == [("sub", "deep")]


def test_a_shell_behind_env_and_an_assignment_reads_its_input() -> None:
    [run] = git_invocations("env A=1 sh -s <<'EOF'\ngit push\nEOF")
    assert run.subcommand == "push"
