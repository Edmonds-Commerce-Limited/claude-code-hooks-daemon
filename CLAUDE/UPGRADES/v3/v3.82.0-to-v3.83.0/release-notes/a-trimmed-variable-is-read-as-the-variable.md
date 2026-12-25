# Callout: a trimmed variable in a script no longer brings a warning in a project with many links

**Plan**: 00672
**Audience**: client projects

**A script that only trims a variable, such as `name=${path##*/}` or `"${file%.md}"`, is judged as if it used the variable itself.** In a project with more than 512 folders that hold symbolic links, the secret guard read what is left of such a word as "any name" and warned that a word after a change of directory could not be placed.

**Still judged:** a default or a replacement (`${path:-other/file}`, `${path/a/b}`), a path after the variable, and an ending that spells a protected name. In the first call after a daemon start, before the names of the links are known, any word after a computed change of directory can still bring that warning.
