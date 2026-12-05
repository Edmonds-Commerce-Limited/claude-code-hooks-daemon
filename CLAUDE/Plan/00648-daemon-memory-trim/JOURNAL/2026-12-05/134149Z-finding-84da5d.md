## 13:41 · finding · — — Untraced RSS climb is tracemalloc overhead; Stop poll re-parse fixed

Task 2.2 unit (b): the untraced RSS climb and the Stop cost.

The RSS climb that tracemalloc could not see is tracemalloc's own trace table (about 14 of 22.7 MB over 1,500 replayed events) plus two capped structures filling (about 6-8 MB). Untraced, RSS plateaus at 116.3 MB from 2,000 to 5,000 events. Arena count (`MALLOC_ARENA_MAX=1`: +6.3 MB against +8.3 MB) and `malloc_trim(0)` (0.4 MB freed) change nothing, and the process had one thread, so no allocator change was made.

A Stop's fixed 3 s is the deliberate 30 x 0.1 s unflushed-turn poll; the replay's text-less synthetic records triggered it on every Stop. The transcript-linear part was that poll re-parsing the 1 MiB tail on each attempt. It now stats the file and parses only on change (2,000-request Stop: 0.8 s of growth down to 0.1 s). The replay script gained `--no-trace` and `--complete-turns`.

Not done, left for the other branch: the cache size caps and the `transcript_spend` idle eviction.
