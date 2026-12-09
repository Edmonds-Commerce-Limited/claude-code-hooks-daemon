"""Plan 00652 H5: the per-request memo of the pure shell-parsing helpers.

Inside :func:`request_memo_scope` each distinct call of a memoised helper runs once;
outside it every call runs, so nothing is ever carried from one request to the next.
"""

from __future__ import annotations

import threading
from typing import Any

import pytest

from claude_code_hooks_daemon.utils.command_position import (
    command_position_segments,
    command_position_view,
)
from claude_code_hooks_daemon.utils.heredoc_operators import scan_heredocs
from claude_code_hooks_daemon.utils.request_memo import (
    copy_list,
    request_memo_scope,
    request_memoised,
)
from claude_code_hooks_daemon.utils.shell_segmentation import (
    known_variables,
    split_unquoted_spans,
    strip_inert_spans,
    strip_quoted_heredoc_bodies,
)


class _Counter:
    def __init__(self) -> None:
        self.calls = 0


def _counted_list(counter: _Counter) -> Any:
    @request_memoised(copy_list)
    def produce(text: str, *, upper: bool = False) -> list[str]:
        counter.calls += 1
        return [text.upper() if upper else text]

    return produce


class TestScope:
    def test_outside_a_scope_every_call_runs(self) -> None:
        counter = _Counter()
        produce = _counted_list(counter)
        produce("a")
        produce("a")
        assert counter.calls == 2

    def test_inside_a_scope_a_repeated_call_runs_once(self) -> None:
        counter = _Counter()
        produce = _counted_list(counter)
        with request_memo_scope():
            assert produce("a") == ["a"]
            assert produce("a") == ["a"]
        assert counter.calls == 1

    def test_different_arguments_are_different_entries(self) -> None:
        counter = _Counter()
        produce = _counted_list(counter)
        with request_memo_scope():
            assert produce("a") == ["a"]
            assert produce("a", upper=True) == ["A"]
            assert produce("b") == ["b"]
        assert counter.calls == 3

    def test_keyword_order_does_not_matter(self) -> None:
        counter = _Counter()

        @request_memoised()
        def pair(*, a: int, b: int) -> int:
            counter.calls += 1
            return a + b

        with request_memo_scope():
            assert pair(a=1, b=2) == 3
            assert pair(b=2, a=1) == 3
        assert counter.calls == 1

    def test_nothing_survives_the_scope(self) -> None:
        counter = _Counter()
        produce = _counted_list(counter)
        with request_memo_scope():
            produce("a")
        with request_memo_scope():
            produce("a")
        produce("a")
        assert counter.calls == 3

    def test_a_caller_mutating_its_result_does_not_change_the_next(self) -> None:
        counter = _Counter()
        produce = _counted_list(counter)
        with request_memo_scope():
            first = produce("a")
            first.append("mutated")
            assert produce("a") == ["a"]

    def test_an_exception_is_not_memoised(self) -> None:
        counter = _Counter()

        @request_memoised()
        def fails(text: str) -> str:
            counter.calls += 1
            raise ValueError(text)

        with request_memo_scope():
            for _ in range(2):
                with pytest.raises(ValueError, match="x"):
                    fails("x")
        assert counter.calls == 2

    def test_an_unhashable_argument_runs_uncached(self) -> None:
        counter = _Counter()

        @request_memoised()
        def joined(parts: list[str]) -> str:
            counter.calls += 1
            return "".join(parts)

        with request_memo_scope():
            assert joined(["a", "b"]) == "ab"
            assert joined(["a", "b"]) == "ab"
        assert counter.calls == 2

    def test_a_scope_is_private_to_its_thread(self) -> None:
        counter = _Counter()
        produce = _counted_list(counter)
        with request_memo_scope():
            produce("a")
            worker = threading.Thread(target=produce, args=("a",))
            worker.start()
            worker.join()
        assert counter.calls == 2

    def test_a_nested_scope_starts_empty_and_restores_the_outer(self) -> None:
        counter = _Counter()
        produce = _counted_list(counter)
        with request_memo_scope():
            produce("a")
            with request_memo_scope():
                produce("a")
            produce("a")
        assert counter.calls == 2


#: Shapes the shell helpers treat differently: heredocs (quoted, unquoted, fed to a
#: shell), substitutions, wrappers, message bodies, variables, comments and pipes.
COMMANDS: tuple[str, ...] = (
    "git status --short",
    "git commit -m 'document --amend' && git push",
    "cat > notes.md <<'EOF'\nuse sed here | tail\nEOF",
    "cat <<EOF > out.txt\n$(pytest | tail -1)\nEOF",
    "bash <<'EOF'\nrm -rf build\nEOF",
    'OUT=/tmp/x; echo hi > "$OUT"; cat $OUT | grep h',
    "sudo -u root /usr/bin/ls x # trailing comment; rm y",
    "echo 'git stash' > s.sh && bash s.sh",
    "bash -c 'git stash list; git stash'",
    "printf '%s' \"$(git log --format=%H | head -1)\" 2>&1 | tee a.md b.sh",
    'for f in *.py; do python -m pytest "$f"; done',
    "gh pr create --title t --body 'avoid | tail'",
    "a=1 b=2 env -i FOO=bar timeout 5 python3 -c 'print(1)' < in.txt >> log.txt",
    "x=$(cat <<'EOF'\nquoted body\nEOF\n); echo \"$x\"",
    "echo unterminated 'quote",
)


@pytest.mark.parametrize("command", COMMANDS)
class TestHelpersAgreeInsideAndOutsideAScope:
    """Every memoised helper returns the same value with and without the memo."""

    def test_split_unquoted_spans(self, command: str) -> None:
        plain = split_unquoted_spans(command, (";", "&&", "|"))
        with request_memo_scope():
            first = split_unquoted_spans(command, (";", "&&", "|"))
            second = split_unquoted_spans(command, (";", "&&", "|"))
        assert first == plain
        assert second == plain

    def test_scan_heredocs(self, command: str) -> None:
        plain = scan_heredocs(command)
        with request_memo_scope():
            first = scan_heredocs(command)
            second = scan_heredocs(command)
        assert first == plain
        assert second == plain
        assert second.heredocs is not first.heredocs

    def test_known_variables(self, command: str) -> None:
        plain = known_variables(command)
        with request_memo_scope():
            assert known_variables(command) == plain
            assert known_variables(command) == plain

    def test_text_views(self, command: str) -> None:
        plain = (
            strip_quoted_heredoc_bodies(command),
            strip_quoted_heredoc_bodies(command, text_readers_only=True),
            strip_inert_spans(command),
            command_position_view(command),
            command_position_view(command, message_receivers=True),
            command_position_segments(command),
        )
        with request_memo_scope():
            for _ in range(2):
                memoised = (
                    strip_quoted_heredoc_bodies(command),
                    strip_quoted_heredoc_bodies(command, text_readers_only=True),
                    strip_inert_spans(command),
                    command_position_view(command),
                    command_position_view(command, message_receivers=True),
                    command_position_segments(command),
                )
                assert memoised == plain
