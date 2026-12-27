"""An awk negation or a grep group in quotes is not a bash extended glob (GitHub #1125).

``!(a)`` in an awk program and ``.*(error|fail)`` in a grep pattern are spelled like extended
globs. Bash hands a quoted argument on as written, and awk, grep and echo expand nothing, so
with a link to a protected file in the project none of them reaches it. The same text where a
shell reads it (an operand, a ``bash -c`` body, text piped to a shell) is still refused.
Synthetic fixtures only: protected names are assembled at run time.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    _SUFFIX,
    _bash,
    _write,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    project as project,
)

from claude_code_hooks_daemon.core import Decision

_AWK = "awk 'END { exit !(a) }'"

#: The text is handed to a program that expands nothing.
NOT_EXPANDED = {
    "awk-negation": f"{_AWK} f.txt\n",
    "awk-negation-of-a-test": "awk '{ n++ } END { exit !(n == 1 && m == 1) }' f.txt\n",
    "awk-comparison": "awk '$3 > 5 { n++ } END { print n; exit !(n) }' f.txt\n",
    "awk-first-time-seen": "awk '{if(!(t in first)) first[t]=1}' f.txt\n",
    "awk-negated-field": "awk '{if(!($1 in seen)) seen[$1]=1}' f.txt\n",
    "awk-file-in-a-variable-piped-on": "f=f.txt; awk '{if(!(t in first)) first[t]=1}' \"$f\" | sort\n",
    "echo-text": "echo '!(a)'\n",
    "grep-group": "grep -E 'sd[ab].*(error|fail)' f.txt\n",
    "grep-group-in-double-quotes": 'grep -E "x+(error|fail)" f.txt\n',
    "after-another-command": f"cd scripts && {_AWK} x.bash\n",
    "in-a-pipe": f"cat f.txt | {_AWK}\n",
    "awk-as-a-condition": f"if {_AWK} f.txt; then echo a; fi\n",
    "awk-beside-a-loop": f"for a in b; do echo a; done\n{_AWK} f.txt\n",
    "awk-beside-a-variable-piped-on": f"cat ${{x}} | wc -l; {_AWK} f.txt\n",
    "grep-in-a-loop-piped-on": "for a in b; do grep -E 'x+(b|c)' f.txt; done | sort\n",
    "grep-in-a-substitution": "n=$(grep -cE 'x.*(error|fail)' f.txt)\n",
    # The program prints none of its own text, so neither a redirection nor a shell beside it
    # can hand the text on.
    "awk-reads-a-redirect": "awk '{exit !($1<40)}' < f.txt\n",
    "awk-output-to-a-file": "awk '{exit !($1<40)}' f.txt > out.txt\n",
    "awk-beside-a-script": "awk '{exit !($1<40)}' < f.txt && bash s.bash\n",
    "awk-in-double-quotes-beside-a-script": 'awk "BEGIN{exit !($l<40)}" && bash s.bash\n',
    "awk-in-a-pipe-beside-a-script": (
        "uptime | awk -F'[, ]+' '{exit !($(NF-2)<40)}' && bash s.bash\n"
    ),
    "awk-prints-a-field-beside-a-script": "awk '!(a) {print $1}' f.txt > o; bash s.bash\n",
    "awk-in-a-group-beside-a-script": "{ awk '{exit !($1<40)}' f.txt; } && bash s.bash\n",
    "awk-in-a-shell-body": "bash -c 'awk \"END { exit !(a) }\" f.txt'\n",
    # A value given with -v is judged on its own; the program is still not printed.
    "awk-with-a-variable-reads-a-redirect": "awk -v m=40 '{exit !($1<m)}' < f.txt\n",
    "awk-with-a-shell-value-beside-a-script": (
        "awk -F: -v m=\"$M\" '{exit !($1<m)}' f.txt && bash s.bash\n"
    ),
    # A program with a string that prints nothing at all.
    "awk-splits-and-tests-beside-a-script": (
        "uptime | awk -F'load average:' '{split($2,a,\",\"); exit !(a[1]<40)}' && bash s.bash\n"
    ),
    "awk-with-two-blocks-that-print-nothing": (
        "awk 'BEGIN {s=\"a}\"}\nEND {exit !(n>s)}' f.txt > o; bash s.bash\n"
    ),
    "grep-behind-a-locale": "LC_ALL=C grep -E 'sd[ab].*(error|fail)' f.txt\n",
    "awk-behind-an-assignment-beside-a-script": (
        "LC_ALL=C awk '{exit !($1<40)}' f.txt && bash s.bash\n"
    ),
    "awk-with-a-variable-spliced-in-beside-a-script": (
        "awk 'BEGIN{exit !('\"$l\"'<40)}' && bash s.bash\n"
    ),
    # The text of a heredoc is a script of its own, with awk programs of its own.
    "awk-in-a-script-a-heredoc-writes": (
        "cat > s.bash <<'EOF'\nif awk '{exit !($2 > 20)}' f.txt; then\n  exit 3\nfi\nEOF\n"
    ),
    "awk-in-a-script-a-heredoc-writes-beside-a-check-of-it": (
        "cat > s.bash <<'EOF'\nawk '{exit !($2 > 20)}' f.txt\nEOF\nbash -n s.bash\n"
    ),
    "awk-in-a-heredoc-a-shell-reads": "bash <<'EOF'\nawk '{exit !($1<40)}' f.txt\nEOF\n",
    # Quotes inside a substitution pair on their own, also when it is itself in quotes.
    "grep-group-in-a-quoted-substitution": ('echo "n: $(grep -ciE "^ *(PASS|ok)" <<< "$out")"\n'),
    "grep-group-with-an-escaped-bracket-in-a-quoted-substitution": (
        'echo "$s rc=$rc pass=$(grep -ciE "^ *(\\[?PASS|ok)" <<< "$out")"\n'
    ),
    "grep-group-behind-a-plus-in-a-quoted-substitution": (
        'echo "$s rc=$rc pass=$(grep -ciE "^ +(\\[?PASS|ok)" <<< "$out")"\n'
    ),
    "grep-group-in-a-quoted-substitution-in-a-shell-body": (
        'bash -c \'echo "n: $(grep -ciE "^ *(\\[?PASS|ok)" <<< "$out")"\'\n'
    ),
    # A statement judged alone, because the whole command could not be.
    "grep-group-behind-a-process-substitution": (
        "mapfile -t more < <(git diff --name-only main)\n"
        'echo "n: $(grep -ciE "^ *(PASS|ok)" <<< "$out")"\n'
    ),
    # An input redirection writes no file the echoed text could be read from.
    "echoed-star-behind-a-process-substitution": (
        "mapfile -t more < <(git diff --name-only main)\n" 'echo "all * done"\n'
    ),
    "echoed-star-behind-an-input-file": 'read -r a < in.txt\necho "all * done"\n',
    "grep-group-behind-an-input-file": (
        'read -r a < in.txt\necho "n: $(grep -ciE "^ *(PASS|ok)" <<< "$out")"\n'
    ),
    "grep-group-two-substitutions-deep": (
        'echo "n: $(printf %s "$(grep -ciE "^ *(PASS|ok)" <<< "$out")")"\n'
    ),
    "grep-group-in-a-quoted-substitution-in-a-list": (
        '( echo "n: $(grep -ciE "^ *(PASS|ok)" <<< "$out")" )\n'
    ),
    "grep-group-in-a-quoted-substitution-behind-a-comment": (
        '# it\'s\necho "n: $(grep -ciE "^ *(PASS|ok)" <<< "$out")"\n'
    ),
}

#: A shell reads the text, or bash expands a glob beside it.
EXPANDED = {
    "operand": "cat !(x)\n",
    "operand-beside-an-awk-program": f"{_AWK} !(x)\n",
    "plain-wildcard-beside-an-awk-program": f"{_AWK} *\n",
    "same-text-as-an-operand": "awk '!(a)' !(a)\n",
    "shell-body": "bash -c 'cat !(x)'\n",
    "eval-body": "eval 'cat !(x)'\n",
    "ssh-body": "ssh h 'cat !(x)'\n",
    "echo-piped-to-a-shell": "echo 'cat !(x)' | bash\n",
    "echo-written-to-a-script": "echo 'cat !(x)' > s.bash\n",
    "echo-output-run": "$(echo 'cat !(x)')\n",
    "heredoc-written-then-sourced": "cat > s <<'EOF'\ncat !(x)\nEOF\n. ./s\n",
    "operand-beside-an-awk-program-in-a-heredoc": (
        "cat > s <<'EOF'\nawk '{exit !($1<40)}' !(x)\nEOF\n. ./s\n"
    ),
    "awk-text-to-a-shell-in-a-heredoc": (
        "cat > s <<'EOF'\nawk 'BEGIN { print \"cat !(x)\" }' | bash\nEOF\n. ./s\n"
    ),
    "awk-is-a-function-in-a-heredoc": (
        "cat > s <<'EOF'\nawk() { eval \"$1\"; }; awk 'cat !(x)'\nEOF\n. ./s\n"
    ),
    "awk-in-an-unquoted-heredoc-with-an-operand": (
        "cat > s <<EOF\nawk '{exit !(1<40)}' !(x)\nEOF\n. ./s\n"
    ),
    # Without the operand that text was allowed before, and still is.
    "odd-quote-in-a-heredoc-beside-an-operand": (
        "cat > s <<'EOF'\n# it's\nawk '{exit !($1<40)}' !(x)\nEOF\n. ./s\n"
    ),
    "awk-is-a-function-beside-a-heredoc": (
        "awk() { eval \"$1\"; }; . /dev/stdin <<'EOF'\nawk 'cat !(x)'\nEOF\n"
    ),
    "echo-in-a-heredoc-that-runs-it": "cat > s <<'EOF'\necho 'cat !(x)' | . /dev/stdin\nEOF\n",
    "apostrophe-in-a-heredoc": "cat <<'EOF'\nit's\nEOF\ngrep 'a' !(x) 'b'\n",
    "apostrophe-in-a-comment": "# it's\ngrep 'a' !(x) 'b'\n",
    "apostrophe-after-a-command": "ls # it's\necho 'a' !(x) 'b'\n",
    "echo-is-a-function-that-runs-it": "echo() { eval \"$1\"; }; echo 'cat !(x)'\n",
    "echo-to-a-process-substitution": "echo 'cat !(x)' > >(bash)\n",
    "echo-in-a-group-piped-to-a-shell": "{ echo 'cat !(x)'; } | bash\n",
    "echo-in-a-group-written-to-a-script": "{ echo 'cat !(x)'; } > s; . ./s\n",
    "echo-output-sourced": ". <(echo 'cat !(x)')\n",
    "awk-prints-a-script": "awk 'BEGIN { print \"cat !(x)\" }' > s; . ./s\n",
    "awk-prints-its-argument": "awk 'BEGIN { print ARGV[1] }' 'cat !(x)' > s; . ./s\n",
    "awk-prints-a-variable": "awk -v 's=cat !(x)' 'BEGIN { print s }' > s; . ./s\n",
    "awk-writes-the-file": 'awk \'BEGIN { print "cat !(x)" > "s" }\'; . ./s\n',
    "awk-appends-to-the-file": 'awk \'BEGIN { printf("cat !(x)") >> "s" }\'; . ./s\n',
    "awk-writes-over-lines": 'awk \'BEGIN { print "cat !(x)",\n"a;b" > "s" }\'; . ./s\n',
    "awk-writes-a-variable": "awk -v 's=cat !(x)' 'BEGIN { print s > \"s\" }'; . ./s\n",
    "awk-writes-by-a-program-file": "awk -v 's=cat !(x)' -f p.awk; . ./s\n",
    "awk-runs-a-variable": "awk -v 's=cat !(x)' 'BEGIN { system(s) }'\n",
    "awk-piped-into-a-file": "awk 'BEGIN { print \"cat !(x)\" }' | tee s; . ./s\n",
    "awk-output-sourced": ". <(awk 'BEGIN { print \"cat !(x)\" }')\n",
    "grep-prints-a-here-string": "grep cat <<< 'cat !(x)' > s; . ./s\n",
    # What is printed comes back as a word: behind a compound command's own pipe, as the last
    # argument, in a variable, or through a substitution inside another.
    "echo-in-a-group-piped-on": "{ echo '!(x)'; } | while read x; do cat $x; done\n",
    "echo-in-a-group-piped-on-later": "{ echo '!(x)'; } 2>&1 | while read x; do cat $x; done\n",
    "echo-in-a-group-piped-on-next-line": "{ echo '!(x)'; } \\\n| while read x; do cat $x; done\n",
    "echo-in-a-while-piped-on": "while a; do echo '!(x)'; done | while read x; do cat $x; done\n",
    "echo-in-an-until-piped-on": "until a; do echo '!(x)'; done | while read x; do cat $x; done\n",
    "echo-in-a-for-piped-on": "for a in b; do echo '!(x)'; done | while read x; do cat $x; done\n",
    "echo-in-an-if-piped-on": "if a; then echo '!(x)'; fi | while read x; do cat $x; done\n",
    "echo-in-a-case-piped-on": "case a in a) echo '!(x)';; esac | while read x; do cat $x; done\n",
    "echo-first-in-a-subshell-piped-on": "( echo '!(x)'; a ) | while read x; do cat $x; done\n",
    "echo-in-a-function-piped-on": "f() { echo '!(x)'; }; f | while read x; do cat $x; done\n",
    "echo-in-a-function-substituted": "f() { echo '!(x)'; }; cat $(f)\n",
    "echo-in-a-coprocess": "coproc { echo '!(x)'; }; read x <&${COPROC[0]}; cat $x\n",
    "awk-in-a-group-piped-on": "{ awk 'BEGIN { print \"!(x)\" }'; } | while read x; do cat $x; done\n",
    "last-argument-of-echo": "echo '!(x)'; cat $_\n",
    "last-argument-of-grep": "grep -r '!(x)'; cat ${_}\n",
    "last-argument-of-printf": "printf '!(x)'; cat $_\n",
    "printf-into-a-variable": "printf -v x '%s' '!(x)'; cat $x\n",
    "echo-in-a-process-substitution-in-a-substitution": "cat $(grep . <(echo '!(x)'))\n",
    "operand-beside-a-silent-awk-and-a-script": f"{_AWK} f.txt && bash s.bash !(x)\n",
    "shell-body-beside-a-silent-awk": f"{_AWK} f.txt && bash -c 'cat !(x)'\n",
    "echo-to-a-shell-beside-a-silent-awk": f"{_AWK} f.txt; echo 'cat !(x)' | bash\n",
    "awk-file-operand-beside-a-script": "awk '{exit !($1<40)}' !(x) && bash s.bash\n",
    "glob-in-the-variable-spliced-into-an-awk-program": (
        "l='cat !(a)'; awk 'BEGIN{exit !('\"$l\"'<40)}' && bash s.bash\n"
    ),
    "awk-text-to-a-shell": "awk 'BEGIN { print \"cat !(x)\" }' | bash\n",
    "awk-argument-to-a-shell": "awk '{ print ARGV[1] }' 'cat !(x)' | bash\n",
    "awk-is-a-function-that-runs-it": "awk() { eval \"$1\"; }; awk 'cat !(x)'\n",
    "eval-of-an-awk-word": "eval awk '!(x)'\n",
    "substitution-in-the-program-beside-a-script": (
        'awk "END { exit $(cat !(x)) }" f.txt && bash s.bash\n'
    ),
    # A rule without an action prints the record, which the program can set.
    "awk-prints-the-record-it-set": "awk '{$0=\"cat !(x)\"} 1' f.txt > s; . ./s\n",
    "awk-prints-the-record-on-a-line-of-its-own": (
        "awk '{$0=\"cat !(x)\"}\n1\n{n++}' f.txt > s; . ./s\n"
    ),
    "awk-prints-the-record-before-a-block": "awk '$0=\"cat !(x)\"; {n++}' f.txt > s; . ./s\n",
    "awk-prints-the-record-behind-a-comment": (
        'awk \'{$0="cat !(x)"; x="{"} 1 #}\' f.txt > s; . ./s\n'
    ),
    "awk-prints-the-record-in-double-quotes": ('awk "{\\$0=\\"cat !(x)\\"} 1" f.txt > s; . ./s\n'),
    "awk-variable-in-a-program-to-a-script": (
        "awk -v 's=cat !(x)' '{ $0 = s } 1' f.txt > s; . ./s\n"
    ),
    "another-program-by-its-path": "PATH=. awk '{ exit !(x) }' f.txt\n",
    "operand-of-grep-behind-a-locale": "LC_ALL=C grep -E 'x+(b|c)' !(x)\n",
    "shell-body-behind-a-locale": "LC_ALL=C bash -c 'cat !(x)'\n",
    "awk-operand-behind-a-variable": "awk -v m=40 '{exit !($1<m)}' !(x)\n",
    "awk-runs-it": "awk 'BEGIN { system(\"cat !(x)\") }'\n",
    "substitution-in-the-program": 'awk "END { exit $(cat !(x)) }" f.txt\n',
    "operand-in-a-quoted-substitution": 'echo "n: $(grep -c "a" !(x) <<< "$out")"\n',
    "operand-two-substitutions-deep": ('echo "n: $(printf %s "$(grep -c "a" !(x) <<< "$out")")"\n'),
    "wildcard-in-a-quoted-substitution": 'echo "n: $(grep -c "a" * <<< "$out")"\n',
    "operand-behind-a-quoted-substitution": (
        'echo "n: $(grep -c "^ *(PASS|ok)" <<< "$out")" !(x)\n'
    ),
    "wildcard-behind-a-process-substitution": (
        "mapfile -t more < <(git diff --name-only main)\n" 'echo "n: $(grep -c "a" * <<< "$out")"\n'
    ),
    "wildcard-piped-in-nested-quotes-behind-a-process-substitution": (
        "mapfile -t more < <(git diff --name-only main)\n" 'echo "n: $(echo "a|b" | cat - *)"\n'
    ),
    "wildcard-after-such-a-text-behind-a-process-substitution": (
        "mapfile -t more < <(git diff --name-only main)\n"
        'echo "n: $(grep -ciE "^ *(PASS|ok)" <<< "$out")"; cat *\n'
    ),
    "wildcard-before-such-a-text-behind-a-process-substitution": (
        "mapfile -t more < <(git diff --name-only main)\n"
        'cat *; echo "n: $(grep -ciE "^ *(PASS|ok)" <<< "$out")"\n'
    ),
    "wildcard-piped-to-a-search-behind-a-process-substitution": (
        "mapfile -t more < <(git diff --name-only main)\n" 'echo "n: $(cat * | grep -c "a b")"\n'
    ),
    "searched-text-is-expanded-behind-a-process-substitution": (
        "mapfile -t more < <(git diff --name-only main)\n" 'cat $(grep . <<< "*")\n'
    ),
    "echoed-text-is-expanded-behind-a-process-substitution": (
        "mapfile -t more < <(git diff --name-only main)\n" "cat $(echo '*')\n"
    ),
    "echoed-text-is-run-behind-a-process-substitution": (
        "mapfile -t more < <(git diff --name-only main)\n" "echo 'cat *' | bash\n"
    ),
    # What a bare echo prints there is read back as names (xargs expands no star).
    "echoed-name-read-by-xargs": f"xargs cat < <(echo y{_SUFFIX})\n",
    "echoed-star-read-into-a-variable": "read -r f < <(echo '*'); cat $f\n",
    "echoed-star-read-into-an-array": "mapfile -t a < <(echo '*'); cat ${a[0]}\n",
    "echoed-star-read-by-a-loop": ("while read -r f; do cat $f; done < <(echo '*')\n"),
    "echoed-star-read-from-a-descriptor": "exec 3< <(echo '*'); read -r f <&3; cat $f\n",
    "echoed-star-read-in-a-substitution": "cat $(cat < <(echo '*'))\n",
    "echoed-star-appended-behind-an-input-file": ("read -r a < in.txt; echo 'cat *' >> s; . ./s\n"),
    "echoed-star-forced-into-a-file": "read -r a < in.txt; echo 'cat *' >| s; . ./s\n",
    "echoed-star-into-a-process-substitution": ("read -r a < in.txt; echo 'cat *' > >(bash)\n"),
    "echoed-star-in-a-group-into-a-file": ("{ read -r a < in.txt; echo 'cat *'; } > s; . ./s\n"),
    "wildcard-in-a-process-substitution": (
        "mapfile -t more < <(cat *)\n" 'echo "n: $(grep -ciE "^ *(PASS|ok)" <<< "$out")"\n'
    ),
    "echo-in-a-function-read-by-a-process-substitution": (
        "f() { echo '*'; }; while read x; do cat $x; done < <(f)\n"
    ),
    "echo-to-a-file-behind-a-process-substitution": (
        "mapfile -t more < <(git diff --name-only main); echo 'cat *' > s; . ./s\n"
    ),
    "echo-to-a-file-open-both-ways": "echo 'cat *' 1<>s; . ./s\n",
    # What a substitution prints is run by whoever reads it.
    "shell-given-an-echoing-substitution": "bash <(echo 'cat *')\n",
    "source-given-an-echoing-substitution": "source <(echo 'cat *')\n",
    "dot-given-an-echoing-substitution": ". <(echo 'cat *')\n",
    "shell-reads-an-echoing-substitution": "bash < <(echo 'cat *')\n",
    "echoing-substitution-kept-in-a-variable": "s=<(echo 'cat *'); bash $s\n",
    "echoing-substitution-given-to-a-function": "run() { bash \"$1\"; }; run <(echo 'cat *')\n",
    "tee-writes-what-a-shell-reads": "echo 'cat *' | tee s; bash < s\n",
    "dd-writes-what-a-shell-reads": "echo 'cat *' | dd of=s; bash < s\n",
    "loop-evals-what-it-reads": "while read -r l; do eval \"$l\"; done < <(echo 'cat *')\n",
    "loop-hands-a-shell-what-it-reads": (
        "while read -r l; do bash -c \"$l\"; done < <(echo 'cat *')\n"
    ),
    "eval-of-an-array-read-from-a-substitution": (
        "mapfile -t a < <(echo 'cat *'); eval \"${a[0]}\"\n"
    ),
    "quoted-substitution-in-a-shell-body": (
        'bash -c \'echo "n: $(grep -c "a" !(x) <<< "$out")"\'\n'
    ),
}


class TestQuotedTextNoShellReads:
    @pytest.mark.parametrize("text", NOT_EXPANDED.values(), ids=NOT_EXPANDED.keys())
    def test_in_a_command_it_is_allowed(self, project: Path, text: str) -> None:
        assert _bash(project, text) == Decision.ALLOW

    @pytest.mark.parametrize("text", NOT_EXPANDED.values(), ids=NOT_EXPANDED.keys())
    def test_in_a_written_script_it_is_allowed(self, project: Path, text: str) -> None:
        assert _write(project, text) == Decision.ALLOW


class TestAnExtendedGlobAShellReads:
    @pytest.mark.parametrize("text", EXPANDED.values(), ids=EXPANDED.keys())
    def test_in_a_command_it_is_refused(self, project: Path, text: str) -> None:
        assert _bash(project, text) == Decision.DENY

    @pytest.mark.parametrize("text", EXPANDED.values(), ids=EXPANDED.keys())
    def test_in_a_written_script_it_is_refused(self, project: Path, text: str) -> None:
        assert _write(project, text) == Decision.DENY
