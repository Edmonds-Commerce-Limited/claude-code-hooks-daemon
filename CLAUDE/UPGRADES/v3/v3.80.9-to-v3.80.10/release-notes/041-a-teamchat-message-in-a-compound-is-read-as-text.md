# Callout: a teamchat message in a compound command is read as text

**Plan**: none (GitHub #970)
**Audience**: operators

`secret_file_guard` refused a teamchat message posted after another command, for example `git commit -F msg.txt && teamchat say --to <member> <<'EOF'`, when the message body held a glob that matches a protected file name. The same message sent on its own was already allowed.

- **A message-verb stage is text inside a compound.** A `teamchat` stage that uses a message verb (`say`, `reply`, `report`, `thread`, `ask-human`, `close`, `retitle`), plain words and the known flags only posts its stdin, so a glob in the heredoc body or in a piped `printf` is no longer read as a path.
- **A stage that reads a file is still judged.** `teamchat run` and any other verb, an unknown flag such as `--file`, a stdin or file redirect, and an unquoted heredoc keep the body judged as before.
