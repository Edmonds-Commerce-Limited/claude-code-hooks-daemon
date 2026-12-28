"""What the constants of a Python program put into its calls (GitHub #1248)."""

import time

import pytest

from claude_code_hooks_daemon.utils.program_constants import (
    GlobCall,
    ShellText,
    constant_uses,
    uses_added,
)
from tests.load_scaling import scaled_cpu_seconds


def _either(name: str, texts: int, text: str = "a{}*") -> str:
    """Lines that set ``name`` to ``texts`` texts, each in a branch of its own."""
    return "".join(f'if x:\n    {name} = "{text.format(at)}"\n' for at in range(texts))


_GLOBS = {
    "no-constant": ('glob.glob("a*")', GlobCall("glob", "", "a*")),
    "keyword": ('glob.glob(pathname="a*")', GlobCall("glob", "", "a*")),
    "constant": ('W = "a*"\nglob.glob(W)', GlobCall("glob", "", "a*")),
    "folder": ('D = "lib"\nPath(D).glob("a*")', GlobCall("glob", "lib", "a*")),
    "pattern-in-a-folder": ('W = "a*"\nPath("lib").rglob(W)', GlobCall("rglob", "lib", "a*")),
    "path-in-a-name": ('P = Path("lib")\nP.glob("a*")', GlobCall("glob", None, "a*")),
    "sum": ('D = "lib/"\nglob.iglob(D + "a" + "*")', GlobCall("iglob", "", "lib/a*")),
    "f-string": ('D = "lib"\nglob.glob(f"{D}/a*")', GlobCall("glob", "", "lib/a*")),
    "folder-by-keyword": (
        'W = "a*"\nglob.glob(W, root_dir="lib")',
        GlobCall("glob", "lib", "a*"),
    ),
    "two-steps": ('A = "a"\nW = A + "*"\nglob.glob(W)', GlobCall("glob", "", "a*")),
    "in-a-comprehension": (
        'W = "a*"\nprint([glob.glob(W) for x in y])',
        GlobCall("glob", "", "a*"),
    ),
    "in-a-default-value": (
        'W = "a*"\ndef f(W=glob.glob(W)):\n    return W',
        GlobCall("glob", "", "a*"),
    ),
    "in-a-function": ('def f():\n    w = "a*"\n    glob.glob(w)', GlobCall("glob", "", "a*")),
    "in-a-class": ('class A:\n    w = "a*"\n    glob.glob(w)', GlobCall("glob", "", "a*")),
    "module-by-another-name": (
        'import glob as g\nW = "a*"\ng.glob(W)',
        GlobCall("glob", "", "a*"),
    ),
    "same-text-twice": ('W = "a*"\nif x:\n    W = "a*"\nglob.glob(W)', GlobCall("glob", "", "a*")),
    "same-text-often": (_either("W", 65, "a*") + "glob.glob(W)", GlobCall("glob", "", "a*")),
    "declared-and-not-set": (
        'W = "a*"\ndef f():\n    global W\n    print(W)\nglob.glob(W)',
        GlobCall("glob", "", "a*"),
    ),
}

#: What is not followed is judged as it stands, as without this reading.
_NOT_FOLLOWED = {
    "set-to-two-texts": _either("W", 2) + "glob.glob(W)",
    "set-anew": 'W = "b*"\nW = "a*"\nglob.glob(W)',
    "set-anew-behind-it": 'W = "a*"\nglob.glob(W)\nW = "b*"',
    "set-from-itself": 'W = "a"\nW = W + "*"\nglob.glob(W)',
    "set-to-nothing-first": 'W = None\nW = "a*"\nglob.glob(W)',
    "set-in-a-class-and-around-it": 'W = "b*"\nclass A:\n    glob.glob(W)\n    W = "a*"',
    "folder-not-shown": 'W = "a*"\nPath(d).glob(W)',
    "set-anew-to-what-is-not-shown": 'W = "a*"\nW = x\nglob.glob(W)',
    "set-and-looped-over": 'W = "a*"\nfor W in x:\n    glob.glob(W)',
    "looped-over-in-a-comprehension": 'W = "a*"\nprint([glob.glob(W) for W in x])',
    "set-in-a-comprehension": 'W = "a*"\nprint([1 for x in y if (W := x)])\nglob.glob(W)',
    "declared-in-a-function": 'W = "a*"\ndef f():\n    global W\n    W = x\nglob.glob(W)',
    "argument-of-a-function": 'W = "a*"\ndef f(W):\n    glob.glob(W)',
    "loop-variable": 'for w in ["a*"]:\n    glob.glob(w)',
    "added-to": 'W = "a"\nW += "*"\nglob.glob(W)',
    "unknown-part": 'W = "a*"\nglob.glob(d + W)',
    "formatted-part": 'D = "lib"\nglob.glob(f"{D:>9}/a*")',
    "set-to-itself": 'W = W + "*"\nglob.glob(W)',
    "number": "W = 3\nglob.glob(W)",
    "renamed-function": 'from glob import glob as g\nW = "a*"\ng(W)',
    "joined-path": 'W = "a*"\nglob.glob(os.path.join(d, W))',
    "format": 'D = "lib"\nglob.glob("{}/a*".format(D))',
    "percent": 'D = "lib"\nglob.glob("%s/a*" % D)',
    "no-argument": 'W = "a*"\nglob.glob()',
    "another-call": 'W = "a*"\nprint(W)',
    "product": "W = a * b\nglob.glob(W)",
    # A program without a text is not parsed, so these two hold one.
    "number-beside-a-text": 'W = 3\nprint("a*")\nglob.glob(W)',
    "product-beside-a-text": 'W = a * b\nprint("a*")\nglob.glob(W)',
}

_SHELL_TEXTS = {
    "no-constant": ('run(["sh", "-c", "cat a*"])', ShellText("cat a*")),
    "sum": ('W = "a*"\nrun(["sh", "-c", "cat " + W])', ShellText("cat a*")),
    "whole-text": ('C = "cat a*"\nrun(("/bin/bash", "-ec", C))', ShellText("cat a*")),
    "long-option-in-front": (
        'C = "cat a*"\nrun(["bash", "--norc", "-c", C])',
        ShellText("cat a*"),
    ),
    "arguments": (
        'W = "a*"\nrun(["sh", "-c", "cat $1", "sh", W, x])',
        ShellText("cat $1", ("sh", "a*", "")),
    ),
    "output": ('W = "a*"\nsubprocess.getoutput("cat " + W)', ShellText("cat a*")),
    "keyword": ('C = "cat a*"\nrun(args=["sh", "-c", C])', ShellText("cat a*")),
    "keyword-of-system": ('system(command="cat a*")', ShellText("cat a*")),
    "keyword-of-popen": ('popen(cmd="cat a*")', ShellText("cat a*")),
    "keyword-of-getoutput": ('getoutput(cmd="cat a*")', ShellText("cat a*")),
    "keyword-of-a-started-shell": (
        'create_subprocess_shell(cmd="cat a*")',
        ShellText("cat a*"),
    ),
    "letter-that-takes-a-word-first": (
        'run(["bash", "-oc", "pipefail", "cat a*"])',
        ShellText("cat a*"),
    ),
    "arguments-of-more-than-one-value": (
        f'{_either("V", 2)}{_either("W", 2)}run(["sh", "-c", "date", V, W])',
        ShellText("date", ("", "")),
    ),
}

_NO_SHELL_TEXT = {
    "argument-of-a-program": 'W = "a*"\nrun(["cat", W])',
    "file-of-a-shell": 'W = "a*"\nrun(["sh", W])',
    "options-without-a-text": 'W = "a*"\nrun(["sh", "-e", W])',
    "command-option-alone": 'S = "sh"\nrun([S, "-c"])',
    "empty-list": 'W = "a*"\nrun([])',
    "unknown-program": 'W = "a*"\nrun([p, "-c", W])',
    "another-run": 'W = "a*"\nasyncio.run(main(W))',
    "shell-not-asked-for": 'C = "cat a*"\nrun(C, shell=False)',
}


def _command(program: str) -> str:
    return f"python3 - <<'PY'\n{program}\nPY"


@pytest.mark.parametrize(("program", "call"), _GLOBS.values(), ids=_GLOBS)
def test_a_constant_is_written_into_the_glob_that_uses_it(program: str, call: GlobCall) -> None:
    assert constant_uses(_command(program)).globs == (call,)


@pytest.mark.parametrize("program", _NOT_FOLLOWED.values(), ids=_NOT_FOLLOWED)
def test_a_value_the_program_does_not_show_is_not_followed(program: str) -> None:
    assert constant_uses(_command(program)).globs == ()


@pytest.mark.parametrize(("program", "text"), _SHELL_TEXTS.values(), ids=_SHELL_TEXTS)
def test_a_constant_is_written_into_the_text_of_a_shell(program: str, text: ShellText) -> None:
    assert constant_uses(_command(program)).shell_texts == (text,)


@pytest.mark.parametrize(
    "starter", ["busybox", "chrt", "doas", "flock", "taskset", "unshare", "xargs"]
)
def test_a_shell_behind_a_program_that_starts_it_is_found(starter: str) -> None:
    program = f'run(["{starter}", "1", "sh", "-c", "cat a*"])'
    assert constant_uses(_command(program)).shell_texts == (ShellText("cat a*"),)


@pytest.mark.parametrize("program", _NO_SHELL_TEXT.values(), ids=_NO_SHELL_TEXT)
def test_what_no_shell_reads_is_no_text_of_one(program: str) -> None:
    assert constant_uses(_command(program)).shell_texts == ()


def test_an_edit_adds_the_uses_it_completes() -> None:
    call = "\nglob.glob(W)\nrun(['sh', '-c', 'cat ' + W])"
    before = _command('W = "a*"')

    added = uses_added(before, _command(f'W = "a*"{call}'))

    assert "glob.glob('a*')" in added
    assert constant_uses(added).shell_texts == (ShellText("cat a*"),)


def test_an_edit_brings_only_the_arguments_the_text_reads() -> None:
    call = 'run(["sh", "-c", "cat $1 \\"$2\\"", "sh", W, V, "c*"])'

    added = uses_added(_command("print(1)"), _command(f'W = "a*"\nV = "b*"\n{call}'))

    assert constant_uses(added).shell_texts == (ShellText('cat a* "b*"'),)
    assert "c*" not in added


def test_an_edit_that_adds_no_use_adds_nothing() -> None:
    used = 'W = "a*"\nglob.glob(W)'
    assert uses_added(_command(used), _command(f"{used}\nprint(W)")) == ""


def test_a_command_without_python_has_none() -> None:
    assert constant_uses("W='a*'; cat $W") == ((), ())


@pytest.mark.parametrize(
    "program",
    [
        'W = "a"\nglob.glob(W' + ' + "a"' * 2_000 + ")",
        "\n".join(f'V{step} = V{step + 1} + "a"' for step in range(2_000)) + "\nglob.glob(V0)",
        'V0 = "a" + "a"\n'
        + "\n".join(f"V{step + 1} = V{step} + V{step}" for step in range(60))
        + "\nglob.glob(V60)",
    ],
    ids=["long-sum", "long-chain", "doubling"],
)
def test_a_value_built_in_many_steps_is_given_up(program: str) -> None:
    assert constant_uses(_command(program)).globs == ()


@pytest.mark.perf_sweep
@pytest.mark.parametrize(
    "line",
    [
        'W{} = "a*"\nglob.glob(W{})\n',
        'run(["sh", "-c", "cat " + W{}])\n',
        "W{} = '\n",
        'W = "a{}*"\nglob.glob(W)\n',
        'if x:\n    W = "a{}*"\nglob.glob(W)\n',
        'if x:\n    W{} = "a*"\nelse:\n    W{} = "b*"\nglob.glob(W{})\n',
        'for x in y:\n    W{} = "a*"\n    W{} = "b*"\nglob.glob(W{})\n',
        'def f{}():\n    w = "a*"\n    return glob.glob(w)\n',
        "V{} = V{} + V{}\nglob.glob(V{})\n",
        'V{} = V{} + V{} + "a"\nglob.glob(V{})\n',
    ],
)
def test_a_long_program_is_read_in_linear_time(line: str) -> None:
    program = "".join(line.replace("{}", str(number)) for number in range(4_000))
    started = time.process_time()
    constant_uses(_command(program))
    assert time.process_time() - started < scaled_cpu_seconds(3)


@pytest.mark.perf_sweep
def test_a_long_chain_with_each_step_used_is_read_in_linear_time() -> None:
    steps = "".join(f"V{at} = V{at - 1}\nglob.glob(V{at})\n" for at in range(1, 4_000))
    started = time.process_time()
    assert constant_uses(_command(f'V0 = "a*"\n{steps}')).globs == (GlobCall("glob", "", "a*"),)
    assert time.process_time() - started < scaled_cpu_seconds(3)


@pytest.mark.perf_sweep
def test_a_name_set_often_and_used_often_is_read_in_linear_time() -> None:
    program = 'W = "a*"\nglob.glob(W)\n' * 4_000
    started = time.process_time()
    assert constant_uses(_command(program)).globs == (GlobCall("glob", "", "a*"),)
    assert time.process_time() - started < scaled_cpu_seconds(3)


@pytest.mark.perf_sweep
def test_an_edit_of_a_long_program_is_read_in_linear_time() -> None:
    def program(name: str) -> str:
        return _command(
            "".join(f'W{at} = "{name}{at}*"\nglob.glob(W{at})\n' for at in range(4_000))
        )

    before, edited = program("a"), program("b")
    started = time.process_time()
    assert uses_added(before, edited).count("glob.glob(") == 4_000
    assert time.process_time() - started < scaled_cpu_seconds(6)
