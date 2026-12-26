# Callout: Refreshes of the protected-file index no longer run side by side

**Plan**: 00672

**Audience**: everyone

The daemon keeps an index of the protected files for each guard that needs one, and rebuilds each in the background every ten minutes. Those rebuilds fell due together, and every one of them walked all ignored files of the checkout. They now run one after the other and share the listings that are the same for all of them, so refreshes that are due at the same time read that much less from disk. Until its rebuild is done a guard uses the index it has, as before. The first index after a daemon start does not wait for a refresh.

The daemon log says how long each build took, how many files it found and for how many patterns.
