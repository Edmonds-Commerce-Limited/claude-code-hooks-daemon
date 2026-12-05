# Callout: the scratch inventory refresh now runs in a short-lived child process

**Plan**: 00648
**Audience**: operators

The cached scratch inventory used to be rebuilt in a thread inside the daemon.
On a large scratch tree that took 73 to 85 seconds, peaked at about 131 MB of
extra memory and left 26 to 30 MB of allocator high-water in the daemon for
good. The refresh now runs as a separate `scratch-inventory-refresh` process
that exits when it is done, so all of that memory goes back to the operating
system. Only one refresh runs at a time, and a failed one leaves the cached
file unchanged. Nothing to configure.
