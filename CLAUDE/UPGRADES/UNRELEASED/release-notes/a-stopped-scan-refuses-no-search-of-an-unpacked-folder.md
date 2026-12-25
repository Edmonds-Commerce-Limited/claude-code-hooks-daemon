# Callout: A stopped scan refuses no search of an unpacked folder

**Plan**: 00672

**Audience**: client projects

**In a very large project, a search in a folder whose name is computed now runs with a warning (issue #994).** The quarantine guard looks for links in the whole project and stops at a limit. Its second check, of the paths written in the command, stopped at the same limit and took that for a finding. So a command such as `tar xzf pkg.tgz -C "$d" && grep -rn needle "$d/package"` was refused. A path to a quarantined file written in the command, or a folder known to hold one, is still refused.
