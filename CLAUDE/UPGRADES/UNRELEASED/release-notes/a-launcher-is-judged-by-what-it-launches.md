# Callout: A launcher is judged by what it launches

**Plan**: 00672

**Audience**: client projects

**A script that `uv run`, `npx`, `poetry run` and similar launchers start is now noticed when it is handed a folder with a quarantined file (issue #935).** A script reads what it wants, and the guard cannot see what. It said so for `python tool.py reports/`, but not for `uv run tool.py reports/`, `awk -f prog.awk`, `make -C reports`, `tsx` or `ts-node`.

The answer is a warning, not a refusal, and only when the folder holds such a file. Tools that are named rather than given as a file, for example `uv run pytest`, stay unjudged, as they are without the launcher.

This concerns projects that use `quarantine_artefact_read_guard`.
