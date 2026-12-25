# Callout: gofmt may list a folder that holds a protected file

**Plan**: 00672
**Audience**: projects that set `write_protected_paths` and use Go

**`write_protected_paths` reads `gofmt` without `-w` as the reader it is** (issue #1124). `gofmt -l qa` was refused when `qa` held a protected file, though it only lists names.

Allowed are the flags `-l`, `-d`, `-s`, `-e` and `-r`. `gofmt -w`, any other flag, and a flag held in a shell variable are refused as before.
