# Callout: What stands behind a command handed over as one quoted text is judged apart

**Plan**: 00672

**Audience**: client projects

**`./run.bash h -m shell -a "grep -o '<[a-z]*>' o.log" > out.txt 2>&1; python3 read.py out.txt` is no longer refused in a project that holds a protected file** (issue #1164). The secret guard already read such a quoted text as a command of its own, but only when nothing stood behind it.

It now does so as well when the output goes into a file or through plain text filters (`| grep x | sort`), when further statements follow, when Ansible's own options follow, and for several such texts in one command. The rest of the command is judged beside each text, and it is allowed only if no part mentions a protected file. A text that a script on this machine runs is judged in the folder the statements before it lead to.

**Still refused:** a pattern without inner quotes (`bash run.sh 'grep -o x [a-z]*'`), and a command that hands the output to a shell or runs the file it was written to.

If you reported this, please try it on this version and say on the issue whether it is solved.
