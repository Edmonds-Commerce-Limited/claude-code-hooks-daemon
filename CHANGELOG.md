# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [3.88.15] - 2026-12-29

_Patch release: a project's own refusal keeps a teammate at work, and the hooks contract is up to date with Claude Code 2.1.358._

### Changed

- A refusal by a project's own handler when a teammate is about to go idle or closes a task now keeps the teammate at work, with the reason; until now it let the teammate go idle.
- The hooks contract is checked against the pages of Claude Code 2.1.358.

## [3.88.14] - 2026-12-29

_Patch release: a script that the secret file guard cannot read in full is judged by the protected names in it, false matches in shell scripts are narrowed, and an explained stop is no longer refused behind a very long entry._

### Changed

- A shell script, makefile or CI file that the secret file guard cannot read in full is still judged by the protected names written out in it, and can be refused now.
- An edit of a script without a file ending is judged like a write of it, and can be refused where it was allowed.
- The config review lists a handler that is switched on but takes its policy from a config section that is off, and recommends the section's switch.

### Fixed

- The notice that the hooks contract audit is old is shown in the daemon's own repository only.
- The advice after an upgrade offers no config key that a later release took away, and no recommended value of null. It tells a project to upgrade first only when its pinned release is older than the one that brought the key.
- The deployed init script is put in place with mode 755, so a checkout shows no changed file after an install or an upgrade.
- A fresh clone has the plan archive folders from the first commit. An archive folder is made inside the plan folder only.
- A session start reads only what can matter from a long transcript.
- A shell script with an escaped character in an expansion is judged in full, without a note.
- An Edit that puts the quotes of a script right is judged by the script as it then stands.
- A quoted text below a marker line of a merge conflict is read as without that line.
- An explained stop is no longer refused because a very long entry stands at the end of the transcript.

## [3.88.13] - 2026-12-29

_Patch release: two false matches are narrowed, and the plan and document gates judge a commit by a path in a variable when the same command gives it a plain value._

### Changed

- Plan and document gates read paths kept in a variable: a plain value set in the same command is written out.

### Fixed

- False match narrowed: a gh api read is not refused as a remote delete for the other statements of the same command.
- False match narrowed: showing lines by their number with awk beside a written Python program is not refused for the text of the program.

## [3.88.12] - 2026-12-29

_Patch release: the guard for protected files refuses more: a file pattern kept in a constant of a Python program is judged like the pattern in the call._

### Changed

- The secret file guard judges a file pattern that a Python program keeps in a constant like the same pattern in the call that uses it. A command or a script that was allowed before may be refused now if the pattern reaches a protected file. The callout in the release notes names the limits.

### Fixed

- Development only: a QA script that a test starts uses the environment that runs the tests, also in a checkout that has none of its own.

## [3.88.11] - 2026-12-28

_Patch release: the guard for protected files refuses less._

### Changed

- The daemon runs no garbage collection while it builds its handlers. Before, a start could hold a full collection that it did not need. The collector is on again as soon as the handlers are built, also when building them fails. This moves a collection out of the start; it does not remove it.

### Fixed

- False match narrowed: a quoted text that a shell script hands to a function of its own is no longer refused when no protected file fits it. The callout in the release notes names what is judged as before and the new known gaps.

## [3.88.10] - 2026-12-28

_Patch release: moved lines and folders in variables are judged._

### Changed

- Newly refused: an edit of a shell script that only moves or removes lines, when a line that reads files loses what ran in front of it.
- Newly refused: a shell script that reads every file of a folder which holds a protected file, when the folder stands in a variable the script sets to a plain text.

### Fixed

- False match narrowed: a text search behind `command`, `builtin`, `env`, `nice` or `timeout` whose text names `gh` commands is not read as a remote delete.

## [3.88.9] - 2026-12-28

_Patch release: finished clones with submodules can go._

### Changed

- `scratch remove-clone` takes a clone with submodules: each submodule is judged like the clone itself, and one that holds something that is only there keeps everything.
- Newly refused, beside lines a shell script already holds: a check that leaves a function or a loop which changes the folder, and a check that goes on in a next line that was there before.

### Fixed

- False match narrowed: an edit of a shell script that adds an `if` block, or a check that calls a function which only prints, beside lines the script already holds is not refused for those lines.
- False match narrowed: a `gh api` read whose address holds the answer of `git rev-parse` for one plain name is read as the read it is.

## [3.88.8] - 2026-12-27

_Patch release: the names a listing hands on are judged._

### Changed

- Newly refused: a command that is given the names of a listing, where one of them is a protected file and the guard can tell which names these are. A file pattern in the same place was refused before.

### Fixed

- False match narrowed: a plain `gh api` read whose address or output folder stands in a variable that was set to one plain word earlier in the same command is read as written.
- False match narrowed: an operator of a plain `awk` program that chooses between two values or multiplies is no file name pattern.
- False match narrowed: an alternative in the regular expression that chooses a later rule of an `awk` program is not taken for a pipe.

## [3.88.7] - 2026-12-27

_Patch release: a finished worktree goes when its branch may (#807)._

### Fixed

- `worktree-reap --reap --whole` also removes a finished worktree whose commit is on a declared integration line, a detached one whose commit a remote branch holds, and one named with `--only` whose branch `delete-branch` would delete. It says first how many git-ignored files go, and in which folders (#807, #1221).
- `worktree-reap` without `--whole` names the command for the worktrees it skips (#807).
- `delete-branch` says when the process in its way is the caller's own shell or session (#807).
- A last vote on a branch that ended twice with no answer can be asked for again after a time (#1223).
- False match narrowed: an edit of a shell script may repeat a line of the file while it adds a line that only tests, prints or returns (#1222).
- False match narrowed: the quoted pattern of a `git grep` in a written script is text (#1222).
- False match narrowed: the text of a quoted here-document that is written to a file, or read by another language, is not judged as a long-running command when another command stands behind it (#1224).
- False match narrowed: an `awk` program in such a text is no file name pattern (#1125).
- False match narrowed: listing, counting or printing files that `gh` downloaded, and a message about it, is not refused as a remote delete (#757).

## [3.88.6] - 2026-12-27

_Patch release: words of a note are no file names (#1216)._

### Fixed

- A word that looks like a protected name, such as `rows.go`, is no longer refused in a printed text with an apostrophe or anywhere in the body of a here-document that is only written to a note, when no such file is there (#1216).
- A line with a quoted star that is echoed beside an input redirection, as in `read -r a < in.txt; echo "all * done"`, stays text (#1125).
- A git format that begins with a star, as in `git log --format='* %s'`, is printed text (#1125).
- Lines that a `while read` loop only prints again, with each variable in quotes and only plain commands beside it, are text (#1125).
- The letters of a search option, as in `grep -nl`, are not read as the name of a file.
- Searches that take their patterns from a file are judged more closely.
- A `gh api` read whose output goes to a file named with a variable, as in `> "$d/job.txt"`, is no longer refused as a remote delete (#851).
- Printed text is judged more closely where a later command of the same text uses it.
- A text sent as a message within a time limit is read as a message.
- `issue-report` and `bug-report` name no session, also not in the log lines of a bug report.
- `bug-report` shows the last 100 log entries from INFO upwards beside the last 100 of all levels.
- A Python program in a command is read once, and leaves at most one line in the log when it cannot be read (#1214).
- Four test lines behind open code-scanning alerts compare whole values, and use a folder of their own for a temporary file (#1219).

## [3.88.5] - 2026-12-27

_Patch release: a quoted pattern inside a quoted command substitution is no file pattern (#1125)._

### Fixed

- A quoted pattern inside a command substitution that is itself in quotes, such as `echo "ok: $(grep -c "^ *(PASS|ok)" <<< "$out")"`, is no longer read as a file pattern (#1125).
- The same line stays one statement when the command also reads from a process substitution, as in `mapfile -t more < <(git diff --name-only main)`, and is judged piece by piece (#1125).

## [3.88.4] - 2026-12-27

_Patch release: a script that keeps a table in a here-document may check a changed copy with `bash -n` (#1211)._

### Changed

- A script that writes a row's value to a file and runs that file with a shell is refused also when the shell gets an option with a word of its own, such as `bash -o pipefail`, or an option with a plus, such as `bash +e` (#1211).

### Fixed

- A row with a file pattern in a quoted here-document names no file when the loop that keeps it as text gives a file made from it to `bash -n`, which only checks the syntax (#1211).

## [3.88.3] - 2026-12-27

_Patch release: the daemon's log keeps records from INFO upwards when debug records fill it (#1214)._

### Fixed

- `hooks-daemon logs -l INFO` still shows records from INFO upwards when many debug records came after them: they have 1000 places of their own in the daemon's memory. `-n` counts the lines of the level asked for, and `--follow` goes on when the buffer is full and says how many lines it could not show (#1214).

- For work on this repository: the half-second limit of a folder search is out of reach in every test, so a machine that stalls for a moment no longer fails a test through that limit.

## [3.88.2] - 2026-12-27

_Patch release: `secret_file_guard` leaves alone rows a loop only keeps as text (#1211) and type names a script only prints (#1212), and judges again two forms v3.88.1 let pass (#1210)._

### Changed

- A `gh` call in the program of `bash -c` that deletes or moves a remote branch is refused also when its words come from a variable or an argument the command itself sets (#1207).

### Fixed

- A program for another interpreter is judged again when a here-string hands it on or when it is printed behind a keyword such as `if`; v3.88.1 allowed both (#1210).

- A row with a lone `*` in a quoted here-document names no file when a `while read` loop only keeps the row as text (#1211).

- A type name with empty braces, such as `TokenField{}`, names no file in a string or a `-v` value of an `awk` program or in a quoted word of `printf` or `echo` (#1212).

- A quoted text that a command only prints and pipes into a line filter is allowed also with a locale in front of the filter, as in `LC_ALL=C sort`.

- For work on this repository: the targeted test selection picks the nearest tests of a widely used module and names those it leaves out, and a changed test file selects the tests that judge every test file (#1209).

## [3.88.1] - 2026-12-27

_Patch release: a `gh api` call that only reads is no longer refused as a remote delete (#1206), and `secret_file_guard` leaves alone regular expressions a script only compares (#1202) and edits that only move lines (#1203)._

### Changed

- An Edit of a shell script that turns a protected file pattern from plain text into a read is refused, as a Write of the resulting script already was (#1205).

- A text that goes through a line filter with an assignment in front of it, such as `LC_ALL=C sort`, into a shell is judged like the same command without the assignment (#1107).

### Fixed

- A `gh api` call that only reads is allowed in a command substitution behind a quoted text, in the condition of an `if` or a loop, and in the program of `bash -c` (#1206).

- A regular expression that begins with `.*` and is only compared in a bash script names no file, nor does the pattern of a `grep` in a quoted program (#1202).

- An Edit that only moves or removes lines of a script is allowed beside a pattern the script already held (#1203).

- A pattern whose file name begins with a quoted letter, such as `"$d/a$n".*.tok`, is read as the one name it is (#1203).

## [3.88.0] - 2026-12-26

_Minor release: the uncommitted changes of a finished worktree can go to the no-value vote (#1199), the daemon's background work gives way on a busy machine (#1201), and what a pipe hands to `xargs` is judged more exactly (#1167)._

### Added

- `branch-reject request --worktree <folder name>` puts the uncommitted changes of a finished worktree to the no-value vote, and `worktree-reap --reap --whole` removes the worktree with them after a no-value verdict (#1199).

- `daemon.input_validation.strict_mode` refuses hook input that does not have the expected shape, as the guide describes; nothing read the key before (#1196).

### Changed

- A sub-agent's branch with a remote copy is deleted without a vote when a declared integration line on the remote contains it, as any other branch is (#1200).

- The refreshes of the protected-file index run one after the other and share their listings, their git processes and those of the scratch clean-up run at low priority, and the clean-up a prompt starts begins within 20 seconds (#1201).

- A command that reads one folder is checked against the links of that folder only (#1001).

- A text picked by a line filter such as `grep` or `sort` and piped into a shell is judged (#1107).

- A list `xargs` takes from a file or a redirect is judged by the whole folder, whatever stands before the pipe (#1167).

### Fixed

- A text kept in a variable may hold a star; what the command does with the variable decides (#1107).

- Paths typed for `echo` or `printf` and files named for `ls` are judged by name in front of `xargs` (#1167).

- A printed text with many variables and a long `case` pattern are read in a time that grows with their length only (#1198).

- A sub-agent's merged branch stays while its remote copy holds other work that is not merged (#1200).

## [3.87.0] - 2026-12-26

_Minor release: lists of files are judged by the files they name, Python code beside shell is read as Python, and `files-in-git` says what of a folder git already holds (#1139)._

### Added

- `hooks-daemon files-in-git <folder>...` says for each file whether a remote branch, only local git, or nothing holds its content (#1139).

- `scripts/setup_worktree.sh --here` sets up the worktree it stands in and creates no branch and no worktree; the messages that send people there name this form (#781).

### Changed

- All staged files of a commit share one time limit in `staged_lint_gate`, and a file it ran out on is named as not checked (#1067).

- `transport on` and `transport off` say when they wrote the config line (#783).

- Only configured remotes are asked for their branches (#803), and a removal refused because a remote could not be read says so (#795).

- The branch guard counts open work by ancestry only, and its lookup of recorded merge proofs, which nothing ever filled, is gone (#1057). No count changes.

- Four more files the daemon makes again by itself do not keep a finished checkout of its own repository.

- `CLAUDE/core/Worktree.core.md` describes one daemon, the main checkout's (#1030).

- A relative copy target that leads from a scratch folder or a worktree into the main checkout's code is refused; one inside a scratch copy is allowed.

- What a Python here-document prints is judged when a second shell runs it, and a script with a quoted brace in a replacement is judged in full (#1190).

### Fixed

- A list of files is judged by what it names: tracked files, `git ls-files <folder>`, `find` with name tests, `grep --include` and `rg -g`, and names handed to a git command that opens no file.

- A star between a move into a folder and the move back is judged by that folder.

- A product (#1194) and a regular expression (#1195) in Python text are no file names, nor is a `case` in a program that a script writes (#1190).

- A bracket with a reversed range or a named class is one character (#1192).

- A comment added to a shell script is judged by itself (#1163).

- More Python programs that write a note are allowed (#1107).

- A message that quotes a git command can be told by any plain route.

- The plan helper can be reviewed and staged while the open pool is full (#1058).

- Python text nested past the parser's limit counts as unreadable.

## [3.86.0] - 2026-12-26

_Minor release: a commit is judged wherever it runs, a config ahead of its pinned release is not committed, a finished clone can be removed with its worktrees (#1135), and kept work that was finished elsewhere can go back to the vote (#1137)._

### Added

- `expected_version_commit_gate` (R-CONFIG-AHEAD-OF-PIN) denies a commit that brings a config key the release in `daemon.expected_version` does not start with; `hooks-daemon config-pin-check` names up to ten such keys at any time and counts the rest.

- `hooks-daemon branch-reject completed <branch> --commit <owner>/<repo>@<commit>` names the commit that finished kept work elsewhere and opens the next vote (#1137).

- `hooks-daemon scratch remove-clone` takes a clone anywhere in the project, together with its linked worktrees (#1135), and one that lies directly in `untracked/scratch` (#1113).

- `issue-validity N --claim` names the runner in a comment, and `--take-over` replaces another runner's claim (#1183).

- The session start names linked worktrees in scratch that are past their time limit.

### Changed

- The commit gates judge a `git commit` in a string or text another shell runs, and follow `git stage` as they do `git add`. A blocked term in other git metadata is found there too, and the host command guard reads text a shell takes as its input.

- The commit gates judge a project that is a folder of a larger repository.

- An install or upgrade that cannot record the new version, and would leave the config ahead of the old one, stops; an install from a branch only says so.

- The secret guard notes a bare protected name it could not place after a change of directory (#1184), and its warning on a written script names the cause (#1189).

- The warning about a filling pool of branches knows open pull requests (#845).

- A git command of the daemon that may write and runs out of time is asked to end before it is stopped.

### Fixed

- What a read-only `gh` command searches for is read as text (#1185).

- A message joined from single-quoted parts and apostrophes is one text.

- Python programs that write a note are allowed with `-I` and similar options, and with a plain reading command on the opening line (#1107).

- Names piped into a plain text filter are judged like the listing alone (#1186).

- A command handed over as one quoted text is judged apart from what follows it (#1164).

- A pattern in a quoted `[[ ]]`, `case` item or `(( ))` is no file pattern (#1188), nor is a test name pattern of `go test` or an escaped `\$*` in a script (#1190).

- A write target behind a pipe, or behind `cd sub || exit 1;`, is placed where the change of directory leads.

- `git worktree remove` with a variable the same command sets is judged on its path.

- Many dotted names, and many `eval` words (#1077), no longer make a command slow to judge.

## [3.85.0] - 2026-12-26

_Minor release: an old clone in scratch (#1113) and a tag that holds nothing (#957) can be removed when it is proven that nothing is lost, a project can run its own cheap checks at push time (#1015), and the branch commands can judge a second remote (#955)._

### Added

- `hooks-daemon scratch remove-clone <path>` deletes one old clone in scratch when nothing would be lost, and the session start names such clones (#1113).

- `hooks-daemon retire-tag <tag>` removes a local tag that holds nothing the default branch lacks (#957).

- `branches.push_checks`: a project's own cheap checks, run by the git pre-push hook (#1015).

- `--on-remote NAME` for `delete-branch`, `branch-sweep` and `branch-reject` judges a second remote (#955).

- The secret guard warns when a command runs an untracked shell script that names a protected file (#1084).

- The git pre-push hook warns when a push brings back a remote branch that a vote removed (#828).

### Changed

- `delete-branch --remote-only` prints the question that asks a human for a refused delete, with the words the answer has to use (#860).

- A typed `git worktree remove` follows the committed settings of the package manager for rebuildable directories (#956).

- The texts of the branch removal vote name the one copy a removal deletes (#866).

- The report after a merge takes five seconds at most and says when it is incomplete. In a new installation it runs behind the other handlers of the event.

- `init.sh`, `provision.sh` and `upgrade.sh` check that an answer from git is about the project's own repository (#1148).

### Fixed

- `git checkout --detach <commit>` is allowed beside other commands, with a variable, and in a worktree with changed files (#1074).

- The secret guard allows a note that is read back through a pipe of commands that run no file, or that follows a line of shell options (#1107).

- Text with a star may be written to a note by the note's absolute path (#842).

- The quoted pattern of `pgrep` and `pkill` is no longer read as a file pattern, and the options of a process search that take a value are known (#1181).

- A recursive search with an include filter is judged by the searched folder with any pattern (#214).

- `/hooks-daemon install` stops when one of its downloads does not succeed.

## [3.84.1] - 2026-12-26

_Patch release: a message that quotes a refused git command may stand beside other commands (#830), a note that Python writes is refused less often (#1107), and a recursive copy in a large project is judged quickly (#1067)._

### Changed

- A call refused as "not judged in time" names up to three finished handlers that took half a second or more, slowest first (#1067).

### Fixed

- `destructive_git` allows a teamchat message that quotes a refused git command also when other commands stand beside it, such as a `cd` before it or a pipe that shortens the answer (#830).

- The words of a `gh` title or body held in a variable are judged when a shell receives what `gh` prints (#830).

- The secret guard allows a Python program that writes a star into a note when the note's name stands in a variable, or when a command that runs no file stands beside the program (#1107).

- The secret guard no longer reads the `?` of `$?` as a file pattern after a `cd` that only the running shell can place, in a project with more than 16 folders that hold links.

- A recursive copy of several folders is judged in a fraction of a second in a large project: the list of links is checked once for each command (#1067).

- The guards that read which files a command writes see a write behind a `#` that belongs to a word, as in `echo $(date)#b > notes.md` (#842).

## [3.84.0] - 2026-12-25

_Minor release: some commit checks now reach a commit in a linked worktree, a plumbing commit, or the whole of an amended one (#1088, #1087, #1089). The guards refuse much less ordinary work, and many refusals now name the way on. Upgrades and the installer say what failed (#1175). An agreed branch removal no longer waits for a window (#1045)._

### Added

- `hooks-daemon branch-reject fold` appends the waiting branch removal records to the tracked ledger (#1054).

- A new session says in advance when the next direct push to the default branch will be refused (#993).

- An install or upgrade names each daemon-owned document that an earlier deploy left in `CLAUDE/core/` (#892).

### Changed

- The default of `branches.reject.refuse_after` is no limit, where it was 10. A branch removal the vote agreed on goes ahead at once; set the key to 10 to keep the old pacing (#1045).

- `staged_lint_gate` and `remote_docs_commit_gate` also judge a commit in a linked worktree (#1088). These two, the scan for blocked terms and the conflict-marker check also judge one made with `git write-tree` and `git commit-tree` (#1087). The scan for blocked terms reads the whole of an amended commit (#1089).

- The scan for blocked terms reads a commit message file after a move into another folder, on standard input, and behind a joined `-F` (#1176). It says so when a commit records a Git LFS pointer, whose content it cannot read (#1086).

- Every guard reads the options of a shell alike, so a command behind `bash -euo pipefail -c` is judged like one behind `bash -c` (#1090).

- `lint_on_edit` refuses an `Edit` only for the `shellcheck` and `ruff` findings it brings in (#1095), refuses no script for a finding of the level `info` or `style` (#1081), and shows findings in the scratch folder as a note (#1080).

- A script or program that is handed a folder with a quarantined file runs with a warning instead of a refusal (#1082). A script behind `uv run`, `npx`, `awk -f` and the like now draws the same warning (#935), and so does one after a `cd` that only the running shell can place, when the relative folder it is handed could hold a quarantined file (#990).

- `worktree-reap` removes a finished detached worktree at a clean merge of merged work (#887) or at an empty commit, and the whole form removes any finished worktree with only empty commits above its merged work, unless its own `refs/worktree/` or `refs/bisect/` names such a commit (#1174).

- `branch-sweep --clean --remote` and `delete-branch --remote-only` keep the head branch of an open pull request when only a release line holds its commits (#966).

- At the full branch cap, a branch that joins a stack within `branches.wip.stack_max_depth` may be made (#1169).

- `restart` fails when the daemon that answers was already running before it, and when the new one exits at once (#954).

- An upgrade stops before it changes anything when it cannot read the project's config, and before it deploys anything when git cannot name the installed commit or a state snapshot it takes cannot be written (#1175). It refuses a checkout of the daemon's own repository before it moves it (#1098).

- `mkplan.bash` and `mkroutine.bash` check that they work in the project's own repository, and stop before they write anything when they cannot confirm that (#1148).

- A `/release` message with a hedge, a hold or a condition above the command, or with the command quoted in a nested code block, approves nothing (#1179). A command on the first line counts as before, whatever stands below it.

### Fixed

- A failed `git` call in the hook and upgrade scripts is reported with git's own message, and not taken for an answer. The installer prints the reason when one of its checks fails, where it could stop without a word (#1175).

- In a project path with a space, an upgrade sets the hook permissions, copies the slash commands, and takes the hook scripts into its snapshot. These were the known issues of v3.83.1 (#1175).

- An upgrade, a repair and a rollback replace each hook script whole, so a tool call in that moment no longer runs half a script (#1049). The last line of `upgrade.sh` names the version that runs (#870).

- `provision.sh` syncs a clone that is too old to repair itself (#834) and keeps the files of its reading list (#827). A daemon older than the project's expected version leaves the `CLAUDE.md` block alone (#864), and the session start says when only a restart is missing (#1173).

- The skill's scripts name the main checkout when they run in a linked worktree (#953) and work in the daemon's own repository (#1097). Backups of replaced skills stay out of git (#891). A version range may start with `v` (#873).

- A `git diff` of the daemon leaves no `.git/index.lock` behind (#1100). Daemons on two hosts no longer act on each other's usage reading (#1166). Payload captures and the debug log no longer hold the fields the daemon adds itself (#986).

- The secret guard no longer takes these for a file pattern: a pattern in a script written with a here-document beside an `exec`, and text printed into a note beside `ls`, `git status` and the like (#842); text that is only shown or posted (#740, #745); a star in a note that Python writes and a regular expression in a Python program (#1107); a search pattern with a space (#1165); a quoted pattern handed to a script or to Ansible (#1164); more awk conditions beside a script (#1125).

- The secret guard judges `grep -rl x src | xargs …` by `src` (#1167) and a star after a first `cd` in the new folder (#1170), and shows both ends of a long matched word (#1047).

- The secret guard reads nested substitutions to the end, so a command behind them is judged (#1172). A quote in a shell comment no longer changes how it reads the lines after it (#842).

- `write_protected_paths` allows a value such as `'ext-dom:*'` (#829), `--cov=src` (#720), a quoted pattern in an `ssh` command line (#736), `git init` in the project's root (#1101), a message that quotes a refused command (#1109) and git listings with a pattern (#819). It no longer misses what stands behind an apostrophe in a comment or a here-document (#984, #982), or behind a `#` that bash reads as text (#1171).

- `destructive_git` allows a chain of branch switches (#815), `gh pr merge --delete-branch=false` (#738), a `gh api` read with its address in a variable (#851), and a message or reason that quotes a refused git command (#830). It takes a `gh api` method written with a wildcard as unknown (#837).

- The quarantine guard allows a `git grep` that leaves the quarantined files out, in every shape, and judges one with an exclusion and a redirect (#840). A command inside `bash -c` gets the verdict it gets on its own (#1090). `flaggable_content_channel_guard` no longer refuses a `git grep` for its quoted pattern (#1055).

- `bash_safe_mode` and `verification_result_gate` no longer count a listing of tags as a write.

- `branch_creation_guard` reads a variable the command sets itself (#1078), and says when no cap applies because the branch is made in another repository (#1112).

- A branch whose vote request was lost can be voted on again (#1048). The votes and removals name who decided (#847), which earlier keep counts (#823), and that the local copy goes first (#980).

- A refused or kept branch or worktree names what holds it: the setting (#1053, #808), the remote that was asked (#955), the worktree and the way on (#1056), and the scratch entries (#1061). `delete-branch` names each verdict as it falls (#818), and the help says what keeps a worktree (#1096).

- A parked branch stays in the parked pool when the sweep runs out of time (#824). A sub-agent is no longer told to delete the worktree it runs in (#1021). The hint about a missing ssh agent fits commands too (#863).

- With a git older than 2.31, `mkplan.bash` locks plan numbers across worktrees (#992). A plan's report may state a derived duration (#939).

- Three refusals name the condition that was missed and what to run instead (#1069, #1071, #1079). A play that was not checked names the missing vault key file (#1068).

## [3.83.1] - 2026-12-25

_Patch release: an upgrade could delete a folder outside the daemon when the project path contains a space, a tab, a line break or a glob character (#1177). Every release since February 2026 has this fault. If your path has such a character, upgrade straight to this release or a later one._

### Fixed

- The cleanup of old snapshots in `scripts/upgrade_version.sh` removes only snapshots. With a space, a tab, a line break or one of the characters `[`, `]`, `?`, `*` in the project path, it could delete a folder beside the project, or the snapshots of a neighbouring project, when that script was started by hand and more than three snapshots existed. A normal upgrade ends before this cleanup (#1177).
- The removal of outdated venvs during an upgrade takes only entries of the daemon's `untracked/` folder. With a tab or a line break in the project path, it could delete a folder beside the project, at any upgrade that found an outdated venv. Releases from v3.70.0 on have this fault (#1177).

## [3.83.0] - 2026-12-25

_Minor release: the automatic cleanup also removes a finished worktree on a detached HEAD, one day after a notice names it (#1155), and `worktree-reap --whole` lists what it would remove (#1140). The secret guard refuses a file pattern in a Python, Ruby or Node program that reaches a protected file (#1160), and takes much less ordinary text for a file pattern (#842, #1125, #1163). Read "Newly refused" in the release notes before you upgrade._

### Added

- `worktree-reap --whole` without `--reap` is the dry run of `--reap --whole`: one line per worktree, with the reason it goes or stays (#1140).

- A branch with hundreds of commits can be put to the removal vote. Commits another remote holds are left out, a long list goes into a file, and one line of the answer can cover many items (#1127).

- `hooks-daemon status` prints the version the running daemon has loaded, and warns when the code on disk is another one (#1085).

### Changed

- The automatic cleanup removes a done, clean and idle worktree on a detached HEAD inside the main checkout's folder, 24 hours after a hygiene line that was shown names it. `git worktree lock <path>` keeps it (#1155).

- The automatic cleanup and `worktree-reap --reap --whole` remove a merged or sub-agent worktree whose only loose files are copies of committed files, or files the daemon makes. It goes without a notice (#1073, #644).

- `worktree-reap --reap --whole` also removes a done worktree inside another one, and one whose branch was voted away (#1073, #1161).

- The secret guard matches a file pattern given to `glob` and its like in Python, Ruby, Node, Perl and PHP against the protected files, and refuses one that reaches a protected file (#1160). It also judges a bare pattern in a `bash -c`, `eval` or `ssh` program when the same word stands quoted in the command (#1162).

- An entry that `mktemp` makes in the scratch folder needs a time limit like any other (#1143).

- A sub-agent whose write was refused may not make the same edit in a clone it creates afterwards (#1111).

- The reasons given to `branch-reject request` are checked against the project's text rules before they are stored (#1152). A review record that a daemon with another record format wrote is refused (#895).

- A worktree removal no longer counts a tag or ref that the same command deletes or moves as holding the worktree's commit (#1121).

- `git stash push -m "$(git stash list)"` is refused; the listing inside it let it through before (#1114).

- `mkplan.bash` stops when the repository around a project copy ignores that copy, where it took a number from that repository before (#1148).

- The dry run of `branch-sweep --clean` says "would delete the branch …". A script that looks for the old words needs the new ones (#1093).

### Fixed

- The secret guard no longer takes these for a file pattern: a star in a shell comment (#1163), a quoted awk negation beside a redirection or a script (#1125), shell arithmetic (#1132), an awk program in a substitution, a search pattern after `--`, an unquoted heredoc that expands nothing, text echoed into a note, and a name a search leaves out (all #842).

- The secret guard judges the quoted command of `ssh` like the same command run locally (#842), warns on a computed group in a quoted value instead of refusing (#1133), and reads a trimmed variable as the variable.

- The quarantine guard refuses neither a run for an option that names a folder (#1082) nor a search of an unpacked folder because its scan stopped (#994).

- The guard for write-protected paths allows git queries over a loop variable (#1026) and `gofmt` without `-w` (#1124).

- The git guards allow `git checkout --detach` after another checkout (#1074), choosing a side of a conflict with line-ending attributes (#1115), the stash listing in a substitution (#1114), a search pattern with an escaped bar (#757), a text field of `gh api` that quotes a command (#735), and chained or redirected GraphQL queries (#851).

- The comment guards read no comment opener inside a string (#1159). `error_hiding_blocker` allows a silenced command whose exit status is tested, a restored line (#1076), and a discarded Go value known to be no error (#335). `sed_blocker` allows a message that only names the editor (#1153).

- `delete-branch` waits for a slow `git status` (#1116) and for a locked git config (#1110), and is no longer held by a background command that has ended (#1126).

- A branch review that gives no verdict says why (#903), and a removal decision that cannot be used opens a new vote (#1123).

- Expired scratch is removed before the cleanup counts finished worktrees, and that count stops after 20 seconds (#1142). The session's own scratch directory passes a session-id pattern (#1141).

- The deployed scripts ignore an inherited `GIT_DIR`, so a plan number or a remote no longer lands in another repository (#1158).

- `regenerate-docs` and `generate-docs` work in a linked worktree of a client project (#1151).

- `plan_number_helper` judges each statement on its own (#1120), and two `cron-pause` commands at the same moment both stand (#1070).

## [3.82.0] - 2026-12-25

_Minor release: the secret guard warns where it cannot tell what a command reads, and refuses only what it finds (#965, #1033, #1075). Ordinary text with a `*` or a `[` in it is no longer taken for a file pattern (#842). Read the cost in the release notes: a protected file reached in a way the guard cannot see is no longer stopped._

### Changed

- A command the secret guard cannot fully work out runs with a warning that names the word and the cause, where it was refused before. A protected path written out in the command is still refused, whatever else in it is unknown, and so is a recursive read the guard can place over a protected file. What such a command reads can reach the session's transcript (#965, #1033, #1075).

- The guard for quarantined review files judges a command by the file it names, whatever the program is, and warns on a tree it cannot place.

- A folder made through a variable the same command sets is judged by its value, so a scratch entry outside the four time-limit folders is refused there too.

### Fixed

- The secret guard reads as text what bash never expands to a file name: the patterns of `case` and `[[ ]]`, a quoted value that is only printed or compared, an alternation in an `awk` program, and Python source no shell can read (#842).

- A word with both a bracket and a backslash is no longer read as any file name, so a line such as `s[:a]+'x\n'` in a Python heredoc passes (#842).

- Escaped backticks in a double-quoted `gh` body or commit message, a `gh` title that quotes a git command, and a `gh api` text field filled from a file are read as text by the destructive git guard (#735, #737, #757).

- Each name of a brace group is judged on its own when scratch entries are made, so several valid ones in one command are allowed.

- A program run without arguments no longer makes two guards fail and refuse the command as a system error (#1134).

## [3.81.2] - 2026-12-24

_Patch release: removing a large finished worktree is no longer cut off after 30 seconds, and a worktree left half deleted is finished instead of stopping the whole cleanup (#1149). Anyone whose `worktree-reap --reap --whole` stopped with an error should upgrade and run it again._

### Fixed

- `worktree-reap --reap --whole` and the automatic cleanup give `git worktree remove` 300 seconds, and up to 1200 on a loaded host, instead of 30. A removal that is cut off all the same is reported as half deleted, with the reason (#1149, #1144).

- A half-deleted worktree is finished by the next run, by hand or automatic: its files are deleted and its registration is removed. The checks of a whole worktree apply. It stays while it holds an edited, staged or untracked file, a commit that has not landed, a lock, another repository or a running process, or when it may belong to the other side of a shared checkout (#1149, #1144).

- `worktree-reap --reap --whole` no longer stops with an error at a worktree it cannot read, a half-deleted one among them. That one gets a `KEEP` line with the reason, and the rest are judged (#1149).

## [3.81.1] - 2026-12-24

_Patch release: the move of old scratch entries that came with v3.81.0 no longer empties the scratch of a git-locked worktree (#1145). Anyone who ran v3.81.0 with a locked worktree that holds something in `untracked/scratch` should read the release notes._

### Fixed

- The move into `ttl-24h/` leaves the `untracked/scratch` of a worktree locked with `git worktree lock` where it is. While there is something in it to move, a prompt line names the worktree and says why, and the first cleanup after `git worktree unlock` moves the entries. In v3.81.0 they were moved, and deleted 24 hours later. Entries that v3.81.0 has already moved are not put back (#1145).

## [3.81.0] - 2026-12-24

_Minor release: every scratch entry has a declared time limit and is deleted once it has passed (Plan 00665); a worktree whose work has landed is removed whole, git-ignored files included (#1117); removing a worktree no longer drops commits only its reflog holds (#1118). The old scratch verbs, three handlers and the config keys that tuned them are removed; a config that still sets them loads with one warning per key. Move anything worth keeping out of scratch before upgrading._

### Added

- `hooks-daemon scratch new <name> --ttl <limit>` makes `untracked/scratch/ttl-<limit>/<unix time>-<name>` in the main checkout's scratch, from any linked worktree. The limit is one of 1m, 5m, 60m and 24h, and `--ttl` is required (Plan 00665).

- A time-limit sweep removes an entry once its limit has passed since the time in its name. It never removes an entry that holds a git repository, bare or not, and logs an expired one in `untracked/scratch-disposal-events.jsonl`. It also spares the daily directory of a session seen in the last 24 hours, and never empties an entry with a mount inside (Plan 00665).

- A move into `ttl-24h/` for whatever sits in scratch outside the four folders, from a migration date on. The date is 24 hours after the upgraded daemon first sees the checkout. It is recorded in `untracked/scratch-migration.json`, named on every SessionStart until then, and named once per daemon start on a prompt line. An entry moves at the first cleanup after it has been quiet for 60 minutes, and is removed 24 hours later. The old directory of a session seen in the last 24 hours and an entry a process works in wait, and an entry with a git repository stays; each is named in the daemon log (Plan 00665).

- `hooks-daemon worktree-reap --reap --whole [--only <name>]` removes a worktree whose work has landed, git-ignored files included, and moves its scratch entries into the main checkout's `ttl-24h`. Commits that only the worktree's history holds are pinned under `refs/reaped/<name>/<n>` for 14 days first. A registration whose directory is gone is removed alone, never by a prune that would take others with it (Plan 00665, #1117).

### Changed

- **BREAKING**: the automatic branch cleanup removes a worktree whose work has landed even when it holds git-ignored files. It is kept, with the reason, while anything is uncommitted or untracked, a process or an agent uses it, it is locked, it holds another git repository or a mount, its `untracked` is a link, or anything in it was written in the last 60 minutes. Before, an ignored file that was not a cache, build output or expired scratch kept the worktree (Plan 00665, #1117).

- **BREAKING**: `scratch.sweep.unowned_entry` defaults to `block`. A new scratch entry outside the four time-limit folders, or without a valid stamp, is denied under R-SCRATCH-UNOWNED-ENTRY. A Bash write is judged where the command's own `cd` leaves it; when that cannot be told, the guard warns and allows (Plan 00665).

- A `.scratch-keep` file and a tracked file that names an entry no longer keep that entry (Plan 00665).

- `scratch.untracked_ttl` and `scratch.untracked_default_ttl` still load without a warning, but no longer hold or time any scratch (Plan 00665).

- A session's scratch directory is `untracked/scratch/ttl-24h/<unix time>-s-<YYYYMMDD>-<session id>/` in the main checkout, a new one each UTC day. SessionStart names it, and so does a prompt line on the day's first prompt (Plan 00665).

- The scratch paths that guards and docs recommend all name a time-limit folder, so advice that is followed is not refused (Plan 00665).

- A plain `worktree-reap --reap` keeps a worktree that holds caches or build output, and names the `--whole` command that removes it (Plan 00665).

- `echd-capture` writes into the main checkout's `untracked/scratch/ttl-60m/`, and a capture is removed an hour after its command ended (Plan 00665).

- `project_containment` lets a session in a linked worktree write into the main checkout's scratch, once git proves which checkout that is (Plan 00665).

- `issue-report` refuses a reproduction that names a scratch path which cannot be made, and says how to make one (Plan 00665).

- `scratch new --purpose` and `--plan` are accepted for one more release with a warning, and are not recorded (Plan 00665).

### Removed

- The verbs `scratch-sweep` (with `restore`, `keep`, `held`, `restore-held`, `purge-archives`, `references` and `status`), `scratch-inventory-refresh`, `scratch retire` and `housekeeping --run`, and the option `scratch new --ttl-hours` (Plan 00665).

- The handlers `scratch_cap_guard`, `scratch_keep_marker_guard` and `scratch_inventory_refresher`, and the rule ids R-SCRATCH-CAP and R-SCRATCH-KEEP-MARKER (Plan 00665).

- The config keys `scratch.sweep.auto_apply`, `scratch.sweep.max_listed`, `scratch.caps`, `scratch.archive`, `scratch.keep`, `scratch.filing`, `scratch.max_ttl_hours`, `scratch.max_lifetime_hours`, `scratch.min_age_minutes`, `scratch.hold_max_bytes`, `scratch.hold_max_ids`, `scratch.hold_pass_max_bytes`, `scratch.background_record_max_age_hours` and `scratch.finished_quiet_seconds`. A config that sets one loads, logs one warning per key and ignores it (Plan 00665).

### Fixed

- `git worktree remove` and `rm -r` of a worktree are refused under R-GIT-WORKTREE-REMOVE-FORCE while only the worktree's own reflog holds a commit, for example one made on a detached HEAD or replaced by an amend or a rebase. The refusal names the commit and two ways on (#1118).

- `pipe_blocker` no longer hangs on a command that repeats a wrapper with an option many times before a quoted program (`env -a env -a … '…'`). Its check doubled its work at every repeat, so about 30 repeats held the hook for minutes; it now reads the words once.

## [3.80.17] - 2026-12-23

_Patch release, the hygiene release: the `delete-branch` batch proof shares its time fairly across branches and resumes across runs (Plan 00671, #1039); `scratch retire --worktree <path> <entry>...` removes only the named plain entries in a retired worktree, and `--worktree-manifest <file>` does that for many worktrees in one run (#1091). By class, in the maintainers' own 64-worktree measurement (posted on #596): the plain-content class (#1091) held 33 worktrees and was the only blocker in 5, and #1039 addresses the time-limit class; a session-named directory in a retired worktree (#1073) remains the only blocker in 8. One config key added under `branches.delete`; none removed or renamed; no handlers removed or renamed._

### Added

- `hooks-daemon scratch retire --worktree <path> [entry ...]` removes only the named plain entries of a retired worktree's scratch. Naming an entry is the caller's value call: it overrides "covered by no proof" and nothing else, so referenced, live, protected, stuck, non-plain, pinned, masked and keep-marked entries are never removed. The five-minute age rule applies (`--now` waives it), `--dry-run` says `would retire`, and each removal writes one event line (Addresses #1091).

- `hooks-daemon scratch retire --worktree-manifest <file>` applies that named-entry route to many worktrees in one run. Each line is an absolute worktree path, a tab, then tab-separated entries; a relative path or a line split by spaces is refused. One result table lists every (worktree, entry) as removed or kept with its reason. When the time budget ends first, the remaining lines are written to a new `<file>.remaining`, which is never overwritten (Addresses #1091).

- `delete-branch` records each completed holder check in `untracked/branch-inventory/superseded-proofs.json`, keyed by the branch tip, the holder and its tip, the scope, the admission config and the git version, so a batch proof resumes across runs and repeats no check for an unchanged tip. It runs proof slices back to back until every branch is judged, judges the branch with the least recorded progress first so no name at the end of a batch is starved, and prints `judged N of M branches, K holder checks recorded` after each slice (Plan 00671, #1039).

- New config key `branches.delete.slice_ceiling_seconds` (default 60; a value below the 20 s hook budget is rejected at config load). A slice that cut branches and recorded no holder check doubles the next slice's time, from the 20 s hook budget up to this ceiling (Plan 00671, #1039).

### Changed

- The plain "not merged" check of `delete-branch` runs over every branch of a batch before any holder is walked. A branch with a unique commit that changes a path no holder's history touches is refused at once as `not merged: <commit> changes <path>, which no holder's history touches` (Plan 00671, #806).

- A branch whose single holder check needs more than the slice ceiling is refused naming the branch, its shape (unique commits, merges, holders) and the ceiling. A branch left unjudged at the end of a slice says how many of its holder checks are recorded and that a re-run continues from there. One slice decides the batch once instead of once per branch (Plan 00671).

- The daemon's automatic scratch pass caps how much of its time budget one entry may spend, so one large entry no longer leaves the entries after it unjudged. An entry that reaches the cap stays STUCK and is named in the hygiene line, with the `hooks-daemon scratch-sweep` route that walks it (its budget is larger and `--budget-seconds` raises it); the STUCK list is capped at five names and said only when the set changes (Plan 00671).

- `scratch retire` reads per-entry pointer records for kept entries only, and never records an entry whose timestamps are racy, so a pointer made deep inside a recorded sibling still stops a removal (Plan 00671, #1051).

- `CLAUDE/development/RELEASING.md` states that every change reaches a release line through a branch and a `--no-ff` merge. Plan inspection reports and probe scripts from retired worktrees were filed under their plans (Plans 00652, 00658, 00662, 00665, 00671).

### Fixed

- A named directory that holds a session record is treated as a session directory by `scratch retire --worktree`, and its help names only a linked entry.

- `delete-branch` checks a holder at the commit its record is keyed on, so a holder that moves after the snapshot is judged on its live state; the last slice always reads refs, worktrees and the remote listing live again, and every verdict comes from that slice (Plan 00671).

## [3.80.16] - 2026-12-22

_Patch release: the scratch sweep holds finished entries in a restorable store; `scratch retire` removes the caller's own plain content and no longer classifies the whole scratch root to judge one entry; a branch-reject vote requested in another repository reaches its own store; `project_containment` judges a write after a conditional `cd` or assignment in every state; and naming the plan helper in a message is no longer new work at the branch cap. Three config keys added under `scratch`; none removed or renamed; no handlers removed or renamed._

### Added

- The scratch sweep has a hold store (slice S1 of #1060). A due UNCERTAIN top-level entry in a linked worktree's scratch root is moved into `untracked/scratch-held/` under a durable record instead of being left in place. `hooks-daemon scratch-sweep held [--json]` lists the holds and `hooks-daemon scratch-sweep restore-held <id> [--to PATH]` restores one. The held count and bytes show beside the scratch cap, against the store's own limits, and are not counted in the cap's totals. New config keys: `scratch.hold_max_ids`, `scratch.hold_max_bytes` and `scratch.hold_pass_max_bytes`. A full store refuses further holds and names restore as the route out; a pass past its byte budget skips and reports further holds, never deletes. Deleting expired holds is slice S2, planned for v3.80.17 (Addresses #1060).

- `hooks-daemon scratch retire <entry>` removes an entry of the calling session's own scratch directory when it is plain content (regular files, links and directories; no repository, no special file, one filesystem), even without a no-value proof. Each path is re-checked just before removal and content changed in the last five minutes is refused unless `--now` is given (Addresses #1050).

- A branch-reject request names its store on the prompt's second line, and the dispatch gate, binder, releaser and verdict recorder use that store once it checks out. The binder files a pointer in the session's own store, and the recorder logs a stranded vote at WARNING (Addresses #895).

### Changed

- `hooks-daemon scratch retire <entry>` judges only the named entries in full; every other entry is walked only for the git pointers that could lead into a named one. A dry run on a synthetic root of about 560 entries fell from 19 s to a few seconds (Addresses #1051).

- The liveness-unknown reason of the scratch guards names every unknown pid with its command name, made printable first, and a same-uid process holding only harmless capabilities is treated as plain own (Addresses #617).

- A chain-overrun deny names the running handler and the handlers that were not started.

- The released-tree test names a time-out as one, sizes its budget by reader count and clamps its load-scaled cap below the CI job limit.

### Fixed

- Naming the plan scaffolder in a message is no longer new work at the branch cap. The name is judged per simple command and the reading fails closed: a mention is harmless only in a known text position, and anywhere else counts as a run (Addresses #1058).

- A branch-reject vote requested in repository B and dispatched from a session in repository A is no longer refused with "no outstanding request carries nonce" (Addresses #895).

- Hold and restore sync both directories before the record that says the rename happened, refuse (rather than raise) when a step after the rename fails, remove an empty id directory, and log then drop a lost moving record on reconcile (Addresses #1060).

### Security

- Commit-time scans (content, staged lint, remote-docs provenance) cover every staged text file, renamed and type-changed files and names with trailing spaces included, and say so when a commit names another git location (`-C`, `core.worktree`, `GIT_COMMON_DIR`, `GIT_OBJECT_DIRECTORY`) instead of silently judging the wrong one. Before this release a renamed, type-changed or trailing-space-named file could be committed unscanned, `sensitive_content` included.

- `project_containment` reads a Bash command's variables in two states: where every conditional step ran, and where one did not. `cd <root> && out=../o.txt; printf x > "$out"` is denied, because the write lands outside the repository whether or not the `cd` succeeds. A target a state cannot place is allowed with one advisory line (Addresses #1033).

### Known issues

- Repeated `eval` prefixes make the Bash read walk's cost grow faster than linear, so a scaling test can fail on slower runners (#1077).

## [3.80.15] - 2026-12-22

_Patch release: a push from a linked worktree runs the merge-commit landing check again, which v3.80.14 skipped; a hook pinned to a long-path checkout's fallback socket finds the daemon's PID file; `delete-branch` proves a chain of rebuilt merges, and a branch left unjudged by a batch's shared time budget says so; a quoted argument to a script, and a literal assigned after a command in an `&&` chain, are read as what they are; the quarantine guard's give-up denies name their cause; and `scratch retire` no longer counts a finished background command as a user. No config keys added, removed or renamed; no handlers removed or renamed._

### Changed

- Every proven ref delete goes through the branch-delete executor's new `delete_proven_ref`: a plain ref by compare-and-swap on its proven tip with `--no-deref`, a symbolic ref by `symbolic-ref --delete`. A branch, or anything that is not a full `refs/<kind>/<name>`, is refused there. The orphan remote-tracking ref removal from v3.80.14 now uses it, and the call-site scan lists no exception for it. Behaviour is unchanged for operators (Addresses #1035).

- Every give-up deny of `quarantine_artefact_read_guard` records a `cause` in the verdict log: `word-placement-unresolved`, `link-walk-failed-closed` or `give-up-unclassified`. A link walk that failed closed used to log a null cause, which reads the same as a real reach (Addresses #1037).

- RELEASING.md Step 12.0 clones the release branch at its tip instead of checking it out in a just-made clone, which `destructive_git` refuses, and every `$PY` use resolves the interpreter in the same call (Addresses #1031).

### Fixed

- A `git push` from a linked worktree runs the merge-commit landing check again. During a git hook, git exports `GIT_DIR`, which overrode the `-C <dir>` the wrapper's worktree guard asked about, so the pre-push hook's call to the main checkout's wrapper was refused and the check skipped with a warning. The guard now drops `GIT_DIR`, `GIT_WORK_TREE`, `GIT_COMMON_DIR` and `GIT_INDEX_FILE` for its one git call. A regression from v3.80.14 (Addresses #1040).

- In a checkout whose path is too long for a Unix socket, a hook given only `CLAUDE_HOOKS_SOCKET_PATH` for the live fallback socket no longer reports "Hooks daemon not running". It now looks for the PID file beside that socket, as it already did with no override, and only when the discovery file names that same socket. An explicit `CLAUDE_HOOKS_PID_PATH`, a PID path short enough to stay in the checkout, and a project with no discovery file keep the default (Addresses #1022).

- `delete-branch` proves a chain of rebuilt merges one level at a time: a merge's parent also counts when it is one of the branch's own merges already shown to be rebuilt. Every level must itself be a clean merge; a level with a change of its own, or a topic the default lacks, is still refused (Addresses #1038).

- A branch that a batch's shared proof budget left unjudged is refused with a message naming the batch budget and the number of branches that shared it, saying it was not fully judged, and saying that one branch per command gives it the whole budget. It no longer says "retry". A branch decided alone keeps the old wording (Addresses #1039, part 1).

- A quoted literal argument to a script run (`python`, `node`, `ruby`, `perl` or `php` with a plain script file, or `python -m <module>`) is that script's data, so the command guards no longer read it as a command. Inline code (`-c`, `-e`), an unknown option, an argument that expands, and output piped to a program that may run it are still judged (Addresses #1032).

- A literal assigned after a command in an `&&` chain (`cd <dir> && O=<dir> && ... > $O/f`) is known to the rest of that chain, including a pipeline in it. It stays unknown after a `;`, a newline, `||` or `&`, and before the assignment. A braced `${NAME}` is still not read (Addresses #1033).

- `scratch retire` and the scratch sweep no longer hold an entry for a finished background command: a record whose Claude Code task output ends with `[exited with code N]` holds nothing. Task files are looked for under `$CLAUDE_CODE_TMPDIR/claude-<uid>`, then the system temp directory; any doubt keeps the 24-hour hold, and a task file that cannot be listed, opened or decoded is logged at warning. A retire's own background record also no longer holds the entry it retires in five more command shapes (Addresses #1017).

## [3.80.14] - 2026-12-21

_Patch release: a linked worktree never builds, starts or talks to a daemon; removing a worktree of the daemon's own repository deletes its regenerable runtime files; `gh api` calls that change branch protection or rulesets are no longer read as remote branch deletes, but a DELETE of either is still refused; relay deploys replace the binary atomically; and `delete-branch`, the quarantine guard and `branch-sweep` each get a fix. No config keys added, removed or renamed; no handlers removed or renamed. One behaviour change to note: a Claude session whose project is a worktree of the daemon's own repository now runs without the daemon's guards (fail open, with advice to run from the main checkout)._

### Changed

- A linked git worktree, or a clone of the daemon placed inside one, never builds a venv, starts a daemon or talks to one an older version left there. The hooks skip the relay and give the "Not active in this linked git worktree" advice before any start, and `bin/hooks-daemon` refuses every verb there with exit 5, so the pre-push check falls back to the main checkout. A Claude session launched with a worktree of the daemon's own repository as its project therefore runs without the daemon's guards (fail open, with advice to run from the main checkout), where it used to start its own daemon; sub-agents in worktrees keep the main checkout's guards. The release acceptance gate (RELEASING.md Step 12.0) runs in a scratch clone inside the main checkout instead of the release worktree (Plan 00670; Addresses #1020).

- In a linked worktree of the daemon's own repository, the removal gate (`worktree-reap`, `branch-sweep --clean`) treats these daemon runtime entries directly under `untracked/` as regenerable and deletes them with the worktree: `venv-*/`, `bin/`, `docs-qa/`, `*.lock`, `*.pid`, `*.sock` (only when no process holds it bound) and the interpreter and exec-bit caches. Anything a person put in `untracked/bin/` there is now deleted on removal. An entry that is a symlink or holds a git repository is still kept, as are every other name (spend ledger, cache sidecar, repair notes), everything outside `untracked/`, scratch, and every client project (Plan 00670; Addresses #1006).

- The same gate now also deletes, in those worktrees only:

  - the lint and test caches (`.mypy_cache/`, `.pytest_cache/` and `.ruff_cache/` at the root, and any `__pycache__/` outside `untracked/` holding only compiled files);
  - `src/*.egg-info/`;
  - `.claude/hooks-daemon/` when it holds only the `bin/hooks-daemon` link to the worktree's own tracked wrapper;
  - under `untracked/`: `lsp-venv` (a directory, or a link to a sibling `venv-*`), `relay-build/`, `qa/`, `logs/`, `branch-inventory/`, `sweep-cache/`, `truth-changes/`, `stop-events.jsonl`, `cleanup_status.json`, the `.venv-bootstrap-*` log and result, `events-*.location`, and the named cache files;
  - `tools/` holding only `shellcheck-*`;
  - `relay-repair/` holding only its own state, log and lock files while neither lock is held;
  - `release-artifacts/` when its body is the published body of the release it names and every other file is an asset of that release with the same GitHub sha256 digest (this asks GitHub, and keeps the entry when it cannot);
  - `agent-reports/` when each file is byte-identical to a blob already on `origin/main` or an `origin/release/*` line.

  Anything a person put in `untracked/logs/`, `qa/` or the other named directories (incident logs, for example) is now deleted on removal (Addresses #1006).

### Fixed

- R-GIT-PUSH-DELETE-REMOTE no longer refuses a `gh api` call that changes a setting and moves no ref (Addresses #1024; related: #851, #729, #757). That covers:

  - a branch's protection or one of its documented sub-paths (`required_status_checks`, `/contexts`, `required_pull_request_reviews`, `required_signatures`, `enforce_admins`, `restrictions` and its `apps`, `teams` and `users`);
  - a repository's or organisation's rulesets;
  - a POST, PUT or PATCH, with any field or `--input` body, sent to them, also under `timeout <duration>`. A DELETE of protection or of a ruleset is refused, because it removes the cover against force pushes and branch deletes. A ruleset DELETE used to pass as a plain non-ref call.

  A `branches/<name>/rename` route, a `git/refs` route, GraphQL, an expansion, a `..`, a second endpoint, and `timeout` in front of anything that can touch a ref are judged as before.

- The same guard no longer refuses a message whose `printf` or `echo` text names `gh` and a delete word when that text is piped only to programs that read it, such as `teamchat` behind `timeout` and `cut`. Text piped on to a shell or `xargs` is still judged (#757 class).

- An upgrade or provision while a hook runs through the relay no longer fails with `OSError: Text file busy`. Both relay deploy routes (build and download) wrote over the running binary in place. They now write the new relay to a temporary file beside it, make that executable and rename it over the old one, and a running relay keeps its old file. A deploy that cannot be put in place is reported as not deployed, with the "relay binary not updated" banner (repeated at the end of the upgrade), and leaves no temporary file behind. Where the relay path is a symlink (a symlink-mode worktree seed), the deploy now replaces the link with a real file, where it used to write through the link into the main checkout's binary. The advice in the banner, `bash .claude/provision.sh`, now also works while the relay runs, because provision goes through the same deploy (Addresses #528).

- `delete-branch` proves a branch whose only commits off the default are clean merges of parents the default holds (a `ci/<topic>` merge later replaced by another merge of the same topic) without the patch-equivalence search that ran out of time on it; a merge carrying its own change still refuses (Plan 00669; Addresses #806).

- `quarantine_artefact_read_guard` no longer denies a command whose argument holds a run of more than 255 bytes with no slash (a long `--reasons` text, for example): a path component past the file system's name limit names no file, so it is judged as missing instead of failing closed (Addresses #1023).

- `branch-sweep --clean --remote` removes a remote-tracking ref that no configured remote owns (left by a removed remote) when the default branch's tracking ref holds its tip, and the local default branch too when there is one, by compare-and-swap on the tip it proved; a symbolic one is removed without touching its target, and any other is kept with its reason. Such refs had no route before (Addresses #1025).

## [3.80.13] - 2026-12-21

_Patch release: `scratch retire` judges its own session first and no longer counts its own command as a user, install and upgrade exit 4 when the relay step fails, `verdicts.jsonl` and `stop-events.jsonl` record why a deny or stop went the way it did, the Stop path's git budgets follow host load, and a run of branch-hygiene and guard fixes lands. No breaking changes; no config keys added, removed or renamed; no handlers removed or renamed._

### Added

- `hooks-daemon acceptance-fixture setup|cleanup <N|title>` performs one built-in acceptance test's declared fixture as plain filesystem operations; the playbook prints a direct `probe` check for every SessionStart and UserPromptSubmit context test (Addresses #1000).
- `verdicts.jsonl` lines carry `cause` and `exc`, recording why a fail-closed deny did not judge the call; the chain's own denies are recorded under `chain` (Addresses #999).
- `stop-events.jsonl` lines record which route judged a stop (`route`, `payload_present`, `client_version`, prefix flags) (Addresses #948).

### Changed

- `scratch retire` walks the caller's session first, on budgets of its own (Addresses #975).
- `scratch retire` ignores its waiting processes' command lines and its own background `scratch retire` statements when judging an entry in use; a redirect of its output into the entry still holds it (Addresses #1017).
- Install and upgrade exit 4 when the relay binary step fails; the upgrade script tells that from an older target's gate stop (Addresses #977).
- The Stop path's git budgets lengthen with host load, and the worktree line names its own budget when it runs out (Addresses #767).
- The link index verify checks each listing's shape once, when it is made (Plan 00652; Addresses #1001).
- `review_round_advisor` keys a review on the dispatch declaration, not the first plan it cites (Addresses #1002).
- The stop-hook branch ladder names a `block` pool that refuses creation because of a stale member (Addresses #1010).
- The duplicate-branch hint never offers a branch that cannot land more work (Addresses #1011).
- `branch-park --superseded-by` accepts a ref in the branch's own history when every extra commit is a clean two-parent merge or a no-op (Addresses #1012).
- A branch refusal names a holder whose local copy is stale since the last fetch (Addresses #1014).
- A sub-agent in a linked worktree may write the main checkout's `untracked/scratch/` and `untracked/agent-reports/`; the scratch fix line names the wrapper by absolute path (Addresses #328, #1007).
- The goal ledger retires a plan the default branch has finished while the checkout is behind it (Addresses #1008).
- Pending release-note callouts are named by slug alone (Addresses #929).
- The daemon log path nothing wrote, and `CLAUDE_HOOKS_LOG_PATH`, are removed from code and docs (Addresses #999).

### Fixed

- `destructive_git` no longer reads a printed body that names a wrapper as a remote branch delete (Addresses #851).
- A here-string fed to a data receiver is data for the `gh` view comment guards (Addresses #1013).
- `worktree_file_copy` no longer reads a quoted path through an `install`, `cp` or `mv` directory as that command (Addresses #1009).
- `branch-sweep --clean --remote` keeps a remote branch a local branch is ahead of (Addresses #995).
- A reflog-only commit whose patch the default branch already carries is counted as saved (Addresses #832).
- Running out of time while wording a refusal logs at debug instead of printing a traceback; `worktree-reap --only` reads no other worktree (Addresses #811, #943).
- `branch-reject request` shows a control character in a commit subject escaped instead of refusing (Addresses #1016).
- The installed `PlanWorkflow.core.md` names `PlanJournalling.md` as text instead of a dead relative link (Addresses #916).

## [3.80.12] - 2026-12-20

_Patch release: worktree scratch can be disposed so a finished worktree can be removed, lint tools are found on the hook process's PATH, mkplan stops falling back silently, one open-pool count and threshold now serves the branch guard, branch-preflight and the banner, and a run of guard fixes (`write_protected_paths`, `secret_file_guard`, the quarantine guard, `delete-branch`, the pre-push hook) lands. No breaking changes; one handler key added (`handlers.session_start.pre_push_hook_gap_checker`, on by default) and none removed or renamed; no handlers removed or renamed._

### Added

- `hooks-daemon scratch retire --worktree <path> [--dry-run]` disposes of a finished linked worktree's scratch at once; `housekeeping --run scratch-sweep-apply` from the main checkout now also sweeps each linked worktree's `untracked/scratch` (Addresses #874, #596).
- SessionStart advisory `pre_push_hook_gap_checker` (on by default, never blocks) warns when `core.hooksPath` leaves the daemon's pre-push landing hook unable to run, and names the fix (Addresses #919).
- The session PATH of the connected hook process is stamped on every payload and searched by `lint_on_edit` and `staged_lint_gate`; a "lint tool not found" warning lists every directory searched (Addresses #825).

### Changed

- The branch guard, `branch-preflight` and the banner share one open-pool count and threshold; new work (a sub-agent dispatch or `mkplan.bash`) is refused at `branches.wip.cap` plus `branches.wip.creation_grace`, as a branch creation is (Addresses #763).
- `write_protected_paths` judges the operands after a command substitution as a second view of the command, refusing it if either view refuses (Addresses #982).
- A lint strategy with no findings exit codes reports exit 126 or 127 as "not checked" rather than a lint failure.
- An escape-hatch reason needs at least three letters or digits; a shorter one no longer opens a hatch, and a config exception with a short reason is reported as having "no usable reason" under strict mode (Addresses #936).
- `mkplan.bash` maps a common git dir that does not end in `.git` to its main checkout when one can be found, warns on stderr and uses the worktree's own config when none can, and warns when the scaffold-lock lookup fails (Addresses #987).
- R-GIT-PUSH-NON-MERGE-DEFAULT names `branches.mode: single-branch` for a repository that never uses pull requests (Addresses #918).
- A link-out deny names the link relative to the working directory for every path tool (Addresses #983).
- The quarantine artefact read guard's give-up denies say they are give-up denies and that no artefact was found (Addresses #998).
- `delete-branch` names why a branch's own remote copy did not prove the delete (Addresses #1004).
- The stop-hook branch ladder claims a merged-pool refusal only while the open pool is over its cap, as the creation guard does (Addresses #1003).
- The pre-push landing hook holds back a no-venv launcher's stderr until nothing has judged the push (Addresses #917).

### Fixed

- A failed `git rev-parse --git-common-dir` lookup inside a git checkout is fatal in `mkplan.bash` instead of silently using the worktree's own config (Addresses #981).
- `secret_file_guard` no longer reads a dotted id inside a diagnostic label in source (`error[<id>]`) as a path (Addresses #969).
- The spent-deadline re-check judges a path-named reader (`/usr/bin/grep`) by its basename and `find ... -exec <reader>` (Addresses #996).
- A branch the main session creates is no longer an agent branch; only a creator record naming a sub-agent, or the `agent-` branch name, makes one (Addresses #1005).
- Worktree scratch disposal keeps a project-protected entry that cannot be hidden, treats only the shipped secret patterns as licence to delete unread, and lands a nested store only when the index holds nothing HEAD does not (Addresses #874).

## [3.80.11] - 2026-12-20

_Patch release: the quarantine and secret-file guards stop refusing ordinary commands on a loaded host or a large tree. A scan stopped by its time or size limit, or by a directory removed while it was listed, warns rather than denies, while a reach the in-memory index already answers is still denied and the re-check never denies what the full evaluation allows. No breaking changes; no config keys added, removed or renamed; no handlers removed or renamed._

### Changed

- `quarantine_artefact_read_guard` and `secret_file_guard`: a scan stopped by its evaluation deadline, its directory cap or a link walk's budget is a doubt, so the command is judged on the protected paths its text names and is allowed with an advisory when it names none (owner rule 41) (Addresses #994).
- With no link index available, the guards walk the project for links rather than warning outright (Addresses #994).

### Security

- After a budget stop, both guards still deny a read operand the in-memory index places on a protected file with no walk: a file or glob a reader names, a directory a recursive search or tree copy reads, and in the quarantine guard a script run's operands (#911). Before this release the secret guard's deadline route checked literal names only, so `grep -r` over a directory holding a protected file was allowed with an advisory on a loaded host. A differential test pins that this re-check never denies what each guard's full evaluation allows (Addresses #994).

### Fixed

- A directory removed while the link index or the secret guard's link scan listed it no longer marks the tree unlisted, which had denied unrelated commands with "project too large to scan for links in full" (Addresses #994).
- The quarantine guard no longer denies script runs, binaries and upgrade commands whose words a deadline-stopped scan could not place (Addresses #994).

## [3.80.10] - 2026-12-20

_Patch release: the secret guard stops refusing harmless reads it could not fully judge (a budget-stopped or unknown read now warns, and a read reached through a link is named as one), `scratch retire` lets a session remove its own finished scratch, `delete-branch` accepts a branch's own live remote copy at its tip, a failed relay step makes provision exit non-zero, the quarantine guard stops denying script runs over a shell variable (a v3.80.9 regression), and several guards stop misreading quoted text, `gh api` reads and `make -C` clusters. No breaking changes; no config keys added, removed or renamed; no handlers removed or renamed._

### Added

- `hooks-daemon scratch retire <entry> [...] [--dry-run]` removes the named finished entries of the caller's own session scratch directory at once, judged fresh by the sweep's own verdicts and deleted only when disposable; every refusal names its reason (Addresses #858).
- `issue-report` accepts a `source_citation` in the daemon's shipped scripts (`scripts/`, `bin/` and the root scripts `install.sh`, `install.py`, `init.sh`, `provision.sh`, `daemon.sh`) as well as the Python source (Addresses #978).
- `relay_deploy --check --version-tag <tag>` reports a usable binary deployed for another release as stale (exit 4), and a successful deploy records the tag beside the binary (`hooks-relay.version`) so a rerun at the same version retries it (Addresses #968).

### Changed

- `delete-branch` widens the `remote-held` tier: it deletes the LOCAL branch when `<remote>/<name>` is at exactly the local tip in the live `git ls-remote` listing. An agent-created branch is never proven by its own copy, and the remote copy keeps its own guards (Addresses #817).
- `secret_file_guard`: a recursive or link-reached read that a budget stop (directory cap, deadline, link index overflow, stale or missed verify) could not judge now warns instead of denying, and the warning names the word and why the scan stopped; a literal protected path is still refused. A read reached through a link is named as one (Addresses #938, #952, #958).
- `secret_file_guard`: a file root is never walked for links; a glob character counts only when bash expands it (a quoted, escaped or special-parameter `?` or `*` is literal); the shell-body parser reads `$SHELL -c` and `sg GROUP -c` bodies like `bash -c` (Addresses #938, #952).
- `secret_file_guard`: a `gh api` jq filter behind `timeout` or holding a pipe or interpolation is read as a program, not a path (Addresses #961).
- `secret_file_guard`: a message-verb `teamchat` stage in a compound command is read as text, and a sourced file that can rebind `teamchat` keeps the message route off (Addresses #970).
- `secret_file_guard`: a dotted id prefix is an identifier, not a path (Addresses #969).
- `gh_issue_comments` and `gh_pr_comments`: a quoted mention of `gh issue view` or `gh pr view` is text, a quoted body fed to a shell or an interpreter stays code, and the guidance no longer offers `--comments` together with `--json` (Addresses #967).
- `destructive_git`: a read-only `gh api` call is no remote branch delete in a loop, pipe, `timeout` or redirect, a redirect target is a file name rather than an argument, and a dollar word after a redirect is skipped only in plain ASCII text. `-X DELETE` and an unresolvable method stay refused (Addresses #851).
- `provision.sh` exits 4 when the relay step fails, prints the step's output and the exact command to rerun, and says a still-serving older binary still serves hooks; `relay_deploy` never exits non-zero silently (new exit code 1) (Addresses #968).

### Security

- `secret_file_guard`: a string literal inside the innermost call that opens a file or builds a path is judged as a path, closing a miss for protected file names passed to such calls (Addresses #972).
- `write_protected_paths` reads make's short-option clusters (`-kC work`) and refuses a protected name after a `-C` directory given by a command substitution, closing two misses (Addresses #973).

### Fixed

- Quoted text that only mentions `gh issue view` or `gh pr view` is no longer denied as a view without comments (Addresses #967).
- A plain `cp <file> <destination>` is no longer refused as a recursive search over a protected file when the link walk runs out of time (Addresses #952).
- A lone `?` such as the `?` of `rc=$?` in a script is no longer refused as a glob (Addresses #938).
- A command after a move to an unplaceable directory is no longer refused when the link scan stopped on its cap or deadline (Addresses #958).
- A failed relay step no longer leaves provision exiting 0, and a rerun at the same version no longer reports "nothing to do" over a stale relay (Addresses #968).
- `quarantine_artefact_read_guard` no longer denies every script or program run whose operand or redirect target holds a shell expansion (a v3.80.9 regression): an output redirect target is not a read, and an operand only the running shell can place warns instead of denying, while a placed operand that reaches an artefact still denies (Addresses #988).

### Internal

- The redaction log tests mask only the placeholders the redaction emitted, and pin the term check apart from the structural check (Addresses #979).
- Plan 00662 is archived: every post-release unit is on the default branch.
- Release housekeeping: the vendored remote docs were refreshed for this release.
- A docstring example in `scripts/release/check_startup_budget.py` no longer names a real release version.

## [3.80.9] - 2026-12-19

_Patch release: a branch that only rescues existing work passes every creation pool, a teamchat release grant can run until the owner withdraws it, a declared human's verified yes approves a remote branch delete, an explained stop is read from the Stop payload, and several read and write guards stop refusing harmless shapes. No breaking changes; one new config section (`branches.rescue`) with defaults, nothing to migrate; no handlers removed or renamed._

### Added

- A rescue predicate and record (`branches.rescue`: `staged_cap` 3, `max_age_hours` 24): a branch created only to put existing work under a ref passes the open, dormant, parked and merged pools and single-branch mode, proven from git alone; staged-only rescues are capped (R-BRANCH-RESCUE-CAP) and every rescue is recorded with its proof in the removal ledger. The stop guard and `worktree-reap` stop flagging a commit whose patch is already on the default branch (Addresses #821, #832).
- A teamchat release grant may say `until withdrawn` and `uses unlimited`; the owner ends it with `/release withdraw`, recorded once by `release-authorise`. A dated grant is no longer capped at 7 days (Plan 00643; Addresses #768, #789).
- Plan QA check `niggle-number-unique` blocks a commit that gives two entries in one niggles ledger the same number (Plan 00649).
- Hybrid plan storage (`plan_workflow.storage: hybrid`): plan QA on the plans side judges the plans, `mkplan.bash` writes the index row with `hooks-daemon plans index-add`, a `commit-msg` hook adds `Plan-Commit` and `Plan-Number` trailers, `hooks-daemon plans state` prints a plan as a commit saw it, a code push publishes the plans commits it names, and a v3.79.0 `plans` branch is upgraded by the next `plans mount`. The default stays `tree` and this repository stays on it, so the hybrid code ships dormant (Plan 00649; Addresses #671).
- `hooks-relay --event <key> --untracked <dir>` finds its own socket so a hook command can call it without the bash forwarder; this release only recognises the form in the settings merge, the validator and the permission-surface strip. `hooks-daemon health` prints the share of calls through the bash forwarder (Plan 00652).
- `delete-branch --remote-only --approval` accepts a declared human's verified `yes`, `approve`, `approved` or `go ahead` under a thread headed `Delete <remote>/<branch> at <40-hex tip>`, and a refusal quotes the headline it read (Plan 00663; Addresses #937, #945).
- Plan 00658 records Phase 1 measurements, perf scripts with tests and the architecture roadmap (plan only).

### Changed

- `auto_continue_stop` reads the Stop payload's `last_assistant_message` first, trusted only from Claude Code 2.1.339 or later, and falls back to the transcript (Addresses #948, #949).
- An authorised release dispatches its own agents over the branch cap while `untracked/release-state.json` records a release; an isolated dispatch is still refused and the refusal names the dispatches that pass (Addresses #780).
- `worktree-reap` reaps a released integration line's worktree once merged into the live default and out of the active-wip ledger, and the dry run reads every check `--reap` reads (Addresses #962).
- A branch removal vote names, in the defender and decider prompts, that it measured against the local default alone and why (Addresses #963).
- `secret_file_guard` and `quarantine_artefact_read_guard`: a tar extraction reads only its archive, a recursive-read deny names its root, a signed or punctuated commit is not a reader, a link made earlier in the command is followed only by readers that reach it, and a directory handed to a script is read (Addresses #927, #853, #931, #933).
- Saved commits are judged by equivalence for the worktree-remove guard, `worktree-reap` and the stop guard: a patch already on the default branch or a declared line, or a clean two-parent merge of saved parents, holds nothing a removal would lose (Addresses #832).
- Remote host proof honours a plain `ssh` override with options and refuses a changed proxy however spelled, so a deploy-key ssh command no longer blocks `branch-reject request --remote-only` (Addresses #909).
- While the branch-removal ledger is tracked, the daemon appends to `untracked/branch-removals.pending.jsonl` instead and every reader merges both (Addresses #846).
- The `branches.home_commit` deprecation notice appears only when a config sets the key (Addresses #782).
- The "daemon version changed" advisory is held back while the upgrade's lock is live (Addresses #964).

### Fixed

- The daemon's debug log of a blocking response is built from the response text alone, so no secret term can reach it (CodeQL clear-text logging).
- DEBUG log redaction now cuts safely.
- `destructive_git` allows `gh alias list` and a message piped to `teamchat say`, and its refusal names the trigger it read (Addresses #757, #944).
- `find-plan` with tree storage takes the plan directory from the worktree's own config again; the main checkout's config only decides the storage mode.
- `branch-park --clear` of a record-only park drops the `parked` label at once (Addresses #947).
- `write_protected_paths` reads `go -C dir` and `make -C dir` as the directory the command runs in, not as a path it removes (Addresses #950).
- `secret_file_guard` allows a dotted identifier or id in source code that holds the protected word inside a longer identifier; it consults the project's protected-file index first, and warns instead of denying when the index is unavailable (Addresses #969).
- `branch-sweep`'s flag tuple carries an explicit type, so mypy 2.5 accepts it (Addresses #971).
- `plans mount` counts a v3.79.0 seed table only on its own rows, and the plan QA commit gate loads each ledger's index and write-ups.
- `auto_continue_stop` reads the version stamp without swallowing errors.
- `quarantine_artefact_read_guard` no longer reads the operand of `python -m MODULE ...` (for example `python3 -m pytest tests/`) as a script run over a whole tree.
- The script-run check treats `ash`, `mksh`, `csh`, `tcsh` and `fish` as shells: `ash ./x.sh dir` is judged as a program run, and `-c` inside an option cluster (`tcsh -fc`) is an inline body.
- `secret_file_guard` keeps denying a protected-name mention ending in a config or data extension (`config.secrets.yaml`, `app.secrets.json`) even when it sits inside source code (Addresses #969).
- The plan-workflow asset checker and the daemon upgrade detector log (at debug level) the unreadable config or missing lock they skip, instead of swallowing it silently.
- A commit that differs from a landed one only in whitespace is no longer called landed: the worktree-removal reason, the reaper and rescue check C require a whitespace-exact copy of the patch on a landing target, so an indentation change in Python is kept, not lost.
- The stop guard's lost-commit warning and rescue check C drop remote-tracking landing targets the live remote does not confirm, as the removal path does.
- A `/release withdraw` now ends the release-branch exemption an unconsumed or used authorisation gave, judged as Stage 0 judges it.

## [3.80.8] - 2026-12-19

_Patch release: branch-park writes nothing onto the branch by default, a stop says unchanged branch advice once, the branch removal vote measures against the fetched default and every integration line, an `rm -rf` of a worktree is judged like `git worktree remove`, and `worktree-reap` clears links, run logs and voted-out worktrees. No breaking changes; two config defaults change (`branches.park.commit` and `branches.park.push`, now `false`), nothing to migrate; no handlers removed or renamed._

### Changed

- `branches.park.commit` and `branches.park.push` default to `false`: `branch-park` records the park in git config only, leaves the branch tip untouched and pushes nothing. `--commit`/`--push`, or setting both keys to `true`, keep the old behaviour. Existing `Parked-Reason` commits stay harmless (Plan 00668; Addresses #391, #810, #653).
- Unchanged branch advice is said once: a main-thread stop says its advisory branch lines, the branch-pool warning and the unreaped-background-work reminder once per change in a session; the session-start `branch_sweep` report prints one pointer line when it would repeat what the session already saw; the pool ladder warning on tool calls is said once per level per session (a count or name change no longer repeats it), recorded on disk across daemon restarts; and the branch-creation principle is printed once per message. Blocking stops are unchanged and still give their full reason every time (Plan 00668; Addresses #391).
- `branch-reject request` fetches first and measures a branch against the local default, the remote's copy of it and every declared integration line, local and remote. Commits already held on any of them are no longer listed as the branch's own work. `delete-branch` checks a verdict against the same refs without fetching (Addresses #908, #809, #872).
- `worktree-reap` removes a gitignored symlink as the link alone, treats a gitignored `*.log` directly under `untracked/` as disposable, and accepts a recorded no-value verdict for the worktree's own branch at or after the judged tip as proof its commits hold no value (Addresses #696).
- CI runs the voted and approved delete suites beside an unreadable process of the runner's own uid, the case #876 fixed (Addresses #868).
- This repository's own project handler `ci_batching_guard` refuses `gh pr create` to `main` from a branch outside `batch/*` and `release/*` while another non-release pull request has CI queued or running, and advises on a push to a branch with an open pull request; `# ci-urgent: <reason>` lets a hotfix through. It is a project handler and does not ship to client installs (Plan 00653).
- Plan 00663 gains Phase 6: opt-in coordinator approval of a rhetorical branch removal, and `delete-branch --approval` accepting a verified human yes to a thread naming the exact branch and tip (plan only; Addresses #937).

### Fixed

- A recursive `rm` whose target is, or contains, a registered linked worktree of the repository is judged by R-GIT-WORKTREE-REMOVE-FORCE exactly like `git worktree remove` of that worktree. A variable assigned a literal earlier in the command is followed; a target led by any other variable is allowed with an advisory naming the worktrees it could reach; a variable after a literal stem (`build-$V`) is judged only against the entries that name can match; `**` is read as `*`, as bash does without `globstar` (Addresses #904).
- A merge after v3.80.7 shipped deleted the released `CLAUDE/UPGRADES/config-changes/v3.80.7.yaml` and re-created its staged copy. The released manifest is restored from the tag, so an upgrade across 3.80.7 again announces `branch_reject_dispatch_releaser`, and the staged copy is re-staged as v3.80.8, holding only the park-default changes; every pull request's integration leg was failing on it. `docs/guides/CONFIGURATION.md` no longer says the park defaults changed in v3.80.7.

## [3.80.7] - 2026-12-19

_Patch release: an upgrade from an old version no longer switches on handlers that did not exist there, the four branch tools give one verdict, human approvals read newer teamchat verify records, a `gh` command the guard cannot parse is no longer taken for a remote delete, and Code Mode REPL scripts are judged for protected paths. No breaking changes, no config changes required, no handlers removed or renamed._

### Added

- `branch_reject_dispatch_releaser` (PostToolUseFailure, on by default, silent) releases the dispatch record of a branch-reject reviewer or decider whose Agent call failed, so the same printed prompt is admitted again (Addresses #753).
- `secret_file_guard` and `quarantine_artefact_read_guard` judge a Code Mode REPL script on `PreToolUse:REPL` before it runs: a literal protected path, or a read call naming a DETAIL artefact, is denied. With `CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1` set, `secret_file_hygiene_checker` says at session start that paths computed at run time are not judged (Addresses #913).
- A teamchat `/release` line accepts `auto` in the bump position, meaning no explicit bump.

### Changed

- `branch-preflight`, `worktree-reap`, `delete-branch` and `branch-reject request` read a branch the same way, with three outcomes (merged, held elsewhere, remaining). Empty-tree commits at a branch top hold nothing and are dropped before every proof. The `park-carried` state is gone, and the pair-facts cache moves to version 7 (Plan 00666; Addresses #802, #812, #224).
- The branch-reject defender prompt names each earlier keep review once and quotes each distinct reason once, bounded at 4000 characters (Plan 00667; Addresses #880).
- The scratch-cleanup standing authorisation says a seat removes its own finished scratch with `rm` (at most 150 paths per call) and the sweep is the safety net (Plan 00627).
- A daemon restart formats only the daemon's own `<hooksdaemon>` block of CLAUDE.md; `markdown_table_formatter`, `format-markdown` and the injector keep another tool's generated block byte for byte (Addresses #920).
- A teamchat `/release` line with a symbol after its arguments is refused, and a refused line that still asks for a release refuses the whole message (version-shaped first words, a bare number, a split mode).
- Plan 00663 records the remote-delete agent routes for #605 (plan only). The vendored remote docs are refreshed, and the Claude Code version record carries the v3.80.7 entry. The release start-up gate's advisory note no longer names a release for #867, and `RELEASING.md` Step 1b shows `active-wip add` without the `--seat` flag the command does not take.

### Fixed

- An upgrade restores only opt-in handlers that existed in the version upgraded from; it used to write `enabled: true` for every opt-in handler added since, denying guards included (Addresses #897).
- A leftover `handlers.status_line.thinking_mode` or `status_message` block is accepted as retired instead of putting the daemon in degraded mode (Addresses #900).
- The upgrade relocates moved handler keys when there is no previous default config to diff against and on a rerun, backing up the config first when it rewrites it (Addresses #896).
- R-GIT-PUSH-DELETE-REMOTE refuses a `gh` command it cannot parse only when the text could carry a delete or a ref move (Addresses #757, #851).
- Human approvals accept a `teamchat verify` record with keys beyond the 13 the daemon reads; every key it reads is still required and type-checked (Addresses #906).
- The Code Mode script reader treats a `/` after a keyword (`return`, `typeof`, `case` and the like) as the start of a regular expression. It read it as division, so a quote inside such a regex made the whole script unreadable, and an inner `$` call in it (`hooks-daemon secret-meta` included) was denied (release review finding).

## [3.80.6] - 2026-12-19

_Patch release: the secret-file guard warns instead of denying when it runs out of time, a session holding a teamchat seat can no longer open a dialog nobody watches, the voted branch delete works for a non-root user, and the release start-up gate compares against the previous release. No breaking changes, no config changes required, no handlers removed or renamed._

### Added

- `seat_terminal_wait_guard` (PreToolUse) denies `EnterPlanMode` while a teamchat seat is connected (rule `R-SEAT-PLAN-MODE`; `ExitPlanMode` stays allowed), and `seat_permission_prompt_guard` (PermissionRequest, after `auto_approve_reads`) denies every permission prompt for a seat (rule `R-SEAT-PERMISSION-PROMPT`). Each deny names the route that reaches a human without blocking (Addresses #843).
- `ask_user_question_blocker` gains the option `deny_while_seat_connected` (default on): while a seat is connected `AskUserQuestion` is denied in every mode, a justified `ASKING BECAUSE:` question included (rule `R-SEAT-ASK-QUESTION`). Set it to `false` to keep the mode's normal rules (Addresses #843).
- The release start-up gate (`scripts/release/check_startup_budget.py`) measures the candidate against the previous release in the same window, interleaved, and refuses to measure (exit 3) when the host load per core is above `max_load_per_core`. New options `--baseline-ref`, `--baseline-source` and `--max-load-per-core` (Addresses #867).

### Changed

- The release start-up gate fails only when the candidate's median is slower than the baseline's by more than `baseline_margin_seconds` (0.05 s). The 2 s absolute budget is reported as a WARNING naming #867 and is advisory until #867 lands, when it becomes blocking again (`absolute_blocking` in `CLAUDE/Performance/startup-budget.json`). The baseline is the newest release tag merged into HEAD, the probed source is verified, and a failed baseline cleanup is raised (Addresses #867).
- The refusal of `worktree-reap` gives one agent route (inspect, land what is worth keeping, `rm` agent-only leftovers in a separate command, then `git worktree remove`), and no removal advice says a human must decide any more; a guard test fails the build if such wording returns. The standing authorisation for expired scratch no longer forbids `rm` of a seat's own scratch (at most 150 paths per `rm`) (Addresses #862).
- The voted delete's refusal names each process (pid and shortened command line) or recorded background command that holds the worktree, and `delete-branch --dry-run` reports the same blocker in text and in `--format json`, which also carries a `warnings` list (Addresses #869).
- `RELEASING.md` takes scratch paths from `scratch new`, never a fixed path, and records lessons from the v3.80.5 release. The remote docs vendored under the project are refreshed, and the Claude Code version record carries the v3.80.6 entry.

### Fixed

- The secret-file guard allows a Bash command it cannot finish judging, with a warning that it took too long, reached a size limit or hit an internal error and that only literal protected names were checked. A literal protected path or name is still refused on this path. `git merge` and `git pull` after a move are no longer read as a walk of the whole tree through its links; a merge strategy (`-s`, `-X`), `--rebase`, pull's `--upload-pack` or a global `-c` still are. A recursive read whose starting directory the guard cannot place is still denied until 3.80.7 (Plan 00664 phase 2a; Addresses #849).
- A remote `cd` in an `ssh` launched behind a wrapper (`timeout`, `env`, `nice`, `nohup`, `stdbuf`, `command`) is no longer read by the secret-file guard as a local directory move, which denied a later relative word as unplaceable (Addresses #848).
- A Stop or SubagentStop chain that overruns its dispatch budget is allowed, keeping the output of the handlers that finished and naming those that did not, instead of denied: every such chain holds a safety blocking handler, so on a slow host most stops were held. Tool-call chains are unchanged and still fail closed; their overrun is tracked with #852 (Addresses #800).
- The voted delete of a branch held by a linked worktree works for a non-root user: it judges the processes whose working directory can be read and, for one it cannot read (under `sudo`, setuid or setcap), prints a warning naming the pid instead of refusing. An unreadable background record, or a process table nothing could be read from, still refuses. This lifts the 3.80.5 known limitation (Addresses #868).
- Disposing of a merged worktree deletes its `untracked/scratch` only when the scratch sweep judges every entry DISPOSABLE. An UNCERTAIN or REFERENCED entry keeps the scratch and the worktree, and the report names the entry, its verdict and the first reason. The verdict is read from the readable process map, and one merged worktree whose classification raises no longer stops the sweep (Addresses #861).

## [3.80.5] - 2026-12-18

_Patch release: the scratch sweep no longer deletes entries it cannot prove disposable, and a voted branch delete no longer deadlocks on a branch held by a linked worktree. No breaking changes, no config changes, no handlers removed or renamed._

### Fixed

- The scratch sweep (`housekeeping --run scratch-sweep-apply` and the automatic branch-hygiene run) deletes only a DISPOSABLE entry. An UNCERTAIN or REFERENCED entry is kept and reported with its verdict and reason. The scratch cap guard treats the kept entries as space the sweep cannot free, so a cap they hold is an advisory, not a block (Addresses #857).
- A voted delete of a branch held by a linked worktree no longer deadlocks. When the vote approves removal and the holding worktree has no tracked change and nothing staged, no process has its cwd there, and no recorded background command names it, the worktree is detached at the proven tip and the branch is deleted. A dirty, in-use, moved or untracked-file holder is refused and named, and the main checkout is still refused (Addresses #816). Known limitation: as a non-root user the delete refuses every holder while an unreadable privileged process of your own uid (under `sudo`, setuid or setcap) is running; tracked in #868.
- A failed voted delete puts the worktree back on its branch, including after an exception following the detach (a git timeout, an OSError), which used to leave the worktree detached. The same undo covers the hygiene detach paths. A held branch whose vote does not carry reports the vote's refusal beside the worktree refusal (Addresses #833).
- The scratch sweep re-reads a worktree's git status right before deleting it, so a tracked edit written between classification and deletion keeps the worktree instead of being deleted with it (Addresses #822).
- `branch-reject request` admits a branch held by a linked worktree. It classifies as the stop-gate filing does, so the vote, the one route for such a branch, can start (Addresses #747).

### Changed

- `release_kept_branch` returns its report straight away when the branch delete is refused, with the worktree put back on its branch, instead of reporting a detach that no longer stands.
- `delete_branches` gains an `ignore_worktree` option that changes only the classification (a real delete still refuses a held branch at the delete step) and is rejected without `dry_run`.

## [3.80.4] - 2026-12-18

_Patch release: one fix (the instruction footprint's user scope), the release practice written down, and a stricter release-note callout schema. No breaking changes, no config changes, no handlers removed or renamed._

### Changed

- The release pre-push practice and the pinned upgrade route are written down in `CLAUDE/development/RELEASING.md`: the Step 12.0 gate runs in the release worktree on its own daemon, and the pending release-notes test runs before every release push.
- A pending release-note callout's plan line now names the issues an issue fix closes, and the holding-area test checks the shape of that line. `RELEASING.md` Step 5 runs that test before the callouts are folded in.
- The remote docs vendored under the project are refreshed, and the Claude Code version record carries the v3.80.4 entry.

### Fixed

- `docs-qa --footprint`, and the `docs-optimise` proposal built on it, read user-scope instructions (`CLAUDE.md` and `rules/`) from `$CLAUDE_CONFIG_DIR` when it is set, else `~/.claude`. Without the variable the footprint is unchanged (Addresses #799).

## [3.80.3] - 2026-12-17

_Patch release: four guard fixes (the re-land check, the secret guard, the chmod guard and the branch-creation guard) and one docstring correction. No breaking changes, no config changes, no handlers removed or renamed._

### Fixed

- Re-land guard (`R-GIT-PUSH-RELANDED-TOPIC`): landing a branch's original commits is no longer refused because another branch holds a later copy made with `git cherry-pick -x` that names the original. A copy with no such trailer is still refused, and the refusal now says which way round it may be (Addresses #793).
- Secret guard: a script that starts by changing to its own directory (`cd "$(dirname "${BASH_SOURCE[0]}")"`, the `$0` spelling in a script with a shebang line, or a `$(cd DIR && pwd)` lookup) is judged with that directory as its base, instead of being refused or only partly judged. A relative path that reaches a protected file is still denied (Addresses #739).
- `dangerous_permissions` (`R-CHMOD-WORLD-WRITABLE`) judges `chmod` on its mode operand only, so a safe mode on a path that looks like a mode is no longer refused. A world-writable mode is still refused wherever the options place it; a command that cannot be split into words, or whose chmod arguments hold a command substitution, is judged on its whole text as before (Addresses #791).
- Branch creation guard: a landing branch pushed before it exists locally, with no commits of its own, counts as unstarted work for `branches.unstarted_grace_hours`. Creating its local copy is no longer refused because of that same branch by the merged pool, the open pool or the active-wip ledger. An unreadable remote-tracking reflog is logged instead of swallowed (Addresses #797).

### Changed

- The disposal module docstring now states that a pushed declared integration line also proves a merge (Addresses #794).

## [3.80.2] - 2026-12-16

_Hotfix release: branch and worktree hygiene fixes found by dogfooding (the removal vote and backlog removals at the cap, refusals that list every valid route, `release/*` declared an integration line, merged worktrees reaped, branch delete, park, sweep and reap wording and proofs, the pre-push landing check, side checkouts mid-merge), shipping with one secret-guard fix (#728). No breaking changes, no config changes, no handlers removed or renamed._

### Changed

- Each branch-limit refusal ends with the same list of valid routes (land, merge into a declared integration line, `branch-reject request`, `branch-park`, ask the owner to raise the cap).
- This repository declares `release/*` an integration line, and a branch merged into a pushed integration line counts as merged, not open, in the branch pools; a branch behind the default is merged, not unstarted (#752, #730).
- Backlog removals that shrink an over-cap pool no longer count toward the removal-rate brake, which now counts per remote scope (#790).
- `delete-branch`, `branch-sweep --clean` and the remote-delete proof accept a branch whose commits all have patch-equivalent copies on another surviving remote ref (#628).
- Refusal and skip wording: a stale default names `git fetch`, a missing credential says `authentication failed`, a dirty-worktree reap names commit-and-land first, a sweep skip names the real keeper, a batch refusal names the holder in the same run, `worktree-reap --only` names a registered worktree outside its roots.

### Fixed

- Secret guard: a leading environment assignment no longer hides a trusted secret consumer such as `ansible-playbook --vault-password-file`; assignments that can steer execution or carry a protected path still deny (#728).
- The branch removal vote (`hooks-daemon branch-reject request <branch>`) runs over the cap (#747, #712), and read-only reviewer dispatches are no longer refused by the cap (#780).
- A merged worktree holding only regenerable leftovers is reaped with its branch (#760, #596).
- `worktree-reap` proves work merged into a pushed, declared integration line: a detached worktree by its commit, and a reaped worktree's branch by the same declared-line holder the reap judged.
- The remote-delete rule no longer refuses read-only `gh` statements or `gh` text in a search pattern; `gh release delete --cleanup-tag` is now refused (#757).
- `git checkout --ours/--theirs` on an untouched conflicted file mid-merge is no longer refused.
- The pre-push landing check runs from a linked worktree with no venv of its own (#784).
- `branch-park` refuses a branch that is already merged.
- `branch-sweep --clean --remote --apply` deletes a branch's local copy after its remote copy in one run.
- The merged-branch pool names a stale member of a same-tip group, with that member's own `branch-keep` remedy (#730).

## [3.80.1] - 2026-12-15

_Patch release: the scratch sweep frees space on desktop hosts again (#617, #732), the secret guard warns instead of denying a `Write` or `Edit` it could not finish judging (#516), and a worker seat may send a branch with no creator record to the removal vote (#764). No breaking changes, no config changes, no handlers removed or renamed._

### Changed

- `secret_file_guard`: a `Write` or `Edit` the guard could not finish judging is allowed with a "could NOT fully judge" warning that names what went unjudged, instead of being denied as `R-SECRET-SCRIPT-AUTHOR` (scripts) or `R-SECRET-READ` (other files). The cases are: the scan deadline passed, a size limit was reached, text could not be read or parsed, the scan failed internally, or a word could not be placed (after a computed change of directory, behind a link that could not be followed, at an uncertain recursive-read root, or inside spans nested too deep). For a script the warning adds that its content is not judged again when it runs. A write in which the guard finds a protected path is still denied; fully judged writes and Bash commands are unchanged (#516).
- The scratch sweep counts real disk use against the bytes cap, so sparse files no longer hold it at block over an almost empty disk; the filing hint still judges apparent size (#617, #732).

### Fixed

- The scratch sweep removed nothing on a desktop host: an unreadable process of your own (a non-dumpable desktop agent) marked every entry STUCK and `scratch-sweep-apply` refused the whole run. Such a process, when every uid it runs with is yours and it holds no capability (permitted or ambient), is now named in the sweep's notes (up to five pids, then a count), and an entry only it could be working in is removed once its inactivity TTL expires; an entry due only because its maximum lifetime ran out is held as STUCK while such a process exists, at the sweep and again at `--apply`, so an entry still being written to is never removed. An unreadable process that may hold more privilege (sudo, setuid, file capabilities) still leaves liveness unknown (#617, #732).
- Test: the owner merge record concurrency test asserted that every simultaneous writer lands, which the record's bounded lock wait does not promise on a loaded host. It now asserts that each writer either lands or logs its skip and the record holds nothing else, plus that with an unexhaustable wait every writer lands (#748).
- `branch-reject request` refused a worker seat for a branch with no creator record (a remote-only branch, whose record went with the local branch, or one made before records were written), so such a branch could reach the vote only through a coordinator in the same repository. A worker seat may now request it; a branch recorded to another seat is still refused, and the vote is unchanged (#764).

### Internal

- Release housekeeping: the vendored remote docs were refreshed for this release.
- `secret_file_guard`: removed the deny path for a script whose words the guard could not place, which no `Write` or `Edit` can reach since the give-up warning (#516), with its helpers; corrected two docstrings that still described a deny. No behaviour change.

## [3.80.0] - 2026-12-13

_Branch hygiene made whole (Plans 00656, 00665): a merged branch, its remote copy and its idle worktree are removed by the daemon only once a loss check, read last, proves nothing would be lost; a typed branch delete (git or `gh`) is refused and every delete goes through `delete-branch`, which applies one merged proof; and the branch pools count exactly what the guards enforce. Also: merge-commit-only landings enforced from the shell, `gh` and a pre-push hook (Plan 00655, #629), due scratch deleted outright with the archive store retired (Plan 00657, #632), a multi-user-safe scratch sweep (#617), recursive reads judged with certainty (Plan 00664), `human_approval_check` disabled by default (Plan 00634), a daemon that never commits CLAUDE.md (Plan 00660, #648), single-branch repository mode (Plan 00654, #616), agent worktrees seeded from the fetched remote default (Plan 00661, #655), and release authorisation consumed only at Stage 0, with standing grants (#646). The default `branches.wip.stack_max_depth` drops from 5 to 2; a config that sets it keeps its value. No config change breaks an existing config; no handlers removed or renamed._

### Added

- `forge_settings_advisor` (SessionStart, on by default): names GitHub settings that undo merge-commit landings (#629).
- A git `pre-push` hook the daemon installs into the clone's own hooks directory: refuses non-merge commits and re-landed topics on the default branch, fails open (#629).
- Rule R-GIT-PUSH-RELANDED-TOPIC: a push to the default branch that re-lands another branch's commits under new ids is refused (Plan 00655).
- `ancestry_preserving_merge.options.allow_direct_commits` (default false): the owner's opt-in for direct commits on the default branch (#629).
- `branches.holder_namespaces`: remote ref namespaces that hold a branch's work, default `refs/heads/*` only; any other namespace loads with a deprecation warning (Plan 00656, Plan 00665).
- `branch-sweep` lists branches held on remotes other than `branches.remote` in an "On other remotes" section and in `--json`, report only, never in the pools (Plan 00665 G2).
- Automatic hand-over: merged branches, their remote copies and idle merged worktrees are removed at most every ten minutes, with one line naming what went (Plan 00656).
- `scratch-sweep purge-archives` and `scratch-sweep references`; the `scratch-reference` docs QA check blocks new concrete scratch paths in tracked markdown (Plan 00657).
- Scratch deletion events in `untracked/scratch-disposal-events.jsonl` (Plan 00657).
- `branches.mode: single-branch` and `branches.ephemeral_ttl_hours`: an owner who works on the default branch alone commits and pushes there, named branch creation is denied (R-BRANCH-SINGLE-BRANCH-MODE) and worktree sub-agent branches must land within the TTL (Plan 00654, #616).
- Standing release grants: `/release grant <minor|patch>[,...] [accept-wip] until <time> [uses N]`, redeemed per release by `release-authorise --args` (#646).
- `scratch.sweep.auto_apply` (default true): the automatic branch-hygiene run also deletes expired scratch; opt-in `scratch.finished_quiet_seconds` (Plan 00656).
- `worktree_create` option `seed_from` (default `remote`; `head` keeps the old start point) (Plan 00661, #655).

### Changed

- **BREAKING (workflow)**: `ancestry_preserving_merge` blocks every squash route, fast-forward landings, cherry-pick and rebase on the default branch, `gh pr merge -s/-r` and squash/rebase/linear-history forge settings; the `MUST_SQUASH_BECAUSE` escape hatch is removed; a no-op rebase stays allowed (Plan 00655, #629).
- Process docs land work with `git merge --no-ff`; `llm_qa.py main-moved` prints that command (Plan 00655).
- `housekeeping --run scratch-sweep-apply` deletes every due entry outright, with one progress and one event line each (Plan 00657, #632).
- `worktree-reap --reap` and `branch-sweep --clean --apply` delete a proven-merged worktree's untracked leftovers with it (Plan 00657).
- Over `branches.wip.cap`, Agent/Task dispatches, new plans and the stop are refused as well as branch creation, except that a coordinator seat's stop is let through when every over-cap branch is named in a waiting teamchat question (#663); under it, dormant and merged pools only warn; each pool warning is said once per change (Plan 00656).
- Remote and local deletes prove a branch merged by ancestry of the live default branch only (Plan 00656).
- `human_approval_check` ships disabled; coordinator SessionStart notes are one-line pointers to the `teamchat:coordinator` skill (Plan 00634).
- `scratch-sweep` skips other users' unreadable processes (never the checkout owner's), indexes held paths once per process-table read, prints progress on stderr and resumes a cut-short walk (#617).
- The daemon never commits CLAUDE.md: on a home branch in feature-branch mode a stale block is reported, elsewhere it is written uncommitted; `branches.home_commit` is deprecated and has no effect (Plan 00660, #648).
- A new agent worktree branch starts at the freshly fetched remote default branch with `--no-track`, falling back to the last-fetched ref, and to local HEAD only when there is none (Plan 00661, #655).
- A seed entry whose source is absent from the main checkout no longer refuses worktree creation: it is skipped and named in the WorktreeCreate output, and `check-worktree-seed` lists it as missing; an entry that exists but cannot be placed is still refused (Plan 00665 G5).
- A teamchat `/release` line counts on any line of its own; the authorisation is consumed only when Stage 0 passes (#646).
- A merged worktree holding only untracked scratch past its TTL (no `.scratch-keep` marker, nothing untracked outside the scratch root, no tracked change) is removed with it, nothing evacuated or archived (Plan 00665 B12).
- The destructive-git deny path caches the meta-worktree spec: a deny costs about 1 ms instead of about 140 ms (Plan 00652).
- A merged delete prints no restore line on any path; it reports one line naming the branch, its short tip and the ref that holds it, and a remote delete reads the remote's default branch live every time, refusing when it moved or cannot be reached (Plan 00665 A1, A13).
- A typed remote delete is refused in every spelling, merged or not: `git push --delete`, `-d` or `:<name>`, `gh api -X DELETE …/git/refs/heads/<name>` and `gh pr close|merge --delete-branch` (R-GIT-PUSH-DELETE-REMOTE). Each refusal points at `hooks-daemon delete-branch --remote-only <name>`, which proves the branch merged by ancestry of the live default and deletes only that tip; a branch it cannot prove goes to the no-value vote or a human approval (Plan 00665 A2).
- `delete-branch --remote-only <name> --approval <event-id> --approval-team <team>` deletes one unmerged published branch on a verified human approval, for the exact branch and full tip, used once and leased on that tip (Plan 00665 A6).
- No cleanup path removes a branch or worktree while its agent is live (a running work-queue record, a worktree lock, a process inside it, or a fresh branch with no commits of its own); an unreadable queue or process table keeps it (Plan 00665 B10).
- `branch-park`: the park push has its own load-scaled limit (300 s, up to 900 s) for a slow pre-push hook, and a timeout keeps the park locally with the retry command; a "superseded" reason needs `--superseded-by <ref>` that holds every commit of the branch (Plan 00665 D2, D3).
- A branch keep or completion record stamped more than a day in the future lapses at once instead of holding until that date (Plan 00665 D7).
- `delete-branch --remote-only --dry-run` judges each branch by the remote proof and the no-value route and deletes nothing; a branch-reject reviewer's or decider's verdict is no longer withdrawn by the report-size cap; pull request state is read through any ssh Host alias of GitHub; branch-sweep reports stale remote-tracking refs as already gone instead of pooling them (Plan 00665 A8, A9, A10, A14).
- The scratch sweep asks git each question once per run; a dry sweep here fell from 64 s to 24 s (Plan 00656).
- Release process: `invoke.sh` records the release route and Step 13 checks it (#657); Step 13 refuses a stale config surface snapshot (#672).
- The full CI tier runs every code-tier QA tool, not only the targeted set (N957, #675).

### Fixed

- In a self-install checkout, `untracked/screen-build/` and `untracked/contract_staleness_cache.json` no longer block removing a merged, clean worktree (Plan 00665 G8).
- A `git branch -m/-M/-c/-C` (or `--move`/`--copy`, or the one-argument rename) onto a name a remote holds clears the branch's creator record instead of carrying it onto a teammate's branch name, whoever pushed that remote name (Plan 00665 A7).
- Branch hygiene's automatic run prunes stale worktree registrations whose directory is gone on this side and whose origin marker names this side, naming each in its report line, and spares every foreign-side or unverifiable registration (#651, Plan 00665 B4).
- The idle-agent-worktree reaper, the branch handover and the WorktreeRemove handler read a worktree's loss check again as the last step before removing it, and the first two delete a proven-held worktree's disposable leftovers (stale reports; never in-TTL scratch) instead of keeping it forever (Plan 00665 B11).
- Pool counting: a kept merged branch leaves the merged cap's count (its line names the keeper and date) and lapses under one shared rule; a merged branch is never held open as "unstarted" (young-branch deletion protection is unchanged); the default `stack_max_depth` drops from 5 to 2 so a chain cannot stretch the open cap (a written config keeps its value); the stop guard holds the open pool only past `wip.cap` plus `creation_grace`, like the creation guard, and states it when it cannot judge; the dormancy `warn` advisory fires (Plan 00665 C2, C4, C6, C7, C9).
- A stack bottom held only by its child's remote branch is handed over and removable unless an open pull request names it as head or base; hand-over removal, `worktree-reap` and `branch-sweep` share the rule, and unreadable pull request state keeps the bottom, with `worktree-reap` printing why (Plan 00665 C8).
- `delete-branch` with several local names deletes the proven ones, reports each refused name with its reason and exits 1 if any was refused; every check runs before any delete and `--dry-run` decides per name the same way. The pool-pressure advisor's pools can be injected, so the hostile-input linearity test no longer reads live pools (Plan 00665 N979).
- More `gh api` forms that delete a branch are recognised and refused like every typed remote delete, naming `delete-branch --remote-only`; a form that cannot be identified is refused the same way, and query files are read bounded and only when regular (Plan 00665 A2).
- The open-pool cap does not refuse a non-isolated sub-agent whose explicit tools list is entirely read-only (Read, Glob, Grep, WebFetch, WebSearch); an isolated agent's stub branch leaves the open pool only when it never moved from its creation point, is past the grace period, is contained in a counted branch or integration line and has a clean worktree, and any stub not judged in time stays counted (Plan 00665 G9).
- A branch this session merged is recorded, and the next branch-hygiene run removes it, its remote copy and its worktree without the one-hour grace when each is proven merged, clean, not live and named by no open pull request; an unreadable check keeps it and every other branch keeps the grace (Plan 00665 A1).
- At stop, a branch whose local tip equals its open pull request's recorded head is reported as handed to that pull request and does not block; a moved tip or a missing, stale or unreadable record gets the normal checks, and removal always reads pull requests fresh (Plan 00665 A3).
- Branch-guard refusals and the session-start branch report offer local routes (merge into the target, or the no-value vote) with shell-quoted names; a push line appears only for a branch that already tracks a remote and never when its configuration cannot be read, and the force-delete refusal no longer suggests a push (Plan 00665 A7).
- `branches.cleanup_after_merge.mode` defaults to `act`: a proven merge's branch, remote copy and idle worktree are cleaned up with no human step; `mode: advise` keeps the advice-only behaviour (Plan 00665).
- The automatic prune of a gone worktree's registration checks its HEAD and HEAD reflog against every ref first; one holding a commit no ref reaches, or that cannot be judged in time, is spared and named with a `git branch <name> <sha>` recovery line (Plan 00665 D2). The check asks git for the worktree's HEAD, HEAD reflog and per-worktree refs, so it works on any ref backend; any git error spares the record. Every commit any of the worktree's reflogs names is protected, old and new ids; where the backend cannot show older ids, a registration with a multi-entry reflog is spared. The prune takes git's own dry run as the list of gone registrations, checks each, and locks unchecked ones for the run so none slip between the two dry runs. Every automatic worktree removal (idle reaper, WorktreeRemove hook) runs the unique-commit check first, and daemon git calls disable automatic gc and maintenance.
- `gh pr merge|close --delete-branch` is refused as typed, whatever the pull request's state, like every other remote delete, and points at `hooks-daemon delete-branch --remote-only <name>`; the pull request's head is read only to name the branch in the refusal (Plan 00665 D1, D3).
- A `gh` delete route whose pull request URL, `--hostname` or API URL names another host or repository than the judged remote is refused, as is any `GH_REPO`/`GH_HOST` assignment in the command; refusals suggest `-R owner/name` (Plan 00665 D1, D3).
- `gh` commands that could delete or move a branch (`pr close`/`pr merge` with a delete flag in any spelling, `gh api` ref deletes, updates and forced writes, GraphQL ref mutations, `repo sync --force`, aliases judged on their expansion) pass only in their canonical shape; the refusal prints that command filled in (Plan 00665 D3).
- An unreadable or malformed `untracked/release-state.json` no longer lets a used release authorisation window exempt a `release/*` branch from a full pool; it counts as present and grants no exemption. Thirteen error-handling sites in the branch and worktree code now log or fail closed explicitly.
- Every printed `branch-reject request <name>` fix line now carries the required `--reasons` argument, so it runs as copied; a fixture runs each branch guard's printed fix lines against a repository with a bare remote (Plan 00665 A7).
- A local delete of an unmerged `agent-*` branch that has a remote copy is refused and names the no-value vote; `branch-sweep` and the session-start report name an unmerged remote `agent-*` branch with no local copy and no creator record as an orphan, with a runnable vote line (Plan 00665 A3).
- Branch hygiene removes the worktree of a stopped sub-agent (under `.claude/worktrees/` or named `agent-*`) when it is clean, unlocked, not live, its HEAD reflog holds no commit found nowhere else, and its HEAD is held by the default branch or an integration line on the live remote; unmerged, unpushed, dirty or live worktrees are never removed (Plan 00665 B5).
- A full branch pool no longer refuses an authorised release: `release/<version>` is exempt only while `untracked/release-state.json` records that version, or a `release-authorise` window for that version (or for a bump) is open (Plan 00665 C3).
- A sub-agent's stop no longer demands a push of an abandoned unmerged branch it made itself: the branch is filed for the no-value removal vote (nothing is deleted before the vote), a branch with no creator record is named, and Claude Code's `agent-<id>` isolation branch gets its agent as creator. `branch-reject request` lets a worker seat ask only for branches its session made (the coordinator for any; a local copy of a remote branch is never "made"), and a seat that cannot be determined is told to retry (Plan 00665 F1, F2, A7, #628).
- `worktree-reap` checks a large worktree's ignored files under a load-scaled time limit instead of 5 s (a timeout still keeps it), `--only` accepts a worktree's branch name as well as its directory name, and a worktree registered from the other side of a container is named with the fix "run the reap inside the container" or on the host, never removed (Plan 00665 B689).
- A handler disabled in this project is exempt from the CLAUDE.md coverage check.
- The scratch-cleanup standing-authorisation text matches the no-archive sweep.
- A leftover that a `.scratch-keep` marker holds is never disposed of.
- A branch-reject verdict ignores Claude Code's synthetic transcript records when judging the reviewer's model (#661).
- The scratch keep-marker walk stops at the swept root, a keep wins over every other verdict, and the empty-session pass never removes the calling session's directory (#654).
- Deleting a scratch worktree also prunes its git worktree record (#673, #651).
- `worktree-reap` keeps a detached worktree whose commits only its HEAD reflog holds (#678, #677).
- The stop guard names, as advisory, a detached worktree whose commits only its HEAD reflog holds, a prunable one included, and says which it could not check (#677).
- Merged-worktree disposal keeps a leftover that holds a git repository, whose commits may exist nowhere else (#680, #679).
- Tighten recursive-read root resolution in the secret-file guard (#676).
- `branch_creation_guard` no longer judges a branch created inside a nested clone, a separate repository, against the project's branch pool; an unreadable directory still counts as the project's (#614).
- The secret-file guard refuses a recursive read whose roots it cannot place with certainty, and a command too large to judge in time, instead of allowing it (Plan 00664).
- `branch-park` and `branch-park --clear` never publish a branch that was never pushed: they follow git's push target (`pushRemote`, `remote.pushDefault`, then `branches.remote`) and push nothing when the branch has no remote-tracking counterpart there (Plan 00665).
- A pushed branch level with its remote and carrying a live keep is never reported abandoned by the stop guard (regression-tested, #340), and a working tree whose only change lies inside CLAUDE.md's generated `<hooksdaemon>` block is not dirty for the stop guard, while any change outside the markers, an added or removed block, or an unreadable diff still is (Plan 00665 E23).

### Removed

- **BREAKING (CLI)**: scratch archiving: `scratch-sweep --apply`, `scratch-sweep request`, `scratch-sweep apply --reviewed` and the `hooks-daemon-scratch-sweep-reviewer` agent (Plan 00657).
- The merged-worktree evacuation route and config key `branches.evacuation_quiet_minutes` (accepted and ignored, with one warning per config parse) (Plan 00657).
- The stop gate's hand-over of a branch to a running agent (Plan 00656).

## [3.79.0] - 2026-12-09

_Three-vote removal of unmerged branches with no recovery bundle (Plan 00637), a per-release config surface (Plan 00645), agent-reviewed scratch clearing (#608), opt-in plans on a meta branch (Plan 00649), hot-path performance work (Plan 00652), and many guard, install and upgrade fixes. Breaking: config keys `branches.reject.bundle_dir` and `branches.reject.two_reviewer_after` are removed. No handlers removed or renamed._

### Added

- **BREAKING**: `branch-reject request` requires `--reasons`; unmerged branches are removed by three votes (requester reasons, Opus defender, Opus decider) on any seat with no recovery bundle; `branch-reject cite` and `extend` track finishing a kept branch; parking is time-boxed (Plan 00637).
- Config surface per release: `src/claude_code_hooks_daemon/config_surfaces/` ships each release's accepted keys, values and handler names, and a config can be judged against its pinned release; manifests are cross-checked against the surfaces (Plan 00645).
- `plan_workflow.storage` (default `tree`, opt-in `hybrid`): new plans on an orphan meta branch, committed with `hooks-daemon plans commit` and `plans push` (Plan 00649).
- `hooks-daemon scratch-sweep request`, the `hooks-daemon-scratch-sweep-reviewer` agent and `scratch-sweep apply --reviewed`: agent-reviewed clearing of over-cap scratch (#608).
- `hooks-daemon --version`.
- `hooks-daemon ping`: exits 0 only when the daemon answers a request (a liveness probe; degraded-but-answering passes, unlike `health`), and the keep-alive script uses it to detect a hung daemon.
- `hooks-daemon branch-block`: record a branch as waiting on a blocker the daemon can check (a GitHub issue or pull request, a plan, or another branch); a blocked branch runs no park clock and counts outside the capped pools until the blocker resolves (Plan 00637).
- Rule R-GIT-META-WORKTREE-RAW denies raw git commit, merge or push inside the plans meta worktree (Plan 00649).
- Auto Compact Window check in `optimal_config_checker`; `ccy_supervisor_integrity` warns when no compaction mechanism is set up (Plan 00428, #543).
- Bug and issue reports record Code Mode (Plan 00650).
- `install.sh` creates a missing `.claude/`; `HANDLER_PROFILE` documented (#396, #397, #398).
- `union_members` accessor; the manifest check judges an in-prep release.
- `worktree-reap` accepts every proof `delete-branch` accepts and judges against `origin/<default>` (#596).

### Changed

- Performance: config loads cost less than half the CPU, Bash commands are parsed once per hook call, event-socket payloads are decoded once (Plan 00652).
- Plan time-estimate rule passes behaviour parameters (cooldown, TTL) and blocks more real estimates (R-PLAN-TIME-ESTIMATE).
- `plan-qa` and `docs-qa` exit 1 only on a block-level finding.
- `secret_file_guard` denies a script whose scan did not finish (R-SECRET-SCRIPT-AUTHOR), joins split variable names, and no longer denies words that open no path or plain words after a computed `cd` in a large project (#474, #484, #516, #607).
- `destructive_git` reads a `--reason` value as prose, allows per-file discard of project-declared generated files, and allows `git checkout <ref> -- <clean directory>` (#465, #506, #546).
- `write_protected_paths` reads ANSI-C quoted names and git pathspecs (#533).
- `worktree-reap` names a stale base; the sub-agent stop guard judges its own worktree (#536, #540).
- `flaggable_content_channel_guard` accepts exclusions of an unrooted glob (#598).
- Daemon provision, install and upgrade are refused in a linked git worktree (#597).
- Scratch sweep: an unfinished walk defers only that entry (#608).

### Fixed

- A `#` inside a Bash word no longer starts a comment in the shared lexer (#609).
- Transport toggle: a failed `off` stays off and a pending marker is surfaced (#383).
- `issue-report` accepts shell-variable paths and refuses absolute paths behind `=` (#517).
- `mkplan.bash --journal` finds a legacy three-digit plan folder.
- Shipped `health.md` skill doc uses a placeholder socket path.
- `scratch-sweep apply --reviewed` refuses a review older than 24 hours and keeps any approved entry written to since its review; expired review records are pruned (#608).

### Removed

- Config keys `branches.reject.bundle_dir` and `branches.reject.two_reviewer_after` (Plan 00637).

## [3.78.0] - 2026-12-08

_PreToolUse and PermissionRequest forwarders fail closed on Claude Code 2.1.295+ (Plan 00650), a coordinator seat can retire an unmerged remote branch judged no-value (Plan 00637), Bash guards share a word-roles model so quoted message data is not read as a path or command (Plan 00651), and several guard and upgrade fixes. No breaking changes, no removed handlers, no renamed config keys._

### Added

- The settings merge registers the PreToolUse and PermissionRequest forwarders with `"onFailure": "block"` when Claude Code is v2.1.295 or later; an older or unreadable version leaves the field out, and a known-older version has an existing one removed, with the merge saying so (Plan 00650).
- The shipped settings template is now `.claude/settings.template.json`; it never carries `onFailure`. This repository's live `.claude/settings.json` is the merge's committed result (Plan 00650).
- Code Mode enabled for this repository, the Code Mode and env-vars Claude Code docs vendored, and Code Mode state reported (informational) by `optimal_config_checker` and the CLI check (Plan 00650).
- `word_roles`: the role of every word of a Bash command, so guards can tell quoted message data from paths and commands; `destructive_git` and `git_stash` opt in to teamchat message receivers (Plan 00651).
- `hooks-daemon branch-reject request <name> --remote-only` and `hooks-daemon delete-branch --remote-only <name>`: a declared teamchat coordinator seat can retire an unmerged remote branch judged no-value, with a recovery bundle, ledger line and lease-guarded delete; `branch-reject report` prints one line per retired remote branch (Plan 00637).
- `worktree-reap` accepts `--only` more than once.
- The Grep and Glob tools are judged by the search guards (Plan 00650): `root_recursion_guard` denies a Grep or Glob rooted at a catastrophic root, and `flaggable_content_channel_guard` judges a Grep as the `rg` it runs (Glob lists names only and is not judged).

### Changed

- Performance: `scratch_roots` and `scratch_cap_guard` read config through `config_cache` instead of re-parsing the project YAML on every Bash event (about 70 ms each, pre and post); a config edit still takes effect on the next event (Plan 00652, #514).
- Plan 00652 records the hot-path performance measurements and a ranked plan, and Plan 00649 records the Phase 1 design for plans on a meta branch (design only; nothing is switched on).
- Every seat is refused a remote branch delete while any pull request of the branch has an unresolved review thread, and an unreadable `gh` answer refuses too (Plan 00637).
- Remote delete denials scale the proof listing and name a stale tracking default.
- `secret_file_guard`: teamchat, git and gh message text is not a path mention (Plan 00651).
- LSP enforcement Grep probes are scoped to `src`.

### Fixed

- R-PGREP-SELF-MATCH: `ps` pipelines that cannot self-match are no longer denied; grep patterns are read as BRE unless `-E`/`egrep`/`-P`; an uncompilable pattern is surfaced at warning level (#483, #492).
- Shell expansion: span nesting is bounded and fails closed; the secret guard denies spans nested past the scanner's bound (#479).
- Upgrade: an early Layer 2 exit restores the clone, armed only on the daemon's own clean clone, and a `.git` file is accepted (#485, #491, #494).
- `branch-keep` (#487): a keep applies only to the branch it names, not to every branch at the same tip; lifts are written as `Unkept-*` so older daemons err safe, and a legacy keep with no branch field still covers every branch at its tip.
- QA checkers (sensitive-content and URL) skip binary files such as `logo.png` instead of failing on them; a text file that cannot be decoded is still reported (#519).
- Code Mode `cd` prefix: a quoted `cd` directory is data and the operand is blanked only across spaces and tabs.
- `word_roles`: `-m` and `-b` are messages only when truly options, and `--squash` takes no value only on `git merge`.
- Settings merge: a verbatim or identical settings file passes through the gate, a crashed merge fails the install with its reason, an existing `onFailure` is kept when the Claude Code version is unknown, and `contract_staleness` options are applied.
- Message sink: a wrapper named by path is not the wrapper.

## [3.77.1] - 2026-12-07

_A human can start a release from teamchat (Plan 00643), the secret guard no longer refuses a script whose bootstrap only file-tests a protected path (#464), and a refused worktree-create seed is delivered as a readable denial (#462). New config key: `release_authorise.teams` (empty by default, so the route is off). No breaking changes, no removed handlers, no renamed config keys._

### Added

- `bin/hooks-daemon release-authorise --teamchat <event-id> --team <team>`: a human's `/release [bump] [accept-wip|hotfix]` message in teamchat can start a release. The message is verified through `teamchat verify` and accepted only from a human in a team listed under the new `release_authorise.teams` option; a message older than 24 hours or already accepted is refused, and an agent's or a peer's message never counts. The command prints the exact `invoke.sh` line to run (Plan 00643).
- Config-changes manifest for `release_authorise` (Plan 00643).
- The release skill's `invoke.sh` prints `authorised_by` (`terminal`, or `teamchat:<event-id>` when the invocation carries that explicit token and a fresh, matching teamchat authorisation exists, which it then uses up; a plain terminal `/release` never touches it, a token that fails its check is refused with one stderr reason and no prompt, and a resumed release ignores the token), and the release state file records it (Plan 00643).

### Changed

- `release-authorise` accepts ASCII-only versions, refuses a major or minor hotfix, and measures a message's age from its send time; hardened after a security review (Plan 00643).
- Plan 00650 researches and plans moving this repository onto Claude Code's Code Mode (research and plan only; nothing is switched on).
- The generated CLAUDE.md guidance lists `worktree_create` among the enforced handlers (#469).

### Fixed

- Secret guard (#464): a script whose bootstrap only file-tests a protected path (`[ -f ... ]`, `test -e ...`) or walks up with `cd` is no longer refused as a protected-path read. The exemption holds only where the file-test is in command position and the guard's own streams never read the operand; a decoded read of a file-tested name, a line continuation outside quotes, a quote spanning a newline, an escaped prefix character, and a command that may rebind `[` or `test` (function, alias, `enable -n`, disguised rebind) all still refuse it. An unresolvable variable or name in script content is no longer a protected-path read.
- Secret guard: a `NAME=` word counts as a shell assignment only before the command word, as in bash; a later `NAME=` word (`cat lnk=`) is a read and is judged, so a protected file behind a link named `lnk=` is no longer opened unjudged.
- Secret guard: the word of a `${NAME:=word}`, `${NAME=word}`, `${NAME:-word}`, `${NAME-word}` or `${NAME:+word}` expansion is judged as a name, so `echo "${F:=link}"; cat "$F"` and `cat "${F:-link}"` are denied when the link leads to a protected file. This holds for positional and special parameters (`${1:-link}`, `${@:-link}`) and array elements (`${A[0]:-link}`), and for a word joined from quoted or escaped pieces (`'li'nk`, `li\nk`). A file-test operand earns the metadata-only exemption only when it is plain path characters plus simple `$NAME` or `${NAME}` expansions.
- `worktree_create` (#462): a seed refusal is returned as a valid, enforced deny result in its own words instead of "Handler worktree-create crashed"; a deny no longer emits a path; one headline per cap refusal. A failed seed no longer leaves a creator record or origin marker behind for the removed branch.
- `release-authorise` finds the main checkout through the bounded git runner, so it takes no optional index lock and always has a timeout (Plan 00643).

## [3.77.0] - 2026-12-07

_Scratch management with per-session directories, TTLs and an archive-before-remove sweep (Plan 00627); worktree hygiene and cross-project introspection (Plan 00646); an agent no-value branch removal verdict (Plan 00620); standing approval for automatic daemon upgrades with an upgrade lock (Plan 00625); a coordinator conduct and board layer with a human-approval check and a host seat lane guard (Plans 00631, 00634, 00635, 00636, 00643); a subscription usage monitor with compaction and spawn cut-offs and a supervisor that answers the rate-limit dialog (Plans 00479, 00523); a daemon memory trim with a self-recycling ceiling (Plan 00648); a tiered, size-budgeted CLAUDE.md block (Plan 00644); and a much wider secret guard. New config keys: `usage_compaction`, `usage_spawn_cutoff`, `branches.reject`, `branches.evacuation_quiet_minutes`, `branches.unstarted_grace_hours`, `branches.wip.stack_max_depth`, `claude_md.*`, `team_seat`, `release_call` and the `scratch` block. Several behaviour changes (stricter secret-guard and worktree-prune denials, a refused `mode: copy` seed of a protected file); no removed handlers or renamed config keys._

### Added

- Scratch management (Plan 00627): a session directory per session under `untracked/scratch/`, a TTL per untracked directory, size caps, `.scratch-keep` markers only a human may touch, and `scratch-sweep` that archives before it removes; `worktree-reap` keeps a worktree whose removal would lose ignored content and `--reap` can archive its scratch; a tracked doc that cites scratch as evidence is flagged.
- Worktree hygiene (Plan 00646): one worktree verdict shared by the reaper and the sweep, worktree records classified by which side of a shared checkout made them, `hooks-daemon worktree-prune`, `hooks-daemon project-census` (worktree sides and branch pools across every daemon install), `branch-keep --lift`, and worktree counts at session start and stop.
- `hooks-daemon seed-worktree` applies the configured seed list to a worktree made by hand; each seeded link to a protected source is logged (Plan 00613).
- No-value branch removal (Plan 00620): `delete-branch` can remove a branch whose work has no value through a reviewed verdict, with a removal ledger and recovery bundles; handlers `branch_reject_dispatch_gate` and related reviewer routes; config `branches.reject`.
- Branch lifecycle (Plan 00594): a stack of dependent branches counts once against the open-work cap (`branches.wip.stack_max_depth`), and an unmerged remote branch that holds nothing unique may be deleted.
- Standing approval for automatic daemon upgrades and an upgrade lock so only one agent upgrades at a time (Plan 00625); `config-never-ahead-of-expected-version` groundwork (Plan 00645).
- Teamchat seats (Plans 00631, 00634, 00635, 00636, 00643): `hooks-daemon team-seat`, `human_approval_check` verifying cited approvals and judging a coordinator's sub-agents, `host_seat_lane_guard`, `owner_wait_stop_guard`, coordinator conduct advisories and board guidance, owner-directive replay, `mkplan --journal` by folder name, `find-plan` text search, and a release-call gate config that ships disabled in its own protected file.
- Subscription usage monitor (Plan 00479): a bounded history of usage readings, `usage_compaction` (compact before the account usage limit, with a projected-time trigger), `usage_spawn_cutoff` and its handler (no new sub-agents or background jobs near the limit), and a status-line compaction-due display.
- ccy supervisor answers Claude Code's rate-limit dialog and resumes after the reset, with a held-Enter take-back, a retried resume and a readable armed state; a usage pause records whether a ceiling or the hard limit caused it (Plan 00523).
- Daemon memory (Plan 00648): `hooks-daemon status` shows the daemon's memory, an opt-in memory profile, and a recycle when the daemon passes its memory ceiling.
- CLAUDE.md block (Plan 00644): tiered rules with a hot-rules section, a size budget (`claude_md.max_block_tokens`), `claude_md.rules_format`, `claude_md.promotion.min_agents`, and block-report advice on hot rules.
- GitHub workflow files are linted on edit by the optional actions-qa linter, and a CI advisory points at it (Plan 00621).
- Secret guard (Plans 00614, 00615, 00623, 00474): a structural, fail-closed walk with a link index, denial of `find -exec` and `xargs` readers over a protected file, a glob expanded in any part of a path, and brackets, case, extglob and dot-name reads read at least as widely as bash.
- Release candidate branch lifecycle: the release retires its RC branch and a keep fetched by the sweep lifts the creation guard's block (Plan 00641).
- Niggles-ledger fixes N8xx (Plan 00474): many small defects fixed, each listed in the plan's ledger.

### Changed

- **Behaviour change:** a `worktree_create` seed entry in `mode: copy` whose source is, holds or links to a path `secret_file_guard` protects now aborts worktree creation; change it to `mode: symlink` or remove it (Plan 00613; see the pre-upgrade task).
- **Behaviour change:** a bare `git worktree prune` and the daemon's own prune no longer drop a worktree that may be live on the other side of a shared checkout; the worktree guidance no longer suggests `rm -rf` (Plan 00646).
- **Behaviour change:** a pool exactly at its parked or merged cap warns on branch creation, and only a pool over it refuses (Plan 00474).
- **Behaviour change:** `usage_compaction` and `usage_spawn_cutoff` are on by default at 97 percent; set `enabled: false` to switch either off (Plan 00479).
- A coordinator team seat's push, delete, chmod or merge into main asks for a human's cited approval (Plan 00634).
- Team guards arm only on evidence of a seat, and team-only guidance is opt-in (Plan 00474).
- Branch stop guards no longer blame a session for the main checkout or a kept branch, and never offer to remove the main checkout; a dirty worktree a live sub-agent works in is "in flight" at stop (Plans 00640, 00474).
- `branch-sweep --clean --apply` archives a merged worktree's scratch and removes the worktree, and clears more kinds of merged worktree (Plans 00646, 00474).
- The daemon no longer loads command-only code at start, streams transcript reads, bounds its path and pattern caches, and runs the scratch inventory refresh in a short-lived child (Plan 00648).
- A start never kills a healthy daemon, and a foreign path override is ignored (Plan 00647).
- An older daemon can be stopped on a config a newer release wrote, so provision can switch to it (Plan 00625).
- Dependencies: the grouped Dependabot update of the Python dependencies (seven packages), including dev-only `coverage` 7.13.5 → 7.18.0 (#305).

### Fixed

- **SECURITY:** a link to a protected file read through a glob in a later part of a path, a bracket, case-blind or extglob word the guard read more narrowly than bash, and a written script globbing a protected file through no link were allowed; each is now denied (Plans 00474, 00623).
- Secret guard: a link loop no longer makes it deny every word; a quoted message that only names a protected glob, a `cd` operand, a jq filter (`//`, `gh api --jq`), a plain glob and a harmless project link in a project with many link folders are no longer denied; a word is resolved through a link instead of being denied by name.
- Secret guard: a teamchat message sent on stdin (quoted heredoc, single-quoted here-string or one literal `printf`/`echo` pipe) is no longer judged as a path mention, while a quoted multi-word argument that names an existing file is now always one (Plan 00474, N744/N760).
- Secret guard: a jq filter regex inside `$(...)` or after a compound-command keyword is read as a program, not a path (Plan 00474, N882).
- `git restore` of a tracked file left at zero bytes, `git checkout <commit> -- <path>` when nothing local can be lost, and removing a worktree whose detached HEAD is held by patch are no longer refused.
- A remote branch held by another surviving branch, a held commit plus empty commits, and a closed unmerged pull request's branch can be deleted; a `github.com-<suffix>` ssh host alias is read as GitHub.
- An empty `daemon.languages: []` is read as unset everywhere; `check-config-migrations` no longer recommends handlers that have gone; the optimise step finds its manifests in a self-install.
- Go files under `testdata` are no longer linted, a missing Ansible vault key no longer blocks a play edit, and a Go toolchain mismatch no longer denies an edit as a lint failure.
- A branch just created at the default tip is open work, not merged; no branch delete removes a branch any worktree holds.
- A stand-in that declines again with nothing changed no longer floods the journal (Plan 00639); a branch park follows later commits (Plan 00640).
- A slow `git status` no longer blocks removing a clean worktree; a scratch sweep is no longer blocked by a running ssh-agent; a stale project link index no longer sits beside its rebuild.
- A file removed while the docs index rebuilds no longer crashes the post-merge report.
- A rule with a `|` keeps its whole row in the CLAUDE.md rule table (Plan 00644).

## [3.76.0] - 2026-11-20

_Branch-pool warning ladder (Plan 00619), remote-delete proofs judged against the remote default only (Plans 00622, 00626), a long project path no longer breaks the daemon socket (Plan 00628), supervisor idle compaction keyed on the orange tier (Plan 00603), and a much harder secret guard: links judged from the hook's directory, a link index and fail-closed bounded walks (Plans 00614, 00623). New config keys: `branches.wip.ladder`, `branches.parked.ladder`, `branches.merged.ladder`; new supervisor setting `CCY_IDLE_COMPACT_TIER`. Several behaviour changes (stricter secret-guard denials, a new socket fallback directory, remote deletes need a tracking default); no removed commands or renamed config keys._

### Added

- Branch pool warning ladder: each pool (open work, parked, merged) warns at 60, 80 and 90 percent of the point where a branch creation is refused, at session start, on the main thread's stop, and at 90 percent on every tool call and prompt; configured by `branches.wip.ladder`, `branches.parked.ladder`, `branches.merged.ladder`; delivered by the new handlers `branch_pool_pressure_advisor` (PreToolUse) and `branch_pool_pressure_prompt` (UserPromptSubmit), both context-only. No guard decision changed (Plan 00619).
- Evidence tier `empty-commits-only` for the branch delete proofs: commits that change no file no longer make a merged branch "not merged" (Plan 00622).
- Proof route for interleaved cherry-picks: a branch whose every non-park commit is found by `git cherry` in the remote default and whose changed paths are held at exact bytes and mode is proven `patch-equivalent` (Plan 00626).
- `CCY_IDLE_COMPACT_TIER` (`yellow`, `orange`, `red`) for the supervisor's idle compaction (Plan 00603).
- `fit_socket_path` / `fit_pid_path`: one function decides the daemon socket and PID path for every caller (Plan 00628).
- An in-memory, filesystem-checked index of the project's directories and links, built in the background at daemon start, used to judge a computed `cd` followed by a reader in large projects (Plan 00623).

### Changed

- **Behaviour change:** idle compaction fires at the ORANGE context tier or higher after 600 seconds of true idle (was a fixed 30 percent after 60); `CCY_IDLE_COMPACT_PCT` is unset by default and, when set, replaces the tier gate; the compaction waits for queued supervisor work. Still dry-run by default (Plan 00603).
- **Behaviour change:** every remote-delete proof judges the remote-tracking default alone, and `branches.default: auto` reads the remote default from `refs/remotes/<remote>/HEAD` only; a cached positive proof no longer authorises a remote delete. Clones without that ref need `git remote set-head <remote> --auto` or `branches.default` (Plan 00626).
- Every git call the daemon makes in the delete proofs reads stored objects: replace refs, `.git/info/grafts` and the commit-graph cache are ignored; the proof cache key version moved, so earlier refusals are judged afresh (Plan 00622).
- **Behaviour change (security):** the daemon's short socket fallback directory must be a real directory owned by the daemon's user with mode 0700; otherwise `/tmp/hooks-daemon-<uid>` (0700) is used and a non-private one fails the start closed. Restart the daemon once after upgrading (Plan 00628).
- **Behaviour change (security):** `secret_file_guard` and the quarantine-artefact guard resolve relative links from the hook's `cwd` and every `cd` target, deny recursive searches and globs through a directory link that leaves the project, follow `cd`, `env -C`, `git -C`, `sudo -D` and `tar -C` wherever bash runs them, deny paths through `/proc/self` and `/dev/fd`, and deny when a scan stops early beside a glob or recursive search (Plans 00614, 00623).
- A move to `~`, `$HOME` or `$TMPDIR` outside the project is now placed using the daemon's own value; `cd "$(git rev-parse --show-toplevel)"` is placed at the command's ancestors unless git config or `GIT_` variables relocate the tree (Plan 00623).

### Fixed

- **SECURITY:** a branch merged only into a local default whose push had not landed was listed as proven and deletable on the remote (`R-GIT-PUSH-DELETE-REMOTE`, `branch-sweep --clean --remote`) (Plan 00626).
- A branch with cherry-picked commits and a default that changed one of the same files between the picks was refused as "not merged" (Plan 00626).
- A branch whose work is in the default with empty commits on top was refused by `R-GIT-PUSH-DELETE-REMOTE`, `branch-sweep --clean --remote` and `delete-branch` (Plan 00622).
- A project path long enough to push the natural socket path past the 104-byte AF_UNIX limit denied every tool call with `daemon_startup_failed`; a failed start also deleted a running daemon's discovery file. The discovery file is now written only after the bind and removed only by the daemon that wrote it (Plan 00628).
- **SECURITY:** a symlink to a protected file read through a relative word, a recursive search or glob through a directory link, a bracket glob, a `..` word after a computed `cd`, or a scan that stopped early was allowed (Plans 00614, 00623).
- A computed `cd` in a project of more than 512 directories denied every later relative word; it is now judged from the link index, and fails closed past its limits (Plan 00623).

## [3.75.0] - 2026-11-16

_Branch-pool work (Plan 00594): a proof that counts squash-merged and cherry-picked branches as merged, pools counted per owner, pressure moved to session start and stop, `branch-preflight`, previewed batched `branch-sweep --clean`, signed park commits, and the removal of recovery bundles and of the unproven-delete flags. Also a model ownership statement in the CLAUDE.md block (on by default), `session-state` with versioned JSON Schemas, an opt-in long-running-command guard, supervisor idle compaction (dry-run by default), wrappers with no machine-specific path, relay repair at daemon start, and many secret-guard, `destructive_git` and `pipe_blocker` fixes. New config keys: `claude_md.ownership`, `claude_md.ownership_text`, `daemon.omit_permission_surface`, `branches.wip.creation_grace`, `branches.park.commit`, `branches.park.push`, and two `worktree_create` budget options. Operator-facing CLI changes need a script update: see Changed (**BREAKING**) and Removed._

### Added

- `claude_md.ownership` (`own` default, `off`, `custom`) and `claude_md.ownership_text`: the injected CLAUDE.md block leads with a sentence saying the codebase is the model's own, and handlers drop one-line ownership hints. On by default and it lengthens output; set `off` to restore the old block (Plan 00599).
- `hooks-daemon session-state --json|--watch --session ID`, and versioned JSON Schemas (`claude_code_hooks_daemon/schemas/`) with `schema_version` on every `--json` document including `mode-history`; contract in `docs/guides/SESSION_STATE_CONTRACT.md` (Plan 00601).
- `long_running_command_guard` PreToolUse handler (ships off): denies long foreground commands and gives the `run_in_background` form (Plan 00602).
- Supervisor idle compaction at a context percentage (default 30), dry-run by default; `CCY_IDLE_COMPACT=on` arms it (Plan 00603).
- `hooks-daemon branch-preflight [name]`: lists every blocker to creating a branch with its fix command; the creation deny renders the same report (Plan 00594).
- Remote-delete proof for squash-merged, renamed-PR and cherry-picked branches (net-change check, offline), shared by the `git push --delete` guard, `branch-sweep --clean --remote` and the branch cap (Plan 00594 Tasks 3.1, 3.2).
- Branch-tip channel: a guarded branch install records its tracked ref, session start reports when the ref moves, and `upgrade.sh --release` returns to the release installed before it (Plan 00594 Task 5.1).
- `branch-park --no-commit` and `--no-push`, with `branches.park.commit` and `branches.park.push`; stop guards honour a standing park (Plan 00594).
- `branches.wip.creation_grace` (default 2): the open-work cap denies a creation only at `cap + creation_grace` and warns from `cap`. This changes behaviour on upgrade; set `0` to keep the deny at the cap (Plan 00594 Task 4.2).
- Branch pools counted per owner, with a `Foreign` group in `branch-sweep` (Plan 00594 Task 4.4); `park-carried` status for a park marker over work the default holds.
- `branch_creation_guard` advisories for recovery-copy branch names and nested worktrees, and a "Branch Practice" section in the worktree core doc (Plan 00594 Task 4.8).
- `daemon.omit_permission_surface` and `hooks-daemon permission-surface`, to keep Claude Code's critical-path removal prompt off in bypass sessions (Plan 00474).
- `worktree_create` options `add_base_seconds` and `add_ceiling_seconds`; a timed-out `git worktree add` is retried once (Plan 00474).
- `hooks-daemon branch-sweep --budget-ms N`; branches with no merge base are measured and classified (Plan 00605, GitHub #203).
- Stop guards check the stopping session's own branches for dormancy and an over-cap pool, and hand over branches of locked or harness-directory worktrees at a coordinator stop.
- The daemon's remote git calls use the session's `SSH_AUTH_SOCK`, read from the hook process (Plan 00594).
- `provision.sh` provisions the relay binary; the relay repair also starts at daemon start and is stopped with the daemon; `hooks-daemon status` shows the relay repair state (Plan 00608).
- QA: `fixed_worktree_budget` check, a semgrep gate run from a pinned uv tool environment, a test that no two release-note callouts share an ordinal, and an end-to-end test that park commits are really signed.
- Vendored the Claude Code permission-modes page into remote docs.

### Changed

- **BREAKING (scripts):** `hooks-daemon branch-sweep --clean` is now a dry run that prints the plan; add `--apply` to delete, in resumable batches of 50. Scripts that ran `--clean` must add `--apply` (Plan 00594 Task 3.4).
- **BREAKING (scripts):** `delete-branch` no longer accepts `--allow-unproven`, `--reason`, `--bundle` or `--no-bundle`; `--protected-ref` accepts only the default branch or a declared integration line. `worktree-reap --base-branch` has the same rule (Plan 00594).
- The stop guard follows the pools' `warn` mode (a stop over the open-work cap or past the dormancy block stage warns and goes ahead; `block` still denies), and counts open branches on one tip once against `branches.wip.cap` (Plan 00618).
- `omit_permission_surface` must be a YAML boolean and `ownership_text` may not contain a carriage return; `long_running_command_guard` judges each statement of a `;` list on its own and catches `tail -f`, `sleep infinity` and a long sleep in `bash -c` or a subshell; branch housekeeping logs an unparsable park record, re-checks a worktree before removal, clears a park record only after the delete happened, and keeps the post-merge and worktree-remove hooks off the remote (Plan 00618).
- Branch-pool pressure lands at session start and stop; creation is a backstop (Plan 00594 Task 4.2). Branch cap exits: delete only on machine proof, parking is a bounded pause.
- `branch-sweep` prints a remote delete only where the guard's proof would allow it (Plan 00594 Task 4.7); `branches.parked.cap` is 1 in this project's own config.
- `branch-park` reports a refused push (`WARNING: parked locally, not pushed`, exit 3), keeps a remote-only park locally, and announces an ended park; the park commit is signed when `commit.gpgsign` is true (Plan 00594).
- The generated `.claude/hooks/*` wrappers are byte-identical on every machine: the checkout root is derived at run time, and a fallback events directory is published in `untracked/events<suffix>.location` (Plan 00609). The next converge rewrites each wrapper once.
- Hard-failing git calls (WorktreeRemove, worktree add, CLAUDE.md auto-commit, branch-park/keep/sweep fetches and pushes, proof walks, index build) are scaled to host load; WorktreeCreate and WorktreeRemove event budgets and the `init.sh` waits were raised (Plan 00474 N621, N622, N623, N624).
- `jsonschema>=4.18`, `referencing>=0.28.4` and `pydantic-core>=2.14` declared; anyio declared as a dev dependency; semgrep runs from a pinned uv tool environment and leaves the lock; coverage held at 7.13.5; dependency alerts cleared (Plan 00607).
- `resolve_venv` probes this path's own venv first and stays quiet about a sibling view's (Plan 00598, GitHub #199).
- The last venv build result is recorded per view, `untracked/.venv-bootstrap-<fingerprint>.result` (Plan 00608).
- `long_running_command_guard` treats `mkplan.bash` and `pingbus` as known-fast (Plan 00474 N620).
- `secret_file_guard` judges a trailing-slash glob as directories (Plan 00610, GitHub #204).
- QA scanners never walk a gitignored tree; test-suite semgrep rules scan test files.
- Plan indexes and statistics maintained; completed plans archived.

### Fixed

- `pipe_blocker` reads heredoc bodies and `py.test`, and the shared shell word reader reads `${x:-a}` operator forms as one word (Plan 00478).
- `secret_file_guard` no longer denies a git search string, a grep filter value or bold markdown (Plan 00595, GitHub #200).
- `destructive_git` no longer denies printed git text that is captured or reformatted; it denies a written script fed to a shell and `printf -v` assignments later run (Plan 00596, GitHub #197).
- `plan_number_helper` no longer denies a content search inside an echo's substitution (Plan 00597, GitHub #198).
- Removing a worktree no longer blocks on a symlink seed pointing into the main checkout (Plan 00474).
- A park marker over work the default branch already holds is in no pool, and its remote delete is proven (Plan 00594).
- `lsp_enforcement` ignores grep option values; the merged-pool message names the real trigger; a finished agent quoting a usage limit is not reported killed; an unproven venv skip no longer warns on every run (Plan 00474 N612-N615).
- Git config writes (park record, plan counter, creator record) wait for `config.lock` and name a stale lock (Plan 00474 N621, N623, N624).
- The ccy supervisor no longer disables a plugin because the host was busy, and names the cause when it does (Plan 00603).
- `work-queue done` no longer lists the finished issue; `setup_worktree.sh` obeys the branch pools; acceptance socket discovery uses the daemon resolver (Plan 00606).
- The venv start diagnosis ignores an ambient `PYTHONPATH` (Plan 00609).
- A relay repair that cannot create its state file is logged (Plan 00608).
- `delete-branch` no longer deletes a branch that deleted a file, set it back to an older version, copied content to a new path or changed only a file mode, and whose work no remote holds: its `content-preserved` proof now needs the per-path net-change proof, and a squash-merged branch still qualifies (Plan 00618).
- The coordinator's stop guard judges a branch the main thread touched in a `.claude/worktrees/` worktree unless a running work-queue record names it or git has the worktree locked; such refusals have a separate budget of 3 blocks; `session-state --watch --interval` refuses zero, negative and non-finite values (Plan 00618).
- A branch left with only empty park commits over merged work (park then unpark, squash-merged then parked) stays deletable: `branch-sweep --clean` deletes its local copy at a new `park-carried` tier, and one function, `branch_park.is_park_residue`, answers for the sweep, the creation guard, the delete-branch guard and the remote-delete guard (Plan 00617).
- Smaller fixes: the plan-number guard waits at most 2 s for `.git/config.lock`; a relay repair cannot start while the daemon stops; the QA scope walk fails on a fatal git error; a failed `worktree add` never deletes a directory git still lists; `record-venv-tracking` refuses `--tracked-sha` or `--last-release-tag` without `--tracked-ref`; an unparsable version-check TTL falls back to the default; a failed events-dir write leaves no temp file (Plan 00618).
- CI fixes: the relay build's redundant strip (N625), semgrep findings in `forwarder_generator` and `utils/git_repo`, pyright and bandit findings, caplog assertions scoped to the logger under test (N618), a timing test scaled to host load.

### Removed

- Recovery bundles under `untracked/deleted-branches/` and `untracked/branch-cleanup/`: delete commands print a `git branch <name> <sha>` restore line instead (Plan 00594).
- `delete-branch --allow-unproven`, `--reason`, `--bundle` and `--no-bundle`.

### Security

- `secret_file_guard` no longer misses POSIX bracket classes or symlinked directories in a glob, two recursive reads that reached a protected file (Plan 00612).
- `destructive_git` denies a written script fed to a shell and a `printf -v` variable later run (Plan 00596).
- `secret_file_guard` denies `git grep -G <path>` and `git blame -S <path>` again, and no longer judges a grep or `rg` filter clean when the pattern is attached to its option (`-e<pattern>`, `--regexp=`, `-f`, after `--`, `rg --files`); the git search-value exemption applies only on the subcommands where the option takes a value (Plan 00618).
- `secret_file_guard` and `quarantine_artefact_read_guard` judge a `git grep` moved by `-C`, `--work-tree` or `--git-dir`: a literal `-C <dir>` is judged as `cd <dir>` is, and a move that cannot be placed is judged over every protected file (Plan 00618).
- `secret_file_guard` and `flaggable_content_channel_guard` fail closed on a `~+`, `~-` or `~N` tilde, which crashed them before; the flaggable guard places a `git -C` after an earlier `cd`, denies an `xargs` replacement token as the `-C` value, and counts a `-C` above the project as reading all of it (Plan 00618).
- The daemon takes `SSH_AUTH_SOCK`, and no other variable, from the connecting hook process, only when it names a socket owned by the daemon's uid; it is never logged (Plan 00594).
- `daemon.omit_permission_surface: true` (opt-in, default `false`) lowers defence in depth for sessions not in bypass mode (Plan 00474).

## [3.74.0] - 2026-11-10

_The CLAUDE.md block is written and committed only on a home branch, a run of fixes from release-candidate field use (Plan 00594), and refreshed vendored remote docs. Two new config keys, `branches.home` and `branches.home_commit`, both optional. One recommended post-upgrade task. No breaking change._

### Added

- `branches.home` config key: the branches a main checkout lives on (exact names, globs rejected at load). The daemon writes and commits the CLAUDE.md block only while HEAD is attached to one; empty means the repository's default branch (Plan 00594 Task 2.1).
- `branches.home_commit` config key (default `true`): set `false` for a home branch that only accepts pull requests, so the daemon never writes CLAUDE.md there and a stale block is reported at every SessionStart (Plan 00594 Task 2.2).
- Release candidate branches (`rc/X.Y.Z`) documented as the supported beta channel for client projects, with the push checklist, install and return-to-stable procedure (Plan 00594).
- Post-upgrade task `01-set-home-branch-for-the-claude-md-block`, and config-changes manifest `v3.74.0.yaml`.

### Changed

- The CLAUDE.md block fallback when git cannot name a default branch: `init.defaultBranch` (only if that branch exists or HEAD is unborn on it), then the branch of an unborn HEAD, then a sole local branch. `regenerate-docs` writes from any branch but commits only on a home branch, and refuses on a home branch under `home_commit: false` (Plan 00594).
- The upgrade script warns only on a stale CLAUDE.md block, and the `regen-docs` skill says what happens off a home branch (Plan 00594).
- Ignored directories beside a committed manifest and lock file (`vendor/`, `node_modules/`, `target/`, `.venv/` and similar, at any depth) count as regenerable for worktree removal (Plan 00594 Task 3.3).
- The worktree-removal deny says to look at ignored blockers first, keep what matters and delete the disposable in a separate command, and says when a chained delete is not counted (Plan 00594 Task 3.5).
- The vendored remote docs were refreshed for the release.

### Fixed

- The daemon no longer writes and auto-commits the CLAUDE.md block onto a feature branch or a detached HEAD at start (Plan 00594 Task 2.1).
- `branch-keep` clears the stale merged-pool mark for every branch name at the kept tip, so a same-tip sibling no longer keeps denying branch creation (Plan 00594).
- A reused venv is re-stamped with the version being installed, so `hooks-daemon status` names the live commit after a guarded branch install moves; a stamp that cannot be written fails the install (Plan 00594 Task 5.3).
- An installer or upgrader settings backup identical to the merged `settings.json` is removed instead of left as a stray untracked file (Plan 00594 Task 3.6).
- `lsp_enforcement` no longer reads `semgrep <name>` (a tool name ending in `grep` or `rg`) as a grep for a symbol.
- `destructive_git` chained-rm check uses linear shlex and path-containment helpers, clearing a semgrep finding in CI (Plan 00478).
- `branches.home` rejects an empty or whitespace-padded name at load, and a name matching no local or remote branch is reported at SessionStart instead of leaving the block unwritten on every branch without a word. The notice says the block is not written only when no entry matches; with a partial match it is informational, and it suggests fetching the branch as well as correcting the config (Plan 00594).
- A worktree removal no longer treats `vendor/bundle/` as rebuildable when Bundler left a `git:` gem there as a real clone, whose commits exist nowhere else (Plan 00594 Task 3.3).
- A `~user` word in a chained `rm` no longer turns the worktree-removal deny into an "evaluation error"; the blocker list and delete-first advice are kept (Plan 00594 Task 3.5).
- Plan 00474 ledger items N600 (a test or QA step writing change reports into the checkout `untracked/`), N601 (Go testdata under staged lint) and N602 (the review round counter counted non-reviews).

## [3.73.2] - 2026-11-10

_A hotfix release. A plan journal entry could be stranded by a markdown formatter: a titled heading carried a run of spaces a formatter collapsed, the commit gate treats a journal entry as immutable, so the collapsed entry could be neither committed nor restored. Three fixes close the deadlock (Plan 00594). Also carries every other change merged since v3.73.1: guards that warn instead of deny when they cannot decide (Plan 00478), the `/release hotfix` fast path (Plan 00576) and a run of field-report fixes. No config key changes, no breaking change, no pre-upgrade or post-upgrade task._

### Added

- `/release hotfix` (or `/release X.Y.Z hotfix`): a shorter release path for an emergency patch. The release pull request, full CI gate, merge freeze, tagging and publishing are unchanged (Plan 00576).
- `hooks-daemon explain-rule` and `explain-handler` resolve handlers loaded through the `plugins:` config section (Plan 00589; GitHub #171).

### Changed

- Eight commit-gate routes and six more guards (`flaggable_content_channel_guard`, `plan_journal_guard`, `release_merge_freeze`, `reference_repo_freshness`, `curl_pipe_shell`, `root_recursion_guard`) now allow with an advisory instead of denying when they cannot decide; `validate_eslint_on_write` does the same when ESLint times out or cannot run (Plan 00478, "warn dont block"). A positively recognised finding still denies. Each writes an `UNKNOWN-VERDICT` log line.
- `pipe_blocker` allows with an advisory a tail/head pipe whose producer is on no list, unless a blacklisted command is named anywhere in the command; `write_protected_paths` allows with an advisory an unreadable command that names no listed path, and judges a writing awk program by where it writes (Plan 00478 Task 2.2e).
- The `branch-sweep` "Dormant:" section, the idle-branch Stop line and the `R-BRANCH-WIP-CAP` deny state the branch-limit principle and give each branch its next step (Plan 00583; GitHub #192).
- An advise-severity `plan_qa` or `docs_qa` finding is reported without failing the check (Plan 00576).
- A worktree removal no longer treats a seeded copy identical to its source as unrecoverable work (Plan 00579; GitHub #164).
- Dependency updates: the Python group, the GitHub Actions group and six alerted packages in `uv.lock` (Routine 00003, Plan 00593).

### Fixed

- A guarded unreleased-ref install (`HOOKS_DAEMON_UNSAFE_TRACK_REF`) no longer exits 141 when the ref's `pyproject.toml` is larger than one pipe write (Plan 00594).
- The journal title heading written by `mkplan.bash --journal ... --title` is single-spaced (`## HH:MM · category · REF — T`), so a markdown formatter leaves it alone (Plan 00594 Task 6.1).
- `hooks-daemon format-markdown` skips plan journal files; an explicitly named entry is reported as skipped (Plan 00594).
- The journal immutability check, at edit and commit time, accepts a whitespace-only change (same words, same order); any added, removed or changed word is still blocked (Plan 00594).
- A merged branch's remote delete chained after its worktree removal is judged on its own proof (Plan 00474 N578).
- `project_containment` follows a `cd` into loop, if, group and subshell bodies (Plan 00587; GitHub #195).
- `lsp_enforcement` leaves a grep that filters stdin, and `git grep`, alone (Plan 00588; GitHub #169).
- `destructive_git` reads git text printed by a single-quoted awk program as data (Plan 00478; GitHub #170).
- `R-DAEMON-DIR-CD` no longer denies a quoted search pattern that names `cd` (Plan 00590; GitHub #194).
- The CLAUDE.md auto-commit waits for uncommitted plugin and project handler files (Plan 00591; GitHub #172).
- A failed worktree creation releases an `initializing` lock and removes its worktree and branch (Plan 00592; GitHub #173).
- `subagent_full_qa_blocker` no longer reads a shell file test (`[ -r FILE ]`, `test -e FILE`) as an interpreter running inline code (Plan 00576).
- Generated forwarder stubs pass `shellcheck` (SC2034) (Plan 00577; GitHub #163).
- `check-worktree-seed` does not report an absent optional seed entry as MISSING (Plan 00580; GitHub #167).
- `provision.sh` rebuilds a venv whose lock hash is stale (Plan 00581; GitHub #168).

## [3.73.1] - 2026-11-09

_A patch release. Branches now sit in three pools (open, parked, merged) with their own caps and ages (Plan 00571 Phase 3); a repository admin seat is no longer locked out by a non-admin's issue assignment (Plan 00573); releases ship attested arm64 relay and hooks-screen binaries (Plan 00572); and a run of fedora-desktop field reports is fixed (Plan 00474). Adds config keys only (`branches.parked.*`, `branches.merged.*`, `branches.bot_owned`). No breaking change, no pre-upgrade or post-upgrade task._

### Added

- Branch pools: parked and merged-but-undeleted branches no longer count against `branches.wip.cap`. Each is its own pool with a cap (`branches.parked.cap`, `branches.merged.cap`, default `wip.cap`), a maximum age (`branches.parked.max_age_days`, `branches.merged.max_age_days`, default the dormancy preset's `block_days`) and a `mode` (`block`, `warn`, `off`). Branch creation is denied while a pool is full or holds a stale member (`R-BRANCH-PARKED-POOL`, `R-BRANCH-MERGED-POOL`) (Plan 00571 Phase 3; Addresses #165).
- `branch-keep <name> --reason "<text>"` keeps a merged branch for the merged pool's age, recorded as a git note every clone sees; `branch-sweep --clean --remote` fetches the keeps first and refuses the remote half if it cannot (Plan 00571).
- `branches.bot_owned` (default `dependabot/*`): bot-owned branches are in no pool, never counted, never cleaned, and listed in their own sweep section (Plan 00571; Addresses #165).
- `issue-validity N --claim` performs a recorded takeover when the signed-in account is a repository admin and every other assignee is a non-admin: it switches the assignee, verifies the admin is the sole assignee and comments the previous assignee(s) (Plan 00573).
- Releases carry attested `hooks-relay-<triple>` and `hooks-screen-<triple>` binaries for x86_64 and aarch64, built natively on each runner, covered by one `SHA256SUMS` with GitHub build provenance; an arm64 Linux host can download its own digest-verified relay (Plan 00572 Task 3.2).
- CI: a native-builds matrix that builds and runs the relay and hooks-screen on both architectures, a non-blocking arm64 unit-test job, a composite setup action with a `uv.lock`-keyed cache, grouped weekly Dependabot updates, and every external action pinned to a full commit SHA (Plan 00572).

### Changed

- The assignment guard and `issue-validity` allow a repository admin seat to work an issue held only by non-admins, with an advisory naming the assignee and the takeover command. Non-admin seats and another admin's assignment are unchanged; an unreadable permission never grants the override (Plan 00573).
- Re-parking a branch needs a new reason; a same-reason re-park is refused (Plan 00571).
- The WorktreeCreate wait `init.sh` allows is now 90 seconds (was 85) because the creation guard makes one more git call (Plan 00571).
- `--clean` skip lines for Claude-owned worktrees under `.claude/worktrees/` now name `worktree-reap --reap --only <name>` (Plan 00571).
- Release housekeeping: vendored remote docs refreshed.

### Fixed

- `UPGRADE_METADATA`'s `modified_files` lists only the files the upgrade created, modified or deleted; files uncommitted beforehand are recorded with a content hash and listed only if the upgrade changed them again (Plan 00474 N588).
- The branch creation guard never counts the default branch, or a name matching `branches.exempt`, `branches.integration_lines` or `branches.protected_names`, as new work (Plan 00474 N593).
- `worktree-reap --reap-branches` deletes merged branches through the `delete-branch` path (containment proof, recovery bundle) instead of a plain `git branch -d`, reports a kept branch as `KEPT` with the reason and exits non-zero (Plan 00571 D2).
- Running-agent worktree protection compares paths after resolving them against the project root, so relative paths, trailing separators and symlinked routes match (Plan 00571 D1).
- The ccy supervisor no longer hangs on a FIFO, socket or device in a signal directory or `/proc`: entries are opened non-blocking and read only when regular files (Plan 00474 N592).
- An upgrade to a commit whose short SHA is all digits is no longer stopped as a "MAJOR version change"; a release is recognised only when `v`-prefixed or dotted (Plan 00474 N598).
- The transport probe checks the host's own musl relay target (`aarch64-unknown-linux-musl` on arm64) instead of always asking for the x86_64 one (Plan 00572 Task 3.3).
- The branch creation guard trusts a SessionStart "merged" or "stale" label only while the branch is still at the tip the label recorded, so a merged branch that later gains commits no longer denies every branch creation with `R-BRANCH-MERGED-POOL` (a deny `branch-sweep --clean` and `branch-keep` both refuse to clear); it is judged by its live state instead (release review D1).
- The "left alone" hint for a worktree under `.claude/worktrees/` names `worktree-reap --reap --only <directory>` with the worktree's directory name, which is what `--only` matches, instead of the branch name, so the suggested command acts when the two differ (release review D2).
- An admin issue takeover that loses a race to another assignee puts the previous assignees back when it backs off, instead of leaving them silently unassigned (release review D3).
- The branch inventory's pool pass honours `sweep.budget_ms` and the inventory cache: once the budget is spent it makes no further git calls (a parked branch's `park_count` stays unknown and a merged branch is not called stale), and park counts are cached by tip (release review D4).
- Test hardening: a pinned clock in the bundle-path collision test, a `Timeout` constant in the target-release test, and a black-formatted FIFO test.

## [3.73.0] - 2026-11-07

_A branch-hygiene and hardening release. `branch-sweep --clean --remote` clears merged branches on the remote as well as locally, and recovery bundles accumulate instead of overwriting each other (Plan 00571 Phase 2); branch containment sees a branch a remote keeps under a namespace the clone never fetches (Plan 00570); the ccy supervisor finds `hooks-screen` by host architecture, including arm64 (Plan 00569); the `gh` view guards suggest a command that returns the body (Plan 00565); and `lsp_enforcement` stops denying a grep over extensionless files (Plan 00567). CI is sharded by wall-clock time (Plan 00572 Phases 1-2). No breaking change, no config-changes manifest, no pre-upgrade or post-upgrade task._

### Added

- `branch-sweep --clean --remote` also deletes merged branches on `branches.remote`, using the proof the remote-delete guard applies to an agent's `git push --delete` (the tip is an ancestor of the default branch or an integration line and `git ls-remote` confirms the live tip); each delete carries a lease on that tip and the remote tips go into the same recovery bundle (Plan 00571; Addresses #165).
- `delete-branch` and `branch-sweep` make one bounded `git ls-remote` when a branch would otherwise be unproven, and accept a remote ref at, or descending from, the branch tip (for example under `refs/archive/`) as proof the remote holds it; `delete-branch` names the new tier `remote-held` (Plan 00570; Addresses #166).
- `screen/build.sh` defaults `SCREEN_TARGET` from `uname -m` (x86_64/amd64 or aarch64/arm64, both musl) and refuses an unknown architecture (Plan 00569; Addresses #174).
- Every report that lists a merged branch (the sweep, the WIP-cap deny, the stop guard) names `branch-sweep --clean` as the one-step fix, and `worktree-reap --reap-branches` prints each merged branch it skipped because it is not agent-owned (Plan 00571; Addresses #165).
- CI: a QA gate aggregator job in `qa.yml`, one reusable shard workflow shared by `release-gate.yml` and `qa.yml`, job summaries and artifact retention (Plan 00572 Phases 1-2).

### Changed

- `delete-branch` recovery bundles accumulate: each call writes its own bundle under `untracked/deleted-branches/` named by UTC time plus a random suffix and prints one exact restore line per deleted branch; `branch-sweep --clean` uses the same naming, and an explicit `--bundle PATH` that already exists is refused rather than overwritten (Plan 00571; Addresses #165).
- `branch-sweep --clean` and `worktree-reap` leave running agents' worktrees and branches alone: a `running` work-queue record, a worktree under `.claude/worktrees/` or a `locked` worktree is skipped with a `Skipped <name>: ...` reason (Plan 00571).
- The branch stop guard treats a running work-queue branch as handed over (Plan 00571 Task 2.5).
- The ccy supervisor derives the `hooks-screen` build target from the host architecture instead of a name pinned to `x86_64-unknown-linux-musl`; an unsupported architecture skips that candidate and the fail-open note names the architecture and the build searched for (Plan 00569; Addresses #174).
- The session-start branch summary and the branch creation guard stay network-free, and their text now says what was checked and points to `branch-sweep` for the remote check (Plan 00570; Addresses #166).
- The `gh_issue_comments` and `gh_pr_comments` guards suggest `--json title,body,state,comments` (plus `author` for pull requests) instead of `--comments`, which drops the body in non-interactive output; what they match and block is unchanged (Plan 00565; Addresses #158).
- CI: mapped tests are skipped when the full-suite fallback will run, one concurrency group per main push, and the integration and handler shards are rebalanced (Plan 00572 Phases 1-2).
- The release slate check recognises the sharded full tier (`QA static` and `Full suite` jobs) (Plan 00572 Task 1.5).
- Vendored remote docs refreshed (release housekeeping).

### Fixed

- `lsp_enforcement` no longer denies a symbol-like grep naming two or more extensionless files that no language server serves: named files are judged by their own suffix, so file and directory forms get the same advisory, while a served suffix is still enforced (Plan 00567; Addresses #162).
- A branch a remote keeps outside `refs/heads` is no longer reported as contained nowhere, and the sweep no longer advises a `git push -u` that re-creates it (Plan 00570; Addresses #166).
- A freshly spawned agent's branch, which sits at the default branch's tip and so looked merged, is no longer removed by `branch-sweep --clean` (Plan 00571).
- Regression tests lock in that nested `WorktreeCreate` with symlink seeds works (already fixed by N563; Plan 00566; Addresses #161).

## [3.72.1] - 2026-11-05

_A patch release on the branch-hygiene line. `optimise` suggests `claudeMdExcludes` for worktrees kept under the project root (Plan 00563), a merged integration line such as `release/*` becomes deletable by an agent (Plan 00474, N577), and removing a worktree no longer refuses over a seeded symlink (Plan 00474, N573). Release-branch workflows should declare `branches.integration_lines: ["release/*"]`. No breaking change, no config-changes manifest, no pre-upgrade or post-upgrade task._

### Added

- `hooks-daemon optimise` prints an unscored suggestion with the exact `claudeMdExcludes` globs to add when git worktrees live under the project root and no glob in `.claude/settings.json` or `.claude/settings.local.json` covers them; it only suggests and writes nothing unless confirmed at the apply prompt (Plan 00563; Addresses #156).

### Changed

- A merged integration line (a `branches.integration_lines` glob such as `release/*`) is judged by the same proof as any other branch, against the default branch only, so an agent may delete it locally (`delete-branch`, the WorktreeRemove cleanup) and on the remote (R-GIT-PUSH-DELETE-REMOTE) once its remote-tracking tip is an ancestor of the default branch and `git ls-remote` confirms the live tip. An unmerged line is still refused with a message saying so; the default branch, `branches.exempt`, `branches.protected_names` and tags are refused as before (Plan 00474, N577).
- Feature branches merged into a declared integration line count as merged for the remote-delete guard, the WorktreeRemove cleanup and the post-merge cleanup, and the line itself is never counted toward the branch caps (Plan 00474, N577).
- Maintenance: `scripts/release/check_release_ci.py` made executable (Plan 00474, N575).
- Vendored remote docs refreshed, and the Claude Code version record for this release added (Claude Code 2.1.318, empty review range).

### Fixed

- The `git worktree remove` guard (R-GIT-WORKTREE-REMOVE-FORCE) no longer lists an ignored symlink, such as a file `worktree_create` seeds with `default_mode: symlink`, as content the removal would lose; real ignored files and non-empty ignored directories still block (Plan 00474, N573).
- Release-review fixes (Plan 00474, N580): `delete-branch` proves an integration line against the default branch alone, whatever `--protected-ref` names, and refuses every line when no default resolves; `classify_branch` refuses a line given an empty proof-target list; `cleanup_after_merge` always protects the resolved default branch, even after a merge into an integration line; `optimise`'s `claudeMdExcludes` check reports an unreadable worktree directory instead of crashing.

## [3.72.0] - 2026-11-04

_A branch-hygiene, relay-by-default and hardening release. A new top-level `branches:` block and nine handlers keep branch work from piling up (a repository-wide WIP cap, a dormancy block, lossless forced removal, an evacuate-then-destroy deny, creator and touch records, a branch stop guard, post-merge cleanup and a `branch-sweep` report; Plan 00558); the Rust relay is the default hook transport on Linux (Plan 00554); a venv whose Python changed underneath it is rebuilt and a daemon that cannot start no longer locks the session out (Plan 00555); `mkplan.bash` reads remote plan numbers before allocating (Plan 00562); a merge conflict can no longer brick a session through the hook stubs (Plan 00552); and `secret_file_guard` stops denying read-only commands on six false-positive shapes (Plan 00556). `breaking: false` in the config-changes manifest: its `renamed` and `changed` entries all keep working on an existing config (the old keys are read as aliases for one release, an explicit `relay_enabled: false` is kept), and no pre-upgrade or post-upgrade task ships. Check `bin/hooks-daemon branch-sweep` before upgrading a repository that holds a branch idle for 30 days or more: new branches are blocked until it is merged, parked or deleted._

### Added

- Branch hygiene (Plan 00558; Addresses #152, #153, #155): the top-level `branches:` config block (`default`, `remote`, `integration_lines`, `exempt`, `protected_names`, `wip`, `duplicates`, `dormancy`, `stop_guard`, `force_removal`, `evacuation`, `cleanup_after_merge`, `sweep`).
- `bin/hooks-daemon branch-sweep` reports every local and remote branch by state (`--json`, `--all`), and `branch-sweep --clean [--dry-run]` deletes merged and patch-equivalent branches behind a recovery bundle under `untracked/branch-cleanup/`; the SessionStart `branch_sweep` summary replaces `branch_count_advisor` (Plan 00558).
- `branch_creation_guard` (PreToolUse; rules R-BRANCH-WIP-CAP and R-BRANCH-DORMANT) denies a new branch or isolated agent worktree while the open work branches are at `branches.wip.cap` (default 10) or a branch is at the dormancy block stage (30 days), and WorktreeCreate applies the same verdict (Plan 00558).
- `bin/hooks-daemon branch-park <name> --reason <text>` (and `--clear`) exempts a branch from the dormancy stages; `branches.dormancy.preset: strict` is suggested by `optimise-checklist` (Plan 00558).
- `branch_touch_recorder` (PostToolUse) writes each branch's creator and the sessions and agents that touched it into git config (Plan 00558).
- `branch_stop_guard` (Stop) and `branch_subagent_stop_guard` (SubagentStop) deny, at most three times, a stop that leaves a dirty worktree, commits no remote holds or a merged branch not deleted, and add an hourly noisy-dormancy line (Plan 00558).
- `cleanup_after_merge` (PostToolUse) advises or performs deletion of a branch after `git merge` into the default branch or an integration line, per `branches.cleanup_after_merge.mode` (Plan 00558).
- Rules R-GIT-WORKTREE-REMOVE-FORCE and R-GIT-EVACUATE-THEN-DESTROY, with the PostToolUse `evacuation_recorder` and the UserPromptSubmit `evacuation_turn_marker` extending the second across commands of one turn (Plan 00558).
- `hooks-daemon repair-install` restores broken hook stubs and `.claude/init.sh` from a terminal with no session or daemon (`--check`, `--reconcile-settings`); install and upgrade write a managed `.gitattributes` block setting `-merge` on `.claude/hooks/**` and `.claude/init.sh` (Plan 00552).
- `hooks-daemon diagnose` runs with no venv and no daemon, naming interpreter drift, the last build result and its log; `hooks-daemon status` reports stops let through while the daemon was down; the fail-closed guard allows a small read-only set while the daemon is unreachable (Plan 00555).
- A `venv_interpreter_trust` QA check blocks code that trusts a venv interpreter without comparing its `major.minor` (Plan 00555).
- `hooks-daemon check` gains an "Idle Compaction" line, and session start writes `idleCompaction: true` to `~/.claude/settings.json` when the key is absent (Plan 00557).
- `hooks-screen`, a Rust helper that renders terminal output so the ccy supervisor can decide its focus hold from the screen (`CCY_SCREEN_CAPTURE=1` collects captures; Plan 00538).
- `persist_every_crossings` for `goal_loop_detector`, which logs a `loop-persisting` transition, and `bin/hooks-daemon clear-goal` for an agent to retract its own stuck goal (Plan 00501).
- `mkplan.bash` fetches the default remote and reads plan folder names on every remote branch before allocating a number (Plan 00562; Addresses #154).

### Changed

- **Default change:** the Rust relay is the default hook transport on Linux x86_64 (downloaded, digest-verified) and aarch64 (built from source); `daemon.transport.relay_enabled` resolves to true where the host can run it and false elsewhere, and `relay_source` defaults to `auto`. An explicit `false` is kept and an explicit `null` is rejected (Plan 00554).
- **Default change:** `goal_loop_detector` defaults to `mode: act` (it was `observe`); a loop is entered once per fingerprint, its fingerprint hashes the committed tree by content, and a Blocked plan drops out of the session's combined goal (Plan 00501).
- The ccy supervisor's main-thread focus hold is off unless `CCY_FOCUS_HOLD=1` (Plan 00474).
- `worktree_remove` no longer runs `git worktree remove --force`: it removes only a linked worktree where nothing would be lost, and deletes the worktree's merged branch (Plan 00558; Addresses #155).
- `destructive_git` allows `git branch -D` and `git update-ref -d` when every tip is reachable from a surviving ref, judges `git worktree remove` on what it would lose, accepts remote branches merged into an integration line, refuses to delete the default branch, an integration line, an exempt or a protected name, and confirms a batched remote delete with one `git ls-remote` per remote (Plan 00558; Addresses #153).
- `delete-branch --protected-ref` and `worktree-reap --base-branch` default to the configured default branch; `worktree-reap` orphan pruning also covers `<slug>-<8 hex>` branches (Plan 00558).
- `.claude/init.sh` waits 85 seconds for WorktreeCreate, which now makes more git calls (Plan 00558).
- The `supervisor_indicator` status segment is green only for a session the supervisor oversees (Plan 00553; Addresses #140).
- Every venv check compares the `major.minor` recorded in `pyvenv.cfg` with the interpreter that will run, so a drifted venv is rebuilt (Plan 00555).
- A `sensitive_content` public-pattern deny names the pattern and where it matched, never the matched text (Plan 00514; Addresses #92).
- Deny messages and advice name the daemon wrapper that exists for the install mode in use (`.claude/hooks-daemon/bin/hooks-daemon` on a client install; Plan 00556; Addresses #147).
- `secret_file_guard` judges a bare dotted word as a mention only when it names an existing, indexed or file-opening operand; a pattern-only grep is judged statement by statement; redirection operators (`2>&1`, `&>file`) no longer void a trusted consumer's exemption; a bare `**` is judged on the shell snapshots' `globstar` and `dotglob` state (Plan 00556; Addresses #142, #143, #144, #145, #146).
- `write_protected_paths` reads awk programs, wildcard-only globs and heredoc bodies precisely, so read-only commands are no longer denied as writes (Plan 00556; Addresses #141).
- The awaiting-human legacy pattern requires "only" (`waiting only on the user's decision`); `[awaiting-human]` is unchanged (Plan 00474; Addresses #149).
- The sub-agent context budget reads context from the last `message` entry of `usage.iterations`, not the summed top level, and its soft advisory no longer says "then stop" when `hard_tokens` is off (Plan 00474; Addresses #150).
- The `claudeMdExcludes` setting keeps a worktree-root `CLAUDE.md` from loading twice for worktree sub-agents, and `optimise` suggests it (Plans 00561, 00563; Addresses #156).
- `plan_number_helper` ignores a path inside one numbered plan folder (Plan 00474).
- The daemon spend ledger counts as a regenerable store, so it no longer blocks removing a merged worktree (Plan 00558; Addresses #152).
- The vendored remote documentation was refetched (release housekeeping).

### Fixed

- A merge, rebase or stash pop conflicting on a hook stub or `.claude/init.sh` no longer bricks every event: each stub runs `bash -n` on `init.sh` and fails open with a named message (Plan 00552).
- A venv whose Python changed underneath it (for example 3.11 to 3.13) is rebuilt instead of failing every daemon start with `ModuleNotFoundError`; a daemon that cannot start no longer locks the session out, and a Stop blocked while the daemon is down is allowed on the third consecutive block (Plan 00555).
- Two `mkplan.bash` runs can no longer take the same plan number: the lock is an exclusive-create file (not `mkdir`, which the Rust uutils coreutils on Ubuntu 25.10 and later can report as succeeding twice), and an interrupted run releases the lock and exits without creating anything. The venv build lock fallback and the background-sync lock use the same fix (Plan 00474).
- The automatic relay repair starts on a uv-managed CPython (no `POSIX_SPAWN_SETSID`) through `subprocess.Popen(start_new_session=True)` (Plan 00474).
- Probing a venv interpreter no longer leaves a stray `sleep` attached to PID 1 (Plan 00474).
- Generated forwarders and the relay guard no longer use bash 4-only constructs (macOS bash 3.2), and a relay binary built for another OS or architecture is detected as defective and removed (Plan 00554).
- A goal-loop in which a stand-in's journal-only commit re-armed the fingerprint no longer splits into many `would-enter` records (Plan 00501).
- Branch containment: a tip held only by a local tag is contained nowhere, a branch that never moved is not called merged by the stop guard, `branch-park` parks a remote-only branch by fast-forward push, and an empty directory or symlinked store never blocks worktree removal (Plan 00558).
- `plan_number_helper` no longer denies listing inside an existing plan folder as plan-number discovery (Plan 00474).
- Compound commands with a pattern-only `grep`, `awk` comparisons and `2>&1` no longer draw false `secret_file_guard` and `write_protected_paths` denials (Plan 00556).
- Release review fixes to this release's own branch-hygiene work (Plan 00558):
  - `reap --reap-branches` no longer prunes an ordinary merged branch whose name ends in eight hex digits (`release-20261104`), and never prunes a protected, integration-line or exempt branch.
  - The creation guard and the `branch-sweep` report now use one default-branch rule and one WIP-cap rule, including the legacy `max_open_branches` while `branches.wip.cap` is unset.
  - The stop guard treats a failed worktree listing as unknown, not clean.
  - A plain (unforced) `git worktree remove` of a detached worktree whose commits no ref holds is now denied like the forced form, and WorktreeRemove keeps such a worktree.
  - A diff of committed revisions is no longer recorded as an evacuation, and a removal whose path cannot be placed no longer matches one.
- `command_hints` no longer crashes with a `KeyError` when two requests arrive together right after a daemon start.
- The eight language-aware handlers (`pipe_blocker`, `qa_suppression`, `tdd_enforcement`, `error_hiding_blocker`, `security_antipattern`, `comment_size`, `comment_changelog`, `lint_on_edit`) apply their language filter once under a lock, so a request that arrives with another right after a daemon start never sees the unfiltered set.
- The status-line `supervisor_indicator` walks the process table outside its shared lock, so one session's walk no longer delays every other session's render.
- A `sensitive_content` deny on an Edit names "line N of the edited text" instead of presenting that number as a line of the file.
- `mkplan.bash` falls back to `gtimeout`, then to no time limit, where `timeout` is missing (stock macOS), so the remote plan-number scan runs there (Plan 00562).
- The hook-path remote plan-number scan reads every remote branch's plan folders in one batched git call under one deadline instead of one process per branch, and a plan written with the advertised remote-aware number is recorded by the counter, so the commit gate accepts it (Plan 00562).
- `limit_rebrief` recognises Claude Code's "5-hour limit" wording (2.1.312) as well as "session limit" and "weekly limit".

## [3.71.0] - 2026-10-23

_A session-modes, relay-by-default and release-pipeline release. A session now has first-class modes (`awaiting-human`, `focus`, `goal-blocked`, `manual-goals`) that are visible on the status line, logged, and read by the ccy supervisor (Plan 00501); the Rust relay is on by default for new installs and a broken relay binary is reported instead of running a call unguarded (Plan 00529); the status line gets a cheap tick (Plan 00542); the dispatch pool is configurable and a saturated daemon can be restarted from inside a session (Plan 00533); a plan journal is one file per entry (Plan 00543); the daemon ships a `docs-optimise` skill (Plan 00532); and a release now goes through a pull request whose CI is the gate (Plan 00476). `breaking: false` in the config-changes manifest, and no pre-upgrade or post-upgrade task ships. Two retired options are listed under Removed; a config that still sets them validates with a warning, so the removal is not breaking._

### Added

- Session modes: `awaiting-human` is a mode ended only by a human prompt in the same session (no marker file); `hooks-daemon focus <task>` (handler `focus_mode_trigger`, `/mode focus`, `hooks-daemon session-mode`) points one session at one task; `manual-goals` hands a session's goal to the human (`hooks-daemon goals off|on`, `/mode goals manual|auto`); the `session_mode_indicator` status segment shows the top mode; `hooks-daemon mode-history` prints the transition log (Plan 00501).
- `goal_loop_detector` (Stop; observes by default, `mode: act` ends a loop) and attribution of every typed `/goal clear` to the supervisor or the human (Plan 00501).
- The ccy supervisor reads session modes and types no work-driving prompt while a session is blocked (Plan 00501); holds every send while focus may be on a sub-agent (Plan 00537); writes a `restart-pending.json` record before a restart `/exit` (Plan 00539); and counts as its own only sessions in its child process tree (Plan 00551; Addresses #138).
- `daemon.chain.max_inflight` and `daemon.chain.slot_wait_seconds` configure the dispatch pool; the exact restart command is judged without a pool slot, and sustained saturation is logged (Plan 00533; Addresses #124).
- `daemon.transport.relay_source: auto`, one shared `scripts/install/relay_provision.sh` for install and upgrade, and the SessionStart `relay_binary_checker`; `hooks-daemon status` warns about a missing relay binary (Plan 00529; Addresses #131).
- A status-line fast path built from bash builtins that asks the daemon for raw text (Plan 00542; Addresses #131).
- The `docs-optimise` skill, the pinned instruction-loading contract and `docs-qa --footprint` (Plan 00532; Addresses #123).
- `layout.ansible_configs` maps a play glob to the `ansible.cfg` both lint gates run under (Plan 00547; Addresses #128).
- `src/claude_code_hooks_daemon/python_floor.py` declares the minimum Python once and every entry point refuses an older one in a single line; `scripts/qa/check_bare_python_invocation.py` keeps shell scripts from calling a bare `python3` (Plan 00546; Addresses #130).
- `mkplan.bash --journal` writes one file per entry under `JOURNAL/YYYY-MM-DD/` (Plan 00543; Addresses #135).
- The release pipeline: a `release-gate.yml` workflow runs the whole gate on a `release/<version>` pull request, the release state records that run, `scripts/release/check_release_ci.py` verifies it before tagging, and the `release_merge_freeze` project handler freezes other merges to `main` meanwhile (Plan 00476; Addresses #107).
- An early usage-resume tick re-evaluates the pause against a fresh reading (Plan 00479; Addresses #132).

### Changed

- The example config and `init-config` enable the relay (`relay_enabled: true`, `relay_source: auto`); an explicit `false` and a partial `transport` block are kept (Plan 00529).
- The spend-meter segment is `⚙ 1 agent (sonnet) · 127k`, shown only while sub-agents run, with a plain unit and fresh agents no longer counted as unmeasured (Plans 00545, 00474; Addresses #133).
- The upgrade's stale-venv cleanup runs on the resolved interpreter and warns loudly when it cannot (Plan 00546).
- Install, upgrade and support scripts run the resolved interpreter or stop with a named reason (Plan 00546).
- `subagent_full_qa_blocker` judges a script it cannot finish as `too-much-code-to-judge`, and parses each script once per judgement (Plan 00474).
- The `transcript_archiver` advisory names the leftover `untracked/transcripts/` directory (Plan 00541; Addresses #52).
- A usage-pause lifts before its resume time when a fresh reading is under the ceiling (Plan 00479).
- The CPU-timing sweeps run in their own CI job (Plan 00476), and a lint timeout is scored as an inconclusive probe (Plan 00474).
- `docs-qa --footprint` marks an on-demand file (a nested `CLAUDE.md` and its imports) over Claude Code's per-file limit as `truncated` and says Claude Code loads only its start, instead of calling it skipped; a nested `CLAUDE.md`'s imports count as on-demand; the instruction-loading contract is re-audited against Claude Code 2.1.309 (Plan 00474 N535).
- The goal-loop detector's manual-goals message no longer promises that no automated clear happens: the detector can still clear a goal to break a loop (Plan 00474).

### Removed

- The `expiry_hours` option of `failsafe_cron_blockage_suppressor` and the `marker_expiry_hours` option of `idle_workable_issue_stop_gate` (the awaiting-human lifetime is fixed at 24 hours). A config that still sets either validates and logs a WARNING naming the key; delete it to clear the warning. Not breaking (Plan 00501).

### Fixed

- A relay binary that is corrupt no longer lets a tool call run with no PreToolUse guard, and every relay-eligible answer names the fault (Plan 00529).
- `issue-validity N --claim` works when no approved author list is configured (Plan 00544; Addresses #129).
- A ccy wrapper written with an interpreter in front of the supervisor, broken by 3.69.0 and 3.70.0, is repaired by the next upgrade (Plan 00540; Addresses #126).
- The doc-write jail runs under Python 3.8 and 3.9 (Plan 00546; Addresses #130).
- A saturated daemon no longer escalates a stop to SIGKILL (Plan 00533).
- A status-line fault is reported in red instead of silently taking the slow path (Plan 00542).
- The ccy supervisor no longer acts on another terminal's sessions outside a private PID namespace (Plan 00551; Addresses #138).
- Plan QA and docs QA read journal entry files and legacy day-files alike, and no handler message tells an agent to write to a day-file (Plan 00543).
- One unreadable `*.session-modes` file no longer breaks the session-modes registry for every session: it is logged and skipped, and a failed legacy-marker import keeps the loaded modes (Plan 00474).
- A `/goal clear` is attributed once even after a daemon restart has evicted its transition-log record (Plan 00474).
- A timed-out capacity-exempt call (such as the restart command) no longer uses up the ordinary straggler cap of the dispatch pool, and the goal-loop detector never checkpoints a transcript mid-line (Plan 00474).
- A relay repair started at session start records its child's pid at once and reaps the child, so a repair that died reads as FAILED instead of running for ever; the install/upgrade relay banner names the binary's actual defect (Plan 00474).
- `lint_on_edit` and the staged lint gate run a sub-project file's linter from the same directory and resolve the same linter binary (the sub-project's own tool directories, such as `node_modules/.bin`, first) (Plan 00474 N538).
- `docs-qa --footprint` no longer takes a backticked or fenced `<hooksdaemon>` mention for the daemon-owned block (Plan 00474).
- The `session_mode_indicator` status segment shows a named error instead of failing when the usage-pause path cannot be resolved (Plan 00474).
- ccy supervisor (HOST code, takes effect only when ccy is relaunched; the worker hot reload is not enough): an Alt/Meta chord (Esc followed by a printable key) no longer releases the focus hold, and a `/goal clear` the supervisor decided but did not type (held, or the terminal write failed) removes its attribution record, so a human clear soon after is not credited to the supervisor. Separately, a failed goal-clear record write no longer leaves a temp file behind (Plan 00474 N537).

## [3.70.0] - 2026-10-17

_A start-up-speed, venv-hygiene and guard-precision release. The pre-deploy upgrade gate loses its owner-approval stop (Plan 00503); the daemon binds its socket before non-essential start-up work and parses its config once (Plan 00495); venvs are judged by one staleness rule and the ones it cannot prove stale are surfaced (Plan 00517); sub-agent spend and model tiers are measured and advised on (Plans 00471, 00472); and a new opt-in `write_protected_paths` handler keeps listed files read-only for agents (Plan 00499). `breaking: false` in the config-changes manifest, but the removals below are documented in the upgrade guide `CLAUDE/UPGRADES/v3/v3.69.0-to-v3.70.0/`. Three post-upgrade tasks apply (two recommended, one optional)._

### Added

- `write_protected_paths` (opt-in, off by default, inert without `options.paths`): agents may read but never create, change, move onto or delete a listed path, by `Write`, `Edit`, `NotebookEdit` or any Bash route (Plan 00499; Addresses #88).
- `subagent_full_qa_blocker` takes `options.exempt_agent_types`, so a dedicated QA agent may run the full gate one run at a time; the new silent `agent_dispatch_recorder` records each named dispatch's agent type (Plan 00518).
- Sub-agent spend is measured and advised on: `subagent_context_budget` (soft handoff advice, optional hard limit), a resume guard for cold large agents, a handoff gate at stop, and a spend ledger, read with `hooks-daemon spend` and shown by the `spend_meter` status segment (Plan 00471). The model each sub-agent runs on is recorded by `dispatch_model_recorder` and a cheaper tier is suggested; `hooks-daemon tiers` reports the measurements (Plan 00472).
- `operator_signal_notice` (PostToolUse, enabled by default) delivers a host reboot or shutdown warning to an agent in the middle of a long turn (Plan 00508).
- `idle_workable_issue_stop_gate` refuses an idle stop while a workable issue exists and nothing is in flight (`R-STOP-IDLE-WITH-WORKABLE-ISSUE`) (Plan 00470).
- `unproven_venv_advisor` (SessionStart) lists venvs the code cannot prove stale, with the exact `prune-venvs --unproven` command; `prune-venvs --stale` and `--unproven PATH` replace the removed flag (Plan 00517).
- `persistent_crons.initial_thread_only` (default `true`): only a session's initial thread must hold the declared crons (Plan 00470).
- `llm_qa.py` gains an `inline_suppressions` gate that fails a suppression carrying no reason, runs every static detector before the tests, and explains any rule ID with `--explain` (Plan 00484).
- `hooks-daemon exceptions` lists what exempts something from a guard, and `hooks-daemon probe <event> --only <handler>` runs one handler alone; `defences` carries a `defect_class` and a `kind` per row and lists three batch checkers (Plan 00484).
- A `$` spend-limit chip in the status-line usage segment, a visible `USAGE CEILING SUPPRESSED` signal while the owner override is in force, and an opt-in commit block for the fake-values registry (Plans 00474, 00479).
- The daemon ships a project-neutral `hooks-daemon-plan-fact-checker` agent, which a project can tune and be told when the template moves (Plans 00474, 00531).
- `claude_code_hooks_daemon.utils.deliberate_swallow.log_and_continue(logger, exc, reason=...)`, the one accepted form of a deliberate log-and-continue (Plan 00474).
- `idle_housekeeping_advisory` also reports old scratch files and changed-green refs of deleted branches (Plan 00470).
- `provision.sh` syncs a daemon clone at another version than the project expects, and a pulled `daemon.expected_version` upgrade syncs itself in the background (Plan 00477).
- `init.sh` names each daemon-down state (`VENV BUILDING`, `VENV MISSING`, `VERSION MISMATCH`, `NOT PROVISIONED`), and a fresh clone of the daemon's own repository builds its venv with no manual step (Plan 00488).
- `tdd_enforcement` finds the Maven/Gradle test source set (Plan 00520), and `qa_suppression` also blocks gosec `nosec` (Plan 00527).
- `remote-docs refresh` says why a document failed, retries once, and keeps each document's recorded fidelity (Plans 00474, 00504).
- The host status-line segment shows the session role as `role@host` (Plan 00474).

### Changed

- **An upgrade no longer waits for the project owner's approval.** What used to need it (a MAJOR bump, a `breaking: true` manifest, a `critical` pre-upgrade task found in the project, an unreadable installed version) is listed first under "READ THIS FIRST" in the reading the gate already stops on; a large jump also prints phasing advice (Plan 00503; Addresses #112).
- The daemon binds its socket before the non-essential start-up work, parses its config once on the C YAML parser, discovers the handler registry once per process, caches the docs and plan QA session-start sweeps, and skips the markdown formatter when the regenerated CLAUDE.md block is unchanged (Plan 00495).
- `destructive_git`, `git_stash`, `curl_pipe_shell`, `worktree_file_copy` and `root_recursion_guard` judge what a command runs rather than text it mentions (Plan 00483).
- `error_hiding_blocker` blocks a `suppress()` naming `Exception` or `BaseException` (Plan 00474).
- `branch_count_advisor` and `merge_qa_advisor` treat `agent-*` dispatch branches as work branches (Plan 00474).
- `/hooks-daemon optimise` no longer recommends `daemon_stats` outside the daemon's own repository (Plan 00474).
- An upgrade removes stale venvs only on a positive finding, restores dropped opt-in handlers before it restarts the daemon, and every venv build rebuilds a venv made for an older lock (Plans 00474, 00517).
- The installed daemon version is read from `version.py`, not venv metadata (Plan 00517).
- The deny text no longer claims batched tool calls were cancelled; every deny carries one `To disable:` footer; more denials print a `BLOCKED [R-...]` identifier; `verdicts.jsonl` records the rule ID (Plans 00474, 00484, 00511).
- Worktree events get a budget longer than their git call (Plan 00512).
- The vendored hooks contract matches the current upstream hooks doc (Plan 00474).
- `hooks-daemon defences --json` lists only the content and commit gates (the Defences), so its row count drops sharply; use `explain-rule --list` for every rule, and skip that listing's new last pointer line when parsing it as TSV (Plan 00484).

### Fixed

- A venv cache miss no longer costs the probe's full five-second timeout (Plan 00500).
- The status line no longer goes blank while the daemon is down, and keeps the context figure on a narrow terminal (Plans 00488, 00474).
- `tdd_enforcement` checks a worktree's own test against a declared `test_path_map` (Addresses #74), no longer gates a `Write` over an existing file, and handles Go per package (Plans 00505, 00521, 00527).
- `comment_size` and `comment_changelog` no longer read an unclosed `/*` as a comment to the end of the file (Plan 00506; Addresses #75).
- `lint_on_edit` checks a Rust file as a module of its own crate (Plan 00507; Addresses #76, #89), no longer denies half a Go change, and no longer denies a valid Ansible task or handler file (Plans 00527, 00474; Addresses #121).
- `staged_lint_gate` vets Go from its module root (Plan 00525); the conflict-marker gate scans only what the commit records (Plan 00474).
- `list-venvs` and `prune-venvs` name the venv in use, and `prune-venvs` never selects the running venv (Plans 00474, 00517; Addresses #120).
- The markdown formatter keeps GitHub footnotes (Addresses #122), honours `exclude_paths`, and leaves nested checkouts alone (Plans 00474, 00509); the docs QA edit lint skips nested checkouts and gitignored files (Plan 00510).
- The plan fact-check feed names real files and no longer loses a check (Plan 00474); `issue_filing_gate` reads `gh` flags from shell words; a quoted heredoc fed to `git merge` is read as data (Plan 00474).
- A git failure at daemon start is reported as git, not as an invalid configuration; a deeply nested config no longer kills the daemon (Plan 00474).
- A Stop re-entry with an unreadable transcript is allowed, and a substituted test interpreter no longer trips the upgrade guard (Plan 00474).
- `subagent_worktree_write_guard` binds on a first write from outside the repository and forgets a removed worktree; `worktree-reap` gives the removal time to finish (Plans 00474, 00528).
- `lsp_enforcement` judges a bare directory search by the files it holds (Plan 00527).
- Also fixed (Plan 00474): the Effort Source OK line reports what modelSettings holds; plan QA's unindexed-row finding states the accepted row forms; the merge QA report places a merge by the directory it runs in; a full_words-only `full_qa_patterns` entry judges operands as words; opening the compact summary no longer defers the post-compact resume; retiring an archived plan keeps live goals; fewer inline-code advisories; the secret-file guard judges a large script Write faster.

### Removed

- The upgrade owner-approval tier: the `upgrade_approval_guard` handler with its rules `R-UPGRADE-APPROVAL-AGENT` and `R-UPGRADE-APPROVAL-ENV-BYPASS`, the `hooks-daemon approve-upgrade` command, exit code 4 of the pre-deploy gate and the `upgrade-approvals/` markers. A config that still names `upgrade_approval_guard:` keeps validating (Plan 00503).
- `prune-venvs --all-except-current`; use `--stale` (Plan 00517).

## [3.69.0] - 2026-10-08

_A guard-correctness, autonomy-control and supervisor-extension release. The secret, quarantine and containment guards now deny only on a positive finding, judged against a cached index of protected files (Plan 00483); a project can say where the work-driving machinery may run with a top-level `autonomy:` block (Plan 00498); the ccy supervisor gains a stdlib-only plugin API, shipped as BETA (Plan 00487); GitHub issue work can be validated and claimed in code (Plan 00490); and the full QA gate gains per-step timing, resume and shards (Plan 00500). `breaking: false` - no config key is renamed or removed and no handler is removed, so no upgrade guide beyond the per-release material is needed. One recommended post-upgrade task applies to `strict_mode` projects. Session usage limits need ccy 3.82.1 or later._

### Added

- **ccy supervisor plugin API (BETA).** A launcher names a stdlib-only plugin with `--plugin <name>=<worker.py>`; its `on_idle` hook runs at the end of the idle cascade, a plugin that fails is disabled and the session told once, and a plugin can ask for a restart (exit status 75) or a fixed-template notice. Unproven in long-running use; report problems as GitHub issues. Session limits (`--max-age`, `--run-for`, `--until`) need ccy 3.82.1 or later (Plan 00487; Addresses #71).
- A top-level `autonomy:` block lists the environments (`host`, `docker`, `podman`, `lxc`, `generic`) and hosts where the work-driving machinery may run, and the new `autonomy_notice` SessionStart advisory says once when it is off. Default: every environment, so nothing changes without the block (Plan 00498).
- `host_command_guard` denies `docker run -v /:/host` and `gh auth token`, and makes a non-PyPI `pip install --index-url` and `crontab -r` human-only. `destructive_git` makes deleting a remote ref human-only (`R-GIT-PUSH-DELETE-REMOTE`); an agent may delete a branch already merged into the default branch (Plan 00483, Plan 00474).
- `hooks-daemon issue-validity N [--claim] [--list-eligible] [--json]` checks and claims a GitHub issue in code, and the opt-in `github_issue_assignment_guard` denies issue-tied work on an unclaimed, foreign or unapproved-author issue. It refuses (exit 4) when no `approved_issue_authors` list is configured; a claim switches the assignee, and two or more assignees are blocking (Plan 00490, Plan 00474).
- `hooks-daemon defences [--json]` lists every active defence from your config (Plan 00484).
- A durable `work-queue.json` and the `hooks-daemon work-queue` command record dispatched agents; the `work_queue_rebrief` SessionStart handler lists the running ones on `resume` or `compact`, and a usage-limit resume is recorded and a limit-killed agent named at the next prompt (Plan 00470).
- An `[awaiting-human]` stop must schedule a one-off `[tick:stand-in]` cron (about three hours out, `stand_in_delay_hours`), whose firing has a sub-agent choose among engineering options and journal the choice as the stand-in's ruling (Plan 00470).
- The ccy supervisor types one reconcile prompt when a long-quiet session holds only expired cron records (Plan 00470).
- A registry of approved fake values (`.claude/fake-values.yaml`), the `unlisted-fake-value` docs QA check, and `value_swaps` provenance for vendored pages (Plan 00492).
- `exclude_paths` and `extra_whitelist` entries accept `{pattern, reason}`; plain strings are reported as a config problem under `daemon.strict_mode` (Plan 00484).
- The opt-in `plan_fact_check_feed` delivers a pending fact-check to the session on the next PostToolUse event as an instruction to dispatch `plan-fact-checker` (Plan 00480).
- The upgrade names every handler it stops or starts running under the new default rules, with a restore snippet and the from-to version; `hooks-daemon check-effective-handlers --from --to` shows it for your config (Plan 00493).
- `contract_staleness` advises once per Claude Code version newer than the last changelog review; the version record, the `claude-code-changelog-reviewer` agent and RELEASING Step 1c record what each release was tested against (Plan 00486).
- `CLAUDE/Plan/mkplan.bash --resolve-conflict <day-file>` writes the union of a conflicted plan journal day-file (Plan 00474).
- A QA check, `released_changelog`, fails when a released CHANGELOG section differs from its tag (Plan 00474).
- The ccy supervisor starts through a shell launcher, `.claude/ccy/claude-supervise`, that picks Python 3.11 or later and otherwise starts `claude` unsupervised with a loud warning (Plan 00483).
- The status line shows "hooks daemon loading" instead of waiting out the start deadline while the daemon starts (Plan 00495).
- The full QA gate records each step's timing and provenance, prints a slowest-first summary, resumes with `all --resume`, and runs the tests as seven checkpointed shards with coverage combined (Plan 00500).
- RELEASING gains a named Housekeeping phase that runs on every release, starting with a refetch of every vendored remote doc.
- An ordinary-command regression gate (about 350 commands) fails if any blocking handler denies an everyday command (Plan 00483).

### Changed

- **The secret, quarantine and containment guards deny only on a finding.** A command they cannot read, a cap, a deadline or an internal error is allowed with an advisory saying what was not checked. Recursive searches and globs are judged against a cached index of protected files built from `git ls-files`, narrowed to the pathspecs a protected glob can select (Plan 00483, Plan 00474).
- The secret guard judges the path a command reaches (a `..` collapse, a leading `cd`), a leading `@FILE`, an attached short-option value, and the files a recursive search would read (Plan 00483).
- `bash_safe_mode` applies only to chains that contain a mutator again (`only_with_mutator: true`); it no longer reads compound-command syntax as ungated sequencing, and its message leads with `&&`, `|| exit 1` and a `bash -c` wrapper (Plan 00483, Plan 00474).
- A top-level `set -e` no longer counts as gating a verifier in `verification_result_gate` (Plan 00474).
- `root_recursion_guard` now defaults to priority 13, ahead of `secret_file_guard`. A fresh install from the 3.69.0 example gets 13. The upgrade moves a config that still carries the earlier example's 16 to 13, because it merges your customisations onto the new example. A config that set any other priority keeps it; set `priority: 13` (any value below 14) to get the new order (Plan 00483).
- A `MUST_*_BECAUSE` escape hatch is honoured only with a specific reason (Plan 00484).
- The short-path fallback socket, PID file, log and events directory names carry a per-host tag (Plan 00483).
- The sed, plan-folder `mkdir`, `eval`, `$'...'` and auto-close-keyword guards judge more command shapes (Plan 00483).
- A budget-exhausted commit gate has its own rule, `R-CONFLICT-MARKER-SCAN-TIMED-OUT` (Plan 00474).
- `Grep` targets named in `file_path` are judged like `path` by the secret, quarantine, reference-repo and LSP guards (Plan 00474).
- The ccy supervisor tells a compacted session that an Esc interruption is not a human rejection (Plan 00470).
- The full-QA lock file names the live holder (Plan 00474).
- A paused session's messages give the owner's override ready to paste into the session: `! bin/hooks-daemon usage-pause clear` (Plan 00479).

### Fixed

- A fresh install records itself for the pre-deploy gate, so a same-version re-run is not stopped for the owner (Plan 00474).
- `init.sh` fail-open answers validate against every event's contract under Claude Code 2.1.289 (Plan 00483).
- An unsupported system Python no longer stops Claude Code opening (Plan 00483).
- A handler option that names a method is refused, and a broken config no longer switches redaction off (Plan 00483).
- A repeated `git commit -F` is judged on the message file's current content (Plan 00483).
- A grep regex inside `bash -c` and a `PYTHONPATH=... python -c` probe are no longer denied (Plan 00474).
- `secret_file_guard` and `quarantine_artefact_read_guard` allow a name-agnostic glob read while the index is still building, and the index builds in the live daemon (Plan 00474).
- Four ordinary conditions no longer let a scan pass without reading, and `remote-docs` refuses when the scanner cannot be built (Plan 00483).
- Configured `protected_paths` reach payload capture and lint output before initialisation completes; an over-length socket path reads as not live (Plan 00483).
- Several guard false positives are removed: `git config --get-regexp`, `git -C <dir> commit` with a message, a folder merely ending in `hooks-daemon` for `daemon_docs_guard`, and a quoted `[awaiting-human]` token (Plan 00474).
- `check-effective-handlers` exits 3 on a malformed config, and the ccy wrapper migration leaves a custom-directory line alone (Plan 00474).
- An invalid `stand_in_delay_hours` or `bash_safe_mode` option is reported without dropping the handler (Plan 00474).
- The `daemon_sync_after_merge` advisory judges the directory in effect at the merge (Plan 00474).
- `host_command_guard` reads `-itv` and `docker compose run` mounts, and `git push --mirror` / `--prune` fall under the human-only remote-delete rule (Plan 00474).
- Plan fact-check delivery claims the pending record atomically and only the main thread receives it; an unreadable record is set aside (Plan 00474).
- The open-issue listing fails closed when it comes back full (Plan 00474).
- Report filenames bound the embedded agent name (Plan 00474).
- Scaling sweeps take the minimum of CPU-time samples and the chain-deadline tests use a manual clock, reducing false failures under host load (Plan 00474).
- A worktree creation failure names git's stderr (Plan 00483).
- Acceptance probes and the dangerous-invocation corpus check no longer fail while the account is over the host's usage ceiling (Plan 00479).

### Removed

- The guard-incomplete rule IDs `R-SECRET-COMMAND-UNREADABLE`, `R-SECRET-EVALUATION-ERROR`, `R-SECRET-SCAN-INCOMPLETE`, `R-QUARANTINE-ARTEFACT-READ-EVALUATION-ERROR`, `R-QUARANTINE-SCAN-INCOMPLETE` and `R-PROJECT-CONTAINMENT-EVALUATION-ERROR`: those guards no longer deny when they cannot judge a call (Plan 00483).
- The hard-coded author table in the issue-sdlc runbook, replaced by `approved_issue_authors` (Plan 00490).

## [3.68.0] - 2026-10-03

_A daemon-robustness, guard-correctness and usage-control release. The headline themes: the daemon start/stop/recovery path is proven by owner, socket and answer rather than trusted (Plan 00466); upgrades stop before deploying until you have read what they list (Plan 00376); a session can pause itself at a host usage ceiling and resume at the window reset, with a subscription-usage status line (Plan 00479); `bash_safe_mode` is now ON by default and denies unguarded sequenced commands (Plan 00270); an opt-in handler with no config block no longer runs (Plan 00483); and a long run of secret-guard, glob and heredoc correctness fixes. `breaking: false` - no config key is renamed or removed and no handler is removed, so no upgrade guide is needed; review the two changed defaults in the release notes._

### Added

- `conflict_marker_commit_gate` denies a commit whose added lines carry a merge-conflict marker, and the markdown formatter leaves a conflicted file untouched (Plan 00466).
- Every upgrade runs a pre-deploy gate that stops until you have read what it lists, and a breaking upgrade waits for the owner; it follows a leading `cd` when judging a relative script, and its approval guard does not deny a variable interpreter running pytest or a QA script (Plan 00376, Plan 00474).
- `subagent_worktree_write_guard` denies a subagent's Write/Edit/NotebookEdit into another checkout of the repository, binding each subagent to the worktree of its first write (Plan 00474).
- A turn that ends on an API error (rate limit, credentials) is recorded, shown as a status-line chip, and cleared by the next prompt (Plan 00470).
- A session pauses at its host usage ceiling and resumes at the window reset (Plan 00479).
- The status line shows subscription usage for the 5-hour and weekly windows (Plan 00479).
- A top-level `hosts:` block holds per-host settings, starting with a usage ceiling (Plan 00479).
- The ccy supervisor compacts once, then stays quiet, while a usage pause holds (Plan 00479).
- A declared cron can keep running while the session awaits the owner, via `runs_while_awaiting_human` (Plan 00470).
- A declared cron can be limited to named hosts, via `hosts` (Plan 00470; Addresses #60, #62).
- A declared cron is refreshed before its 7-day expiry (Plan 00470).
- `provision` builds a fresh checkout's daemon at the version the project names (Plan 00477).
- A fresh clone without a daemon now says so loudly and names `provision` (Plan 00477).
- A pulled daemon version change is reported as drift, and a downgrade is named as one (Plan 00477).
- An upgrade finds uv in Homebrew and pipx locations, and takes `--uv` (Plan 00474).
- Merging a work branch with no recorded green targeted QA run draws an advisory (Plan 00475).
- Session start names open work branches beyond the limit, or far behind main (Plan 00475).
- The release slate gate requires a full three-Python matrix CI run on HEAD (Plan 00475).
- The daemon answers an `identity` request naming its project and pid, which the hooks use as proof (Plan 00466).
- The README names and links Defence Before Fix, and `explain-rule` / `explain-handler` print its line (Plan 00484; Addresses #65, #67).

### Changed

- **Bash strict mode is now on by default**: `bash_safe_mode` ships `enabled: true` with `mode: block`, so a Bash command of two or more `;`- or newline-sequenced statements with no `set -euo pipefail` prelude is denied. Opt out with `enabled: false`, or keep it advisory with `options.mode: warn` (Plan 00270).
- **An opt-in handler with no config block no longer runs**; a present block, even a bare key, still enables it unless it says `enabled: false` (Plan 00483).
- The write-location guards now judge every command bash runs, and fail closed on text they cannot read (Plan 00466).
- The daemon-down recovery exemption now checks the launcher it runs, and that `HOOKS_DAEMON_ROOT_DIR` belongs to the project (Plan 00466).
- Transport deny reasons now say whether the daemon was reached (Plan 00466).
- `PreToolUse` now denies input the hook cannot parse, and no longer depends on `python3` to deny (Plan 00466).
- `daemon.transport.timeout_seconds` is capped at 45, and the relay clamps an old forwarder's timeout (Plan 00466).
- The hook denies in time, and proves which process is the daemon (Plan 00466).
- `start` and `restart` wait on a starting daemon, one start runs at a time, and `stop` pins the process it proves (Plan 00466).
- `stop` leaves a successor's PID file and socket alone, and corrupt PID files and the start lock are handled safely (Plan 00466).
- A missing declared cron denies one stop per chain, and the deny names the pause (Plan 00470; Addresses #60).
- A forced branch delete is allowed when a remote already holds the tip (Plan 00474).
- A targeted QA run that selects test files and executes none fails and says why (Plan 00474).
- An unattended project still lets a question through when a human has just typed (Plan 00474).
- The prompt-cache status segment is now compact colour-coded chips (Plan 00452).
- SessionStart sweeps run about twice as fast, skip virtualenvs and package trees, and a cut-off chain names what it dropped (Plan 00474).
- The deployed core docs name the project's QA gate for the change, not its full suite (Plan 00475).
- Truth-changes reconcile agents now leave daemon-owned docs alone, and the core plan doc lists the correction category (Plan 00474; Addresses #63).
- Documentation: the changed defaults and new options are recorded in the 3.68.0 config-changes and truth-changes manifests.

### Fixed

- The plan-number lock now covers every linked worktree (Plan 00474; Addresses #59).
- `secret_file_guard` no longer fails closed on an ordinary `python3 - <<'EOF'` program (Plan 00466).
- The secret guard no longer reads a quoted pattern, or a grep/rg/git-grep regex operand, as a glob (Plan 00474, Plan 00483; Addresses #66, #70).
- The secret and quarantine guards no longer glob from the daemon's own directory (Plan 00474; Addresses #64, #66).
- An absolute glob under an existing directory is judged, not refused (Plan 00474; Addresses #68).
- A grep pattern inside a command substitution is no longer read as a glob (Plan 00474).
- The secret guard reads the path after a `rev:` or `host:` prefix, and no longer judges a commit message or a text-filtered heredoc body (Plan 00474).
- The secret file guard scans a large program in about half the time, and its exemptions no longer skip options they do not know (Plan 00474).
- A recursive grep or rg is judged by the directories it can reach (Plan 00474).
- The sensitive-content guard and the redaction sinks now read the same word list (Plan 00474).
- An Edit of a workflow or source file is no longer denied as an unreadable shell command (Plan 00474).
- The pipe blocker no longer reads an escaped bar or an uppercase `HEAD` as a pipe (Plan 00474).
- The plan QA commit gate judges what `git commit -a` records, not just the index (Plan 00474).
- A wedged daemon no longer denies its own restart on the relay (Plan 00466).
- A daemon owned by another user is no longer read as stopped (Plan 00466).
- A hook writes one answer, not two, when its transport fails after answering (Plan 00466).
- A slow SessionStart no longer drops the cheap handlers (Plan 00474).
- A finished subagent is no longer told to create the coordinator's crons (Plan 00470; Addresses #62).

## [3.67.0] - 2026-09-30

_A hardening-and-tooling release. The headline themes: PreToolUse now fails closed (a client timeout, an unreachable daemon, a transport failure or a slow handler denies instead of allowing); `daemon.strict_mode` finally reaches the daemon; the secret-path and containment guards stay fail-closed and share one evaluation between `matches()` and `handle()`; full QA becomes the coordinator's gate, with the new opt-in `subagent_full_qa_blocker`, `llm_qa.py changed` and `llm_qa.py main-moved`; Claude Code plugins are documented and recognised; hand-written plan journal entries are denied; and a long run of smaller correctness fixes across the installer, `gitignore` handling, crons and QA gates. `breaking: false` - no config keys renamed or removed, so no upgrade guide is needed; review the five post-upgrade tasks._

### Added

- The daemon now auto-saves every sub-agent's reply, and the report-size blocker points at it (Plan 00460).
- Using Claude Code plugins alongside the daemon is now documented (Plan 00468).
- A journal correction is now its own category (Plan 00422).
- A declared cron can now be paused for one session (Plan 00422).
- `tool-report` shows what each enabled plugin costs in every session (Plan 00468).
- A write into an installed plugin is now advised, and a session's own config dir counts as in bounds (Plan 00468).
- Claude Code plugins that ship hooks are named at session start and in `health` (Plan 00468).
- A protected path your config names but lacks is now reported (Plan 00414).
- Hand-sent hook probes are now marked, and `hooks-daemon probe` sends them (Plan 00466).
- `health` now reports a handler whose options were not applied (Plan 00466).
- Plan QA can now list its checks (Plan 00466).
- Archiving a plan now checks the links the move breaks (Plan 00408).
- `HooksDaemon` now exposes a deterministic `started_event` (Plan 00466).
- Full QA is the coordinator's gate, and sub-agents run targeted QA (Plan 00463).

### Changed

- A missing venv now builds itself, and `repair` works without one (Plan 00456).
- Skip lists now match whole path segments, relative to your project (Plan 00458).
- Hand-written plan journal entries are now denied (Plan 00461).
- Acceptance probe fixtures move out of the scratch directory (Plan 00422).
- A stale `.claude/HOOKS-DAEMON.md` now fails QA (Plan 00402).
- Subagent reports now default to the plan folder git tracks (Plan 00422).
- The failsafe recovery cron now covers a session from its start (Plan 00394).
- A fresh install no longer sets plansDirectory, and never ships a plugin key (Plan 00468).
- `lsp_enforcement` enforces only where an enabled plugin serves the searched language (Plan 00468).
- A QA gate whose tool errored or scanned nothing now fails (Plan 00466).
- A guard that goes inert or narrow now says so at WARNING (Plan 00466).
- `dispatch_declaration` recognises more report-destination phrasings (Plan 00466).
- The plan index's statistics self-check is now checked at commit time (Plan 00466).
- Two `hooks-daemon` skill changes the last release notes left out (Plan 00408).
- `enforce_llm_qa` narrows its data-consumer exemption to a bare, trusted head (Plan 00466).
- A client timeout now denies every PreToolUse call instead of allowing it (Plan 00466).
- A wedged daemon now recovers, on its own and on `stop` (Plan 00466).
- PreToolUse now denies when the daemon cannot be reached at all (Plan 00466).
- The relay and per-event sockets now deny PreToolUse on a transport failure too (Plan 00466).
- The budget-exhaustion advisory is now channel-scoped, and a dead sub-agent surfaces too (Plan 00466).
- The code file reader parses once per file, and reads scripts by language (Plan 00463).
- A whole-suite pytest run now needs the host-wide full-QA lock (Plan 00463).

### Fixed

- The "Not installed" message no longer points at rm -rf when a clone shares a mount (Plan 00454).
- The cache segment shows the session total, and no longer double-counts sub-agents (Plan 00452).
- Self-install checkouts now expose the conventional CLI path (Plan 00455).
- The nested-install cleanup now actually fires for clients (Plan 00422).
- Self-install checkouts now get a stable lsp-venv symlink (Plan 00422).
- The operator-signal channel now runs without a venv (Plan 00457).
- Encrypted Ansible Vault files are no longer treated as secrets (Plan 00459).
- PHP LSP advice no longer tells you to exclude `vendor/` (Plan 00462).
- A venv that cannot run no longer reports itself "resolved" (Plan 00466).
- An allowed call no longer opens with the BLOCKED headline (Plan 00466).
- A long QA run starts an idled-out daemon instead of failing (Plan 00422).
- A Tab-completed `/compact` is recognised from the daemon's record (Plan 00399).
- `sensitive_content` no longer flags example values in faithful vendored docs (Plan 00468).
- Guards now see a command behind `do`, `then` and other shell reserved words (Plan 00422).
- Rewriting a file you created or edited is no longer denied as a clobber (Plan 00422).
- Concurrent requests no longer crash ten handlers' bookkeeping (Plan 00449).
- `docs_qa` and `doc_truth` now respect `.gitignore` (Plan 00466).
- `format-markdown` and `find-comment-blocks` now respect `.gitignore` (Plan 00468).
- A fresh config now ships the documented handler priorities (Plan 00422).
- `[awaiting-human]` now survives your other crons, and stands declared crons down too (Plan 00388).
- Claude Code plugin agents are now recognised by the read-only dispatch logic (Plan 00468).
- Agent files that strict YAML rejects are now read, and `isolation: worktree` in an agent file is honoured (Plan 00468).
- `skill-scan` no longer proposes a skill that a plugin or your personal skills already cover (Plan 00468).
- CLAUDE_CONFIG_DIR is honoured for your settings and transcripts (Plan 00468).
- Transcript reports find a project whose path has a dot or an underscore (Plan 00466).
- QA checks no longer pass by scanning nothing from a worktree (Plan 00466).
- Markdown in Claude Code's config dir and in a plugin's source tree is no longer blocked (Plan 00468).
- `check-source-fresh` now catches a config edited without a restart (Plan 00415).
- More hostile-PATH scripts no longer depend on `date` or `pgrep` (Plan 00466).
- A configured secret word list path now reaches log and payload redaction (Plan 00466).
- `remote-docs` now scans captures with your configured sensitive-content options (Plan 00466).
- Three session-start handlers now honour their configured options (Plan 00466).
- Quoting a word no longer hides a destructive git command (Plan 00408).
- `pushd` and six more `cd` spellings into the daemon directory are now blocked (Plan 00408).
- The merge-approval and issue-filing gates close three gaps (Plan 00408).
- An empty path candidate no longer crashes the secret-path guards (Plan 00466).
- `goal_injection` and `recovery_cron_advisor` no longer fire on any edit of an already-In-Progress/Complete plan (Plan 00466).
- Tests no longer skip when run as root (Plan 00466).
- `secret_file_guard` no longer flags a Python unpacking splat as a vault-password reference (Plan 00466).
- `secret_file_guard` no longer fails open on an empty path-mention token (Plan 00466).
- `enforce_llm_qa` no longer blocks a prose mention of the denied runner (Plan 00466).
- `secret_file_guard` fails closed on a slow scan instead of timing out open (Plan 00466).
- `enforce_llm_qa` re-parses a string-executor argument, a glued redirection and a glob/brace spelling of the denied runner (Plan 00466).
- `secret_file_guard` denies an interior-wildcard, brace or bracket-class spelling of a protected name (Plan 00466).
- `secret_file_guard` and `project_containment` stay fail-closed past a real match (Plan 00466).
- `secret_file_guard` and `project_containment` share one evaluation between `matches()` and `handle()` (Plan 00466).
- `secret_file_guard` error denials no longer echo the exception message (Plan 00466).
- A slow `secret_file_guard` or `enforce_llm_qa` scan is no longer a fail-open (Plan 00466).
- `settings_repair` no longer clobbers a concurrent settings.json writer (Plan 00468).
- `daemon.strict_mode` now actually reaches the daemon (Plan 00466).
- A slow handler can no longer bypass the rest of the chain on a client timeout (Plan 00466).
- The chain deadline now bounds a handler's own execution, not just the gap before it (Plan 00466).
- A no-target command is no longer denied when the project root is unresolved (Plan 00466).
- A signal now goes only to a process proven to be its target (Plan 00466).
- The skill-rescue backup directory is now gitignored (Plan 00466).
- A deep file path no longer stalls PreToolUse (Plan 00466).
- The daemon's venv is now built on the Python its name declares (Plan 00466).
- `find -exec` and a merge-base listing are now followed (Plan 00463).
- Eval of shell setup output runs no QA, and is now allowed (Plan 00463).
- An `echo` naming a guarded command is no longer denied (Plan 00408).

### Removed

- The ccy supervisor no longer injects any `/effort` command; pin your own level in `modelSettings` (Plan 00466).
- `budget_exhaustion_detector`'s built-in generic budget/quota keyword family is removed entirely, not renamed: only the WebSearch budget-refusal and Agent-terminated-early texts are matched. Replace it with your own `extra_patterns` entry if you relied on it (Plan 00466).
- `lsp_enforcement` no longer reads `ENABLE_LSP_TOOL`; it can stay set but has no effect on the handler (Plan 00468).

_Detail for each entry above is in `RELEASES/v3.67.0.md` and, per plan, in `CLAUDE/UPGRADES/v3/v3.66.0-to-v3.67.0/release-notes/`._

## [3.66.0] - 2026-09-21

_A niggles-ledger release. Plan 00423 gives handlers a `scope: ALL | MAIN | SUB` config key so a Stop-time nudge can be told it only applies to the
coordinator, closing a reported case of a finished subagent being told to
continue plans that were never its assignment, and adds
`subagent_cron_delete_blocker` so a subagent can no longer delete the
session's own recovery cron. Plan 00427 makes `mkplan.bash --journal` stamp
journal timestamps in UTC and teaches the future-dated check to read a
day-file's own clock. Plan 00446 ships `subagent_report_path_verifier`,
blocking a subagent stop that claims to have written a file that is not on
disk. The rest is a run of smaller correctness and layering fixes across
`remote-docs`, `format-markdown`, `block-report`, the worktree pre-flight,
scoped QA output, the harvester's kill suggestion, persistent-cron prompt
matching, the two link-resolution checks, and a shared locked counter behind
two advisory handlers. `breaking: false` — no config keys renamed or
removed this cycle._

### Added

- **`scope: ALL | MAIN | SUB` on any handler config entry (Plan 00423).** Gates a
  handler on whether the triggering event carries a subagent id, decided from
  the payload rather than guesswork. `ALL` remains the default for handlers
  generally, and a restricting scope is refused at config load on an event
  that cannot carry `agent_id`. **Three shipped Stop handlers now declare
  `scope: MAIN` themselves and therefore stop firing inside subagents on
  upgrade:** `auto_continue_stop`, `cron_stop_enforcer` and
  `teammate_reap_advisor`. That is the intended fix — each advises on state
  only the coordinator owns — but it is a default-behaviour change, not an
  opt-in. Set `scope: ALL` on any of the three to restore the old behaviour.
- **`subagent_cron_delete_blocker` handler, enabled by default (Plan 00423).**
  Denies `CronDelete` from inside a subagent — the incident behind it was a
  finished subagent deleting the session's single recovery cron on its own
  initiative, leaving the coordinator's still-live session with no recovery
  path.
- **`subagent_report_path_verifier` handler, enabled by default at priority 8
  (Plan 00446).** Blocks a `SubagentStop` whose final message claims to have
  written a file that is not on disk, naming the missing path. Built to
  under-fire: only past-tense/passive write verbs governing a `.md` path
  inside the project root are treated as a claim.
- **`remote-docs index` command (Plan 00425).** Re-renders `.claude/REMOTE-DOCS.md`
  from the vendored tree without touching the network, for clearing the new
  stale-index finding `remote-docs check` now reports.
- **`mkplan.bash --journal <plan-number> <category> <body-file> [--ref R] [--title T]` (Plan 00427).** Appends a plan journal entry with a timestamp
  the script reads and normalises to UTC itself, so the caller never types or
  estimates one.
- **`scripts/setup_worktree.sh` refuses to nest a worktree inside a worktree
  (Plan 00433).** Detects the enclosing checkout before creating anything and
  prints the command to run there instead.

### Changed

- **`format-markdown` no longer crosses repository or exclusion boundaries
  (Plan 00429).** The directory walk now skips any nested git repository and
  honours `daemon.exclude_paths`; a file named directly is still formatted
  regardless, since naming it is explicit consent. Exclusions resolve against
  the enclosing project root rather than the directory passed on the command
  line.
- **Ten `llm_qa` checkers write their JSON verdict beside what they scanned,
  not to a fixed repository path, when run with `--path`/`--root`/`--repo` or
  a file override (Plan 00432).** An unscoped run is unchanged.
- **`cron_stop_enforcer`, `cron_subagent_stop_enforcer` and
  `remote_docs_routing` read config through a shared cache keyed on file
  mtime and size (Plan 00440).** Cuts the per-event cost of an unchanged
  config from roughly 150ms to about 0.05ms; editing the config still takes
  effect on the next event.
- **Priority band documentation corrected to match the shipped `PriorityRange`
  constants (Plan 00435).** The `0-9` band is not empty (three Stop-family
  handlers sit there deliberately, precisely because they are NOT terminal
  and must run below the terminal handler that would otherwise end the
  chain) and the Advisory band is `56-73`, not
  `56-69`. A test now checks every shipped handler priority against the
  documented bands.
- **`hooks-daemon-plan-dedupe-scout` redeployed at v1.2.0 (Plan 00434).** A
  count stated by the CALLER now cross-checks the scout's report. The agent's
  own enumeration was previously the only check on itself, which is no check
  at all when that enumeration is what went wrong; `mkplan.bash` prints the
  filesystem count beside the dispatch reminder so the caller has a number to
  state.
- **The fenced-code-block splitter moved from `plan_qa.model` to
  `claude_code_hooks_daemon.utils.markdown_fences` (Plan 00439).** No
  re-export was left in `plan_qa.model` — repoint any import of
  `lines_outside_fences`. A new test checks the QA-package dependency
  direction against a declared allowlist.
- **Read-only git plumbing split into `claude_code_hooks_daemon.utils.git_facts.GitFactsBase`
  (Plan 00444).** `plan_qa.gitfacts.GitFacts` now subclasses it and adds only
  `plan_counter()`. `GitFacts` and `StagedChange` are still importable FROM
  `plan_qa.gitfacts` unchanged (`StagedChange` is re-exported there), so
  existing imports keep working; a test monkeypatching `run_git` must patch
  `utils.git_facts` now.
- **Docs QA's `pointer-resolves` and plan QA's `plan-link-resolves` share one
  rule in `utils/link_resolution.py` (Plan 00441).** A live plan is no longer
  reported as archived, a link repeated in one document produces one finding
  instead of one per occurrence, and a repo-root-relative link resolves in
  plan documents the same way it already did in docs.

### Fixed

- **`remote-docs add <url>` refuses to overwrite an existing capture (Plan
  00424).** Names the existing file's `fetched_at` and `source_sha256` and
  points at `refresh` or `add --force` instead of silently clobbering it.
- **`remote-docs check` detects a generated index that has gone stale (Plan
  00425).** Deleting a vendored capture with `rm` never regenerated
  `.claude/REMOTE-DOCS.md`; `check` now compares the index against the tree
  and reports a disagreement as a finding with exit `1`.
- **Every shipped `plugins:` config example now validates (Plan 00426).** The
  config template and two documented examples were missing the required
  `event_type` field or used a schema that predates the current one.
- **`journal-entry-future-dated` now judges a day-file by the clock that wrote
  it (Plan 00427).** Comparing a UTC-stamped entry against a naive local clock
  produced false advisories on hosts west of UTC; the check now reads the
  day-file's own zone sentinel.
- **`block-report` initialises `ProjectContext` before scanning transcripts
  (Plan 00430).** Five handlers whose constructors read `ProjectContext` could
  not previously be discovered, so their denies were counted as unattributed.
- **The worktree socket-path AF_UNIX pre-flight now works without a venv (Plan
  00431).** It measures under the system `python3` by loading `daemon/paths.py`
  directly, so the guard now actually runs in the nested-worktree case that
  motivated it.
- **`harvest-background`'s suggested `kill` command can no longer name an
  excluded process group (Plan 00438).** The excluded-group set is now
  honoured when building the kill command, not only when deciding what counts
  as a breach.
- **Persistent-cron prompt matching no longer accepts an empty prefix as a
  match (Plan 00436).** A delivered prompt that truncates to nothing was
  matching every declared job on the same schedule, reporting a cron as live
  when it had never been created.
- **`teammate_reap_advisor` and `background_process_tracker` share one locked
  `SessionAdviceCounter` (Plan 00437).** Two unlocked copies of the same
  rate-limit counter could raise `KeyError`/`RuntimeError` under concurrent
  hook dispatch; behaviour and rate-limit intervals are unchanged.

## [3.65.0] - 2026-09-16

_A guard-review release. Plan 00412 turns security review into a routine
with its own append-only ledger (`CLAUDE/Routine/`, `run-routine`,
`routine-qa`) and runs it against every existing guard, closing eleven
bypasses and asymmetric-sibling defects and adding two handlers that watch
the guard config itself — `guard_config_drift` and
`guard_config_commit_gate`. Plans 00416 and 00417 give session start and
session end teeth: a computed action tier, a declared cron that is
verified rather than announced, a must-do list delivered as a turn, and an
operator channel for reboot and shutdown warnings. Plans 00409 and 00413
close the correctness tail: the v3.64.0 heredoc regression, a fresh clone
that can actually start, an unattended-question gate, and `find-plan`.
Sixteen things v3.64.0 allowed now deny — five new `destructive_git`
rules, a widened `sensitive_content` publication surface, `~` write
targets, `install`/`dd` worktree relocation, and more — with no single
flagship rename this cycle; each BREAKING entry below names the exact
command shape affected. Attribution below cites a plan as the TRACKING
plan for a work area, not as the origin of every fix in it._

### Added

- **`host_hostname`, a new opt-in status-line segment (Plan 00411).** Shows
  which MACHINE a session is on beside `environment_indicator`'s which
  KIND, resolved from `CCY_HOST_HOSTNAME`, then
  `HOOKS_DAEMON_HOST_HOSTNAME`, then `gethostname()` (host/LXC only), then
  an `/etc/hosts` self-alias rendered as `@~name` to mark it INFERRED;
  silent inside a container with no export.

- **BREAKING: `cron_stop_enforcer` and `cron_subagent_stop_enforcer`, two
  new handlers that give `persistent_crons` teeth (Plan 00416).** Enabled
  by default, they compare declared jobs against the `session_crons` the
  Stop/SubagentStop payload carries and block the stop naming the exact
  `CronCreate` — id, schedule and full prompt — for anything missing; an
  absent `session_crons` field means "no information" and never blocks. A
  project that already declares `persistent_crons.jobs` will now see a
  stop denied for a job Claude Code has not (yet) recreated.

- **SessionStart messages now carry a computed action tier (Plan 00416).**
  Every SessionStart message is rendered with `ACTION_REQUIRED`,
  `ACTION_SUGGESTED` or `INFO`; `ACTION_REQUIRED` is earned only by
  shipping a verifier that is currently failing, and a `declared_tier`
  arriving from anywhere is clamped to `INFO` and logged at ERROR.

- **`hooks-daemon session-actions` (Plan 00416).** Prints the current tier
  for every SessionStart handler, with `--format json` for machine
  reading, needing no running daemon.

- **`project_handler_load_checker` and `hook_registration_checker` gained
  real verifiers (Plan 00416).** Each computes `ACTION_REQUIRED` only when
  the session is objectively mis-configured; `hook_registration_checker`
  deliberately skips its own migrate/repair path so asking how urgent
  something is never rewrites `settings.json`.

- **`session_actions_directive`, a new opt-in SessionStart handler (Plan
  00416).** When a session starts with one or more `ACTION_REQUIRED`
  items it writes a `<session>.session-actions` signal and the ccy
  supervisor types one short directive naming the count; the signal
  carries a positive integer and nothing else.

- **`hooks-daemon signal`, an operator channel for reboot and shutdown
  warnings (Plan 00417).** `signal reboot-warning --minutes 10 --all-sessions`, `shutdown-warning` and `reboot-cancelled` — a closed
  kind set with a bare positive-integer payload and no free text, because
  it is the one channel writable from outside the container.

- **`hooks-daemon find-plan <number|name|words>` (Plan 00413).** Searches
  the whole plan tree including `Completed/`, printing each match's
  number, status and path, and is now named in `plan_number_helper`'s deny
  message — the affordance the folder-scan guard was missing.

- **`CLAUDE/Routine/`, a tree for recurring work that never completes
  (Plan 00412).** `mkroutine.bash` scaffolds a routine from a
  git-anchored counter, `hooks-daemon run-routine` starts/finishes/lists
  runs against an append-only two-row-per-run ledger, `hooks-daemon routine-qa` runs five drift checks (`routine-never-run`,
  `routine-overdue`, `routine-run-gap`, `routine-ledger-unreadable`,
  `routine-not-configured`), and run coverage is recorded as composable
  intervals rather than a mutable "last reviewed" pointer.

- **`routine_qa_sweep`, a new opt-in SessionStart advisory (Plan 00412).**
  The dead-man's switch: a run that never happened writes no record, so
  its absence has to be asserted from outside the records. Silent on a
  clean tree, never raises, off by default.

- **`guard_config_drift`, a new SessionStart advisory (Plan 00412).**
  Compares the working-tree `hooks-daemon.yaml` against `git show HEAD:`
  and names any uncommitted change that weakens a guard — a guard
  disabled, a handler block removed while the handler still exists, an
  exclusion widened. Priority 49, ahead of the whole advisory ladder,
  because every other advisory's value is conditional on the guards being
  live. Silent when the two agree.

- **`guard_config_commit_gate`, a new PreToolUse handler (Plan 00412).**
  Reports a commit whose `hooks-daemon.yaml` weakens a guard, at the
  moment it enters history. It **reports and never denies** — two denial
  designs were measured against this repository's own history and both
  misfired on the majority of commits.

- **`ask_user_question_blocker` gains `options.mode: unattended` (Plan
  00413).** Claude Code's own "nobody is watching" mechanisms are
  launcher flags and cannot reach a cron firing into a live interactive
  session; with the mode set (opt-in), every question is refused and the
  agent is told to choose the option it would have recommended and
  continue. `get_rules()` is mode-aware, so the generated `CLAUDE.md`
  table no longer advertises a prefix that cannot work.

- **BREAKING: `destructive_git` gains five rules (Plan 00412).**
  `R-GIT-CHECKOUT-FORCE`, `R-GIT-SWITCH-FORCE`, `R-GIT-REFLOG-EXPIRE`,
  `R-GIT-GC-PRUNE-NOW` and `R-GIT-FILTER-HISTORY` — the handler already
  denied `git checkout -- <file>` while `git checkout -f` reached the
  same outcome untouched. Each is paired with a control a sloppier
  pattern would fail (`git gc`, `--expire=90.days.ago`, `git checkout feature-fix`).

- **BREAKING: `release-blocked-plan`, a new plan-QA check (Plan 00409).**
  A plan is done when its deliverable is merged, never when a release
  ships, so an unticked criterion waiting for a release to HAPPEN is now
  a finding at edit, commit and sweep. Staging a release-bound
  consequence into `UNRELEASED/` is exempt first and unconditionally.

- **`remote-docs check` now reports licence drift against
  `known_sources` (Plan 00413).** Recording a domain licence only
  affects future captures, so everything already vendored kept its old
  stamp while the advisory looked like it had worked; the drift is now
  reported beside staleness, with re-capture named as the fix.
  Re-stamping is reported rather than auto-applied, because a licence is
  a legal assertion about someone else's work.

- **`teammate_reap_advisor`, a new Stop advisory (Plan 00419 N5).**
  Reports the `background_tasks` count the Stop payload carries and names
  `TaskStop` as the way to clear them. Claude Code defers its own `/goal`
  stop-condition evaluation while any background work is registered, and
  an in-process teammate that has finished and gone IDLE is still
  registered — so a session that looks quiet can be holding `/goal` open.
  Advisory only: it never denies a stop.

- **`scripts/bootstrap-self-install.sh`, the supported fresh-clone route
  for the daemon's own repository (Plan 00413).** Resolves the
  fingerprint-keyed venv with `resolve_venv.sh --fallback-target`, `uv sync`s into it, writes `.claude/hooks-daemon.env` **after** the sync so
  a failed sync cannot leave a checkout that claims to be configured,
  then restarts.

### Changed

- **BREAKING: The sensitive-content publication surface widens to a
  declared inventory (Plan 00412).** `gh release create/edit --notes`,
  `gh gist create --desc`, `gh pr review --body` and `gh repo edit --description` are now scanned. The surfaces are a declared table with
  a test asserting every row is covered, and the pattern now requires a
  body-carrying flag so read-only verbs stay out by construction.

- **BREAKING: A git or gh message FILE is now scanned like an inline
  message (Plan 00412).** `-F` and `--file=` are read wherever git or gh
  puts the text, via one shared reader; `github_auto_close_keywords`
  gains a read-failure guard it never had.

- **BREAKING: A path-qualified `gh` is still `gh` (Plan 00412).**
  `/usr/bin/gh` and `./gh` are now recognised by the publication guard;
  the left boundary is kept rather than relaxed, so `foo-gh` is still not
  `gh`.

- **BREAKING: `worktree_file_copy` covers every relocation verb (Plan
  00412).** `install` and `dd` join `cp`/`mv`/`rsync`; a package-manager
  invocation inside a worktree stays allowed, pinned by test.

- **`gitignore_safety_checker` derives its required entries from the
  protected globs (Plan 00412).** Two lists answered one question and
  disagreed — a suffix-only gitignore line missed a `.bak` beside it, and
  the vault-password and SSH-key shapes were absent outright. Advisory
  only: more entries are listed until a project's `.gitignore` covers
  them, no new refusal.

- **The staged-content scan drops protected paths before reading them
  (Plan 00412).** `git add -A` names no path, so `secret_file_guard` was
  never on that route and `sensitive_content` quoted matched bytes in its
  own deny reason — the guard was the thing disclosing them.
  `check_sensitive_content` drops them from its scan set too.

- **`remote-docs refresh` is guarded by the same sensitive-content scan
  as `remote-docs add`, with a new `REFUSED` outcome (Plan 00412).** The
  reasoning applies more strongly on refresh, where the new bytes have
  had no review by anyone; the guard runs before the unchanged-hash
  short-circuit so the short-circuit cannot become a way past it.

- **BREAKING: An `Edit` in the remote-docs tree is refused plainly,
  without inspecting content (Plan 00413).** The handler had validated an
  Edit `new_string` fragment as a whole file, so every one-line change
  was denied for "no frontmatter" — and a fragment that DID parse as
  valid provenance passed, so following the stated reason corrupted the
  file and was waved through. The reason now names the real objection
  (hand editing falsifies `source_sha256` and `fidelity`) and the
  re-capture route.

- **`hooks-daemon explain-handler` resolves PROJECT handlers too (Plan
  00413).** The generated `CLAUDE.md` lists a project's own handlers and
  tells the reader to look them up with exactly that command, and the
  FIRST entry answered "unknown handler". `explain-rule --list` is
  unchanged and was always correct — project handlers declare no rules.

- **The vendored Claude Code hooks contract is refreshed against
  v2.1.272 (Plan 00413).** Event set unchanged at 33; seven events had
  drifted. `WorktreeRemove` really can block (any non-zero exit, so a new
  `nonzero-exit` token), `PostModelSwitch`'s `additionalContext` must be
  NESTED under `hookSpecificOutput`, `PermissionDenied` ignores `retry: true` with no verdict, `PreToolUse` gains `scratchpad_dir`,
  `PostToolUse` `tool_response` is `{filePath, type}`, and
  `Elicitation`/`ElicitationResult` do not receive `permission_mode`.

- **`install.py --force` now backs up the config it overwrites (Plan
  00412).** `create_settings_json` backed up including under `--force`
  and its comment said why; `create_daemon_config` still guarded its
  backup with "and not force" — and what it destroyed was the client's
  handlers, `exclude_paths`, `extra_whitelist` and plugins while the
  console printed "Created". `_free_backup_path` now handles the
  same-second collision, and the `force` parameter is removed rather than
  ignored.

- **The installer preserves a deployed skill it did not write (Plan
  00412).** `_deploy_one_skill` called `rmtree` with no provenance test,
  so a user's customisation of a deployed skill was lost silently on the
  next upgrade. Provenance is established by comparing trees, and the
  backup lives OUTSIDE `.claude/skills/` so it cannot register as a
  second stale slash command. An unchanged skill leaves no backup.

- **`harvest-background` describes the JOB on a TTL breach, not the
  waiter (Plan 00412).** The tracked process is the wrapper, which
  blocks in `wait`, so it reported a busy QA suite as `0% CPU` and
  offered a `kill` naming only the idle wrapper's process group. The unit
  of work is now the process TREE: the report shows the tree's CPU and
  the kill command names every group the tree spans. A CPU breach is
  untouched.

- **Two unbounded spawns are now bounded (Plan 00412).** `ps` in the
  background harvester gets 10s and `gh run list` gets 30s;
  `TimeoutExpired` propagates rather than being caught.

- **The fresh-clone first run gives a valid response and advice that can
  work (Plan 00413).** `emit_hook_error()` embedded a literal `Unknown`
  in `hookEventName`, which Claude Code validates against a closed enum —
  so the remedy prose was discarded with the envelope; it now travels in
  `systemMessage`. The message no longer says "restart the daemon" (a
  restart cannot build a venv that was never built) and no longer says
  `python install.py` (bare `python` is absent on modern Fedora/Debian
  12+/Ubuntu) and no longer recommends `install.py` at all inside a clone
  of this repository.

- **`persistent_cron_assertor` now carries the tags its own manifest
  claimed (Plan 00412).** It shipped with none, so it was invisible to
  the config-optimisation review meant to surface it. The v3.64.0
  config-change manifest also documented a declared job's key as `name`
  where the schema says `id` with `extra="forbid"`, so a client pasting
  the documented example got two validation errors and a daemon that
  would not start; every `example_yaml` in all 50 manifests is now
  parsed by a QA check.

- **The `issue-sdlc` skill gates on an author whitelist (Plan 00384).**
  An issue from anyone not on the four-login list gets nothing written
  back to GitHub; the match is case-insensitive and applied client-side
  at LIST time, since a `--search author:` qualifier would fail OPEN. The
  list itself lives in this repository's own runbook, not in the
  deployed skill, so a client project sees no behaviour change from
  this.

- **BREAKING: `header-body-coherence` moves its completion finding from the
  edit gate to the commit gate (Plan 00419 N3).** Closing a plan needs two
  changes to one `PLAN.md` — tick the last Success Criterion, flip the status
  header — and `Edit` replaces one contiguous span, which those two never
  share. Both orderings were denied, leaving a whole-file `Write` as the only
  legal move, which is what `R-WRITE-CLOBBER` exists to discourage. A gate no
  legal sequence of moves can satisfy is a defect, so the all-ticked-under-
  `In Progress` state — the mandatory intermediate on the legal close path —
  is now ADVISE at edit time. The `Not Started`-with-boxes-ticked branch is
  unchanged and still blocks. **Net effect is a TIGHTENING**: the check had no
  commit registration at all, so a plan committed in the violating state
  reached history unchallenged and waited for the next session's sweep. It now
  BLOCKS at the commit gate, scoped so a commit is blamed for incoherence it
  introduces and never for incoherence it inherited. A project will see one
  denial move from `Write`/`Edit` to `git commit`.

### Fixed

- **`gh issue create --title` is scanned again (release review).**
  Widening the `sensitive_content` publication surface simultaneously
  narrowed the match with a lookahead requiring a BODY flag, and `--title`
  was not one — so a blocked term in an issue or PR title was published to
  an irretractable public page, where v3.64.0 had denied it. Title and
  description spellings are back in the flag set.

- **`pip install` inside a worktree is no longer a terminal deny (release
  review).** `worktree_file_copy` gained `install` as a relocation verb and
  tested it with a bare search over the whole command, so any command that
  named a worktree path and later a main-repo dir — an ordinary
  `pip install -r requirements.txt` — tripped a terminal deny announcing
  catastrophic data loss. The verb is now matched in command position, so
  `install -m 644` and `dd if=` stay covered while `pip`/`npm install` do
  not match.

- **The run ledger no longer drops a row it wrote itself (release
  review).** `_escaped` writes `|` as `\|`; `_split_row` split on a raw
  `|`, so a note containing one yielded too many cells and the row was
  discarded — without reaching `malformed_rows`. A completed run read as
  FAILED, `next_from_ref` lost its anchor, and `routine-ledger-unreadable`
  stayed silent: exactly the silent omission that field's docstring says
  must not happen. The split is now escape-aware.

- **`read_message_files` no longer raises out of a guard (release
  review).** The `stat()` size check sat outside the `try` that guards the
  same check-then-use race the surrounding comment reasons about, so a
  file unlinked in that window took the calling guard down with it.

- **`gitignore_safety_checker` reads the project's effective protected set
  (release review),** not the shipped defaults, so a project that
  configures its own never-commit paths is judged against what it actually
  protects.

- **`guard_config_drift` no longer prescribes a command this daemon denies
  (release review),** and `release-blocked-plan`, `quote-source-stale` and
  `PlanTree.scan` each keep a contract they had been breaking — a
  false-fire on owner-gated items, a crash on a braced path or anchor, and
  a structural gate weakened from `is_file()`/`is_dir()` to `exists()`.

- **`cron_stop_enforcer` no longer wedges every Stop (Plan 00416).**
  Diagnosed from a real captured payload: the declared prompt is 576
  characters with single newlines and the delivered one is 580, the same
  words with blank lines inserted, because the prompt is re-rendered
  through an advisory and retyped by an agent. Matching now compares the
  words with layout normalised away; schedule stays exact. The match
  could never succeed, so the block was permanent and any client project
  declaring a cron would have hit it on first use.

- **Declaring a `layout` no longer switches off the TDD per-language
  exclusions (Plan 00419 N6).** `matches()` consulted
  `layout.is_source_path()` first and returned True, so
  `PythonTddStrategy`'s `__init__.py` exclusion was unreachable for any
  project that declares its layout — writing a new package's
  `__init__.py` was denied, demanding `test___init__.py`. `TddStrategy`
  gains `is_excluded_source_file`, a file-level veto consulted ahead of
  both location rules.

- **`worktree_file_copy` no longer judges prose as a command (Plan
  00412).** A commit message describing the handler was denied because
  it quoted a `cp` example, and the deny rendered "🔥 WHY THIS IS
  CATASTROPHIC". It now routes through `strip_inert_spans` like
  `destructive_git`, `pipe_blocker`, `merge_to_main_approval` and
  `daemon_location_guard` already did. `bash <<'EOF'` still has its body
  judged.

- **A commit message quoting a plan glob is not a discovery scan (Plan
  00413 N7b).** `plan_number_helper` blocked the very commit recording
  its own niggle. Anchored on the LAST mention, not the first, so a
  message mentioning the plan directory cannot carry a real scan chained
  after it.

- **The acceptance playbook now describes the CONFIGURED handler, not
  the default one (Plan 00413 N14).** `PlaybookGenerator` instantiated
  every handler bare and read config only for `enabled`/`priority`, so
  an option-switched handler declared the behaviour of a mode the daemon
  was not running — and `test_playbook_harness.py` dispatches those
  declarations live, so three probes "failed" against a correct handler.
  `get_acceptance_tests()` is now mode-aware like `get_rules()` already
  was.

- **A `..` in an authored path is normalised before it is stat-ed (Plan
  00412).** A `../` link to a real sibling produced a docs-QA finding
  when the writing file's own directory did not exist yet; all seven
  instances now route through `utils.authored_paths.authored_path_exists`.
  Lexical normalisation is the faithful answer because a markdown
  renderer resolves a link by text.

- **A scoped QA scan no longer publishes its verdict as the repository's
  own (Plan 00413 N13).** `check_sensitive_content.py --path <dir>`
  overwrote the repository-wide artefact the QA suite hands to an agent,
  so a plain test run could leave it reading `passed: false` against a
  path under `/tmp` while the repository itself was clean.

- **A hand-edited routine ledger row is reportable, not fatal (Plan
  00412).** `read_events` raised on a row that could not become a
  `RunEvent`, taking the whole QA sweep with it; it now skips and
  `malformed_rows()` reports exactly those rows, so a run cannot vanish
  from the coverage chain silently.

- **`scripts/debug_hooks.sh` runs in the repository that dogfoods it,
  and on macOS bash 3.2 (Plan 00419 N1).**

- **A worktree seed entry may be declared `optional` (Plan 00419 N9).** Seeding
  had one policy for an absent source — fatal — which is right for a typo and
  wrong for a git-ignored file a project's own tooling treats as legitimately
  missing. Every `WorktreeCreate` in this repository was failing because its
  seed list named a secret word list that does not exist here, while the
  comment beside that entry already said the file was optional. `optional`
  defaults to `false`, so an unmarked entry keeps the fail-fast contract, and
  it excuses ABSENCE ONLY: an optional entry that is absolute, traverses
  upwards or resolves outside the repository is still fatal. A non-boolean
  `optional:` is warned about and treated as REQUIRED.

- **A failed `WorktreeCreate` now reports the daemon's own reason (Plan 00419
  N10).** The forwarder turned a handler exception into "is the
  `worktree_create` handler enabled?", naming the one cause that was provably
  false while the real error sat unread in the response it was already
  parsing. It now prints the `systemMessage` of a crashed handler or the
  `reason` of a deliberate refusal, and when neither is present says so and
  names the logs instead of guessing.

### Security

- **An unquoted `-m`/`-F` value no longer swallows the command after it
  (release review).** The bare-word alternative in the inert-span scan was
  `\S+`, and `\S` matches `&` and `;`, so `git commit -m x&&git reset --hard` had `x&&git` blanked as prose and every guard downstream of
  `strip_inert_spans` — `destructive_git`, `pipe_blocker`,
  `daemon_location_guard`, `worktree_file_copy`, `merge_to_main_approval`,
  `reference_repo_freshness` — saw `reset --hard` with no `git` in front of
  it while bash ran both commands. The same five `destructive_git` rules as
  the heredoc entry below could be walked past this way. The value now stops
  at the metacharacter that ends it. Quoting the value avoided the gap,
  which is why the suite missed it: every existing test quoted.

- **A separator inside a command substitution no longer defeats the
  heredoc containment check (Plan 00409, release review).** The check
  added this cycle was anchored to the start of the RECEIVING SEGMENT,
  which is produced by splitting on `&&`/`||`/`;`/`|`/`&` and keeping the
  last piece — so `$(true && cat <<'EOF' … )` moved the `$(` out of the
  segment, the anchor missed, and the body was blanked while bash
  substituted the output and ran it. Containment is now decided from the
  raw text before the opener, quote-aware, erring towards withholding the
  exemption.

- **A heredoc fed to an INTERPRETER is no longer treated as inert (Plan
  00409).** v3.64.0 blanked the body of every quoted-delimiter heredoc before
  judging a command, on the grounds that bash never parses it. That is true of
  bash and irrelevant to the receiver: `bash <<'EOF'` EXECUTES the body, and
  the quoted delimiter governs only what the outer shell expands on the way in.
  Five `destructive_git` rules could be walked past that way — `reset --hard`,
  `checkout -- <file>`, `clean -f`, `push --force` and `branch -D` — along with
  `R-DAEMON-DIR-CD`, the merge-to-main approval gate and the pipe blocker.

  Measured rather than inferred: the shipped v3.63.0 module was recovered from
  the tag and executed beside the installed one, and it denied all five.

  The exemption is now granted only when NOTHING on the line can execute the
  body, decided from an allowlist of commands that consume their input as data
  (`cat`, `tee`, `git`, `jq`, `grep`, …) — three questions, because each was
  separately a real hole. An unrecognised receiver — an interpreter,
  `ssh host`, or any name not on the list, including one no list could hold
  such as `$SHELL` or a shell function — has its body scanned like any other
  command. The direction is
  deliberate and is the one `curl_pipe_shell` already used: withholding the
  exemption costs a false positive, granting one wrongly costs the guard.

  The whole pipeline is judged, not just its first stage: `cat <<'EOF' | bash`
  has a genuine data sink as its receiver and then hands the body to an
  interpreter, so every piped-on stage must also be a recognised sink. `|`
  extends the pipeline; `&&`, `||` and `;` end it, so a fallback branch on the
  opener line (`cat <<'EOF' > notes.md || echo failed`) does not cause a prose
  body to be scanned.

  A heredoc inside a command SUBSTITUTION is judged too: `$(cat <<'EOF' … )`
  standing alone, and its backtick spelling, put the body's text into command
  position for bash to run. A bare `(` or `{` groups rather than substitutes,
  so `( cat <<'EOF' ) > notes.md` stays exempt.

  File-descriptor redirects no longer confuse any of this. `2>&1`, `>&2`,
  `&>log` and friends contain an `&`, which was read as a command separator:
  `cat <<'EOF' 2>&1 | bash` was cut before its pipe (a hole), and
  `git commit -F - 2>&1 <<'EOF'` resolved its receiver to `1` and had its
  message scanned (a false positive — the very one release note 29 closed).

  **Behaviour change worth knowing**: a `python3 <<'PY'` or `bash <<'EOF'` body
  is now scanned, so one that merely MENTIONS a destructive command in a string
  can be denied. Write file content with the `Write`/`Edit` tools rather than a
  heredoc and this does not arise.

  Release note 29 of v3.64.0 carries an inline correction, since it claimed
  nothing bash would actually run had been exempted.

- **The ESLint runner no longer steers `PATH` into the guarded project's
  `node_modules` (Plan 00412).** The handler prepended the reviewed
  tree's `node_modules/.bin` and spawned a bare `tsx`, so any package
  able to drop a `tsx` shim there got code execution in a daemon
  subprocess on the next TypeScript write — and afterwards the daemon
  could not say which file it had run. The workspace's own `tsx` is
  still preferred, resolved outright rather than through a search order.

- **`lint_on_edit` and `staged_lint_gate` build argv as a list (Plan
  00412).** Both split a template string, so a path containing a space
  became two arguments. `lint_on_edit`'s displayed command is rebuilt
  with `shlex.join` — display only, never re-parsed.

- **Remote-docs provenance is written as YAML, not interpolated into it
  (Plan 00412).** `_render_frontmatter` built the document with a string
  formatter, so a captured value could open a key and forge `fidelity: verbatim`; it now builds a dict and hands it to `yaml.safe_dump`, so
  injected text is quoted INSIDE the value it was smuggled into.

- **BREAKING: A leading `~` no longer escapes project containment (Plan
  00412).** A live bypass of `R-WRITE-OUTSIDE-PROJECT-ROOT`: `curl -o ~/x.sh` was ALLOWED where `echo > ~/notes.txt` was denied — same
  destination, opposite verdicts. `~` is a deterministic expansion of
  `$HOME` so naming it is resolution, not fabrication; `project_containment`
  now expands it before judging every write target. `$HOME`, globs and
  backticks are still correctly declined.

- **Generated forwarder paths are escaped (Plan 00412).** Three of five
  interpolation sites in `build_relay_guard_block` are fixed; two sit
  inside `${VAR:-default}` where a `}` terminates the expansion and the
  existing escaper has no rule — recorded as PARTIALLY fixed with an
  owner decision written up rather than closed on paper. Escaping is a
  no-op for ordinary paths, so every existing install's forwarder is
  byte-identical.

- **The status-line hostname is validated against an allowlist and has
  no config key (Plan 00411).** The value is printed to a terminal once
  per second, so a name carrying `\033[` or an OSC sequence is a
  terminal-injection vector; nine permitted characters, 64 chars, refuse
  rather than strip, never log the rejected value, sanitise every rung.
  The `options.host_name` rung was dropped outright because
  `.claude/hooks-daemon.yaml` is tracked and often public.

- **Three path oracles in the QA checks are closed (Plan 00412).**
  `quote_drift` stat-ed AND READ `project_root / block.source_path` from
  a marker inside a document, so `../../etc/passwd`, an absolute path or
  an in-repo symlink resolved and was read — the check itself was the
  read primitive, and `secret_file_guard` does not cover it because
  nothing an agent typed names the file. `pointer_resolves` and
  `plan_qa/checks/path_existence` leaked existence the same way.
  `contained_authored_path(..., within=)` normalises, contains and
  resolves symlinks; `authored_path` normalises only.

### Removed

- **BREAKING: `env` is no longer on the pipe-blocker universal
  whitelist (Plan 00412).** It is not a cheap filter, it runs someone
  else's command, so `env pytest tests/ | head -20` was attributed to
  `env` and allowed. `printenv` is the non-wrapper spelling and stays
  whitelisted.

## [3.64.0] - 2026-09-14

_A dogfooding-driven hardening release. Four separate false-positive/false-
negative classes in the command-judging guards are closed — a heredoc or
`-m`/`-F` message VALUE read as a command, a multi-line command convicted past
its own end, a backslash-newline word-split that evaded every guard, and a
malformed or unreadable config silently taking an event down. The daemon now
also notices staleness in things it depends on but cannot itself observe: a
second session upgrading its own installed clone, a `git pull` that left
config or handler code unloaded, a reference clone read without pulling
first, and a QA/acceptance run graded by a daemon that predates the working
tree. One breaking change ships, carried by a mandatory post-upgrade task:
`plan-qa --json` renames `level` to `severity`. Attribution below cites a
plan as the TRACKING plan for a work area, not as the origin of every fix in
it._

### Added

- **`self_matching_process_probe` gained `R-WAIT-ON-WRAPPER-PID` (Plan
  00363).** A Bash command that backgrounds a job behind a wrapper (`setsid`,
  `nohup sh -c`, `timeout`, `env`) and then waits on `$!` is denied or
  advised: the pid captured is very often the wrapper's, not the job's, and
  `setsid` in particular forks and exits its parent at once, so `kill -0 $!`
  reports the job finished while it is still running. The message names the
  three remedies — a pidfile the job writes itself, `pgrep -P <wrapper-pid>`,
  or waiting on a log marker.

- **`lsp_noise_checker`, a new SessionStart advisory (Plan 00368).** One
  check per supported language present (Python, TypeScript/JavaScript, Go,
  Rust, PHP) reports a language server that is not told to exclude trees the
  daemon knows are not project code (the runtime directory, the plan
  directory, vendored/build trees, the remote-docs tree), with that
  language's exact fix, plus a companion check for a language-server process
  that started before its config was last written. Silent when nothing needs
  fixing. Paired with making `pyright` a QA gate in this repository, driving
  the injected-diagnostics noise it reports on to zero without a single
  suppression.

- **A human-approval gate for closing a plan, and for merging into main,
  both opt-in (Plan 00367).** `plan_workflow.close_requires_human_approval`
  (default `false`) arms the new `plan_close_approval` handler, which denies
  an agent's flip of a `PLAN.md` `**Status**:` to Complete/Cancelled/
  Superseded and names the human's route (`hooks-daemon approve-plan-close NNNNN`, a one-shot marker). `worktree.merge_to_main_requires_human_approval`
  (default `false`) arms `merge_to_main_approval` the same way for a
  `git merge`/`gh pr merge` into main. A new docs-QA check,
  `unenforced-approval-gate`, blocks a daemon-owned core document from
  prescribing a human-approval step that names no enforcing config key.

- **`merge_qa_report`, a new PostToolUse advisory (Plan 00373).** Every
  commit-time QA gate keys on a `git commit`, and a `git merge`/`pull`/
  `rebase` creates a commit without ever invoking one — a real merge
  resurrected an archived plan folder and its plan-QA findings reached main
  unremarked. This handler runs after such an operation and reports the
  plan-QA/docs-QA findings attributable to what it actually introduced, via
  `ORIG_HEAD..HEAD`; silent when nothing moved. `plan-qa --sweep` and
  `docs-qa --sweep` are also now registered QA tools in their own right —
  **any** finding at either severity now fails the QA gate, closing the gap
  where drift in either corpus survived a fully green QA run, CI run and
  release-slate check.

- **`daemon_sync_after_merge`, a new PostToolUse advisory (Plan 00389).** The
  daemon imports its config and every handler module once, at startup, and
  never hot-reloads — so a `git pull` bringing in a colleague's
  `hooks-daemon.yaml` or new project-handler code leaves the project
  protected by a config that is committed but not loaded, with nothing
  saying so. Shares `merge_qa_report`'s trigger and attribution; names the
  changed paths and the restart command, and separately catches the tracked
  `.claude/HOOKS-DAEMON.md` version marker moving out of step with the
  gitignored installed clone.

- **`daemon_upgrade_detector`, a new UserPromptSubmit advisory (Plan
  00395).** Catches the gap none of the session-scoped checks can: a
  *different* session or process upgrading this project's installed daemon
  while the current one keeps serving the code it already loaded. Compares
  the in-memory version against the venv's `.daemon-metadata.json` on every
  turn, re-resolving the fingerprint-keyed venv path each time rather than
  trusting a remembered one; silent when they match, dormant in a
  self-install checkout.

- **`reference_repos`, a new top-level config block, `reference_repo_freshness`
  and `reference_repo_sweep` handlers, and `hooks-daemon reference-repos`
  (Plan 00401).** Governs freshness of read-only reference clones under
  `untracked/repos/`: a SessionStart sweep fetches and fast-forwards what it
  can prove is safe and caches the reading; a PreToolUse gate denies a READ
  of a clone that is stale or off its default branch, reading only that
  cache (no network I/O on the hot path); a third verdict, "unconfirmed",
  covers a clone that is deliberately un-fetchable (an `origin` replaced
  with an invalid URL) so it is never locked out of being read. One checker
  feeds all three surfaces.

- **`issue_filing_gate` and `hooks-daemon issue-report` (Plan 00403).** A
  `gh issue create` against the hooks-daemon repository's own tracker is
  denied unless `--body-file` names a document the new generator produced
  and nobody has edited since. The generator collects a controlled field set
  and never gathers a hostname, git remote, `.env`, config dump or logs at
  all — a guarantee a scrub-the-output pass cannot make — and refuses to
  write a file at all when required fields are missing or do not resolve
  against the installed version. `BUG_REPORTING.md` is now the whole
  procedure; the install/update guides' instruction to attach diagnostic
  output "to any bug report" is removed as actively unsafe.

- **`persistent_crons` and `persistent_cron_assertor` (Plan 00384).** Claude
  Code crons cannot persist — every job lives in session memory and expires
  after 7 days regardless of `durable`. A project can now DECLARE the crons
  it always wants under `persistent_crons.jobs`, and a new SessionStart
  handler re-states the declaration at the start of every session so they
  can be re-created; it states what was declared, never what is missing,
  since the daemon cannot read Claude Code's session memory. Off by default.

- **`hooks-daemon status-line-explained` (Plan 00369).** Explains every
  status-line segment in a project — glyph, general meaning, how to read it,
  and its current value — closing a gap `explain-rule`/`explain-handler`
  could not reach, since a status-line segment declares no blocking rule.

- **The daemon reports a content fingerprint of the code it loaded at
  startup over the `_system`/`health` socket action, and `hooks-daemon check-source-fresh` (Plan 00371).** The acceptance harness dispatches
  through the live daemon socket, so a daemon that predates the working tree
  used to produce both a false failure (denying correct code because the
  daemon still ran the old, broken version) and the more dangerous false
  pass (a genuinely broken tree sailing through because a stale daemon still
  answered with the old, correct code). Every socket-dispatched acceptance
  test now compares fingerprints first and fails loudly, by name, before any
  probe-specific assertion runs. QA stays read-only — nothing here restarts
  the daemon automatically.

- **`hooks-daemon agents install <name> --force` and `hooks-daemon deploy-core-docs` (Plan 00377).** A daemon-owned deployed file that no
  longer matches any shipped revision could previously not be repaired: the
  daemon refused to touch it and named the very command that had just
  refused. `--force` is the explicit escape for an agent, and
  `deploy-core-docs` is the equivalent refresh for `CLAUDE/core/*.core.md`,
  previously deployable only via a full install/upgrade.

- **A new SessionStart advisory, `deployed_artefact_drift`, reports a drifted
  daemon-owned file (Plan
  00377).** Compares every deployed agent, core document and plan-tooling
  script against the template it came from and names the command that
  repairs it; silent when nothing has drifted. A drifted AGENT is reported
  differently, since agents (unlike core docs) are never clobbered — the
  advisory consults the revision ledger and names whether a plain refresh or
  the explicit `--force` applies.

- **`index-retention-window`, a new plan QA check (Plan 00379).** The main
  plan index keeps only the 30 highest-numbered completed rows, ageing older
  ones into `Completed/README.md` in the same commit as the archival that
  displaces them — until now nothing enforced that at commit time, and three
  consecutive archival commits in this repository skipped it. Runs at the
  commit gate and in the sweep; not enforced at edit time, since an archival
  is legitimately over the window between its two constituent writes.

- **Startup now names both versions when a `.claude/hooks-daemon/` clone has
  drifted from the tracked assets it deployed (Plan 00386).** Previously a
  version mismatch (a leftover old clone meeting newer tracked config, or
  the reverse) answered every hook with `daemon_startup_failed` and pointed
  at `logs`/`restart` — neither of which fixes a version mismatch. Both
  directions are now named with the exact upgrade or regenerate command;
  silent whenever the two agree or either cannot be read.

- **`hooks-daemon restart` warns when a QA run is in progress (Plan 00400
  N5).** This project's suite exercises the daemon it runs under, so a restart
  mid-run pulls the socket out from under the integration tests using it, and
  they surface as `errored` — which reads as infrastructure flakiness rather
  than as a consequence of the restart. The warning names the pid holding
  `untracked/qa/.llm_qa.lock`. It never refuses: held-ness is decided by a
  non-blocking `flock` rather than by the lock FILE existing, and anything it
  cannot determine degrades to no warning, because a refusal here would be a
  new way to get stuck on the most-used recovery verb.

- **`check-config-migrations` and `check-truth-changes` gain
  `--include-unreleased` (Plan 00392).** Both read the versioned manifests
  under `CLAUDE/UPGRADES/`; the flag also folds in anything still sitting in
  `UNRELEASED/`, so a daemon checkout that is ahead of its last tag can be
  reconciled against what it actually carries.

### Changed

- **The config package has one validator (Plan 00172).**
  `claude_code_hooks_daemon.config` no longer exports `ConfigSchema` — a
  second, never-run, hand-maintained JSON-schema validator that only
  understood 3 of the daemon's 31 wired event types. `ConfigValidator`,
  `HandlersConfig` and `PluginConfig.event_type` all now derive their
  event-type coverage from the same wired-event catalogue, pinned by a test.
- **`check-truth-changes` and `check-config-migrations` write their full
  report to a file and print a bounded summary instead of the whole thing
  inline (Plan 00329).** A canary upgrade across the full v3 span delivered
  143 KB of combined stdout, of which roughly sixty of seventy-three
  truth-change entries never reached the agent past Claude Code's exit-1
  truncation — silently, with nothing saying so. `check-truth-changes` also
  now writes one self-contained `chunk-NN-<topic>.md` file per topic, and
  the upgrade skill dispatches one subagent per chunk in parallel. `--full`
  restores the inline form on both commands.
- **A handler can report itself dormant, and the generated `CLAUDE.md` omits
  a dormant handler's row entirely (Plan 00390).** A handler that is loaded
  and enabled but switched off by a config key (`plan_close_approval` with
  its gate key at its default `false`, for example) used to be listed in
  the project's own instructions as active policy, with its rule's rationale
  stated as present-tense fact — indistinguishable from a project that
  really did enforce it. Both new opt-in approval gates (Plan 00367) report
  it; if your project leaves either key at its default, those rows
  disappear from `CLAUDE.md` on the next restart. Nothing about enforcement
  changes — the rows were describing a gate that was already off.
- **BREAKING: `plan-qa --json` renames `level` to `severity` (Plan 00375).**
  `docs-qa --json` and `plan-qa --json` described the same finding shape
  under two different key names, and that already produced a live defect: a
  reader keyed on one name silently drops every finding from the other verb
  while still counting it toward the total. `plan-qa --json` now emits
  `severity` and nothing else; `docs-qa --json` is unchanged. Shipped with
  no deprecation window, deliberately — emitting both spellings for a
  release would make the two-names defect itself correct by policy for that
  release. See `CLAUDE/UPGRADES/v3/v3.63.0-to-v3.64.0/post-upgrade-tasks/ 01-rewrite-plan-qa-json-level-to-severity.md` for the mandatory call-site
  migration task.

### Fixed

- **The v3.63.0 release-review ledger worked to zero (Plan 00364):**
  `hooks-daemon repair` no longer blames a missing `uv` for a venv-build-lock
  failure; `release-slate-check` no longer reads a failed git listing
  (branches ahead, live worktrees) as a clean slate, exiting `1` with
  `Slate: UNDETERMINED` instead; `/hooks-daemon optimise`'s enabled/disabled
  scoring now shares one predicate with handler registration instead of a
  second, incomplete copy, and a handler whose constructor raises is
  reported `could not be assessed` rather than aborting the whole verb; an
  acceptance-test declaration-conflict error now names the field the author
  actually wrote; the Kotlin/Rust lint strategies write to a private,
  unguessable per-process temp directory instead of a fixed guessable path
  (closing a symlink-redirect route on a multi-user host), and
  `secret_file_guard` checks its bracket-range expansion cap before
  materialising the range instead of after; the plan-QA commit gate asks git
  what is staged once per commit instead of once per plan folder (363
  subprocesses down to 1, on this repository); a non-UTF8 `PLAN.md` no
  longer raises out of the commit gate; `settings.json` is written through a
  temp file and renamed into place; `transport verify` names a down daemon
  instead of reporting the failure as a broken exit-code translation;
  `echd-capture --help` stops trailing into inline rationale, and its
  last-resort capture directory is a fresh private `mktemp -d` rather than a
  fixed world-writable name.

- **A worktree's hooks now reach the worktree's own daemon (Plan 00364).**
  A deployed relay forwarder's hot path bakes absolute paths, so a linked
  worktree — which inherits `.claude/hooks/*` byte for byte — dialled the
  MAIN checkout's socket and was answered by the main checkout's daemon,
  judged by another checkout's config and handlers with no error anywhere.
  The guard now records the hooks directory it was generated for and falls
  through to `init.sh` when running from a different checkout.

- **The QA audits no longer pass by scanning nothing (Plan 00364).**
  `audit_error_hiding.py` and `audit_capture_corruption.py` matched their
  exclusion patterns against each file's ABSOLUTE path, so a checkout merely
  *living* under a matching directory name (a git worktree under
  `untracked/worktrees/<branch>/`) excluded itself entirely and reported a
  clean scan having looked at nothing; both now judge paths relative to the
  tree being scanned, and the error-hiding audit now fails loudly when it
  collected zero candidate files. `scripts/qa/llm_qa.py` also stops
  hardcoding the retired pre-v3.7.0 venv path.

- **`setup_worktree.sh` runs to the end, and its venv can run QA (Plan
  00364).** Its editable-install check ran `pip show` from a uv-managed venv
  that ships no `pip`, silently aborting the script under `set -e` right
  after "Venv created" and before `.claude/hooks-daemon.env` was written;
  and the venv it built carried no `dev` extra, so `import pytest` failed in
  every fresh worktree. Both fixed.

- **A daemon restart in a git worktree no longer regenerates and commits
  `CLAUDE.md` on the worktree's own branch (Plan 00364).** The generated
  `<hooksdaemon>` block conflicted with the main checkout's own version on
  every merge back; the startup injection now skips a linked worktree, and
  `bin/hooks-daemon regenerate-docs` remains available to recover a
  conflict-marked block by hand.

- **`markdown_organization` now lets a declared `projects:` entry win at any
  depth, and editing an existing `.md` is never a location violation (Plan
  00365).** A sub-project two `vendor/` levels deep, installed from source,
  was denied with no escape; a `projects:` declaration is now consulted
  before the built-in `vendor/`/`node_modules/` inference, dependency
  inference now repeats through nested trees, and editing a `.md` file that
  already exists is no longer judged as a NEW-file location violation. An
  `extra_allowed_markdown_paths` pattern spelled from the REPOSITORY root
  (`^vendor/org/pkg/`) now matches as well; the package-relative spelling
  keeps working, so an existing entry needs no change.

- **The upgrade route now works from a fresh clone of a client repository
  (Plan 00291).** A teammate cloning an existing client repo gets its
  committed config but no gitignored `.claude/hooks-daemon/` checkout or
  venv — a state the documented upgrade route used to refuse outright.
  `scripts/upgrade.sh` now clones the daemon fresh, reads the previous
  version from the committed `.claude/HOOKS-DAEMON.md`, and skips the
  daemon-stop step when there is nothing to stop.

- **Hooks now reach a daemon whose socket fell back to the runtime
  directory, and install/upgrade always act on the given project (Plan
  00291).** When a project path is too long for the AF_UNIX socket limit,
  the daemon relocates its socket and PID file to the runtime directory —
  but the hook launcher only followed the socket there, so it decided no
  daemon of ours was running and every hook failed while `status` showed
  RUNNING. Both install and upgrade orchestrators also now anchor to the
  project root they were given instead of the shell's current directory.

- **The supervisor follows up a line it typed but did not submit (Plan
  00366).** When the supervisor's own Enter fails to submit an injected
  `/goal`, `continue` or `/effort` line, it now remembers this as its own
  pending line and presses Enter for it (at most twice, 15s apart) at the
  next lull, logging each attempt; a human's own Enter clears the record
  with no keystroke. The goal-injection cap is also now a rolling one-hour
  budget rather than five per process lifetime.

- **The bracket-trick rewrite in `self_matching_process_probe` now names the
  actual offending text, and covers every spelling of a pattern in a command
  (Plan 00363).** A probe followed by an unescaped fallback message
  (`|| echo "no <name>"`) kept self-matching on the fallback text even after
  the probe itself was bracket-tricked, with the deny previously offering no
  further rewrite; it now names the exact text still responsible.

- **`hooks-daemon worktree-reap` no longer risks reaping a worktree that
  just started, and its branch delete now actually works (Plan 00372).** A
  freshly-created worktree with no history of its own looked identical to a
  finished one and was listed as safe to reap; it is now also checked for a
  live process and an under-15-minutes age. The reap-success branch delete
  passed `git branch -d` a fully-qualified `refs/heads/<name>` ref, which
  git rejects outright, so every reaped worktree kept its branch with a
  self-contradicting message — now fixed.

- **`bin/hooks-daemon`'s `--project-root` anchor now actually reaches the
  command (Plan 00374).** Twenty-five subcommands declare their own
  `--project-root`, and argparse's subparser default (`None`) silently
  overwrote the wrapper's injected value; two more subcommands defaulted the
  flag to the working directory outright. Running the wrapper by absolute
  path from another directory now acts on the wrapper's own project, as
  documented.

- **A commit message describing `--force` is no longer read as a force push
  (Plan 00377).** `destructive_git` judged raw command text, so a heredoc
  BODY or an `-m`/`-F` message VALUE that merely documented a flag —
  including the `git commit -F - <<'EOF' && git push origin main` idiom —
  could be denied as the command it described. Inert heredoc bodies and
  message values are now blanked before the command is judged, across every
  rule the handler enforces; a message carrying a genuine command
  SUBSTITUTION, or an unquoted `<<EOF` body, still blocks correctly.

- **Agent deployments wrongly frozen as "customised" upgrade again (Plan
  00378).** Four shipped revisions across all three built-in agents were
  never recorded in the ledger that decides whether a deployed file is
  merely outdated or genuinely edited, so a pristine file installed during
  one of those windows was permanently misclassified and refused every
  upgrade. The digest check that should have caught this compared a value
  against itself and could not fail; it now compares a declared digest
  against the file, and a second check walks each template's full git
  history to catch a future gap the same way.

- **`worktree-reap` stops refusing worktrees over files its own `.gitignore`
  update cannot see (Plan 00380).** `git status` runs inside each worktree
  against that worktree's PINNED `.gitignore`, so a generated path ignored
  only after the worktree was created reads as unsaved work forever; an
  untracked path the MAIN checkout would ignore no longer counts. Only
  untracked paths are ever dropped — a modified tracked file still refuses
  regardless of any ignore rule. `.claude/reports/` is now itself gitignored
  as one such generated path.

- **`transport on`/`off` now establish the deployed state they report
  instead of trusting the config alone (Plan 00383).** A config match used
  to return `already <state> — nothing to do` without ever reading the
  deployed `.claude/hooks/*` forwarders, so a drifted deployment (an
  interrupted toggle, a hand-edited config, a checkout that moved one and
  not the other) could report success while every hook kept routing through
  the wrong transport. A drifted state is now regenerated, the daemon
  restarted, and the result verified; a converged project still pays
  nothing. Scripted callers should note the exit code can now be non-zero
  where it was previously always 0.

- **One unsecurable per-event socket no longer takes the whole daemon down
  (Plan 00404).** Binding each of the daemon's 31 per-event sockets is
  create-then-`chmod`; the `chmod` sat one line outside the per-socket
  `except OSError: continue` guard that binding already had, so a single
  failed `chmod` — reproducible by a concurrent daemon start racing the
  events-directory cleanup — propagated out of `start()` and failed
  daemon startup entirely. The `chmod` now shares the same best-effort
  guard: one event drops to the legacy socket, the other thirty keep
  theirs.

- **A plan-folder-scoped glob on the NEXT line is no longer read as a
  discovery scan, and a `\<newline>` line continuation is now handled (Plan
  00405).** `plan_number_helper` denied listing the files of one named plan
  folder — whose number is already in the path — because an `echo` on one
  line could reach across the newline and borrow a glob character from an
  unrelated next line.

- **An unreadable or malformed config no longer takes the whole event down
  (Plan 00405).** Secret-redaction's word-list resolver reads the project's
  config and was documented as never raising, but only caught `OSError`/
  `RuntimeError` — not pydantic's `ValidationError` (a `ValueError`) or
  `yaml.YAMLError` (neither). A config holding one unrecognised key, a
  syntax error, or a legacy/newer-schema spelling therefore failed the tool
  call being routed. Malformed config is now a reported configuration error
  from `Config.load` itself; an unusable config now makes redaction inert
  (logged at WARNING, since that is a real weakening) rather than crashing.

- **A newline now ends the command being judged, across four blocking
  handlers (Plan 00406).** Their "stays inside this sub-command" character
  class listed `;`, `&` and `|` but not the newline, so a pattern could run
  past the end of its own line and convict the next one: a force-push deny
  on a LATER line's unrelated `grep -f`, a force-branch-delete deny on a
  safe `git branch -d`, a squash-merge deny on the word `--squash` inside an
  `echo`, and a daemon-directory-`cd` deny on the command the deny message
  itself recommends running. Joining the two lines with `&&` always
  reversed the verdict, which was the tell. An unquoted heredoc body is now
  scanned line by line rather than blanked, so a flag inside the body no
  longer attaches to the command that opened it.

- **Four guards corrected by the release review (Plan 00407):** a `git merge` named only in a commit message BODY (including the `git commit -m "$(cat <<'EOF' … EOF)"` idiom) is no longer read by `merge_to_main_approval`
  as a real merge; a `cd` named in prose inside a quoted heredoc is no
  longer read by `daemon_location_guard` as a real directory change (both
  fixes stop precisely at the heredoc boundary — a quoted STRING can itself
  be a command, e.g. `bash -c "cd .claude/hooks-daemon"`, so blanking those
  too would have opened a real hole); `deployed_artefact_drift` now reads
  the project's configured plan directory instead of a hardcoded
  `CLAUDE/Plan`, instead of going silently blind for any other layout; and
  **SECURITY**, `issue_filing_gate` now covers `gh`'s DEFAULT repository
  resolution (the git remotes of the working directory) when neither
  `--repo` nor `GH_REPO` is given — previously a bare `gh issue create`
  typed inside this repository's own vendored `.claude/hooks-daemon/` clone
  filed an unverified body against the public tracker while the gate stood
  by.

- **`budget_exhaustion_detector` no longer reads its own source as a budget
  hit (Plan 00400 N4).** An unexpanded placeholder in a `ps` listing means the
  text came from SOURCE, not from a process that had actually exhausted a
  budget, so the detector fired on the code describing the condition rather
  than on the condition.

- **The supervisor's input-box gate is bounded on text STABILITY, not on how
  long the box has been non-empty (Plan 00398).** A box that keeps changing is
  someone typing; a box that has stopped changing is a line left sitting. Timing
  how long it had been non-empty conflated the two, so a slow typist could be
  interrupted while a genuinely stalled line waited.

### Security

- **A word split across two lines by a backslash-newline no longer evades
  every blocking guard (Plan 00405).** The shell REMOVES a line continuation
  and joins the two halves into one word (`git pu\`+newline+`sh --force` runs
  `git push --force`); the daemon substituted a SPACE instead, splitting the
  word into two tokens that matched nothing. Every guard reading a Bash
  command through the shared command reader — including `destructive_git` —
  was evadable this way; the continuation is now removed, matching the shell.

- **Clustered short flags are now recognised as force pushes, and a branch
  name containing `-f-` is not (Plan 00382, reported as issue #37).**
  `git push -uf origin main` — and `-fu`, `-nf` — were NOT force-push matches
  in any prior release, because the literal `-f` never appears in a
  short-option cluster. The other direction was a false positive:
  `git push origin feature/lane-f-adoption` was denied with no force flag
  anywhere in it. Force markers must now START a whitespace-delimited
  argument, which fixes both.

- **`issue_filing_gate` covers `gh`'s DEFAULT repository resolution (Plan
  00407).** With neither `--repo` nor `GH_REPO` given, `gh` reads the base
  repository from the working directory's remotes — and every client install
  carries a clone of this repository under `.claude/hooks-daemon/`. A bare
  `gh issue create` typed inside that clone therefore filed a hand-written,
  unverified body against a PUBLIC tracker while the gate stood by, which is
  the one failure the gate exists to prevent and cannot be retracted after the
  fact. The full entry, with the other three guards corrected by the same
  review, is under Fixed above.

### Removed

- **`daemon_restart_verifier` built-in handler removed (Plan 00370).** Its
  `matches()` only ever fired inside the hooks-daemon repository itself, so
  it never did anything for a client project. It is now a project-level
  handler in this repository's own `.claude/project-handlers/pre_tool_use/`
  — dogfooding the project-handler surface instead of shipping a pure
  self-check in the shared library. The key is registered in
  `RETIRED_HANDLERS`, so a leftover
  `handlers.pre_tool_use.daemon_restart_verifier` entry in your config
  validates cleanly and is simply ignored.

## [3.63.0] - 2026-09-09

_A stability push: the client-upgrade-report defect ledger (Plan 00362, 26
tasks) worked to zero, both v3.57.0 and v3.60.0 release-review ledgers worked
to zero, and the failsafe-cron/Stop-hook subsystem retuned after a live
dogfooding incident. Attribution below cites a plan as the TRACKING plan for
a work area, not as the origin of every fix in it._

### Added

- **A wait loop can no longer watch for itself (Plan 00363).** The new
  `self_matching_process_probe` handler (PreToolUse, on by default, priority
  17\) denies `pgrep -f`, `pkill -f` and `ps … | grep` whose literal pattern
  is on the calling shell's own command line — the Bash tool runs every
  command through `bash -c`, so such a probe always finds itself and reports
  "still running" for ever. The block message gives the bracket-trick rewrite
  for the pattern actually typed, plus `pgrep -x`, a captured pid, and
  waiting on an artefact. Two advisories ship beside it: an uncapped
  `while`/`until` wait on a process (`R-UNBOUNDED-LIVENESS-LOOP`) and a
  pattern built by expansion that the daemon cannot read
  (`R-PGREP-UNRESOLVED-PATTERN`). The wrapper-pid rule (waiting on `$!`
  after `setsid …&`) is filed for a later release.
- **`/release` opens with a slate-clean gate (Plan 00359).**
  `hooks-daemon release-slate-check` confirms HEAD's exact sha is CI-green
  and lists mid-work plans, branches ahead of main and live worktrees before
  anything else runs; anything in flight stops the release for a human
  decision, and `/release accept-wip` proceeds with the report printed.
- **A plan now leaves a release-notes callout when it closes (Plan 00360).**
  `CLAUDE/UPGRADES/UNRELEASED/release-notes/` holds one short callout per
  plan, in the author's own words; `release-slate-check` lists pending
  callout titles under "This release will say", and the release pipeline
  folds them into the release notes and moves them into the version's
  upgrade folder, aborting if any are left behind.
- **A hook script that loses its executable bit is detected and repaired
  (Plan 00102).** `git_filemode_checker` reports the condition at session
  start and the existing auto-fixer repairs git hooks in place, closing a
  silent-failure route where a checkout or copy that ignores file modes took
  the hook's protection with it.
- **The ccy supervisor's decision worker now says when it dies (Plan
  00361).** `decision.log` carries `worker died (exit N, source <hash>) -> respawned`, a `worker crash-looping on source <hash>` line (with a
  ten-second backoff) if the same source dies again, `worker recovered`, and
  the two edges of a stretch the worker did not answer. Previously a dead
  worker was silently respawned every tick with the host deciding in-process
  on its own, older code.
- **`daemon.chain.collect_all_violations` (off by default, Plan 00242).**
  When true, the handler chain keeps running after a deny and returns one
  merged response — the first deny leading and owning the `To disable:`
  footer, the rest as bounded excerpts, advisories in one table — instead of
  stopping at the first deny.
- **`handlers.pre_tool_use.tdd_enforcement.options.test_path_map[].mirror`
  (Plan 00362).** Reproduces the source's directory path under `test_dir`
  instead of a flat layout, so a nested mirror test tree
  (`tests/Small/<mirror of src>/FooTest.php`) can keep `tdd_enforcement`
  enabled; a nested `layout.test_dirs` entry is now searched as a mirror
  root with no map entry needed at all.
- **`sensitive_content` now scans staged git-commit content and `gh` issue/PR
  bodies (Plan 00362).** A `git commit` is denied when the ADDED lines of any
  staged file (the working tree for `-a`) carry a secret-list term or public
  pattern — closing the route where a file arrives by `mv`/`cp`/redirect and
  reaches history unexamined — and a `gh issue|pr comment|create|edit` body,
  inline or from `--body-file`/`-F`, is judged the same way a commit message
  already was.
- **Retired, relocated and wrong-event `handlers.<event>.<key>` entries are
  now audited (Plan 00362).** `config-validate`, `check-config-migrations`
  and the new `hooks-daemon audit-handler-keys` check every configured key
  against the handler registry and name what to do; the upgrade
  auto-migrates `stop.hedging_language_detector` and
  `stop.dismissive_language_detector` into `pseudo_events.nitpick.handlers`
  for you (see config-changes below).
- **`hooks-daemon contract-status` (Plan 00327).** Raw-fetches the upstream
  Claude Code hooks documentation the vendored contract was audited against,
  compares its sha256 against `contracts/claude-code-hooks/META.json`, and
  reports the verdict as its exit code — replacing a manual `curl` +
  `sha256sum` opening step.
- **`hooks-daemon optimise-checklist` and registry-derived `optimise` (Plan
  00330).** `/hooks-daemon optimise` no longer works from a hand-written list
  of 22 handlers — the checklist walks the full handler registry (116
  handlers), and each handler declares its own relevance via
  `Handler.get_relevance()`, so a default-off handler whose precondition
  holds is recommended and one whose precondition is missing is reported
  "not applicable here" instead of as a shortfall.
- **`hooks-daemon housekeeping` (Plan 00330).** Runs the whole housekeeping
  pass in one go — plan QA, docs QA, the daemon's own audits, the
  formatters, and `optimise` to close — with report-only steps first and
  mutating steps gated behind `--apply <step>` (bar `format-markdown` and
  `regenerate-docs`, which act on their own).
- **The `[awaiting-human]` `STOPPING BECAUSE:` token (Plan 00337).** Replaces
  four hardcoded phrase matches that no agent-facing document ever named, and
  which a live dogfooding session showed four consecutive hourly
  failsafe-cron ticks failing to arm. Declaring the token suppresses the next
  failsafe-cron tick at zero token cost until the next real user message.
  Phase 4 also adds a middle setting between "always tick" and "never tick":
  a session that is producing nothing but has declared nothing now gets
  failsafe-cron ticks progressively less often (doubling up to a four-hour
  cap) rather than every hour forever, surfaced to the session as
  `R-FAILSAFE-CRON-BACKED-OFF`.
- **Plan QA's `header-body-coherence` check now catches a stale `Not Started`/`In Progress` header sitting behind already-ticked or already-
  shipped work (Plan 00341),** not only a header that undersells a
  fully-ticked plan. A commit that ships code for a plan is now itself
  evidence the header must move.
- **`model_downgrade_recorder`, a new default-on handler (Plan 00328).**
  Reads Claude Code's own transcript record of an automatic safety-classifier
  model substitution (`fable` -> `opus`) and publishes it as a per-session
  signal file, so the ccy supervisor can tell a machine-driven downgrade from
  a human's own `/model` choice — a human change produces no such record.
  Never blocks and never speaks; the value is entirely in the file.
- **`hooks-daemon worktree-reap` (Plans 00349, 00352).** Reports stale agent
  worktrees whose commits are already on the base branch and removes nothing
  unless `--reap` is given; `--only NAME` scopes it to one worktree, and
  removing a worktree's attached branch is a separate, explicit choice from
  removing the worktree itself. Resolves each worktree's real path and
  attached branch from git rather than guessing `.claude/worktrees/<name>`.

### Changed

- **Upgrading now merges `.claude/settings.json` instead of overwriting it
  (Plan 00176).** The daemon owns the wired-hook block under `hooks` and
  refreshes it — including repairing an entry that exists but is stale —
  while everything else in the file (your own `statusLine`, an extra hook
  you registered, a `permissions` block, `plansDirectory`, ...) is preserved,
  including the ABSENCE of a key you deliberately removed. A recommended
  default you never expressed an opinion about (currently
  `statusLine.command` and `statusLine.refreshInterval`) is upgraded to the
  new one, told apart from a value you actually chose by comparing against
  the settings the PREVIOUS version shipped, captured before checkout; when
  that baseline is unavailable nothing is guessed, and every value of yours
  is preserved. If a merge cannot complete safely (your file is not readable
  as JSON, or the merged result does not validate), nothing changes and the
  upgrade still finishes: your file is left exactly as it is, the merge it
  would have applied is written beside it as `settings.json.merge-proposal`
  for you to compare and apply by hand, and the warning names both paths
  plus the top-level keys that would have changed. There is nothing to back
  up first and nothing to restore afterwards — a runbook step that still
  says otherwise can go. The `install.py` bootstrap preserves your top-level
  keys too, with one stated limit: it runs before any interpreter exists, so
  it cannot separate your hook from ours inside a wired event's array, and
  replaces that array.
- **An ALLOW never ends the handler dispatch chain (Plan 00242).**
  Terminality is now a property of the DECISION, not of the handler: a DENY
  (or ASK/DEFER) from a `terminal=True` handler still ends the chain, but an
  ALLOW from any handler — terminal or not — now continues to the next
  handler with its context kept. This closes, by invariant rather than by
  patching instances, the defect class where a terminal handler's advisory
  ALLOW silently disabled every handler behind it. The one exception is the
  PermissionRequest chain, where `auto_approve_reads`' approval is
  conclusive. `Handler.commit_side_effects()` additionally hears the chain's
  final decision so a rate-limited advisory (`command_hints`,
  `recovery_cron_advisor`) no longer spends its cooldown on a tool call that
  ended up denied. An early handler's contentless ALLOW no longer drops a
  later handler's accumulated guidance, `updated_input` or `worktree_path`
  as the chain and the front controller hand off between handlers — a defect
  in this same new continue-past-ALLOW behaviour, fixed before this release
  tagged.
- **The ccy supervisor announces every keystroke it injects (Plan 00355).**
  Every key the supervisor sends (an escape to flush a stalled compaction, an
  Enter to resubmit) raises the status-line banner on the tick that sends it,
  with repeats collapsed to a tally such as `esc (20), compact (15)` — the
  "random ESC presses" some operators saw were these flushes, now visible.
- **`worktree_create` guidance now says how to get a working venv (Plan
  00358).** A fresh worktree has no Python venv of its own; the injected
  guidance now says to build one with the project's setup script rather than
  symlinking the main checkout's, which silently ran the worktree's tests
  against the main checkout's source.
- **`check-truth-changes` shows each revised truth once, not once per release
  it changed in (Plan 00362).** Entries sharing an `id` across releases are
  one truth revised repeatedly and now render as the current form, marked
  `(vX.Y.Z, revised in v..., v...)`, so a doc-reconciliation pass is never
  told to write a claim and then contradict it twice.
- **`sed_blocker`'s read-only deny explains itself (Plan 00362).**
  `sed -n 'N,Mp' file` is still denied — `-n` and `-i` differ by one
  character — but the message now says so and names the two working
  replacements (`Read` with `offset`/`limit`, `awk`). `hooks-daemon validate-config` is now accepted as an alias of `config-validate`, and the
  config path defaults to the project's `.claude/hooks-daemon.yaml` when
  omitted.
- **Status-line refresh-interval suggestion, temp-file naming, and
  `debug_info.py` reporting (Plan 00362).** The session-start suggestion and
  the installer's no-venv fallback now recommend `refreshInterval: 1`, the
  value the daemon has shipped since Plan 00175; every atomic file writer
  builds its temp filename from one helper carrying the thread and a random
  token, so two writers in one process can no longer collide; and a blank
  interpreter path in `debug_info.py`'s "Daemon Status"/"Installed Handlers"
  sections is now named as the problem instead of executed and reported as
  `[Errno 13] Permission denied`.

### Fixed

- **A malformed recursive glob (`a**b.md`) no longer skips the quarantine
  artefact guard for the whole call (Plan 00357).** The daemon's fail-open
  policy used to catch the raised exception and skip
  `quarantine_artefact_read_guard` entirely; the expansion is now guarded
  where it actually runs.
- **A bracket expression at a token's edge is no longer read as a wildcard
  by the secret-file guard (Plan 00356).** An ordinary `jq '.[0]'` subscript
  was denied as an open wildcard; finite bracket forms are now expanded and
  matched literally, while `.vault-p*`-style globs and `[Vv]ault_pass`
  remain denied.
- **`git rm --cached --pathspec-from-file=<protected file>` closed as a
  secret-disclosure route (Plan 00311).** Git echoes the protected file's
  own lines back in its error text for this flag, so the `git rm --cached`
  hygiene exemption no longer applies when `--pathspec-from-file` is
  present; the exemption also now skips a leading global git flag (`-C`,
  `-c`), and `dispatch_declaration`'s advisory honours a non-default
  `plans_directory`.
- **Two plumbing synonyms for already-blocked destructive git commands are
  closed (Plan 00205).** A `+`-prefixed refspec (`git push origin +main:main`) and `git update-ref -d refs/heads/<name>` are now denied
  under the same rule IDs as `git push --force` and `git branch -D`. The
  `update-ref` pattern no longer spans a command separator, so an unrelated
  command chained after it with `;`/`&&`/`||` is no longer swept into the
  same match.
- **The v3.57.0 release-review ledger worked to zero (Plan 00295):** lint and
  ESLint skip-paths now match on path segments (`src/rebuild/x.py` is no
  longer skipped as `build/`); a symlinked file no longer crashes a docs QA
  check; `layout.source_dirs`/`layout.test_dirs` match paths and globs as
  documented; a timed-out transport probe kills what it started instead of
  orphaning a forwarder; `explain-handler --list` surfaces advisory handlers
  that carry no rule ID; `transport-probe` reports the relay digest it
  actually verified; the `nc` relay rung honours
  `HOOKS_DAEMON_EVENTS_DIR` on deep client layouts; and the acceptance
  playbook probes for `llm:lint` before emitting ESLint tests.
- **The supervisor release-review ledger worked to zero (Plan 00319):** the
  budget-exhaustion detector no longer fires on a quoted budget message (a
  sub-agent report, a passthrough Bash command, a ledger record being
  written) — only on one actually delivered to the session; the audit banner
  no longer clobbers a live Ctrl+C hint; the worker error log is capped like
  `decision.log`; a worker swap that drops a half-typed slash command now
  leaves a trace; `pipe_blocker` names the real producer of a piped `python -m pytest`; and every blocking acceptance test now carries a structured
  payload the integration suite drives through the real handler.
- **The self-trigger fix is structural, not a growing marker list (Plan
  00319 F2 / Task 4.5).** `Task`/`Agent` join the default-excluded tools; a
  Bash `tool_response` is excluded when every pipeline stage's leading verb
  is a content-passthrough utility (`cat`, `grep`, `jq`, `tail`, ...); and
  any span of the response that parses as a JSON object carrying the
  ledger's own record key set is stripped before matching. Design rationale
  (including two options the owner explicitly rejected) recorded in
  `CLAUDE/Plan/00319-supervisor-release-review-followups/BUDGET-DETECTOR-DESIGN.md`.
- **`pipe_blocker`'s configured `extra_whitelist`/`extra_blacklist` options
  took no effect (Plan 00353).** `PipeBlockerHandler.__init__` compiled them
  once, then the handler registry's option injection overwrote the compiled
  attribute with the raw parsed list straight after — so a project's
  configured whitelist entry, including the one this project's own
  `CLAUDE.md` tells users to add, silently did nothing. Every option is now
  read at match time instead of pre-processed in `__init__`.
- **`project_containment` allows the per-session scratchpad Claude Code's own
  system prompt names (Plan 00362).** Every write there used to be denied,
  burning a blocked call on the contradiction; the handler now allows
  exactly the directory named in the hook payload (`scratchpad_dir`) and
  nothing else under the temp directory.
- **`sensitive_content` follow-up fixes to the staged-commit and `gh`-body
  scanning added in this release (Plan 00362).** A content-keyed haystack
  cache stops the same file body being re-scanned on every pattern; a quoted
  `-a` (e.g. inside a commit message argument) is no longer misread as `git commit -a`; a git-quoted ("C-quoted") staged path with escaped characters
  is now unquoted before it is read from disk; and an unreadable
  `--body-file` is logged and skipped rather than crashing the scan.
- **`/hooks-daemon optimise` resolves config-changes manifests on a client
  install (Plan 00362).** Previously it looked inside the daemon-repo layout
  only, so the "new since vX" recommendations silently never surfaced on any
  client install; the upgrade summary also flags a pre-v3.40
  `handlers.status_line.daemon_stats.enabled: true` override as stale.
- **`echd-capture` is deployed to clients (Plan 00362).** The output-capture
  helper `pipe_blocker` recommends instead of `| tail` is now installed and
  upgraded into `.claude/hooks-daemon/bin/echd-capture`, closing an `echd-capture: command not found` a client hit; guidance names the helper only
  when it is actually present, and the post-install validator warns when it
  is missing. When its capture directory cannot be created, it now passes
  the output through unchanged with a warning instead of silently discarding
  the stream and exiting 0.
- **A fresh-clone upgrade (config and forwarders present, no venv yet) no
  longer rolls back at the daemon-stop step (Plan 00362).** With no venv
  there is no daemon to stop; the upgrade now says so and moves on. Every
  truth-changes/config-migrations/release-notes version check now accepts
  both `v3.62.0` and `3.62.0`.
- **The config model now covers every wired event, not 13 of 31 (Plan
  00362).** A `handlers.<event>:` section for any of the 31 wired events
  (`post_compact`, `subagent_start`, `elicitation`, ...) is now honoured
  instead of silently discarded at daemon start; a plugin may also target
  `worktree_create`/`worktree_remove`, which `config-validate` used to
  reject.
- **A worktree hook with the daemon down no longer hands Claude Code a JSON
  blob as the path (Plan 00362, completes Plan 00189).** `WorktreeCreate`'s
  daemon-down branch used to print its JSON error object to stdout with exit
  0, and Claude Code reads that hook's stdout as the created worktree's raw
  path; the forwarder now prints nothing to stdout, sends the diagnostic to
  stderr, and exits non-zero, generalised via a per-event `daemon_down_stdout`
  catalogue entry so any future raw-stdout event inherits it.
- **Two daemons starting at once no longer rebuild the same venv (Plan
  00362).** A venv build now runs under a lock beside the venv (`flock`, with
  a `mkdir` fallback), so a second concurrent start waits for the first build
  and reuses it instead of deleting it mid-copy.
- **Docs QA and plan QA now honour `daemon.exclude_paths` (Plan 00362).**
  `docs_qa_edit`, `docs_qa_commit_gate`, `docs_qa_sweep`, `plan_qa_edit`,
  `plan_qa_commit_gate`, `plan_qa_sweep` and the `docs-qa`/`plan-qa` CLIs
  previously ignored the project-wide exclude list entirely; a matching
  markdown or plan path is now skipped by all of them, the same way content
  blockers already skip it.
- **The supervisor's resubmit Enter is now paced behind its own escape (Plan
  00340 Phase 1).** Reproduced against a real Claude Code v2.1.263 over a
  PTY: a blind Enter confirms a modal dialog's highlighted default (e.g. the
  `/model` picker's "set as default"), and the previous `escape_after_seconds`
  mitigation left a window of up to 60 seconds where a dialog that appeared
  *after* the escape was still on screen when the resubmit Enter fired.
  `_RESUBMIT_FOLLOW_SECONDS` (2.0s) now keeps an Enter always closely preceded
  by a dismissing escape.
- **`_walk_into` deduplicated to one shared tree-walker for docs QA (Plan
  00340 Phase 2),** fixing a `repo_hygiene` false positive that flagged a
  gitignored `__pycache__/*.pyc` byte-compiled from a plan's probe script as
  a silently-ignored plan document.
- **`config_preserve.sh` robustness (Plan 00340 Phase 3):** early-exit
  cleanup between Steps 5 and 10 no longer deletes Layer 1's handover file
  (ownership is now explicit, and each layer removes only its own path from
  its own EXIT trap); a stale config-preservation baseline is stamped with
  its owning PID rather than a version, since a version cannot be checked
  post-checkout; and captured CLI diagnostics now keep stdout and stderr
  apart so a warning on stderr can no longer corrupt a JSON payload on
  stdout.
- **A heredoc whose redirect follows the delimiter is now recognised, and the
  redirect stays visible to guards that judge it (Plan 00340 Phase 4).** The
  opener line may carry anything after the delimiter, and a punctuated
  delimiter (`<<'EOF-1'`, `<<'END.MD'`) is now recognised; the blanking
  rewrite that hides a heredoc body from content scanners now re-emits the
  opener line's trailing redirect instead of dropping it, which would have
  hidden `cat <<'EOF' > /etc/hosts` from `project_containment`.
- **The failsafe-cron human-input suppression marker now arms reliably (Plan
  00314).** Two independent write-path bugs from a live dogfooding
  observation (four hourly ticks reaching the model as full turns on a
  session verifiably blocked only on human input) are both fixed.
- **The prose-guard that stops a handler from matching its own trigger
  vocabulary in ordinary text now reaches Stop handlers, not only PreToolUse
  (Plan 00342).** `AutoContinueStopHandler` now matches the `[awaiting-human]`
  token and the human-blocked phrases the same guarded way `pipe_blocker` and
  other PreToolUse handlers already do, closing the class of bug the
  PreToolUse-only guard could not see.
- **`.claude/skills/hooks-daemon/`, the deployed hooks-daemon skill tree, is
  no longer invisible to `git status` in this repository (Plan 00338).** An
  unanchored `.gitignore` pattern meant for the cloned daemon checkout also
  matched the deployed skill tree at any depth, so drift between the skill's
  source and its deployed copy went unnoticed; local to this repo's own
  `.gitignore`, no installer change needed.

## [3.62.1] - 2026-09-07

_Attribution: entries cite a plan as the TRACKING plan for a work area, not as
the origin of every fix in it. The six field-reported v3.61.0 → v3.62.0 upgrade
defects were fixed in commits `b1217789` and `a9866261` **before** Plan 00336
was filed; that plan carries the residue those fixes exposed, and says so
itself._

### Fixed

- **The ccy PTY supervisor's `/compact` injection could land unsubmitted in
  Claude Code's input box (Plan 00339).** Probing a real Claude Code v2.1.263
  over a PTY established the mechanism: Claude Code applies paste detection
  to a large input burst, and a carriage return inside pasted text reads as
  a literal newline rather than a submit — a short bare `/compact\r` submits
  fine, the real 131-byte armed payload did not. `_perform_injection` now
  frames a submitted payload in explicit bracketed-paste markers
  (`_PASTE_START`/`_PASTE_END`) so the trailing Enter is unambiguously a
  keypress regardless of how the writes are batched; a `submit=False`
  payload (the ESC interrupt, the resubmit below) stays unframed, since
  framing a control character would paste it as literal text instead of
  pressing it. A companion fix adds a second stall remedy: from the second
  flush attempt, an alternating bare Enter (`WOULD_RESUBMIT`) submits a line
  left sitting unsubmitted in the input box, while `[esc]` — proven in the
  field for the other stall cause, a command queued behind an in-flight
  turn — stays the first attempt; both draw on the same escape budget, so a
  wedged session still gives up after the same number of attempts. Field-
  urgent: reported live from a client project.
- **Upgrade config merge silently discarded every top-level config section it
  had no dedicated pass for** (`plan_workflow`, `documentation`, `agents`)
  while still reporting `is_clean: true, conflicts: []` — 27 keys dropped
  silently on a real client upgrade. `ConfigDiffer` now captures unknown
  top-level sections off a deny-list of the four it already handles, so a
  section added by a later version survives from the day it exists rather
  than the day someone lists it (Plan 00336).
- **The upgrade also dropped `plugins.paths`, a documented sibling of the
  plugin list.** The custom-sections pass skips `plugins` because that key
  has a dedicated pass — but that pass only captured entries of the
  `plugins.plugins` LIST, so the search paths were captured by nothing and
  vanished with `conflicts: []` and `is_clean: True`. The sibling keys are
  now captured and restored alongside the list.
- **A customised config section was replaced wholesale, so a subkey the new
  version ADDED never reached a user who had customised that section.** A
  user's `plan_workflow: {plans_directory: ...}` overwrote the whole default
  section, silently discarding options added by the release they were
  upgrading to. Custom sections are now deep-merged over the default (user
  keys win, new default keys fill the gaps), matching how `daemon` settings
  were already handled.
- **`project_containment` fabricated a path for a token needing shell
  expansion.** The new relative-destination join did not share the shared
  accessor's decline on `$`, `*`, `?`, a backtick or a leading `~`, so
  `curl … -o "$HOME/evil.sh"` was reported at a literal `<cwd>/$HOME/evil.sh`
  — a path no shell will ever write — in a message whose entire purpose is
  telling the user where their write went. It now declines to resolve such a
  token, per the module's own "no path rather than a wrong path" contract.
- **Config preservation crashed on any config value containing a backslash
  during upgrade.** Several sites built Python source by interpolating shell
  variables into string literals — `^pip\b` was halved to a real backspace,
  and a regex value aborted the upgrade as an illegal JSON escape. Values
  now travel on stdin/argv instead of being interpolated into source
  (Plan 00336).
- **`parse_version` rejected the v-prefixed tag form this project's own
  documentation hands it**, silently skipping the compatibility verdict and
  the upgrade-guide list — the two checks that warn about a breaking change
  before it lands (Plan 00336).
- **A step added in a new release could not run during the upgrade TO that
  release.** Layer 2 checks out the target at its own Step 6, but bash has
  already read the running script, so every later step executed from the
  release being replaced — v3.62.0's core-docs deployment was silently
  absent on a Layer-2-only upgrade. Every upgrade document now teaches the
  Layer 1 command instead; Layer 2 additionally fingerprints its own source
  and re-execs the target's script on detecting the swap (Plan 00336).
- **Two shipped documents disagreed about where scratch files go, and the
  winning one overstated `project_containment`'s reach** — the documented
  `/tmp` command was never actually denied by it, since the handler judges
  redirects and destination-bearing constructs, not a path passed as a plain
  argument. Report destinations now point inside the repository, and the
  claim is stated as the backstop it is (Plan 00336).
- **The upgrade's closing message claimed handlers new in the release stay
  inert until the config-optimisation review runs.** They are registered and
  firing with their defaults immediately — one had already denied a write in
  the field before `/optimise` ran. The message no longer overstates this
  (Plan 00336).
- **The upgrade second-pass re-exec re-sent already-consumed positional
  arguments.** `PROJECT_ROOT`/`DAEMON_DIR`/`TARGET_VERSION` were forwarded
  explicitly and then `"$@"` re-appended all three — harmless today, but a
  latent trap for a script with no flag parser that detects its own options
  by substring-matching `$*`. Now forwards only `"${@:4}"`.
- **Config preservation's diff baseline compared a user's config against the
  NEW default instead of the version being upgraded FROM**, on the path
  where Layer 1 checks out the target before invoking Layer 2. A user who
  had simply accepted an old default was misclassified as having customised
  it, so a changed default could silently never reach them. Layer 1 now
  preserves the pre-checkout example config at a new Step 3c and hands it to
  Layer 2; direct Layer 2 invocation, already correct, is unchanged
  (Plan 00336).
- **`.claude/HOOKS-DAEMON.md` was never regenerated on upgrade, only on
  fresh install** — so the document permanently described the version a
  project was originally installed at, however many upgrades later it was
  read. `generate-docs` now runs on both `upgrade_version.sh` paths, after
  the daemon restart (Plan 00336).
- **17 commands documented across 8 files were denied by this project's own
  `project_containment` handler**, found by driving every fenced shell line
  of the instruction corpus through the live handler rather than a pattern
  match — including this project's own release-verification step, which
  fails in this self-installed repository. Every fetch now lands in
  `untracked/scratch/` (Plan 00336).
- **`remote_docs`'s `_close_session` could mask a real fetch error by
  raising from a `finally` block**, so the likeliest trigger (a missing
  binary) showed only the reap failure, not the underlying fetch error
  (Plan 00335).
- **`docs_qa`'s `_walk_into` un-pruned `.git` and `untracked/`** when a
  `vendor_exceptions` entry used a leading wildcard, because the
  always-excluded set was checked after the vendor-exception fallback rather
  than before (Plan 00335).

### Security

- **`curl_pipe_shell`'s quoted-heredoc exemption enumerated receivers that
  EXECUTE, so any receiver nobody had thought to list defaulted to being
  GRANTED the exemption** — a priority-10 terminal RCE guard. That
  enumeration had already failed three times (`eval`/`. /dev/stdin`/
  `source /dev/stdin`; seven punctuation spellings; six word-expansion
  spellings recorded as an unclosable limit) before probing the shipped
  handler found a fourth: `ssh host <<EOF` executes the body on the REMOTE
  host and was allowed. Inverted to an allowlist of DATA-SINK receivers
  instead: an unrecognised receiver now withholds the exemption. This closes
  `ssh` (no list to add it to) and the entire word-expansion family
  (`$SHELL`, `b$ash`, ...) in one change — previously documented as an
  unclosable limit, now closed by construction, since none of those are
  sink names to begin with (Plan 00335).
- **`curl … | python3` was ALLOWED by that same priority-10 guard.**
  `_PIPED_INTERPRETERS` lists bare names and the pattern ended in `\b`, which
  cannot follow a name ending in a digit — so `python\b` never matched
  `python3`,
  the spelling real install instructions use and often the only one that
  exists on a modern system. `/usr/bin/python3`, `python3.12`, `ruby3` and
  `perl5` were allowed for the same reason. An optional numeric version
  suffix is now part of the pattern, restricted to digits so `sha256sum`
  (which starts with `sh`) is still not mistaken for an interpreter. Found
  while fixing the finding below, not by the review that prompted it.
- **Three database clients were on the "never executes" allowlist.**
  `sqlite3` (`.shell`/`.system`), `psql` (`\!`) and `mysql` (`system`) each
  run shell commands from stdin, so a heredoc body naming one was blanked
  before the pattern scan and the guard saw nothing. Removed from
  `_DATA_SINKS` and recorded beside `ssh`, `awk`, `sed` and `crontab` as
  executors — the same failure shape as `ssh`, in the one list whose whole
  point is that an unknown name fails closed.
- **Being a data sink said nothing about what CONSUMED the sink's output.**
  `(cat <<'X' … X) | bash` fed a recognised sink, so the body was blanked —
  and then executed by the interpreter the group was piped into. The
  receiving-segment scan only looks left of the `<<` opener, so it could not
  see a pipe following the closer. The exemption is now withheld when the
  command pipes into an interpreter, tested on the heredoc-blanked text so a
  `| bash` written inside the documentation body cannot trigger it.
- **`project_containment`'s relative-destination resolution disagreed with
  its own redirect route on identical effect.** `curl -o`, `wget -O`,
  `mkdir -p`, `tar -cf` and `rsync` resolved a relative destination
  differently from an equivalent shell redirect, and a trailing-slash copy
  destination (`cp README.md /tmp/`) was not recognised as a destination at
  all and passed through undenied. Both now resolve against the same cwd
  the sibling accessor already knew (Plan 00335).

### Changed

- **"No review finding is ever dropped" is now a general Definition-of-Done
  requirement, not a release-only one.** Any review, any change type: fix
  blocking findings before shipping, file non-blocking findings as a
  tracked follow-up plan automatically — filing needs no human approval,
  only scheduling does.
- **The two DO-NOT-EDIT module docs (`src/CLAUDE.md`, `tests/CLAUDE.md`) now
  state the self-install exception explicitly.** Both previously read as a
  hard stop on editing daemon source; in this repository the daemon IS the
  project, so editing `src/`/`tests/` is the normal way to work. Two of four
  sub-agents dispatched onto daemon source had read the unstated case as
  forbidding their assigned task.
- **Recorded a lesson**: a contradictory-seeming instruction is a precedence
  question to resolve, not evidence of a prompt injection — filing it as
  "injected" and disregarding it fails silently in both directions, because
  the outcome looks the same whether the instruction should have been
  overridden or not.

## [3.62.0] - 2026-09-06

### Added

- **Remote docs vendoring and staleness (Plan 00326).** Upstream
  documentation can now be captured as a vendored, tracked,
  provenance-bearing part of the repository via `hooks-daemon remote-docs add <url>`: fetched once, stored as markdown under `remote-docs/` (config:
  `documentation.trees.remote`), carrying frontmatter that records
  `source_url`, `fetched_at`, `source_sha256`, `licence`, `stale_after`, and
  `fidelity` — the field that separates a citable corpus from a cache.
  Capture prefers `agent-browser read <url>` for its documentation-aware
  markdown negotiation (retry with `.md`, `llms.txt` lookup), recording
  `fidelity: converted`; `--verbatim` forces a raw GET with an honest
  identifying User-Agent for work that must quote upstream exactly
  (`fidelity: verbatim`). Losing the browser degrades to the raw GET with a
  named warning rather than failing outright. Captured content is scanned
  against the sensitive-content handler's rules before it reaches disk,
  since a CLI-authored write never passes through the Write-tool hook that
  normally does this. New config block `documentation.remote`
  (`default_staleness_days`, `known_sources` mapping a domain to its SPDX
  licence) scopes both the pre-filled licence review and the WebFetch
  capture nudge to declared documentation domains. A generated corpus index
  lands at `.claude/REMOTE-DOCS.md` (outside the tree, regenerated on every
  `add`/`refresh`) so "do we already have docs for X" costs one grep. Four
  new handlers enforce the contract:
  - `remote_docs_provenance` (PreToolUse, priority 36) — denies a
    Write/Edit of markdown inside the remote-docs tree lacking valid
    provenance frontmatter. Only added text is judged on an `Edit`.
  - `remote_docs_commit_gate` (PreToolUse, priority 38) — denies a `git commit` staging a remote-docs file without valid provenance, the
    backstop for the Bash-authored route the write-time gate cannot see.
  - `remote_docs_routing` (PreToolUse, priority 37) — denies a `WebFetch`
    of a URL already vendored and still fresh, naming the local path
    instead; warns at `Read` time when a vendored document is stale or
    carries an `unreviewed` licence.
  - `remote_docs_staleness` (SessionStart, priority 68, advisory) —
    reports vendored documents past their staleness window or whose
    provenance no longer parses, capped at ten entries with a total.
    All four are silent when the remote-docs tree is absent, so a project
    vendoring nothing never sees any of this.
- **`project_containment` — a deny-by-default guard against writes outside
  the project root (Plan 00333).** Every path guard in this daemon is
  expressed in repo-relative coordinates; a target that fails the
  absolute-to-relative conversion was previously judged by nothing at all
  (`handlers_matched=[]`). The new terminal PreToolUse handler (priority 14)
  now owns that premise on every surface: the named target of
  `Write`/`Edit`/`NotebookEdit`, every path a Bash command plainly writes,
  and destination-bearing Bash constructs that name a path without directly
  invoking a content-authoring tool — `curl -o`/`--output`, `wget -O`/`--output-document`, an archive-creating `tar`, `mkdir`,
  `rsync`/`scp` destinations, including nested inside `sh -c`/`bash -c`.
  Reads are never blocked. The exemption list (`allowed_external_paths`) is
  empty by default; Claude Code's own state directory is allowed by owner
  ruling. A belt-and-braces Claude Code settings rule is pinned by test to
  the same `ProjectPath.EPHEMERAL_ROOTS` the handler denies, so the two
  layers cannot drift apart.
- **`untracked/scratch/` — the canonical scratch-file convention (Plan
  00333 Phases 3-4).** `project_containment` denies writes to `/tmp`, so
  the daemon now creates `untracked/scratch/` at startup (gitignored,
  fail-open if the root is unwritable) and every handler that previously
  recommended `/tmp` — `pipe_blocker`'s capture fallback,
  `curl_pipe_shell`, `daemon_location_guard`, `sudo_pip`,
  `pip_break_system` — now recommends this directory instead, via a single
  shared `ProjectPath` constant.
- **`layout.vendor_dirs` gained real production consumers (Plan 00331,
  Plan 00332).** The config field parsed and merged correctly since it was
  introduced, but every consumer read the raw builtin vendored-directory
  constant instead, so a project's declaration was silently inert. Docs QA,
  plan QA, and the content-blocker handlers now resolve the vendored set
  through `Handler.layout_for()`, resolved from each file's *owning*
  project — including inside a monorepo sub-project, which previously fell
  back to the root project's declaration only. `layout.vendor_exceptions`
  re-includes a first-party library maintained inside an otherwise
  third-party vendored tree, with the directory-pruning walkers made
  negation-aware so an exception is not pruned away before it can match.
  `{vendor-dirs}` is now usable as a predicate reference inside any
  exclusion list, so a project cites the vendor truth instead of restating
  directory names.
- **Core doc templates for client projects (Plan 00334).** `PlanWorkflow.md`
  and `Worktree.md` are split into a canonical, deployable "core" template
  (`PlanWorkflow.core.md`, `Worktree.core.md`, shipped from
  `install/templates/core/` via the new `install/core_docs.py`) plus a
  thinner project-specific overlay. The installer deploys the core template
  into client projects, so resident guidance stops naming files that do not
  exist client-side.
- **`remote-docs add --verbatim`** forces the raw-GET capture path,
  recording `fidelity: verbatim`, for callers that need genuinely unchanged
  upstream bytes rather than the default agent-browser-converted markdown.

### Changed

- **Hook and statusLine commands now always execute through `bash <path>`,
  making the executable bit and the working directory irrelevant (Plan
  00102 Phase 6).** The status line was previously exempted from Tier 1's
  `bash <path>` invocation on the mistaken assumption that Claude Code
  executes it directly; it does not — the exempted command names no file on
  disk and only renders because a shell expands it. `install_version.sh`'s
  fallback also emitted relative bare paths for all sixteen commands, and
  nothing could repair them once installed: the settings migrator now
  recognises the relative/bare form and rebuilds each command from the
  shared `HOOK_COMMAND_TEMPLATE` (now public) rather than only prefixing it,
  and migration now also covers the top-level `statusLine` key, which sits
  outside `settings["hooks"]` and previously had no repair path at all.
  `validate_hook_commands` now reports any command not invoked through
  `bash`, rather than only checking that it ends with the wrapper path.
  Documentation that recommended the bare/executable form (README.md,
  `Architecture/StatusLine.md`, `LLM-INSTALL.md`, and seven troubleshooting
  snippets that piped straight into a hook) is corrected.
- **The `/model` picker and the ccy supervisor's model auto-restore are
  narrowed (Plan 00328 Phase 1).** The picker's fuzzy stem matcher is cut
  down to a `startswith` match — a partial prefix was ambiguous and a
  review found the wildcard match stealable and broader than intended.
  Automatic model restoration is now scoped to only the fable
  security-downgrade case it exists to reverse, rather than firing on any
  model change. Typed-command recognition for `/compact`, `/model <x>` and
  `/effort <x>` moved from the never-reloading host process into the
  hot-reloading `--worker` subprocess (fed by a bounded raw-input tap the
  host forwards each tick), so a future fix to that parsing ships live on
  worker reload instead of requiring a full session restart.
- **`curl_pipe_shell` treats a quoted heredoc body as inert data.** A
  heredoc whose delimiter is quoted (`<<'EOF'`) is never shell-expanded, so
  a `curl | sh` pattern sitting inside such a body was never actually going
  to run; it is no longer flagged.
- **The whole acceptance-test corpus, and every handler that referenced
  `/tmp`, migrated to `untracked/scratch/`** — a consequence of
  `project_containment` now denying writes to `/tmp` outright (see Added).
- **QA test-report generation now reflects the true venv, not an assumed
  one.** The Step 8 release gate previously found the QA venv had drifted
  from `uv.lock` (44 packages at wrong versions, 19 locked packages absent,
  the daemon itself two versions stale) — the venv is now synced with `uv sync --frozen --extra dev` as part of diagnosing a red gate, since a QA
  verdict from a drifted venv is not trustworthy.

### Fixed

- **`lint_on_edit` denied every valid `.go` file in a repository with no
  `go.mod`.** `go vet` resolves packages, so the handler passed it the
  package DIRECTORY — correct in a Go module, but the module-root lookup
  fell back to the workspace root when it found no `go.mod`, and `go vet`
  then exited non-zero with "cannot find main module" WITHOUT READING THE
  FILE. Any polyglot repository that merely contained Go had every `.go`
  write blocked, with an error about modules rather than about the code.
  The package form is now used only when a `go.mod` was actually found;
  without one it falls back to the single-file form, which needs no module
  and still reports real findings. Not a regression — this shipped broken
  before, and surfaced only because the fixture moved into the repository
  where the acceptance gate exercises it.
- **The "lint tool unavailable" advisory claimed the tool was not
  installed.** True of the rustup `clippy-driver` shim, the only cause when
  it was written; false for Go, where `go` IS installed and would have sent
  a user to install something already present. It now says the lint did not
  run, that the file was NOT checked, and quotes the tool's own first line.
- **The error-hiding guidance advertised a Go check that does not exist.**
  Both the resident CLAUDE.md guidance and the rule's one-line summary
  listed `_ = err`; the Go strategy matches `if err != nil {}` and a blank
  in the LAST tuple position (`result, _ := riskyCall()`), never a bare
  `_ = err`. An agent reading it would have believed a safety handler
  covered a pattern it silently allows.
- **The acceptance-test harness still wrote its playbook to `/tmp`,** which
  `project_containment` denies as of this release — so the mandatory release
  gate's own runner was blocked by the release's own new handler. The corpus
  migration missed the harness because no test covers the skill scripts.
- **A pytest run ending in an ERROR (fixture/setup/teardown blow-up) was
  not counted as a failure in `tests.json`,** producing a self-contradicting
  report that named a broken test while declaring `passed_all: true`. The
  release gate itself was never fooled (it also requires a zero exit code),
  but `tests.json` is read independently by other consumers. Errors are now
  counted, included in the total, and folded into `passed_all`.
- **The pytest output scraper could misread an unrelated subprocess log
  line as a failing test name.** The `^(?:FAILED|ERROR)\s+(\S+)` pattern
  was applied to the whole captured stream, which includes anything a
  spawned daemon process wrote to inherited file descriptors — an ordinary
  `ERROR ...` log line naming a real test's node id (via
  `PYTEST_CURRENT_TEST`) could be read as a verdict in a run that passed
  cleanly. Scraping is now scoped to pytest's own "short test summary info"
  section.
- **`module_doc_budget` and `rules_file_shape` both ignored the configured
  `documentation.qa.scope_exclude_globs`.** Both checks enumerate with
  their own directory walk instead of reading `docs_qa.corpus`, so neither
  ever consulted this key — a declared exclusion (e.g. for a vendored
  dependency carrying its own `CLAUDE.md`) could not silence either
  check's advisory. Fixed in both the SWEEP and EDIT arms of each.
- **The secret-file guard's trusted-consumer exemption failed behind a
  leading `cd <dir> &&`.** `cd /infra/ansible && ansible-playbook --vault-password-file <path>` was denied even though `ansible-playbook`
  is a recognised, shipped consumer, because the compound-command rule
  fired before the consumer/flag check ran. One leading `cd <dir> &&` is
  now stripped (once, only when the target is not itself protected and no
  substitution is involved) and the remainder re-judged normally.
- **`/hooks-daemon optimise` was documented but not dispatchable** as a
  skill subcommand.
- **The secret-file guard denied importing its own module.** The default
  protected-path glob matched by substring, and the guard's own dotted
  module path accidentally contained that substring, so any file importing
  the handler directly was denied as if it referenced a protected file. An
  `import x` / `from x import` statement — which cannot read a file's
  contents — is now exempted from the substring match.
- **`docs-qa --check-staged --help` claimed the flag was unimplemented**
  after it had shipped fully.
- **A `normalize_path` substring-matching bug** that could misclassify
  paths when registering the remote-docs tree (Plan 00326).
- **The sensitive-content guard could silently skip scanning a remote-docs
  capture** when the scanner failed to build, without the CLI saying so as
  its docstring claimed; it now logs at WARNING and prints an explicit
  stderr notice.

### Security

All three closed by the release's own code-review gate — caught before
shipping, confirmed by executing the code rather than by reading it, and all
three regressions this release itself would have introduced (every shape was
denied at v3.61.0). The gate ran three times: the third pass attacked the
fixes from the first two and found the third defect.

- **The secret-file guard's new import exemption was a general laundering
  primitive.** The fix for "the guard denied importing its own module" (see
  Fixed, above) exempted an `import`/`from` module path by STRING IDENTITY
  rather than by position, so `find_protected_mention` skipped that token
  wherever else it appeared in the command — prefixing any command with a
  fake `import <protected-name>` line made every real mention of that name
  invisible: `cat mykeys.privkey` was caught, `import mykeys.privkey\ncat mykeys.privkey` was missed. This gated four DENY/
  suppress surfaces, including whether `payload_capture` writes a command's
  payload to disk. Now positional: only the span each import statement's
  own module path occupies is blanked, so the token is still matched
  everywhere else in the command.
- **`curl_pipe_shell`'s quoted-heredoc exemption did not cover every
  receiver that executes its body.** The exemption (added for the
  legitimate case of a heredoc fed to `cat`/`git commit -F -`, which is
  data, not execution) keyed on membership in a fixed interpreter list, but
  `eval "$(cat <<'EOF' ... EOF)"`, `. /dev/stdin <<'EOF' ... EOF`, and
  `source /dev/stdin <<'EOF' ... EOF` all execute the body while matching
  none of those names, letting a `curl ... | bash` payload through this
  priority-10 terminal RCE guard. All three receivers now count as
  executors. `-` is deliberately NOT one — though listing it would have been
  inert rather than harmful, since `quoted_heredoc_receivers` already drops
  every word beginning with `-`, so `git commit -F -`'s own argument never
  reaches the comparison.
- **The same exemption was defeated by ordinary shell punctuation.** Found
  on the gate's SECOND pass, and it is the other half of the finding above:
  widening the receiver vocabulary did nothing about the receiver WORD.
  `quoted_heredoc_receivers` reduced each word to its basename and nothing
  else, so a receiver bash resolves to `bash` was reported as `(bash`,
  `"bash"`, `'bash'`, `\bash` or `ba"sh"` — matching neither list, blanking
  the body, and passing a `curl ... | bash` payload. Seven shapes in all,
  five of them reachable through the interpreter list that predates this
  release. `_command_word` now strips quoting and leading grouping/escape
  characters before the basename reduction, closing the family rather than
  the spellings anyone happened to enumerate. A residue remains and is
  documented rather than claimed closed: a receiver built by EXPANSION
  (`b$'ash'`, `$SHELL`, `$(printf bash)`) is not resolved, because doing so
  would mean executing the command a PreToolUse hook exists to judge.

### Removed

Nothing removed in this release — no handlers, config keys, or CLI
subcommands were deleted or renamed.

## [3.61.0] - 2026-09-02

### Added

- **Goal retraction: `hooks-daemon clear-goal` and an automatic `/goal clear`
  (Plan 00321).** Removing the daemon's `.goal-intent` file only stops a goal
  being RE-injected — Claude Code's own `/goal` slot is last-writer-wins and
  holds the condition until something types a clearing form, so a retired goal
  challenged every stop for the rest of the session. A retirement that empties
  the goal ledger now also drops a `<session>.goal-clear` trigger, which the
  supervisor consumes at its usual idle choke point and answers with the fixed
  literal `/goal clear`. The clearing tokens were read out of the shipped
  Claude Code binary (`clear`, `stop`, `off`, `reset`, `none`, `cancel`,
  case-insensitive) rather than guessed — note a BARE `/goal` does **not**
  clear, it prints status, so an implementation that sent one would silently
  no-op. `clear-goal` covers the case automatic retraction cannot reach: the
  ledger already empty while the slot still holds a condition, leaving no
  retirement to trigger anything. It deliberately takes no plan number, since
  `inject-goal`'s ACTIVE-plan requirement would refuse in exactly that case.
  The trigger carries no payload — its presence is the whole message and
  nothing from the file reaches the PTY — so unlike a payload-carrying channel
  it can never be turned into an instruction-injection vector; the worst a
  forged trigger achieves is a retraction.

### Changed

- **The config-optimisation review moves into the daemon's own skill
  namespace: `/hooks-daemon optimise` (Plan 00322).** `optimise` was a
  standalone top-level skill name generic enough to collide with whatever
  else a project or plugin calls `optimise`, with no predictable winner. It
  now ships as `.claude/skills/hooks-daemon/optimise.md` alongside `upgrade`,
  `health` and `bug-report`, with its instruction body at
  `scripts/optimise-invoke.sh`. Deployment previously only ever WROTE the
  skills it bundles, so a retired one would have kept working from an
  earlier install's copy — an orphan no upgrade could reach, still owning
  its slash command; the installer now removes named retirements (and only
  those: a project's own skills are never touched).
- **The config-optimisation instruction body is now actually reachable
  (Plan 00322).** Its 395-line procedure lived in a sibling `invoke.sh` that
  nothing referenced, and Claude Code loads a skill's markdown only — a
  script beside SKILL.md never runs unless the markdown says to run it
  (confirmed against the Claude Code skills documentation). Every run since
  the skill shipped therefore worked from the ~80-line summary, silently
  skipping the manifest-diff step Plan 00308 added. `optimise.md` now opens
  by running the script and following its output.

### Fixed

- **A pending goal retraction could cancel the NEXT goal (Plan 00321,
  caught by this release's own code-review gate).** The exclusion between
  the two signal files ran one way only: `clear_goal_signal` unlinks
  `.goal-intent`, but the writer left a pending `.goal-clear` in place. Both
  could therefore coexist, and the supervisor's "goal wins, the clear waits
  a tick" precedence merely DEFERRED the clear by one tick — tick 1 injected
  the new goal, tick 2 typed `/goal clear` and retracted it. Because
  `once_per_plan_per_session` defaults to true, the handler would not
  re-emit for that plan, leaving the ledger reporting a live plan while the
  upstream `/goal` slot sat empty: the same ledger/slot disagreement Plans
  00320/00321 exist to eliminate, reached from the other direction. The
  window opened whenever one plan was completed and another started before
  the session next went idle. `write_goal_signal` now drops a pending clear
  for its own session (and only its own), making the exclusion symmetric.
- **A failed goal render retracted a goal that was still owed (Plan 00320).**
  `render_combined_goal_line` returns `None` both for an empty live set and
  for a live set it could not render (e.g. a malformed plan number), and
  both were routed to the retract path. A render failure therefore cleared
  the `/goal` slot while the ledger still reported work outstanding. Only
  the genuinely-empty case now retracts; a render failure logs and leaves
  the existing signal untouched.
- **Removing the retired `optimise` skill checked no provenance
  (Plan 00322).** The installer deleted `.claude/skills/optimise/`
  unconditionally, with `shutil.rmtree` and an info-level log line — most
  dangerous in exactly the case the rename exists to address, since
  `optimise` is generic enough that the directory may be a project's own.
  Removal now requires the directory's `SKILL.md` to carry the daemon's
  provenance marker; a same-named skill the daemon did not write is left
  alone with a WARNING naming the collision.
- **Four skills kept their real procedure in a script nothing ever ran
  (Plan 00324).** `configure`, `mode`, `acceptance-test` and `release` each
  ship an `invoke.sh` — 52 to 317 lines of procedure — that their SKILL.md
  never mentioned, and Claude Code loads a skill's markdown only. Every
  invocation ran on the SKILL.md summary; worse, `mode` and `release` read
  arguments (`${*:-get}`, `${1:-auto}`) that the caller's typed arguments
  never reached. Each now opens with the command to run its own script,
  arguments passed through. A contract test fails if any skill in either
  tree bundles a runnable `.sh` its markdown never names (leading-underscore
  helpers, which siblings `source`, are exempt).
- **The config-optimisation checklist scored four handlers that no longer
  exist (Plan 00323).** `bash_error_detector`, `yolo_container_detection`,
  `validate_plan_number` and `plan_completion_advisor` were deleted by Plan
  00237 but stayed in the five-area checklist, so a fully-configured project
  scored 25/29 (86%) and could never reach 100% — and the step generated four
  recommendations to "enable" handlers no config key can enable, which if
  followed add dead keys. Areas 3, 4 and 5 lose those items, the denominators
  and the overall total follow (now /25), and a contract test fails if any
  `RETIRED_HANDLERS` name reappears in the instruction script or a dotted
  `handlers.<event>.<name>` reference stops resolving. Found by running the
  step on this repo — the first thing Plan 00322 asked for.
- **The mandatory post-upgrade config-optimisation review deferred itself out
  of existence (Plan 00322).** Plan 00308 made `/optimise` a mandatory closing
  step of every upgrade, but the banner carrying that mandate addressed "your
  NEXT Claude Code session" and printed immediately AFTER the block telling the
  agent to exit its current one. A step scheduled for a session that does not
  exist yet is, to the agent finishing the upgrade, a hand-back note: a real
  client upgrade duly filed it under "Left for you to decide — run `/optimise`
  at some point". The banner now claims the current session, says it is not an
  optional follow-up, and is printed BEFORE the restart instruction; the
  `config_optimisation_reminder` safety net (which had been deferred the same
  way) says the same and demotes its "silence this reminder" escape hatch to a
  genuine last resort. `--skip-config-optimisation` is unchanged. A wording
  contract test now fails if deferral phrasing or the old ordering returns.
- **`contract_staleness` handed client installs a maintainer-only remedy
  (Plan 00322).** The advisory pointed every project at
  `docs/guides/HOOK-CONTRACT-REFRESH.md`, which edits
  `contracts/claude-code-hooks/*.json` and re-runs this repo's `hook_contract`
  QA check. In a client install those files live under `.claude/hooks-daemon/`
  — a path the upgrade contract forbids editing and the next upgrade
  overwrites — so the advice asked for a change that was both out of scope and
  self-erasing. The staleness is still reported (it is a real risk), but a
  client now gets a client-shaped remedy: upgrade the daemon, or report it
  upstream if already current. Self-install keeps the refresh procedure, and an
  unresolvable install mode falls back to the client message.
- **A retired goal kept challenging session stop: the goal-intent sidecar is
  now retracted, not merely left unwritten (Plan 00320).** When the last live
  plan in the goal ledger retired, `goal_injection` re-rendered the combined
  signal with `fallback=None` and, finding no live refs, wrote nothing — which
  left the sidecar written at emission still on disk asserting the retired
  goal. The ledger then read zero live entries while `<session>.goal-intent`,
  the file the Stop challenge actually consumes, kept naming a plan nobody was
  working on. Observed during the v3.60.0 release: an acceptance fixture
  flipped `00099` to In Progress, the ledger retired it three seconds later,
  and twenty-nine minutes on the Stop handler was still demanding work on
  `CLAUDE/Plan/00099-test` — a path that has never existed, making the goal
  unsatisfiable by construction. `write_goal_signal` now has a
  `clear_goal_signal` counterpart with the same best-effort, never-raising
  contract, called when a retirement empties the ledger. Retiring one of
  several live plans still rewrites the signal rather than clearing it; both
  sides of that boundary are pinned by tests.
- **A PLAN.md outside the project no longer emits a live goal (Plan 00320).**
  The trigger pattern is applied with `search`, so any path merely CONTAINING
  `<plan_dir>/NNNNN-name/PLAN.md` matched wherever on the filesystem it lived,
  while the rendered goal re-pointed it at the PROJECT's plan directory. A
  scratch or fixture plan under `/tmp` therefore emitted a real operational
  goal naming a project path that does not exist — unsatisfiable, since no
  work can complete a plan whose folder is absent. This is how
  `CLAUDE/Plan/00099-test` reached the live ledger, from
  `recovery_cron_advisor`'s acceptance fixture. `matches` and `handle` now
  both require the resolved path to sit under `ProjectContext.project_root()`,
  failing open on an unresolvable path or uninitialised context.

## [3.60.0] - 2026-09-02

### Added

- **Generic budget/quota-exhaustion advisory: `budget_exhaustion_detector`
  (Plan 00315).** New PostToolUse handler scans a completed tool call's
  response for budget/quota-exhaustion messaging — the field-confirmed
  web-search refusal fragments plus generic "budget exhausted/used
  up/exceeded" and "quota exceeded" shapes — and advises the agent to
  surface the hit to the user with a prominent banner rather than retry or
  silently degrade. Deliberately never keys on the configurable ceiling
  number itself (e.g. `CLAUDE_CODE_MAX_WEB_SEARCHES`), which would false-fire
  on ordinary counts. Read/Grep/Glob/Edit/Write/NotebookEdit responses are
  excluded by default — those return file contents the model merely read,
  not a live exhaustion signal. Each detection is appended to an untracked
  `budget-exhaustion-events.jsonl` occurrence ledger. Ships enabled by
  default (opt-out), advisory only — never blocks. The research catalogue of
  hidden agent budgets that motivated it is kept as a dated snapshot at
  `CLAUDE/Plan/Completed/00315-hidden-agent-budget-detection/BUDGETS.md`.

### Changed

- **ccy supervisor host becomes a thin shim; typed-command recognition moves
  worker-side (Plan 00317).** Parsing of human-typed `/compact`, `/model <x>`, `/effort <x>` commands moves from the never-hot-reloading host PTY
  process into the hot-reloadable `--worker` subprocess, fed by a new
  bounded raw-input tap (`RawInputTap`) the host forwards each tick. An edit
  to command RECOGNITION now ships live on the worker's next reload — no
  session restart — closing an owner-confirmed defect where host-tier logic
  defeated the two-tier hot-reload split. Byte-level primitives that must
  act before a byte reaches the child (the Ctrl+C double-press swallow, the
  Ctrl+Z strip) remain host-side by design.
- **Manual `/model` choice always wins over supervisor auto-restore and
  effort coupling (Plan 00316).** Fixes a defect where the supervisor's
  auto-restore logic silently overrode a human-typed `/model opus`. Now
  time-ordered: every model switch re-applies its own default effort, and a
  manual `/effort` latches only for the current spell, cancelling any
  queued-but-uninjected default rather than being overridden by it.
  `downgrade_indicator`'s status-line handler also now reads the
  supervisor's manual-model-change marker: a family drop matching a
  recently-typed `/model` command is no longer reported as a downgrade — the
  high-water resets to the manual choice, so a later genuine SILENT
  substitution below it is still caught.
- **Supervisor audit trail moves from chat injection to a status-line banner
  with a countdown (Plan 00318).** The audit trail no longer injects into
  the chat transcript; `supervisor_indicator` now renders a live countdown
  (`(Ns)`, rounded up so it never reads "0s") on any status-line message
  carrying `countdown: true`.

### Fixed

- **Failsafe-cron suppression marker could silently fail to arm; write
  outcome now observable (Plan 00314).** The "blocked only on human input"
  marker that suppresses cron ticks against a session blocked purely on
  human input could match a stop's text yet fail to actually write (missing
  `session_id`, no project context, or a swallowed `OSError`) with no
  visibility outside the volatile log ring — a dogfood defect from the
  v3.59.0 release night. `write_marker` and
  `_maybe_record_human_blocked_marker` now return whether the write
  succeeded, and `stop-events.jsonl` records `marker_written`. The
  "blocked only on human input" pattern is also widened
  (`(?:owner|user)` → `(?:owner|user|human)`) after a live dogfood stop
  ("waiting on human response") fell through both the fixed-wording
  pattern 1 and the narrower pattern 4.
- **`budget_exhaustion_detector` no longer false-fires on documentation
  about itself (Plan 00315 follow-up).** Reading a file whose CONTENT
  describes the detector — this project's own `CHANGELOG.md` entry, the
  release notes — tripped the generic "budget…exhausted/used up/exceeded"
  pattern and raised a spurious budget-exhaustion advisory. The existing
  self-referential guard only inspected the Bash COMMAND, which is innocent
  in that case (`head CHANGELOG.md`); the trigger prose is in the response
  body. The same two markers (the handler name and its ledger filename) are
  now applied to the tool RESPONSE, which is precise because a genuine
  harness budget message never names the detector or its ledger. Note the
  guard keys on those markers, NOT on "is this documentation": prose that
  discusses budget exhaustion without naming the detector is still matched
  by design. Caught live while reading this release's own changelog entry.
- **Two handlers declared acceptance-test patterns they could no longer
  produce.** `quarantine_artefact_read_guard` and `sensitive_content` render
  their deny reason through `RuleFormatter`, so it opens
  `BLOCKED [R-<RULE-ID>]:`, but their `get_acceptance_tests()` still declared
  the pre-`RuleFormatter` headers `QUARANTINE ARTEFACT READ-BOUNDARY` and
  `SENSITIVE CONTENT BLOCKED`. A pattern the handler cannot emit makes the
  release acceptance gate unpassable for a handler that is behaving
  correctly — it reports a release blocker that does not exist. Both now
  derive the expected header from the `RuleID`, so a future rule rename
  carries the pattern with it. The matching legacy strings in
  `block_report/fingerprints.py` are deliberately unchanged:
  `attribute_deny()` resolves by rule ID first and consults that table only
  as a fallback for historical transcript text, where the old header is
  exactly what was written. Found live by this release's acceptance run.

## [3.59.0] - 2026-09-01

### Added

- **Subagent file-based report handoff (Plan 00307).** A live reproduction
  proved the harness silently elides the MIDDLE of an oversized subagent
  final message (both start/end sentinels survive, so a coordinator can
  receive what looks like a complete report while content is missing). Two
  new handlers enforce the fix: `dispatch_declaration` (PreToolUse on
  `Task`, advisory by default, opt-in `strict` mode) injects a file-handoff
  contract when a dispatch prompt names neither a plan folder nor an
  explicit non-plan-work destination; `subagent_report_size_blocker`
  (SubagentStop — the first handler back on this event since Plan 00237)
  denies a stop whose `last_assistant_message` exceeds a configurable
  character threshold (default 4,000) and prescribes a concrete,
  always-writable fallback path. Both ship enabled by default. New
  `subagent-reports/{yymmdd}-{agent-name}-{model}.md` convention documented
  in `PlanWorkflow.md`/`DirectoryRoles.md` and recognised by plan QA.
- **Per-language `lint_on_edit` extended-lint timeouts (Plan 00309).** The
  previously hardcoded 15-second budget for slower linters (e.g. cold
  `phpstan` runs) is now configurable per language, fixing a field report of
  silently-allowed timeouts on first-run static analysis.
- **`/optimise` formalised as the post-upgrade config-optimisation step,
  autorun after upgrade (Plan 00308).** A new `config_optimisation_reminder`
  advisory prompts running `/optimise` after an upgrade instead of relying
  on a repeated manual reminder.
- **Plan README age-out (Plan 00310).** The main plan index now retains only
  the 30 highest-numbered completed rows; older rows move verbatim into
  `CLAUDE/Plan/Completed/README.md`, keeping the index under its
  navigability size ceiling as the completed-plan count grows.

### Fixed

- **Subagent-dispatch handlers now match the `Agent` tool name.**
  Current Claude Code builds (>= 2.1.x) dispatch subagents under
  `tool_name: "Agent"` rather than the legacy `"Task"`, which left
  `dispatch_declaration` and `agent_isolation_advisor` silently inert —
  found live by this release's acceptance run. Both handlers now match
  either name via the shared `SUBAGENT_DISPATCH_TOOL_NAMES` constant.
- **`secret_file_guard` Bash-mention false positive and hygiene fixes
  (Plan 00306).** `git rm --cached` on a protected path is now exempted
  from the Bash-mention block; registry roots are iterated for secret
  redaction status; dead code and POSIX bracket-handling bugs fixed.
- **Venv resolver cross-view reuse (Plan 00313).** A host-level Claude Code
  invocation in a repo folder also mounted by the ccy container could reuse
  the container-built venv — its editable-install `.pth` pointing at a path
  that does not exist on the host, leaving the daemon unimportable. The
  resolver's metadata step (lock_hash alone, identical across host/container
  views of the same repo) and scan fallback (first executable `venv-*`,
  regardless of embedded project-root slug) both defeated the
  `project_path_slug()` disambiguation the venv naming scheme already
  carries. A slug-carrying venv (`venv-<slug>-py{MM}-{hex}[-<hostname>]`) is
  now eligible for resolution only when its slug matches the current root's
  slug; legacy un-slugged names are unaffected. Diagnostics now name the
  skip reason.

### Changed

- **Vendored Claude Code hooks contract refreshed to v2.1.252.** Updates the
  `contracts/claude-code-hooks/` snapshot the daemon validates hook payloads
  against, including the `SubagentStop` schema fields
  (`last_assistant_message`, `agent_id`, `agent_type`, `agent_transcript_path`)
  consumed by the new `subagent_report_size_blocker` handler above.

## [3.58.1] - 2026-09-01

### Fixed

- **`npm_command` / `validate_eslint_on_write` now probe `package.json` at
  the pinned workspace root (Plan 00305 Task 1.1).** Previously the probe
  fell back to the bare `ProjectContext` default, which could resolve the
  wrong root in multi-workspace setups; the handlers now accept an explicit
  `project_root` and the CLI no longer patches `ProjectContext` process-wide.
- **`secret_file_guard` false positive on incomplete bracket expressions
  (Plan 00305).** Content containing an incomplete bracket expression — e.g.
  the Python list literal `[pass_result, fail_result]` — was matching
  protected-path globs such as `*vault_pass*` and denying legitimate edits.
  Glob-shape detection now requires a complete bracket expression before
  treating a span as glob-like.
- **`pipe_blocker` producer attribution for quoted-argument pipes
  (Plan 00305).** A pipe inside a quoted argument (e.g.
  `[[ "python -m pytest ... | tail -5" ]]`) is now attributed to its real
  producer, with a runnable remediation, instead of a misleading command
  name.
- **Security observability: absolute `secret_word_list_path` now visible on
  status (Plan 00305).** An absolute `secret_word_list_path` previously
  disabled secret-term blocking silently, with only a log warning; it now
  also surfaces as a degraded-status line on `hooks-daemon status`/`check`.

### Changed

- **`{REPO_ROOT}` misplacement is a named config validation error
  (Plan 00305).** A misplaced `{REPO_ROOT}` token in a plugin or
  project-handler path now fails config validation with a clear, named
  error instead of a startup traceback.

## [3.58.0] - 2026-09-01

### Added

- **Declared-not-inferred project boundaries via top-level `projects:` config
  (Plan 00296).** A new shared `Workspace.for_path` resolver (manifest
  walk-up + git-root fallback) and a `projects:` config block let a monorepo
  declare each sub-project's root explicitly; a repository with no `projects:`
  block behaves exactly as before (single root project, byte-identical
  behaviour). `markdown_organization`, `tdd_enforcement`'s `test_path_map`,
  `npm_command`, `lint_on_edit` and `eslint` all resolve against the declared
  workspace first. A new SessionStart `monorepo_detector` advisory flags a
  likely-monorepo layout with no `projects:` declared (advises, never
  decides), and `hooks-daemon check` surfaces downgraded enforcement status
  when workspace resolution degrades.
- **Per-project `layout:` blocks (Plan 00300/00301, owner ruling).** A
  declared `projects:` entry may now carry its own `layout:` block (same
  shape as the top-level `layout:`) governing only that project's own
  source/test/config/vendor directory names, resolved via
  `ProjectRegistry.layout_for(path)`; DRY aggregation helpers
  (`iter_layouts()`/`all_source_dirs()`) serve handlers needing the union
  across every project. A project with no `layout:` of its own uses built-in
  defaults and never inherits the root project's layout.
- **REPO vs PROJECT handler `workspace_scope` taxonomy (Plan 00301).** Every
  handler now declares whether it operates repo-wide or per-declared-project,
  clarifying `worktree_file_copy` aggregation and other handlers that must
  see every project at once versus those scoped to the file's own workspace.
- **Zero-absolute-paths-in-config enforcement + `{REPO_ROOT}` path token
  (Plans 00302, 00303, owner rulings).** `plan_workflow.directory`,
  `plan_workflow.workflow_docs`, and `documentation.trees.agent`/`human` now
  reuse `projects[].root`'s repository-relative validator and hard-error on
  an absolute value; `sensitive_content.options.secret_word_list_path`,
  `daemon.payload_capture.dir`, and
  `model_fallback_detector.options.snapshot_dir` fail open instead (log +
  fall back to default) on an absolute value, matching their existing
  fail-open contracts. The literal token `{REPO_ROOT}` is now accepted as
  portable notation for "the repository root" on any repository-relative
  path field, and expands against the project root at load time on the
  documented absolute-capable exemptions (`plugins.paths` /
  `plugins.plugins[].path`, `project_handlers.path`).
- **Degraded-mode safety net (Plan 00304).** `DestructiveGitHandler` now runs
  config-independently while the daemon is in degraded mode, so destructive
  `git reset --hard`/`clean -f`/etc. protection never silently lapses;
  degraded mode is now visible on `hooks-daemon status`, `hooks-daemon check`, and `config-validate` output via a shared DEGRADED banner and
  business-rule module.
- **Failsafe-cron blockage suppressor (Plan 00298).** A narrow
  "blocked-on-human-input" marker now suppresses recovery-cron ticks with
  zero model tokens spent — every tick against a session blocked only on
  human input was previously a guaranteed no-op turn. The suppression is
  fail-open everywhere: any doubt about the marker's validity resumes normal
  ticking rather than risking a stuck session.
- **Multi-plan combined goal rendering (Plan 00299).** The `/goal` supervisor
  signal now renders a ledger-authoritative combined view across every live
  plan instead of a single plan's goal, with a thrash guard against rapid
  goal churn across concurrent plans.
- **Supervisor DROP ANCHOR safety net (Plan 00297).** The ccy supervisor now
  read-back-verifies a "Fable model, at or below low effort" invariant on
  every escalation and forces it if drifted, treating a Fable-above-low state
  as an emergency; an owner-approved ESC interrupt now accompanies the DROP
  ANCHOR escalation itself.
- `php-qa-ci` canary workflow documentation for real-repo upgrade rehearsal
  (delete, reclone, upgrade — never commit or push against the canary).

### Changed

- Documented the `php-qa-ci` real-repo canary procedure and folded its
  findings into the fixes below.
- Removed the erroneous secondary publish-confirmation gate from the release
  process (owner ruling): `/release` is the sole authorisation, and the
  pipeline's blocking gates are the only gates — the `publish_authorised`
  flag, the stop-and-ask-before-tagging rule, and the corresponding
  `release_blocker` stand-down branch are gone; a legacy state file still
  carrying the field has it ignored.

### Fixed

- **Go error-hiding false positive**: the blank-identifier check denied
  `_, err := f()` (the form that CAPTURES the error) instead of the real
  error-hiding shape, a blank in the LAST tuple position (`result, _ :=`).
- **`quarantine_artefact_read_guard` false positive on unexpanded shell
  globs**: an ordinary `grep -c pattern docs/*.md` was denied even with no
  `*-opus-security-DETAIL*` artefact anywhere on disk, because the glob
  token fnmatched the seed literal's stem regardless of what actually
  existed on the filesystem. A new strict glob-expansion check
  (`find_protected_mention_strict`) requires a glob-shaped token to expand
  to a real matching file before it counts as a mention; `secret_file_guard`
  keeps its deliberately conservative heuristic-only behaviour unchanged.

### Removed

- **BREAKING**: `handlers.pre_tool_use.markdown_organization.options.monorepo_subproject_patterns`
  is removed outright (Plan 00300 hard cutover, owner ruling). Declared
  `projects:` config (Plan 00296) is now the only sub-project resolution
  mechanism — there is no fallback and no override. A **non-empty** pattern
  list is now a hard config-validation error at daemon startup, whose
  message prints the equivalent `projects:` block for every literal
  (non-wildcard) pattern; a `null`/empty/absent value (the shape an older
  daemon version's own default config template writes) is tolerated with an
  advisory log line only. See the [v3.57→v3.58 upgrade
  guide](CLAUDE/UPGRADES/v3/v3.57-to-v3.58/v3.57-to-v3.58.md).
- **BREAKING**: in a declared `projects:` monorepo, `tdd_enforcement`'s
  `test_path_map` no longer searches a second, repository-root-anchored
  candidate for a relative `test_dir` — it resolves against the source
  file's declared workspace only. Zero-config (no `projects:` declared)
  behaviour is unchanged, since the workspace IS the repository root.

## [3.57.0] - 2026-08-31

### Added

- **Two-tier progressive-disclosure `CLAUDE.md` injection (Plan 00116).** The
  injected handler-guidance block is now data-driven: a small set of
  frequently-triggered handlers (~46, migrated via a `Rule`/`DisclosureTracker`
  pair) get full promoted prose, every other enforced rule collapses into a
  compact ID/trigger/why/fix table, and purely advisory handlers collapse
  further into a one-line-each list — each pointing to
  `bin/hooks-daemon explain-rule <ID>` / `explain-handler <name>` for full
  detail on demand. Measured 63.6% shrink in the injected block versus the
  prior always-verbose form. New `bin/hooks-daemon block-report`,
  `explain-rule`, and `explain-handler` CLI commands, plus a
  `/hooks-daemon rule-explain` skill and `claude_md.promotion` config for
  tuning which handlers stay promoted. `DisclosureReset` PreCompact/
  SessionStart handlers keep the tracker's per-session promotion state
  correct across compaction and restarts.
- **Documentation-SSoT enforcement system (Plan 00284) — opt-in via
  `documentation.enabled`, ships false.** Three surfaces share one check
  catalogue against `CLAUDE/DocumentationStrategy.md`'s one-canonical-home-
  per-fact ruleset: a PreToolUse edit-time lint (`docs_qa_edit`), a
  git-commit gate (`docs_qa_commit_gate`), and a SessionStart drift sweep
  (`docs_qa_sweep`) — covering dead pointers, SSoT-quote drift, pointer-only
  rules-file shape, hand-edited generated docs, at-import census, module-doc
  budgets, and advisory duplicate-block detection. The `hooks-daemon docs-qa`
  CLI (`--sweep`/`--lint`/`--check-staged`) always works regardless of the
  switch. A companion opt-in `hooks-daemon-docs-qa` agent
  (`agents.docs_qa.enabled`) and `docs-qa` skill hunt the semantic drift the
  deterministic checks cannot see — conflicting truths, paraphrase
  duplicates, stale derived facts — and report findings without editing.
- **Project-layout config SSoT (Plan 00288).** New top-level `layout` config
  block (`source_dirs`, `test_dirs`, `config_dirs`, `vendor_dirs`,
  `mode: additive|replace`) composed by a new `ProjectLayout` runtime facade
  with the existing `documentation.trees`/`plan_workflow.directory` config
  homes into one handler-facing API, adopted by `markdown_organization`,
  `goal_injection`, `recovery_cron_advisor`, `plan_workflow`,
  `plan_number_helper`, `worktree_file_copy`, `same_commit_plan_doc`,
  `path_existence`, `tdd_enforcement`, and `british_english` in place of each
  handler's own hardcoded literal. Five previously-independent
  vendored/build-directory name sets are unified onto one reviewed
  `CORE_VENDORED_BUILD_DIR_NAMES` constant, and `validate_eslint_on_write`'s
  unsafe bare-substring skip matcher is replaced with the same slash-bounded
  containment matcher `strategies.lint.common` already used. On the first
  restart after upgrading, 7 new `.claude/rules/` directory-role pointer
  files are deployed (source/test/doc-tree/skills/agents/plan-directory),
  each scoped to the project's own configured layout and left alone forever
  once hand-edited.
- **Opt-in Rust socket relay transport + safe toggle (Plans 00290, 00294) —
  ships off (`daemon.transport.relay_enabled: false`).** A std-only static
  Rust relay binary (`relay/hooks_relay.rs`, zero crates, `rustc`-only build)
  execs directly against a per-event Unix socket as a faster alternative to
  the permanent bash+python3 transport, falling back to it on any failure.
  `daemon.transport` governs the fallback ladder (relay binary → `nc -U` →
  bash+python3) and provisioning (`relay_source: build|download`, a
  sha256-digest-verified GitHub release asset for `download`). New
  `bin/hooks-daemon transport on|off|status` performs config flip →
  forwarder regeneration → daemon restart → verification (real socket
  payload shapes per event type) as one command, auto-reverting end-to-end
  on any verification failure.
- **Tool inventory/disable story (Plan 00293).** New top-level `tool_policy`
  config block (`never_want`, `low_use_max_calls`) and `bin/hooks-daemon tool-report` CLI, which scans a project's session transcripts (tool names
  and counts only, never content) and ranks tools into never-want/
  never-used/low-use/keep tiers. `artifact_publish_blocker` gained an opt-in
  `source_disable` option that keeps a project's `.claude/settings.json` at
  `"enableArtifact": false` (additive, idempotent, one-shot-backed) to strip
  the Artifact tool's schema from new sessions entirely, and a new opt-in
  `tool_disable_advisor` SessionStart handler checks declared
  `tool_policy.never_want` tools against project settings and names the
  exact missing change.
- **Standing-authorisation cadence tunables + supervisor-typed channel (Plan
  00283).** `standing_authorisations` no longer injects its short-form
  reminder on every prompt: it delivers the full text once per session, then
  reinforces only on whichever comes first of `prompt_interval` (default 5
  human prompts) or `interval_minutes` (default 15) since the last delivery,
  ignoring automated turns (cron ticks, goal-injection lines) entirely. New
  opt-in `supervisor_channel_enabled` (ships false) routes a due
  reinforcement through the ccy PTY supervisor as a real user-role typed
  line (via a `<session>.standing-auth-intent` signal, fail-closed against
  forged signals) instead of folded hook-additional-context, when a
  supervisor is armed and live for the project — failing open to the
  existing channel on any failure or when disabled.
- **`archived-status-coherence` plan-QA check (Plan 00286)** — block severity
  at the commit stage, enabled by default with plan QA. Reads the *staged*
  blob rather than the worktree, catching a `git mv` of a plan into an
  archive directory whose terminal status header was fixed on disk but never
  re-`git add`ed.
- **`documentation.qa.scope_exclude_globs` (Plan 00289)** — new option,
  default `[]`, excluding matched files from the documentation corpus
  entirely (not merely capped at ADVISE severity like
  `grandfather_allowlist`), for frozen historical records such as versioned
  upgrade guides.

### Changed

- **CLAUDE.md advisory-tier handlers now collapse to one line each** (Plan
  00116\) — see Added, above.
- **`standing_authorisations`'s injection cadence changed from every prompt
  to bounded reinforcement** (Plan 00283) — see Added, above; the old
  every-prompt behaviour is intentionally gone.
- **Vendored/build-directory exclusion sets unified across five consumers**
  (Plan 00288) — see Added, above. No behaviour change for this repository;
  a client project with a `.next/`, `third_party/`, `.build/`, `venv/` or
  `coverage/` directory now has it consistently skipped everywhere it
  previously was skipped only in some places.

### Fixed

- **Legacy bash+python3 transport failed with `ENXIO` on `/dev/stdin` under
  real hook events (Plan 00290 follow-up, 810ab582).**
- **Per-event socket listener registration used the wrong wire name,
  silently breaking the status line (Plan 00290 follow-up, f19b772f).**
- **Relay guard path leak and deep-client-path socket-dir event drop (Plan
  00290 pre-release punch list findings F1-F4).**
- **`skill-bootstrap` resolved a sibling source tree's venv instead of its
  own (Plan 00285).**
- **Quarantine guard produced a false positive on an unexpanded glob (Plan
  00278 follow-up, 2644764a).**
- **`validate_eslint_on_write`'s skip-path matcher used unsafe bare-substring
  containment** (Plan 00288) — see Added, above; fixed as a precondition of
  the vendored-directory-set unification.

## [3.56.0] - 2026-08-27

### Added

- **`secret_file_hygiene_checker` (Plan 00272 Task 6.1) — enabled by
  default.** New SessionStart advisory: for every path matching the effective
  `secret_file_guard` globs that exists on disk, advises (never blocks) when
  it is not gitignored, is git-tracked, or is group/world-readable. Enumerates
  via `git ls-files` (three cheap index reads, no filesystem walk) and
  `stat()` only — contents are never opened. This is the SessionStart half of
  the permissions/ownership hygiene `secret-meta` already reports on demand
  for a single path.
- **`downgrade_indicator` (Plan 00278) — new status-line handler, enabled by
  default.** Surfaces a silent model-family downgrade (Anthropic's safety
  classifier substituting the session model, e.g. `fable` → `opus`, with
  `scope: session`) on every render of the status line, self-detected purely
  from the model id Claude Code reports — no dependency on the ccy
  supervisor. Tracks a per-session high-water model-family rank and appends a
  `↓N↑M` episode counter, so a session stuck flip-flopping between downgrade
  and recovery is visible at a glance.
- **`model_fallback_detector` (Plan 00278) — ships disabled, opt-in.** New
  SessionStart advisory that scans the session transcript for the platform's
  own `model_refusal_fallback` record and distinguishes an ACTIVE fallback
  (no later turn returned to the original model) from one that has already
  RECOVERED. Dedupe state now persists to disk across daemon restarts. Ships
  off because the continuous "am I downgraded?" signal is better served by
  `downgrade_indicator` above; this detector's unique value is a
  secret-redacted diagnostic snapshot for tuning a project's flaggable-work
  delegation config.
- **`flaggable_work_advisor` (Plan 00278) — ships disabled, opt-in.** New
  PreToolUse advisory that reminds an agent to delegate safeguard-flaggable
  work (matching configured path globs or topic terms) to a quarantine
  subagent *before* opening the content, rather than after.
- **`flaggable_content_channel_guard` (Plan 00278) — ships disabled,
  opt-in.** New PreToolUse blocking handler that denies content-revealing
  git/grep shapes (`git diff`, `git show`, `git log -p`, `grep`/`rg`/…) over
  configured flaggable paths — closing the one contamination channel
  `flaggable_work_advisor` can only advise about. No escape hatch.
- **`quarantine_artefact_read_guard` (Plan 00278) — ships disabled,
  pre-seeded, opt-in.** New PreToolUse blocking handler enforcing the
  two-file quarantine-agent artefact contract: denies reading a
  `*-opus-security-DETAIL*` artefact back into the coordinator's context by
  any route (`Read`, `Grep`, `cat`, `head`, an interpreter one-liner, …),
  while writing/creating the artefact and the subagent's own git cycle stay
  unaffected. No escape hatch.
- **Supervisor effort-restore-on-downgrade (Plan 00278).** The ccy PTY
  supervisor now detects a model-family downgrade across ticks and injects a
  coupled `/effort xhigh` correction (skipped when already `xhigh`/`max`),
  with a confirming Enter matching the existing `/model` injection, and a
  visible audit-trail chat message after every silent `/model`/`/effort`
  injection so the correction is never invisible.
- **Flip-flop flag-cleaning `/compact` (Plan 00281) — opt-in via
  `CCY_FLAG_COMPACT=1`, ships off.** When a session's downgrade recurs (an
  open episode plus at least one prior auto-restore), the ccy supervisor
  fires one armed `/compact` instructing Claude to summarise the sensitive
  material at a high level, so the compacted context stops re-tripping the
  safety classifier and the effort/model restore actually sticks. Capped per
  process with a flip-flop backoff; audit-trailed like every other injection.
- **Generic agent-install subsystem + `hooks-daemon agents` CLI (Plan
  00279).** Agent deployment is now a first-class, versioned subsystem
  (`install/agent_assets.py`): a registry of daemon-shipped agents, a
  version/md5 ledger across every shipped revision, absent/current/outdated/
  customised classification, and a deploy/remove engine that never clobbers a
  customised copy. `hooks-daemon agents list|status|install|remove` inspects
  and manages deployment state. The existing `hooks-daemon-plan-dedupe-scout`
  agent is migrated onto the subsystem (historic md5s harvested from git
  history so existing pristine installs stay upgradeable). The first new
  payload is `hooks-daemon-opus-security`, a quarantine-executor sub-agent
  for safeguard-flaggable security work, gated on
  `agents.opus_security.enabled` (ships false, opt-in) — the daemon deploys
  and refreshes it on start and via `hooks-daemon agents install`, and never
  deletes it itself.

### Changed

- **`skill_opportunity_detector` no longer shells out to a model (Plan
  00274).** `bin/hooks-daemon skill-scan` now embeds the judging rubric
  directly in its report, and an in-session subagent dispatched at the report
  appends the judgement — replacing the previous bounded headless
  `claude -p --model haiku` call. No CLI authentication is needed for the
  scan any more.

### Removed

- **`handlers.session_start.skill_opportunity_detector.options.model`** —
  the model shell-out it configured no longer exists (see Changed, above);
  the option is now silently ignored. Non-breaking: delete the line, there is
  nothing else to migrate.

### Fixed

- **`secret_file_guard` closed a glob-truncation leak, then a false-positive
  its own fix introduced (Plan 00272).** A trailing- or leading-wildcard
  truncation of a protected filename (e.g. a vault-password file cut
  mid-name) could slip past the token heuristic and leak the file; a
  bidirectional literal-edge overlap check closes it. The first cut of that
  check then over-blocked ordinary commands sharing an unrelated 2+ character
  boundary with a protected stem (a `grep` regex starting `ass...` denied
  against a stem ending in those letters); fixed by gating each overlap
  direction on the token actually carrying a wildcard at that edge.
- **A protected path's content could still reach a capture file or a lint
  diagnostic (Plan 00272 Task 4.5).** `payload_capture` now excludes the
  whole event when hook input names or Bash-mentions a protected path, and
  `lint_on_edit`/`staged_lint_gate` skip a protected path before running any
  lint command, so a syntax-error diagnostic can never quote a protected
  file's source line.
- **`lsp_enforcement`'s `block_once` mode is now scoped per session (Plan
  00277)** — previously a block recorded against one session could suppress
  the advisory in another. `HandlerDecisionRecord` now carries `session_id`
  and decision counting can be filtered by it.
- **`generate-docs` and `generate-playbook` crashed on a handler config with
  an empty/omitted `priority` key** (`'<' not supported between instances of 'NoneType' and 'int'`) (Plan 00282) — `config.handlers.model_dump()`
  materialises an unset `priority` as an explicit `None`, which reached the
  sort comparison unguarded. A shared `resolve_priority()` helper now backs
  both generators and the pre-existing runtime dispatch guard.
- **A goal-injected plan had no sanctioned way to stop on a total block.**
  The built-in work-until-complete `/goal` line named only "until
  completion", so a plan blocked solely on human input had no satisfiable
  answer to the Stop-hook challenge and looped. The line now names two
  terminal conditions — complete, or totally blocked — so stating the
  blocker is a valid stop.
- **The `hooks-daemon-opus-security` agent's own frontmatter description was
  contaminating the calling agent's context** with the enumerated trigger
  vocabulary it exists to keep out of that context; rewritten in neutral
  operational language (template v1.1.0) that still routes correctly.
- **`hooks-daemon agents` printed customisation/removal warnings twice** —
  once via logging, once via a duplicate CLI print.
- **`model_fallback_detector`'s dedupe state now survives a daemon
  restart** — previously a restart re-advised every historical fallback
  record and re-wrote its diagnostic snapshot on every restart.

### No breaking changes

No handler was removed or renamed, and no `@abstractmethod` was added to the
`Handler` base class. Every new handler in this release ships either
enabled-and-silent-until-triggered (`secret_file_hygiene_checker`,
`downgrade_indicator`) or fully opt-in and disabled by default
(`model_fallback_detector`, `flaggable_work_advisor`,
`flaggable_content_channel_guard`, `quarantine_artefact_read_guard`,
`agents.opus_security.enabled`). The one item under Removed above is a
config option whose backing feature no longer exists (see Changed, above) —
it is silently ignored, not rejected, so no project's config will fail to
load.

## [3.55.0] - 2026-08-26

### Added

- **`github_auto_close_keywords` (Plan 00275) — enabled by default.** A new
  PreToolUse safety handler that denies `git commit` (and `git merge -m` /
  `git tag -m`, plus `gh pr create`/`gh pr edit` bodies) whose message contains
  a GitHub closing keyword followed by an issue reference — `Fixes #NNN`,
  `closes owner/repo#NNN`, `Resolved GH-NNN`. These auto-close the
  referenced issue/PR the moment the commit reaches the default branch, with
  no repository-side switch to disable it, and agents write such messages
  routinely without realising the side effect. There is deliberately **no
  escape hatch**: a project that genuinely wants auto-close commits as part of
  its workflow disables the handler outright
  (`handlers.pre_tool_use.github_auto_close_keywords.enabled: false`) rather
  than being offered a self-declared bypass.
- **`secret_file_guard` (Plan 00272) — enabled by default.** A terminal
  PreToolUse handler that denies `Read`, `Write`, `Edit`, `NotebookEdit`,
  `Grep`, and any `Bash` command mentioning a configured secret file
  (default globs: `*.secret*`, `.vault-pass*`, `*.vault-password`,
  `*vault_pass*`, `id_rsa`, `id_ed25519`) — so its CONTENTS can never enter
  context via any route the daemon can see, including interpreter one-liners,
  `cp`/`mv` relocation, command substitution, and sourcing. There is no
  escape hatch and no self-declared-intent override; only a human editing
  `.claude/hooks-daemon.yaml` can lift it. A new `secret-meta` CLI helper
  exposes safe, non-secret metadata (a keyed HMAC digest, a bucketed size)
  for tooling that needs to reason about a protected file without reading it.
- **`skill_opportunity_detector` (Plan 00274) — ships disabled, opt-in.** A
  SessionStart advisory that, at most once per `check_interval_days` (default
  7), suggests a `bin/hooks-daemon skill-scan` when it is probably time to
  create a new skill. The CLI mines this machine's own Claude Code session
  transcripts for repeated near-identical requests and recurring points of
  confusion (two-layer noise filter, token-set Jaccard clustering,
  normalisation placeholders, secret-word-list redaction), sends one bounded
  headless `claude -p --model haiku` call (CLI auth only — no API key in
  v1), and writes a report to `untracked/reports/`. Report-only: no skill is
  ever auto-created, and every failure mode (no CLI, no auth, offline,
  timeout, garbage output) is fail-open. `--dry-run` shows exactly what would
  be sent to the model. Recommended for development-heavy projects; enabling
  it is an explicit opt-in to transcript mining.
- **`goal_injection` (Plan 00269) — new handler, ships DISABLED, opt-in
  twice over.** A PostToolUse advisory that, when a `PLAN.md` flips to
  `**Status**: In Progress`, writes a `<session>.goal-intent` signal that the
  ccy PTY supervisor — if armed and watching — consumes to type a
  machine-marked `/goal` message into the foreground chat, giving Claude
  Code's new `/goal` slash command a plan-aware trigger. Enabling it requires
  two separate opt-ins: the handler itself, and an armed ccy supervisor to
  actually act on the signal. A new `hooks-daemon inject-goal NNNNN` CLI
  subcommand is the manual fallback/debug tool for firing a goal signal
  directly (requires `CLAUDE_CODE_SESSION_ID` in the environment).
- **Goal-stack concurrent tracking (Plan 00276) — refines `goal_injection`
  above.** Claude Code's `/goal` system holds exactly one session-scoped
  Stop-hook condition, so a second plan starting would silently clobber the
  first plan's goal with no record that anything was displaced. `goal_injection`
  now maintains a goal ledger and advises when an injection is about to
  displace a still-live goal, and `auto_continue_stop` defends any live
  ledgered goal at Stop time.
- **`verification_result_gate` (Plan 00268) — warn-first, opt-in to block.**
  Flags a Bash invocation that runs a verifier (`ansible-lint`, `shellcheck`,
  `pytest`, `ruff`, `mypy`, `yamllint`, `go vet`, `bash -n`, `php -l`,
  `golangci-lint`, `npm test`, `ansible-playbook --syntax-check`, …) followed
  by a mutator (`git add`/`commit`/`push`/`tag`, `gh pr create`, a real
  `ansible-playbook` run) in the same invocation with nothing consuming the
  verifier's exit status — including across a newline, not just `;`. Prompted
  by a client field report where an `ansible-lint` failure was printed,
  diagnosed correctly, and ignored by the commit that followed on the next
  line. Set `mode: block` to deny instead of advise.
- **Ansible YAML lint tier (Plan 00268).** `lint_on_edit` now covers Ansible
  playbook and role task files (identified by directory convention or a
  top-level `- hosts:`/`- import_playbook:` line): a cheap
  `ansible-playbook --syntax-check` tier catches a play that will not load,
  with a full `ansible-lint` extended tier. Everything else sharing the
  `.yml`/`.yaml` extension — CI workflows, `docker-compose*`, inventories,
  vault files — is left untouched.
- **`staged_lint_gate` (Plan 00268 Phase 3) — warn-first.** Runs the same
  cheap syntax check `lint_on_edit` uses across every staged file at
  `git commit` time (bounded to `max_files`, default 20), catching a file
  that reached the index by a route other than `Write`/`Edit` — `git add` of
  something written earlier, a merge, pre-existing changes — and so was never
  linted before landing.
- **`contract_staleness` (Plan 00271) — SessionStart advisory.** Advises a
  vendored-contract refresh when the running Claude Code version has moved on
  from the one the daemon's hooks-contract fixtures were captured against.
- **Hook contract alignment (Plan 00271).** An audit against the raw Claude
  Code hooks documentation found 21 drifts between the daemon's internal
  model of the contract and the real one. `PermissionRequest` and
  `UserPromptSubmit` move to the documented blocking tier; `PreToolUse` gains
  expressible `Decision.DEFER` and `updatedInput`; `PermissionRequest` deny
  reasons now route through the documented `decision.message` channel;
  `SessionStart` context is emitted on the documented
  `hookSpecificOutput.additionalContext` channel; documented block
  serialisation is added for wired-extra events and `PreCompact`.
- **Static type-safe handler results (Plan 00265).** New per-event abstract
  handler bases (`PreToolUseHandlerBase`, `SessionStartHandlerBase`, …) narrow
  `handle()`'s return type to exactly the decisions the event can express, so
  a handler returning an out-of-tier decision (e.g. `DENY` on `SessionStart`)
  is now a mypy error instead of a silently dropped refusal on the wire. All
  built-in handlers were reparented onto their event's base; a coverage test
  enforces this for every handler under `src/`. See the migration note below
  for project handlers.
- **`write_clobber_guard` (Plan 00261).** Denies a `Write` to an existing
  file that has not been read this session — `Write` replaces a file's entire
  contents, so an unread target cannot be safely overwritten and the loss
  could not even be reported afterwards. Restores the `Write` tool's own
  documented contract, which was found not to hold under `bypassPermissions`
  after a clobbering write destroyed a tracked file in this repository.
- **`artifact_publish_blocker` (Plan 00259) — enabled by default, no escape
  hatch.** Denies `Artifact` tool publishing by default; enumeration
  (`action: "list"`) is always allowed. Publishing takes content outside the
  repository to a page the repository can neither audit nor retract, and only
  a human editing config can lift the block.
- **Worktree seeding and config suggestions (Plan 00267).** A fresh git
  worktree previously started with none of a project's git-ignored local
  files, running the same session under silently different configuration.
  The daemon now seeds configured local files into a new worktree at
  creation, and `bin/hooks-daemon check-worktree-seed` suggests entries by
  scanning the repository for local files not yet covered.
- **Input-payload validation (Plan 00273).** A new `input-contract` QA check
  validates hook input payloads against a superset schema, closing the
  companion gap to the daemon's existing response-contract validation — a
  renamed or restructured input field previously surfaced only as handlers
  silently never matching.
- **`bash_safe_mode` (Plan 00270) — opt-in, ships disabled.** Requires a
  declared safety prelude (`set -e`/`set -o pipefail`, optionally `set -u`) on
  multi-statement Bash invocations, with an in-content escape hatch
  (`MUST_SKIP_SAFE_MODE_BECAUSE=`) for commands that must run every statement.
- **`hooks-daemon delete-branch` gains two more proof tiers extending Plan
  00249/00253's coverage (Plan 00257 follow-through)**: further hardening of
  the ancestry-proof path used before a force-style branch deletion.

### Changed

- **`sensitive_content`'s documented remediation is reversed.** It used to say
  that a block naming "entry N of M in the secret word list" should be
  resolved by OPENING the secret word list file to see what matched. Now that
  `secret_file_guard` (see Added, above) read-protects that same file, opening
  it is blocked — the remediation is to ask the user what entry N covers
  instead.
- Additive/replace config standard for handler list options documented in
  `CLAUDE/HANDLER_DEVELOPMENT.md`, formalising the pattern already used by
  several handlers' list-shaped options.
- A `commit-push-cadence` standing authorisation entry added to
  `standing_authorisations` (ships disabled, as all entries do).

### Removed

- **`HookInputField.TOOL_OUTPUT`** — a constant naming a field no real
  PostToolUse event ever carries (`POST_TOOL_USE_INPUT_SCHEMA` requires
  `tool_response` and explicitly rejects `tool_output`). Any handler that
  read it was always reading nothing, silently. Replaced by
  `HookInputField.TOOL_RESPONSE`, which names the field events actually
  carry. See `CLAUDE/UPGRADES/v3/v3.54.0-to-v3.55.0/post-upgrade-tasks/` for
  the project-handler migration note (severity: optional — the removal
  converts a silent misread into a loud failure).

### Fixed

- **Five blocking handlers advertised themselves as advisory** in resident
  guidance — corrected so `CLAUDE.md` accurately states which handlers can
  deny a tool call.
- **A Bash write side-door across the 21 Write/Edit-keyed handlers (Plan
  00260).** Content-guard handlers keyed on the `Write`/`Edit` tools missed
  files authored via Bash redirects, `tee`, and heredocs. `lint_on_edit` and
  the stream-editor (`sed_blocker`) guidance now correctly describe and, where
  applicable, cover the Bash-authored write surface; a shared write-target
  accessor is used by every caller that needs to know what a Bash command
  actually writes.
- **A Bash tokeniser phantom-target bug (Plan 00263).** `get_bash_write_targets`
  used non-POSIX `shlex`, which does not process backslash escapes — so an
  escaped double-quote inside a quoted argument prematurely terminated the
  quote and caused everything after it to be misread as live shell, including
  redirects that were only ever data. Fixed with a differential test against
  a real shell.
- **QA runs were not isolated from each other (Plan 00262).** A second
  concurrent `llm_qa.py`/`run_all.sh` run contended over the same coverage
  file and test tree, so either run's verdict could be wrong in either
  direction. QA runs are now serialised.
- **The duplicate-registration check was blind to actual duplicates** and
  the plan-QA "index-no-log" rule and `doc_truth` worktree-scope handling
  were both corrected.
- **A client hanging up was reported as a daemon error, with two
  tracebacks.**
- Several handler-response contract gaps closed as part of Plan 00265's
  static-typing work: a refusal an event cannot carry no longer vanishes
  without a trace, a `PermissionRequest` refusal now explains itself, the
  safety substitute path no longer risked crashing the serialiser itself, and
  the constants module no longer published a PostToolUse field name that is
  always absent.

### No breaking changes

No handler was removed or renamed, and no `@abstractmethod` was added to the
`Handler` base class (`core/handler.py`) — the new per-event tier bases added
in Plan 00265 (`core/handler_bases.py`) are additive, opt-in-by-inheritance
classes, not a change to the existing ABC. Existing project handlers continue
to work unmodified; migrating onto the new tier bases is recommended but not
required. The one item under Removed above (`HookInputField.TOOL_OUTPUT`) is
not treated as breaking: the field it named was never present on any real
event, so every reader of it was already reading nothing — see the
`optional`-severity post-upgrade task for the (rare) project-handler case
this could apply to.

## [3.54.0] - 2026-08-18

### Added

- **`tdd_enforcement` can be told where a project's tests actually live, and
  both it and `lint_on_edit` can exempt paths (Plan 00251).** Three new
  options, all opt-in with no default behaviour change. Reported from a client
  monorepo whose PHPStan rules under a QA-tooling directory are correctly
  classified production source, but whose test root is a flat PSR-4 namespace
  with no `src/` segment — so both mirror resolvers and the lowercase-`tests/`
  fallback missed it, the deny message listed three locations none of which was
  real, and no amount of moving the test could satisfy the gate.
  `handlers.pre_tool_use.tdd_enforcement.options.test_path_map` takes
  `{source_glob, test_dir}` entries; `test_dir` is project-root-relative (or
  absolute) and **flat** — the computed filename is placed directly in it, not
  mirrored under it. Declared candidates are searched first and are
  deliberately **not** gated by `test_locations`, so a project setting
  `test_locations: ["collocated"]` cannot silently lose its own declared root.
  A malformed entry is logged and skipped rather than raised, so one bad line
  cannot disable TDD enforcement wholesale.
  `handlers.pre_tool_use.tdd_enforcement.options.exclude_paths` and
  `handlers.post_tool_use.lint_on_edit.options.exclude_paths` complete the
  follow-up Plan 00150 recorded in its own Non-Goals: until now
  `tdd_enforcement` was the only blocking path-based handler with no
  configuration that could exempt a path, and `lint_on_edit` DENIES on lint
  failure, so a generated or vendored file that cannot pass the project's
  linter was unwritable with no escape in any config file. Prefer
  `test_path_map` over excluding — it keeps the gate on and only tells it where
  to look.
- **Two more proof tiers for `hooks-daemon delete-branch` (Plans 00249,
  00253).** `merged-unpushed` and `merged-not-in-head` join `merged`,
  `patch-equivalent`, `content-preserved` and `unproven`. Both carry the
  *identical* ancestry proof to `merged` — every commit reachable from the
  protected ref — and exist because `git branch -d` does not measure a branch
  against `main`: with an upstream it measures against that, and with none it
  measures against the checked-out `HEAD`. See Fixed below for what that broke.
- **A repo-hygiene rule for released upgrade manifests (Plan 00256).**
  A `config-changes` manifest is drafted under `UNRELEASED/` with
  `date: "UNRELEASED"` — honest, because the release date does not exist yet —
  and moved into the live directory at release time. Nothing instructed anyone
  to replace the placeholder, and nothing reads the field at runtime, so four
  shipped manifests carried it and no behaviour ever revealed the fact. The new
  `unreleased-manifest-date` rule in `scripts/qa/check_repo_hygiene.py` matches
  the schema's declared contract (an ISO 8601 date) rather than the one word
  observed, so another placeholder cannot ship the same defect; the staged copy
  stays exempt by location. All four historical manifests are corrected.

### Fixed

- **The daemon no longer silently discards a concurrent `CLAUDE.md` edit.**
  Observed in this repository: `CLAUDE.md` was written byte-identical to a
  snapshot taken three minutes earlier, discarding a line added in between —
  a line **outside** the generated block, which a block update has no business
  touching. `_is_user_content_preserved` could never catch this: it compares
  the injector's snapshot against an updated value derived from that same
  snapshot, validating the transformation while staying structurally blind to
  the file moving underneath. The defect is the whole-file read-modify-write.
  `ClaudeMdInjector` now re-reads immediately before writing and, when the
  content has changed, recomputes the block replacement against what is on
  disk now, leaving every byte outside the block untouched; after three
  unreconcilable attempts it **declines** to write, because a stale generated
  block is recoverable on the next restart and a discarded edit is not.
  `markdown_table_formatter` had the same shape and now re-reads before its
  write, skipping the rewrite rather than reverting newer content.
- **The daemon no longer takes the git index lock it does not need (Plan
  00246).** `git status` refreshes and **rewrites** `.git/index`, so three
  daemon paths contended with the agent for the lock in the user's own working
  tree: `git_context_injector` (every user prompt), the `git_branch` status-line
  handler (every status refresh), and `core/claude_md_injector.py` (every daemon
  start). All git spawns now route through a single `run_git` in
  `utils/git_repo.py`, which sets `GIT_OPTIONAL_LOCKS=0` and always carries a
  timeout. The `CLAUDE.md` auto-commit stages with `git add` only when the file
  is untracked — one lock instead of two in the normal tracked case — and lock
  contention is logged at WARNING with git's own stderr instead of debug. An
  AST guard now covers all of `src/`, closing the 24 direct git spawns across
  12 files that previously bypassed the facade — and a 25th, in
  `plan_qa/gitfacts.py`, which the guard could not initially see because its
  argv began with a module constant (`[_GIT_BINARY, "-C", …]`) rather than a
  bare `"git"` literal. That one mattered most: it ran `git diff --cached` from
  the **commit gate**, taking the index lock at the moment the agent needed it
  for the commit being gated. The guard now resolves module-level string
  constants, which is reading rather than guessing, so the shape cannot hide
  again.
- **`delete-branch` no longer force-deletes an unmerged branch when a tag
  shares the protected ref's name (Plan 00257).** A bare refname is ambiguous:
  git resolves `refs/tags/main` ahead of `refs/heads/main` and warns only on
  stderr, which the engine discarded. Every proof in `branch_safety` was
  measured against that unqualified name, so a repository holding a tag called
  `main` had the whole engine prove a property of the **tag** and then act on
  the **branch**. Reproduced end to end: a branch holding the only copy of a
  file was classified `merged-not-in-head` and deleted, and `--dry-run` agreed,
  so the human preview endorsed it. The mis-verdict itself was not new — but
  until this release it produced tier `merged`, which delegates to
  `git branch -d`, and git's own ancestry check refused. The new
  `merged-unpushed` and `merged-not-in-head` tiers return `--force` precisely
  to bypass that refusal, so **this release removed the backstop that had been
  containing the bug**. `classify_branch` now resolves the base once through
  `show-ref --verify`, mirroring `git_sync._merged_base_ref`, and falls back to
  the value as given so a legitimate `--protected-ref origin/main`, a sha or
  `HEAD~3` still works. The reproduction now reports `unproven`, refuses, and
  names the file whose content exists nowhere else.
- **`delete-branch` crashed on a branch merged into `main` but ahead of its own
  upstream (Plan 00249).** Reported from a client repo against v3.53.1: the
  command died with a raw traceback, and `--dry-run` reported "merged — nothing
  can be lost" while the real run deleted nothing. `classify_branch` proves
  ancestry to the protected ref (recoverability); `git branch -d` enforces
  merged-into-its-upstream (publication). Two different predicates, so the two
  halves disagreed. Fixed with the distinct `merged-unpushed` tier rather than
  by widening `merged` to force-delete. Deletes now run with `check=False` and
  report git's own stderr, `delete_branches` pre-flights every branch before
  mutating any, and the orphaned recovery bundle is removed when nothing was
  deleted.
- **`delete-branch` inherited a 5-second hook budget and died on real repos
  (Plan 00248).** The `run_git` centralisation imposed `Timeout.GIT_CONTEXT` on
  `git bundle create` and two `rev-list --objects` walks, so the command raised
  a traceback instead of refusing. Object walks now use
  `Timeout.GIT_BRANCH_SAFETY` and the pack uses `Timeout.GIT_BUNDLE_CREATE`, and
  a git failure is reported as a refusal quoting git's stderr. The same plan
  fixed `run_git`'s "never raises" contract, which was false: `text=True`
  decodes strictly, so a single invalid byte raised an uncaught
  `UnicodeDecodeError` that could fail daemon startup through
  `claude_md_injector` → `DaemonController.initialise`. Now decodes with
  `errors="replace"`.
- **`delete-branch` now re-checks a tip it has already proved (Plan 00254).** A
  proof describes one commit; if a peer advances the branch between
  classification and deletion, the recovery bundle predates the new commit and
  does not cover it. The command refuses that branch and names both shas —
  re-run to reclassify against the current tip. The same plan fixed a
  same-named tag making the proof describe the wrong object entirely.
- **A same-named tag could flip a merged/not-merged verdict (Plan 00255).** A
  bare refname is ambiguous — git resolves `refs/tags/<name>` ahead of
  `refs/heads/<name>`, warning only on stderr. In `utils/git_sync.py` the
  gone-branch advisory named branches as `heads/<name>`, a string no git
  command accepts, so the `git branch -d` it offered could not work as typed;
  worse, the base of the merged comparison was also bare, so a tag named after
  the default branch made git answer about the tag and a branch holding unique
  commits was reported safe to delete. A semgrep rule now flags
  `%(refname:short)` in git format strings.
- **`recovery_cron_advisor` stacked a new hourly cron for every plan (Plan
  00247).** The creation advisory said "create a cron NOW" unconditionally, so
  a session touching several plans accumulated identical hourly crons — two
  were observed live, both firing at the same minute. Both that handler and
  `background_process_tracker`'s watchdog advisory are now CronList-first:
  reuse an existing cron, delete extras, create only when none exists. This
  enforces Plan 00139's Decision D2, which the handler's docstring already
  cited.
- **`RELEASES/v3.53.0.md` told every upgrading user to run a CLI subcommand
  that does not exist**, which argparse rejects with exit 2. Upgrading is
  reachable through the skill, so the words were right and only the form was
  wrong — which is why review passed it. A new `cli-subcommand-unknown` rule in
  `check_doc_truth.py` reads the live argparse registry by asking the CLI to
  render itself, and a `slash-command-in-shell-fence` rule enforces the new
  ```` ```claude-code ```` fence for chat invocations across 82 sites in 18
  files.
- **CI is green on Python 3.11, 3.12 and 3.13 again (Plan 00245)**, after 25+
  consecutive red runs caused by four defects each hidden behind the one
  before it. Repository infrastructure only — no handler, CLI or config change.

### Changed

- **`daemon.exclude_paths` now reaches two more handlers (Plan 00251).** The
  project-wide glob list is honoured by `tdd_enforcement` and `lint_on_edit` in
  addition to the content-scanning blockers that already read it. **A project
  that already sets this key gets new behaviour on upgrade with no config edit
  of its own**: paths excluded from content scanning now also skip the TDD gate
  and lint-on-write. For the usual contents of such a list — vendor, generated
  code, build output — that is the intended reading and needs no action. It is
  worth one look if any glob was added for a narrow reason. Recorded in
  `CLAUDE/UPGRADES/truth-changes/v3.54.0.yaml`.
- **The QA suite now runs the project handlers' own tests.**
  `scripts/qa/gate-scope.bash` excludes `.claude/project-handlers/` from mypy
  (mypy refuses a directory whose name contains a hyphen) and justified it by
  citing coverage elsewhere — but `testpaths = ["tests"]` meant neither
  `run_all.sh`, nor `llm_qa.py`, nor CI ever executed those tests, and
  `validate-project-handlers` proves only that the modules import. Both
  handlers there are `terminal=True` and both DENY. The new check invokes the
  production runner and conjoins exit code, zero failures **and** a positive
  test count, so an absent pytest or a collection error fails the gate rather
  than reporting a clean run.

## [3.53.1] - 2026-08-16

### Fixed

- **Generated tracked docs no longer name the rendering machine (Plan 00244).**
  `get_claude_md()` handler bodies and the docs generator built their example
  commands from the runtime path builder, whose ABSOLUTE output the injector
  writes verbatim into the tracked `<hooksdaemon>` block of `CLAUDE.md` (and
  the header of `.claude/HOOKS-DAEMON.md`) and auto-commits. On a client
  install that published the developer's home directory into a committed —
  sometimes public — file, named a directory that exists on no other clone,
  and rewrote itself per machine whenever two developers (or a host and a
  container view of one bind-mounted repo) regenerated it. A new
  `daemon_cli_command_for_docs()` builder emits a project-root-relative
  command instead (`.claude/hooks-daemon/bin/hooks-daemon status` in a
  client install, `bin/hooks-daemon status` in self-install), routed through
  11 tracked-doc call sites. Runtime output — block reasons, advisory
  context — is deliberately untouched and stays absolute, per Plan 00192.
  Reported from a client install against v3.51.0.
- **`absolute_path` and `root_recursion_guard` no longer hard-code
  `/workspace` (Plan 00244).** Both handlers had this repository's own
  self-install root baked into their worked examples — `absolute_path`'s
  block-message example and resident guidance, and `root_recursion_guard`'s
  "DO THIS INSTEAD" remedy — so every client install was told to prepend or
  scope to a directory that does not exist on their machine.
  `absolute_path` now resolves the real project root for its example (and
  omits the example rather than guessing if the root can't be resolved);
  `root_recursion_guard` now also offers a plain `rg -l "x" .` alongside the
  `$CLAUDE_PROJECT_DIR` form.
- **Installer deployed hook wrappers at a umask-dependent mode.**
  `set_hook_permissions` and `ensure_echd_capture_executable` in
  `scripts/install/hooks_deploy.sh` used `chmod +x`, and a `+x` with no
  "who" clause is masked by the caller's umask — the same installer produced
  `0755` under the common umask `022` but `0744` under `077` (hardened
  images, many containers). Every Python deploy path already applied an
  explicit `Path.chmod(0o755)`, which ignores umask entirely, so bash was
  the outlier. At `0744` the owner can still execute, so this only bites
  when the installing user differs from the user running Claude Code — a
  root install run by a different user, or a host/container pair sharing a
  bind-mounted project — where the hook wrappers become silently
  non-executable and hooks stop firing. The existing permissions test
  asserted `0755` but inherited the test runner's own umask, so it only
  caught the bug where the umask was already restrictive; it now pins a
  deliberately hostile umask `077` so it fails on any machine.
- **Daemon auto-commit no longer describes a hand edit as a regeneration.**
  `ClaudeMdInjector._auto_commit_if_dirty` gates on "is `CLAUDE.md` dirty?",
  never on whether the change sits inside the generated `<hooksdaemon>`
  block, so any uncommitted edit anywhere in the file — including genuine
  hand-written documentation — was swept into the same commit and labelled
  `Auto: hooks daemon regenerated CLAUDE.md handler guidance`. The sweep-up
  itself is deliberate and unchanged (it stops an agent seeing a dirty
  `CLAUDE.md` after a restart and trying to revert or stash it); only the
  commit message was wrong. It now reports whether the commit changes
  content outside the generated block, without asserting that such content
  is necessarily hand-written (a client's first injection legitimately
  reformats human prose via the markdown formatter, so the daemon is
  sometimes the author there too).

### Added

- **`scripts/qa/check_doc_snippets.py` — a QA check guarding Python code
  examples in tracked docs against the live package (Plan 00243).** Ground
  truth is introspected from the package at check time, never restated, so
  a renamed field changes what the check enforces in the same commit that
  renames it. Four mechanically-decidable rules: unknown keyword argument,
  positional argument to a keyword-only signature, unknown import, missing
  identifier; an unparseable snippet is skipped rather than failed. Found
  and fixed 8 real defects across `CLAUDE/ARCHITECTURE.md`,
  `CLAUDE/SELF_INSTALL.md`, `CLAUDE/development/QA.md`,
  `docs/QA-RUNNER-SETUP.md`, `CLAUDE/DEBUGGING_HOOKS.md`, and the handler
  skeleton in `CLAUDE.md` itself — including a documented
  `HookResult(modified_input=...)` example that Pydantic silently discards
  rather than raising on, producing a handler that looks like it works and
  does nothing.

## [3.53.0] - 2026-08-14

### Added

- **`comment_changelog` and `comment_size` — no changelog narrative or
  runaway length in code comments (Plan 00208).** A field report: a bash
  version-marker trailing comment accumulated six releases of history and
  reached 5,645 characters on one line, then broke the user-facing banner
  that echoed it verbatim. Comments describe CURRENT STATE; history belongs
  in git, a changelog file, or a plan's `JOURNAL/`. `comment_changelog`
  blocks `Prior <version>:`/`Previously <version>:` phrasing and dated
  entries — both measured with zero false positives across this project's
  own ~1,080 source/test files. Three further signals from the original
  design (a version-transition arrow, a changelog verb naming a version,
  two-or-more distinct versioned entries) measured real false positives on
  legitimate version-processing docstrings and rationale comments, so they
  are advisory-only rather than blocking. History as RATIONALE (e.g. `# Plan 00047: do NOT re-add DISABLE_MOUSE, see...`) is explicitly not
  flagged — the separating test is whether an entry is keyed by a RELEASE
  NUMBER (changelog) or a FAILURE MODE (rationale). `comment_size` caps
  comment length using the same grow/shrink/same-size tiering as
  `plan-doc-size`: only an edit that GROWS an already-over-limit comment
  can be denied, so a legacy over-commented file stays editable and can be
  refactored down. Both cover 12 languages (the 11-language canonical set
  plus Shell — the field report's own language) via a shared
  `strategies/comments/` Strategy Pattern package.

- **`command_hints` — generic, config-driven advisory reminders after a
  configured command (Plan 00212).** ONE PostToolUse handler driven by a
  config object mapping Bash command patterns to reminder text — not a
  handler per hinted command. Ships with a single default hint: running
  `agent-browser` reminds the agent to close the browser session when
  finished. Command matching reuses `utils/shell_segmentation.py` and
  `utils/command_evasion.py` rather than a hand-rolled check, so a
  `pattern` only fires at the START of a shell segment — never on the
  configured word appearing as an unrelated argument (`grep agent-browser notes.md`) or inside a commit message — and recognises path-qualified
  and `env`-prefixed invocation respellings. Each hint is rate-limited via
  a `ttl_seconds` cooldown tracked per `(session_id, hint_id)` in a
  bounded, in-memory map, with an optional `min_calls_between` secondary
  count-based gate. `options.mode` follows the same `additive` (default,
  appends to and can override the built-in set by `id`) / `replace`
  (discards the built-in set entirely) paradigm already established by
  `idle_housekeeping_advisor`'s `custom_guidance_mode`. Never blocks.

- **`ancestry_preserving_merge` — block merge integrations that sever
  ancestry (Plan 00207).** A squash merge collapses every commit into one
  new commit on the target, and a GitHub "rebase and merge" replays them as
  new commits with new shas — either way the branch's original commits
  never become ancestors of the target, so `git branch -d` (the safe,
  battle-tested delete) refuses the branch FOREVER even though its content
  is fully upstream. Only a `--no-ff` merge commit preserves ancestry.
  Blocks `git merge --squash`, `gh pr merge --squash` and
  `gh pr merge --rebase` by default; `git merge`, `git merge --no-ff`,
  `gh pr merge --merge` and a LOCAL `git rebase <branch>` stay allowed —
  it is the rebase *merge* integration button that severs ancestry, not
  local rebasing. Built on the shared `command_evasion` `GIT_INVOCATION`
  grammar so `git -C <path> merge --squash` and a line-continued command
  cannot bypass it (the Plan 00202 evasion class). Mirrors `git_stash`:
  `options.mode` (`block` default, `warn`) and a `MUST_SQUASH_BECAUSE`
  escape hatch for platforms that mandate squash-only or rebase-only
  merging. Does NOT cover a squash/rebase merge performed through the
  GitHub web UI — the daemon sees tool calls, not browser clicks.

- **`git_message_backtick` — a backtick in a double-quoted git message is
  EXECUTED (Plan 00219).** Bash performs command substitution inside double
  quotes, so the backticked span is replaced by the command's stdout and the
  commit still succeeds — the text is lost silently. Not hypothetical: a
  commit in this repository's own history lost a phrase exactly this way.
  Single-quoted messages, a backslash-escaped backtick, and passing the
  message via `-F <file>` are never matched. Dollar-paren command
  substitution is deliberately NOT matched either: unlike a backtick it has
  a legitimate deliberate use in a message. The blocking choice was measured,
  not assumed
  — of 1,736 commit messages in this repo's history, all 120 containing
  backticks are evidence of SAFE authoring, so the rule would have fired on
  none of them.

- **`standing_authorisations` — a project can record a standing request
  (Plan 00223).** Several system-prompt instructions are conditional on the
  user having asked ("do not call the Agent tool unless the user requested
  it"), but a request made in conversation is gone by the next session while
  the restriction is restated every time. This replays authorisations a
  project has recorded in its own config. It is a filing cabinet, not a
  countermand, and a test enforces that: no entry may contain
  ignore/disregard/override/bypass, and every entry must name the config key
  holding it so it can be audited and revoked. **Every entry ships
  disabled** — the daemon must never assert consent that was not given.
  Delivered on UserPromptSubmit rather than SessionStart on measurement: in a
  37,475-record transcript spanning 18 compactions, SessionStart delivered
  its full payload ONCE while UserPromptSubmit delivered 198 times.

- **`daemon.verdict_log` and `hooks-daemon verdicts` (Plan 00209).** The
  daemon made hundreds of decisions per session and persisted none, so
  "which handlers earn their keep?" was answerable only by anecdote. Now
  every matched handler's decision is appended to `verdicts.jsonl` as
  metadata only — never payloads or file contents, which is why this ships
  default-ON where `payload_capture` stays default-off. Bounded rolling
  sample, not a lifetime counter.

- **`hooks-daemon check-permissions [--fix]` (Plan 00239).** Reports (and
  optionally tightens) group/other-writable daemon artefacts, exiting 1
  while findings remain so it can gate CI. Exists because a umask governs
  CREATES and retro-fixes nothing — see Fixed, below.

- **`plan_workflow.scripts` — the planlib bash library (Plan 00213)**, for
  projects whose plan folders contain operator-run orchestrator scripts.
  Ships disabled with no default `root_marker`, because a wrong default
  silently resolves to the wrong repository — the exact incident class the
  library exists to prevent.

- **`hooks-daemon-plan-dedupe-scout` agent.** Suggested, never enforced,
  before filing a new plan. A deterministic check was built and measured
  first, then rejected: duplicate plans share subject matter, not citations.

### Changed

- **The daemon's file-creation mask is now `0o077` (Plan 00239).** See Fixed.

- **`daemon.verdict_log.record_status_events` defaults to FALSE (Plan
  00234/00236).** A status handler renders and can only ever return allow, so
  its records carry no information — yet they arrive at the status line's
  refresh rate. Measured: 43,929 of 44,180 retained records were status
  renders (99.43%), filling the 10 MiB cap in 65 MINUTES. Excluding them
  stretches the same cap to roughly 8 days.

- **`plan-doc-size` now names THREE remedies, and EXTRACT comes first.** The
  guidance previously offered only RELOCATE and SPLIT, so an agent with
  content that was durable and CURRENT rather than historical found neither
  fitted and compressed prose instead — in one measured case deleting a
  decision table outright purely to clear a threshold. Extracting into a
  named supporting document took that plan from 19,045 to 9,520 bytes with
  all 31 tasks intact, and the extracted material ended up FULLER.

- **`plan-shrink-without-journal` accepts a new supporting document as
  evidence of relocation**, not just a journal entry. It was reporting the
  most correct possible action as a deletion.

- **Every daemon-owned file committed into your repo now opens with a
  DAEMON-OWNED banner**, so the file answers "is this mine?" at the moment
  you open it. Expect a large comment-only diff.

- **`Priority.HELLO_WORLD` is renamed `Priority.TEST_HANDLER`** (same value).
  The constant is used throughout the test suite for purpose-built fixtures,
  so it outlives the handlers it was named after.

### Fixed

- **SECURITY: the daemon created every runtime file world-writable (Plan
  00239).** `os.umask(0)` in the daemonise path is the textbook Stevens step
  and is safe ONLY for a daemon that passes an explicit mode to every create
  — this one did so at exactly **1 of 98** create sites. So everything it
  wrote landed `0666` (directories `0777`), readable *and writable* by every
  local user: the verdict log with its command strings, `payload-capture/`
  (the full body of every Write and Edit, when enabled), the stop-event log,
  the per-session sidecars, the PID file. Now `0o077`, with explicit modes at
  the three known-sensitive create sites so the guarantee survives a future
  regression of the umask line. Two `tmp`-then-`replace` writers
  (`settings_repair`, `retention`) also silently rewrote their target's mode
  — the settings one on a **git-tracked** file — and now copy it across.
  **A umask retro-fixes nothing**: files already on disk keep `0666` until
  you run `hooks-daemon check-permissions --fix`. See the post-upgrade task.

- **Four mechanisms that could not fire, now can (Plan 00236).** The
  wall-TTL half of `harvest-background` was unreachable, so a backgrounded
  process that ran long was never surfaced by elapsed time. `lsp_enforcement`
  false-positived on multi-line commands. `suggest_statusline` had no way to
  take "no" for an answer, so a project that had declined kept being asked.
  And this repository's own `release_blocker` was narrowed to the files a
  release cannot avoid touching: `README.md` and `CLAUDE.md` were in that set
  and had to come out, because the handler is terminal and DENIES the Stop
  event — so an ordinary uncommitted docs edit trapped the session, and
  `CLAUDE.md` was the worse of the two, since the daemon REGENERATES and
  auto-commits it and could therefore trap a session by its own routine
  action. Each fix ships with a guard rather than just the repair.

- **`plan_number_helper` matched text ABOUT commands, not commands (Plan
  00227)**, and now judges the command. `pipe_blocker` likewise judged the
  command rather than the pipe (Plan 00221).

- **A terminal handler returning ALLOW silently disabled the rest of the
  chain (Plan 00241).** The PreToolUse chain breaks on ANY terminal match
  regardless of what it decided, so a BLOCKING handler that also has an
  advisory path ended dispatch whenever it took that path. `comment_changelog`
  (priority 31) and `comment_size` (33) both did: an ordinary English phrase
  such as "no longer" in a comment, or merely SHRINKING an over-long one, was
  enough to switch off `tdd_enforcement` and every other higher-numbered
  handler for that write. `comment_changelog` ships enabled by default, so
  this affected every install. Nothing reported it, because a shadowed
  handler and one that never matched are indistinguishable from outside.
  `ancestry_preserving_merge` and `git_stash` had the same shape in their
  `warn` modes. All four are now non-terminal, which costs no enforcement:
  the chain keeps the most restrictive decision seen, so a non-terminal deny
  still denies. A guard now fails if a handler with a configurable advisory
  mode is terminal — deliberately that narrow rule, because the broader "no
  terminal handler may return allow" flagged 23 handlers whose defensive
  allow is unreachable, and a guard that fires on 23 handlers gets disabled.

- **`check-permissions` could not see the directory it was auditing.**
  `rglob("*")` never yields its own root, so a world-writable `untracked/` —
  the exact artefact `umask(0)` created, and the one that lets any local user
  unlink and replace the socket, PID file and verdict log inside it however
  tight those files' own modes are — was reported clean. The batch half of
  the security fix therefore gave a false all-clear to precisely the installs
  it exists to remediate. It now audits the root, and `--fix` tightens it.

- **The verdict log lost records under concurrency and re-trimmed on every
  write.** Dispatch runs in a thread pool and the trim is a
  read-modify-replace, so concurrent writers each replaced the log with a
  snapshot predating the other's appends — destroying the newest records,
  which are the ones the report describes. The append and trim are now one
  critical section. Separately, retention kept the FULL cap, leaving the file
  poised on the ceiling so the next append re-trimmed: measured at a 2 MB cap,
  most appends paid a ~10 ms rewrite. It now retains half, which is what
  `VerdictLogConfig` already documented and what the sibling stop-events
  writer already did.

- **`hooks-daemon verdicts` reported live pseudo-event handlers as dead.**
  Their verdicts are never recorded, yet they were counted in the registered
  roster, so `registered - fired` listed them as never-fired permanently.
  They are now excluded for the same reason Status renderers already are.

- **`comment_size` crashed on a non-UTF-8 source file.** It decoded the
  existing file unguarded, so a latin-1/CP1252 source — ordinary in PHP and
  C# trees, both in its registry — raised `UnicodeDecodeError` out of
  `handle()`, surfacing as exception text under fail-open and as a hard DENY
  of a legitimate write under `strict_mode`.

- **`pipe_blocker`: a git global option defeated the whitelist, and `|&`
  bypassed the handler entirely.** `git -C <path> log` piped to `head` was
  denied as "unrecognized" while the identical bare spelling was allowed; the
  five git entries now use the shared `GIT_INVOCATION` grammar. And because
  the pipe pattern matched only `|`, `<expensive> |& head` was allowed
  outright. The shipped guidance also overstated the single-quote exemption:
  it covers SUBSTITUTION, not an ordinary quoted argument.

- **Every generated config contained duplicate YAML keys.** `comment_changelog`
  and `comment_size` were emitted twice into the same mapping. PyYAML tolerates
  that (last wins, identical values), which is exactly why it went unnoticed —
  every test parsed the template with `safe_load`. A strict loader, `yamllint`
  or `yq` rejects the file.

- **A QA report may not withhold what it holds (Plan 00229); a red QA run
  now names which tests failed (Plan 00226).**

- **The release's own acceptance gate could not pass during a release.** Two
  live-socket probes for the `auto_continue_stop` tool-error recovery branch
  sent the repository root as the event `cwd`, which made their result depend
  on whether the working tree happened to be dirty. During a release it is
  dirty by definition, so the terminal `release_blocker` — correctly sitting
  ahead of `auto_continue_stop` on the Stop chain — answered instead, and the
  probes asserted a premise the chain could never reach. They now send an
  isolated `cwd`, so they exercise the handler they name. A third probe in
  `test_stop_hook_hard_block.py` was passing for the same wrong reason: its
  wrapper-contract assertion holds whichever handler blocks, so the
  substitution was silent.

- **`get_claude_md()` coverage is a gate, not a sub-agent sweep (Plan
  00203).** The v3.52.0 release ran the sweep and reported six handlers as
  wrong; applying a written criterion to all 107 found all six were correct,
  while two the sweep never looked at were genuinely missing guidance.

- **Handler cost tuning (Plan 00238): git spawns per ~115 status renders
  down from 192 to 44 (77%).** The render TTL was resonant rather than weak,
  and two of four calls per miss were asking git what it had just been told.

### Removed

- **The `transcript_archiver` handler (Plan 00233).** It copied the full
  session transcript before every compaction and protected nothing:
  compaction never deletes the original, the original already lives on the
  same persistent storage, and nothing ever read an archive. Left running it
  reached 422 MB of archives guarding 302 MB of originals in this repository
  alone, because transcripts only append — each archive was a strict prefix
  of the next.

- **Twelve dead handlers (Plan 00237)**, each with a retired-registry entry
  and an upgrade manifest row, verified in a real client install. Several
  were registered *behind* a terminal handler and had never run in any
  release; the shadowing guard built to find them then found that this
  repository's own release blocker had never fired either.

- **The ten `hello_world` canaries and `daemon.enable_hello_world_handlers`
  (Plan 00240).** Dormant in every project since v3.40.0, so nothing changes
  for anyone. Their job is done better by the QA smoke test, which probes the
  live daemon through the production hook scripts with real payloads and
  asserts the decisions.

**Every removal above is backwards-compatible.** A config still naming any
removed handler validates cleanly — the daemon carries a registry of retired
names — so an unedited config will NOT be put into degraded mode. Verified
in a real client install, not just in tests.

## [3.52.0] - 2026-08-12

This is a **minor release** carrying two new handlers, a whole-tree QA backstop,
and the closure of a bypass class that ran through five existing blocking
handlers. It is also the release in which **this repository's published history
was rewritten** — read the first section before upgrading.

The theme is a principle now written into `CLAUDE.md` as Core Standard 15:
**Defence Before Fix (DBF)**. When a defect is found, the defect is the
*symptom*; the bug worth fixing is the guard that failed to see it. A defect
fixed by hand recurs; a defect fixed by making the guard see it cannot. Its
corollary drove most of this release: a guard that only fires at write time
(a PreToolUse handler) does not cover what is already on disk, so **every
write-time rule needs a batch equivalent** — otherwise everything predating the
rule is permanently unexamined.

### ⚠️ Published history was rewritten

The `main` branch and every tag in this repository were rewritten to remove
identifiers that should never have been committed. What this means for you:

- **An installed daemon needs no action.** `scripts/upgrade.sh` already fetches
  tags with `--force` (a rewrite moves every tag to a new sha, and a plain
  `git fetch --tags` silently refuses to move an existing local tag). Upgrades
  work normally.
- **A clone or fork must NOT `git pull`.** The two histories share no commit
  shas, so a merge would reinstate the entire pre-rewrite history and republish
  exactly what the rewrite removed. Realign your branch onto its upstream
  instead, and re-fetch tags with `git fetch --tags --force`.
- **The daemon now detects this shape for you.** `git_upstream_checker` treats a
  divergence whose two sides share no shas yet resolve to the *same tree* as a
  rewrite, and suppresses every pull recommendation in favour of asking a human
  to realign. Identical content means there is nothing to merge — only history
  to republish.

### Security

- **The command-respelling bypass class is closed.** Five blocking handlers —
  `destructive_git`, `git_stash`, `sudo_pip`, `curl_pipe_shell` and
  `sensitive_content` — matched a command only in the spelling a well-behaved
  agent happens to type. Ten distinct bypasses were found by probing the live
  daemon and all are now denied: any git global option before the subcommand
  (`git -C /path reset --hard`, `git -c x=y stash`, `git --git-dir=… commit`),
  sudo's own options (`sudo -H pip install`), a path-qualified binary
  (`sudo /usr/bin/pip install`, `curl URL | /bin/bash`), and any of these split
  across lines with a trailing backslash.
- **Shell line continuations are normalised once, at the boundary.** Rather than
  teaching nine regexes about `\`+newline, `get_bash_command()` joins
  continuations where a command enters the daemon, so *every* command guard —
  including ones written later — sees the joined form. `None` and non-string
  command payloads pass through untouched.
- **`sensitive_content` read the wrong token as the git subcommand.** It
  indexed `tokens[position + 1]`, so `git -C /path commit -m "<term>"` was
  classified as a non-metadata command and allowed. The shared
  `git_subcommand_index()` now walks past global options, accounting for those
  that consume a separate value.

### Added

- **`hooks-daemon delete-branch` — a proven-safe branch deletion (Plan 00206).**
  `destructive_git` blocks `git branch -D`, and `git branch -d` refuses every
  branch after a history rewrite because their commits stop being ancestors of
  `main`. A stale branch therefore had no route to deletion but escalation to a
  human — which stalled this very release. The new command is not an escape
  hatch: it performs strictly **more** verification than the flag it replaces,
  refuses by default, and deletes only what it can prove is recoverable, via
  four tiers evaluated cheapest-first — `merged` (tip is an ancestor),
  `patch-equivalent` (every commit already upstream by patch-id — the shape a
  rewrite produces, which git has no built-in check for), `content-preserved`
  (every file version is byte-identical to a blob still reachable from `main`),
  and `unproven`. Blocking preconditions — the current branch, a branch checked
  out in any worktree, a protected name — refuse absolutely and cannot be
  overridden. Deletion is all-or-nothing and writes a recovery bundle first
  unless `--no-bundle` is passed. **Abandoning unproven work is human-gated**:
  when no tier holds, the branch is the only copy of real work, so
  `--allow-unproven --reason` is necessary but not sufficient — a human must
  also type `abandon` at an interactive terminal. The flags declare intent; the
  prompt asks for consent, which the party requesting the deletion cannot grant
  itself. An agent's shell has no TTY, so it is refused there and told to hand
  the decision back. Provably-safe tiers never prompt.
  The proof is deliberately **blob identity, never path presence**:
  a path existing upstream says nothing about the content at that path, so a
  path-level tier could approve a lossy deletion. Path-uniqueness is still
  reported, but only as context — on this repo's own stale branches it flagged
  21 "new" paths of which 20 were byte-identical to blobs already in `main`.
  **`git branch -d` remains the first thing to reach for**; this command is the
  fallback for when it has refused, and the `merged` tier *delegates* to
  `git branch -d` rather than forcing, so git re-runs its own ancestry check
  independently and a classifier bug cannot cause a silent loss there. The
  force flag is used only on tiers where git would refuse regardless. A squash
  merge is one such case: squashing N commits into one changes every patch-id,
  so `-d` and `patch-equivalent` both fail while `content-preserved` proves the
  branch safe and deletes it with no flags.
- **`sensitive_content` (PreToolUse, blocking)** — denies a `Write`/`Edit` whose
  added content matches either of two independently configurable sources:
  `options.public_patterns` (named regexes, safe to name — the deny reason shows
  the pattern name and the matched text) and `options.secret_word_list_path`
  (default `.claude/block-words.secret`, gitignored, one term per line, matched
  literally and case-insensitively). **A secret-list match is never disclosed
  anywhere** — not in the deny reason, not in any daemon log, not in payload
  capture, not in a PreCompact transcript archive. The deny reason names only a
  1-based index (`entry N of M in the secret word list`), which is meaningless
  without the gitignored file. Both sources are inert by default, so the handler
  ships dormant until a project populates one.
- **Git metadata is checked too.** File contents and file *paths* are only two of
  the seven places a term can enter a repository; the other five are git
  metadata, and none of them is a file write. `git commit`, `git tag`,
  `git branch`/`checkout -b`/`switch -c`, `git config user.name|user.email` and
  `git merge -m` are now checked. Read-only commands (`grep`, `git log --grep=`,
  `git branch --list`, `git tag -l`) stay allowed even with the term on the
  command line — searching for a term and removing it are exactly the work of
  cleaning a repository.
- **A whole-tree QA backstop for the same two sources.**
  `scripts/qa/check_sensitive_content.py` (wired into `run_all.sh` and
  `llm_qa.py`) enforces them against every git-tracked file — the DBF corollary
  in practice, covering content that never passed through a `Write`/`Edit` call
  (`git mv`, external editors, other agents).
- **`agent_isolation_advisor` (PreToolUse, advisory)** — when more than one agent
  thread is live in a checkout, spawning another `Agent` without isolation is
  flagged. Agents sharing one working tree share a single `.git/index`, so a
  peer's bare `git commit` can silently absorb another agent's staged work. It
  never blocks, and deliberately does not advise isolation for agents that need
  the real project root (daemon restart verification and client-mode testing do
  not work in a worktree).
- **`journal-dayfile-is-today` (plan QA, edit-time)** — a `Write`/`Edit`
  targeting a plan `JOURNAL/` day-file dated anything other than today is
  blocked, and the message names the exact today-dated filename to write
  instead. The previous rule tolerated a yesterday-dated file as a "legitimate
  midnight rollover"; that tolerance was precisely the mis-filing this closes.
  Configured independently via `plan_workflow.qa.journal.today_only_mode`
  (`advise` | `block` | `off`; default `block`).
- **A completeness-gated evasion guard.**
  `tests/unit/handlers/pre_tool_use/test_blocking_handler_evasion.py` discovers
  every PreToolUse handler by `pkgutil` and requires each to be classified —
  hardened, not command-anchored, or command-anchored but not unit-testable — so
  a new handler cannot silently escape triage. It also requires every hardened
  handler to carry false-positive cover: that requirement caught a near-miss in
  which a widened `sudo_pip` pattern would have blocked *every* ordinary
  `pip install`.
- **Continuous integration**, plus fixes for the two things that would have made
  it lie, and a **handler-reference truth check** that fails when
  `docs/guides/HANDLER_REFERENCE.md` drifts from the handler code.
- **`*.secret` / `*.secrets` gitignore defaults**, with
  `gitignore_safety_checker` warning when they are absent.

### Changed

- **Blocking decisions are read from the decision, not from substrings.** Code
  that inferred "is this a blocking response" by string-matching a reason is now
  keyed on the decision itself.
- **Shell segmentation has one scanner.** Two implementations had diverged; the
  pipe blocker now resolves the producer from the segment that actually feeds
  the pipe, and an escaped quote no longer desynchronises the scan.
- **`plan_number_helper` stops treating a plan count as discovery**, and
  `lsp_enforcement` exempts a `grep` scoped to one named file.
- **Documentation restructured** — the README states what the project *is* above
  the fold, the plan index is navigable, and CONTRIBUTING's handler walkthrough
  no longer teaches three things that are wrong.

### Fixed

- **Three upgrade acceptance gates were unsatisfiable during any release.**
  They cloned this repo at HEAD and upgraded to `git describe --tags`, asserting
  — as their docstrings state — that the upgrade is idempotent. That premise
  holds only *between* releases: once the version is bumped and before the tag
  exists, HEAD carries the new version while the newest tag is still the
  previous one, so the "upgrade" became a **downgrade**, the version-specific
  upgrader rebuilt the virtualenv, and the run died with an opaque
  `No interpreter found at path ...` from uv. Because the release bumps the
  version long before it tags, and the blocking QA gate runs in between, these
  gates were red at exactly the moment the release depended on them — the worst
  possible time to be arguing with a failing test. The clone is now pinned to
  its tag *before* the baseline install, so the documented premise holds in both
  conditions with no synthesised state, and `assert_clone_is_pinned` re-checks
  it so any future drift fails by name at the fixture instead of three
  subprocesses deep. The clone helper, previously copy-pasted into all three
  files, now lives once in `tests/acceptance/conftest.py` — the duplication is
  what let one wrong assumption sit unexamined in three places.
- **`security_antipattern` claimed three protections it does not have.** Its
  guidance — inlined into every client project's resident `CLAUDE.md` — listed
  SQL injection, weak cryptography and path traversal as blocked categories.
  No pattern for any of the three exists in any of the eleven language
  strategies, and they were absent for a structural reason: every pattern the
  handler owns matches a *construct* (`eval`, `shell_exec`, `pickle.load`,
  `innerHTML`), while all three missing categories are properties of how a
  value *flows*, which a regex cannot see. The guidance now names the five
  categories that genuinely exist and states outright what it cannot detect,
  so a passing write is not read as "this code is secure". A completeness gate
  now requires every claimed category to be evidenced by a real registered
  pattern. Implementation of the three is tracked in Plan 00204.
- **`lint_on_edit` could not find a venv-installed linter**, so lint-on-edit was
  silently inert wherever the linter was not also on `PATH`.
- **`enforce_llm_qa` mis-segmented compound commands**, matching across segment
  boundaries.
- **Client upgrades survive a dirty daemon directory**, and a rewritten upstream
  is reported rather than merged.
- **The installer deployed a self-destroying symlink** (Plan 00198), verified
  fixed in client mode.
- **A status flip could lose content to a shared-index race** when agents shared
  a checkout; `plan_qa_commit_gate` now resolves pathspec commits against the
  working tree.
- **The lint QA gate passed while blind** — it is no longer scoped narrower than
  the defect it exists to prevent, and the error-hiding auditor now guards the
  guards.
- **A flaky concurrency assertion** in the daemon server tests, fixed by raising
  the signal rather than loosening the bound.
- **Upgrade scripts no longer splice shell values into generated Python.**

## [3.51.0] - 2026-08-02

This is a **minor release** that finishes what v3.50.0 started. It is minor
rather than patch only because of one new CLI flag (`init-config --stdout`);
everything else is a fix or a documentation correction.

v3.50.0 replaced `$PYTHON -m …daemon.cli` guidance with a deployed
`bin/hooks-daemon` wrapper, and shipped a QA gate to stop the old form coming
back. Both had a hole, and the holes were the same shape: **each was scoped
narrower than the defect it existed to prevent.**

The gate was pointed at `src/` only, with no test asserting where it pointed —
so 297 occurrences of the exact pattern it exists to catch sat untouched in
`CLAUDE/`, `docs/` and `examples/` while it reported clean through a release
that was specifically about this bug. Widening it uncovered a second layer:
docs were teaching *superseded procedures* — hand-rolled venvs the canonical
resolver now rejects, the self-deprecated `install.py`, and a `cd` into the
daemon directory that `daemon_location_guard` blocks. An agent following them
concludes its install is broken and starts repairing something that was never
wrong.

The wrapper had the same asymmetry in code: it resolved its *interpreter* from
its own location but the daemon it *managed* from the working directory. Its own
design notes asserted the opposite. Verified live, not theorised — a client
project's wrapper, invoked by absolute path from another project's directory,
restarted that other project's daemon and reported success.

Nothing here changes configuration or handler behaviour; no action is required
on upgrade.

### Fixed

- **`bin/hooks-daemon` managed the wrong project's daemon.** The wrapper now
  derives its own project root from its location and passes `--project-root`,
  so it acts on *its* project's daemon from any working directory. A caller's
  explicit `--project-root` still wins (argparse takes the last occurrence).
  **The working directory is no longer an input at all**: a layout the wrapper
  cannot anchor exits 5 with a diagnostic instead of falling through to the
  CLI's directory walk-up. That walk-up is the mechanism that made a wrapper
  act on the caller's project rather than its own, so a fallback to it would
  have preserved the defect in the one case where nothing else could catch it.
- **Daemon start could duplicate buffered output.** `cmd_start` forked without
  flushing first, so anything already in the stdout/stderr buffers was written
  twice — once by the parent, once by the daemonised child.
- **`init-project-handlers` scaffolded a handler its own validator rejects.**
  The generated example omitted `get_claude_md()`, which has been required
  since v2.30.0, so the very next `validate-project-handlers` failed on
  freshly-scaffolded code.
- **`test-project-handlers` crashed instead of explaining.** It now checks for
  `pytest` up front and says so when it is absent.
- **Documentation taught commands that do not exist.** 297 unrunnable
  invocations plus 65 references to the pre-v3.7.0 `untracked/venv/` layout
  corrected across 30 files, including five shell scripts that *printed* the
  bad form at runtime — a spelling that lived in no document at all.
- **Client-fixture teardown reported success while orphaning a daemon.**
  `dummy-client-repo.sh destroy` stopped the daemon using the caller's working
  directory, so run from the daemon repo it targeted the wrong project, said
  "Daemon not running", and deleted the fixture out from under a live process.
  Teardown now anchors explicitly and fails loudly rather than orphaning.

### Changed

- **Silent fallbacks to the retired venv layout are now fail-fast.** Seven call
  sites across the QA runner, the strategy-pattern check, `debug_hooks.sh`,
  `validate_worktrees.sh`, `detect_location.sh`, `install/rollback.sh` and
  `install/project_detection.sh` degraded to the pre-v3.7.0
  `untracked/venv/bin/python` path when the canonical resolver was unavailable.
  Venvs have been fingerprint-keyed since v3.7.0, so that path exists on no
  current install: the fallback could never succeed and only converted "the
  resolver is missing" into a confusing "no such file". Each now names the real
  problem.

### Added

- **`init-config --stdout`** — print the configuration template for review
  instead of writing it. Reviewing the available handlers is the common case on
  an *existing* install, where `init-config` previously refused with "already
  exists, use `--force` to overwrite". That pushed anyone who just wanted to
  read the template toward a destructive flag. `--stdout` runs before the
  exists check, because printing cannot destroy anything.
- **The `python_var_guidance` gate covers shell assignments, not just printed
  guidance.** Previously it inspected only `echo`/`printf` lines, so a hardcoded
  retired venv path in an assignment or conditional was structurally invisible.
  The new rule flags the path anywhere in a shell file; genuine dual-layout
  probers declare themselves with an inline, reasoned exemption marker that
  shows up in the diff. Its scan roots now include `.claude/`, and
  `TestRepositoryIsClean` pins the scope itself so narrowing it is a test
  failure rather than a silent loss of coverage.

## [3.50.0] - 2026-07-31

This is a **minor release** with two themes.

**Agents were being handed commands that cannot run.** Every daemon-CLI
instruction the daemon emitted — in block reasons, in `get_claude_md()`
guidance, and in the resident `CLAUDE.md` block it generates into your project —
was written as `$PYTHON -m claude_code_hooks_daemon.daemon.cli …`. `$PYTHON` is
never exported in an agent's shell; only the daemon's own bash entry points set
it internally. So the instruction expanded to `-m: command not found`, and the
PATH `python3` cannot import the module because the daemon lives in an isolated
fingerprint-keyed venv.

The failure is silent-by-confusion rather than loud, and the recovery it
provokes is destructive: having seen `ModuleNotFoundError`, an agent reasonably
concludes the package is not installed and starts "fixing" that — `pip install`
into the wrong environment, editing the container Dockerfile, rebuilding a venv
that was never broken. Two of the affected messages fire precisely when the
agent is already in trouble, including `project_handler_load_checker`, which
reports *degraded security protection* and then prints a diagnostic command that
also fails.

**Plan size is now enforced.** `PLAN.md` and `JOURNAL/` are governed by opposite
contracts; v3.49.1 established the contract, and this release adds the tiered
enforcement it described.

### Added

- **`bin/hooks-daemon` — a deployed CLI wrapper.** Resolves the daemon's venv
  through the canonical resolver and forwards every subcommand. It anchors to
  its **own** location rather than the working directory, so it runs correctly
  from anywhere — including a git worktree, where the previous `daemon-cli.sh`
  aborted with "Not in a hooks daemon project". Deployed by both fresh installs
  and **upgrades**, so existing projects get it.
- **`plan_workflow.qa.plan_doc_size`** — tiered read-cost limits on plan
  documents: advisory above 18,000 bytes / 350 lines, escalated warning above
  25,000 / 500, edits **blocked** above 35,000 / 900. Only an edit that GROWS
  the file can be blocked, so an oversized plan can always be refactored down.
  Journals and the plan-index README are exempt at any size.
- **`plan-shrink-without-journal`** commit check — flags a commit that removes
  2,000+ bytes from a `PLAN.md` while staging no journal entry, the shape that
  usually means narrative was deleted rather than relocated.
- **Plan QA documentation in the deployed skill** (`plan-qa.md`) — `--sweep`,
  `--lint`, `--check-staged` and `--json`. The skill previously had no plan-QA
  coverage at all, so client projects had no discoverable way to run it.
- **`python_var_guidance` QA gate** — fails the build if a literal `$PYTHON`
  instruction is reintroduced into `src/`.
- **`scripts/dummy-client-repo.sh`** — provisions a real client-mode install via
  the production installer for acceptance testing. Self-install mode is not
  representative of a client install, and this class of bug is invisible without
  one.

### Changed

- **Every emitted daemon-CLI command is now an absolute wrapper path.** No API
  or config compatibility is affected — but the visible text of the daemon's own
  guidance changes. 77 occurrences across 29 source files were replaced.
  Your project's `CLAUDE.md` block will change on the next daemon restart or
  `generate-docs` — this is expected and is the fix. If your own project docs
  repeat the old `$PYTHON` form, update them; see the truth-changes manifest.
- **`daemon.sh` is deprecated**, now a shim forwarding to `bin/hooks-daemon`.
  Its notice goes to stderr only. `logs-tail` and `logs-all` map onto real CLI
  flags; `logs-clear` has no CLI equivalent and reports that rather than
  silently doing something else.
- **Journal territory is decided by LOCATION, not just filename.** Anything
  inside a `JOURNAL/` directory is exempt from plan-document rules at any depth
  and under any name.
- Shipped plan documentation no longer teaches patterns the daemon blocks —
  `docs/PLAN_SYSTEM.md` and `CLAUDE/PlanWorkflow.md` previously instructed
  agents to write dated progress logs, effort estimates and target dates, all
  three of which the daemon's own handlers reject.

### Fixed

- **`daemon_location_guard` shipped a hardcoded interpreter path to every
  client** — `PYTHON=/workspace/untracked/venv/bin/python`, which is both this
  repository's own path and the legacy pre-v3.7.0 venv.
- **`plan_number_helper` matched an `echo` across a newline into an unrelated
  command.** Its glob patterns used `[^;&|]*` specifically to stop a match
  running past the end of its own command, but a negated character class matches
  newline by default. So an `echo` on one line could reach forward and borrow a
  glob character from the next — the exact false-positive class the guard was
  written to prevent. Newline and carriage return are now in the separator set.
- **`markdown_table_formatter` silently rewrote mis-named journal files**,
  violating the byte-stability that the append-only check exists to protect.
- **`background_process_tracker` fired on literal `&` characters and on
  keywords inside quoted strings and heredoc bodies.**
- Chain attribution named the wrong handler in the "To disable" footer.
- `plan_workflow.get_claude_md()` returned `None`, leaving the PLAN-vs-JOURNAL
  contract stated nowhere an agent reads by default.

### Post-Upgrade Tasks

This release ships one **recommended** post-upgrade task: audit your plan
documents against the new size tiers before the block tier bites. See
`CLAUDE/UPGRADES/v3/v3.49.1-to-v3.50.0/post-upgrade-tasks/`.

## [3.49.1] - 2026-07-31

This is a **patch release** establishing the **PLAN-vs-JOURNAL contract** and
fixing five dogfooding bugs where the two rule-sets had bled into each other.

`PLAN.md` and `JOURNAL/` are governed by near-**opposite** rules. Applying the
wrong set to a file is a defect in either direction, and every bug fixed here
is an instance of exactly that. No enforcement thresholds ship in this
release — this is the groundwork and the contract; tiered size enforcement is
tracked in Plan 00190 Phases 2-5.

### Added

- Plan 00190 documenting the full contract, the empirical evidence, and the
  design for tiered size enforcement.

### Changed

- **`plan_workflow.qa.journal.mode` documented as a ceiling, not a guarantee.**
  Behaviour is unchanged and correct — surface modes (`edit_mode`) are
  document-type-agnostic gates and `journal:` is a document-type sub-block
  subordinate to them — but three docs promised `journal-dayfile-naming` "may
  ratchet to block via `mode: block`" without saying that only holds when
  `edit_mode` is **also** `block`. Under the documented `edit_mode: warn`
  rollout posture it degrades to an advisory, and `edit_mode: off` disables
  both journal edit checks outright regardless of `journal.enabled`. Corrected
  in `config/models.py`, `docs/guides/HANDLER_REFERENCE.md`, and both
  `PlanJournalling.md` copies, and pinned by two regression tests so the claim
  is anchored to something executable.
- **`plan_qa_edit` guidance now states the read side of the contract.** Its
  injected CLAUDE.md text says a journal is unbounded by design and must not be
  tidied — safe to grow precisely because it is never read whole — contrasted
  with `PLAN.md` being read in full every session. Previously it described
  append-only discipline without ever saying length is fine, leaving the
  tidy-the-journal bleed vector open in the always-resident context.
- `plan_time_estimates` guidance now states its true scope
  (`CLAUDE/Plan/**/*.md` except journal day-files); the previous
  `CLAUDE/Plan/*.md` was a single-level glob that concealed the real reach.

### Fixed

- **`plan_time_estimates` fired on journal day-files.** `matches()` gated only
  on `"/Plan/" in file_path` plus an `.md` suffix, so it matched **every**
  markdown file under the plan directory — including `JOURNAL/` day-files. A
  journal is an append-only record of what actually happened, so an elapsed
  duration there is a historical fact, not a forward estimate. The handler was
  blocking exactly the hand-off entries journals exist to carry. The exemption
  keys on the day-file **grammar** (`parse_journal_dayfile_name`, matching
  `markdown_table_formatter`) and is deliberately **not** keyed on journal
  config — otherwise `journal.enabled: false` would silently re-enable plan
  rules on journals.
- **`recovery_cron_advisor` instructed agents to write into the retired
  `## Notes & Updates` section.** This was the only *injected* instruction in
  the daemon telling an agent to put the blow-by-blow stream into `PLAN.md`,
  and it directly contradicted `CLAUDE/PlanWorkflow.md`. Fixed at four sites:
  runtime creation guidance, both `get_claude_md()` table rows, and progress
  detection (which treated an edit to that section as first-class "legitimate
  progress"). Task-status icons already cover every genuine progress edit under
  the plan template's own task grammar.
- **`journal-append-only` never said the journal is *supposed* to grow.** The
  remediation explained *how* to append but never *why* length is fine. That is
  the bleed vector in the opposite direction: an agent nagged about an
  oversized `PLAN.md`, looking at a much larger journal, has every incentive to
  be "helpfully consistent" and tidy it — destroying an append-only record.
- **`mkplan.bash` contradicted itself in a single run.** Its no-template
  fallback skeleton wrote a `## Notes & Updates` heading pre-seeded with a
  dated entry, *while the same script scaffolded* `JOURNAL/`. A plan could be
  born with both. Replaced with the `## Delivery & Milestones` stub the three
  templates already carry.

## [3.49.0] - 2026-07-24

This is a **minor release** delivering Plan 00188: a full hook-event
semantic-response audit across all 31 wired Claude Code hook events, and a
fix for the one genuine break it found — `WorktreeCreate`. The daemon now
owns worktree creation with human-friendly semantic naming, replacing Claude
Code's opaque `wf_<hash>` scheme. Also included: Plan 00187's fix for a
socket-discovery split-brain in the daemon CLI, a status-line worktree icon
fix, and Plan 00186's hardening follow-ups from the v3.48.0 review.

### Added

- **`WorktreeCreateHandler`** (PreToolUse-equivalent `WorktreeCreate` event,
  priority 50, terminal, default-enabled) — the daemon now owns worktree
  creation. Runs `git worktree add` under
  `.claude/worktrees/<slug(name)>-<shorthash>/` and echoes the absolute path
  via a new `worktree` `init.sh` response mode, replacing Claude Code's
  fail-open `{}` passthrough (which was silently interpreted as the literal
  worktree path and broke every `isolation: "worktree"` sub-agent).
- **`WorktreeRemoveHandler`** (`WorktreeRemove` event, default-enabled,
  non-blocking) — prunes stale worktree registrations, payload-defensive.
- **`HookResult.worktree_path`** field carrying the created worktree's
  absolute path back to Claude Code.
- **`EventIDMeta.raw_stdout`** flag plus a new completeness test
  (`test_raw_stdout_events_ship_a_builtin_handler`) that fails CI if any
  raw-stdout-contract event regresses to a `{}` fail-open passthrough.
- New config keys `handlers.worktree_create` and `handlers.worktree_remove`
  (both default-enabled).
- Full hook-event semantic-response audit matrix (Plan 00188 Phase 1)
  covering all 31 wired events; documents two safe-but-subtle events
  (`UserPromptExpansion`, `Elicitation`) as future land-mines and confirms
  28 events already safe.

### Changed

- `hook_registration_checker`'s `settings.json` self-heal write is now
  atomic — stages to a sibling temp file and `os.replace`s into place
  (Plan 00186).

### Fixed

- **`isolation: "worktree"` sub-agents broken by `{}` fail-open passthrough**
  on the `WorktreeCreate` event — Claude Code parses daemon stdout as the
  raw worktree path, so an empty JSON object became the literal path
  `/workspace/{}` (Plan 00188).
- **Daemon CLI socket-discovery split-brain**: `status`/`health`/`restart`
  could report NOT RUNNING while hooks fired correctly, when a stale
  `hooks-daemon.env` pinned a non-canonical socket. The CLI now mirrors
  `init.sh`'s socket-discovery-file fallback (`read_socket_discovery_file`,
  `_resolve_effective_daemon`) with an explicit split-brain drift warning
  (Plan 00187).
- **Status-line worktree tree icon** rendered as a suffix instead of a
  branch-name prefix (`git_branch.py`).

## [3.48.0] - 2026-07-21

This is a **minor release** delivering Plan 00185: installer/upgrade
`settings.json` SSoT reconciliation and plan-workflow asset provisioning.
It fixes the SessionStart "Missing hook registration for {Event}" flood on
installed/upgraded projects by adding a shared, idempotent settings
reconciler used both by the installer and by a new opt-out session-time
self-heal, and adds an on-demand plan-workflow asset deployer plus an
advisory handler that detects when plan-workflow assets are missing.

### Added

- **`reconcile-settings` CLI** (create/merge/`--check`) built on a new
  shared `reconcile_settings_hooks()` merge core, SSoT-derived from
  `wired_event_metas()`. Idempotent; preserves `permissions`/`env`/
  `statusLine` and any client-added hooks. `install_version.sh`'s
  `generate_settings_json` now delegates to it, demoting the previously
  drifting 15-event bash heredoc to an inert last resort.
- **SSoT drift regression test** (`test_settings_sources_ssot_drift.py`)
  guarding the installer/reconciler settings sources against future drift.
- **`deploy-plan-workflow` CLI** — on-demand (re)deploy of `mkplan.bash`,
  `_JOURNAL_TEMPLATE_.md`, and `PlanJournalling.md`.
- **New SessionStart advisory handler `plan_workflow_asset_checker`**
  (priority 59, enabled by default) — fires when `plan_workflow.enabled`
  but its assets (`mkplan.bash` / journal template) are missing.

### Changed

- Shares its settings-reconciliation core with the upgrade-time shell
  merge added in Plan 00176.

### Fixed

- **SessionStart "Missing hook registration for {Event}" flood** on
  already-installed/upgraded projects. `hook_registration_checker` now
  self-heals stale `settings.json` on the next session via
  `utils/settings_repair.py`, gated by the new opt-out option
  `auto_repair_registrations` (default `true`), taking a one-shot
  `.bak.pre-registration-repair` backup before merging. No reinstall
  required.

## [3.47.0] - 2026-07-20

This is a **minor release** adding a read-only `disk-usage` CLI report and
shared retention/pruning for every unbounded `untracked/` writer, plus three
bug fixes: a ccy supervisor host↔policy-worker IPC desync that double-injected
`/compact`, a supervisor dry-run marker loop, and a data-loss bug where a
symlinked venv aliasing the live venv could be pruned out from under a running
daemon (Plans 00181, 00182, 00183, 00184).

### Added

- **`disk-usage` CLI subcommand** — read-only report of `untracked/`
  accumulation (transcripts, logs, runtime dirs, venvs) and reclaimable
  space, run via `$PYTHON -m claude_code_hooks_daemon.daemon.cli disk-usage`.
- **Shared retention utilities (`utils/retention.py`)** — `cap_log_file`
  (front-truncate with hysteresis) and `prune_directory` (by count/age),
  now applied to every previously-unbounded `untracked/` writer:
  `transcript_archiver` transcripts (40 archives / 14 days), the four
  append-only daemon writers (`hook-errors.log` rotation backups,
  `stop-events`/`notifications`/`subagent_completions` JSONL front-caps),
  the ccy supervisor `decision.log` (inline 4 MB cap), and the three
  per-session runtime dirs (`thread-registry`/`context-sidecar`/
  `payload-capture`). New config options (all ON by default with sensible
  defaults): `transcript_archiver.max_archives`,
  `transcript_archiver.max_archive_age_days`,
  `notification_logger.max_log_bytes`,
  `subagent_completion_logger.max_log_bytes`.
- **Shared-daemon reuse now reaps too** — closed a gap where a second
  session reusing an existing daemon skipped the retention/reaper pass.
- **Venvs surfaced, never auto-deleted** — an advisory on daemon start
  points at the existing guarded `prune-venvs` command instead of
  automatically removing old venvs.

### Fixed

- **ccy supervisor double `/compact` injection.** A host↔policy-worker IPC
  stale-reply desync let a delayed reply from a prior tick be applied
  against a newer tick, injecting `/compact` twice back-to-back. Fixed
  with per-request `tick_id` correlation (stale replies are drained and
  discarded), a `host_state` guard in `_apply_decision`, and a 30s TTL
  throttle on the per-tick `/proc` session-id scan.
- **ccy supervisor dry-run marker loop.** In dry-run mode the supervisor
  re-emitted its compaction marker every tick instead of once per session,
  producing repeated fake prompts that woke the agent unnecessarily. Fixed
  with a process-lifetime `_dry_run_fired` latch on `CompactStateMachine`
  (carried through the policy-worker state round-trip) — the first
  dry-run marker fires, all later ticks are suppressed. Armed
  (non-dry-run) mode is unaffected.
- **Symlinked venv could be double-counted and pruned (data loss).** A
  venv directory that was a symlink aliasing the real, in-use venv made
  `list-venvs`/`disk-usage` double-count it and let `prune-venvs` delete
  the live venv the daemon and hook forwarders were actively using.
  Fixed by deduping by realpath, skipping symlink entries, and protecting
  the bootstrap-resolver-active venv (`resolve_existing_venv_python`)
  from ever being flagged or pruned. Also added `types-psutil` to the
  dev extra (a fresh venv failed mypy without it) and re-locked
  `uv.lock`.

## [3.46.0] - 2026-07-20

This is a **minor release** adding a git-upstream-awareness SessionStart
handler and fixing a long-session bug in the ccy PTY supervisor's compaction
injection cap (Plans 00178, 00179, 00180).

### Added

- **`git_upstream_checker` SessionStart handler** (priority 56, advisory,
  on by default in `warn` mode). On each new session it runs a full git
  fetch, computes ahead/behind vs `@{upstream}`, and applies a configurable
  `mode`: `warn` (default — strongly advises `git pull`), `agent-pull`
  (injects a directive so the agent pulls first), or `auto-pull`
  (deterministic `git pull --ff-only` on a clean, non-diverged tree,
  degrading to a warning otherwise). New config options:
  `handlers.session_start.git_upstream_checker.options.mode` and
  `.auto_fetch`.
- **`utils/git_sync.py`** — new 100%-covered module factoring out the git
  fetch/ahead-behind mechanism shared by the handler.
- **Gone-branch cleanup advisory.** When local branches track a remote
  branch that has been deleted, the handler lists them (classified merged =
  safe for `git branch -d` vs not-merged = has unique commits, ask the
  human) and instructs the agent to clean up safely.

### Changed

- **Session-start fetch is now additive.** `git_upstream_checker` runs
  `git fetch --all --no-prune` (explicit `--no-prune`, holding even under
  `fetch.prune=true`) — it never automatically prunes or deletes remote-
  tracking refs or branches.

### Fixed

- **ccy supervisor injection cap was a lifetime cap, not a consecutive-
  failure fuse.** `CompactStateMachine._injections` in
  `.claude/ccy/claude-supervise.py` was cumulative across the whole
  session and capped at 20, so a long-running session's PTY supervisor
  silently stopped driving `/compact` at CRITICAL context after 20
  compactions. The counter now resets on the confirmed-compaction
  transition, restoring its intended purpose as a consecutive-failed-
  injection fuse.

## [3.45.0] - 2026-07-20

This is a **minor release** fixing a false "daemon not running" Stop-hook
block on long Claude Code sessions (Plan 00177).

### Added

- **`CLAUDE_HOOKS_SOCKET_TIMEOUT` env var.** `init.sh` now reads this
  variable (default `30.0`) to control the socket read timeout used when
  forwarding hook events to the daemon, instead of a hardcoded 30s
  constant.
- **`TranscriptReader.load_tail()` bounded tail read.** A new bounded-read
  path caps transcript parsing to the last `_DEFAULT_TAIL_BYTES` (1 MiB) of
  the transcript file instead of loading and parsing the whole file.

### Changed

- **Stop/SubagentStop now fail OPEN on a socket timeout.** A `socket.timeout`
  talking to the daemon is no longer treated identically to a dead daemon —
  the forwarder now reports it honestly ("daemon is ALIVE, do NOT restart")
  and returns `{}` (fail-open) instead of a false `decision:block` "Hooks
  daemon not running" message.
- **`auto_continue_stop` now uses the bounded tail read** instead of
  whole-file transcript parsing, cutting repeated (~9x per Stop dispatch)
  full-file parses down to a fixed-size tail read.

### Fixed

- **False `decision:block` "Hooks daemon not running" on long sessions.**
  Root-caused to two compounding issues: (1) a flat 30s socket timeout in
  `init.sh` that was indistinguishable from a dead daemon, and (2)
  `auto_continue_stop` re-parsing the entire session transcript up to ~9
  times per Stop dispatch, blowing the client's response budget on large
  transcripts. A 150 MB transcript Stop probe went from 30s (timeout) to
  0.72s after the fix.

## [3.44.0] - 2026-07-17

This is a **minor release** adding a Ctrl+Z suspend guard to the ccy PTY
supervisor plus a general supervisor-to-status-line message channel, and
lowering the default status-line refresh interval for snappier idle-updated
segments.

### Added

- **Ctrl+Z (SUSP) guard in the ccy PTY supervisor.** The supervisor
  (`.claude/ccy/claude-supervise.py`) now strips the Ctrl+Z SUSP byte
  (`0x1a`) from stdin before forwarding it to Claude's PTY, so it can never
  suspend the Claude process — closing the upstream footgun where Ctrl+Z
  suspends Claude Code with no easy way back
  (anthropics/claude-code#43596). A belt-and-braces signal guard also
  swallows `SIGTSTP`/`SIGQUIT` (and sets `SIG_IGN` on `SIGTTIN`/`SIGTTOU`)
  if such a signal is ever actually delivered to the supervisor process.
  `SIGINT`/Ctrl+C is deliberately left working so the session can still be
  interrupted normally.
- **General supervisor→status-line transient message channel.** A
  thread-safe, lock-guarded, rate-limited poster writes an atomically
  replaced, TTL-bounded JSON message (with a severity `level`) that the
  status line reads and renders. The first consumer is the Ctrl+Z-ignored
  notice ("use /exit to quit"), rendered attached to the supervisor's own
  top-hat segment as a single status segment — no second top hat — with
  warning-level messages painted black-on-orange for legibility.
- Thread safety is now documented as a first-class concern across the
  supervisor and status-line code (Plan 00173 Phase 0).

### Changed

- **Status-line `refreshInterval` default lowered from 10 to 1** (Claude
  Code's documented minimum) in the daemon's authoritative
  `.claude/settings.json` template, which `install_version.sh` and
  `upgrade_version.sh` copy verbatim into every client project on both
  fresh installs and upgrades. Idle-updated status-line segments (the new
  Ctrl+Z notice, the clock, the multithread indicator) now refresh within
  ~1s instead of trailing up to ~10s. Root cause: Claude Code only
  re-invokes the status command on discrete events (Ctrl+Z is not one)
  plus this optional timer, and the daemon's status render is ~39ms and
  git-cached, so a 1s timer adds negligible overhead. This is a
  `settings.json` template default, not a `hooks-daemon.yaml` key, and
  rolls out automatically via the existing template-overwrite mechanism.

### Removed

- **Standalone `status_message` status-line handler.** Folded into the
  `supervisor_indicator` handler so the Ctrl+Z-ignored notice renders as
  one attached segment on the supervisor's existing top hat instead of a
  second, independent top hat. This is an internal handler consolidation,
  not a loss of user-facing capability — the notice still renders,
  attached to the supervisor indicator.

## [3.43.1] - 2026-07-17

This is a **patch release** fixing a status-line configuration bug and a
supervisor-indicator performance issue introduced in v3.43.0.

### Fixed

- **`status_line` handler `enabled: false` flag was silently ignored.**
  `_build_initialised_controller` (`daemon/cli.py`) built the
  `register_all` handler-config mapping from a hand-maintained event-type
  list that omitted `status_line`, so every status-line handler fell back
  to `enabled: True` regardless of config. This is user-facing: the
  v3.43.0 release notes instructed users to set
  `handlers.status_line.daemon_stats.enabled: false`, but that setting had
  no effect until this fix. Fixed by deriving the event-type set from
  `HandlersConfig.model_fields` (single source of truth) at both the
  mapping builder and the `cmd_config` summary printer, and extracting a
  `_build_handler_config_mapping` helper. New regression tests added in
  `tests/unit/daemon/test_cli_handler_config_mapping.py`.
- **`supervisor_indicator` status-line handler scanned all of `/proc` on
  every render for non-ccy projects.** Added time-throttled negative
  caching so the `/proc` scan is skipped on repeat renders when no ccy
  supervisor is present, eliminating unnecessary per-render cost
  (Plan 00171).
- Completed the `EventKey` literal to the full 31-event catalogue in
  `constants/events.py` with a drift-guard test, and de-duplicated
  StatusLine dual-naming constants (Plan 00171 catalogue nits).

## [3.43.0] - 2026-07-16

This is a **minor release** adding two new status-line handlers
(`supervisor_indicator` and `upgrade_notifier`), width-aware status-line
wrapping, timestamped supervisor-injected messages, and universal hook-event
coverage/wiring across the daemon's lifecycle, task, team, and MCP events
(Plan 00170).

### Added

- **`upgrade_notifier` status-line handler (new, on by default).** Extracted
  from `daemon_stats` (Plan 00167), it shows a "📦 vX → vY" segment whenever a
  newer daemon version is available, reading the same
  `version_check_cache.json` the SessionStart `version_check` handler writes.
  It renders nothing unless an upgrade is genuinely available for the version
  currently running (and ignores a stale cache written before an in-place
  upgrade), so it is safe on by default. Priority 32, right after
  `daemon_stats`' 30.
- **`supervisor_indicator` status-line handler (new).** Shows whether the ccy
  PTY supervisor is actively overseeing the current session, using
  process-grounded detection that survives a missing status file.
- **Width-aware status-line wrapping.** The status line now transports the
  terminal width and wraps segments intelligently instead of truncating or
  overflowing (Plan 00167 Phase 2).
- **Timestamped supervisor-injected messages.** Messages the supervisor
  injects into a Claude PTY are now prefixed with a local date/time stamp.
- **Universal hook-event coverage.** All lifecycle, task, team, and MCP hook
  events are now wired end-to-end with a completeness gate enforcing full
  coverage (`EXPECTED_UNWIRED` reduced to empty); a canonical hook-event
  catalogue and DRY per-event wiring recipe were added to make future event
  additions turn-key (Plan 00170).

### Changed

- **`daemon_stats` no longer renders the upgrade arrow.** The "📦 vX → vY"
  indicator moved to the new `upgrade_notifier` handler; `daemon_stats` now
  shows only the developer health line (uptime, memory, log level, error/block
  counts). Its own default (off) is unchanged. If you enabled `daemon_stats`
  solely for the upgrade arrow, you can now turn it back off — see
  `CLAUDE/UPGRADES/config-changes/v3.43.0.yaml`.
- **Deduped NOOP-reason logging** in the supervisor for improved
  observability (Plan 00168 Phase 1).

### Fixed

- **`supervisor_indicator` survives a missing status file** via
  process-grounded detection rather than relying solely on a status file that
  may not yet exist.
- Ruff `TC002`/`TC003` findings ignored to absorb 0.14 toolchain drift (30
  findings across 24 files) without churning unrelated type-checking imports.
- A time-bomb test in `plan_qa_edit`'s journal checks that hardcoded a date
  was fixed to derive dates dynamically.

## [3.42.0] - 2026-07-15

This is a **minor release** adding a status-line worktree indicator (a tree icon
in the git status section when the working directory is inside a linked git
worktree) and hardening the ccy PTY supervisor
(`.claude/ccy/claude-supervise.py`) so multiple `ccy` terminals in one repo no
longer cross-inject, and so the supervisor can never flood a live Claude session
with its own error output. (Plan 00166)

### Added

- **Status-line worktree indicator.** The `git_branch` status handler now
  detects when the working directory is inside a git *linked worktree* (created
  via `git worktree add`) and signals it two ways: the branch name is coloured
  pink (overriding the usual green/orange/grey default-branch colour) and a
  tree icon (🌳) is appended to the git status segment. The main worktree and
  submodules are unaffected. Detection is filesystem-only — it reads the
  worktree's `.git` file rather than forking git — so it adds zero subprocess
  calls to the status-line render hot path.

### Fixed

- **Cross-terminal compaction injection.** Two `ccy` terminals in the same repo
  share one bind-mounted `untracked/context-sidecar/` directory but run in
  separate containers/PID namespaces. The supervisor "actuator" previously
  matched compaction signals and foreground sidecars by freshness (first fresh
  file wins), never by session identity — so a compaction in terminal B could
  make terminal A resume off B's signal, injecting a stray `continue` into the
  wrong Claude PTY. The actuator now resolves its own session identity from
  `/proc/<pid>/environ` (`CLAUDE_CODE_SESSION_ID`, namespace-scoped) and filters
  every signal/sidecar read to sessions it actually owns. Fail-safe: an empty
  own-session set acts on nothing rather than guessing. Verified with a live
  two-terminal dogfood (B compacts, A stays clean).

### Changed

- **Policy-worker error safety net — the supervisor never floods the PTY.** The
  policy worker's stderr is now redirected to a file
  (`untracked/.../claude-supervise-worker.err.log`), never the inherited
  terminal, and a single tick's exception (or a host/worker version skew after a
  hot-reload) can no longer kill the worker or leak a traceback to the live
  session: it is caught, the traceback is written to that file, and a safe NOOP
  tick is emitted so the host still gets a reply. Applies to
  `PolicyWorker.start` (Popen `stderr`), the `--worker` entrypoint
  (self-redirect on start), and the per-tick guard in `run_worker`.

## [3.41.1] - 2026-07-15

This is a **patch release** fixing the `pipe_blocker` handler's `echd-capture`
recommendation so it always resolves to a runnable path in client installs,
plus two installer permission-safety fixes.

### Fixed

- `pipe_blocker` now recommends a resolvable, absolute deployed path to
  `echd-capture` (self-healing a lost exec bit via `chmod`, logged on
  failure) instead of a bare command name that could be missing from PATH in
  client installs; falls back to the always-works temp-file redirect when the
  helper cannot be resolved at all. `hooks_deploy.sh` now ensures the
  vendored helper is executable at deploy time (mirrors
  `set_hook_permissions`; handles `core.fileMode=false` checkouts). The
  injected CLAUDE.md pipe-blocker guidance was aligned to match — it now
  directs users to the absolute helper path from the block message rather
  than a bare `echd-capture` command that may not be on PATH.
- Installer only marks its own hook entrypoints executable, instead of
  touching unrelated files during install (Issue #4).
- Fixed a nested-install-check false positive that blocked consumer projects
  performing a manual install (Issue #3).

### Changed

- Internal: black formatting normalisation of pre-existing long lines and
  regression test line splits touched by the Issue #3/#4 fixes.
- Docs: codified the report-handling standing rule (reports in `untracked/`
  must be cleaned up or tracked into a plan folder, never left in limbo) in
  `CLAUDE.md`.
- Plan 00164 (ccy supervisor lifecycle + upgrade clarity) and Plan 00165
  (install permission bug fixes) marked Complete and archived.
- Plan 00166 opened to investigate supervisor multi-terminal session
  isolation (root cause + hypotheses only; no shipped code in this release).

## [3.41.0] - 2026-07-14

This is a **minor release** delivering ccy supervisor lifecycle and upgrade
clarity improvements (Plan 00164): a startup banner + spinner, stale-supervisor
detection, a restartable policy-worker split for hot-reloading supervisor
decision logic, truthful upgrade transition messaging, and a fix for the
supervisor compact-injection loop repeatedly re-queuing ignored `/compact`s.
Also ships the `echd-capture` output-capture helper referenced by the
`pipe_blocker` handler's guidance.

### Added

- ccy supervisor startup banner + spinner shown on launch, with an opt-out
  (`CLAUDE_SUPERVISE_NO_BANNER`) and automatic skip when stderr is not a TTY
  (Plan 00164 Phase 2).
- Stale running-supervisor detection: `ccy_supervisor_integrity` now compares
  the running supervisor's source fingerprint against the on-disk file and
  advises restarting ccy when a daemon upgrade shipped a newer supervisor
  (Plan 00164 Phase 3).
- Restartable policy-worker split: the ccy supervisor's decision logic now
  runs in a separate `--worker` subprocess that hot-reloads on a fingerprint
  change without disturbing the wrapped `claude` PTY session, with a bounded
  read timeout and an in-process fallback; opt-out via
  `CLAUDE_SUPERVISE_NO_WORKER` (Plan 00164 Phase 4).
- `scripts/echd-capture` — pipe a command's output through it to capture the
  full output to a file while printing only a bounded tail (or `--head N`)
  preview plus the capture file path; the `pipe_blocker` handler now
  recommends it as the preferred alternative to piping into `tail`/`head`
  (Plan 00164 Phase 6).

### Changed

- Upgrade messaging is now truthful: client upgrades report the real
  installed→target version transition read from the venv's
  `.daemon-version` stamp, instead of unconditionally claiming "already at
  version X" (Plan 00164 Phase 1).

### Fixed

- Supervisor compact-injection loop: the supervisor no longer re-injects a
  `/compact` while one is already queued (which produced 4-5 stacked ignored
  compactions in the field). It now fires `[esc]` repeatedly at 60-second
  intervals for any red-context band, capped at `CompactPolicy.max_escapes`,
  to flush the queued compaction (Plan 00164 Phase 5).
- `upgrade_transition.sh` helper output capture corruption from multiple
  competing `printf` calls, consolidated to a single terminal printf.
- `ccy_supervisor_integrity._read_supervisor_status` now returns an empty
  dict (a falsy "no supervisor advertised" default) instead of `None` when
  the status file is absent or unreadable, removing a return-none-on-error
  shape flagged by the error-hiding QA audit.
- Policy-worker split: the PTY host now holds the single authoritative
  compaction state machine, ships it to the worker each tick, and adopts the
  worker's returned state — so a worker stall, restart, or hot-reload can no
  longer leave the in-process fallback running on stale state and injecting a
  duplicate `/compact` (Plan 00164 Phase 4).

## [3.40.0] - 2026-07-14

This is a **minor release** delivering **first-class plan journalling** (Plan
00163): every plan folder can carry a `JOURNAL/` of append-only, per-day
`NNNNN-Journal-YY-MM-DD.md` files — a chronological activity log (findings,
decisions, dead-ends, hand-off state) complementary to `PLAN.md`. The daemon
supports it through the existing plan_qa surfaces (no new handler, no new
event), all advise-first, and it ships enabled-by-default with the template and
reference doc deployed to client projects. Also ships the opt-in
`idle_housekeeping_advisory` beta handler (Plan 00161), makes `daemon_stats`
opt-in, wires the previously-dead `enable_hello_world_handlers` flag (Plan
00162), and supervisor/robustness fixes (Plan 00160). No breaking changes.

### Added

- **First-class plan journalling (Plan 00163)** — a per-plan `JOURNAL/`
  subfolder of append-only, per-day `NNNNN-Journal-YY-MM-DD.md` files, the
  canonical plan activity log complementary to `PLAN.md`. Six advise-first
  checks ride the three existing plan_qa surfaces: `journal-dayfile-naming` and
  `journal-append-only` (edit stage), `journal-folder-present` and
  `journal-freshness` (sweep stage), and `journal-entry-with-progress` and
  `journal-completion-entry` (commit gate). Only `journal-dayfile-naming` can
  ever ratchet to block. `mkplan.bash` scaffolds `JOURNAL/` plus a seeded day-1
  file; install/upgrade seeds a client-owned `_JOURNAL_TEMPLATE_.md` (the
  marker that gates that scaffolding) and a `PlanJournalling.md` reference.
  Config under `plan_workflow.qa.journal.*` (`enabled`, `mode`, `dir_name`,
  `freshness_days`, `enforce_on_completion`, `grandfather_before`). Enabled by
  default; completed/legacy plans are never nagged (the presence check is
  In-Progress-only) and new plans are born with a journal.
- **`idle_housekeeping_advisory` beta handler (Plan 00161)** — opt-in (OFF by
  default) `UserPromptSubmit` handler that, after repeated no-op
  failsafe-recovery ticks on a demonstrably idle session, suggests a bounded
  REPORT-ONLY housekeeping mode: dispatch specialist sub-agents that run
  read-only audits and write shareable markdown reports (default
  `untracked/reports/`). Never auto-fixes or auto-commits; yields instantly to
  real work. Options: `noop_threshold`, `max_passes_per_session`,
  `reports_dir`, `custom_guidance_doc`, `custom_guidance_mode`.

### Changed

- **`daemon_stats` status-line element now opt-in (OFF by default)** — the
  daemon-health line (uptime, memory, last error, log level) is a
  developer-facing diagnostic, so it now defaults disabled. The separate
  `version_check` upgrade notifier is unaffected. Existing configs that
  explicitly enable it keep the line.
- **`daemon.enable_hello_world_handlers` flag now wired (Plan 00162)** — the
  flag (default false) previously gated nothing, so the 10 `hello_world` test
  handlers loaded in every project and injected `✅ <event> hook system active`
  context (which on `Stop` cost an extra idle turn). They now load only when the
  flag is opted in. Observable effect after upgrade: those confirmation messages
  stop appearing.
- **Plan template: `## Notes & Updates` → `## Delivery & Milestones` (Plan
  00163)** — the free-form diary stream moves to `JOURNAL/`; `PLAN.md` keeps a
  thin curated milestone/commit-hash stub. Existing plans are never rewritten.

### Fixed

- **`markdown_organization` misdetected daemon-owned template/snapshot files as
  plans** — writing a dot/underscore-prefixed daemon-owned file (e.g. the
  `.plan-template-default.md` snapshot) was mistaken for a Claude Code plan-mode
  save, scaffolding a bogus plan folder and bumping the plan counter.
  Dot/underscore-prefixed files are now excluded.
- **Supervisor foreground-identity and dead-file reaping (Plan 00160)** — the
  ccy supervisor now guards compaction on the foreground thread and reaps dead
  sidecar/signal files each tick; resume gates on `work_idle` so the post-compact
  continue is not dropped.
- **Plan README `Active` statistic drift** — recounted (17 → 19).

## [3.39.0] - 2026-07-13

This is a **minor release** delivering the multithread status-line indicator
(Plan 00158): a new `🧵 Y/X` status segment showing the current thread's
stable rank among the live Claude Code sessions sharing one daemon (Agent
View background threads), plus a toggleable payload-capture debugging
mechanism used to dogfood it. Also includes Plan 00157 review followups.
No breaking changes, no new required config keys.

### Added

- **`🧵 Y/X` multithread indicator status-line handler (Plan 00158)** — new
  `MultithreadIndicatorHandler` renders the current thread's stable rank (`Y`)
  among the live sessions (`X`) sharing one daemon, as the FIRST status-line
  segment (priority 2). It is default-ON but SILENT when only one session is
  live, so single-thread users never see it. Backed by a pure
  `thread_registry` module: per-session heartbeat keyed by `session_id`,
  atomic tmp+`os.replace` writes, stale-session pruning, and stable ranking
  by first-seen order. Excludes Claude Code's pre-warmed background "spare"
  PTY hosts and agent/subagent sessions (any session with a truthy
  `agent_type`) so they never inflate the count.
- **`refreshInterval: 10` added to the recommended/dogfood `statusLine`
  settings (Plan 00158)** — keeps the status bar live and the multithread
  count accurate while idle on a background agent.
- **New `session_name` protocol field (Plan 00158)** — surfaces the Claude
  Code session name where available for status-line and diagnostic use.
- **Toggleable daemon-side `daemon.payload_capture` debug mechanism (Plan
  00158)** — config-driven, off by default; captures raw hook payloads to
  disk for debugging the Agent View / status-line contract. Used to dogfood
  the multithread indicator above; disabled again once the feature shipped.

### Changed

- **Plan 00157 followups** — v3.38.0 review followups merged, including
  minor fixes to the `git_branch` status-line handler.

### Fixed

- Minor fixes identified during the Plan 00157 v3.38.0 review (see Plan
  00157 for details).

## [3.38.0] - 2026-07-13

This is a **minor release** delivering a daemon performance-tuning wave
(Plans 00154-00156): research into whether a Rust rewrite would beat a
tuned Python daemon (conclusion: stay on Python), several hot-path wins on
the daemon and bash-forwarder side, and removal of dead code. No breaking
changes, no new opt-in config keys, no changed defaults.

### Added

- **`CLAUDE/Performance/` documentation hub (Plan 00154)** — research
  comparing a potential Rust daemon rewrite against tuning the existing
  Python daemon, baseline measurements, benchmark methodology, and the
  recommendation to stay on a tuned Python implementation. Documentation
  and benchmarks only — no runtime behaviour change.
- **Short-TTL render cache for the status-line git-branch segment (Plan
  00155, T4)** — `handlers/status_line/git_branch.py` now caches its
  rendered segment for a short TTL so a burst of status-line renders in
  quick succession does not re-run `git` on every render.

### Changed

- **`is_hooks_daemon_repo` is memoised (Plan 00155, T1)** — previously
  forked a `git` subprocess on every Bash tool call to determine whether
  the current repo is the daemon's own self-install checkout; now computed
  once and cached.
- **Hook transport no longer requires `jq` (Plan 00156, T2)** — `init.sh`'s
  forwarder now encodes the `{event, hook_input}` payload sent to the
  daemon via a small `python3 -c` encoder (event name via argv, payload on
  stdin — control-character safe) instead of shelling out to `jq`. `jq` is
  no longer a dependency of the hot hook-dispatch path.
- **`init.sh` hot path slimmed (Plan 00156, T3)** — the portable-bash tier
  of the hook forwarder was trimmed to reduce per-invocation overhead.
- **`emit_hook_error`'s jq-less fallback hardened (Plan 00156, Fable review
  F1-F7 follow-up)** — the error-reporting fallback path now encodes its
  JSON via `python3`/`json.dumps` with values passed through argv (no shell
  injection, valid JSON even for adversarial hook input) and mirrors the
  `jq` path's decision policy: Stop/SubagentStop fail **closed**
  (`decision: block`), all other events fail **open**. Also adds a
  payload-specific advisory for malformed hook input reassuring the agent
  the daemon is likely healthy and should not be restarted, and a stderr
  diagnostic when the status-line transport itself fails.

### Removed (internal cleanup — no user-facing change)

- **Legacy one-shot hook entry-point package deleted (Plan 00155, Phase
  3)** — `src/claude_code_hooks_daemon/hooks/*.py` (`pre_tool_use.py`,
  `post_tool_use.py`, `session_start.py`, etc.) and their tests were
  removed, along with the now-dangling `[project.scripts] claude-hooks-daemon` console-script entry in `pyproject.toml`. This
  package was dead code superseded by the socket-daemon architecture years
  ago. **The live hook path is unchanged**: bash wrappers still talk to the
  Unix-socket daemon, which still dispatches through `FrontController`, and
  the daemon CLI (`python -m claude_code_hooks_daemon.daemon.cli ...`) is
  untouched. No capability is removed, no config changes, no upgrade
  action required.

## [3.37.0] - 2026-07-12

This is a **minor release** refining the ccy PTY supervisor's auto-`/compact`
behaviour into a graduated, three-band escalation and adding an additive
plan-QA allowlist for legitimate non-plan files at the plan root. v3.36.0 made
the supervisor inject `/compact` promptly on red — good for keeping context
bounded, but it could interrupt an in-progress turn. This release restores the
old "wait for a lull" politeness at the red band while keeping prompt injection
and the ESC-flush for the more urgent bands. All backwards compatible; one new
opt-in `hooks-daemon.yaml` key (`plan_workflow.qa.extra_root_files`, default
empty = no behaviour change).

### Added

- **Graduated supervisor compaction bands** (Plan 00152) — the supervisor now
  escalates its `/compact` response in three bands keyed on context depth
  instead of firing identically across the whole red range:
  - **Red band `[red, midpoint)`** — *patient*: waits for the child's output to
    settle (a `work_idle` quiet window, default 3s) before injecting `/compact`,
    restoring the pre-v3.36.0 "blocked whilst things were happening" behaviour so
    an active turn is never interrupted mid-burst.
  - **Elevated band `[midpoint, critical)`** — prompt injection: injects
    `/compact` immediately even mid-turn (the v3.36.0 behaviour), where midpoint
    is `(red + critical) // 2` (200k-window 83%, 1000k-window 50%).
  - **Critical band** — injects `/compact` **and** retains the ESC-key flush
    fallback, now reserved for the critical tier only.
- **`compact_urgent` midpoint band in the shared classifier** — `context_tiers.py`
  gains `compact_urgency_pct()` / `is_compact_urgent()` (single source of truth
  for the midpoint), surfaced through the context sidecar as `compact_urgent` so
  the supervisor reads the band rather than recomputing thresholds.
- **`plan_workflow.qa.extra_root_files`** (Plan 00153) — a new additive allowlist
  of extra non-plan filenames permitted at the plan root, layered on top of the
  built-in accepted set (`README.md`, `CLAUDE.md`, `mkplan.bash`, `_TEMPLATE_.md`).
  List a legitimately-placed non-plan file (the motivating case is a sourced
  `_planlib.bash` helper shared by plan orchestrator scripts) so the
  structure-archive-dirs plan-QA check no longer reports it as a stray file on
  every session start and commit. Matching is by exact filename; default empty
  list, so absent config nothing changes.

### Changed

- **Supervisor child-output activity tracking** — the forwarding loop now records
  master-fd output activity (`OutputActivity`) and computes a `work_idle` signal
  so the patient red band can defer injection until the child has been quiet for
  the settle window. The ESC-flush is now gated on the critical tier rather than
  firing across the red range.

## [3.36.0] - 2026-07-11

This is a **minor release** hardening the ccy PTY supervisor's auto-`/compact`
behaviour on busy threads and adding a **CRITICAL** context tier above red. The
headline fix is the root cause of context climbing unbounded on active sessions:
the injection tick was starved during continuous I/O and never evaluated the
context poll, so no tier — however high — was ever acted on mid-burst. Alongside
the fix, a new CRITICAL tier drives more aggressive compaction (cooldown bypass),
surfaces a literal `COMPACT NOW` call-to-action in the status line, and the
supervisor gains an ESC-flush fallback plus human-`/compact` de-duplication. All
backwards compatible; no new `hooks-daemon.yaml` config keys.

### Fixed

- **Supervisor tick starvation on busy threads** — the `/compact` injection tick only ran when `select()` timed out, so during a continuous busy burst (steady master-fd output) the context poll was never evaluated and context climbed unbounded past red. The forwarding loop now schedules ticks on a monotonic fixed interval independent of I/O activity, so the poll fires on cadence and red/critical context is actually acted on mid-burst. This is the true root cause behind "the supervisor seems hesitant to inject the compact on busy threads".
- **Supervisor double-fired `/compact` over a queued human `/compact`** — when a human had already typed `/compact` (queued but not yet fired), the supervisor's own injection raced it and triggered Claude Code's `AbortError: Compaction canceled`. The state machine now detects a submitted human `/compact` and transitions to AWAIT without injecting, deferring entirely to the human's compaction.

### Added

- **CRITICAL context tier above red** — a new highest tier in the shared classifier (`context_tiers.py`), the context sidecar, and the status line. Thresholds: 200k-window critical at 90%, 1000k-window critical at 60%. `is_red()` now covers RED **and** CRITICAL so all red-gated behaviour still triggers, with `is_critical()` added for the stricter gate.
- **Status line `COMPACT NOW` call-to-action at critical** — at the CRITICAL tier the status line renders a literal `🛑 COMPACT NOW` (bright, inverted) in place of the coloured circle icon, so an over-full context is impossible to miss.
- **Critical-tier cooldown bypass** — at CRITICAL the supervisor injects `/compact` even inside the post-injection cooldown window, compacting more aggressively exactly when context is dangerously high. Non-critical tiers keep the existing cooldown.
- **ESC-flush fallback for a stuck `/compact`** — Claude Code sometimes queues an injected `/compact` without firing it (only an `[esc]` keypress flushes it). After injecting, if the compact is still queued and unfired for `escape_after_seconds` (default 60s), the supervisor sends a single `[esc]` to flush it, once.
- **`ccy_supervisor_integrity` warns on `deploy_supervisor: false` while armed+present** — when the supervisor is armed and deployed but `ccy.deploy_supervisor` is explicitly `false`, the installer skips deploy on upgrade and the project silently runs an increasingly stale supervisor. The SessionStart advisory now flags this inconsistency with the fix (set it `true`, or disarm `CCY_CLAUDE_WRAPPER`). An absent key still deploys and is not flagged.

## [3.35.0] - 2026-07-10

This is a **minor release** adding a client-configurable path-exclusion escape
hatch to the three content-scanning blocking handlers, so projects (chiefly
QA/linting libraries that must ship fixtures of deliberately-"bad" code) can
exempt specific paths instead of disabling a whole handler. Fully backwards
compatible — no config means unchanged behaviour, apart from `error_hiding_blocker`
gaining the same sane built-in default skips (vendor, node_modules, test
fixtures) its two siblings already had.

### Added

- **`exclude_paths` glob option on `security_antipattern`, `qa_suppression`, and `error_hiding_blocker`** — each handler now accepts `options.exclude_paths: [glob, …]` (gitignore-style, with correct zero-or-more-segment `**` semantics) to exempt matching Write/Edit targets from scanning. Backed by one shared stdlib-only glob→regex utility (`utils/path_exclusion.py`) with a compiled-pattern cache; no new runtime dependency.
- **Project-level `daemon.exclude_paths` default** — set once under `daemon:` and all three content blockers inherit it (unioned with each handler's own `exclude_paths`), giving a single source of truth for "exempt these paths everywhere". Plumbed through the config model → CLI → controller → registry → `Handler` slots, mirroring the existing `daemon.languages` injection.

### Changed

- **`error_hiding_blocker` now skips vendor/node_modules/test-fixture dirs by default** — previously it was the only one of the three content blockers with no built-in skip set and scanned everything. It now ships the same `_DEFAULT_EXCLUDE_GLOBS` defaults as `security_antipattern` and `qa_suppression`, reducing false positives on fixture and vendored code. This is the sole behavioural change absent any config.

## [3.34.2] - 2026-07-10

This is a **patch release** fixing two High-severity bugs: a Stop-hook
false-positive that forced duplicate stop explanations, and an ANSI-poisoning
regression that left the v3.34.1 ccy supervisor permanently unable to inject.
No breaking changes; no new config keys.

### Fixed

- **Stop handler wrongly denied a valid explained stop right after `/compact` (double `STOPPING BECAUSE:`)** — `auto_continue_stop`'s current-turn resolver treated any complete final message older than the 4-second staleness threshold as a suspected stale *previous* turn and polled for a newer message to supersede it. When the current turn's final message was itself the latest (routine right after a `/compact`, where it is already several seconds old by the time the Stop hook fires), no successor ever arrived, the poll returned `None`, and the handler fell through to the default branch — denying a perfectly valid `STOPPING BECAUSE:` stop as "unexplained" and forcing the agent to repeat its stop line. `_resolve_current_turn_message()` now falls back to trusting an unsuperseded complete tail instead of returning `None`; a genuine newer message is still adopted whenever one exists (leak protection preserved and tested).
- **ccy supervisor never injected `/compact` in a real terminal — empty-input-box guard poisoned by ANSI sequences (Bug C)** — the v3.34.1 empty-box guard counted terminal-**generated** escape sequences (focus events `ESC[I`/`ESC[O`, cursor-position and device-attribute reports, mouse tracking) as typed content. Those bytes are never cleared, so a single window-focus switch left the input box modelled "non-empty" for the whole session and **every** injection tick was deferred (28 deferrals, 0 injections in the field) — the armed supervisor's core auto-`/compact`-on-red feature was inert in any focus-switching terminal. `HumanInputLine.feed()` now runs a streaming ANSI state machine that consumes whole control sequences (CSI, SS3, OSC/string, even when split across `read()` chunks) as non-content, while still counting real box content: printable keystrokes, bracketed-paste payload (`ESC[200~`…`ESC[201~`), and up/down history-recall arrows. The conservative bias is preserved — unrecognised control bytes and UTF-8 still count, and malformed sequences fall back to ground without swallowing later content.

## [3.34.1] - 2026-07-10

This is a **patch release** fixing two High-severity bugs in the Plan 00135 PTY
supervisor (`.claude/ccy/claude-supervise.py`), both surfaced once v3.34.0 made
the supervisor actually run in client projects. No breaking changes.

### Fixed

- **Supervisor polled the wrong context-sidecar directory in normal client installs (Plan 00149, Bug A)** — `_default_sidecar_dir()` hardcoded the self-install layout (`{project}/untracked/context-sidecar`), but the daemon writes the sidecar install-mode-aware to `daemon_untracked_dir()/context-sidecar` — which in a normal client install is `{project}/.claude/hooks-daemon/untracked/context-sidecar`. The two only coincide in the daemon's own repo, so in **every real client install** the supervisor polled a directory the daemon never wrote and its compact-trigger loop was permanently inert (armed or dry-run) — a silent no-op masked because all prior testing ran in self-install/dogfood. The supervisor now mirrors the daemon's own install-mode detection (self-install iff `{project}/src/claude_code_hooks_daemon` exists) and resolves the same directory the daemon writes to, in both modes.
- **Supervisor could inject into a non-empty input box and submit it (Plan 00149, Bug B)** — the supervisor was observed pasting its injection (`/compact`, `continue`, or the dry-run marker) into an input box the human had partially typed into, then submitting the corrupted mix of bot and human text. It now tracks the human input-line state from the operator stdin bytes it already forwards and gates **every** injection path on that line being empty: a non-empty box defers the tick (logged `injection deferred: input box not empty`) and retries when the box is empty again — no latch, no cooldown burn, the compaction signal is kept. Supervisor-injected keystrokes bypass the input-activity recorder, so the bot's own typing can never mark the box non-empty. The model is deliberately conservative (any unrecognised byte counts as content) so a false "non-empty" only defers, while a false "empty" — the corrupting case — is avoided.

## [3.34.0] - 2026-07-10

This is a **minor release** that makes the v3.33.0 ccy supervisor auto-deploy
(Plan 00148) actually work end-to-end and enforces its correct setup. v3.33.0
deployed `claude-supervise.py` but never **armed** it, and projects with a
blanket-`*` `.claude/ccy/.gitignore` silently ignored the deployed files, so in
client projects the supervisor was a no-op that never reached teammates. Now the
deploy **deploys, arms, and keeps the files trackable**, and a new SessionStart
advisory handler detects the brick-risk states an armed-but-misconfigured
supervisor can create. No breaking changes.

### Added

- **`ccy_supervisor_integrity` SessionStart handler (Plan 00148)** — When a ccy project's supervisor is **armed** (`.claude/ccy/ccy.env` exports `CCY_CLAUDE_WRAPPER` referencing `claude-supervise.py`), this advisory handler warns — never blocks — if the setup is brick-risky: the script is **missing**, **not executable**, or **git-ignored** (so it never reaches teammates and `ccy` launches break). Silent for non-ccy projects and un-armed setups. Enabled by default (opt out with `handlers.session_start.ccy_supervisor_integrity.enabled: false`).

### Changed

- **ccy deploy now keeps the supervisor files trackable (Plan 00148)** — After deploying/arming, `install/ccy_supervisor.py` appends whitelist exceptions (`!claude-supervise.py`, `!ccy.env`, `!.gitignore`, `!Dockerfile`) to an **existing** `.claude/ccy/.gitignore` so the common blanket `*` ignore no longer silently drops the supervisor from the repo. It does not fabricate a policy file when none exists — only the files we own are made trackable, never the rest of the project's ignore policy.

### Fixed

- **ccy supervisor auto-deploy did not arm `CCY_CLAUDE_WRAPPER` (Plan 00148)** — `install/ccy_supervisor.py` now writes/refreshes a self-locating, armed `CCY_CLAUDE_WRAPPER` export in `.claude/ccy/ccy.env` after deploying `claude-supervise.py`, so the supervisor introduced in v3.33.0 actually runs instead of sitting deployed-but-inert. The armed line self-locates via `${BASH_SOURCE[0]}`, so one line serves both the podman `/workspace` mount and an arbitrary LXC project dir. Arming is idempotent and skipped when the wrapper is already set (or deliberately commented out); `ccy.deploy_supervisor: false` still opts out of both deploy and arm.

## [3.33.0] - 2026-07-10

This is a **minor release** delivering an event-driven compact-and-resume PTY supervisor system (Plan 00135) and its auto-deploy pipeline (Plan 00147): a standalone, stdlib-only `claude-supervise.py` watches a daemon-written context-state sidecar and, when context goes RED and the session is idle, injects a real bot-chromed `/compact` and auto-resumes with `continue` once compaction completes — closing the loop between "context is getting full" and "someone actually acts on it." The daemon becomes the sensor via three new handlers (`context_sidecar`, `context_tiers`, `compaction_signal`); a new tri-state `ccy.deploy_supervisor` config flag auto-deploys the supervisor into a project's `.claude/ccy/` on install and upgrade. Also hardens `auto_continue_stop` against rhetorical continue-questions smuggled inside explained stops and a stale previous-turn tail misjudgement, and collapses repeated nitpick advisories (dismissive/hedging language) to one per category per session.

### Added

- **Event-driven compact-and-resume PTY supervisor system (Plan 00135)** — A new standalone, stdlib-only `claude-supervise.py` transparently wraps a Claude Code PTY session and implements a Decision-H state machine: it watches a context-state sidecar written by the daemon, and when context reaches the RED tier while the session is idle, it injects a bot-chromed `/compact` slash-command and, once the daemon signals compaction has completed, auto-injects `continue` to resume work with zero human intervention. The daemon acts purely as the sensor — three new handlers close the loop:
  - **`context_sidecar`** (Status, priority 12) — Writes an observe-only context-state sidecar file consumed by the supervisor; never blocks, never mutates the session.
  - **`context_tiers`** (shared classifier module) — Single source of truth for the green/amber/red context-tier thresholds, consumed by both the status line and the sidecar writer so tier boundaries can never drift apart.
  - **`compaction_signal`** (PreCompact, priority 20) — Writes a `<session>.compacting` signal file the supervisor polls to detect when compaction has actually finished, so `continue` is only injected once compaction is truly done.
  - Tracked `.claude/ccy/ccy.env` declaratively enables the supervisor per-project; the supervisor itself never runs inside a self-install daemon clone.
- **`ccy.deploy_supervisor` tri-state auto-deploy flag (Plan 00147)** — New `install/ccy_supervisor.py` module auto-deploys `claude-supervise.py` from the daemon clone into a project's `.claude/ccy/` directory on `install.py` and both `upgrade_version.sh` paths, keeping the standalone script refreshed without manual copying. `true` = deploy/refresh whenever a `.claude/ccy/` directory exists; `false` = never deploy (opt-out); absent (default) = deploy anyway when `.claude/ccy/` exists, and the upgrade advisory recommends setting it `true`. Self-install mode always no-ops. See `CLAUDE/UPGRADES/config-changes/v3.33.0.yaml` for the full migration note.
- **Hard-block rhetorical continue-questions in explained stops (Plan 00146)** — `auto_continue_stop`'s Branch 2 confirmation-question detection now recognises a `STOPPING BECAUSE:`-prefixed message that smuggles a rhetorical "want me to continue?"-style question (new `_CONTINUE_VERBS` list) and blocks it the same way an unprefixed tautological question is blocked — the explanation prefix no longer exempts a stop from the anti-rhetorical-question rule.

### Changed

- **Nitpick advisories now dedupe to one per category per session** — `nitpick/dismissive_language.py`, `nitpick/hedging_language.py`, and `stop/dismissive_language_detector.py` previously re-injected the same advisory on every matching stop/turn within a session. They now collapse repeated matches of the same phrase set to a single advisory per session, cutting redundant context noise.

### Fixed

- **`auto_continue_stop` misjudged a stale previous-turn tail as the current stop** — Found while building the Plan 00135 supervisor's auto-resume path: the handler could mistake leftover state from an earlier turn for the live stop event, causing an incorrect re-entry decision. Fixed with a regression test pinning the correct turn-boundary detection.

## [3.32.0] - 2026-07-07

This is a **minor release** that adds a new plan QA system (Plan 00144): a validation core plus three enforcement surfaces — edit-time PLAN.md lint, a warn-first cross-file commit gate, and a whole-tree SessionStart drift sweep — backed by a new `plan-qa` CLI subcommand. It also externalises `mkplan.bash`'s plan template so projects can customise it without editing the daemon-owned script, and fixes a status-line bug where the git ahead/behind icons never reflected the real remote state because remote-tracking refs were never refreshed.

### Added

- **Plan QA system (Plan 00144)** — A new validation core (`plan_qa`: `PlanDoc` parser, `PlanTree` scanner, `ReadmeIndex` parser, `GitFacts`, and a full cross-file/single-file check catalogue) backs three new handlers and a new CLI subcommand, all governed by a single shared policy block:
  - **`plan_qa_edit`** (PreToolUse, priority 44) — Lints the would-be content of every `PLAN.md` Write/Edit in real time: a parseable `**Status**:` header from the allowed token set is required on new material, header/body contradictions (e.g. `Not Started` above an all-ticked task list) are blocked, and template task grammar (`- [ ] ⬜ **Task N.N**:`) is enforced. Mode: `edit_mode` (default `block`).
  - **`plan_qa_commit_gate`** (PreToolUse, priority 44) — Checks the STAGED tree against cross-file invariants on every `git commit`: index-at-birth (a new plan folder's README row must be staged in the same commit), terminal-state atomicity (a status flip to Complete/Cancelled/Superseded must carry its `git mv` into the archive dir plus the README row and statistics recount in the SAME commit), plan-number collisions, and row/folder bijection. Ships warn-first (`commit_gate_mode: warn`) — findings surface as advisory context. Commits inside nested/vendor repos or foreign worktrees are exempt.
  - **`plan_qa_sweep`** (SessionStart, priority 57) — Injects one compact whole-tree drift report at the start of each new session (unindexed folders, stale status headers, statistics mismatches); silent when the tree is clean.
  - **`plan-qa` CLI subcommand** — `$PYTHON -m claude_code_hooks_daemon.daemon.cli plan-qa --sweep | --check-staged | --lint <file>` (add `--json` for machine-readable output); `--sweep` exits 1 on findings (CI-able).
  - **`plan_workflow.qa` config block** — Shared policy for all three surfaces: `edit_mode`, `commit_gate_mode`, `sweep_mode`, `completed_dir`, `cancelled_dir`, `staleness_days`, `legacy_plan_allowlist`, `collision_allowlist`, `require_terminal_date`. Legacy plans predating these rules are held to advise-only via `legacy_plan_allowlist`; historic duplicate numbers are tolerated via `collision_allowlist`.
- **`mkplan.bash` externalised plan template (Plan 00144 Phase 5)** — `mkplan.bash` now renders the tracked, client-owned `{plan_dir}/_TEMPLATE_.md` (placeholders `{{PLAN_NUMBER}}`, `{{PLAN_TITLE}}`, `{{CREATED_DATE}}`, `{{OWNER}}`) instead of a skeleton hard-coded inside the script. The daemon seeds the file from its bundled default when missing and never overwrites it, so customisations survive upgrades; the script's built-in skeleton remains only as a fallback when no `_TEMPLATE_.md` exists.
- **`config-changes/v3.32.0.yaml` and `truth-changes/v3.32.0.yaml` manifests** — Document the new plan QA config surface (all four new keys marked `recommended: true`) and the two workflow changes (template externalisation, mechanical plan hygiene enforcement) for the upgrade advisory.

### Fixed

- **Core dispatch: non-terminal `deny` decisions are no longer silently overwritten by a later handler in the chain** — Fixed as part of Plan 00144 while wiring `plan_qa_edit`/`plan_qa_commit_gate` into the PreToolUse chain; deny now wins regardless of handler ordering. Also fixed the `decided_by` footer attribution so it correctly names the handler that produced the final decision.
- **Status line: git ahead/behind icons now reflect the real remote state** — `git_branch` (status line) compared local HEAD against local remote-tracking refs, which are only as fresh as the last manual `git fetch`. A long-lived daemon that never fetched showed "in sync" indefinitely while the remote moved on. The handler now kicks a TTL-gated background `git fetch --quiet` in a daemon thread (new options `auto_fetch`, default `true`, and `fetch_interval_seconds`, default `300`; `GIT_TERMINAL_PROMPT=0` plus SSH batch mode so it never prompts for credentials). The fetch never blocks the render path and tolerates offline use silently; the first render after daemon start always fetches. New `Timeout.GIT_FETCH_BACKGROUND=30` constant.

## [3.31.1] - 2026-07-01

This is an **urgent patch release** that fixes a Sev-1 regression shipped in v3.31.0: a genuine infinite loop on Stop/SubagentStop events that could hang a live session indefinitely until killed. Anyone on v3.31.0 should upgrade immediately.

### Fixed

- **Stop/SubagentStop infinite advisory-context loop (Sev-1 regression from v3.31.0)** — v3.31.0's fix to `HookResult._format_stop_response()` started emitting `hookSpecificOutput.additionalContext` for Stop/SubagentStop ALLOW decisions whenever `context` was non-empty (previously it silently returned `{}` for anything but DENY). Claude Code treats any non-empty `additionalContext` on Stop/SubagentStop as "continue the conversation," regardless of decision. Because `hello_world_stop` (and other unconditional advisory Stop handlers) always contribute non-empty context on literally every Stop event, this created a genuine infinite loop: once one ALLOW-with-context response went out, the daemon kept re-triggering "continue" on every subsequent Stop check forever — confirmed directly in `untracked/stop-events.jsonl`, which showed `stop_hook_active=true`/`decision=allow` repeating with no bound until the session had to be killed. `auto_continue_stop`'s existing re-entry guard (`has_recent_stop_hook_block`) only recognised re-entry after a DENY/block marker, so it never caught this class of loop. Fixed by making advisory (ALLOW) context on Stop/SubagentStop surface only on the first stop check of a run (`stop_hook_active` falsy); any re-entry (`stop_hook_active=true`) with a non-DENY decision now returns an empty response so Claude Code can actually return control to the user. DENY is unchanged — it always surfaces regardless of re-entry. Implemented via a new `stop_hook_active: bool = False` keyword parameter on `HookResult.to_json()`, threaded through from the three dispatch call sites that have access to the raw hook input (`core/front_controller.py`, `daemon/server.py`, `daemon/controller.py`). Verified live against the running daemon socket for both Stop and SubagentStop, and pinned with 4 new regression tests in `test_hook_result.py`.

## [3.31.0] - 2026-07-01

This is a **minor release** that closes a silent fail-open on the observability axis for project-level handlers (Plan 00143): a loud "PROJECT PROTECTION DEGRADED" alert now fires at every session start (and surfaces through `status`/`health`/`check` and the upgrade script) whenever a `.claude/project-handlers/` handler fails to load, so broken protection is never mistaken for active protection. Also fixes a status-line dogfooding bug where the effort bars ignored session-only `/effort` overrides, retires the now-tautological `thinking_mode` status-line segment, and — found during this release's own acceptance testing gate — fixes a core bug where several ALLOW-decision advisory handlers were silently dropping their guidance instead of reaching the user, most notably a genuine gap in `HookResult`'s Stop/SubagentStop formatting that made 4 handlers complete no-ops in production.

### Added

- **`project_handler_load_checker` SessionStart handler — loud project-handler degraded-protection alert (Plan 00143), shipped ENABLED BY DEFAULT (opt-out)** — When a project handler under `.claude/project-handlers/` fails to load (e.g. a daemon upgrade introduced a required method like `get_claude_md` that an older handler does not implement), the daemon has always safely skipped the broken handler and kept the rest running — but previously this was only a `logger.warning` line nobody reads, so a whole session could proceed under the false assumption that all guardrails were active. The running daemon now persists its actual load failures (filename + reason) to a state file on every startup via a new `daemon/project_handler_health.py` module, and this new priority-50 handler reads that state and injects a loud, recurring alert at the start of every session listing each skipped handler, its failure reason, and the fix-then-restart remediation. It stays completely silent when all project handlers load cleanly.
- **CLI degraded-protection signal across `status`/`health`/`check` (Plan 00143)** — `status` prints a loud DEGRADED block when project-handler load failures are persisted; `health` returns a non-zero exit code (with detail) when degraded; `check` includes a project-handler-health section. All three read the same single source of truth as the SessionStart alert.
- **Upgrade-time project-handler validation gate (Plan 00143)** — `upgrade_version.sh` now runs `validate-project-handlers` post-upgrade (Step 16.5) and prints a loud (non-fatal) warning with restart guidance if the upgrade caused a previously-working project handler to stop loading, so regressions are caught immediately instead of silently at the next session.
- **`discover_handlers_with_failures()` in `project_loader.py` (Plan 00143)** — Returns a `ProjectHandlerDiscovery` dataclass (`handlers` + `failures: list[ProjectHandlerLoadFailure]`) capturing load-failure reasons that were previously logged and discarded. `discover_handlers()` delegates to it and keeps its existing signature, so no caller changes are required.
- **`config-changes/v3.31.0.yaml` manifest** — Documents the new `project_handler_load_checker` handler for the upgrade advisory; ships on by default so no `recommended` promotion is needed.

### Changed

- **Status-line effort bars now expand to the full 5-tier scale** — `model_context` (status line) previously rendered a fixed 3-bar scale and collapsed `xhigh` (and anything above `high`) into `high`. It now renders the full `low`/`medium`/`high`/`xhigh`/`max` tier list Claude Code exposes.

### Fixed

- **Status-line effort bars stuck on stale `settings.json` value** — `model_context` (status line) read `effortLevel` only from `~/.claude/settings.json`, which is never updated by a session-only `/effort` slash-command override (only the persisted default is written there). Switching effort mid-session left the bars showing the old tier indefinitely. The handler now reads the live, authoritative `hook_input["effort"]["level"]` that Claude Code sends on every Status event first, falling back to `settings.json` only when that field is absent.
- **`root_recursion_guard`'s own acceptance tests never exercised its real detection logic** — Found during this release's acceptance testing (Plan 00142, shipped in v3.29.0): 2 of the handler's 3 `get_acceptance_tests()` commands wrapped the dangerous scanner invocation in `echo "..."`, the safety idiom most other blocking handlers use for raw substring-matching detection. But this handler tokenizes the command with `shlex` and inspects the first real word of each shell segment, so `echo "find / ..."` makes `echo` the detected command instead of `find` — silently defeating detection and letting the acceptance tests report success without ever exercising the real code path. **Production detection was never affected** — `matches()`/`handle()` were always correctly covered by comprehensive unit tests (`test_matches_dangerous`/`test_does_not_match_safe`) that call the handler directly rather than through a shell-safety wrapper. Fixed the 3 acceptance test commands to use the `false && <real command>` short-circuit pattern (already used by `pipe_blocker`'s own tests) instead of `echo`, and added a regression test (`test_get_acceptance_tests_commands_actually_match_expected_decision`) that round-trips every handler's declared acceptance tests through `matches()` to catch this class of bug for this handler going forward.
- **`global_npm_advisor`'s own acceptance test asserted a message pattern that never appears in the real advisory** — `expected_message_patterns` included `"local install"`, but the actual `handle()` advisory text never contains that phrase. Fixed the pattern to `"npx"` (which the advisory does contain) and added a regression test (`test_get_acceptance_tests_message_patterns_actually_appear_in_handle_output`) that round-trips every declared acceptance test's message patterns through the real `handle()` output.
- **`HookResult`'s Stop/SubagentStop formatting silently dropped ALL non-blocking advisory context — a SEV-level fix affecting 4 handlers.** Per Claude Code's hooks documentation, Stop and SubagentStop accept `hookSpecificOutput.additionalContext` for non-blocking advisory feedback that continues the conversation, in addition to the top-level `decision`/`reason` blocking mechanism. `HookResult._format_stop_response()` never implemented this — it only ever emitted the top-level `decision`/`reason` fields for a DENY, and returned `{}` for any ALLOW decision regardless of `context`. This made the following handlers' advisory guidance a complete no-op in production, silently, for as long as they have existed: `task_completion_checker` (Stop), `hedging_language_detector` (Stop), `dismissive_language_detector` (Stop), and `remind_prompt_library` (Stop + SubagentStop, which also had its message in the wrong field — see below). Fixed `_format_stop_response()` to emit `hookSpecificOutput.additionalContext` whenever `context` is non-empty (regardless of decision), updated the Stop/SubagentStop JSON schemas (`core/response_schemas.py`) to allow the new field, and added regression tests (`test_to_json_stop_allow_with_context_surfaces_additional_context` and siblings in `test_hook_result.py`) that pin the documented contract.
- **Several ALLOW-decision advisory handlers put their user-facing guidance in `reason` instead of `context`, so it was silently dropped.** `HookResult.to_json()` only copies `reason` into the response for DENY/ASK decisions (its own docstring: "Explanation for deny/ask decisions") — an ALLOW decision's `reason` is dropped for PreToolUse, PostToolUse, Stop, and SubagentStop alike; only `context` (`additionalContext`) reaches the user for ALLOW. Found via a full audit prompted by discovering the `npm_command` instance below. Fixed by moving the affected content from `reason` to `context` (in some cases merging a previously-duplicated terse `context` summary with the fuller `reason` text that was actually being dropped), and added `to_json()` round-trip regression tests pinning the fix for each handler:
  - **`npm_command`** (PreToolUse) — the entire "consider creating `llm:` wrappers" advisory (shown to every project without `llm:` scripts in `package.json` — likely the most common case for new adopters) was silently lost.
  - **`lsp_enforcement`** (PreToolUse) — the LSP-tool guidance was lost both in `advisory` mode and on the "allowed after first block" (`block_once`) path.
  - **`task_tdd_advisor`** (PreToolUse) — the detailed RED/GREEN/REFACTOR TDD walkthrough was lost; only a terse 4-line context summary survived.
  - **`validate_eslint_on_write`** (PostToolUse) — the detailed `llm:lint` recommendation (example `package.json` script, full guide link) was lost; only a terse 3-line context summary survived.
  - **`lint_on_edit`** (PostToolUse) — the "lint check timed out" advisory was lost (its sibling "linter not installed" branch was already correct).

### Removed

- **`thinking_mode` status-line handler** — Removed the `ThinkingModeHandler` segment (source, tests, `HandlerID`/`Priority` constants, config templates, example config, and docs). The daemon enforces "always thinking on" via `optimal_config_checker`, so the segment displayed the same On state on every render — a tautology with zero information value. **Backwards-compatible**: the config registry silently ignores unknown handler keys during actual handler registration, so an existing `handlers.status_line.thinking_mode:` block in your `.claude/hooks-daemon.yaml` does not break anything and the daemon still starts fully with all other handlers working normally. You may see a harmless advisory warning from `ConfigValidator` (surfaced in logs and `daemon status`) noting `"Unknown handler 'thinking_mode' at 'handlers.status_line.thinking_mode'..."` until you delete the block — delete it at your convenience; no restart-blocking action is required.

## [3.30.0] - 2026-06-25

This is a **minor release** that adds an explicit `regenerate-docs` daemon CLI command and a `/hooks-daemon regen-docs` skill subcommand for force-regenerating the daemon's generated documentation — `.claude/HOOKS-DAEMON.md` and the `CLAUDE.md` `<hooksdaemon>` guidance block — in one shot without restarting the daemon. Useful for recovering both files after a git merge/rebase conflict leaves them stale or conflict-marked.

### Added

- **`regenerate-docs` daemon CLI command + `/hooks-daemon regen-docs` skill subcommand** — `$PYTHON -m claude_code_hooks_daemon.daemon.cli regenerate-docs` rewrites both generated-doc artifacts from live config + handler metadata in one shot: `.claude/HOOKS-DAEMON.md` (via the existing `DocsGenerator` path) and the `<hooksdaemon>` guidance block inside the project `CLAUDE.md` (via the same `ClaudeMdInjector` the daemon runs at startup, preserving surrounding user content). Unlike `restart`, it regenerates both artifacts without bouncing the running daemon — the explicit recovery path when a git merge/rebase conflict leaves the generated docs stale or conflict-marked. The `/hooks-daemon` skill exposes it as the user-facing alias `regen-docs` (routing to the CLI `regenerate-docs`). Flags: `--include-disabled`, `--output PATH`, `--project-root PATH`.
- **Regression test pinning the `plan_number_helper` counter-read contract** — Added `test_ignores_git_config_counter_read`, asserting the daemon-recommended `git config --local hooksdaemon.latestPlanNumber` counter-read (and batched variants) is never matched or blocked by the `plan_number_helper` handler. Closes a gap where a future broadening of the handler's matcher could silently re-introduce a false block of the very fallback the daemon's own guidance recommends.

### Changed

- **Internal refactor: extracted `_build_initialised_controller(config, project_path)` in `daemon/cli.py`** — Single source of truth for the per-event `handler_config` mapping plus the `controller.initialise()` call, now shared by daemon startup (`cmd_start`) and the new `cmd_regenerate_docs`. Removes a 10-event dict that would otherwise be duplicated across the two call sites and drift. No behavioural change to daemon startup.

## [3.29.0] - 2026-06-24

This is a **minor release** that delivers a two-layer defence against runaway background processes — a blocking `root_recursion_guard` handler that prevents catastrophic recursive filesystem scans before they start, and a `background_process_tracker` PostToolUse handler + `harvest-background` CLI subcommand that surface runaway processes after they start — plus a dogfooding fix to `recovery_cron_advisor` that changes the completion-phase guidance from "delete the cron" to "warn before deleting" (Plan 00142).

### Added

- **`root_recursion_guard` PreToolUse blocking handler (priority 15, Plan 00142)** — Blocks recursive scanners (`grep -r`/`-R`/`-rl`, `ugrep -r`, `rgrep`, `find`, `fd`/`fdfind`, `rg`) whose path argument resolves to a catastrophic root location (`/`, `/proc`, `/sys`, `/home`, `/root`, `~`, `$HOME`). Shipped ENABLED by default (opt-out). Escape hatch: prefix the command with `MUST_SCAN_ROOT_BECAUSE="reason"` for the rare legitimate whole-disk scan. Motivating incident: an orphaned `ugrep -rl "class X" /` ran ~115 minutes at >1000% CPU and survived a context compaction with no protection.
- **`background_process_tracker` PostToolUse advisory handler (priority 28, Plan 00142)** — Detects backgrounded Bash processes (`run_in_background: true`, `&`, `nohup`/`setsid`/`disown`), records them to a per-project JSONL state file, and injects rate-limited guidance advising the agent to create a watchdog cron and run `harvest-background`. Shipped ENABLED by default (opt-out). The daemon never kills — it only surfaces; the agent decides.
- **`harvest-background` daemon CLI subcommand + `daemon/background_harvester.py` module (Plan 00142)** — Scans `ps` output for runaway processes: CPU-breach detection for all processes (catches reparented orphans that lost their PGID) and wall-TTL breach for tracked PGIDs. Reports breaches with `kill -- -<pgid>` remediation commands. Flags: `--max-wall-seconds 600`, `--max-cpu-percent 400.0`, `--min-cpu-runtime-seconds 60`, `--state-file`, `--format`. Exit codes: 0 = clean, 1 = breaches surfaced, 2 = ps error.

### Changed

- **`recovery_cron_advisor` completion-phase guidance changed to warn-before-delete** — The completion-phase message previously advised running `CronDelete` immediately when a plan was marked complete. It now warns first: deleting the cron while the session is still live leaves the session with no recovery coverage if a rate limit or usage limit hits before the session ends. The updated guidance is to keep the non-durable cron running (it dies automatically on session exit) and run `CronDelete` only once the session is genuinely finished with no further work. The canonical recovery-cron prompt is updated to match. No config changes required.

## [3.28.0] - 2026-06-24

This is a **minor release** that adds a `release-notes` CLI subcommand and a `/hooks-daemon release-notes` skill route, enabling any Claude Code session to read per-version release notes on demand (Plan 00141).

### Added

- **`release-notes` CLI subcommand and `/hooks-daemon release-notes` skill route (Plan 00141)** — A new `$PYTHON -m claude_code_hooks_daemon.daemon.cli release-notes` command reads the per-version `RELEASES/vX.Y.Z.md` files bundled with the daemon and prints them in markdown or JSON format. Options: `--latest` (installed version, the default), `--version X.Y.Z` (specific version), `--from A --to B` (range; `--from` exclusive, `--to` inclusive), `--list` (enumerate all available versions), `--format markdown|json`. The pure module `install/release_notes.py` handles discovery and parsing; `cmd_release_notes` in `daemon/cli.py` wires it into the CLI. The `/hooks-daemon` skill exposes the subcommand as `release-notes` so any Claude Code session can run `/hooks-daemon release-notes` (or `release-notes --latest`, `release-notes --list`, etc.) without needing to know the Python path.

## [3.27.0] - 2026-06-23

This is a **minor release** that ships the `recovery_cron_advisor` PostToolUse handler enabled by default (opt-out) and remediates ~78 confirmed deep-review findings across the codebase (Plan 00139 + Plan 00140).

### Added

- **`recovery_cron_advisor` PostToolUse handler — failsafe recovery cron lifecycle advisory (Plan 00139), shipped ENABLED BY DEFAULT (opt-out)** — An advisory-only, never-blocking handler that fires on writes to `CLAUDE/Plan/*/PLAN.md` (and on `mkplan.bash` invocations) across three lifecycle phases: plan creation (advises `CronCreate durable:false recurring:true`), plan progress (rate-limited per-plan reminder to confirm the cron is still running), and plan completion (advises `CronDelete`). The cron is a **failsafe safety net** — it resumes work stalled by external factors (Claude API overload, rate limits, 5-hour usage limits, network failure) — and is explicitly **NOT a heartbeat**: agents must never pace themselves to the cron between units of work. The canonical recovery-cron prompt is included in the handler's CLAUDE.md guidance. Because the handler only fires on plan-lifecycle `PLAN.md` writes, projects that do not use the plan workflow never see it fire. Carries a `config-changes/v3.27.0.yaml` manifest so the upgrade advisory surfaces the new opt-out.

### Fixed

- **Plan 00140: ~78 confirmed deep code-review findings remediated across the codebase** — A worktree-orchestrated deep review identified and fixed findings in six categories:
  - **Safety handler bypasses (5 PreToolUse handlers)** — closed cross-separator bypass patterns in safety handlers that could be evaded via path separator tricks
  - **Daemon repair/restart/socket-race fixes** — corrected repair timeout units, restart abort logic, start socket-race window, and PID-file daemon verification
  - **Core/config validator drift** — fixed footer handler tracking, status schema mismatches, and `to_response_dict` docstring drift
  - **Stop/QA detection anchoring** — anchored QA-failure detection patterns, paired by id, hardened bandit fail-fast, and made transcript reads more robust
  - **Install/upgrade version parsing** — corrected version parsing in upgrade tooling
  - **Detector scoping fixes (LSP, plan, 7 PreToolUse detectors)** — anchored status detection, scoped gh-pr flag checks, narrowed LSP error surfaces, dropped dead code, fixed regex/dead-code issues across seven PreToolUse detectors
- **`daemon_location_guard` false-positive on config-file references** — The handler was incorrectly blocking tool calls that merely referenced the string `.claude/hooks-daemon.yaml` (e.g. reading the config file path), even when no `cd` into that directory was being performed.
- **`plan_number_helper` and `validate_plan_number` false positives (Plan 00138)** — Both handlers were triggering on unrelated commands; fixed pattern anchoring to eliminate false positives.
- **`recovery_cron_advisor` per-plan progress cadence and anchored status detection** — Fixed a cooldown-unit mismatch dogfooding bug (progress reminders fired too frequently); anchored the plan-status regex so completion detection is not confused by partial matches in notes or task lines.

## [3.26.0] - 2026-06-23

This is a **minor release** that remediates an Opus-run SSoT/KISS audit of the install/upgrade/deployment system (Plan 00137), spawned after the v3.25.0 `mkplan` fix. Its headline is the promised follow-up to v3.25.0: the plan workflow is now **opt-in by default** so the shipped default matches the opt-in plan handlers. The rest collapse duplicated sources of truth (Python floor, plan directory, profile lists) to one authority each.

### Changed

- **`plan_workflow.enabled` now defaults to `false` — the plan workflow is opt-in (Plan 00137, F-PLANDEF)** — v3.25.0 made plan-workflow deployment derive from config but left the model default `true`, so a stock install/upgrade scattered `CLAUDE/Plan/` + `mkplan.bash` even though the consuming plan handlers (`plan_number_helper` et al.) ship disabled (deploy ≠ runtime). The default is now `false`, matching the opt-in handlers. **Behaviour change** (the v3.25.0-announced follow-up): opting in is a single field — `plan_workflow: { enabled: true }` — which turns on BOTH the planning handlers' directory feed AND the `CLAUDE/Plan/` + `mkplan.bash` deploy. Clients who opted in the legacy way (a per-handler `track_plans_in_project` option with no top-level `plan_workflow` block) are **preserved**: the config migration still promotes that into an enabled `plan_workflow`. The deploy is non-destructive — disabling never removes an existing `CLAUDE/Plan/`. Carries `config-changes`/`truth-changes` manifests so the upgrade advisory surfaces the change.
- **`plan_workflow.directory` is the single source of truth for the plan directory (Plan 00137, F-PLANDIR)** — The registry already injects `track_plans_in_project` into every planning-tagged handler from the top-level `plan_workflow.directory`, overriding per-handler options. The now-dead duplicate `track_plans_in_project` entries (one annotated "Must match markdown_organization setting") were removed from the shipped example config; both handlers now point at the top-level SSoT. An integration guard asserts no example handler carries a per-handler `track_plans_in_project`.
- **Handler profiles documented as a one-shot install-time seed (Plan 00137, F-PROFILE)** — `HANDLER_PROFILE` seeds the per-handler `enabled:` flags once at fresh-install time; the yaml is the single source of truth thereafter and no upgrade path re-applies a profile. A new regression test proves a profile-seeded `enabled: true` survives the upgrade config-merge (it is preserved as a user customisation even though the new example still ships the handler disabled). The install summary wording no longer implies `HANDLER_PROFILE` is a durable switch.
- **Python minimum version derives from the `pyproject.toml` SSoT during install (Plan 00137, F-PYFLOOR)** — `prerequisites.sh::check_python3` called `find_latest_python` with a hardcoded `3.11` floor and no pyproject argument, so at the next floor bump it would silently accept a too-old interpreter the daemon cannot run. It now raises the floor from `pyproject.toml`'s `requires-python` and derives the `(X.Y+)` diagnostic from the parsed floor; the bare `3.11` remains only as the floor-of-last-resort.

### Fixed

- **Install summary prints the real venv path (Plan 00137, F-VENVSUM)** — The "Installation Complete" summary hardcoded the deleted legacy `untracked/venv/` path; it now prints the actual fingerprint-keyed `$VENV_PATH` the installer created.
- **Handler-profile lists are validated against config keys (Plan 00137, F-PROFLIST)** — The hardcoded `_RECOMMENDED_HANDLERS` / `_STRICT_ONLY_HANDLERS` lists toggled handlers by regex; a renamed or mistyped name that exists in no config silently no-opped. `apply_profile` now logs a warning for any profile handler absent from the target config, and a guard test asserts every profile handler name is declared in the shipped example config.

## [3.25.0] - 2026-06-23

This is a **minor release** that fixes a v3.24.0-and-earlier field bug — the `mkplan.bash` plan-scaffolding script was never deployed on upgrade (and was opt-in-gated on install) even though the daemon's own `plan_number_helper` guidance told agents to run it — by deriving deployment from the config single source of truth and deleting the orthogonal `PLAN_WORKFLOW` env var. It also colour-codes the status-line environment indicator.

### Fixed

- **`mkplan.bash` is now deployed on upgrade, driven by config (Plan 00136)** — The plan-scaffolding script (Plan 00130) was only ever written by `install_version.sh` behind the opt-in `PLAN_WORKFLOW=yes` env var, and was **never deployed by the upgrade path at all** — so any project that upgraded was told by `plan_number_helper` to run `CLAUDE/Plan/mkplan.bash`, a file that did not exist. Deployment is now derived from the config the daemon actually reads (`config.plan_workflow.enabled`) via a single `deploy_plan_workflow_if_enabled` entrypoint, called identically by `install_version.sh` and **both** `upgrade_version.sh` paths (full + idempotent fast path). Two end-to-end acceptance gates now assert `mkplan.bash` is present and executable after a real shell install and upgrade. Reported by downstream client `client-a-infra` (v3.22.0 → v3.24.0).

### Changed

- **`PLAN_WORKFLOW` env var removed entirely — config is the single source of truth (Plan 00136)** — The install-time `PLAN_WORKFLOW=yes` switch was a second, orthogonal source of truth for "is the plan workflow on" that never agreed with the config and never ran on upgrade. It is deleted outright (gate, install-summary line, and customisation hint). Whether the plan scaffold + `mkplan.bash` deploy is now decided solely by `config.plan_workflow.enabled`. **Behaviour change**: because that field defaults `true`, install and upgrade now deploy the `CLAUDE/Plan/` scaffold + `mkplan.bash` by default; a project that does not want it sets `plan_workflow.enabled: false` under the top-level `plan_workflow` config. (A follow-up release, Plan 00137, will reconcile the shipped example-config default with the opt-in plan handlers so deployment becomes opt-in.)

### Added

- **Colour-coded environment indicator in the status line** — The `environment_indicator` segment now renders each runtime in a distinct colour for at-a-glance identification: 💻 desktop = red, 🐳 docker = blue (Docker brand), 📦 podman = bright magenta/purple (Podman brand, lightened for legibility on black terminals), 🧊 lxc = cyan, generic/unknown container = grey. Brand-relevant where a brand colour exists, non-semantic and distinct otherwise; every segment colour-resets.

## [3.24.0] - 2026-06-23

This is a **minor release** that makes upgrades actively promote dormant opt-in features, and — using that mechanism — flips the `allow_untracked_claude_memory` default so untracked Claude auto-memory is **blocked by default**, steering durable knowledge into tracked, reviewed project docs. It also removes the CLAUDE.md formatter churn the daemon's own injector used to cause.

### Changed

- **`allow_untracked_claude_memory` now defaults to `false` (Plan 00133)** — The daemon now BLOCKS untracked Claude auto-memory writes (`~/.claude/projects/*/memory/*.md`, via `Write`/`Edit` and bash `>`/`>>`/`tee`) **by default**, routing durable knowledge into tracked project docs (`CLAUDE.md`, `.claude/rules/*.md`, thin skills, `docs/`). **Reads are always allowed** so existing memory can be migrated. This is a behaviour change for projects that relied on the old default — it is **opt-out**: set `allow_untracked_claude_memory: true` under `markdown_organization.options` to restore the previous always-allow behaviour. A `critical` post-upgrade task (`migrate-untracked-claude-memory`) guides migration; existing memory files are never modified or deleted by the daemon. A single source-of-truth constant (`DEFAULT_ALLOW_UNTRACKED_CLAUDE_MEMORY`) backs both the handler default and the `optimal_config_checker` reconciliation so the SessionStart advisory never contradicts the block.
- **Upgrades now actively recommend enabling dormant opt-in features (Plan 00133)** — The previously-abandoned config-changes advisory is revived, strengthened, and wired into the upgrade flow. Per-version manifests (`CLAUDE/UPGRADES/config-changes/v{X.Y.Z}.yaml`) gain `recommended` / `dormant` / `recommended_value` fields; a `changed` entry now compares the client's actual value against `recommended_value` and surfaces a recommendation-grade `🆕 Recommended — enable these` section (distinct from the quiet `💡 New Options Available` list). `check-config-migrations` is invoked from `skills/hooks-daemon/upgrade.md` (and `scripts/upgrade.sh`, so a bare upgrade run surfaces it too). v3.x manifests are backfilled, and an `UNRELEASED/config-changes/` staging directory plus RELEASING.md governance keeps manifests from rotting again.

### Added

- **`Handler.get_default_enabled()` — code-level opt-in/opt-out SSoT (Plan 00133)** — A concrete base method (default `True` = opt-out) that models whether a handler ships enabled. Opt-in handlers (e.g. `lsp_enforcement`) override to `False`. A drift-guard test asserts the template's `enabled: false` set equals the set of handlers declaring `get_default_enabled() -> False`, so the two can never diverge.

### Fixed

- **No more CLAUDE.md formatter churn from the daemon injector (Plan 00134)** — The mdformat+gfm transform behind `markdown_table_formatter` and `format-markdown` is extracted into one shared `format_markdown_text` (single source of truth), and the CLAUDE.md injector now formats the file after writing its `<hooksdaemon>` block (fail-safe; the content-loss guard runs on the pre-format result). The on-disk block is already formatter-canonical, so the next `Write`/`Edit` to CLAUDE.md no longer produces a spurious reformat diff.
- **`version_check` upgrade notice points to the skill, agent-safely** — The SessionStart "update available" notice now instructs using the hooks-daemon upgrade skill (`Skill tool: skill=hooks-daemon, args=upgrade`) instead of the old manual curl/less/bash steps, phrased so an agent will not try to run a bare slash command as bash.

## [3.23.0] - 2026-06-19

This is a **minor release** delivering two opt-in features: a distributed, git-anchored plan-scaffolding script (`mkplan.bash`) shipped into client projects, and an `allow_untracked_claude_memory` policy that lets a project forbid untracked Claude auto-memory and have the daemon enforce it by blocking the writes — steering durable knowledge into tracked project docs via progressive disclosure.

### Added

- **`allow_untracked_claude_memory` option on `markdown_organization` (Plan 00131; default `true`)** — A project can now forbid untracked Claude auto-memory. With the option `false`, `Write`/`Edit` (and bash `>`/`>>`/`tee` redirect side-doors) targeting `~/.claude/projects/*/memory/*.md` are **denied at the daemon layer** with a specialist message that routes durable knowledge into tracked project docs using progressive disclosure (lean `CLAUDE.md`, `.claude/rules/*.md` with `paths:` globs, thin skills, plain links, single-source-of-truth, no `@`-imports). **Reading memory is always allowed** so existing memory can be migrated. Enforcement is the deterministic block — not a fragile attempt to disable Claude's own memory engine. Default `true` preserves today's behaviour exactly.
- **Distributed `mkplan.bash` plan-scaffolding script (Plan 00130)** — The audited, git-anchored plan-numbering script is now bundled with the daemon and deployed into client projects' plan directory by the installer (wheel `package-data`). It takes a lock, reads the authoritative `hooksdaemon.latestPlanNumber` git counter, allocates the next number atomically, scaffolds `NNNNN-name/PLAN.md`, and advances the counter — so concurrent runs never collide. `plan_number_helper` guidance now names `CLAUDE/Plan/mkplan.bash "name"` as the canonical way to create a plan.

### Changed

- **`optimal_config_checker` reconciled with the memory policy (Plan 00131)** — When `allow_untracked_claude_memory: false` is active, the SessionStart auto-memory check no longer nags to re-enable memory (it reads the policy from config as the single source of truth, fails safe, and frames disabling memory as an optional best-effort step) — so the advisory never contradicts the block. Delivered via TDD with 19 new unit tests; suite at 8,657 passing, 95.1% coverage.

## [3.22.0] - 2026-06-18

This is a **minor release** delivering a leaner SessionStart (advisories now stay silent when everything is healthy) and a new on-demand `cli check` environment audit command, plus a status-line separator consistency fix.

### Added

- **`cli check` environment audit command + `/hooks-daemon` skill `check` subcommand (Plan 00128, Phase 2)** — A new on-demand `$PYTHON -m claude_code_hooks_daemon.daemon.cli check` aggregates the full verbose audit that used to print at every SessionStart: the Claude Code optimal-config checks (max output tokens, bash working directory, effort, thinking, agent teams, auto memory), container runtime, git `core.fileMode`, and hook-registration drift. It reuses the SessionStart handlers' own check logic (single source of truth), is advisory, and always exits 0. Exposed through the `/hooks-daemon` skill as `check` (forwarding to `daemon-cli.sh`) with `check.md` docs and help text.
- **`show_on_session_start` option on `yolo_container_detection` (Plan 00128, Phase 1; default off)** — The container is already surfaced by the status-line environment icon, so the SessionStart banner is suppressed by default; set the option to re-enable it.

### Changed

- **Lean SessionStart advisories — silent when healthy (Plan 00128, Phase 1)** — SessionStart previously printed a wall of "all good" text on every session (~80 lines). The advisories are now silent-when-healthy and speak only when action is needed:
  - `git_filemode_checker` emits only when `core.fileMode=false` (previously always printed the OK / "not a repo" status).
  - `hook_registration_checker` drops the "All checks passed" line; it speaks only on issues (the migration notice is still emitted).
  - `optimal_config_checker` suppresses the 6-setting audit at session start; silent settings-sync enforcement and a one-line notice on an actual write are retained. The verbose audit moved to `cli check`.
  - `yolo_container_detection` no longer prints its banner by default (see `show_on_session_start` above).
  - The `dogfooding_reminder` plugin reminder was trimmed to one concise nudge.
  - A fresh SessionStart now emits ~2 lines instead of ~80.

### Fixed

- **Consistent status-line segment separators regardless of segment order** — Status segments self-embedded a leading *or* trailing `|` separator, so a config-driven reorder could place two same-side segments adjacent and drop the `|` between them (observed: `📦 podman 👤 client_user_b` with no separator between the environment indicator and the account name). The Status renderer (`hook_result.to_json`) now strips each fragment's outer separator/whitespace and re-joins with `|` so every boundary is consistent regardless of segment order; a fragment's internal `|` (e.g. `🤖 Opus | ◔ 0.0%`) is preserved.

## [3.21.0] - 2026-06-17

This is a **minor release** delivering parallel-session socket-liveness reuse (parallel Claude Code sessions sharing one hostname + project root no longer fight over the daemon socket) and LXC/LXD container detection with a new 🧊 status-line icon.

### Added

- **LXC/LXD container detection (Plan 00127, Phase 4)** — `detect_container_runtime()` now recognises LXC via `/run/systemd/container` (primary), `container=lxc` / `container=lxc-libvirt` environment variables, cgroup-v1 `lxc` token, and `/dev/lxd/sock` / `/dev/.lxc` device probes (no subprocess). New `_RUNTIME_LXC` constant. The `environment_indicator` status-line handler renders 🧊 for LXC sessions; `yolo_container_detection` recognises LXC as a container environment. LXC now auto-enables `enforce_single_daemon_process` for new container installs (safe — socket-liveness reuse runs before enforcement so a healthy incumbent is never terminated).

### Fixed

- **Parallel Claude Code sessions no longer fight over the daemon socket (Plan 00127, Phases 2+3)** — Previously a second `start` (e.g. a parallel agent session sharing the same hostname + project root inside an LXC container) unconditionally unlinked the live socket and clobbered the PID file, orphaning the first daemon. One session's hooks worked; the other's silently did not. The fix introduces socket-liveness probing: a second start connects to the incumbent socket, sends a lightweight health probe, and — if the response is healthy — exits 0 leaving the incumbent untouched. A live socket is never unlinked. An exclusive `flock` serialises the probe→bind critical section so near-simultaneous starts cannot orphan each other. `enforce_single_daemon_process` is updated to spare a healthy incumbent. New constant `Timeout.SOCKET_LIVENESS_PROBE_SEC`.

## [3.20.0] - 2026-06-13

This is a **minor release** delivering a new `environment_indicator` status-line handler, a ground-up rewrite of container detection around honest OS-level markers, and a shared memoised settings reader that eliminates duplicate per-render parsing.

### Added

- **`environment_indicator` status-line handler (Plan 00126, priority 11)** — New non-terminal Status handler that shows the current execution environment in the status line: 💻 for a desktop/host session, 🐳 for Docker, or 📦 for Podman. The environment fact is read from `ProjectContext` (cached once at daemon startup) so there is no per-render probing. The handler appears between `model_context` (priority 10) and `thinking_mode` (priority 12).
- **Honest, separated environment predicates in `utils/container_detection.py` (Plan 00126)** — Three precise, independently-testable predicates replace the old confidence scorer: `running_under_claude_code()` (checks `CLAUDECODE` / `CLAUDE_CODE_ENTRYPOINT`), `is_yolo_sandbox()` (checks `IS_SANDBOX=1` / `DEVCONTAINER=true` / project root `/workspace` with a `.claude/` directory), and `detect_container_runtime()` / `in_container()` (checks ONLY honest OS markers: the `container` env var, `/.dockerenv`, `/run/.containerenv`, `/proc/1/cgroup` content). `is_container_environment()` is retained as a precise alias for `in_container()` so existing call sites in `daemon/enforcement.py` and `daemon/init_config.py` are unchanged.
- **Shared mtime-cached settings reader `handlers/status_line/settings_reader.py` (Plan 00126)** — A single `~/.claude/settings.json` parse is now shared across the `model_context` and `thinking_mode` status-line handlers via an mtime-keyed cache. Previously each handler re-parsed the file independently on every status-line render.

### Changed

- **Container detection now uses honest OS markers only — no tautological Claude Code signals (Plan 00126)** — The old `get_container_confidence_score` / `get_detected_indicators` scorer included `CLAUDECODE=1` and `CLAUDE_CODE_ENTRYPOINT=cli` as positive container evidence. Because the daemon runs exclusively under Claude Code, these environment variables are *always* set, making them tautological rather than informative. They caused every desktop Claude Code session to accumulate container-confidence points and, in some configurations, be misclassified as a container. The scorer and its tautological signals are removed; container classification now uses only OS-level markers that are genuinely absent on a desktop host.
- **`session_start/yolo_container_detection.py` refactored to use precise detection (Plan 00126)** — The YOLO container detection handler now delegates to `is_yolo_sandbox()` and `in_container()` from the rewritten module. The handler no longer fires on desktop Claude Code sessions.
- **`model_context` and `thinking_mode` status-line handlers share one settings parse per render (Plan 00126)** — Both handlers now call `settings_reader.read_claude_settings()` instead of opening and parsing `~/.claude/settings.json` independently. The mtime-cached reader returns a cached result if the file has not changed since the last read.

### Fixed

- **Desktop Claude Code sessions were misclassified as containers (Plan 00126)** — The tautological `CLAUDECODE=1` / `CLAUDE_CODE_ENTRYPOINT=cli` signals in the old confidence scorer caused single-daemon enforcement to activate by default on desktop sessions (because `is_container_environment()` returned `True`), and the advisory `yolo_container_detection` handler fired on every desktop session start. Both are corrected: enforcement and the advisory now activate only when genuine OS-level container markers are present.

## [3.19.2] - 2026-06-13

This is a **patch release** that silences the noisy `uv hardlink failed` warning emitted on every daemon install/upgrade inside a container.

### Fixed

- **Container installs now choose `uv` copy mode up front — no more hardlink warning (Plan 00125)** — `create_venv_at_path` (`scripts/install/venv.sh`) already detected hardlink-hostile filesystems proactively, but only by probing the **target** filesystem type (`overlay`/`nfs`). In a typical container the project (and its `untracked/` directory) is bind-mounted from the host, so the venv target sits on the host filesystem (ext4/xfs/btrfs) while `uv`'s cache lives on the container's overlay filesystem. The two are **cross-device**, so `uv` hardlink fails even though the target filesystem type is not overlay/nfs — the type probe could not see this, and the warn-then-retry fallback (`⚠ uv hardlink failed (likely overlay-fs) — retrying with UV_LINK_MODE=copy`) fired on every container install/upgrade. A new `_uv_in_container` helper now detects the container environment (via the `container` env var, `/run/.containerenv`, and `/.dockerenv`) and selects `UV_LINK_MODE=copy` before the first sync — one clean copy-mode sync, no failed attempt, no warning. An explicit `UV_LINK_MODE` from the environment still wins, and normal-disk hardlink-first behaviour is unchanged.

## [3.19.1] - 2026-06-13

This is a **patch release** fixing a venv-isolation bug that caused a desktop-level Claude Code session and a containerised session sharing the same bind-mounted project to collide on a single Python virtual environment instead of each getting their own.

### Fixed

- **`ensure_venv` dropped the project-path slug, collapsing host/container venv isolation (Plan 00124)** — `ensure_venv` (`scripts/install/venv.sh`) computed the venv fingerprint via `python_venv_fingerprint` without passing its `daemon_dir`, so the virtual environment was keyed by the bare, slug-less `venv-py{MM}-{hash}` instead of the intended slugged `venv-{slug}-py{MM}-{hash}`. The project-path slug (added in Plan 00100) is the discriminator that keeps a desktop host view (e.g. `/home/user/project`) and a container view (`/workspace`) of the *same* bind-mounted project on separate venvs. With the slug absent, a host and a container that share the same Python (identical `sys.version` / `sys.base_prefix` / architecture) computed an identical venv key and — because the project's `untracked/` directory is bind-mounted into the container — collided on one shared venv and fought over it. The fix passes `$daemon_dir` through to the fingerprint so the slug is always keyed in, matching the Python resolver's keyed lookup. Existing installs rebuild into their own slugged venv automatically on the next daemon start (the old slug-less venv is harmlessly orphaned). The venv-discovery glob in `scripts/upgrade.sh` was broadened from `venv-py*` to `venv-*py3*` to match both slugged and legacy bare names.

## [3.19.0] - 2026-06-12

This is a **minor release** delivering a new PostToolUse handler (`git_hooks_executable_fixer`), additive markdown path configuration (`extra_allowed_markdown_paths`), broadened built-in markdown allowances for `.claude/skills/` and `.claude/rules/`, and 10 macOS/BSD portability fixes across the installer and diagnostic scripts.

### Added

- **`git_hooks_executable_fixer` PostToolUse handler (Plan 00120, priority 27)** — New non-terminal handler that detects git's "The '...' hook was ignored because it's not set as executable" hint in Bash command output and automatically `chmod +x`s every non-`.sample` file in the repository's hooks directory. Socket path is resolved via `git rev-parse --git-path hooks` so worktrees and `core.hooksPath` are handled correctly. Execute bits are added with least privilege (only where read is already granted). Reports which hooks it fixed via advisory context; never blocks the command; `.sample` files and already-executable hooks are left untouched.

### Changed

- **`markdown_organization` now accepts `extra_allowed_markdown_paths` — additive config option (Plan 00121)** — Projects can now declare additional allowed markdown locations as an additive list layered on top of built-in defaults, rather than replacing them entirely with `allowed_markdown_paths`. Using `extra_allowed_markdown_paths`, a project declares only its genuine extras and automatically inherits all upstream built-in locations (including any new ones added in future releases). The existing `allowed_markdown_paths` full-override option remains fully supported for the deliberate case where a project wants to FORBID a built-in location.
- **`markdown_organization` now allows all markdown inside `.claude/skills/` (Plan 00121)** — Previously only `SKILL.md` at the top of a skill directory was allowed; all other markdown a skill ships (reference docs, usage guides, changelogs) was blocked. The built-in allowance is now broadened to cover all `.md` files anywhere inside `.claude/skills/`, so skills can ship supporting documentation alongside their `SKILL.md` without requiring per-project config overrides. This loosens a blocking handler — existing projects with a narrower `allowed_markdown_paths` override are unaffected; projects relying on built-in defaults now permit more paths.
- **`markdown_organization` now allows all markdown inside `.claude/rules/` (Plan 00121)** — `.claude/rules/` is a newly recognised first-class location alongside `.claude/agents/`, `.claude/commands/`, and `.claude/skills/`. All `.md` files under `.claude/rules/` are now allowed by the built-in defaults without any config change required.

### Fixed

- **Deterministic hostname suffix — macOS/zsh portability (Plan 00122, BUG 1)** — `init.sh` and `daemon/paths.py` now resolve the hostname suffix via a stable series: `$HOSTNAME` env var → `socket.gethostname()` / `hostname` command → `localhost` constant. `HOSTNAME` is unset on macOS/zsh and many CI images; the old code hashed a timestamp fallback, producing a different socket path on every invocation so `start`, `status`, and `stop` could never agree. A shared `_get_hostname_suffix()` helper in `init.sh` and `resolve_hostname()` in `daemon/paths.py` ensure both sides always compute the same path.
- **BSD-vs-GNU `stat` filesystem probe gating (Plan 00122, BUG 2)** — `venv.sh`'s pre-`uv sync` hardlink-hostile-filesystem probe used the GNU-only `stat -f -c %T` flag combination; on BSD/macOS `stat` rejects it and emitted a stray `stat: %T` error mid-install. The probe is now gated to Linux (`uname -s`), where the overlayfs case it detects actually occurs; other platforms fall back to the existing hardlink-first-then-retry path.
- **Health-aware install guard (Plan 00122, BUG 3)** — `install.sh` now checks daemon health (not merely running state) before declaring a prior installation valid and skipping reinstall. A daemon that is running but unhealthy (e.g. socket exists, PID stale) was previously treated as a successful install, masking the degraded state.
- **Honest install diagnostics (Plan 00122, BUG 4)** — Install failure messages now report the actual Python interpreter path and version observed, rather than a hardcoded suggestion that may not exist on the host. This matches the fix applied to `skill_install_python_discovery` acceptance tests in Plan 00110.
- **Bash 3.2 portability guard (Plan 00122, BUG 6)** — Shell scripts that used `[[` with `=~` regex and capture-group references (`${BASH_REMATCH[1]}`) now guard against Bash 3.2 (macOS default before Homebrew) where named groups and some extended regex features are absent. Affected scripts fall back to POSIX-compatible `expr` / `grep` alternatives.
- **`init.sh` dead `realpath` call removed (Plan 00123, CRITICAL)** — `init.sh` runs under `set -euo pipefail` and assigned `_abs_project_path=$(realpath "$PROJECT_PATH")` on every hook. `realpath` is absent on macOS before 12.3 / base BSD, so the command substitution failed and `set -e` aborted the entire script — breaking every hook forwarder on those hosts. The variable was never referenced anywhere (dead code), so the line was simply deleted.
- **`resolve_venv.sh` hot-path `stat` fallback (Plan 00123, HIGH)** — The per-hook cache (sourced by `init.sh` on every event) computed the `untracked/` directory mtime with GNU `stat -c %Y`. On macOS this returned empty, so the cache-mtime compare always failed and every hook fell through to a 50-100ms Python fingerprint spawn. A new `_rv_dir_mtime` helper falls back to BSD `stat -f %m` at both call sites.
- **`daemon_control.sh` `pgrep` portability — GNU ERE alternation removed (Plan 00123, MEDIUM)** — `pgrep -f "pattern1\|pattern2"` uses GNU ERE syntax not supported by BSD `pgrep` on macOS. Replaced with two separate `pgrep` invocations whose results are combined, maintaining the same match semantics on both platforms.
- **`hooks_deploy.sh` `readlink -f` replaced with bash `-ef` test (Plan 00123, MEDIUM)** — `readlink -f` (GNU) is absent on macOS BSD `readlink`. The symlink-resolution logic in `hooks_deploy.sh` now uses `[ file1 -ef file2 ]` (POSIX) for same-inode detection, removing the hard dependency on GNU coreutils.

## [3.18.3] - 2026-06-04

### Fixed

- **Single-daemon enforcement now targets only genuine daemon server processes** — `find_all_daemon_processes` / `_is_daemon_process` previously matched ANY process whose cmdline contained `claude_code_hooks_daemon`, including transient CLI helpers (`status`, `stop`, `logs`, `health`, `repair`, `check-truth-changes`, `generate-docs`), hook forwarders (`claude_code_hooks_daemon.hooks.*`), and the short-lived start/restart parent. Under container single-daemon enforcement these were SIGTERMed — which is what allowed a concurrent `start` to terminate an in-flight starter process (the root cause that produced the v3.18.2 exit-143 symptom). Fix introduces `_is_daemon_server_process`, which matches ONLY genuine daemon server cmdlines: the `claude_code_hooks_daemon.daemon.cli` module token PLUS a `start` or `restart` subcommand appearing after it. The broad name/substring match and the `DAEMON_PROCESS_NAME` constant are removed. The `{start, restart}` allowlist is provably complete — daemonization (`os.fork` / `os.setsid` / `HooksDaemon` / `asyncio.run`) lives only in `cmd_start`, reachable only from the `start` subcommand and from `cmd_restart` which calls `cmd_start`; `os.fork` preserves argv — giving zero false negatives, guarded by a dedicated unit test. Project-root scoping is preserved.

## [3.18.2] - 2026-06-04

### Fixed

- **`restart_daemon_verified` defers start/no-start decision to status poll, not starter exit code** — Under single-daemon enforcement (container mode), a concurrent daemon start (e.g. a live hook-triggered auto-start during an upgrade) SIGTERMs the in-flight `cli start` parent process, causing it to exit 143. The old code treated the starter's exit code as authoritative for "did the daemon start", so it reported "Daemon failed to start (exit code 143)" even when the winning daemon came up healthy. `start_daemon_safe` now exposes its result via `DAEMON_START_EXIT_CODE` / `DAEMON_START_OUTPUT` and accepts a quiet mode; `restart_daemon_verified` records the starter result for diagnostics but always defers the start/no-start decision to its authoritative status poll, reporting failure only when the poll confirms no daemon is running (surfacing the captured starter output then). Field-observed twice across consecutive upgrade runs.

## [3.18.1] - 2026-06-04

### Fixed

- **`scripts/upgrade.sh` now runs `check-truth-changes` and prints a reconciliation summary** — After a successful upgrade, the bare script (not the `upgrade.md` skill flow) now calls `check-truth-changes --from <from> --to <to>` and prints a prominent "Project-doc reconciliation" summary block before the `UPGRADE_METADATA` output. Agents running the script directly rather than following `upgrade.md` step 4 therefore still see which project docs need reconciling. No daemon package code changed; this patch only touches the canonical `scripts/upgrade.sh` (delivered via the thin-shim from main HEAD) and its acceptance test (`tests/acceptance/test_upgrade_metadata_emission.py`).

## [3.18.0] - 2026-06-04

This is a **minor release** delivering the truth-changes project-doc reconciliation mechanism (Plan 00118) — a per-version `was → now` list that drives downstream projects to update their own docs when the daemon changes a documented truth — plus a container-mode single-daemon enforcement scoping fix and supporting governance/docs.

### Added

- **Truth-changes project-doc reconciliation mechanism (Plan 00118)** — New per-version `CLAUDE/UPGRADES/truth-changes/v{X.Y.Z}.yaml` files record statements that **were true** about working in a project but became false: a two-key `was`/`now` list, where `now: ~` retires a truth with no replacement. A new `install/truth_changes.py` range loader (mirroring `config_migrations`) and a `check-truth-changes --from --to` CLI command surface the aggregated list for any version range (exit `0` = none, `1` = changes present, `2` = error). The `upgrade.md` skill flow gains a reconciliation step that feeds the project LLM the truth-changes for the `(from, to]` range it crossed and instructs it to update the project's own docs (`CLAUDE/`, `docs/`, `README*`, `AGENTS*` — never `.claude/hooks-daemon/` internals).
- **`plan_number_helper.get_claude_md()` now returns the git-counter current-truth (Plan 00118)** — The handler previously returned `None`, so the daemon injected no always-on guidance about plan numbering. It now renders a `<hooksdaemon>` section stating the next plan number comes from `git config --local hooksdaemon.latestPlanNumber` (folder scan only as an unset-bootstrap), matching the handler's own block message.
- **Backfilled truth-changes for v3.12.0, v3.16.0, v3.17.0 (Plan 00118)** — Reviewed v3.10.0..v3.17.0 (12 releases) and authored the three genuine downstream-facing truth-changes: plan-completion dates → commit hashes (v3.12.0), plan-number folder-scan → git counter (v3.16.0), and the removal of the workflow-state-across-compaction subsystem + `docs/WORKFLOWS.md` (v3.17.0, `now: ~`). Most releases are internal and yield none.
- **`plan_time_estimates.get_claude_md()` always-on guidance (release guidance audit)** — The `plan_time_estimates` handler hard-blocks time estimates in `CLAUDE/Plan/*.md` but previously returned `None`, so agents hit the block unwarned. It now renders a `<hooksdaemon>` section ("plans describe WHAT, not WHEN") listing the blocked estimate kinds (effort, per-phase durations, target dates, ETA/deadline) and noting that technical durations like cache TTLs are allowed.

### Changed

- **`RELEASING.md` Step 6/7 governance for truth-changes (Plan 00118)** — Step 6 now moves `UNRELEASED/truth-changes/v*.yaml` into the live `truth-changes/` directory at release (with an ABORT condition if any remain); Step 7's Opus documentation-review checklist prompts for a new truth-changes entry whenever a release changes a documented truth.
- **Release flow mandates absolute paths (RELEASING.md)** — Every command in the release flow must use `/workspace/...` absolute paths and never `cd` into a subdirectory, after a v3.17.0 release attempt silently skipped tag + GitHub-release creation when a stray `cd` broke later relative-path commands.

### Fixed

- **Single-daemon enforcement scoped to the project root (container PID-namespace safety)** — In container mode, `enforce_single_daemon()` previously SIGTERM'd ALL `claude_code_hooks_daemon` processes regardless of which project they served. When a container shares PID-namespace visibility with its host or another container (e.g. a bind-mounted `untracked/`), the startup sweep could kill a daemon serving a completely different project, dropping that project's session mid-flight. `find_all_daemon_processes()` now takes an optional project-root filter — each candidate's root is derived from its `--project-root` flag or the venv path in its interpreter, and only same-project daemons are terminated. A daemon whose root cannot be positively determined is left running (fail-safe). Legacy system-wide behaviour is preserved when no filter is passed.
- **Reconciled the daemon's own docs against the backfilled truth-changes (Plan 00118 dogfood)** — Removed a stale "Workflow state persistence" feature claim from `README.md`, two broken `docs/WORKFLOWS.md` links and the removed-subsystem description from `docs/PLAN_SYSTEM.md`, a dated-completion example, and a dead acceptance-test scenario + fixture for the removed Workflow State Restoration handler.

## [3.17.0] - 2026-05-29

### Added

- **Rule/RuleID/DisclosureTracker core infrastructure (Plan 00116, Phases 1-2)** — New `Rule` model, `RuleID` constants, and `DisclosureTracker` at `src/claude_code_hooks_daemon/core/rule.py` and `constants/rule_ids.py`, plus a stateful progressive-disclosure measurement harness. Handlers can now declare their blocking rules via `get_rules()` (default returns `[]` for graceful degradation). Infrastructure for per-block terse reminders, first-fire verbose messages, and a CLAUDE.md rule-ID table is in place — wiring to live handlers is deferred to Phase 3+.
- **`get_rules()` method on `Handler` base class (Plan 00116, Phase 2)** — Non-abstract method with default `return []` body added to `Handler` ABC. Existing handlers continue to work without modification; blocking handlers can override to declare `Rule` objects for the progressive-disclosure system.
- **`worktree-aware effective_project_relative_path` helper (Plan 00115 / worktree fix)** — New utility function `effective_project_relative_path` that classifies files relative to their enclosing worktree root rather than the main repo root, enabling correct path resolution for files opened inside `untracked/worktrees/` branches.
- **`scheduled_tasks.lock` gitignore enforcement (standalone)** — `gitignore_safety_checker` now verifies that `.claude/scheduled_tasks.lock` is present in `.gitignore`. The runtime lock file is ephemeral and must not be committed.

### Changed

- **`markdown_organization` handler classifies worktree files relative to worktree root (Plan 00115 worktree fix)** — Files inside `untracked/worktrees/<branch>/` were incorrectly evaluated against the main project root, causing false blocks on valid markdown paths. The handler now delegates to `effective_project_relative_path` so each worktree branch is treated as its own root.
- **Upgrade shim (Layer 1) accepts `--already-bootstrapped` flag for legacy compatibility (Plan 00114, F1)** — Old-format upgrade shims that pass `--already-bootstrapped` to Layer 1 now work correctly instead of failing with an unrecognised argument error.
- **Layer 1 self-fetches `python_discovery.sh` for `/tmp`-based installs (Plan 00114, F2)** — When running from `/tmp`, Layer 1 now fetches the canonical `python_discovery.sh` from the release rather than relying on a local copy that may not exist.
- **Proactive copy mode on overlay-fs, no spurious hardlink warning (Plan 00114, F3)** — `UV_LINK_MODE=copy` is now exported proactively when an overlay filesystem is detected, preventing uv's hardlink-failure warning from appearing during venv creation.
- **Upgrade failure messages surface recovery hints (Plan 00114, F4)** — When the upgrade shim detects a failure, recovery hint messages are now emitted in a single `printf` block within the 30-line output cap.
- **`ask_user_question_blocker` enabled in project dogfood config (Plan 00117)** — The handler is now active in this project's own `.claude/hooks-daemon.yaml`, enforcing the `ASKING BECAUSE:` prefix policy in the daemon repo itself.
- **DENY-suffix appended to block decision IDs to signal batch-cancellation risk (Plan 00115, G1/G3)** — Block responses now append a `-DENY` suffix to their decision identifier. This visible marker warns agents that sibling tool calls in the same turn were cancelled alongside the blocked call, prompting them to re-issue any lost writes separately.
- **Plan 00116 `SkillCommand` constant extracted for rule-explain command name** — The `/hooks-daemon:rule-explain` command name is now a named constant in `SkillCommand` rather than a magic string in `rule.py`.

### Fixed

- **`worktree_paths` helper no longer returns `None` on error (worktree fix)** — The helper previously could return `None` when an error occurred during path resolution, causing downstream `NoneType` errors. It now returns an empty result consistently.
- **`rule.py` `_EXPLAIN_SUFFIX` dropped slash-command syntax (Plan 00116, skill_refs QA)** — The suffix string contained a leading `/` that caused the skill-references QA check to flag it as a broken skill reference. Fixed to use the plain command name.
- **Pre-inject `satisfied` test updated for `scheduled_tasks.lock` gitignore pattern** — The `gitignore_safety_checker` unit test's pre-inject satisfied scenario was updated to include the new `scheduled_tasks.lock` pattern so it continues to pass after the enforcement addition.

### Removed

- **Workflow-state-across-compaction subsystem** — Removed the `workflow_state_pre_compact` (PreCompact) and `workflow_state_restoration` (SessionStart) handlers, their tests, config registrations, the `STATE_MANAGEMENT` handler tag, the `docs/WORKFLOWS.md` document, and the release skill's dead workflow-state stage. The SessionStart restoration context was not reliably consumed, so workflow-state files accumulated as stale cruft with no value. **Backwards-compatible**: the registry discovers handlers by directory scan and silently ignores unknown config keys, so existing installs that still list these handlers in `.claude/hooks-daemon.yaml` continue to load — you may delete those two config blocks at your convenience.

## [3.16.0] - 2026-05-27

This is a **minor release** delivering four plans: git-anchored plan numbering persisted in `git config` (Plan 00112), a first-class reusable `GitRepo` utility (Plan 00113), canonical Python interpreter discovery helpers eliminating WET call sites across install/upgrade scripts (Plan 00110), and context-limit guidance in the Stop hook's Branch 4 reason (Plan 00111).

### Added

- **Git-anchored plan numbering via `git config --local hooksdaemon.latestPlanNumber` (Plan 00112)** — The latest plan number is now persisted per-repository in `git config --local hooksdaemon.latestPlanNumber`. The counter lives in `.git/config` (stable across branch switches) and is resolved from the target path, so plans created inside nested or vendor sub-repos use that repo's own counter instead of the parent project's. Read = counter+1; bootstrap from a filesystem scan only when the counter is absent; writes are a monotonic high-water mark that self-heals drift. Wired into the `validate_plan_number`, `plan_number_helper`, and `markdown_organization` handlers.
- **First-class reusable `GitRepo` utility (Plan 00113)** — New SOLID value object at `src/claude_code_hooks_daemon/utils/git_repo.py` providing enclosing-repo resolution and `git config --local` read/write, with a single bounded git-subprocess wrapper. Eliminates scattered ad-hoc `git config` subprocess calls and provides a shared, tested abstraction for all handlers that need git-repo context.

### Changed

- **Consolidated duplicated Python-version-discovery logic into canonical helpers (Plan 00110)** — A shared bash `python_discovery.sh` and Python `find_latest_python` in `paths.py` replace six WET call sites across `scripts/upgrade.sh`, `prerequisites.sh`, skill `install.sh`, `can_inline_bootstrap`, and `resolve_venv.sh`. All six sites now delegate to the canonical helper.
- **`plan_numbering` and `git_filemode_checker` migrated to use `GitRepo` utility (Plan 00113)** — Both handlers previously contained inline git-subprocess logic; they now depend on the `GitRepo` value object, removing duplication and benefiting from its test coverage.
- **Stop hook `auto_continue_stop` Branch 4 now includes context-limit guidance (Plan 00111)** — When the Stop hook fires with a context-limit signal, the Branch 4 reason string now contains actionable guidance on how to proceed, reducing agent confusion at the context ceiling.

### Fixed

- **Python interpreter discovery on hosts without the expected version (Plan 00110, host-a field report)** — `install.sh` previously aborted with a hardcoded `python3.11` suggestion on hosts that only had `python3` (3.9) alongside `python3.13`/`python3.14`. The script now auto-selects the latest available `python3.X` interpreter, and on genuine failure names the actually-observed interpreter (e.g. `python3.9 (3.9.21)`) instead of a fixed suggestion that may not exist on the host.

### Removed

- None.

## [3.15.1] - 2026-05-19

This is a **patch release** that fixes a long-standing bug in `scripts/install/gitignore.sh`: `create_daemon_untracked_gitignore()` wrote the wrong content into the inner `untracked/.gitignore` and unconditionally clobbered the file on every install/upgrade. The function now writes a proper self-excluding `.gitignore` and is idempotent.

### Fixed

- **`create_daemon_untracked_gitignore()` writes correct content and is idempotent (Layer 2 of double `.gitignore` protection)** — The inner `untracked/.gitignore` is meant to be a **self-excluding** `.gitignore` (`*` to ignore everything, `!.gitignore` to keep itself tracked). The function instead wrote the literal string `/untracked/` — the root-level entry meant for the project's top-level `.gitignore`. Inside `untracked/.gitignore` that line resolves to a nested `untracked/untracked/` path that doesn't exist, so the inner file silently provided **zero** protection. Compounding this, the write used `echo > file` so every install or upgrade unconditionally clobbered whatever was there — any user who fixed it manually saw their fix overwritten on the next `/hooks-daemon upgrade`. Fix: write the two-line self-exclusion pair (`*` + `!.gitignore`), and only rewrite the file when either line is missing. `verify_gitignore_complete()` updated to assert the new shape. Field report: surfaced by a user dogfooding the daemon in `client-a-infra` whose self-excluding `untracked/.gitignore` was reverted to `/untracked/` after a routine `/hooks-daemon upgrade`. Affects every install/upgrade since the function was introduced; rerunning the upgrade after this release restores correct content.

### Changed

- **Manual test suite for `scripts/install/gitignore.sh` extended with idempotency + heal-corruption coverage** — `scripts/install/test_gitignore_manual.sh` Test 4 now asserts both self-exclusion lines (`*` and `!.gitignore`) are present AND that the parent-dir entry (`/untracked/`) is absent. Added Test 4b (idempotent re-call leaves a correct file byte-identical) and Test 4c (a corrupted-via-prior-bug `/untracked/`-content file is healed back to the self-excluding form on next invocation). Two new module-level constants (`UNTRACKED_SELF_EXCLUDE_LINE_ALL`, `UNTRACKED_SELF_EXCLUDE_LINE_KEEP`) eliminate the magic strings.

### Security

- None.

## [3.15.0] - 2026-05-15

This is a **minor release** that ships Plan 00109 — the skill-pushed `scripts/upgrade.sh` becomes a thin curl-and-exec shim that fetches the canonical upgrade script from `main` HEAD, and Layer 1 `scripts/upgrade.sh` emits a machine-parseable `UPGRADE_METADATA` block on success so the project agent can write one atomic `hooks daemon upgrade` commit recording the version transition. Backwards-compatible: clients invoke `/hooks-daemon upgrade` exactly as before.

### Added

- **Thin-shim skill `scripts/upgrade.sh` (Plan 00109 Phase 2)** — The skill-pushed `upgrade.sh` in client repos collapses from ~280 lines of logic (self-bootstrap, Python pre-check, project-root walk, `uv.lock` cleanup) to a ~23-line shim that walks for `.claude/hooks-daemon.yaml` to detect `PROJECT_ROOT`, fetches `${HOOKS_DAEMON_UPGRADE_BASE_URL}/${HOOKS_DAEMON_UPGRADE_REF}/scripts/upgrade.sh` (defaults: `raw.githubusercontent.com/.../main`), aborts loudly on `curl` failure, and execs the fetched script with `--project-root` and forwarded args. **Why**: the v3.9.x `write-venv-metadata` field bug and the v3.10.0 `print_info` stdout-corruption SEV-1 both happened because the skill carried frozen-at-release-time logic that no in-repo fix could rescue. With the shim, every entry point pulls live from `main`, making bug fixes reach every client on the next `/hooks-daemon upgrade` invocation. Env overrides: `HOOKS_DAEMON_UPGRADE_REF` (default `main` — paranoid users can pin to a tag), `HOOKS_DAEMON_UPGRADE_BASE_URL` (default GitHub raw — tests use `file://` fixtures).
- **`UPGRADE_METADATA` block emission in Layer 1 `scripts/upgrade.sh` (Plan 00109 Phase 1)** — After a successful upgrade Layer 1 emits a machine-parseable block on stdout between `<<<UPGRADE_METADATA` and `UPGRADE_METADATA>>>` sentinels with 10 `key=value` lines: `from_version`, `to_version`, `python_version`, `python_path`, `venv_path`, `host`, `daemon_dir`, `project_root`, `modified_files` (newline-separated relative paths), `config_diff_summary` (one-line per setting changed, or empty). The project agent parses the block and writes a single atomic `hooks daemon upgrade: ${from_version} → ${to_version}` commit covering ONLY daemon-owned paths — no `git add .`, no ad-hoc unstructured commits. Block goes to stdout AFTER all human-readable progress output so it's the last thing the agent sees.
- **Skill `upgrade.md` rewritten as 5-step agent workflow (Plan 00109 Phase 3)** — Old 89-line user-facing guide replaced with a 56-line agent-facing workflow: (1) run `/hooks-daemon upgrade`; (2) parse `<<<UPGRADE_METADATA` block; (3) verify daemon RUNNING via `$PYTHON -m claude_code_hooks_daemon.daemon.cli status`; (4) stage daemon-owned paths ONLY via explicit `git add` (never `git add .`); (5) commit with title `hooks daemon upgrade: vX → vY` and the metadata block in the body. Closing caveat: do NOT commit if the daemon is not RUNNING — investigate first.
- **Four acceptance gates close the integration gap end-to-end** — `tests/acceptance/test_upgrade_metadata_emission.py` (Layer 1 alone emits the contract against a fixture project), `tests/acceptance/test_skill_upgrade_shim.py` (shim fetches and execs a stand-in via `file://` fixture; aborts non-zero on fetch failure), `tests/acceptance/test_upgrade_md_metadata_contract.py` (4 symmetry checks: every emitted field referenced in `upgrade.md`; every snake-case reference in `upgrade.md` exists in the contract; both sentinels mentioned; both files exist — cheap ~0.03s no subprocess), and `tests/acceptance/test_skill_upgrade_end_to_end.py` (full pipeline: shim → real Layer 1 → metadata against an installed daemon; clones daemon, runs `install_version.sh`, builds `file://` fixture tree seeded from the cloned daemon dir, invokes shim, asserts all 10 fields + `project_root` match + `python_path` not `/usr/bin/`).

### Changed

- **`uv.lock` cleanup migrated upstream as a git-aware block (Plan 00109 Phase 2)** — The skill's old indiscriminate `rm -f $DAEMON_DIR/uv.lock` is gone; the equivalent logic now lives in Layer 1 and only removes untracked `uv.lock` files. In self-install mode (where `uv.lock` IS tracked in the daemon repo), the tracked lockfile is preserved. Closes a footgun where any client running the upgrade silently dropped a tracked lockfile.
- **`HOOKS_DAEMON_UPGRADE_REF` / `HOOKS_DAEMON_UPGRADE_BASE_URL` env vars** — New supported overrides for the skill shim. The defaults pull from `raw.githubusercontent.com/.../main/scripts/upgrade.sh` (matches `version_check`'s already-suggested hot-patch flow). Users who want pinned upgrades can set `HOOKS_DAEMON_UPGRADE_REF=v3.15.0` to fetch the script at a specific tag instead. Tests use the base-URL override to point at a `file://` fixture tree.
- **`CLAUDE/development/RELEASING.md` Step 14 documents the inert `upgrade.sh` artifact (Plan 00109 Phase 4)** — The published `upgrade.sh` release asset is functionally inert (clients run the canonical `scripts/upgrade.sh` from `main` HEAD via the thin shim, not the published asset) but is still bundled in `bootstrap-checksums.txt` for cross-symmetry with the three sibling self-bootstrap scripts (`daemon-cli.sh`, `health-check.sh`, `init-handlers.sh`) which still verify against the manifest. Plan 00109 Decision 4 records the rationale: removing `upgrade.sh` from the manifest would force RELEASING.md churn with no client-visible gain until the sibling-thinning plan lands.
- **`markdown_organization` allows skill-source markdown** — Added `^src/claude_code_hooks_daemon/skills/.*\.md$` to `allowed_markdown_paths` so the handler stops blocking legitimate edits to skill source markdown (motivated by the Phase 3 `upgrade.md` rewrite).

### Fixed

- None.

### Removed

- **Six legacy integration tests for skill-side behaviour the thin shim no longer carries** — `test_skill_python_version_precheck.py`, `test_skill_upgrade_aborts_on_network_failure.py`, `test_skill_upgrade_checksum_mismatch.py`, `test_skill_upgrade_handles_stale_uv_lock.py`, `test_skill_upgrade_recursion_guard.py`, `test_skill_upgrade_self_bootstraps.py`. These exercised behaviours that lived in the old skill `upgrade.sh` (self-bootstrap with sha256, Python pre-check, recursion guard, etc.). With the shim those behaviours either moved upstream (Python pre-check is `find_compatible_python` in Layer 1; `uv.lock` cleanup is the git-aware block in Layer 1) or no longer apply (no self-bootstrap on the shim — by design). Coverage restored with two additions to `tests/unit/install/test_upgrade_compatibility.py`.

### Security

- **`HOOKS_DAEMON_UPGRADE_BASE_URL` is a test override, not a production knob** — The default base URL is over HTTPS. Users overriding it bypass that trust boundary; the env var exists for the `file://` fixture pattern. The longer-term review of whether `raw/main` remains the right source (vs `releases/latest/download` with sha256, vs a pinned tag) is tracked in [gh issue #31](https://github.com/Edmonds-Commerce-Limited/claude-code-hooks-daemon/issues/31).

## [3.14.0] - 2026-05-15

This is a **minor release** that ships the `ask_user_question_blocker` handler — a prefix-positive policy for `AskUserQuestion` tool calls that mirrors the Stop handler's `STOPPING BECAUSE:` convention. The handler is opt-in (disabled by default) and fully backwards-compatible.

### Added

- **`ask_user_question_blocker` handler — prefix-positive policy for `AskUserQuestion`** (Plan 00108): `AskUserQuestion` calls are only allowed through when every `question` string begins with `ASKING BECAUSE:` (case-sensitive, leading whitespace OK). The convention mirrors the Stop handler's `STOPPING BECAUSE:` pattern — the agent must declare why it cannot decide autonomously before pausing the session. Without the prefix the call is denied with structured guidance: a list of tautological question archetypes (best-practice vs. bodge, delivering vs. not delivering, fixing vs. leaving broken, following conventions vs. inventing) and the instruction to state the assumed-correct answer in plain output text and proceed, leaving the user an audit trail to interrupt if the assumption is wrong. Adds `mode: strict` (default, denies) and `mode: advisory` (warns, allows) options plus a configurable `required_prefix` option. Ships with 30 unit tests (96.92% file coverage). **Disabled by default** — enable in `hooks-daemon.yaml` under `pre_tool_use.handlers.ask_user_question_blocker`.

### Changed

- None.

### Fixed

- None.

### Removed

- None.

### Security

- None.

## [3.13.1] - 2026-05-14

This is a **patch release** that ships seven bug fixes: three field-reported "niggles" (boot-race false alarm, health-check handler count, CWD-relative log paths), Plan 00101 Phases 9 + 10 (Stop hook hard-block + asyncio readline buffer), and the plan-folder close-out reconciliation. No new features, no breaking changes. All seven commits are bug fixes against v3.13.0.

### Fixed

- **SessionStart `daemon_startup_failed` boot race (`init.sh::start_daemon`)** — Three-prong fix for the false-alarm "daemon failed to start" message that fired even when the daemon was up within ~1s: (1) `DAEMON_STARTUP_TIMEOUT` raised from 50 to 150 deciseconds (5s → 15s), matching the python-side `Timeout.DAEMON_RESTART_VERIFY_TIMEOUT_SEC` that Plan 00100 Task 0.2 already aligned for `daemon_control.sh::restart_daemon_verified`. (2) Polling loop now combines `is_daemon_running` AND socket-file existence so a transient socket from `enforce_single_daemon` doesn't trigger a false-positive readiness signal. (3) Final retry probe after the loop closes the boundary race where the daemon binds on the same tick `elapsed < TIMEOUT` flips false. (4) Removed the destructive `rm -f "$PID_PATH"` on timeout that was killing the genuinely-coming-up daemon's PID slot. New regression test `tests/integration/test_init_sh_start_daemon_boot_race.py` (4 static-analysis checks, RED before fix, GREEN after).
- **`health-check.sh` reports correct handler count (niggles Issue 2)** — `health-check.sh:186` scraped the human-formatted output of `daemon.cli handlers` with `grep "^  -"` expecting a leading dash; the actual display format is `"  [T] 10 name"` / `"  [-] 23 name"` where the dash is bracketed and never appears at the literal start of the line. The grep matched zero lines and the silent `|| echo "0"` fallback returned `0` for every install since the bracketed-flag column was added. Fix: expose a machine-readable count via `daemon.cli handlers --count` so the shell script never has to scrape display format. Dropped the silent fallback — if the count query fails, the script now prints a visible failure rather than masking it as 0 (same antipattern that caused the v3.9.0 field bug).
- **Logger and cleanup handlers resolve untracked path via `ProjectContext` (niggles Issue 3)** — Three handlers (`notification_logger`, `subagent_completion_logger`, `cleanup_handler`) wrote/read a CWD-relative `untracked/...` path. When the daemon's CWD is `/` (typical for a daemonized process), `untracked` resolved to `/untracked` → `Permission denied`, and notification logs and subagent completion logs were silently dropped; `CleanupHandler` silently no-op'd because the target dir never existed at that path. Fix: every log/temp path now resolves against `ProjectContext.daemon_untracked_dir()` so they land in the project's untracked dir regardless of process CWD. `test_cleanup_handler.py` rewritten to use real filesystem operations instead of brittle `Path` mocking.
- **Stop hook hard-block via exit-code-2 wrapper contract (Plan 00101 Phase 9)** — Claude Code v2.1.114 silently downgrades JSON-stdout `{"decision":"block"}` for Stop/SubagentStop events to suggestion-level (`level: suggestion`, `preventedContinuation: false`); the documented alternative per `CLAUDE/Code/HooksSystem.md` is exit code 2 + stderr explanation, which the daemon Python process cannot emit directly because the wrapper subprocess controls the exit code. Solution: bash wrapper `forward_stop_event` shared helper in `init.sh` (DRY across Stop + SubagentStop) detects `{"decision":"block","reason":"..."}` in the daemon response and re-emits the reason to stderr with exit 2. Installer regenerates wrappers via `_STOP_EVENT_NAMES` branch in `create_forwarder_script`. Daemon JSON output unchanged (back-compat). Three new acceptance tests in `tests/acceptance/test_stop_hook_hard_block.py` wired into RELEASING.md Step 12.0 H-1.
- **asyncio readline buffer lifted to 16 MiB (Plan 00101 Phase 10)** — Root cause of the dogfooded `LimitOverrunError("Separator is found, but chunk is longer than limit")` PostToolUse output: `asyncio.start_unix_server` defaulted the `StreamReader` buffer to 64 KiB. A single PostToolUse `Edit` on this repo's own `cli.py` (102,927 bytes; `old_string + new_string` roughly doubles that) sends a JSON request well above that ceiling, `readline()` raises `LimitOverrunError`, the bare except in `_handle_client` returns `{"error": "Separator is found..."}` as the daemon response — and the PostToolUse advisory context the model would have seen is silently dropped. Fix: new `SocketLimit.REQUEST_BUFFER_BYTES = 16 MiB` constant in `constants/protocol.py` passed as the `limit=` kwarg to `asyncio.start_unix_server`. RED test in `tests/daemon/test_server.py` reproduces the exact `LimitOverrunError` from `asyncio/streams.py:640` with a 200 KiB request payload and asserts the daemon responds normally instead of returning `{"error": ...}`.

### Changed

- **`daemon.cli handlers --count` machine-readable output** — New flag on the existing `handlers` subcommand prints only the loaded-handler count as a single line, used by `health-check.sh` so it never has to scrape display-formatted output. Two new tests in `TestCmdHandlers` (`test_handlers_count_flag`, `test_handlers_count_flag_zero_when_no_handlers`).
- **Plan 00101 closed (Phases 9 + 10 delivered post-v3.13.0)** — Plan moved to `CLAUDE/Plan/Completed/`. `CLAUDE/Plan/README.md` index updated — Active Plans count 4 → 3, Completed Plans count 90 → 91. Plan close-out section appended documenting both phase deliverables (commits `f08a2ff`, `4c2688f`) and the release vehicle decision.

### Added

- None.

### Removed

- None.

### Security

- None.

## [3.13.0] - 2026-05-12

This is a **minor release** that extends the status line's `GitBranchHandler` with magicmonty-style status icons. The git branch element now displays repository state at a glance — ahead/behind counts, staged/unstaged change counts, untracked files, merge conflicts, and stash count — using the same iconography popularised by [magicmonty/bash-git-prompt](https://github.com/magicmonty/bash-git-prompt).

### Added

- **Magicmonty-style git status icons in the status line (`GitBranchHandler`)**: The status line's git element now renders status icons after the branch name, parsed from `git status --porcelain=v2 --branch` plus a `git stash list` count. Each icon appears only when its count is non-zero, so a clean repo still shows just the branch. Icons rendered in canonical order:

  - `↑N` ahead of upstream (green)
  - `↓N` behind upstream (red)
  - `●N` staged changes (green)
  - `✚N` unstaged changes (yellow)
  - `✖N` merge conflicts (red)
  - `…N` untracked files (grey)
  - `⚑N` stashed entries (cyan)

  Example: `⎇ feature-branch ↑2 ●1 ✚3 …5` — branch is 2 commits ahead, has 1 staged change, 3 unstaged changes, and 5 untracked files.

### Changed

- **`GitBranchHandler` subprocess fan-out** — the handler now issues up to three additional git subprocess calls per status-line render (`git status --porcelain=v2 --branch`, `git stash list`, and on first invocation the existing `git symbolic-ref` for default-branch detection). All calls reuse the existing `Timeout.GIT_STATUS_SHORT` timeout and fail silently to an empty icon string on any subprocess error, preserving the handler's "never break the status line" contract. The default-branch cache from v3.12.x is preserved — `_default_branch_detected` is only set once per process.

### Fixed

- None.

### Removed

- None.

### Security

- None.

## [3.12.1] - 2026-05-12

This is a **patch release** that closes out Plan 00101 (recap-stoppage / silent-stop investigation). The plan was prematurely closed in v3.12.0; this release delivers the outstanding Phases 5/6/7 — handler-level recovery from `tool_use_error` followed by a silent agent stop, plus an acceptance probe that wires the recovery contract into the H-1 release gate.

### Added

- **`AutoContinueStopHandler` Branch 2.5 — `tool_use_error` recovery (Plan 00101 Phase 6)**: When the last `tool_result` in the transcript has `is_error=true` and the agent stops silently, the Stop handler now returns `decision=block` with a recovery-specific reason prefixed `TOOL ERROR RECOVERY:` directing the agent to Read-before-Edit and retry. Previously the agent fell through to the generic explain-or-continue branch and silently re-entered the same failure mode (the v3.12.0 field-bug shape: agent calls `Edit` on an unread file → Claude Code returns `tool_use_error` → agent stops → repeat).
- **`TranscriptReader.last_tool_result_was_error()` helper (Plan 00101 Phase 6)**: New transcript-introspection method that locates the most recent `tool_result` content block and returns `True` when `is_error=true`. Used by `AutoContinueStopHandler` Branch 2.5; reusable for any handler that needs to gate on the last tool-call outcome.
- **`tests/acceptance/test_tool_use_error_recovery.py` — H-1 acceptance probe (Plan 00101 Phase 7)**: New two-case acceptance test wired into `RELEASING.md` Step 12.0. Positive case asserts Branch 2.5 fires with the `TOOL ERROR RECOVERY:` reason on `is_error=true` silent stops. Negative control asserts Branch 2.5 stays dormant on `is_error=false` and the dispatcher falls through to the default branch. Skips cleanly when no daemon is running locally; under H-1 the daemon is always started before this step, so a skip there is itself an abort condition.
- **`AutoContinueStopHandler.get_claude_md()` Read-before-Edit guidance (Plan 00101 Phase 5)**: The handler's CLAUDE.md guidance now includes explicit Read-before-Edit instruction, a description of the `tool_use_error` recovery shape, and re-entry `STOPPING BECAUSE:` reminders so the agent recognises the recovery pattern when the daemon re-fires.

### Changed

- **`RELEASING.md` Step 12.0 — H-1 gate extended to 19 combined tests (Plan 00101 Phase 7)**: H-1 acceptance suite now runs `test_diagnostic_scripts.py` (15) + `test_install_sh_end_to_end.py` (2) + `test_tool_use_error_recovery.py` (2) = 19 passed. ANY failure in any file = abort release. Documents the v3.12.0 silent-stop recurrence and the gate that prevents it returning.
- **Plan 00101 closed (Phases 5/6/7/8 delivered post-v3.12.0)**: Plan moved to `CLAUDE/Plan/Completed/`. `CLAUDE/Plan/README.md` index updated — Active Plans count 4 → 3, Completed Plans count 90 → 91. Plan close-out section appended documenting all three phase deliverables, QA results (12/13 green), and the release vehicle decision.

## [3.12.0] - 2026-05-12

This is a **batch-delivery release** that closes out the Plan 00107 meta-plan — a six-wave audit-and-close of the backlog accumulated across the v3.x stability cycle. Most of the bundled plans were already shipped in prior releases or superseded by other work; their PLAN.md status records have been reconciled in this release. Two source-code changes ship in this release: a security-tightening fix to `auto_approve_reads` and a behaviour fix to `markdown_organization`'s plan-redirect path.

### Added

- **`utils/permission_mode.py` — single source of truth for permission-mode detection (Plan 00106)**: New helper module that reads `permission_mode` from hook input and provides a typed predicate for bypassPermissions (YOLO) mode. Used by `auto_approve_reads` to ensure the handler only auto-approves when the user has explicitly opted into bypassPermissions mode.

### Fixed

- **`auto_approve_reads` security tightening — only auto-approve in bypassPermissions mode (Plan 00106)**: The handler previously auto-approved Read/Glob/Grep permission requests regardless of the active permission mode. This meant that in `default`, `plan`, `acceptEdits`, and `dontAsk` modes — where the user has NOT opted out of per-tool approvals — the daemon was silently approving on their behalf. The handler now defers in every mode except `bypassPermissions`, restoring Claude Code's normal approval prompt for users who have not explicitly chosen YOLO mode. **Security impact**: previously, any read-only Read/Glob/Grep request bypassed user approval regardless of mode. Users running in `default` mode were not getting the approval prompts they expected.
- **`markdown_organization` plan-redirect path now returns ALLOW (Plan 00086)**: `_handle_plan_write` previously returned the wrong decision type for plan-mode write redirects to `CLAUDE/Plan/`. The handler now correctly returns `Decision.ALLOW` when redirecting a plan file write to its proper destination, so the redirect actually takes effect instead of silently failing.
- **`PermissionRequest` `hello_world` handler — sibling registration consistency**: The PermissionRequest `hello_world` test handler is now registered consistently with other event-type hello_world handlers, restoring symmetry across the event-type matrix.

### Changed

- **Plan 00107 batch-delivery meta-plan executed across six waves**: Plans 00063, 00077, 00081, 00086, 00089, 00096, 00099, 00101, 00106 reconciled — each marked Complete (Already Shipped), Cancelled (Superseded), or moved to Completed/ with disposition evidence cited (file/line). Plan 00100 marked Residue Scope (Phases 0–3.9 shipped; Phases 3.5/4/5/6 deferred). Plan 00085 deferred to a future release with documented rationale (8-phase fresh-TDD scope qualitatively different from the audit-and-close pattern). See `CLAUDE/Plan/Completed/00107-batch-delivery-meta/PLAN.md` for the full disposition table.
- **`CLAUDE/Plan/README.md` index reconciled**: Active/Completed/Cancelled sections updated to reflect the batch outcome; statistics updated accordingly.
- **Plan workflow standard — no completion dates in plan index**: Plan index entries no longer carry completion dates; commit hashes recorded in the plan's "Notes & Updates" section are the authoritative "when". The `validate_instruction_content` blocking handler enforces this on CLAUDE.md and README.md by blocking ephemeral ISO-date content. Documented in `CLAUDE/PlanWorkflow.md`.

## [3.11.0] - 2026-05-08

### Added

- **13th QA gate — capture-corruption static+dynamic check (`scripts/qa/audit_capture_corruption.py`, Plan 00105 Phase 2)**: New QA gate scans every `scripts/install/*.sh` helper for the print-before-echo anti-pattern that caused the v3.10.0 SEV-1. Detects functions that write to stdout (via `echo`/`printf` without `>&2`) before or alongside a bare `echo` return value, and validates that `VAR=$(fn)` capture sites are safe. Integrated into `run_all.sh` as check 13.
- **H-1 install.sh end-to-end acceptance gate (`tests/acceptance/test_install_sh_end_to_end.py`, Plan 00105 Phase 1 Task 1.1)**: New deterministic acceptance test that runs the production `install.sh` against a fresh fixture project (isolated tmpdir, no pre-existing venv) and asserts the daemon starts successfully. Closes the gap that allowed the v3.10.0 SEV-1 to escape: the previous H-1 gate synthesised state via `write-venv-metadata` directly instead of exercising the real `ensure_venv` capture chain.
- **H-1 `upgrade_version.sh` end-to-end acceptance gate (`tests/acceptance/test_install_sh_end_to_end.py`, Plan 00105 Phase 1 Task 1.3)**: Extends the install gate to also exercise `upgrade_version.sh` against a fixture project that has already been installed, verifying the full upgrade path end-to-end.
- **Parameterised self-bootstrap stanza extended to all four diagnostic scripts (Plan 00105 Phase 4)**: `daemon-cli.sh`, `health-check.sh`, and `init-handlers.sh` now include the same sha256-verified self-bootstrap stanza as `upgrade.sh`. The stanza is parameterised by `$(basename "$0")` so each script verifies its own entry in `bootstrap-checksums.txt`. `RELEASING.md` Step 14 updated to publish all four scripts as release artifacts. Closes Plan 00104 Decision 3.B (deferred from v3.10.0).

### Changed

- **`venv.sh` overlay-fs hardlink→copy fallback now announces via `print_warning` (Plan 00105 Phase 5)**: The fallback from hardlink to full copy (triggered on overlay filesystems where hardlinks are unavailable) previously used `print_verbose`, which is silent unless `VERBOSE=1`. It now uses `print_warning` so the fallback is always visible. Fixes the silent-fallback antipattern identified in Plan 00100 v2 architectural decision. Retry logic remains in `create_venv_at_path` (not `verify_venv`) per architectural decision.
- **`RELEASING.md` Step 12.0 updated — H-1 gate now covers both `test_diagnostic_scripts.py` and `test_install_sh_end_to_end.py` (Plan 00105 Phase 1 Task 1.2/1.4)**: The step now requires both files to pass (17 combined tests: 5+1 diagnostic, 1+1 install end-to-end, plus version-detection bug fix). Expected counts updated in documentation. Wires the new install gate into the mandatory blocking release pipeline.
- **Plan 00103 housekeeping — Completed/ moved and README index updated (Plan 00105 Phase 6)**: Completed plan folders moved to `CLAUDE/Plan/Completed/`; `CLAUDE/Plan/README.md` updated to reflect current active/completed plan counts.

### Fixed

- **Latent version-detection bug in `_resolve-venv.sh` (Plan 00105 Phase 1 Task 1.4)**: A subtle off-by-one in the version-string comparison logic caused version detection to misfire in certain edge cases. Fixed as part of wiring the H-1 install gate.
- **`scripts/install/*.sh` helpers audited and cleared of print-before-echo anti-pattern (Plan 00105 Phase 3)**: Full audit of every install helper confirmed no remaining instances of progress output written to stdout before a capture-site `echo`. Audit is now enforced by the 13th QA gate at every future commit.

## [3.10.1] - 2026-05-01

### Fixed

- **SEV-1 regression: `print_info`-on-stdout broke every `/hooks-daemon upgrade`**: v3.10.0 shipped with `print_info`, `print_success`, `print_warning`, `print_verbose`, `print_header`, and `log_step` writing to stdout. The install scripts use `VAR=$(helper ...)` to capture return values from helpers like `ensure_venv` (which echoes the venv path on stdout). Any progress message printed before the echo corrupted the capture, producing a two-line `$VENV_PATH` such that `$VENV_PATH/bin/python` resolved to a non-existent path and `verify_venv` failed. Every existing v2.x → v3.10.0 upgrade path was broken in the field. Fix: every helper except `print_error` (which was already correct) now writes to stderr. The H-1 acceptance gate added in v3.10.0 did not catch this because its fixture synthesised state via `write-venv-metadata` directly instead of running the actual `ensure_venv` capture chain.

### Added

- **Regression test `tests/integration/test_install_output_stream_separation.py`**: Eight focused tests that exercise the exact `VAR=$(fn)` capture pattern that v3.10.0 broke. Asserts every progress helper writes to stderr only, and that a function calling helpers before its `echo` produces an uncorrupted capture. Would have caught the v3.10.0 regression at QA time.

### Added

- **Canonical resolver library `scripts/lib/resolve_venv.sh` (Plan 00104 Phase 4)**: Single source of truth for the four shell-side resolver concerns — `resolve_existing_venv_python`, `verify_venv`, `venv_lock_hash_matches`, and `read_metadata_field`. Every shell caller delegates to this library; the previous five independent reimplementations (`_resolve-venv.sh`, `venv-include.bash`, `venv_resolver.sh`, `init.sh::_resolve_python_cmd`, `venv.sh::venv_lock_hash_matches`) are now thin shims that source it. Closes the structural cause of the v3.9.0 field-report regression series.
- **Canonical-callers static-check (12th QA gate, Plan 00104 Phase 6)**: New QA check `scripts/qa/run_canonical_callers_check.sh` scans every shell script in the repo and asserts that any caller of `resolve_existing_venv_python`, `verify_venv`, `venv_lock_hash_matches`, or `read_metadata_field` either *is* `scripts/lib/resolve_venv.sh` or sources it. Catches future drift at QA time rather than in field reports. Integrated into `run_all.sh` as check 12.
- **Multi-host NFS fail-fast and `requires-python` cross-check (Plan 00104 Phase 7)**: The canonical resolver now refuses to use a venv whose `.daemon-metadata.json` was last written by a different host (multi-host NFS scenario), and validates the venv's Python interpreter against `pyproject.toml`'s `requires-python` constraint at resolution time. Both produce a clear non-zero exit with a directive rather than silently using an incompatible environment.
- **Hot-path cache for `_resolve_python_cmd` (Plan 00104 Phase 8)**: `init.sh::_resolve_python_cmd` now caches the resolved Python path in a per-shell-process variable, so repeated invocations within the same shell session pay the resolution cost only once. Restores hot-path latency to pre-resolver-library levels.
- **Skill `upgrade.sh` self-bootstrap with sha256 verification (Plan 00104 Task 5.1, Decision 3.C)**: The hooks-daemon skill's `upgrade.sh` now fetches the latest `upgrade.sh` body and `bootstrap-checksums.txt` from the GitHub release, verifies the body against the published sha256, and re-execs the fresh body before invoking the rest of the upgrade. Aborts loudly on network failure rather than silently falling back to the stale local copy. Closes Issue #1 from the 2026-05-01 field report.
- **H-1 acceptance gate `tests/acceptance/test_diagnostic_scripts.py` (Plan 00104 Phase 9)**: Five deterministic acceptance cases that mandate-test the production diagnostic scripts end-to-end against a fixture project — `write-venv-metadata` records the venv's own `bin/python`, `daemon-cli.sh status` runs without `ModuleNotFoundError`, `health-check.sh` runs without `ModuleNotFoundError` (Issue #6), skill `upgrade.sh` self-bootstrap fetches and re-execs the fresh body, and skill `upgrade.sh` aborts loudly on network failure. Wired into `RELEASING.md` as Step 12.0 (BLOCKING) — v3.10.0 cannot ship without these passing.
- **`upgrade_version.sh` tolerates fresh-clone no-venv state (Plan 00104 Task 5.2)**: When invoked on a fresh clone before the first `install.sh`, `upgrade_version.sh` now detects the absence of any venv and exits with a clear "run install.sh first" directive instead of crashing inside the version-bump path.

### Fixed

- **Issue #4 — `cli.py:1415` `.resolve()` recorded `python_path` as `/usr/bin/python3.11` instead of the venv's `bin/python` (Plan 00104 Task 2.1)**: The `write-venv-metadata` CLI subcommand applied `Path.resolve()` to the input path, which on systems where the venv's `bin/python` is a symlink to the system interpreter resolved to the system path. The metadata file then recorded the system Python rather than the venv Python, causing every downstream consumer to invoke `/usr/bin/python3.11` (no daemon site-packages → `ModuleNotFoundError`). The `.resolve()` call has been dropped; the input path is recorded verbatim. Reported in field report `context/2026-05-01-field-report.md` as the root cause of all six observed failures.
- **Issue #6 — `health-check.sh` phantom `ModuleNotFoundError` (Plan 00104 Task 2.2)**: A regression test for Issue #6 confirms that the Issue #4 fix also resolves the phantom `ModuleNotFoundError` in `health-check.sh`. Both bugs share the same root cause: a corrupted `python_path` in `.daemon-metadata.json`.
- **Issue #3 — stray `uv.lock` accumulated under `untracked/` (Plan 00104 Task 2.3)**: `untracked/` was missing from `.gitignore`'s explicit `uv.lock` rules, allowing stray `uv.lock` files generated by ad-hoc `uv sync` runs to accumulate and pollute the worktree. The skill `upgrade.sh` now cleans stray `uv.lock` files under `untracked/` before invoking `uv sync`, and `.gitignore` is updated to exclude them.
- **Silent-fallback antipattern removed from `create_venv_at_path` (Plan 00104 Task 5.3.A)**: The function previously caught venv-creation failures and silently fell through to a default path, masking the real failure. The fallback has been removed; failures now propagate with a clear directive.
- **`venv_lock_hash_matches` delegates to canonical lib (Plan 00104 Task 5.8)**: The lock-hash comparison function in `venv.sh` now delegates to `scripts/lib/resolve_venv.sh::venv_lock_hash_matches` instead of carrying its own implementation. Eliminates a sixth resolver-site that v3.9.1 had not consolidated.

### Changed

- **All five resolver sites collapsed to canonical shims (Plan 00104 Phase 5)**: `_resolve-venv.sh` (Task 5.4), `venv-include.bash` (Task 5.5), `venv_resolver.sh` (Task 5.6), `init.sh::_resolve_python_cmd` (Task 5.7), and `venv.sh::venv_lock_hash_matches` (Task 5.8) are now thin shims that source `scripts/lib/resolve_venv.sh` and delegate. The previous independent reimplementations are gone — there is exactly one resolver implementation in the repo.
- **`RELEASING.md` Step 12.0 added — H-1 diagnostic-script gate (BLOCKING)**: The release pipeline now runs the H-1 acceptance gate before any other acceptance testing. Any failure aborts the release immediately.

## [3.9.1] - 2026-05-01

### Fixed

- **`paths.py` module-load crash under Python < 3.11 (Plan 00103, commit 6.B)**: `import tomllib` at module top caused a `ModuleNotFoundError` on any host where the system `python3` is 3.9 or 3.10, even when a compatible Python (3.11+) was co-resident and the daemon itself was running healthily on it. The import is now deferred inside a `_load_toml_or_raise()` helper function. The `resolve-venv` CLI subcommand — which does not use TOML — now works under any Python 3.x. Subcommands that genuinely require `tomllib` (e.g. `check-venv-fresh`) fail fast with a clear error message rather than a silent module-load crash. Reported in field report `context/2026-04-30-field-report.md`.
- **Silent venv-resolution failure at five shell sites (Plan 00103, commits 6.C–6.G)**: All five shell-side resolver sites (`_resolve-venv.sh`, `venv-include.bash`, `scripts/install/venv_resolver.sh`, `init.sh::_resolve_python_cmd`, `scripts/install/venv.sh::venv_lock_hash_matches`) suppressed SSOT errors via `2>/dev/null` and fell back silently to the retired legacy `untracked/venv/bin/python` path when the SSOT crashed. This caused every diagnostic helper script (`health-check.sh`, `daemon-cli.sh status`) to report false "Daemon installation may be corrupted" errors even when the daemon process was healthy. Each site now surfaces stderr from the SSOT, removes the legacy silent fallback, and exits non-zero with a clear directive when resolution genuinely fails.
- **Bootstrap scripts accepted bare `python3` as a Python candidate (Plan 00103, commit 6.H — Decision 3 Rule B)**: `install.sh` and `upgrade.sh` used `${HOOKS_DAEMON_PYTHON:-python3}` as a fallback candidate, making bootstrap a dice-roll on hosts where `python3 → 3.9` (RHEL/CentOS). Bootstrap now probes explicit versioned commands (`python3.13`, `python3.12`, `python3.11`) and any `python3.NN` with `NN >= 11` discovered via `compgen`, with no bare `python3` candidate. `HOOKS_DAEMON_PYTHON` override is honoured only after version validation.
- **`venv_lock_hash_matches` used bare `python3` instead of the venv's own interpreter (Plan 00103, commit 6.G — Decision 3 Rule A)**: The lock-hash comparison function in `venv.sh` invoked `python3` directly, bypassing the venv. It now uses the venv's own `bin/python`, ensuring the hash comparison runs under the correct interpreter on the upgrade path.
- **Smoke-test daemon-start timeout too short (commit `cb46824`)**: The subprocess timeout for waiting on daemon startup in smoke tests was 2 seconds, causing intermittent false failures on slower CI hosts. Increased to 10 seconds.

### Added

- **Acceptance fixtures for the v3.9.0 field regression (Plan 00103, commit 6.I)**: Two deterministic acceptance tests in `tests/acceptance/test_v391_field_regression.py` reproduce the field bug without requiring Docker: a PATH-shim approach installs a hostile `python3` stub (returns `Python 3.9`, crashes on `import tomllib`) alongside a real venv keyed to a 3.11+ interpreter. `test_resolve_venv_succeeds_when_path_python3_is_broken` asserts the resolver finds the venv interpreter and never invokes the broken PATH `python3`. `test_resolve_venv_fails_fast_with_directive_when_no_venv` asserts a clear non-zero exit with an install directive when no venv exists. Docker fixtures (`tests/integration/fixtures/multi-python.Dockerfile`, `single-python-39.Dockerfile`) are also committed for full-fidelity CI runs against a real Python 3.9 base image.

## [3.9.0] - 2026-04-29

### Added

- **`git_filemode_checker` handler (SessionStart, priority 53)**: New advisory handler that warns when `git core.fileMode=false` is detected. On macOS/Linux this setting silently discards executable-bit changes, causing hook wrappers to lose their exec bit and breaking the daemon invocation chain. The handler surfaces this as a session-start advisory so developers can fix it immediately.
- **`bash <path>` settings.json hook invocation + auto-migration (Plan 00102)**: Hook entries in `.claude/settings.json` are now invoked via `bash "$CLAUDE_PROJECT_DIR"/.claude/hooks/<event>` instead of a direct path reference. This defends against exec-bit loss (Issue #29): even if a hook wrapper loses its executable permission, `bash <path>` still runs it. The installer writes the new form; an auto-migration routine silently upgrades existing installations on daemon restart — no manual action required.
- **`init.sh` exec-bit self-heal (Plan 00102)**: `init.sh` now detects hook wrapper files that have lost their executable bit and calls `chmod +x` to restore them before invoking the daemon. Provides a second layer of defense against the Issue #29 exec-bit loss failure mode.
- **Shell-script error-hiding auditor (Issue #29 QA gap)**: New QA check (`scripts/qa/run_error_hiding_check.sh`) scans all shell scripts in the repo for patterns that silently suppress errors (`2>/dev/null`, `|| true`, `|| :`, `>/dev/null 2>&1` on non-read commands). Integrated into `run_all.sh` as check 11. Closes the gap that allowed the Issue #29 `chmod` failure to go undetected.
- **Fingerprint-keyed venv SSOT with `.daemon-metadata.json` (Plan 00100)**: New `DaemonVenvMetadata` dataclass and `AtomicMetadataStore` provide a single source of truth for the active venv path, Python version, and lock hash. Written atomically on venv creation; read by all consumers (daemon startup, skill wrappers, install/upgrade scripts) through a unified `resolve_existing_venv_python()` API. Eliminates the class of fingerprint-recomputation bugs fixed piecemeal in v3.8.x.
- **`DaemonVenvMetadata` schema and atomic read/write (Plan 00100 Tasks 3.1–3.3)**: `daemon.paths` exposes `read_daemon_metadata()` / `write_daemon_metadata()` using `os.replace()` for atomic writes. Includes `lock_hash` field so the resolver can detect stale venvs without re-running `uv lock`.
- **`lock_hash` authoritative freshness signal (Plan 00100 Task 3.7)**: The venv resolver uses the `lock_hash` stored in `.daemon-metadata.json` to determine whether the existing venv is fresh, avoiding unnecessary `uv sync` runs on every startup.
- **`can_inline_bootstrap` precondition predicate (Plan 00100 Task 3.5.1)**: New predicate centralises the decision of whether inline bootstrap (venv creation at startup time) is safe to attempt, replacing scattered ad-hoc checks.
- **`skill-wrapper` Python version pre-check (Plan 00100 Task 0.3)**: Skill wrappers now verify the resolved Python meets the minimum version requirement before attempting to start the daemon, providing a clear error message instead of a cryptic import failure.
- **`uv lock` CI gate and contributor docs (Plan 00100 Task 3.0)**: `uv.lock` is now committed and a CI check ensures it stays in sync. `CONTRIBUTING.md` documents the `uv` workflow.
- **CLAUDE.md guidance for four previously-silent handlers**: Added `get_claude_md()` content for `daemon_location_guard`, `pip_break_system`, `sudo_pip` (all PreToolUse blocking), and `dismissive_language_detector` (Stop advisory) so agents see the rules before triggering the hook rather than only after a denial. Surfaced as part of the v3.9.0 release-process CLAUDE.md guidance audit.

### Changed

- **`resolve_existing_venv_python()` as unified Python SSOT (Plan 00100)**: All venv-path consumers — daemon startup, skill bash wrappers, `venv-include.bash`, install/upgrade scripts, `client_validator.py` — now route through the same 4-step precedence: `$HOOKS_DAEMON_VENV_PATH` → fingerprint-keyed path from `.daemon-metadata.json` → glob scan of `untracked/venv-*/bin/python` → legacy `untracked/venv/bin/python`. Removes the per-consumer reimplementation that caused the v3.8.x regression series.
- **Eager upgrade cleanup leaves exactly one venv (Plan 00100 Task 3.9)**: After a successful venv rebuild the upgrade path now removes all stale `untracked/venv-*` directories, keeping only the current fingerprint-keyed venv. Prevents disk accumulation across Python version changes.
- **`resolve_existing_venv_python()` refuses legacy-stamped venvs (Plan 00100 Task 3.5)**: If `.daemon-metadata.json` records a legacy (pre-fingerprint) path that no longer exists, the resolver forces a rebuild rather than silently falling back to a potentially incompatible environment.
- **Path-slug disambiguation in fingerprint SSOT (Plan 00100 Task 3.0.5)**: The fingerprint now incorporates a path slug derived from the project root, preventing two projects with identical Python environments from sharing a venv directory.
- **All three bash resolvers delegate to SSOT (Plan 00100 Phase 2)**: `scripts/upgrade.sh`, `scripts/venv-include.bash`, and `scripts/install/venv_resolver.sh` all shell out to the Python SSOT via `resolve-venv` CLI subcommand, eliminating bash-side fingerprint reimplementation.
- **`upgrade.sh` bootstrap simplified to PID-kill only (Plan 00100 Task 2.5)**: Removed the fragile process-scan logic from `upgrade.sh`; it now only kills the daemon by PID file, delegating all venv resolution to the SSOT.

### Fixed

- **Silent-stop discriminator distinguishes genuine re-entry (Plan 00101)**: The `auto_continue_stop` handler was incorrectly classifying some genuine task completions as "silent stops" that needed auto-continuation. The updated discriminator uses a richer signal set — including prior-turn tool use, response length, and explicit completion language — to distinguish genuine stops from mid-task pauses.
- **Hook wrapper exec-bit loss — `chmod` failures no longer silenced (Issue #29)**: `set_hook_permissions()` in self-install mode previously caught and swallowed `PermissionError` from `chmod`, masking the failure. The error is now re-raised so the installer and daemon startup fail fast with a clear message rather than producing hooks that silently do nothing.
- **`restart_daemon_verified` slow-startup false-negative (Plan 00100 Task 0.2)**: The daemon restart verifier polled for process readiness with a fixed short timeout. On slow machines or under load the daemon could still be initialising when the poll fired, producing a false "restart failed" advisory. The verifier now uses an adaptive wait with exponential backoff.
- **`uv sync` file-visibility race at source (Plan 00100 Task 0.1)**: `uv sync` was invoked before the source tree was fully flushed to disk after a `git checkout`, causing it to occasionally miss newly added files and install a stale environment. A sync barrier was added before the `uv sync` call.
- **`markdown_organization` allows standard repo-root files**: `CONTRIBUTING.md`, `SECURITY.md`, and other conventional root-level markdown files were incorrectly blocked by the organisation handler. The handler now recognises the standard set of repo-root filenames as always-allowed.

### Removed

- **Dead `venv.sh` functions and TODO legacy fallbacks (Plan 00100 Phase 1)**: Removed functions from `venv.sh` that were superseded by the SSOT architecture, along with their accompanying `# TODO: remove legacy fallback` comments. The legacy `untracked/venv/` path is still supported as a final fallback but is no longer the primary resolution path.

## [3.8.2] - 2026-04-22

### Fixed

- **Hardcoded legacy `untracked/venv/bin/python` paths across install, upgrade, QA, and diagnostic scripts**: v3.7.0 moved the venv to `untracked/venv-py{MM}-{fp}/` and auto-deletes the legacy `untracked/venv/` after a successful upgrade, but many scripts still referenced the old path directly. v3.8.1 fixed the skill wrappers and `venv-include.bash`; v3.8.2 completes the cleanup for every remaining consumer. Affected scripts — `scripts/upgrade.sh`, `scripts/upgrade_version.sh`, `scripts/install/project_detection.sh`, `scripts/install/rollback.sh`, `scripts/install/validation.sh`, `scripts/validate_worktrees.sh`, `scripts/setup_worktree.sh`, `scripts/detect_location.sh`, `scripts/debug_hooks.sh`, `scripts/qa/run_all.sh`, `scripts/qa/run_strategy_pattern_check.sh` — now resolve the venv through the new shared `scripts/install/venv_resolver.sh` SSOT helper and only fall through to the legacy path when the resolver is unavailable.
- **`client_validator.py` reported "venv missing" on fingerprint-keyed installs**: The installer validator checked `untracked/venv/bin/python` directly instead of the v3.7.0+ fingerprint-keyed path, so `install.sh`'s post-install validation flagged every correctly-installed v3.7.0+ install as broken. `client_validator.py` now calls the Python-side SSOT `daemon.paths.resolve_existing_venv_python()` and applies the same 4-step precedence as every other consumer.
- **`init.sh` missed scan-fallback between fingerprint-match and legacy**: `_resolve_python_cmd()` previously fell straight to the legacy `untracked/venv/bin/python` when the recomputed fingerprint did not match an existing venv directory, even when another `venv-*/bin/python` was present (the same bug v3.8.1 fixed in the skill resolver). `init.sh` now scans `untracked/venv-*/bin/python` before the legacy fallback, so agents whose PATH `python3` differs from the installer's Python still find the real venv.
- **`CLAUDE/UPGRADES/upgrade-template/verification.sh` hardcoded legacy path**: The generic verification template shipped to every future upgrade guide checked `untracked/venv/bin/python`, meaning any upgrade guide generated from the template would false-fail on v3.7.0+ installs. The template now applies the same scan-fallback precedence as every other consumer.

### Added

- **`scripts/install/venv_resolver.sh` — shared bash SSOT for install/upgrade/verify scripts**: New bash helper that implements the canonical 4-step resolution precedence — `$HOOKS_DAEMON_VENV_PATH` → `untracked/venv-{current-fingerprint}/bin/python` → first matching `untracked/venv-*/bin/python` → legacy `untracked/venv/bin/python`. Mirrors `src/.../skills/hooks-daemon/scripts/_resolve-venv.sh` and `daemon.paths.resolve_existing_venv_python()` so all four SSOTs (Python, install bash, skill bash, `venv-include.bash`) stay in lockstep. Covered by 7 new integration tests in `tests/integration/test_install_venv_resolver.py`.
- **`daemon.paths.resolve_existing_venv_python()` — Python SSOT**: Exposes the same 4-step precedence to Python consumers (currently used by `client_validator.py`, with room for other call sites to migrate). Covered by new unit tests in `tests/unit/daemon/test_paths_resolve_existing_venv.py`.

## [3.8.1] - 2026-04-22

### Fixed

- **Skill wrapper venv resolver broken when system `python3` differs from the installer's chosen Python**: v3.8.0's `_resolve-venv.sh` recomputed the fingerprint using `${HOOKS_DAEMON_PYTHON:-python3}`, but the installer may have built the venv with a specific interpreter (e.g. `/usr/bin/python3.13`) that produces a different fingerprint than the `python3` on PATH at skill-invocation time (e.g. 3.9). On such systems the resolver computed a mismatched fingerprint, failed to find the real `venv-py313-<fp>` directory, and fell through to the legacy `untracked/venv/` path — which v3.7.0 auto-deletes after a successful upgrade. Result: `/hooks-daemon status`/`health`/`init-handlers` reported "Python venv not found" on v3.7.0+ installs despite a healthy running daemon. The resolver now scans for any existing `untracked/venv-*/bin/python` as a fallback after fingerprint-match fails and before falling through to legacy. The same scan fallback was applied to `scripts/venv-include.bash`'s `_resolve_venv_dir()`. Covered by 3 new integration tests in `tests/integration/test_skill_scripts_venv_resolution.py::TestFingerprintMismatchFallback`.

## [3.8.0] - 2026-04-22

### Fixed

- **Hooks-daemon skill wrapper scripts broken on v3.7.0+ installs**: The `/hooks-daemon` skill wrappers (`daemon-cli.sh`, `health-check.sh`, `init-handlers.sh`) hardcoded the pre-v3.7.0 venv path `$DAEMON_DIR/untracked/venv/bin/python`. On fresh v3.7.0 installs with only a fingerprint-keyed venv at `untracked/venv-py{MM}-{fp}/`, every skill invocation died with "Python venv not found: …/untracked/venv/bin/python" and the skill was unusable. A new shared helper `_resolve-venv.sh` now ships alongside the wrappers and applies the same resolution precedence as `init.sh`'s `_resolve_python_cmd()`: `$HOOKS_DAEMON_VENV_PATH` (explicit override) → `untracked/venv-{fingerprint}/bin/python` (v3.7.0+) → `untracked/venv/bin/python` (legacy fallback). All three wrappers now source the helper. The skill is restored on v3.7.0+ installs without regressing pre-v3.7.0 layouts.
- **Venv cleanup and inspection broken in normal-install mode**: The post-install cleanup and `list-venvs`/`prune-venvs` inspection paths resolved against `self_install_mode` defaults and failed silently in normal-install setups. Fixed path resolution so both modes behave identically.

### Added

- **`gh_pr_comments` handler**: `gh pr view <N>` without `--comments` is now blocked by a `PreToolUse` handler at priority 40. PR comments often contain review feedback and decisions not in the PR body; requiring the flag prevents agents from missing critical context. `gh pr view <N> --comments` and `gh pr view <N> --json title,body,comments` are allowed. Mirrors the existing `gh_issue_comments` handler.

## [3.7.0] - 2026-04-21

### Added

- **Fingerprint-keyed venv layout (`untracked/venv-py{MM}-{fp}/`)**: The daemon now keys its virtual environment by a Python-environment fingerprint — `md5(sys.version | sys.base_prefix | platform.machine())[:8]` — so concurrent containers sharing the same image reuse one venv while distinct Python environments (different version, prefix, or architecture) get their own isolated venv. The legacy path `untracked/venv/` is retained as a fallback if the fingerprint venv is absent, preserving full backwards compatibility.
- **Auto-bootstrap on first startup in a new environment**: A stamp-based invalidation mechanism detects when the current Python environment has no matching venv. On the first daemon start in a new environment, `ensure_venv()` provisions a fresh fingerprint-keyed venv automatically. Subsequent starts skip the check for zero-overhead operation. The CI gate (`HOOKS_DAEMON_SKIP_VENV_BOOTSTRAP=1` or `CI=true`) disables bootstrap to keep CI fast.
- **Auto-deletion of legacy `untracked/venv/` after successful upgrade**: The installer and upgrader now delete the pre-fingerprint `untracked/venv/` once the fingerprint-keyed venv is provisioned and the daemon is confirmed RUNNING. The deletion is skipped if the daemon fails to start, ensuring safe fallback. Self-install mode and normal install mode are both handled.
- **`list-venvs` CLI subcommand**: `$PYTHON -m claude_code_hooks_daemon.daemon.cli list-venvs` displays a table of all venvs under the daemon's untracked directory, with columns for name, Python version, size, and whether it is the current-environment venv. Accepts `--json` for machine-readable output.
- **`prune-venvs` CLI subcommand**: `$PYTHON -m claude_code_hooks_daemon.daemon.cli prune-venvs` removes stale or legacy venvs. Modes: `--legacy` (removes only the pre-fingerprint `untracked/venv/`), `--all-except-current` (removes all fingerprint venvs except the one for the active Python environment), `--stale` (removes venvs whose stamp predates the installed daemon version). Always requires `--force` to delete; `--dry-run` previews what would be removed. The current-environment fingerprint venv is never deleted by any mode.
- **`cmd_repair` retargeted to fingerprint-keyed path**: The `repair` CLI subcommand now rebuilds the venv at `get_venv_path()` (the fingerprint-keyed path for the active Python environment) rather than the legacy `untracked/venv/`. This ensures repair is always coherent with the environment that is actually running the daemon.
- **Fingerprint SSOT helpers (Python + bash)**: A shared `get_venv_fingerprint()` function and its bash equivalent (`venv-include.bash`) provide a single source of truth for the fingerprint algorithm across Python code, shell scripts, and the installer. All scripts (`init.sh`, `install.sh`, `upgrade.sh`, QA scripts) resolve `PYTHON_CMD` lazily via the SSOT helper at runtime rather than at clone time.
- **`init.sh` lazy `PYTHON_CMD` resolution**: `init.sh` now sources `venv-include.bash` to resolve the correct fingerprint-keyed venv path dynamically on every invocation, ensuring that the shell functions used by Claude Code hooks always target the active Python environment's venv regardless of which Python ran the installer.

### Changed

- **Install and upgrade scripts use fingerprint-keyed paths**: `install.sh` and `upgrade.sh` now call `ensure_venv()` to provision or reuse the fingerprint-keyed venv, replacing hard-coded `untracked/venv/` paths. QA scripts (`run_all.sh`, `run_tests.sh`, etc.) resolve `PYTHON_CMD` via `venv-include.bash` for the same reason.

## [3.6.0] - 2026-04-20

### Added

- **`git stash` blocked by default with `MUST_STASH_BECAUSE` escape hatch**: The `git_stash` handler default mode has changed from `warn` to `deny`. Stashing is now blocked unless the command is prefixed with `MUST_STASH_BECAUSE="<reason>"` (e.g. `MUST_STASH_BECAUSE="switching branches for hotfix" git stash`). An empty or missing reason does not bypass the block. The deny message explains the escape hatch. To revert to advisory-only behaviour, set `handlers.pre_tool_use.git_stash.options.mode: warn` in `.claude/hooks-daemon.yaml`.
- **Auto-commit `CLAUDE.md` after daemon restart injection**: When the daemon restarts and regenerates the `<hooksdaemon>` guidance section in `CLAUDE.md`, the file is now automatically committed if dirty. This prevents LLMs from seeing an unexplained dirty `CLAUDE.md` and attempting to revert or stash it. The commit uses `git commit --only` for atomic single-file commits, touches no other staged files, and skips silently in non-git repos or when git operations fail.

## [3.5.0] - 2026-04-16

### Added

- **Implicit monorepo support for `vendor/` and `node_modules/` in `markdown_organization` handler**: The `markdown_organization` handler now treats `vendor/` (PHP Composer) and `node_modules/` (npm) dependency directories as implicit monorepo roots. Normal per-package markdown rules apply within each package subtree — files in recognised locations such as `docs/` are allowed, while files in unrecognised locations are blocked — preventing spurious blocks on markdown files shipped inside third-party packages. The deny message now advises users about the `allowed_markdown_paths` and `monorepo_subproject_patterns` config options. The handler's `get_claude_md()` guidance documents the dependency-directory behaviour so agents understand why markdown in vendor trees is handled differently.

## [3.4.0] - 2026-04-15

### Added

- **Hook-registration drift detection at SessionStart**: The `hook_registration_checker` handler now detects and flags two additional policy violations beyond duplicate hooks: (1) any `hooks` entry present in `settings.local.json` is flagged as a policy violation (previously only duplicates of `settings.json` entries were flagged; now any hooks in `settings.local.json` are caught regardless of whether they duplicate `settings.json`); (2) any hook command that does not invoke the daemon wrapper (`.claude/hooks/{event}`) is flagged as a legacy-style bypass, with guidance to port the logic into a project-level handler via `init-project-handlers`.
- **`cli health` surfaces hook-registration drift**: The `health` CLI subcommand now includes hook-registration validation in its output, giving operators an install-time and upgrade-time check for misplaced hooks and legacy-style commands without needing to start a new Claude Code session.

## [3.3.1] - 2026-04-14

### Fixed

- **Shipped-broken skill and agent frontmatter restored**: v3.3.0 shipped with 6 `SKILL.md` files (`hooks-daemon`, `release`, `acceptance-test`, `configure`, `mode`, `optimise`) and 6 `.claude/agents/*.md` files still damaged by the very bug v3.3.0 announced fixing. The v3.1.0 batch-format commit (`30db070`) had run the pre-fix `mdformat` over all project markdown, collapsing each file's YAML frontmatter into a `## name: ... description: ... argument-hint: ...` heading and dropping the closing `---` delimiter. The handler fix in v3.3.0 prevents *new* corruption but does not repair files already damaged on disk — and the damaged files were still checked into the release artefact, so every upgrader re-deployed broken skill/agent metadata. All 12 files have now been restored to their pre-corruption frontmatter from git history (`30db070^`), and a round-trip through the fixed `format-markdown` CLI confirms frontmatter is preserved byte-for-byte on subsequent edits. **This is exactly the scenario the v3.3.0 post-upgrade task `01-audit-markdown-frontmatter.md` documents for client projects.**

## [3.3.0] - 2026-04-14

### Added

- **`post-upgrade-tasks/` convention**: New generic mechanism for giving upgrading LLMs/humans formal post-upgrade instructions (audits of prior-version bugs, config migrations, workflow changes, notifications). Tasks are drafted in `CLAUDE/UPGRADES/UNRELEASED/post-upgrade-tasks/` during the release cycle, then moved into the versioned upgrade guide at release time. Each task is a self-contained markdown file with mandatory header (`Type`/`Severity`/`Applies to`/`Idempotent`) and sections `Why`/`How to detect`/`How to handle`/`How to confirm`/`Rollback`. Advisory only — nothing runs them automatically.
- **Release pipeline BLOCKING gate for UNRELEASED tasks (Step 6)**: `RELEASING.md` and the `/release` skill now require moving every `CLAUDE/UPGRADES/UNRELEASED/post-upgrade-tasks/NN-*.md` into the versioned upgrade guide before the Opus documentation review. Release ABORTS if any task file remains in `UNRELEASED/` after this step. The Opus review checklist verifies the versioned guide's task index is populated and that release notes reference post-upgrade tasks when any are `critical` or `recommended`.
- **Per-release task index README**: `CLAUDE/UPGRADES/upgrade-template/post-upgrade-tasks/README.md` template with the task-index table schema, populated per release with one row per moved task (ordered by filename).

### Fixed

- **`markdown_table_formatter` YAML frontmatter mangling**: The PostToolUse handler (`markdown_table_formatter`) and the `format-markdown` CLI subcommand previously passed entire markdown files to `mdformat`, which does not understand YAML frontmatter. Any `.md` file whose first line was `---` — notably Claude Code `SKILL.md` files, Jekyll/Hugo/MkDocs pages, and any frontmatter-using documentation — was silently rewritten so that the opening `---` became a 70-underscore thematic break, the YAML body was collapsed onto a single line prefixed with `##`, and the closing `---` was lost. Frontmatter is now stripped before formatting and re-attached byte-for-byte afterwards. **Files already damaged on disk before this release remain damaged** — see the post-upgrade task `01-audit-markdown-frontmatter.md` in the v3.2-to-v3.3 upgrade guide for detection and remediation guidance.

## [3.2.1] - 2026-04-10

### Changed

- **Markdown organization allowed paths**: Uncommented and activated the `allowed_markdown_paths` configuration in `hooks-daemon.yaml`, adding `.github/` as a new allowed path for markdown files. This enables markdown files in the `.github/` directory (e.g. issue templates, PR templates, workflows documentation) to pass the `markdown_organization` handler without being blocked.

## [3.2.0] - 2026-04-10

### Added

- **Universal continuation instruction for PreToolUse deny responses**: All PreToolUse blocking handlers now automatically append a "Do not stop working. Modify your approach" suffix to deny reasons, preventing agents from interpreting a blocked tool call as a signal to stop. This is a single-point-of-change in `HookResult` that covers all blocking handlers without requiring individual handler modifications.
- **CLAUDE.md hooksdaemon section continuation guidance**: The auto-generated `<hooksdaemon>` section in `CLAUDE.md` now includes a universal note instructing agents to read block reasons and continue working, reinforcing the continuation instruction from deny responses.

### Fixed

- **QA check count in documentation**: Updated CLAUDE.md and RELEASING.md to reference 10 QA checks (was incorrectly stating 8, missing Error Hiding, Skill References, and Smoke Test)

## [3.1.1] - 2026-04-10

### Fixed

- **Venv not recreated on idempotent upgrade path**: When upgrading between versions, the upgrade script now detects stale venvs via a `.daemon-version` stamp file and recreates the venv when the version changes, ensuring new dependencies (e.g. `mdformat`, `mdformat-gfm`) are correctly installed rather than silently missing.
- **Upgrade post-install verification fails fast on broken venv**: Post-install verification now detects broken venv states (missing packages, import errors) and fails immediately with a clear diagnostic instead of silently passing, preventing a broken install from appearing successful.
- **Venv version stamping**: The venv creation and upgrade scripts now write a `.daemon-version` file into the venv to track which daemon version the venv was built for, enabling reliable stale-venv detection on future upgrades.
- **Shellcheck issues in install/upgrade scripts**: All shellcheck warnings across install/upgrade scripts resolved (zero tolerance policy), including bash array handling for the Python interpreter flag in `venv.sh` (SC2086).

## [3.1.0] - 2026-04-10

### Added

- **`markdown_table_formatter` PostToolUse handler**: New handler (priority 26, non-terminal) that auto-formats markdown tables after every `Write` or `Edit` of a `.md` or `.markdown` file using `mdformat` + `mdformat-gfm`. Aligns table pipes vertically, widens delimiter rows to match cell widths, preserves thematic breaks, and escapes asterisks in table cells as required by GFM. Non-blocking — never denies, only reformats on disk.

- **`format-markdown` CLI subcommand**: New `$PYTHON -m claude_code_hooks_daemon.daemon.cli format-markdown <path>` command for ad-hoc markdown formatting. Supports single file, directory (recursive), and `--check` mode for CI validation without modifying files.

### Fixed

- **`.CLAUDE.md.pre-inject` gitignore safety**: The installer and `gitignore_safety_checker` SessionStart handler now ensure `.CLAUDE.md.pre-inject` is present in client project `.gitignore` entries, preventing the pre-inject backup file from being accidentally committed.

- **Integration test coverage for `markdown_table_formatter`**: Added missing integration test cases for the handler's response validation and FrontController dispatch path.

### Changed

- **257 project markdown files batch-formatted**: All existing `.md` files in the project were reformatted via `mdformat + mdformat-gfm` to align table pipes and normalise formatting, establishing a consistent baseline for the new auto-formatter.

- **Daemon-generated `CLAUDE.md` `<hooksdaemon>` section restored**: The auto-generated hooks daemon guidance section in `CLAUDE.md` was restored after batch markdown formatting altered its structure.

## [3.0.1] - 2026-04-07

### Fixed

- **ClaudeMdInjector content loss protection**: Added safety checks that detect and abort writes that would lose user content outside the `<hooksdaemon>` block, plus a `.CLAUDE.md.pre-inject` backup file is written before every modification.
- **Install/upgrade gitignore management**: The `.CLAUDE.md.pre-inject` backup file is now included in generated `.gitignore` entries so it is never accidentally committed.

## [3.0.0] - 2026-04-07

### Removed

- **BREAKING: `command_redirection` feature removed entirely.** The `command_redirection` option on `pipe_blocker`, `npm_command`, and `gh_issue_comments` handlers has been removed. The shared `core/command_redirection.py` module has been deleted along with all associated tests, config options, documentation, and QA exclusions. The feature stripped blocked command parts, executed the remainder, and saved output to files — but it caused unpredictable behaviour, could not handle output redirection, and added significant complexity for marginal benefit.

### Changed

- **BREAKING: Affected handlers now simply deny with educational guidance.** `pipe_blocker`, `npm_command`, and `gh_issue_comments` no longer attempt to execute a corrected version of the blocked command. They return a `deny` decision with a clear explanation, leaving Claude to construct the corrected command itself. This is the same behaviour these handlers had with `command_redirection: false` (the default since v2.31.0).

- **Daemon stale-file cleanup no longer cleans command redirection files.** The `cleanup_stale_command_redirection_files()` function has been removed from `daemon/paths.py`. Daemon startup cleanup now only removes stale daemon runtime files (sockets, PID files, logs).

## [2.32.0] - 2026-04-06

### Added

- **`hook_registration_checker` handler**: New SessionStart handler (priority 51) that validates hook registrations in Claude Code settings on session start, alerting when expected hooks are missing or misconfigured.

- **`/hooks-daemon report` subcommand**: New CLI subcommand for generating investigation reports, providing structured diagnostic output to assist in debugging daemon and handler issues.

- **Skill-reference QA checker**: New `skill_refs` QA check that enforces the pattern of using skill-based references (e.g. `/hooks-daemon`) rather than bare Python module invocations or slash syntax in agent-facing messages, ensuring consistent and user-friendly guidance across all handlers.

### Fixed

- **`enforce_llm_qa` false positive on run_all.sh mentions**: The handler previously blocked git add/commit operations when the commit message contained the string `run_all.sh`, incorrectly treating it as a direct QA invocation. Fixed to correctly distinguish between mentioning `run_all.sh` in a commit message and actually running it.

- **Daemon error messages use skill-based wording**: All agent-facing error and guidance messages in the daemon core now direct agents to use `/hooks-daemon` skill syntax instead of bare Python module invocations (`python -m ...`) or raw slash syntax, ensuring consistent skill-first messaging.

- **Ruff warnings resolved across codebase**: Resolved all pre-existing ruff linting warnings in both source files and test files, achieving zero lint violations across the entire codebase.

- **`hook_registration_checker` included in default config**: Added `hook_registration_checker` to `init_config.py` default configuration so new installations automatically include the handler without requiring manual config edits.

- **LLM-INSTALL.md restructured to prevent install/update confusion**: The install guide front-loaded "already installed?" messaging so heavily that LLM agents would conclude they should update instead of install. Restructured to lead with prerequisites and install steps. The "already installed?" check is now a brief Step 0 guard that correctly distinguishes fresh clones (config files exist but daemon repo is gitignored) from actual existing installations.

## [2.31.1] - 2026-04-03

### Fixed

- **`auto_continue_stop` Branch 3 stale reader race condition**: The confirmation-question auto-continue branch (Branch 3) never fired because it used the original transcript reader captured at `handle()` entry, which could be stale after Branch 2's retry loop had reloaded the transcript. Branch 2 did not propagate the refreshed reader back, so Branch 3 always evaluated stale data. Fixed by reloading the transcript reader immediately before the Branch 3 check.

- **`auto_continue_stop` question evaluation guidance**: Added `get_claude_md()` guidance teaching Claude to distinguish tautological confirmation questions (rhetorical — just proceed) from genuine choice questions (require user input — use `STOPPING BECAUSE: need user input`). Prevents unnecessary stops on questions that don't need human decision-making.

## [2.31.0] - 2026-04-03

### Added

- **Handler ABC version registry accuracy**: Updated `_ABSTRACT_METHOD_VERSIONS` registry in `project_loader.py` to ensure the `get_claude_md()` method version entry is accurate, preventing false positive version mismatch errors when validating project handlers.

- **Release process checklist for Handler ABC methods**: Added a detection step to the release process for new `@abstractmethod` entries on the `Handler` base class — ensuring upgrade guides document the method name, version added, and the required stub for project handlers.

- **Upgrade guide v2.29 to v2.30**: Created comprehensive upgrade guide in `CLAUDE/UPGRADES/v2/v2.29-to-v2.30/` documenting the `get_claude_md()` breaking change introduced in v2.30.0, including before/after config examples and migration steps.

### Fixed

- **`validate-project-handlers` now returns exit 1 on load failures**: Previously, the CLI command reported handler load failures but exited with code 0, making it usable in CI scripts without detecting problems. Now correctly exits with code 1 when any project handler fails to load.

- **Quote-aware pipe splitting in pipe blocker handler**: The pipe blocker previously split commands on `|` characters inside quoted strings, causing false positives on legitimate commands that contained quoted pipe characters. Now correctly ignores `|` inside single and double quotes.

- **Project handler load failures no longer crash the daemon**: A single malformed or incompatible project handler previously caused the entire daemon startup to fail. Now failed project handlers are skipped with an error log entry, allowing the daemon to start with the remaining valid handlers.

- **Command redirection output to `/tmp/` instead of daemon dir**: The async command redirection feature (pipe blocker, gh issue comments, npm command) previously wrote output files into the daemon's runtime directory. Changed to write to `/tmp/hooks-daemon-cmd/` for consistency and to avoid cluttering the daemon directory.

- **Fresh clone install experience**: Hook scripts on freshly cloned projects now direct the LLM to use `/hooks-daemon install` instead of referencing the non-existent `CLAUDE/LLM-INSTALL.md` file. New install skill and shell script added to the deployed skills package.

- **Placeholder URLs replaced**: Fixed `your-org/hooks-daemon` references across skill files to use the correct `Edmonds-Commerce-Limited/claude-code-hooks-daemon` GitHub URL. Also fixed `curl | bash` patterns to use the safer download-then-inspect approach.

- **Command redirection disabled by default**: All three handlers with command redirection (`pipe_blocker`, `gh_issue_comments`, `npm_command`) now default to `command_redirection: false` to avoid CLAUDE.md cascade reads when output files were in the daemon directory.

- **`gh_issue_comments` publishes guidance via `get_claude_md()`**: Returns a guidance block explaining why `--comments` is required and how to use `--json` with the `comments` field as an alternative.

- **`npm_command` publishes guidance via `get_claude_md()`**: Returns a guidance block explaining the `llm:` prefix convention for npm commands and the difference between advisory and enforcement modes.

### Changed

- **RELEASING.md condensed from 1,178 to 210 lines**: Refactored the release documentation to be significantly more concise while preserving all essential steps, making it faster to read and easier to follow during releases.

## [2.30.0] - 2026-04-02

### Added

- **`get_claude_md()` abstract method on `Handler` base class**: Every handler must now explicitly implement `get_claude_md()`, returning either `None` or a guidance string describing its behaviour. This makes handler self-documentation mandatory and opt-out rather than opt-in, preventing silent omissions. All 77+ existing handlers have been updated with explicit `return None` stubs or real guidance strings.

- **`ClaudeMdInjector`**: New core component (`src/claude_code_hooks_daemon/core/claude_md_injector.py`) that collects `get_claude_md()` output from all active handlers on daemon restart and writes a `<hooksdaemon>...</hooksdaemon>` section into the project `CLAUDE.md`. The section is auto-replaced on each restart and never duplicates. Invoked from `DaemonController.initialise()` after all handlers are loaded. Includes 13 unit tests.

- **`pipe_blocker` publishes guidance via `get_claude_md()`**: Returns a guidance block explaining what commands are blocked and showing the correct redirect-to-temp-file pattern as an alternative.

- **`auto_continue_stop` publishes guidance via `get_claude_md()`**: Returns a guidance block explaining the `STOPPING BECAUSE:` prefix requirement so agents know how to signal intentional stops without triggering retry loops.

- **Step 7.6 CLAUDE.md guidance audit added to release process**: The release documentation now includes a mandatory sub-agent analysis step that verifies all impactful handlers have accurate `get_claude_md()` content before each release.

### Fixed

- **Stale transcript race condition in `_has_stop_explanation`**: A second Stop event could fire before the new assistant turn was written to the transcript. `get_last_assistant_message()` then returned the previous turn's message (which contained `STOPPING BECAUSE:`), incorrectly allowing the new stop without a fresh explanation. Fixed by also retrying when the last message in the transcript is not from the assistant, only accepting an explanation when the last message is confirmed to be an assistant message with text blocks belonging to the current turn. If retries are exhausted without a fresh message, the method returns `False`.

## [2.29.2] - 2026-04-01

### Fixed

- **`auto_continue_stop` stop explanation missed in multi-block assistant messages**: `_has_stop_explanation()` was reading the first content block only; when the assistant produced multiple text blocks (e.g. a thinking block followed by the response), the `STOPPING BECAUSE:` prefix in a later block was silently ignored, causing valid stops to be denied and triggering unnecessary retry loops. Fixed by scanning all content blocks, not just the first.

- **Race condition in `_has_stop_explanation` — retry when text not yet flushed**: Under load, the stop event sometimes arrives before the assistant's final message has been fully written to the transcript. Added a short retry loop with backoff so the handler waits for the text to appear rather than immediately treating an empty or missing message as a missing stop explanation.

### Changed

- **Error-hiding exclusion list uses function names instead of line numbers (drift-proof)**: The `error_hiding_blocker` handler's QA audit exclusion list (`error_hiding_exclusions.json`) previously matched by line number, which silently drifted out of sync whenever code was added or removed above an exclusion site. Refactored to match by enclosing function name instead, so exclusions are immune to line shifts and fail loudly if a function is renamed rather than silently matching the wrong code.

## [2.29.1] - 2026-03-31

### Fixed

- **`auto_continue_stop` stop explanation recognised on any line**: `_has_stop_explanation()` previously used `startswith()` on the entire assistant message, so `STOPPING BECAUSE:` was only recognised when it appeared at the very first character. Assistants naturally summarise completed work before stating the stop reason, placing the prefix on a later line — causing the handler to deny valid stops and force unnecessary retry loops. Fixed by scanning each line individually so the prefix is recognised wherever it appears in the message.

## [2.29.0] - 2026-03-30

### Added

- **Live daemon smoke test as QA check 9 (`run_smoke_test.sh` + `llm_qa.py` integration)**: New QA check that probes the running daemon via 3 live hook script calls — Stop without explanation (must block), Stop with `stop_hook_active=true` (must allow, loop-guard check), and PreToolUse with a destructive git command (must deny). Catches the "#1 dogfooding failure mode": daemon running stale code. Results written to `untracked/qa/smoke_test.json`. Integrated as check 9 in `llm_qa.py` alongside the existing 8 automated checks. Includes 14 unit tests in `tests/unit/qa/test_smoke_test.py`.

- **`auto_continue_stop` redesign: 4-branch routing + JSONL stop-event logger**: The `AutoContinueStopHandler` was redesigned with a clean 4-branch routing model in `handle()`: (1) QA failure — last Bash was a QA tool and output indicates failure, respond with fix-and-continue message; (2) Explicit stop — last assistant message starts with `STOPPING BECAUSE:`, allow the stop; (3) Confirmation question (backwards compat) — text contains a continuation question, deny with auto-continue instruction; (4) Default — require `STOPPING BECAUSE:` prefix or continue, deny with explanation prompt. All stop decisions are now logged to `untracked/stop-events.jsonl` via `_log_stop_event()` for post-session debugging.

- **`/optimise` skill**: New Claude Code skill at `.claude/skills/optimise/` that analyses the hooks daemon configuration and produces a scored report across five areas: Safety, Stop Quality, Plan Workflow, Code Quality, and Daemon Settings. Each area is scored PASS / WARN / FAIL. Recommends specific handler changes and can apply them automatically (`apply all`, `apply 2,3`, or `skip`).

- **`GitignoreSafetyCheckerHandler` (SessionStart, priority 54, advisory, 39 tests)**: New SessionStart handler that warns when required `.claude/` paths are absent from `.gitignore`. Currently checks that `.claude/worktrees/` is gitignored (Claude Code managed worktrees — path is not configurable). Uses content-hash caching (MD5 of `.gitignore` + `.claude/.gitignore`) to avoid redundant filesystem reads on every session start. Only fires on new sessions (not resume). Non-blocking advisory — injects a warning context block listing missing entries with fix instructions.

- **Transcript-inspector sub-agent** (`.claude/agents/transcript-inspector.md`): New sub-agent that reads and analyses the current session transcript using `TranscriptReader` helpers. Useful for debugging stop hook behaviour, understanding conversation flow, and inspecting tool call history.

- **Stop hook debugging guide** (`CLAUDE/DEBUGGING_STOP_HOOK.md`): New documentation covering how to debug the `auto_continue_stop` handler — how to read `untracked/stop-events.jsonl`, how to probe the stop hook directly via `nc`, how to interpret the 4-branch routing decisions, and common failure patterns.

- **Daemon restart dogfooding rule added to `CLAUDE.md`**: Non-negotiable rule added to project instructions mandating daemon restart after every handler code change, with explicit commands and a description of the "daemon running stale code" failure mode as the #1 dogfooding pitfall.

### Fixed

- **Fresh-clone install guidance instead of restart advice**: When running from a fresh clone without an existing daemon socket, the hook init script now shows install guidance (directing the user to `CLAUDE/LLM-INSTALL.md`) rather than misleadingly instructing them to restart the daemon.

- **Worktree handler path fix for `.claude/worktrees/`**: The `worktree_file_copy` handler was missing `.claude/worktrees/` as a recognised worktree path. Claude Code stores managed worktrees at this path by default but the handler only matched user-configured paths, causing it to miss the most common worktree location. Fixed by adding `.claude/worktrees/` to the set of recognised worktree root patterns.

## [2.28.0] - 2026-03-25

### Added

- **`daemon_docs_guard` handler (PreToolUse, priority 57, advisory, 22 tests)**: New handler that detects when Claude Code reads from the hooks-daemon's internal `CLAUDE/` docs directory instead of the project's own authoritative `CLAUDE/` directory. When the daemon is installed at `.claude/hooks-daemon/`, it brings its own `CLAUDE/` subdirectory which can collide with the project's `CLAUDE/` naming convention. The handler injects a corrective advisory message when a Read, Write, or Edit tool targets a path containing `hooks-daemon/CLAUDE/`, explaining which file was accessed and providing the correct project-level path. The operation is always allowed (non-blocking, advisory only).

- **Stale daemon file cleanup with `startup_cleanup` statusline indicator**: Age-based cleanup on daemon startup removes runtime files (`daemon-*.*`) and `command-redirection/` output files older than a configurable threshold (default 7 days). Active daemons touch their runtime files hourly so only files from dead containers age past the cutoff — enabling safe multi-container setups where multiple containers share one codebase. New `stale_file_days` config item added to `DaemonConfig` (range 1–365, default 7). New `startup_cleanup` Status handler (priority 28) shows a cleanup icon briefly after startup and displays "N stale" count for 30 seconds when files were removed.

### Fixed

- **CI passthrough activating in non-CI environments (safety-critical)**: Passthrough mode was incorrectly triggering in non-CI developer environments (containers, local machines) whenever the daemon had a transient failure, causing all safety handlers to go permanently inactive. Fixed by restricting passthrough activation to environments where a CI environment variable is detected (`CI`, `GITHUB_ACTIONS`, `GITLAB_CI`, `JENKINS_URL`, `TF_BUILD`). Non-CI environments now receive a noisy `emit_hook_error` with restart instructions instead of silent passthrough. Also fixed a permanent passthrough lock bug: the cleanup `rm -f` after `start_daemon()` success was unreachable because the passthrough check returned early before `start_daemon()` was called; fixed by cleaning the flag in the `is_daemon_running()` branch so recovery after manual restart works. Also resolves SC2155 and SC1091 shellcheck violations in `init.sh`.

- **Upgrade script version prefix normalisation**: `scripts/upgrade.sh` documented both `2.14.0` and `v2.14.0` as valid inputs but the internal `git rev-parse` validation only worked with the `v` prefix (matching how tags are stored). Fixed by normalising `TARGET_VERSION` to prepend `v` if missing before the validation step.

- **ShellCheck SC1091 source directive violations in `install_version.sh` and Option A installer rename reverted**: Added proper `shellcheck source=` directives for all sourced modules in the install script, resolving pre-existing SC1091 violations. Also reverted an incorrect Option A approach (renaming `CLAUDE/` to `daemon-docs/` at install time via `mv`) that made the cloned repository dirty; the handler-based Option B (`daemon_docs_guard`) is the correct solution. Constants and upgrade compatibility code introduced for the aborted Option A were also removed.

## [2.27.0] - 2026-03-23

### Added

- **CI environment graceful degradation for hooks daemon**: Added config-based behaviour when the hooks daemon is unavailable (e.g. GitHub Actions, other CI environments). Implemented entirely in `init.sh`, the bash hook entry point layer, with zero impact on normal daemon operation.
  - **Default (fail open)**: When the daemon cannot be reached, the hook script emits a one-time warning to stderr and writes a `.hooks-passthrough` state file alongside the socket. All subsequent calls silently pass through without re-emitting the warning. This keeps CI pipelines operational without noise.
  - **`ci_enabled: true` (fail closed)**: When this option is set under `daemon:` in `hooks-daemon.yaml`, the hook script returns a hard deny with a STOP message instructing the agent that the hooks daemon must be installed before continuing. Provides strict enforcement for projects that require the daemon to be present.
  - 12 new end-to-end bash tests covering both modes in `tests/unit/test_ci_passthrough.py`.
  - Example config updated with inline documentation for the new `ci_enabled` option.

### Fixed

- **`plan_number_helper` false positive on multi-command pipelines**: The glob expansion regex used `.*` between `echo\s+` and the plan directory path, allowing it to match greedily across command separators (`&&`, `||`, `;`, `|`). This caused false positives when an unrelated `echo` (e.g. parsing `DATABASE_URL`) appeared earlier in the same pipeline as a `cat` command referencing a file stored in the plan folder. Fixed by replacing `.*` with `[^;&|]*` to prevent matching across command separator boundaries. Regression test added.

## [2.26.0] - 2026-03-23

### Added

- **Async command redirection (`launch_and_save`) for `pipe_blocker` handler**: The pipe blocker's command redirection now uses a new non-blocking `launch_and_save()` function instead of the synchronous `execute_and_save()`. When blocking a command piped to `tail`/`head`, the handler immediately spawns the base command as a detached background process and returns the deny message without waiting for it to complete. This prevents hook timeouts when the redirected command is slow (e.g. `pytest`, `npm test`). A daemon reaper thread prevents zombie process accumulation. The async wrapper script passes command arguments positionally via `$@` — no shell interpolation of user-supplied values.

### Fixed

- **Plan numbering regex matches date directories, inflating counter**: The regex `^(\d+)-` in `plan_numbering.py` and `validate_plan_number.py` matched date-formatted directories such as `2026-01-12` in legacy archives, extracting `2026` as a plan number and causing the sequential counter to jump from ~32 to ~2027. Fixed by tightening the regex to `^(\d{1,5})-[a-zA-Z]`, which requires a letter immediately after the hyphen — excluding date patterns (digit after hyphen) while correctly matching valid plan directories like `00032-svc-feature`. Regression tests added for both `plan_numbering` utility and `validate_plan_number` handler.

- **Install and upgrade docs now strongly emphasise handler enablement**: `CLAUDE/LLM-INSTALL.md` and `CLAUDE/LLM-UPDATE.md` previously treated handler configuration as optional, causing agents to leave most handlers disabled after install. Renamed "Configure Handlers (Optional)" to "Enable and Configure Handlers (CRITICAL)", added a full handler category table with enablement recommendations, added a comprehensive example config enabling 20+ handlers, and made the Handler Status Report section mandatory with a 30+ enabled handler target. Applied equivalent changes to the update guide.

- **QA violations in async command redirection and stale exclusion lines**: Resolved Ruff and MyPy violations introduced by the `launch_and_save` implementation and updated stale line-number references in `error_hiding_exclusions.json` that shifted after adding the new async function to `command_redirection.py`.

## [2.25.0] - 2026-03-19

### Added

- **Context-window-size-based threshold tiers for `model_context` status handler**: The status line context percentage indicator now uses tiers keyed by context window size rather than model name. Models with a 200k context window use standard thresholds (orange at 51%, red at 76%); models with a 1M context window use tighter thresholds (orange at 30%, red at 40%) because at those sizes even moderate percentages represent enormous token payloads. All thresholds are fully configurable via handler options in `.claude/hooks-daemon.yaml`. Unknown context window sizes fall back to the 200k tier. Adding a new tier (e.g. 2000k) requires only two new config options.

### Changed

- **Context thresholds keyed by window size, not model name**: Replaces the previous Opus-specific threshold implementation with a model-agnostic window-size approach. Any model (current or future) with a 1M context window automatically receives tighter thresholds; any model at 200k uses standard thresholds. This makes the feature robust to new model releases without code changes.

### Fixed

- **Error hiding exclusion line number updated for `model_context.py`**: The `try/except` block in `_read_effort_level` shifted from line 165 to line 215 after adding context-window-size tier constants and configurable threshold fields. The error-hiding exclusion comment was updated to match the current line number, keeping the security scan clean.

## [2.24.0] - 2026-03-18

### Added

- **README stats check in Opus review gate**: The Opus documentation review step now explicitly validates that README.md stats are up to date — including the test count badge, test count in body text, handler count, and event type count. Prevents stale stats from shipping in releases.

- **README stat updates in release process**: The release agent checklist and RELEASING.md documentation now include an explicit step to update README.md stats (test count badge, body test count, handler count, event type count) as part of version updates. Previously these went stale between releases.

- **Dogfooding bug fix mandate**: Added non-negotiable dogfooding rule to project CLAUDE.md — any bugs found while using the daemon's own handlers during development must be fixed immediately, not deferred.

### Fixed

- **Command redirection runs in project root**: `execute_and_save()` now accepts a `cwd` parameter, and all three callers (`gh_issue_comments`, `npm_command`, `pipe_blocker`) pass `ProjectContext.project_root()`. Previously, redirected commands ran from `/` (the daemon's cwd after daemonization) causing them to fail. Discovered via dogfooding when the pipe_blocker redirected a pytest command to a file but ran it from the wrong directory.

- **Daemon start hangs callers using `$()` command substitution**: The double-fork daemonization in `cli.py cmd_start()` redirected stdout to `/dev/null` but intentionally kept stderr open for error output. When callers like `daemon_control.sh` captured output with `$("$python" ... start 2>&1)`, the grandchild daemon process held the pipe's write-end open via inherited stderr, causing the `$()` substitution to block forever. Fixed by redirecting both stdout and stderr to `/dev/null` in the grandchild — the in-memory log system already captures all errors, so stderr is not needed for a properly daemonized process.

- **README stats corrected**: Updated README.md with accurate stats — handler count 48→68, event types 10→13, test count 6,255→7,344+. Clarified LLM-targeted sections (raw URLs at top) with collapsible `<details>` blocks labelled "LLM Quick Reference" to reduce confusion for human readers.

- **Upgrade script hangs in non-interactive mode**: `scripts/upgrade_version.sh` used `read -r -p` for an upgrade guide confirmation prompt without checking whether stdin is a terminal. In non-interactive environments (Claude Code agents, CI pipelines), `read` blocks forever waiting for input that never arrives. Fixed by adding `[ ! -t 0 ]` detection to auto-skip the interactive prompt, with an informational message directing users to review upgrade guides after the upgrade completes.

## [2.23.3] - 2026-03-16

### Fixed

- **Health check self-install false positive**: `scripts/health_check.sh` previously used the presence of a `.env` file as a proxy for self-install mode detection. This was incorrect — normal installations can also have a `hooks-daemon.env` file, causing false-positive failures. The script now reads `self_install_mode` directly from the YAML config, matching the logic already used in `upgrade.sh`.

- **Daemon start progress output**: `scripts/install/daemon_control.sh` now emits a progress message before the blocking daemon start call. Previously, callers (such as the upgrade script) would see no output during handler loading, making the script appear to hang. The new message makes it clear the daemon is starting and may take a moment.

## [2.23.2] - 2026-03-16

### Fixed

- **Git handlers use `ProjectContext.project_root()` as cwd**: `GitFilemodeCheckerHandler` and `GitContextInjectorHandler` previously ran git subprocess calls without specifying a working directory. Because the daemon process runs from `/`, all git commands failed with "not a git repository" errors. Both handlers now use `ProjectContext.project_root()` as `cwd`, with fallback to the process working directory when `ProjectContext` is not yet initialised. Tests updated to mock `ProjectContext.project_root()` alongside `subprocess.run`.

- **Shell script executable permissions**: Fixed missing executable bit on 7 shell scripts (`install/mode_guard.sh`, `install/test_helpers.sh`, `.claude/skills/mode/invoke.sh`, and four `skills/hooks-daemon/scripts/` scripts). Permissions updated in the git index via `git update-index --chmod=+x`.

## [2.23.1] - 2026-03-16

### Added

- **`GitFilemodeCheckerHandler`**: New SessionStart handler (priority 53, advisory) that warns loudly when `git config core.fileMode=false` is detected. Losing executable permissions on hook scripts after git operations (checkout, merge, rebase) is a common and silent failure mode — this handler surfaces the problem on session start for new sessions only (not resumes). 21 unit tests with full coverage.

- **`git_force_executable` install step**: New step in `scripts/install/hooks_deploy.sh` that runs `git update-index --chmod=+x` on all tracked hook scripts during install and upgrade, ensuring hooks are committed as `100755` regardless of `core.fileMode` setting. Prevents the root cause of silent permission loss.

- **`continue_on_errors` option for `auto_continue_stop` handler**: New boolean option (default: `true`) that controls whether the handler auto-continues even when Claude's stop message contains error patterns like `"error:"` or `"failed:"`. When enabled (default), sessions no longer block waiting for user intervention after a Bash command failure — the daemon auto-continues so Claude can attempt recovery. Configurable via `.claude/hooks-daemon.yaml` under `auto_continue_stop.options.continue_on_errors`.

### Changed

- **`auto_continue_stop` advisory reason improved**: The reason message now explicitly guides Claude toward truly stuck scenarios (blocked on user input, ambiguous requirements, missing credentials) rather than vague continuation prompts. Reduces unnecessary interruptions.

- **Handler reference documentation**: `docs/guides/HANDLER_REFERENCE.md` updated with `continue_on_errors` option entry for `auto_continue_stop`.

## [2.23.0] - 2026-03-15

### Added

- **Command Redirection Core Utility**: New `utils.command_redirection` module providing a reusable mechanism for blocking handlers to automatically execute corrected commands and save output to files. Eliminates wasted turns when a handler blocks a command and suggests a corrected version — Claude receives the educational deny message and the command result in a single turn. Includes `CommandRedirectionResult` dataclass, `execute_and_save()`, `format_redirection_context()`, and `cleanup_old_files()`. 24 unit tests.

- **Command Redirection for `gh_issue_comments` Handler**: When blocking a `gh issue view` command that lacks `--comments`, the handler now automatically executes the corrected command (with `--comments`) and saves the output to a file. Configurable via `command_redirection: true/false` option (default: enabled). Graceful fallback to block-only if execution fails.

- **Command Redirection for `npm_command` Handler**: When blocking raw `npm`/`npx` commands, the handler now automatically executes the corrected `llm:`-prefixed command and saves the output. Configurable via `command_redirection` option (default: enabled). Graceful fallback to block-only if execution fails.

- **Command Redirection for `pipe_blocker` Handler**: When blocking commands piped to `tail`/`head`, the handler now automatically executes the base command (without the pipe) and saves the output to a file. Configurable via `command_redirection` option (default: enabled). Graceful fallback to block-only if execution fails.

- **`ask_user_question_blocker` Handler**: New PreToolUse handler (disabled by default) that blocks `AskUserQuestion` tool calls for fully unattended autonomous workflows. Useful in CI or scheduled agent runs where interactive prompts are not acceptable.

- **Transcript-Based Debugging Guide**: Added `CLAUDE/DEBUGGING_TRANSCRIPTS.md` documenting the technique of using conversation transcripts for post-mortem debugging of hook event issues — analysing actual event payloads from real sessions to investigate handler failures.

### Fixed

- **`auto_approve_reads` Handler Dead Code Bug**: Handler was matching on `permission_type` field which does not exist in real `PermissionRequest` events, making it entirely non-functional. Rewrote to match on `tool_name` (`Read`, `Glob`, `Grep`) which is the actual field present in real events. Handler is now functional.

- **`markdown_organization` Plan Folder Write Returns DENY**: `_handle_plan_write()` previously returned `Decision.ALLOW` after creating the numbered plan folder, causing both a flat file and a folder to exist simultaneously. Now returns `Decision.DENY` with a descriptive reason explaining the redirect path and instructing the agent to rename the folder to something semantic.

## [2.22.0] - 2026-03-13

### Added

- **Plan Workflow Bootstrap**: New installer module (`install.plan_workflow`) that creates a complete `CLAUDE/Plan/` directory structure with README.md template (plan index), CLAUDE.md (lifecycle instructions), and Completed/ subdirectory. Idempotent — never overwrites existing files. Activated via `PLAN_WORKFLOW=yes` environment variable during installation (Step 14).

- **Handler Profiles**: New installer module (`install.handler_profiles`) with three configuration tiers — `minimal` (default, no extra handlers), `recommended` (16 quality/safety handlers including qa_suppression, tdd_enforcement, plan handlers, lint_on_edit), and `strict` (recommended + 8 additional handlers). Applied via `HANDLER_PROFILE=recommended|strict` environment variable during installation (Step 15). Uses text-based YAML modification to preserve comments.

- **Installer Prerequisite Checks**: `check_python_importable` validation in `scripts/install/prerequisites.sh` verifies Python can actually import the daemon package after venv creation, catching broken installs early. Also checks for `uv` availability with automatic fallback to `pip`.

- **Daemon Error Surfacing**: `restart_daemon_verified` in `scripts/install/daemon_control.sh` now captures and displays stderr from failed daemon restarts, showing the actual Python traceback instead of a generic "failed to start" message.

### Fixed

- **Version Module Mismatch**: `__init__.py` was defining `__version__` independently instead of importing from `version.py`, causing potential version drift. Now imports directly: `from claude_code_hooks_daemon.version import __version__`.

- **ModelContext Effort Error Handling**: `_read_effort_level()` in `ModelContextHandler` now uses structured try/except with logging instead of bare exception suppression. OSError and JSON decode errors are caught specifically and logged at warning level, returning `None` to fall through to daemon defaults. Updated QA exclusion to match new line numbers and rule name (`log-and-continue`).

- **Status Line Effort Default**: Corrected `_EFFORT_DEFAULT` from `"high"` to `"medium"` in an earlier release (v2.21.1), but the error handling around reading the effort level was still using bare try/except which violated security standards. Now properly structured.

### Changed

- **Installer Steps 14-15**: `install_version.sh` now includes two new optional steps: Step 14 (plan workflow bootstrap) and Step 15 (handler profile application). Both are opt-in via environment variables and use proper `if/then/else` blocks (SC2015 compliant).

- **Installer Completion Output**: Enhanced post-install summary showing active profile and plan workflow status, plus customisation instructions for re-running with different profiles.

## [2.21.1] - 2026-03-12

### Fixed

- **Statusline Effort Default Corrected**: `ModelContextHandler` was defaulting to `"high"` effort bars when `effortLevel` was absent from `~/.claude/settings.json`, disagreeing with Claude Code's actual default of `"medium"`. The constant `_EFFORT_DEFAULT` is now `"medium"`, so the status line correctly reflects what Claude Code uses when no explicit effort level is configured.

- **Auto-Set Effort Config on SessionStart**: `OptimalConfigCheckerHandler` now writes `effortLevel=high` and `alwaysThinkingEnabled=true` to `~/.claude/settings.json` at the start of each new session when those keys are absent. This keeps the status line in sync with the desired optimal configuration without requiring manual setup. The write is safe: the handler reads the file first and aborts if the read fails, preventing any risk of clobbering existing settings.

### Changed

- **Release Documentation**: Added exact `gh release view` JSON query command to the post-release verification step (Step 11) in `CLAUDE/development/RELEASING.md` for precise release status confirmation.

## [2.21.0] - 2026-03-11

### Added

- **DismissiveLanguageDetectorHandler**: New Stop event advisory handler that scans the last assistant message in the conversation transcript for dismissive language patterns — "not our problem" deflection, "out of scope" avoidance, "someone else's job" pushing, and defer/ignore phrases. When detected, injects a warning instructing the agent to acknowledge the problem and offer to fix it rather than explaining it away. Four pattern categories with 30+ compiled regexes.

- **PseudoEventDispatcher**: New core infrastructure for synthetic daemon-generated events. A pseudo-event hooks into real events via frequency-control notation (`event_type:N/D` — fire N times every D occurrences). The dispatcher maintains per-session counters, runs a shared setup function once per fire (for expensive operations like transcript reading), then dispatches through a dedicated handler chain. Results are merged back into the real event result (DENY wins, context accumulates).

- **Nitpick Pseudo-Event**: First concrete pseudo-event, triggered every 5 PreToolUse events by default. Reads conversation transcript incrementally using byte-offset tracking, extracts new assistant messages, and dispatches through nitpick handler chains. Handlers receive pre-extracted messages — no redundant transcript reads per handler.

- **NitpickDismissiveLanguageHandler**: Nitpick pseudo-event handler that audits assistant messages for dismissive language. Reuses pattern lists from `DismissiveLanguageDetectorHandler` as single source of truth. Runs periodically during sessions rather than only at Stop events.

- **NitpickHedgingLanguageHandler**: Nitpick pseudo-event handler that audits assistant messages for hedging language (guessing instead of researching). Reuses pattern lists from `HedgingLanguageDetectorHandler` as single source of truth.

- **DocsGenerator and generate-docs CLI command**: New `DocsGenerator` class and `generate-docs` CLI command that generates `.claude/HOOKS-DAEMON.md` from live config and handler metadata. Produces an accurate, auto-generated summary of active handlers (including project handlers and plugins), plan mode settings, and config reference. Integrated into the installer so new installations get an up-to-date HOOKS-DAEMON.md automatically.

- **TranscriptReader Incremental Reading**: `TranscriptReader` now supports incremental JSONL reading via `read_incremental(path, byte_offset)`, returning only messages added since the last read position. Also adds `UUID` field to parsed messages and `filter_assistant_messages()` static method. Enables efficient periodic transcript auditing without re-reading the entire file.

- **PlanWorkflowConfig Top-Level Config**: New `plan_workflow` top-level configuration block that centralises plan-related settings previously scattered across handler options. Fields: `enabled`, `directory` (default `CLAUDE/Plan`), `workflow_docs` (default `CLAUDE/PlanWorkflow.md`), `enforce_claude_code_sync`. Automatic migration reads `track_plans_in_project` from `markdown_organization` handler options and populates `plan_workflow` for backwards compatibility.

- **Plan Redirect ALLOW Flow and Numbered Folder Support**: Plan redirect handler now supports an ALLOW flow that correctly accepts writes targeting the project plan directory. Also recognises 5-digit plan folder numbers (e.g. `00085`, `00086`) alongside the existing 3-digit format.

- **plansDirectory Sync Enforcement**: When `plan_workflow.enforce_claude_code_sync` is `true`, the daemon validates that `.claude/settings.json` `plansDirectory` field matches the configured plan directory and injects a correction advisory if they diverge.

- **PostClearAutoExecuteHandler** (prototype, disabled by default): UserPromptSubmit advisory handler that detects the first prompt of a new session and injects guidance for the agent to execute the instruction immediately. Intended to address the `/clear <instruction>` idle agent pattern. Marked as prototype; behaviour may change in future releases.

- **DestructiveGitHandler: Block commit rewriting via amend flag**: Added pattern 9 to the destructive git handler, blocking all `git commit` with the `--amend` flag. Amending rewrites the previous commit and creates messy history — new commits are always preferred.

### Changed

- **DaemonController Pseudo-Event Integration**: `DaemonController.initialise()` now accepts `pseudo_events_config` and `plan_workflow` parameters. After handler registration, pseudo-events are parsed from YAML config, nitpick handlers are registered, and the `PseudoEventDispatcher` is wired into the event dispatch loop. Real event results are merged with pseudo-event results before returning.

- **PlanWorkflowConfig Migration**: `Config` model validator automatically migrates `track_plans_in_project` and `plan_workflow_docs` from `markdown_organization.options` to the new top-level `plan_workflow` block. Existing configs continue to work without changes.

- **HandlerRegistry receives plan_workflow**: Handler registration now passes the `PlanWorkflowConfig` object to the registry, allowing plan-related handlers to read their configuration from the centralised config rather than per-handler options.

### Fixed

- **Block xargs Bypass of Inplace-Edit Blocker**: The sed/inplace-edit blocker now also matches `xargs sed`, `xargs perl -pi`, and `xargs awk -i` patterns, closing a bypass where agents used `find ... | xargs sed -i` to perform in-place file edits.

- **validate_plan_number Uses Hardcoded Plan Directory**: Fixed `validate_plan_number` handler using a hardcoded `CLAUDE/Plan` path instead of reading the configured plan directory from `plan_workflow.directory`. The handler now reads the correct path from config.

- **TranscriptReader Crash on Real Transcripts**: Fixed a crash when parsing JSONL transcript files with unexpected message structures. Parser is now more defensive against missing or malformed content blocks.

- **Dismissive Language Pattern Gaps**: Extended dismissive language pattern set to cover additional deflection phrases missed in initial implementation.

- **Version Cache Flush After Upgrade**: Fixed stale version cache after daemon upgrade. The version cache is now flushed when a new version is detected, ensuring the status line shows the correct version immediately after upgrading.

- **Error Hiding Exclusions for Drifted Lines**: Updated `error_hiding_blocker` handler exclusion line numbers to match current source after upstream code changes caused the exclusions to drift out of alignment.

- **QA Violations in DocsGenerator and CLI**: Fixed ruff lint and mypy type errors introduced during initial DocsGenerator implementation.

## [2.20.0] - 2026-03-09

### Added

- **SecurityAntipatternHandler**: New PreToolUse handler that blocks hardcoded secrets (OWASP A02) and code injection patterns (OWASP A03) using the Strategy Pattern. Supports 12 language strategies via `SecurityStrategy` Protocol and `SecurityStrategyRegistry`:

  - **Secrets** (universal): API keys, tokens, passwords, private keys, connection strings
  - **Python**: `eval()`, `exec()`, `os.system()`, `subprocess` with `shell=True`, `pickle.load()`, unsafe `yaml.load()`, `__import__()`
  - **JavaScript/TypeScript**: `eval()`, `innerHTML`, `document.write()`, `Function()` constructor, `child_process.exec()`
  - **PHP**: `eval()`, `exec()`, `system()`, `shell_exec()`, `passthru()`, `include/require` with variables, `unserialize()`
  - **Go**: `template.HTML()`, `template.JS()`, `template.URL()`
  - **Ruby**: `eval()`, `system()`, `exec()`, `instance_eval()`, `class_eval()`, `Marshal.load()`, `IO.popen()`
  - **Java**: `Runtime.getRuntime().exec()`, `ObjectInputStream`, `XMLDecoder`, `ScriptEngineManager`
  - **Kotlin**: `Runtime.getRuntime().exec()`, `ObjectInputStream()`, `XMLDecoder()`, `ScriptEngineManager`
  - **C#**: `Process.Start()`, `BinaryFormatter`, `LosFormatter`, `ObjectStateFormatter`
  - **Rust**: `from_raw_parts()`, `transmute()`
  - **Swift**: `Process()`, `evaluateJavaScript()`, `NSKeyedUnarchiver.unarchiveObject()`
  - **Dart**: `Process.run()`, `Process.start()`, `innerHTML` assignment

- **ContentBlock Dataclass**: New structured data type for transcript message content blocks (`text`, `tool_use`, `tool_result`) with typed fields for `tool_name`, `tool_input`, and `tool_result_content`. Enables precise querying of transcript data.

- **TranscriptReader Query Methods**: New methods for querying parsed transcript data:

  - `last_assistant_used_tool(tool_name)` - check if assistant's last message used a specific tool
  - `get_last_tool_use_in_message()` - get the last tool_use ContentBlock
  - Real JSONL parsing with structured `ContentBlock` objects

- **Shared Stop Hook Utilities**: New `utils/stop_hook_helpers.py` module with `is_stop_hook_active()` and `get_transcript_reader()` functions, eliminating duplicated logic across stop handlers.

- **Source Guard CLAUDE.md Files**: Added `CLAUDE.md` files to `src/` and `tests/` directories that prevent project-level agents from editing daemon source code, redirecting them to project-level handlers instead.

- **Supported Languages Documentation**: Documented all supported languages across strategy domains (Security, TDD, QA Suppression) in README.md and root CLAUDE.md.

### Changed

- **SecurityAntipatternHandler Refactored to Strategy Pattern**: Migrated from monolithic handler to `SecurityStrategy` Protocol with `SecurityPattern` frozen dataclass and `SecurityStrategyRegistry`. Each language is now an independent strategy class, following the Open/Closed Principle.

- **Pipe Blocker Progressive Verbosity**: First pipe block shows full verbose explanation with alternatives. Subsequent blocks show terse message with just the block reason and suggested command, reducing noise for experienced users.

- **Stop Handlers Use Shared Utilities**: `HedgingLanguageDetector` and `AutoContinueStopHandler` refactored to use shared `stop_hook_helpers` module, removing duplicated transcript reading and stop-hook-active detection logic.

### Fixed

- **AutoContinueStopHandler No Longer Overrides AskUserQuestion**: Fixed bug where the auto-continue handler would override Claude's `AskUserQuestion` tool use, continuing automatically when the user was being asked a question. Handler now checks transcript for `AskUserQuestion` usage before triggering auto-continue.

- **Pipe Blocker Error Message Variable**: Fixed pipe blocker using hardcoded `/tmp/output.txt` path in error messages instead of the `$TEMP_FILE` variable.

## [2.19.0] - 2026-03-06

### Added

- **TDD Collocated Test Support**: TDD enforcement handler now supports collocated test file layouts in addition to the traditional separate `tests/` directory. Three new test location modes are available via the `test_locations` configuration option: `separate` (traditional `tests/` tree), `collocated` (test file next to source file, e.g. Go `_test.go` and React/Jest `*.test.ts`/`*.test.js`), and `test_subdir` (`__tests__/` subdirectory alongside source). All three modes are enabled by default, making the handler work out-of-the-box for Go, JavaScript, TypeScript, and any other language using collocated test conventions.

### Fixed

- **Go Lint Module Root and Package Vetting**: Go lint commands (`go vet`, `golangci-lint`) now run from the correct module root directory (where `go.mod` lives) rather than the file's parent directory, and vet entire package directories instead of single files. This fixes cross-file reference resolution failures in multi-file packages and multi-module repositories where types defined in sibling files were unresolvable.

## [2.18.0] - 2026-03-05

### Added

- **LspEnforcementHandler**: New PreToolUse handler that steers LLMs toward LSP tools (goToDefinition, findReferences, workspaceSymbol, hover, documentSymbol) instead of Grep/Bash grep for symbol lookups. Detects symbol-like search patterns — class/def definitions, PascalCase and snake_case identifiers, import statements — and blocks or advises the LLM to use semantic LSP operations instead of slow, imprecise text searches. Supports three modes: `block_once` (default, deny first attempt), `advisory` (always allow with guidance), and `strict` (always deny). Also supports configurable `no_lsp_mode` behaviour when `ENABLE_LSP_TOOL` env var is not set: `block` (default), `advisory` (downgrade), or `disable` (handler inactive). Priority 38 (workflow range).

### Fixed

- **Status Line Upgrade Indicator**: Fixed the upgrade-available indicator in the daemon status line showing only the target version. The indicator now displays both the current version and the target version (e.g. `v2.17.3 → v2.18.0`) so users immediately see what they are upgrading from and to. Falls back to `upgrade → vX.Y.Z` if current version is unavailable in the cache.
- **NpmCommandHandler False Positive on Logical OR**: Fixed the pipe detection regex in NpmCommandHandler matching `||` (logical OR) as a pipe operator. Commands like `npx hooks-daemon restart 2>/dev/null || npx claude-code-hooks-daemon restart` were incorrectly blocked with "Piping npm/npx commands is pointless". The regex now uses lookahead/lookbehind (`(?<!\|)\|(?!\|)`) to only match single `|` pipe operators.
- **PHP TDD Strategy Interface Skipping**: Fixed TDD enforcement handler requiring test files for PHP interface files, which have no behaviour to test. Added two detection methods: filename convention (`*Interface.php` suffix) and content inspection (files declaring `interface` without `class`). Extended the `should_skip()` protocol method to accept an optional `content` parameter across all 11 language strategies for content-aware skip decisions.
- **Silent Exception Hiding in TDD Handler Path Mapping**: Removed `try/except (ValueError, IndexError): pass` blocks that silently swallowed errors in TDD handler path mapping. Callers already guard with `if _SRC_DIR in path_parts` before calling, so these exceptions cannot occur in practice. Removing them enables fail-fast behaviour for real bugs.
- **Skill Tool Invocation Clarification**: Fixed CLAUDE.md install templates (LLM-INSTALL.md, LLM-UPDATE.md) incorrectly showing `/hooks-daemon restart` in bash code blocks, causing Claude to attempt running it as a bash command instead of using the Skill tool. Updated to clearly instruct Claude to use the Skill tool. Also changed `disable-model-invocation` from `true` to `false` so Claude can invoke the hooks-daemon skill.

## [2.17.3] - 2026-02-27

### Fixed

- **Upgrade Skill Version String Bug**: Fixed the `/hooks-daemon upgrade` skill passing the literal string `"latest"` as the target version instead of resolving the actual latest release tag. This caused the upgrade script to fail when attempting to checkout a non-existent `latest` ref.

## [2.17.2] - 2026-02-27

### Fixed

- **Plan Number Validation TOCTOU Race Condition**: Fixed false positive where the `validate_plan_number` handler incorrectly demanded the next sequential plan number when a preceding `mkdir` had already created the plan directory before the `Write` tool created `PLAN.md`. The handler now accepts `plan_number == highest` (directory already created by mkdir) in addition to `plan_number == highest + 1` (normal new-plan case).
- **Plan Number Handler False Positives on Archive Operations**: Fixed `validate_plan_number` handler incorrectly triggering when archiving plans via `git mv` to `CLAUDE/Plan/Completed/` or any organisational subfolder. Changed regex from `.*?` to `[^&;]*` to prevent matching across `&&`/`;` command boundaries into unrelated `git mv` arguments. Handler now matches only direct children of the `Plan/` root and scans all non-numbered organisational subfolders when detecting the highest existing plan number.
- **Plan Number Handler Hardcoded 3-Digit Width**: Fixed `validate_plan_number` handler silently ignoring plan numbers with more or fewer than 3 digits. The handler used `\d{3}` regex which only matched exactly 3-digit numbers (e.g. `001`), causing it to completely skip validation for 5-digit plans like `00072` used by this project. Changed all regex patterns to `\d+` to support any digit width. Removed hardcoded `:03d` zero-padding from error messages.

## [2.17.1] - 2026-02-27

### Fixed

- **Upgrade Skill Missing --project-root Argument**: Fixed the `/hooks-daemon upgrade` skill wrapper script failing with "ERR --project-root requires a path argument". The skill wrapper was not passing the required `--project-root` argument to the daemon's upgrade script, causing all skill-based upgrades to fail.

## [2.17.0] - 2026-02-27

### Added

- **Daemon Modes System**: Runtime-mutable operating modes with "unattended" mode that blocks Stop events, preventing accidental daemon shutdown during unattended operations. Includes full IPC support (`get_mode`/`set_mode` actions), controller integration, CLI commands (`get-mode`/`set-mode`), and `/mode` skill for interactive mode management.
- **Restart Mode Preservation Advisory**: New advisory that detects when daemon modes are configured and reminds users that `restart` resets modes to defaults, recommending `set_mode` after restart to restore desired modes.
- **CLI Acceptance Test System**: New `generate-playbook` CLI command and `CliAcceptanceTest` infrastructure for non-handler features (daemon modes, CLI commands), extending acceptance testing beyond handler-only coverage.
- **Priority.DEFAULT Constant**: New named constant (`Priority.DEFAULT = 50`) as single source of truth for the default handler priority value.
- **Bug Report Generator**: New `bug-report` CLI subcommand that generates comprehensive structured markdown reports with daemon version, system info, daemon status, configuration, loaded handlers, recent logs, environment variables, and health summary. Works gracefully when daemon is not running. Accessible via CLI (`bug-report "description"`) and skill (`/hooks-daemon bug-report`).

### Fixed

- **NoneType Priority Comparison Crash**: Fixed `TypeError: '<' not supported between instances of 'NoneType' and 'int'` when a handler has `priority=None`. Defence-in-depth fix across four layers: validator rejects `priority: null` in config, registry skips None priority override, chain sort applies default before sorting, and project loader validates priority post-instantiation.
- **Hedging Language Detector Misses Standalone Adverbs**: Fixed hedging language detector failing to match standalone hedging adverbs (e.g., "probably", "maybe") that weren't part of longer phrases.

### Removed

- **OrchestratorOnlyHandler**: Removed dead code handler that was never enabled in any configuration, superseded by upstream Claude Code delegate mode.

## [2.16.1] - 2026-02-22

### Fixed

- **Upgrade early-exit skips skill and slash-command deployment**: When the installed version already matched the target version, `scripts/upgrade_version.sh` would exit early after only restarting the daemon, bypassing hook script deployment, `settings.json`, `.gitignore`, slash commands, and skills deployment. Projects on v2.16.0 that had not yet received skills (introduced in Plan 00061, 17 Feb 2026) could not get skills deployed by re-running the upgrade script. Replaced the minimal early-exit path with the full idempotent deployment sequence so all deployment steps run safely regardless of whether a version change occurred.

## [2.16.0] - 2026-02-22

### Added

- **Version-aware config migration advisory system**: New PostToolUse handler (`version_aware_config_migration`) that detects when the daemon version in the active session differs from the installed daemon version and advises the user to run the config migration tool. Prevents users from running stale configurations after upgrades.
- **`blocking_mode` option for SedBlockerHandler**: SedBlockerHandler now supports a `blocking_mode` configuration option (`block` or `warn`) allowing teams to choose between hard-blocking dangerous sed patterns or issuing an advisory warning. Full docs and acceptance test included.
- **`/configure` skill**: New `/configure` skill enabling structured configuration of the daemon through a guided workflow. Provides a SSOT-aligned approach to setting daemon options.
- **Coverage tests to reach 95.1% threshold**: Additional unit tests added to bring overall test coverage from below threshold to 95.1%, satisfying the mandatory 95% coverage gate.

### Fixed

- **Plan file race condition in planning mode redirect**: `plan_completion_advisor` handler now correctly returns `DENY` after redirecting to planning mode, preventing the hook from falling through to allow when it should be blocking.
- **PipeBlocker false positives on grep alternation patterns**: `pipe_blocker` handler no longer triggers false positives on grep commands using alternation patterns (e.g. `grep "foo\|bar"`). Whitelist expanded to cover common safe pipe-including patterns.

## [2.15.2] - 2026-02-21

### Added

- **Config header restart reminder in generated hooks-daemon.yaml**: New installations now receive a restart-reminder header comment at the top of the generated `.claude/hooks-daemon.yaml` config file, showing the exact daemon restart command. Reduces friction when users edit their config and forget to restart the daemon.
- **`/hooks-daemon restart` subcommand documentation**: Added restart as a first-class documented subcommand in `skills/hooks-daemon/SKILL.md`, with a dedicated `skills/hooks-daemon/restart.md` reference doc covering syntax, examples, and when to use it.
- **Post-installation and post-update CLAUDE.md instructions**: `CLAUDE/LLM-INSTALL.md` and `CLAUDE/LLM-UPDATE.md` now include a "Post-Installation: Update Project CLAUDE.md" and "Post-Update: Update Project CLAUDE.md" section instructing LLM agents to add a `### Hooks Daemon` section to project CLAUDE.md files after installation or upgrade.
- **Check Config Header guidance in install/update docs**: `CLAUDE/LLM-INSTALL.md` and `CLAUDE/LLM-UPDATE.md` include a "Also: Check Config Header" subsection instructing agents to verify the restart-reminder header is present in `hooks-daemon.yaml` and add it if missing.

## [2.15.1] - 2026-02-20

### Added

- **Status line section in README**: New documentation section describing the status line hook, its format, and the colon-separator convention with upgrade indicator.
- **Error hiding audit exclusions file** (`scripts/qa/error_hiding_exclusions.json`): Formal exclusion list documenting 75 intentional fail-open patterns (plugin discovery, container detection, JSONL parsing loops, daemon infrastructure) with documented reasons. Distinguishes intentional error handling from genuine error hiding.

### Changed

- **README rewritten to lead with developer experience value proposition**: README restructured to open with concrete developer pain points and benefits rather than technical implementation details.
- **Error hiding audit integrated into QA pipeline**: The error-hiding audit check is now a formal step in the QA pipeline, ensuring all future code changes are validated against error-hiding patterns automatically. Includes deduplication logic and exclusion file support.
- **Status line section uses colon separators and upgrade indicator**: Status line hook output format updated to use consistent colon separators and includes an upgrade indicator when a newer daemon version is available.

### Fixed

- **Silent error hiding in monitoring handlers**: Four monitoring handlers (`notification_logger`, `transcript_archiver`, `cleanup_handler`, `subagent_completion_logger`) silently swallowed `OSError` exceptions with bare `pass`. Fixed to log at `WARNING` level so failures are visible in daemon logs without disrupting operation.
- **Silent error hiding in hook dispatchers**: All 10 hook entry points (`hooks/*.py`) silently continued past `RuntimeError` when instantiating handlers that require `ProjectContext`. Fixed to log handler name and error at `WARNING` level.
- **enforce-llm-qa priority collision** (15 to 41): `enforce_llm_qa` handler priority corrected from 15 (which collided with `error_hiding_blocker` at priority 13 in the safety range) to 41 (workflow range). Improves pipe blocker snippet in documentation.
- **Status line example replaced with actual output**: Replaced an invented/illustrative status line example in documentation with the real output produced by the daemon.

## [2.15.0] - 2026-02-19

### Added

- **ErrorHidingBlockerHandler** (PreToolUse:Write, priority 13): New safety handler that blocks error-hiding patterns before files are written to disk. Uses Strategy Pattern with 5 language strategies (Shell, Python, JavaScript/TypeScript, Go, Java). Detects patterns including `|| true`, `|| :`, `set +e`, `except: pass`, empty catch blocks, swallowed exceptions, and other silent failure constructs that mask bugs. Implements Plan 00063 Phase 3.
- **PipeBlockerHandler Strategy Pattern redesign** (Plan 00064): PipeBlocker refactored from monolithic implementation to Strategy Pattern architecture. 8 language strategies shipped: Shell, Python, JavaScript/TypeScript, Go, Java, Ruby, Rust, and Universal. Registry-based design allows adding new strategies without modifying handler logic.
- **Shellcheck QA integration** (check 8): Added `shellcheck -x` as QA pipeline check #8. All shell scripts must pass shellcheck with zero errors and zero warnings. `.shellcheckrc` configuration file added with `source-path=SCRIPTDIR` for proper source-following.
- **Color-coded git branch in status line**: Branch name in the status line now renders green for the default branch, orange for non-default branches, and grey when the branch is unknown.
- **Code review gate in release process** (Step 7.5): New blocking gate added to RELEASING.md requiring review of the code diff (`git diff LAST_TAG..HEAD -- src/`) before proceeding to acceptance testing. Ensures bugs and anti-patterns are caught before release.
- **Acceptance test scoping by bump type**: MAJOR and MINOR releases require the full acceptance test suite. PATCH releases with handler changes require targeted tests for changed handlers only. PATCH releases with no handler changes may skip acceptance testing with documented rationale in release notes.
- **`recommended_model` and `requires_main_thread` fields on `AcceptanceTest`**: New metadata fields on the `AcceptanceTest` dataclass allow test definitions to declare which model is recommended for execution and whether the test must run in the main Claude Code thread (not a sub-agent).
- **`RecommendedModel` enum**: Type-safe enum for specifying recommended model in acceptance test metadata (`OPUS`, `SONNET`, `HAIKU`).

### Fixed

- **Shellcheck warnings across all shell scripts**: Resolved all shellcheck warnings including SC2034 (unused variables), SC2155 (declare and assign separately), SC2120/SC2119 (function argument handling), and SC1091 (source file following). All scripts now pass `shellcheck -x` with zero issues.
- **ESLint PATH in validate_eslint_on_write**: Prepend `node_modules/.bin` to PATH in the subprocess call so locally-installed ESLint binaries are found without requiring global installation.
- **health-check.sh wrong command name**: Fixed health-check.sh using the incorrect `config-validate` command; updated to the correct `validate-config` command name.
- **Dockerfile GPG key dearmoring for Dart SDK**: Fixed Dart SDK apt repository setup in the CCY Dockerfile by properly dearmoring the GPG key before adding it to the apt trusted keyring.
- **CCY Dockerfile tracking**: Fixed `.gitignore` rule that prevented the CCY Dockerfile from being tracked by git; removed the blanket `ccy/` ignore pattern.
- **PipeBlocker acceptance test commands**: Fixed acceptance test commands. Original `echo`-wrapped commands were silently allowed (echo is whitelisted). Final pattern: `false && CMD | tail -N` for blacklisted commands (bash `|` binds tighter than `&&` so `false` short-circuits before CMD runs; `_extract_source_segment` splits on `&&` leaving `CMD` as source → blacklist path exercised, "expensive" message verified). Unknown-command test uses `[[ "CMD | tail" == 0 ]]` no-op (safe string comparison, no execution).

## [2.14.0] - 2026-02-18

### Added

- **NEW: /hooks-daemon User Skill** (Plan 00061, commits bd3eb72, dda0dcc, 7fc9415, d18fb50, 649d6d4, 37a0b52, ab73b82, a6222fe)

  - User-facing skill deployed to `.claude/skills/hooks-daemon/` during installation
  - Single skill with argument-driven routing (manual invocation only)
  - **Subcommands**:
    - `upgrade` - Upgrade daemon to new version (auto-detect, specific version, force reinstall)
    - `health` - Comprehensive health check (status, config, handlers, logs, DEGRADED MODE recovery)
    - `dev-handlers` - Scaffold project-level handlers with TDD workflow guidance
    - `logs` - View daemon logs
    - `status` - Check daemon status
    - `restart` - Restart daemon
    - `handlers` - List loaded handlers
  - **Documentation**: 5 markdown files (main skill + upgrade + health + dev-handlers + troubleshooting)
  - **Deployment**: Integrated with install_version.sh (Step 10) and upgrade_version.sh (Step 13)
  - **Skills packaged WITH daemon** and deployed during installation/upgrade
  - Enhanced error messages for plugin handler abstract method violations (v2.13.0 breaking change fix)

- **Breaking Changes Lifecycle Infrastructure** (Plan 00062, commits aac0f3e, d5b002b, 0454d9e, 5205851, c94af3e, d0094ce, 19f65af)

  - **Historical Upgrade Guides**: Created comprehensive guides for v2.10→v2.11, v2.11→v2.12, v2.12→v2.13
  - **Automated Breaking Changes Detection**: RELEASING.md Step 6.5 blocking gate
  - **Smart Upgrade Validation**: Pre-upgrade compatibility checks, config diff analysis, breaking changes warnings
  - **Upgrade Guide Enforcement**: Interactive reading confirmation before proceeding
  - **New Components**:
    - `breaking_changes_detector.py` - Parses CHANGELOG.md for breaking change markers (14 tests)
    - `upgrade_compatibility.py` - Validates user config against target version (13 tests)
    - `config_diff_analyzer.sh` - Compares handler names with fuzzy rename detection
  - **Upgrade Script Integration**: Three safety gates (before/during/after upgrade)
  - **Release Notes Format**: BREAKING CHANGES sections with handler removals/renames
  - Total: 5,842+ lines of code/docs, 25 new files, 27 tests

- **Test Coverage Improvements**: Increased coverage from 94.89% to 95.2% (commits b8eeb89, bb364a7)

  - Core module and handler test coverage improvements
  - Protocol and strategy test coverage enhancements
  - ImportError tests for input_schemas.py (100% coverage)
  - Edge case tests for router.py (100% coverage)
  - Unknown extension tests for tdd_enforcement.py (95.24% coverage)
  - Protocol isinstance tests for TDD, QA Suppression, and Lint strategies
  - Lazy import tests for lint module

- **Release Workflow State Management** (commit 5be1cf0)

  - Release process now uses workflow state files for compaction resilience
  - State tracking for 14 release phases
  - Enables WorkflowStatePreCompactHandler/RestorationHandler integration
  - State files: `./untracked/workflow-state/release/state-release-TIMESTAMP.json`

- **Comprehensive Plan Workflow Documentation** (commit 15e3591)

  - New `docs/PLAN_WORKFLOW.md` (1,600 lines, 41KB)
  - Complete guide to structured planning with numbered folders
  - 10 major sections covering philosophy, setup, customization, examples
  - Documents 5 handlers supporting workflow automation
  - Step-by-step setup instructions for new projects
  - Real-world examples (feature, refactoring, bug fix plans)
  - Project-agnostic design (works with any codebase)

- **Error Hiding Audit Script** (Plan 00063 Phase 2, commit 7eaf65d)

  - AST-based audit tool detecting silent error patterns
  - Detects: silent try/except/pass, silent continue, return None on errors, log-and-continue, bare except
  - Found 93 violations across 27 files (systemic problem documented)

- **Effort Level Signal Bars in Status Line** (commits 6ab6e70, 3fca72c)

  - Added effort level signal bars (▌▌▌) to status line for all models
  - Enhanced display for Claude 4+ models
  - Bars visually indicate current effort level during AI processing

### Changed

- **FAIL FAST Enforcement** (Plan 00063, commits ef650d3, 887f52c)

  - **Project Handlers (TIER 1)**: Always crash on errors (no graceful failure)
    - Changed ProjectHandlerLoader return type from `Handler | None` to `Handler`
    - All errors raise RuntimeError immediately (file not found, import errors, no Handler class, multiple classes, instantiation failure)
    - Updated 8 tests to expect RuntimeError instead of None
    - Moved error fixtures to `project_handlers_error_cases/` directory
  - **Library Handlers (TIER 2)**: Strict mode controlled (handler discovery, optional features)
    - ConfigValidator.get_available_handlers() accepts strict_mode parameter
    - In strict_mode=True: CRASH on handler discovery import errors
    - In strict_mode=False: Log and continue gracefully
  - **New DRY Utility**: `utils/strict_mode.py` with `handle_tier2_error()` and `crash_in_strict_mode()` helpers (7 tests)
  - **Plugin Loading**: Daemon CRASHES if configured handlers can't be loaded (not warns)

- **Documentation Structure** (commit 8c4c88b)

  - Separated Plans from Workflows documentation for clarity
  - **Plans**: Development work tracking (CLAUDE/Plan/, docs/PLAN_SYSTEM.md)
  - **Workflows**: Repeatable processes surviving compaction (docs/WORKFLOWS.md)
  - Clear distinction between optional vs required handlers for each system
  - Renamed `docs/PLAN_WORKFLOW.md` → `docs/PLAN_SYSTEM.md`
  - Created new `docs/WORKFLOWS.md` documenting workflow concept properly

- **MarkdownOrganizationHandler**: Allow edits to `src/claude_code_hooks_daemon/skills/` (commit dda0dcc)

  - Enables writing SKILL.md and supporting docs during skill development
  - Skills are packaged with daemon (not deployed separately)

### Fixed

- **CRITICAL: Plugin Handler Suffix Bug** (Plan 00063 Phase 1, commit ef650d3)

  - Plugin handlers with "Handler" suffix now register correctly
  - Root cause: Asymmetry between PluginLoader.load_handler() (correctly handles suffix) and DaemonController.\_load_plugins() (only checked base name)
  - **Before**: MyPluginHandler silently skipped with warning, daemon ran unprotected
  - **After**: Daemon checks both ClassName and ClassNameHandler variants, CRASHES if configured handler can't be matched
  - Added test_load_plugin_with_handler_suffix (Handler suffix now works)
  - Added test_daemon_crashes_on_unmatched_plugin_handler (FAIL FAST enforcement)
  - Updated 6 tests expecting old buggy behavior to expect CRASH

- **Documentation Organization** (commits 8c4c88b, 15e3591)

  - Fixed Plans vs Workflows documentation confusion
  - Previously conflated two separate concepts in single location
  - Now properly separated with clear purposes and lifecycles
  - Enhanced task breakdown guidance and completion checklist procedures

- **Test Bug**: Fixed test_plugin_daemon_integration.py assertion matching "NOT RUNNING" (commit 99eeee7)

  - Changed to check for "Daemon: RUNNING" specifically

- **Import Error**: Fixed test_upgrade_compatibility.py import (commit d0094ce)

  - Changed `constants.event` → `constants.events`

- **Effort Level Signal Bars Styling** (commits 95a6b4d, 0b031b1)

  - Fixed bar colours: orange (active) / grey (inactive) matching Claude Code UI
  - Fixed bar character to ▌▌▌ matching Claude Code's actual effort UI

- **Black Formatting**: Applied formatting fixes (commits 04a0125, d0094ce)

  - Fixed test_enforcement.py formatting issues
  - Fixed test_controller.py formatting issues

## [2.13.0] - 2026-02-17

### Added

- **ReleaseBlockerHandler**: New project-specific Stop event handler enforcing acceptance testing gate during releases (Plan 00060, commits 1de40fc, 1796310, 6841e8c)

  - Detects release context by checking for modified version files (pyproject.toml, version.py, README.md, CHANGELOG.md, RELEASES/\*.md)
  - Blocks Stop events during releases with clear message referencing RELEASING.md Step 8
  - Prevents infinite loops via stop_hook_active flag, fails safely on git errors
  - Priority 12 (before AutoContinueStop at 15)
  - Addresses AI acceptance test avoidance behavior
  - 22 unit tests + 4 integration tests, all passing

- **Single Daemon Process Enforcement**: New `enforce_single_daemon_process` configuration option (Plan 00057, commits fc43d03, 3b0df03, 17b3420, a491809, c07e2bb, 6c38904, 6b6adca)

  - Prevents multiple daemon instances from running simultaneously
  - In containers: Kills ALL other daemon processes system-wide on startup (SIGTERM → SIGKILL)
  - Outside containers: Only cleans up stale PID files (safe for multi-project environments)
  - Auto-detection: Configuration generation auto-enables in container environments
  - 2-second timeout for graceful shutdown before force kill
  - 40 new tests, 95.1% coverage maintained, 0 regressions

- **Plan Execution Strategy Framework**: Added execution strategy guidance to planning workflow (commit b960f23)

  - Strategy selection matrix (Simple/Medium/Complex/Critical complexity levels)
  - Three strategies: Single-Threaded, Sub-Agent Orchestration, Sub-Agent Teams
  - Model-specific guidance for optimal execution approach
  - New plan header fields: Recommended Executor, Execution Strategy

### Changed

- **Acceptance Testing Methodology**: Made acceptance testing realistic and efficient (commit 7cd9baa)

  - Categorized tests: EXECUTABLE (89 tests, 20-30 min), OBSERVABLE (10 tests, 30 sec), VERIFIED_BY_LOAD (30 tests, 0 min)
  - Updated RELEASING.md Step 8 with realistic categories and time estimates
  - Enhanced playbook generator with category annotations
  - Reduced testing burden from 127+ unrealistic tests to 89 achievable tests
  - Clear expectations about what to test vs skip

- **Plan Execution Guidance**: Clarified model capabilities for plan orchestration (commits 2983fa6, bc10236)

  - **CRITICAL**: Haiku 4.5 CANNOT orchestrate plans (only Opus/Sonnet)
  - Removed soft language and waffling about model capabilities
  - Minimum: Sonnet 4.5 for plan orchestration (hard requirement)
  - Clear guidance on when to use Opus vs Sonnet for plan execution

- **MarkdownOrganizationHandler**: Added support for plan subdirectories (Plan 00059, commits b496d68, 8f1d0df, 38b9d42)

  - Now allows edits to Completed/, Cancelled/, Archive/ subdirectories
  - Added \_PLAN_SUBDIRECTORIES constant for validation
  - Fixed validation logic to check subdirectory paths correctly
  - Updated 5 completed plans with proper status and completion dates

### Fixed

- **PHP QA Suppression Pattern Gaps**: Fixed CRITICAL bug allowing developers to bypass quality controls (Plan 00058, commits 6ae79e4, 7252bfe)

  - **SECURITY**: Handler was missing 8 suppression patterns, allowing unblocked suppressions
  - Added @phpstan-ignore, phpcs:disable/enable, phpcs:ignoreFile, @codingStandardsIgnore patterns
  - Added 8 comprehensive TDD regression tests
  - Added 3 acceptance tests for critical patterns
  - All patterns now use string concatenation to avoid self-matching

- **Black Formatting**: Fixed formatting issues in test_enforcement.py (commit 609a2ef)

- **QA Issues**: Fixed magic value violations and type errors after Phase 2 & 3 of Plan 00057 (commit c4270d3)

  - Added Timeout.PROCESS_KILL_WAIT constant (2 seconds)
  - Properly typed psutil optional import with ModuleType annotation

## [2.12.0] - 2026-02-12

### Added

- **LintOnEditHandler with Strategy Pattern**: New PostToolUse:Edit handler providing instant linting feedback for 9 languages (Plan 00054, commits 340d806, b7a7d9f, 8db361d, 9b56161)

  - Strategy-based architecture with Protocol interface for language-specific linting
  - 9 language strategies: Python (ruff), JavaScript/TypeScript (eslint), Ruby (rubocop), PHP (phpcs), Go (golangci-lint), Rust (clippy), Java (checkstyle), C/C++ (clang-tidy), Shell (shellcheck)
  - Registry pattern with config-filtered loading (only active project languages)
  - Each strategy independently TDD-able with its own test file
  - Priority 30 (code quality tier), non-terminal to allow other handlers
  - Comprehensive negative acceptance tests for all 9 strategies
  - Uses `sys.executable` for Python linting instead of hardcoded binary paths (commit 9f94158)

- **WorkingDirectoryHandler**: New SessionStart handler displaying current working directory in orange when it differs from project root (commits fe59c0c, aee79cd)

  - Helps users identify when Claude Code's cwd != project root
  - Orange color (38;2;255;165;0) for visual prominence
  - Priority 58 (workflow tier), non-terminal
  - Only displays when cwd differs from project root (reduces noise)

- **CurrentTimeHandler**: New SessionStart handler displaying current timestamp in status line (commit 4b7f7b6)

  - Shows ISO 8601 timestamp (YYYY-MM-DD HH:MM:SS) at session start
  - Priority 59 (workflow tier), non-terminal
  - Helps users track session timing and context freshness

- **DaemonLocationGuardHandler**: New PreToolUse:Bash handler enforcing daemon directory security (commits 48837e5, 0d91040, cf9c6f1, Plan 00056)

  - Blocks bash commands attempting to run daemon CLI outside `.claude/hooks-daemon/` installation directory
  - Prevents accidental execution from incorrect locations (e.g., workspace root in self-install mode)
  - Whitelisting system for allowed daemon directories via `project_root` config
  - Priority 15 (safety tier), terminal (blocks execution)
  - 100% test coverage with positive/negative cases

### Fixed

- **TDD Handler Multi-Path Detection**: Fixed bug where TDD handler only detected first test directory convention (commits b3cb0ba, 0a743fb, e5adfb5, Plan 00055)
  - Bug: Handler checked if `tests/` OR `test/` existed, but stopped after first match
  - Bug: Projects with both conventions (Python `tests/` + Node `test/`) weren't fully detected
  - Fix: Handler now detects ALL matching test directory conventions
  - Added comprehensive test coverage for single and multi-convention projects

## [2.11.0] - 2026-02-12

### Added

- **LLM-Optimized QA Script**: New `scripts/qa/llm_qa.py` wrapper producing ~16 lines of structured output instead of 200+ verbose lines (Plan 00053, commits da71c17, 5b1f1fa)

  - Unified QA runner supporting individual tools or all checks
  - JSON output with jq hints for drill-down investigation
  - Cross-checks tool exit codes against JSON to catch reporting inaccuracies
  - `--read-only` mode for non-interactive environments
  - Project-level handler enforces usage of LLM script over verbose `run_all.sh` (commit cedb3c0)

- **Per-Handler Documentation Structure**: Handler-specific documentation files in `docs/guides/handlers/` (commit 7763c05)

  - One markdown file per complex handler with full configuration options
  - First extraction: `markdown_organization.md` with monorepo interaction and custom paths
  - `HANDLER_REFERENCE.md` links to per-handler files instead of duplicating content
  - Config templates include doc links for each handler

- **Monorepo Support for Markdown Organization Handler**: Sub-project directory configuration (commits 21c0349, da7d750)

  - New `_monorepo_subproject_patterns` config option for regex patterns matching sub-project directories
  - Sub-projects can have their own `CLAUDE/`, `docs/`, `untracked/`, `RELEASES/`, `eslint-rules/` directories
  - 13 new tests covering monorepo allow/block scenarios
  - Backward compatible with existing single-project configurations

- **Configurable Allowed Markdown Paths**: Custom regex patterns for markdown organization handler (commit 10ed5dd)

  - New `allowed_markdown_paths` config option overrides ALL built-in path checks
  - `CLAUDE.md`, `README.md`, `CHANGELOG.md` remain always-allowed regardless of custom patterns
  - Documented as commented defaults in YAML config for easy customization
  - 19 tests covering interaction with monorepo configuration

- **Critical Thinking Advisory Handler**: New UserPromptSubmit handler to encourage deeper analysis (commits 2c4266d, 4a30b6e, 51e530e)

  - Triggers on complex tasks involving architecture, refactoring, or multi-file changes
  - Advises LLMs to consider edge cases, dependencies, and failure modes before implementation
  - Non-blocking advisory mode with configurable trigger patterns
  - New HandlerID.CRITICAL_THINKING_ADVISORY constant

- **LLM Command Wrapper Guide**: Comprehensive language-agnostic guide for wrapping CLI tools (commits 2c4266d, ca50a3b, 5bc354c, 8dfdcfc)

  - New `guides/` package with `llm-command-wrappers.md` documentation
  - Covers JSON output, error handling, context awareness, and LLM-optimized formatting
  - NPM and ESLint advisory handlers reference guide path
  - Markdown organization handler allows `guides/` directory
  - New `get_llm_command_guide_path()` utility function

- **Config Key Injection in DENY/ASK Responses**: Infrastructure-level feature for user-friendly handler disabling (commits b428e54, fa82460)

  - EventRouter and FrontController inject config paths into all DENY/ASK responses
  - Users see exact config path to disable blocking handler immediately
  - Zero individual handler changes needed (handled at routing layer)
  - Example: "To disable this handler, set `handlers.pre_tool_use.destructive_git.enabled: false`"

- **Force Branch Deletion Blocking**: Extended destructive git handler to catch forced branch deletions (commit f0a03b9)

  - Blocks `git branch -D` and `git branch --delete --force` patterns
  - Added to existing destructive git safety checks

- **Blocking Handler False Positives Documentation**: New CLAUDE.md section explaining intentional string matching behavior (commit 80a2f25)

  - Documents why handlers match patterns in commit messages (enables acceptance testing)
  - Explains false positives are intentional and trivial to work around
  - Provides examples and workarounds for describing fixes without triggering blocks

### Changed

- **MyPy Color Output Disabled**: Fixed false-negative error reporting in type checking (commit da71c17)

  - Bug: ANSI color codes broke mypy error parsing in JSON output
  - Bug: `run_type_check.sh` reported 0 errors when mypy found real errors
  - Fix: Added `--no-color-output` flag to mypy invocation
  - JSON results now accurately reflect actual type checking errors

- **Handler Class Attributes**: Added missing `_project_languages` to `__slots__` and type annotations (commit da71c17)

  - Fix: MyPy `attr-defined` error for handlers using project language detection
  - Ensures strict type safety for handler class attributes

- **Thinking Mode Status Priority**: Moved from priority 25 to 12 for better visibility (commit 990bb1f)

  - Displays next to model name in session start messages
  - More prominent position for critical thinking advisory context

- **NPM Handler LLM Command Detection & Advisory Mode**: NPM handler now detects `llm:` commands in package.json (commits fa82460, c5e2283, baeb7ae)

  - New shared utility `utils/npm.py` with `has_llm_commands_in_package_json()` function
  - **NpmCommandHandler**: DENY when `llm:` commands exist (blocks raw npm), ALLOW with advisory when absent
  - **ValidateEslintOnWriteHandler**: Run ESLint when `llm:` commands exist, skip with advisory when absent
  - Advisory messages reference LLM command wrapper guide for proper usage patterns
  - Encourages teams to use LLM-optimized wrappers instead of raw CLI tools

### Fixed

- **Type Check JSON Accuracy**: Cross-validation prevents false-negative QA reports (commit da71c17)

  - `llm_qa.py` now cross-checks tool exit codes against JSON results
  - Catches cases where JSON reports success but tool exited with error code
  - Prevents silent failures in CI/CD pipelines

- **Deprecated Handler Attribute**: Fixed 6 handlers using deprecated `name=` parameter instead of `handler_id=` (commit f0a03b9)

  - Updated handlers to use HandlerID constants for self-identification
  - Maintains consistency with handler registry architecture from Plan 00039
  - Affected handlers: pip_break_system, sudo_pip, curl_pipe_shell, dangerous_permissions, global_npm_advisor, lock_file_edit_blocker

- **Silent Exception Suppression**: Fixed registry.py silently hiding import errors (commit f0a03b9)

  - Bug: Bare try/except/pass suppressed handler loading failures without logging
  - Fix: Added explicit error logging before suppression
  - Maintains FAIL FAST principle - errors are now visible in daemon logs

### Removed

- **Project-Specific Hangover Handlers**: Cleaned up two handlers that belonged in project-level config (commit 990bb1f)
  - Removed `validate_sitemap` handler (PostToolUse) - project-specific validation
  - Removed `remind_validator` handler (SubagentStop) - project-specific reminder
  - Updated all constants, configs, tests, docs, and install template

## [2.10.1] - 2026-02-11

### Fixed

- **Ghost Handler Cleanup**: Removed non-existent stats_cache_reader handler from config, deduplicated handler priorities (commit adf2ae6)

  - Bug: Config referenced handler that was never implemented
  - Bug: Multiple handlers shared same priority values
  - Fix: Removed ghost handler entry from hooks-daemon.yaml
  - Fix: Adjusted handler priorities to eliminate duplicates

- **Socket Path Discovery Agreement**: Fixed init.sh and Python fallback logic to use same socket path discovery (commit 199dd00)

  - Bug: init.sh bash script and Python installer.py used different socket path logic
  - Bug: Could result in init.sh creating wrong directory structure
  - Fix: Both now use consistent socket path discovery via daemon/paths.py

- **.gitignore Auto-Creation**: Daemon now auto-creates .claude/.gitignore if missing, non-fatal if fails (commit 8285e7c)

  - Bug: Missing .gitignore caused untracked daemon runtime files to appear in git status
  - Bug: UV_LINK_MODE environment variable not set for uv package manager
  - Fix: Auto-create .gitignore on daemon startup (non-fatal if permission denied)
  - Fix: Set UV_LINK_MODE=copy in hooks-daemon.env for uv compatibility

- **Validation False Positive**: Fixed validate_instruction_content handler false positive on documentation paths (commit f7d878c)

  - Bug: Handler incorrectly flagged FILE_LISTINGS instructions in CLAUDE/ documentation paths
  - Bug: Documentation files legitimately contain instruction examples that triggered validation
  - Fix: Exclude CLAUDE/, RELEASES/, and .claude/ paths from FILE_LISTINGS validation

- **Documentation Consistency**: Fixed 10 documentation inconsistencies and broken references (commit 684ad96, dddff9a)

  - Bug: Broken internal documentation links
  - Bug: Inconsistent success criteria descriptions
  - Bug: Incorrect daemon restart command examples
  - Bug: .gitignore auto-creation not documented
  - Fix: Updated all broken references to correct paths
  - Fix: Standardized success criteria wording across docs
  - Fix: Corrected restart command format in all documentation

### Changed

- **Repository Cleanup**: Removed cruft and improved organization (Plan 00048, commit 45a45fc)
  - Deleted spurious `/workspace/=5.9` file (accidental pip output redirect)
  - Removed 4 stale worktrees (~700MB) from completed plans 00021 and 003
  - Deleted empty plan 00036, renamed auto-named plans to descriptive names
  - Moved historical `BUG_FIX_STOP_EVENT_SCHEMA.md` to completed plan directory
  - Cleaned up stale config backup file

## [2.10.0] - 2026-02-11

### Added

- **Python 3.11+ Version Detection**: Bash scripts now validate Python version meets 3.11+ requirement (Plan 00046 Phase 2, commit ae7ac25)

  - `scripts/prerequisites.sh` checks Python version before venv creation
  - `scripts/upgrade.sh` validates Python version during upgrade
  - `scripts/venv.sh` ensures compatible Python interpreter
  - Clear error messages guide users to upgrade Python if version too old
  - Prevents cryptic installation failures from unsupported Python versions

- **Installation Feedback Instructions**: Added feedback file template to LLM-INSTALL.md (commit 6f32b84)

  - Users can provide structured installation feedback
  - Helps identify common installation pain points
  - Template includes environment details, steps taken, and issue description

### Changed

- **Upgrade System Root Cause Fix**: Complete overhaul of upgrade workflow (Plan 00046 Phase 1, commit e3217ab)

  - **checkout-first-then-delegate**: Upgrade script now checks out target version BEFORE delegating to it
  - Eliminates "upgrade to broken version" failure mode where old script delegates to broken new script
  - Dropped legacy fallback mode (upgrade.sh is now single source of truth)
  - **Nested Install Protection**: Detects and prevents nested `.claude/hooks-daemon/hooks-daemon/` installations
  - More robust upgrade path with better error handling

- **Socket Path Length Validation**: AF_UNIX socket path length limits now enforced with fallback mechanism (Plan 00046 Phase 3, commit 98e6d5f, 5126237)

  - **Path Length Check**: Validates socket path ≤ 107 characters (Linux AF_UNIX limit)
  - **Fallback Hierarchy**: XDG_RUNTIME_DIR → /run/user/$(id -u) → /tmp/claude-hooks-{user}
  - Self-install mode path detection improved in `_get_untracked_dir()` (commit 964ae31)
  - Server.py catches OSError during bind and provides actionable error messages
  - Integration tests verify fallback behavior when paths exceed limits

- **Config Validation UX Improvements**: User-friendly Pydantic validation errors (Plan 00046 Phase 4, commit 2d86d5e, e27ea42)

  - **Friendly Error Formatting**: Pydantic errors transformed into readable messages
  - **Fuzzy Field Suggestions**: Suggests correct field names for typos (e.g., "enabeld" → "Did you mean: enabled?")
  - **Duplicate Priority Logging**: Duplicate handler priorities demoted from WARNING to DEBUG
  - Type annotation fixes and magic value elimination in validation_ux module

- **LLM-UPDATE.md Documentation**: Comprehensive upgrade documentation updates (Plan 00046 Phase 5, commit 38853c9)

  - Python 3.11+ requirement clearly documented
  - Socket path troubleshooting section added
  - Feedback template for upgrade issues
  - Common failure modes and solutions documented

### Fixed

- **Upgrade Script Robustness**: Fixed critical upgrade system failure modes (Plan 00046 Phase 1)

  - Bug: Old upgrade script could delegate to broken new version script
  - Bug: Nested installations created `.claude/hooks-daemon/hooks-daemon/` structure
  - Bug: Legacy fallback mode caused confusion and maintenance burden
  - Fix: Checkout target version first, then run its scripts (no more delegation trust issues)
  - Fix: Nested install detection prevents directory structure corruption

- **Socket Path Length Failures**: Fixed daemon startup failures on deep directory paths (Plan 00046 Phase 3)

  - Bug: AF_UNIX sockets limited to ~107 characters, deep project paths caused bind() failures
  - Bug: Cryptic OSError messages didn't explain root cause
  - Fix: Validate path length before bind, fallback to shorter paths (XDG_RUNTIME_DIR, /run/user, /tmp)
  - Fix: Catch OSError in server.py with actionable error message

- **Config Validation Errors**: Fixed confusing Pydantic error messages (Plan 00046 Phase 4)

  - Bug: Raw Pydantic validation errors were cryptic for end users
  - Bug: Typos in field names provided no suggestions
  - Fix: Custom formatter translates Pydantic errors to friendly messages
  - Fix: Fuzzy matching suggests correct field names

### Documentation

- **Plan 00046 Completion**: Six-phase upgrade system overhaul completed (commit 687cbac)
  - Complete implementation plan with root cause analysis
  - Technical decisions documented for all phases
  - Success criteria verified for upgrade reliability
- **Async Agent Warning**: Added critical warning to RELEASING.md about v2.9.0 incident (commit e131232)
  - Documents the importance of waiting for ALL acceptance test agents to complete
  - Prevents premature commits/pushes while tests still running

### Style

- **Black Formatting**: Auto-formatted server.py for line length compliance (commit 86b636e)

## [2.9.0] - 2026-02-11

### Added

- **Strategy Pattern Architecture for Language-Aware Handlers** (Plan 00045, commit 7adbc39)

  - **Unified QA Suppression Handler**: Single `QaSuppressionHandler` replaces 4 per-language handlers (eslint_disable, python/php/go_qa_suppression_blocker)
  - **11 Language Strategies**: Python, JavaScript/TypeScript, PHP, Go, Rust, Java, Ruby, Kotlin, Swift, C#, Dart
  - **Protocol-Based Design**: Structural typing with `QaSuppressionStrategy` and `TddStrategy` protocols
  - **Extension-to-Strategy Registry**: Maps file extensions to language strategies with config-filtered loading
  - **Project Languages Config**: New `project_languages` config option to filter strategies by active languages
  - **TDD Strategy Refactoring**: TddEnforcementHandler now uses strategy registry for language-specific test detection
  - **Strategy Pattern QA Checker**: New `scripts/qa/run_strategy_pattern_check.sh` enforces pattern compliance
  - **Comprehensive Strategy Tests**: 5285 total tests (up from 4813), 95%+ coverage maintained
  - **New Strategies Module**: `src/claude_code_hooks_daemon/strategies/` with QA suppression and TDD strategies
  - **Strategy Documentation**: Complete TDD strategy documentation in `strategies/tdd/CLAUDE.md`

- **Automated Acceptance Testing Skill**: `/acceptance-test` skill for parallel handler validation (Plan 00044, commit 95e2286)

  - AcceptanceTestRunnerAgent: Haiku-based parallel test execution across batches
  - PlaybookGenerator: Converts handler definitions to structured JSON test playbooks
  - CLI integration: `generate-playbook` command for ephemeral test generation
  - Parallel batch execution: Groups tests (3-5 per batch) and runs concurrently
  - Structured JSON results: Pass/fail/skip/error counts for automated release gates
  - Reduces acceptance testing time from 30+ minutes to 4-6 minutes
  - Integration with release workflow as mandatory blocking gate (Step 8)

### Changed

- **Handler Architecture**: Transition from duplicated per-language handlers to strategy pattern
  - 4 handlers deleted (eslint_disable, python/php/go_qa_suppression_blocker)
  - 1 new unified handler added (qa_suppression)
  - Net reduction: 3 handlers, massive code deduplication
  - Language support expanded from 4 to 11 languages through strategies
- **Plugin Loader Enhancement**: Plugin paths now resolve relative to `workspace_root` instead of CWD
  - Fixes plugin loading issues when daemon started from different directories
  - More robust plugin discovery for project-level handlers
- **Config Schema**: Added `project_languages` field to daemon config for strategy filtering
- **Test Organization**: Strategy tests organized by module (qa_suppression/, tdd/)

### Fixed

- **Hook Path Robustness**: Hook paths now use `$CLAUDE_PROJECT_DIR` to handle CWD changes in Bash commands (commit cc2bd1b)
  - Bug: Relative paths like `.claude/hooks/pre-tool-use` broke when Bash tool changed CWD
  - Fix: Updated installer to generate `"$CLAUDE_PROJECT_DIR"/.claude/hooks/*` patterns
  - Tests: Added unit tests for installer hook path generation and integration tests for settings validation
  - All hooks now robust against CWD changes during command execution

### Removed

- **Deprecated Handlers**: Replaced by unified strategy-based handlers
  - `eslint_disable` - Replaced by QaSuppressionHandler with JavaScript strategy
  - `python_qa_suppression_blocker` - Replaced by QaSuppressionHandler with Python strategy
  - `php_qa_suppression_blocker` - Replaced by QaSuppressionHandler with PHP strategy
  - `go_qa_suppression_blocker` - Replaced by QaSuppressionHandler with Go strategy
- **language_config.py**: Deleted in favor of strategy implementations with direct pattern definitions

## [2.8.0] - 2026-02-10

### Added

- **Project-Level Handlers**: First-class support for per-project custom handlers (Plan 00041, PR #21)
  - New `.claude/project_handlers/` directory structure for event-specific handlers
  - Automatic loading and registration of project handlers alongside library handlers
  - Priority-based execution with project handlers integrated into handler chains
  - Full test coverage (96.33% overall project coverage)
- **Project Handler CLI Commands**: Developer experience tools for scaffolding and managing project handlers
  - `scaffold-project-handler` - Generate handler templates with proper structure
  - `list-project-handlers` - Discover and validate project handlers
  - `validate-project-handler` - Lint and test individual handlers
- **Project Handler Documentation**: Comprehensive guides for creating custom handlers
  - `CLAUDE/PROJECT_HANDLERS.md` - Complete project handler development guide
  - `examples/project-handlers/` - Handler templates and examples for all event types
- **Optimal Config Checker Handler**: SessionStart handler that validates daemon configuration (bce7fb4)
  - Checks for missing/redundant handlers
  - Suggests priority optimizations
  - Validates configuration structure
- **Hedging Language Detector Handler**: Stop hook handler that identifies uncertain language patterns (62669a7)
  - Detects hedging phrases ("maybe", "possibly", "I think")
  - Advisory handler for improving code quality communication
- **Upgrade Detection Improvements**: Robust detection for broken installations (Plan 00043)
  - Detects missing venv, broken symlinks, corrupted config
  - Handles partial upgrades and installation failures
  - Improved error messages and recovery guidance

### Changed

- **Library/Plugin Separation**: Clear architectural boundaries (Plan 00034)
  - Library handlers in `src/claude_code_hooks_daemon/handlers/`
  - Project handlers in `.claude/project_handlers/{event_type}/`
  - Plugins in `.claude/hooks-daemon/plugins/`
  - Improved modularity and maintainability
- **PHP QA CI Integration**: Enhanced handlers for PHP quality checks (PR #20)
  - PHPCS handler improvements
  - PHPStan handler enhancements
  - PHP-CS-Fixer integration
- **Documentation Improvements**: Pre-release documentation drive
  - Updated README.md with clearer project overview
  - Enhanced CLAUDE.md with project handler documentation
  - Added four new user guides in `docs/guides/` (getting started, configuration, handler reference, troubleshooting)
  - Improved code examples throughout

### Fixed

- **Project Handler Config Passing**: Critical bug where project_handlers_config wasn't passed to daemon start (28c90e2)
- **Handler Template Keys**: Use snake_case keys in scaffolded templates for consistency (a200687)
- **Nested Installation Detection**: Prevent false positives when working on hooks-daemon repo itself (075450a)
- **Dogfooding Reminder Plugin**: Restore plugin accidentally deleted in Plan 00034 (27827bd)
- **Post-Merge QA Fixes**: Resolved all QA issues from PR #20 merge (f360f87)
- **Install/Update Instructions**: Use curl-to-file pattern for more reliable downloads (2941f18)

## [2.7.0] - 2026-02-10

### Added

- **Config Preservation Engine**: Complete config migration system with differ, merger, validator, and CLI (Plan 00041)
  - `config_differ.sh` - Detects changes between old and new default configs
  - `config_merger.sh` - Merges user customizations with new defaults
  - `config_validator.sh` - Validates merged config integrity
  - `config_cli.sh` - User-facing commands for config operations
  - 82 comprehensive tests for config preservation
- **Modular Bash Install Library**: 14 reusable modules in `scripts/install/` for DRY install/upgrade architecture (Plan 00041)
  - Core modules: `common.sh`, `logging.sh`, `validation.sh`, `backup.sh`
  - Config modules: `config_differ.sh`, `config_merger.sh`, `config_validator.sh`, `config_cli.sh`
  - Install modules: `git_operations.sh`, `venv_setup.sh`, `python_setup.sh`, `hook_scripts.sh`
  - Upgrade modules: `upgrade_checks.sh`, `rollback.sh`
- **Layer 2 Orchestrators**: Simplified install/upgrade entry points that delegate to modular library (Plan 00041)
  - `install_version.sh` - Install orchestrator (116 lines, down from 307)
  - `upgrade_version.sh` - Upgrade orchestrator (134 lines, down from 612)
- **VersionCheckHandler**: SessionStart handler that displays current daemon version at session start
- **Example Config File**: `.claude/hooks-daemon.yaml.example` with comprehensive handler documentation
- **Dynamic Example Config Validation**: Test ensures all library handlers are present in example config

### Changed

- **Handler Registry Architecture**: HandlerID constants as single source of truth for config keys (Plan 00039)
  - All handlers now use `HandlerID.HANDLER_NAME` for self-identification
  - Config keys automatically derived from handler IDs
  - Eliminates config key inconsistencies and typos
- **Status Line Enhancement**: Emoticon-based context display with color-coded quarter circle icons
  - Context usage now shows with colored emoticons matching percentage scheme
  - More intuitive visual feedback for context consumption
- **Install Architecture**: Layer 1 (modular library) + Layer 2 (orchestrators) separation (Plan 00041)
  - `install.sh` simplified from 307 to 116 lines (delegates to `install_version.sh`)
  - `upgrade.sh` simplified from 612 to 134 lines (delegates to `upgrade_version.sh`)
  - All logic now in reusable, testable Bash modules
- **Release Workflow Documentation**: Added mandatory QA and acceptance testing gates to release process
  - QA verification gate after Opus review (all checks must pass)
  - Acceptance testing gate after QA (all tests must pass)
  - FAIL-FAST cycle for test failures

### Fixed

- **auto_continue_stop Handler**: Fixed camelCase `stopHookActive` field detection (Plan 00042)
  - Handler now correctly detects stop_hook_active and stopHookActive
  - Added comprehensive logging for field detection
- **Upgrade Script Critical Fixes**: 8 critical fixes in upgrade process (Plan 00041)
  - Fixed heredoc to prevent variable expansion in config
  - Fixed hook script permissions (now executable after upgrade)
  - Fixed timestamped config backups to prevent overwriting
  - Fixed validation to skip when already on target version
  - Fixed silent config validation error swallowing
  - Fixed Python version detection and restart messaging
  - Fixed config delegation to project agent
  - Fixed hook script redeployment

## [2.6.1] - 2026-02-09

### Changed

- **Architecture Documentation**: Added comprehensive documentation clarifying daemon vs agent hooks separation
  - Documented when to use daemon handlers (deterministic, fast) vs native agent hooks (complex reasoning)
  - Added "When NOT to Write a Handler" section to HANDLER_DEVELOPMENT.md
  - Updated README.md with architectural principle explanations
  - Enhanced ARCHITECTURE.md with daemon/agent hooks distinction
- **Release Workflow Documentation**: Added critical warnings to prevent manual release operations
  - Added CRITICAL section to CLAUDE.md emphasizing mandatory /release skill usage
  - Documents why manual git tag/push operations are forbidden
  - Clarifies pre-release validation, version consistency, and Opus review workflow

### Fixed

- **Upgrade Instructions Security**: Fixed v2.6.0 upgrade instructions to use fetch-review-run pattern instead of curl pipe bash
  - Removes security risk of piping curl output directly to shell
  - Aligns with project's own curl_pipe_shell blocker handler
  - Updated CHANGELOG.md and upgrade documentation

## [2.6.0] - 2026-02-09

### Added

- **Client Installation Safety Validator**: Comprehensive validation system for client project installations that prevents configuration issues
  - Pre-install validation ensures no stale configs or runtime files
  - Post-install validation verifies correct daemon directory structure
  - Lazy-load imports to avoid dependency issues during installation
  - Prevents handler_status.py path confusion in client projects
- **/hooks-daemon-update Slash Command**: Auto-deployed during install/upgrade to provide guided LLM assistance for daemon updates
  - Always fetches latest upgrade instructions from GitHub
  - Works for all versions including pre-v2.5.0 installations
  - Ensures upgrade process uses current best practices

### Changed

- **Upgrade Documentation**: Standardized upgrade process to fetch-review-run pattern (avoids curl pipe shell pattern blocked by our own security handlers)
- **Complete Dogfooding Configuration**: Enabled all handlers in daemon's own config for comprehensive self-testing
  - Enabled strict_mode at daemon level for FAIL FAST behavior
  - Activated all safety handlers (curl_pipe_shell, pipe_blocker, dangerous_permissions, etc.)
  - Activated all workflow handlers (plan_completion_advisor, task_tdd_advisor, etc.)
  - Activated all session handlers (workflow_state_restoration, remind_prompt_library, etc.)
  - Activated all status handlers (git_repo_name, account_display, thinking_mode, usage_tracking)
- **Hook Script Regeneration**: Updated all hook scripts to match current installer output
  - Fixed config handler name (hello_world_pre_tool_use)
  - Ensures consistency between generated and committed scripts

### Fixed

- **Config Detection Logic**: Fixed handler_status.py to properly distinguish self-install vs client project mode
  - Now reads config file for self_install_mode flag instead of checking directory existence
  - Prevents reading wrong config file in client projects
  - All paths dynamically detected without hardcoded assumptions

## [2.5.0] - 2026-02-09

### Added

- **Lock File Edit Blocker Handler**: Prevents editing package lock files (package-lock.json, yarn.lock, composer.lock, etc.) - Plan 00031
- **5 System Package Safety Handlers**: Block dangerous package management operations (Plan 00022)
  - `pip_break_system` - Blocks pip --break-system-packages flag
  - `sudo_pip` - Blocks sudo pip install commands
  - `curl_pipe_shell` - Blocks curl/wget piped to shell
  - `dangerous_permissions` - Blocks chmod 777 and similar unsafe permissions
  - `global_npm_advisor` - Advises against npm install -g
- **Orchestrator-Only Mode Handler**: Opt-in mode for handlers that only run in orchestrator context (Plan 00019)
- **Plan Completion Move Advisor**: Guides moving completed plans to archive folder (Plan 00027)
- **TDD Advisor Handler**: Enforces test-driven development workflow with task-based guidance
- **Hostname-Based Daemon Isolation**: Multi-environment support with hostname-suffixed runtime files (sockets, PIDs, logs)
- **Worktree CLI Flags**: Added --pid-file and --socket flags for git worktree isolation (Plan 00028)
- **Programmatic Acceptance Testing System**: Ephemeral playbook generation from handler metadata (Plan 00025)
- **Plugin Support in Playbook Generator**: Acceptance tests now include plugin handlers (Plan 00040)
- **Config Validation at Daemon Startup**: Validates configuration before daemon starts (Plan 00020)
- **Comprehensive Handler Integration Tests**: Added integration tests for all handlers (Plan 00016)
- **Deptry Dependency Checking**: Integrated deptry into QA suite for dependency validation
- **LanguageConfig Foundation**: Centralized language-specific configuration for QA suppression handlers (Plan 00021)
- **Agent Team Workflow Documentation**: Multi-role verification structure with honesty checker (Plan 00030)
- **Worktree Automation Scripts**: Parallel plan execution with git worktree support
- **Code Lifecycle Documentation**: Complete Definition of Done checklists for features, bugs, and general changes

### Changed

- **Plugin System Architecture**: Complete overhaul with event_type field and daemon integration (Plan 00024)
- **QA Suppression Handlers**: Refactored to use centralized LanguageConfig data layer (Plan 00021)
- **Strict Mode Behavior**: Unified daemon.strict_mode for all fail-fast behavior across handlers
- **Acceptance Testing**: Migrated all 59+ handlers to programmatic acceptance tests with empty array rejection
- **Magic Value Elimination**: Removed all magic strings and numbers, replaced with constants (Plan 00012)
- **Plan Workflow**: Enhanced planning system with completion checklists and archive automation
- **Status Line Display**: Added effort level display and thinking toggle logic for Opus 4.6 extended thinking
- **Markdown Handler**: Allow writes outside project root for cross-project documentation (Plan 00029)
- **LLM Upgrade Experience**: Improved upgrade documentation and verification (Plan 00023)
- **Plugin Loader**: Handle Handler suffix correctly in class name detection
- **Duplicate Handler Priorities**: Made deterministic with warning logs for conflicts

### Fixed

- **HOTFIX: Decision Import**: Fixed wrong import path in 5 new handlers (constants.decision vs core.Decision)
- **Sed Blocker False Positive**: Fixed blocking of legitimate gh CLI commands
- **Plugin Schema Validation**: Fixed plugins config integration test validation
- **PreCompact Hook Schema**: Fixed systemMessage format validation
- **Daemon Path Isolation**: Fixed worktree isolation with proper path handling (Plan 00028)
- **Handler Instantiation Test**: Fixed test suite for dynamic handler loading
- **Markdown Plan Number Validation**: Corrected plan number detection in markdown files
- **Type Hints**: Fixed MyPy violations in 5 system package safety handlers
- **Magic Value Violations**: Eliminated remaining magic values in test_models.py and paths.py
- **Import Errors**: Removed non-existent qa_suppression_base import references
- **Plan Status Accuracy**: Corrected multiple plan completion statuses after audit
- **Test Failures**: Resolved hostname isolation test failures and fixture updates

### Security

- Maintained ZERO security violations across entire codebase
- All new handlers follow security best practices (no shell=True, proper subprocess usage)

### Documentation

- Added comprehensive Code Lifecycle guides (Features.md, Bugs.md, General.md)
- Enhanced PlanWorkflow.md with completion checklist and atomic commit guidance
- Added Agent Team workflow with multi-role verification
- Updated handler development guide with acceptance testing requirements
- Documented worktree workflow and parallel plan execution

## [2.4.0] - 2026-02-01

### Added

- **Security Standards Documentation**: Comprehensive security standards section in CLAUDE.md with ZERO TOLERANCE policy
- **Acceptance Testing Playbook**: Complete acceptance testing infrastructure with 15+ critical handler tests (Plan 00017)
- **Handler Status Report**: Post-install/upgrade verification script for handler discovery
- **Installation Safety**: Pre-installation check to prevent accidental reinstalls
- **Plan Lifecycle System**: Plan archival system with hard links and lifecycle documentation
- **ProjectContext Architecture**: Singleton module for project path management eliminating CWD dependencies (Plan 00014)
- **Repo Name in Status Line**: Repository name and model color coding in status line display
- **Planning Workflow Guidance**: Adoption guidance in install/upgrade documentation
- **Triple-Layer Safety**: Enhanced acceptance testing with FAIL-FAST cycle documentation
- **Implementation Plans**: Added plans for GitHub issues 11-15
- **Comprehensive Hooks Documentation**: Integration smoke tests and hook system documentation

### Changed

- **Release Process**: Established single source of truth in CLAUDE/development/RELEASING.md
- **Documentation Links**: Use @ syntax for doc links to force reading by LLMs
- **Upgrade Documentation**: Clarified daemon restart vs Claude Code restart procedures
- **Acceptance Testing**: Improved playbook clarity and practicality with detailed test cases
- **Installation Detection**: Nested installation detection now allows .claude dir inside hooks-daemon
- **Status Line Format**: Updated after protocol format change

### Fixed

- **SECURITY: File Path Handling**: Fixed init.sh to use secure daemon untracked directory instead of /tmp (B108)
- **SECURITY: Subprocess Security**: Fixed all security violations with TDD approach (B602, B603, B607, B404)
- **SECURITY: Dangerous Git Commands**: Added handler to block dangerous commands preventing data loss
- **Critical Protocol Bug**: Fixed handlers not blocking commands due to protocol format issue
- **TDD Enforcement**: Handle directories with 'test' in name correctly
- **Sed Blocker**: Detect sed patterns in echo commands
- **Version Inconsistency**: Fixed version mismatch and updated install.py status format
- **Plan Number Helper**: Block broken plan discovery commands
- **ProjectContext Initialization**: Initialize before config validation to prevent errors
- **Git Repo Name**: Parse from remote URL instead of directory name
- **Import Errors**: Fixed git_repo_name handler import issues
- **QA Failures**: Resolved all QA issues to prepare for release
- **Test Paths**: Achieved ZERO security violations with proper nosec documentation

### Security

- **B108 Violations**: Eliminated /tmp usage in favor of secure daemon untracked directory
- **B602/B603/B607/B404**: Fixed all subprocess security issues with comprehensive TDD approach
- **Dangerous Git Commands**: Blocked commands that can cause data loss
- Complete security audit achieving ZERO violations across entire codebase (Plan 00018)

## [2.3.0] - 2026-01-29

### Added

- Daemon-based status line with 20x faster rendering performance
- Handler for GitHub issue comments (`gh_issue_comments`) with full test coverage
- Auto-continue Stop handler for workflow automation
- Pipe blocker handler to prevent risky shell command patterns
- Account display and usage tracking in status line
- Log level environment variable override (`HOOKS_DAEMON_LOG_LEVEL`)
- Comprehensive input validation system at front controller layer (Plan 002)
- Planning workflow system with formal documentation and templates
- Handler ID migration system with QA enforcement (Plan 00012)
- Dogfooding test to ensure all production handlers enabled in strict mode
- Plan archive system for completed work (CLAUDE/Plan/Completed/)

### Changed

- Handler architecture to use `handler_id` constants (320 violations fixed in Plan 00012)
- Config architecture to use explicit `options` dict instead of extra fields
- Installation hardening to prevent nested installs
- Status line script performance and reliability
- Test coverage increased to 97% (3172 tests passing)
- Documentation improvements for FAIL FAST principle and error handling
- Plan numbering pattern to support 3+ digit formats

### Fixed

- **FAIL FAST**: Comprehensive error hiding audit and remediation (Plan 00008)
- Bash error detection and input validation across all handlers
- QA failures: tests, type errors, and installer synchronization
- Status line rendering bugs and race conditions
- Config validation and test data integrity
- Tool name and timeout violations in handler implementations
- Type annotation cleanup (removed unused `type: ignore` comments)

### Removed

- Usage tracking handler (disabled due to architectural issues)
- Fake UserPromptSubmit auto-continue handler (replaced with real Stop handler)

## [2.2.1] - 2026-01-27

### Fixed

- Fixed git hook executable permissions in repositories with core.fileMode=false
- Enhanced install.py to detect and handle permission tracking settings
- Added auto-update of git index for hook executability
- Added context-specific warnings for tracked vs untracked files

## [2.2.0] - 2026-01-27

### Added

- Custom sub-agents for QA and development workflow automation
- Automated release management system with `/release` skill
- Hook event debugging tool (`scripts/debug_hooks.sh`) for handler development
- Self-install mode support to CLI and configuration system
- Debug infrastructure for troubleshooting hook flows
- `.gitignore` requirement validation in installer
- Automatic config file backup during installation

### Changed

- Release system orchestration to avoid nested agent spawning
- Installer now displays `.gitignore` template with mandatory instructions
- Documentation improvements for README config completeness and plugin events

### Fixed

- Critical QA failures achieving 95% test coverage requirement
- Stop event schema validation failure
- Critical hook response formatting bug with JSON schema validation
- 4 upstream installation and CLI bugs
- DRY violation in error response handling
- Release skill registration (SKILL.md frontmatter)
- README documentation issues with config examples

## [1.0.0-alpha] - 2025-01-15

### Added

- Initial daemon implementation with Unix socket IPC
- Front controller pattern for handler dispatch
- Multi-project support via socket namespacing
- 14+ pre_tool_use handlers for safety, code quality, and workflow
- Handlers for all 10 Claude Code hook events
- YAML/JSON configuration system
- Plugin system for custom handlers
- Comprehensive test suite (95%+ coverage)
- QA tooling (ruff, mypy, black, bandit)
- Installation automation via install.py

### Performance

- Sub-millisecond response times after daemon warmup
- 20x faster than process spawn approach
- Lazy startup with auto-shutdown on idle

### Documentation

- README.md with installation and usage guide
- DAEMON.md with architecture details
- CLAUDE/ARCHITECTURE.md with design documentation
- CLAUDE/HANDLER_DEVELOPMENT.md with handler creation guide
