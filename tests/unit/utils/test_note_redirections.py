"""Which output redirections write a note, and when nothing in the command can run it (#842)."""

import pytest

from claude_code_hooks_daemon.utils.note_redirections import (
    note_body_spans,
    without_note_redirections,
)


@pytest.mark.parametrize(
    ("text", "left"),
    [
        ("echo 'a' > notes.txt", "echo 'a'"),
        ("echo 'a' >>out/run.log; date", "echo 'a' ; date"),
        ("echo 'a' > 'my.md' 2>&1", "echo 'a' 2>&1"),
        ("echo 'a' > a.txt; echo 'b' >> a.txt", "echo 'a' ; echo 'b'"),
        ("echo 'x > b.txt' > a.txt", "echo 'x > b.txt'"),
        ("cd out && printf 'a' > a.txt || true\ndate", "cd out && printf 'a' || true date"),
        ("echo 'a; . b | sh' > a.txt", "echo 'a; . b | sh'"),
        ("echo 'a' > a.txt; echo 'b' > run.sh", "echo 'a' ; echo 'b' > run.sh"),
        ("echo 'a' > a.txt; cat a.txt", "echo 'a' ; cat a.txt"),
        ("echo 'a' > a.md; grep x a.md | head -3", "echo 'a' ; grep x a.md | head -3"),
        ("echo 'a' > a.md; cat a.md |& cut -c1-9", "echo 'a' ; cat a.md |& cut -c1-9"),
        ("set -euo pipefail; echo 'a' > a.md", "set -euo pipefail; echo 'a'"),
        (
            "echo 'a' > a.md; teamchat reply x < a.md | cut -c1-9",
            "echo 'a' ; teamchat reply x | cut -c1-9",
        ),
        ("echo 'a' > a.md && teamchat reply x < a.md", "echo 'a' && teamchat reply x"),
        (
            "echo 'a' > a.md; teamchat say --to s <'a.md'; date",
            "echo 'a' ; teamchat say --to s ; date",
        ),
        # The same by an absolute path, as scratch paths are handed out.
        ("printf 'a' > /srv/app/case.txt", "printf 'a'"),
        ("echo 'a' >> '/srv/my.d/case.md'; date", "echo 'a' ; date"),
        ('echo "a" > "/case.log" 2>&1', 'echo "a" 2>&1'),
        ("echo 'a' > /srv/a.md && teamchat reply x < /srv/a.md", "echo 'a' && teamchat reply x"),
    ],
)
def test_a_note_no_command_can_run_is_left_out(text: str, left: str) -> None:
    answer = without_note_redirections(text)
    assert len(answer) == len(text)
    assert answer.split() == left.split()


@pytest.mark.parametrize(
    "text",
    [
        # No plain name of a note.
        "echo 'a' > run.sh",
        "echo 'a' > run",
        "echo 'a' > a.txt.sh",
        "echo 'a' > a.txt$x",
        "echo 'a' > \"$x.txt\"",
        "echo 'a' >& a.txt",
        "echo 'a' &> a.txt",
        "echo 'a' <> a.txt",
        "echo 'a' >| a.txt",
        "echo 'x > a.txt'",
        "echo 'a' > CMakeLists.txt",
        "echo 'a' > sub/cmakelists.txt",
        "echo 'a' > /srv/CMakeLists.txt",
        "echo 'a' > /srv/run.sh",
        "echo 'a' > /srv/run",
        "echo 'a' > ~/a.txt",
        "echo 'a' > /srv/a.txt; . /srv/a.txt",
        # A command that is not known to run nothing, however it is written.
        "echo 'a' > a.txt; . ./a.txt",
        "echo 'a' > a.txt; make",
        "echo 'a' > a.txt; cat a.txt | sh",
        "echo 'a' > a.txt; cat a.txt |& sh",
        "echo 'a' > a.txt; cat a.txt 1>&1a.sh | head",
        "echo 'a' > a.txt; cat a.txt | head | bash",
        "echo 'a' > a.txt; cat a.txt | xargs echo",
        "echo 'a' > a.txt; cat a.txt | tee run.sh",
        "echo 'a' > a.txt; cat a.txt | sort",
        "echo 'a' > a.txt; cat a.txt | uniq",
        "echo 'a' > a.txt; cat a.txt | cut -c1-9 > run.sh",
        "echo 'a' > a.txt; cat a.txt | cut -c1-9 >| run.sh",
        "set -- a.txt; echo 'a' > a.txt; . a.txt",
        "set x; echo 'a' > a.txt",
        "echo 'a' > a.txt; cat < a.txt",
        "echo 'a' > a.txt; teamchat run sh < a.txt",
        "echo 'a' > a.txt; teamchat reply x < a.txt | sh",
        "echo 'a' > a.txt; teamchat reply x < run.sh",
        "echo 'a' > a.txt; ./teamchat reply x < a.txt",
        "echo 'a' > a.txt; sh < a.txt",
        "echo 'a' > a.txt; teamchat reply 'x' $(sh) < a.txt",
        "echo 'a' > a.txt; teamchat reply x 0< a.txt",
        "echo 'a' > a.txt; x=1 date",
        "echo 'a' > a.txt; 'sh' echo",
        "echo 'a' > a.txt; \".\" echo",
        "echo 'a' > a.txt; \\. echo",
        "echo 'a' > a.txt; ./echo",
        "echo 'a' > a.txt # it's\n. ./a.txt #'",
        "echo 'a' > a.txt & date",
        "echo 'a' > a.txt | sh",
        "echo 'a' > a.txt; date < a.txt",
        "echo 'a' > >(sh) 2> a.txt",
        "{ echo 'a'; } > a.txt",
        "(echo 'a') > a.txt",
        "echo() { . a; }; echo 'a' > a.txt",
        "if echo 'a' > a.txt; then date; fi",
        # Something the shell works out first.
        "echo 'a' > a.txt; date `ls`",
        "echo 'a' > a.txt; echo \"$(. a)\"",
        "echo $'a' > a.txt",
    ],
)
def test_any_other_redirection_is_kept(text: str) -> None:
    assert without_note_redirections(text) == text


_BODY = "one\ntwo"


@pytest.mark.parametrize(
    "text",
    [
        f"cat > a.txt <<'EOF'\n{_BODY}\nEOF",
        f"cat <<'EOF' > a.txt\n{_BODY}\nEOF",
        f'cat >> out/a.md <<-"END"\n{_BODY}\nEND\ncat out/a.md',
        f"cd out && cat > a.log <<'EOF' && date\n{_BODY}\nEOF",
    ],
)
def test_the_body_of_a_note_is_found(text: str) -> None:
    assert [text[start:end].startswith(_BODY) for start, end in note_body_spans(text)] == [True]


@pytest.mark.parametrize(
    "text",
    [
        "echo a > a.txt",
        f"cat <<'EOF'\n{_BODY}\nEOF",
        f"cat > a.txt <<EOF\n{_BODY}\nEOF",
        f"cat > a.sh <<'EOF'\n{_BODY}\nEOF",
        f"cat > CMakeLists.txt <<'EOF'\n{_BODY}\nEOF",
        f"cat > a.txt <<'EOF'\n{_BODY}\nEOF\n. ./a.txt",
        f"cat > a.txt <<'EOF' | sh\n{_BODY}\nEOF",
        f"tee a.txt > a.sh <<'EOF'\n{_BODY}\nEOF",
        f"cat > a.txt <<'EOF'\n{_BODY}\nEOF\ncat a.txt > a.sh",
        f"cat > a.txt <<'EOF'\n{_BODY}\nEOF\nmv a.txt a.sh",
        f"cat > a.txt <<'EOF'\n{_BODY}\nEOF\ncat <<EOF\n$(cat x)\nEOF",
        f"cat > a.txt <<'EOF'\n{_BODY}",
    ],
)
def test_a_body_that_may_run_or_expand_is_no_note(text: str) -> None:
    assert note_body_spans(text) == ()
