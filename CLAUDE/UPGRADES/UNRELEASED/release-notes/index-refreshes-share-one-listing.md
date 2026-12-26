# Callout: The daemon's background listings and clean-up take less of a busy machine

**Plan**: 00672

**Audience**: everyone

The daemon keeps an index of the protected files for each guard that needs one, and rebuilds each in the background every ten minutes. Those rebuilds fell due together, and every one of them walked all ignored files of the checkout. They now run one after the other and share the listings that are the same for all of them, so refreshes that are due at the same time read that much less from disk. Until its rebuild is done a guard uses the index it has, as before. The first index after a daemon start does not wait for a refresh.

The daemon log says how long each build took, how many files it found and for how many patterns.

Three more changes for a machine with many checkouts:

- The git processes of an index refresh and of the scratch clean-up run at low priority (`nice`). A refresh that follows a failed one runs at normal priority.
- The clean-up that a prompt starts in the background begins somewhere within 20 seconds, so checkouts prompted at the same moment do not all start at once.
- The log says when the scratch clean-up started, how long it took and how many entries it removed, also when that is none.

Nothing to do.
