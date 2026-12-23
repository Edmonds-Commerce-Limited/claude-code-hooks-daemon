Origin: worktree s2-accept, ignored scratch file rewalk/scripts/fakebin/gh

```sh
#!/bin/sh
# Stand-in for gh in the throwaway probe: prints FAKE_GH_OUT (default: no open pull requests).
echo "$*" >> "${FAKE_GH_LOG:-/dev/stderr}"
if [ -n "${FAKE_GH_OUT_FILE:-}" ]; then
  cat "$FAKE_GH_OUT_FILE"
else
  echo '[]'
fi

```
