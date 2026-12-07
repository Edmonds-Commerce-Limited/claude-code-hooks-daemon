## 11:54 · action · — — Task 2.3 merged: transcript reads stream

Task 2.3 merged in PR #431 (f9a05c6db). Transcript reads now stream line by line through `utils/transcript_stream.py`, which seven readers share. It splits only on `\n`, so a U+2028 inside a JSON string no longer splits a record.

Measured on a 105 MB transcript: the first spend read peaked at 10.4 MB, down from 322.7 MB.

The daemon restarted on main at 123 MiB RSS.

Task 1.2's results (PR #433) show that a `Stop` dominates a long session's time: about 3 s fixed, plus a part that grows with the transcript. They also show an RSS climb that Python-traced memory does not explain. Both are inputs to Task 2.2.

Follow-up from the #433 review: the profiler's final snapshot is written before the launch lock is released, which matters only when profiling is opted into. Move it after the cleanup when Task 2.2 touches shutdown.
