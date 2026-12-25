"""A script run through a launcher is a program run (GitHub #935)."""

from __future__ import annotations

import shlex

import pytest

from claude_code_hooks_daemon.utils.recursive_search import runs_a_program, search_reads


@pytest.mark.parametrize(
    "command",
    [
        "uv run tool.py d",
        "uv run --with rich --python 3.12 tool.py d",
        "uv --directory sub run tool.py d",
        "uv run python tool.py d",
        "uv run ./tool.sh d",
        "poetry run python tool.py d",
        "pipenv run python3 tool.py d",
        "bundle exec ruby tool.rb d",
        "npx tsx tool.ts d",
        "npx -p typescript ts-node tool.ts d",
        "npm exec -- tsx tool.ts d",
        "pnpm dlx tsx tool.ts d",
        "bunx tsx tool.ts d",
        "node22 tool.js d",
        "tsx tool.ts d",
        "awk -f prog.awk d",
        "gawk --file=prog.awk d",
        "make -C d",
        "make --directory=d all",
    ],
)
def test_a_launched_script_reads_what_it_is_handed(command: str, tmp_path: object) -> None:
    assert runs_a_program(shlex.split(command))
    roots = [read.root for read in search_reads(command, str(tmp_path), program_operands=True)]
    assert f"{tmp_path}/d" in roots


@pytest.mark.parametrize(
    "command",
    [
        "uv sync d",
        "uv run pytest d",
        "uv run python -m pytest d",
        "uv run python -c 'print(1)' d",
        "uv run",
        "npx prettier d",
        "npm install d",
        "npm run build d",
        "node22 -e 'x' d",
        "awk '{print}' d",
        "make all",
        "make -j 4 all",
    ],
)
def test_a_named_tool_or_inline_program_is_no_script_run(command: str) -> None:
    assert not runs_a_program(shlex.split(command))
