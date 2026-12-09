# Callout: secret_file_guard denies a script it could not finish scanning

**Plan**: 00474
**Audience**: everyone

A `Write` or `Edit` of a script whose scan stopped early (the 5 s scan deadline passed, a size limit was reached, text could not be read, or the scan failed internally) was ALLOWED with a "could NOT fully judge" advisory. Nothing judges a script's content again when it runs, so on a busy host a longer script got no check at all. Such a write is now denied as `R-SECRET-SCRIPT-AUTHOR`. The message names what stopped the scan and says what to do: split the script, run its commands directly with Bash, or retry once the host is less busy. Bash commands are unchanged (GitHub #516).
