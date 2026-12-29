## 14:39 · finding · — — Units of v3.88.14: what was seen red, what is a pin, and what the measurements say

Units of v3.88.14: what was seen red, what is a pin, and what the measurements say. All runs are local, one process on one shared machine, with bash 5.2.37. The full run is the CI of the release pull request.

**Scripts that cannot be read in full are judged by the names in them.** Red on the old code, green on the new: 110 rows. The red shows only that the rows fail without the change.

- Twelve rows are pins, they pass before and after. In `test_secret_file_guard_names_in_an_unread_script.py`: "cat" and "input redirect" of `test_a_read_by_name_is_refused`, "a comment", "a printed text" and "compared as a whole name" of `test_what_the_full_judgement_refuses_is_refused`, each as Write and as Edit, are refused before the change by the plain words of the script; "a brace group", Write and Edit, by the words of its brace expansion.
- Plants, one line of code out each, with their red rows: index-look 12, every-language 1, no-second-look 62, file-test-judged 4, deadline-inside 6, moved-line 2, all-words 5, mode-stays 36.
- Every existing file of the guard's rows was compared, by a plug-in for that one run, before and after a give-up: 13 files, no row where the second look refuses what the full judgement allows.
- Added wait on a Write whose full judgement runs into its limit, second look alone and whole call: 2 KB 0.02 s and 0.04 s; 20 KB 0.17 and 0.40; 100 KB 0.84 to 0.93 and 1.84; 400 KB 3.48 to 3.49 and 5.00, the time limit. Load 3 to 6.

**Scripts with an escaped character in an expansion are judged in full.** Red before the change: 288 rows of the reader and 30 of the guard. The 41 rows of the reader on any other operator and on what is not certain are pins. Green 396 rows.

- Pins of `test_a_read_of_a_protected_file_is_refused` in `test_secret_file_guard_script_with_an_escape.py`: every row but "quoted in part" and "escaped". The two on a star and the two on a star in a variable, each Write and Edit, are refused before the change by the words without their quotes; the others by the plain words.
- The first plant, a step one character too short, turned 164 rows red where 188 were predicted. The prediction was wrong: 24 rows pass under that plant as well, since it cannot reach them: shown for one form by a trace, for the other eleven by the same lines of the reader, by reading. A step one character too long turns all 24 red. The plant ran a second time with 164, a number fitted to the first run, not a prediction.
- The other two plants, as predicted: a step one character too long 193, the list opened for every operator 36.
- 42 further rows were red on the code without the step and are held by neither plant on its length. That was found by a model of the loop; the two runs bear it out. No plant of this unit shows them. A known limit: for these 42 rows a step of one, two or three characters gives the same result, so none of them can tell the three apart. They hold that the character is read, not how far the step goes.

**An edit of a script that only its first line makes one (#1258).** 18 of 147 rows were red, 129 are pins. "star in a variable" with a file ending, and as a Write without one, is refused before the change by the words with their option values. Green 147. Plants, as predicted: the edited file not asked 18, the second look not asking it 1, the file as it stood before the edit 1. In the unit of #1258 the script of the run first counted 19 for 18 red rows: it took a line of the output for a row. That line is the guard's own log line about a judgement that a row makes fail on purpose. No plant for two places, by reading only: which kind of text the new lines are, and whether comments are taken out of them. Such an edit can now also get the note that a script was not judged in full.

**A long last entry and the stop check (#948).** Red 11 of 21 before the change, green 21. Plants, as predicted: no limit on the search 1, blocks that do not overlap 6, only one block 11, the first of two versions counts 1, a quoted version counts 1. The search for the client's version when none is found, median and worst of 20: 64 KB 0.0002 to 0.0003 s and 0.0004 s; 1 MB 0.0026 to 0.0041 s and 0.0043 s; 5 MB, of which the last 4 MB are searched, 0.010 to 0.016 s and 0.016 s. The lower figure is one long entry, the higher one entries full of quoted versions. Load 7.

**The names in the project's own config.** Red 1 of 4 before the change: three handlers that no longer exist. Green 4. Plants, as predicted: the comparison turned round 4, one entry put back 1.

**The config review and sections that are off (#1275).** Two of its rows failed before the change only because a field was missing: they are no proof. `test_a_handler_that_is_off_and_waits_as_well_needs_two_things` is a pin: it passes before and after. Two limits: a switch one level lower, the qa part of a section or a mode set to off, is not looked at; the own switch of plan_close_approval is not named.

**The plan archives (#1276).** The row that an archive folder which is not made is told, is proven by a plant, not seen red first. **The long transcript (#1277).** Its third plant turns only a pin.

**The notice that the contract audit is old (#1271).** The owner's word of 29 December is that the notice shall not reach normal seats; the ruling built on it is that it goes to the daemon's own repository only, whatever the version. One plant gave ten red rows where nine were named; the weak rows were put right and both plants, 9 and 4, are as named.

**A marker line of a merge conflict (#1283).** The sentence that it opens nothing promised more than the rows show. It is replaced by: a quoted text below a marker line of a merge conflict is read as without that line. Red 16 of 64; the 12 rows of the helper are proven by plants (16, 6, 11, 6, 2), not seen red first. Those runs held two more rows, a read that is refused before and after. They go in with Task 4.57, so the files hold 62 and 74.

**Quotes that an Edit puts right (#1284).** Red 6 of 22, green 26 rows, plants 5, 15 and 2.

**The history.** Finished repairs were copied onto the release line ahead of unfinished ones. The local runs were made on the line they were copied from; both lines have the same source tree, byte for byte. The originals come in with a later merge, so the history will hold some changes twice.
