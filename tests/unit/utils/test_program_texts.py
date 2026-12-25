"""The program texts a command gives to an interpreter (GitHub #1160)."""

import time

import pytest

from claude_code_hooks_daemon.utils.program_texts import program_texts
from tests.load_scaling import scaled_seconds

#: Stands for the program; found when some text the reader gives back holds it.
_CODE = "CODE(1)"

_GIVEN_TO_AN_INTERPRETER = {
    "an option": f'python3 -c "{_CODE}"',
    "a version and a path": f'/usr/bin/python3.12 -c "{_CODE}"',
    "a path in a variable": f'"$VENV/bin/python" -c "{_CODE}"',
    "options before it": f'python3 -W ignore -Ic "{_CODE}"',
    "glued to the option": f"python3 -c'{_CODE}'",
    "a wrapper": f'timeout 5 env A=1 python3 -c "{_CODE}"',
    "another runner": f'uv run python -c "{_CODE}"',
    "run by find": f"find . -exec python3 -c '{_CODE}' {{}} +",
    "after another command": f"cd x && ls; python3 -c '{_CODE}'",
    "in a loop": f"for f in a b; do python3 -c '{_CODE}'; done",
    "in a substitution": f"x=$(python3 -c '{_CODE}')",
    "in a quoted substitution": f'echo "$(python3 -c "{_CODE}")"',
    "ruby": f"ruby -ne '{_CODE}'",
    "node, long": f"node --eval '{_CODE}'",
    "node, long and glued": f"node --eval='{_CODE}'",
    "deno": f"deno eval '{_CODE}'",
    "perl": f"perl -lane '{_CODE}' x",
    "php": f"php -r '{_CODE}'",
    "a heredoc": f"python3 - <<'E'\n{_CODE}\nE",
    "an unquoted heredoc": f"python3 <<E\n{_CODE}\nE",
    "a heredoc piped on": f"cat <<'E' | python3 -\n{_CODE}\nE",
    "a string on its input": f"python3 <<< '{_CODE}'",
    "printed into it": f"echo '{_CODE}' | python3 -",
    "a file it then runs": f"cat > t.py <<'E'\n{_CODE}\nE\npython3 t.py",
    "a file a later test runs": f"cat > d/t.py <<'E'\n{_CODE}\nE\npython3 -m pytest d/t.py -q",
    "a file that then runs": f"tee t.py <<'E'\n{_CODE}\nE\nchmod +x t.py && ./t.py",
    "another shell": f"bash -c 'python3 -c \"{_CODE}\"'",
    "another shell, escaped": f'bash -c "python3 -c \\"{_CODE}\\""',
    "printed into a shell": f"echo 'python3 -c \"{_CODE}\"' | bash",
    "another host": f"ssh host 'python3 -c \"{_CODE}\"'",
    "a heredoc for a shell": f"bash <<'E'\npython3 -c '{_CODE}'\nE",
    "a script it then runs": f"cat > t.sh <<'E'\npython3 -c '{_CODE}'\nE\nbash t.sh",
    "in brackets": f'(python3 -c "{_CODE}")',
    "in brackets after an assignment": f"x=1; (ruby -e '{_CODE}')",
    "a heredoc in a substitution": f"x=$(python3 - <<'E'\n{_CODE}\nE\n)",
    "a heredoc for another host": f"ssh h python3 - <<'E'\n{_CODE}\nE",
    "a heredoc for a container": f"docker exec -i c python3 - <<'E'\n{_CODE}\nE",
    "a heredoc for a runner": f"uv run python - <<'E'\n{_CODE}\nE",
    "a heredoc for an unknown wrapper": f"somewrap python3 - <<'E'\n{_CODE}\nE",
    "printed into a file it runs": f'echo "{_CODE}" > t.py; python3 t.py',
    "formatted into a file it runs": f"printf '%s' \"{_CODE}\" > t.py && uv run t.py",
    "printed through tee": f'echo "{_CODE}" | tee t.py; python3 t.py',
    "a file run as a module": f"cat > t.py <<'E'\n{_CODE}\nE\npython3 -m t",
    "in a variable": f'P="{_CODE}"; python3 -c "$P"',
    "in an exported variable": f'export P="{_CODE}"; python3 -c "$P"',
    "a variable printed into it": f'P="{_CODE}"; echo "$P" | python3',
    "in a variable, printed": f'P=$(echo "{_CODE}"); python3 -c "$P"',
    "in its environment": f'P="{_CODE}" python3 -c "run(P)"',
    "a group printed into it": f'{{ echo "{_CODE}"; }} | python3',
    "a subshell printed into it": f'(echo a; echo "{_CODE}") | python3',
    "a loop printed into it": f'for f in a; do echo "{_CODE}"; done | python3',
    "a file that is a substitution": f'python3 <(echo "{_CODE}")',
    "printed as its program": f'python3 -c "$(echo "{_CODE}")"',
    "a heredoc as its program": f"python3 -c \"$(cat <<'E'\n{_CODE}\nE\n)\"",
    "printed twice, then run": f"echo \"$(cat <<'E'\n{_CODE}\nE\n)\" | python3",
    "run inside a message": f"git commit -m \"$(python3 -c '{_CODE}')\"",
    "handed to a substitution": f'echo "{_CODE}" > >(python3)',
    "git runs it": f"git bisect run python3 -c '{_CODE}'",
    "an argument of a script": f"python3 x.py '{_CODE}'",
}

_ONLY_TEXT = {
    "searched for in a folder of that name": f'git grep -n "{_CODE}" -- python',
    "searched for in a path of that name": f'grep -rn "{_CODE}" src/python',
    "searched for after a program": f'python3 -m pytest -q; grep -n "{_CODE}" x.py',
    "searched for beside a program text": f"python3 -c 'print(1)'; grep -n \"{_CODE}\" x.py",
    "a whole command searched for": f"grep -n \"python3 -c '{_CODE}'\" notes.md",
    "printed": f'echo "python {_CODE}"',
    "written and not run": f"cat > t.py <<'E'\n# python\n{_CODE}\nE",
    "written, and another program runs": f"cat > t.py <<'E'\n{_CODE}\nE\npython3 -m mypy src",
    "written and staged": f"cat > t.py <<'E'\n# python\n{_CODE}\nE\ngit add t.py",
    "a message": f"git commit -m 'python: {_CODE}'",
    "searched for in a substitution": f'n=$(grep -c "{_CODE}" x.py); python3 -c "print($n)"',
    "searched for in brackets": f'(cd python && grep -n "{_CODE}" x.py)',
    "searched for and counted": f'grep -rn "{_CODE}" python | sort | wc -l',
    "searched for in a loop": f'for f in python/*; do grep -n "{_CODE}" "$f"; done',
    "searched for under a time limit": f'timeout 20 rg "{_CODE}" python',
    "a message in a heredoc": f"git commit -m \"$(cat <<'E'\npython {_CODE}\nE\n)\"",
    "a printed message": f'gh issue comment 1 --body "$(echo "python {_CODE}")"',
    "printed twice": f"echo \"$(cat <<'E'\npython {_CODE}\nE\n)\"",
    "printed into notes": f'echo "python {_CODE}" >> notes.md; python3 x.py',
    "printed, then something else is piped": f'echo "{_CODE}"; cat x.json | python3 -m json.tool',
}


@pytest.mark.parametrize(
    "command", _GIVEN_TO_AN_INTERPRETER.values(), ids=_GIVEN_TO_AN_INTERPRETER.keys()
)
def test_what_an_interpreter_is_given_is_a_program(command: str) -> None:
    assert any(_CODE in text for text in program_texts(command))


@pytest.mark.parametrize("command", _ONLY_TEXT.values(), ids=_ONLY_TEXT.keys())
def test_text_beside_an_interpreter_is_not(command: str) -> None:
    assert not any(_CODE in text for text in program_texts(command))


def test_a_command_that_cannot_be_read_is_a_program_as_a_whole() -> None:
    command = f"python3 -c '{_CODE}' $(unfinished"
    assert program_texts(command) == [command]


@pytest.mark.parametrize(
    "piece",
    ["python3 -c 'a'; ", "bash -c 'a b'; ", "(", "$(", "$(a) ", "echo a > b; ", "'", '"', "a "],
)
def test_a_long_command_is_read_in_linear_time(piece: str) -> None:
    started = time.monotonic()
    program_texts("python3 -c " + piece * 10_000)
    assert time.monotonic() - started < scaled_seconds(5)
