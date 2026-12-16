# Nested headless session: excerpt

The full `--output-format stream-json` capture is 5 JSON lines (`system/init`, `system/hook_started`,
`system/hook_response`, an assistant error, `result/success`). It carries real session UUIDs, so only the fields
that matter are kept here:

```text
"claude_code_version":"2.1.346"
"permissionMode":"bypassPermissions"
"hook_name":"SessionStart:startup"
"error":"authentication_failed"
"text":"Not logged in · Please run /login"
"is_error":true
"result":"Not logged in · Please run /login"
```

Only the fixture's SessionStart hook ran; there was no model turn, so no Agent dispatch.
