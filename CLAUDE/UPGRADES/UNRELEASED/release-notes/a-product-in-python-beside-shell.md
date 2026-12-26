# Callout: A product in Python code inside a shell script is no file pattern

**Plan**: 00672

**Audience**: everyone

A shell script that carries Python was refused as soon as a line multiplied with spaces (`total = count * size`), unless the program stood alone in the plainest form. `secret_file_guard` now reads the star as Python's operator wherever the text is evident Python code: in a here-document with or without quotes, in `python3 -c` inside `"$(…)"` or before `||`, in a variable, or written to a file (#1194).

**Still judged:** a statement that is only an expression (`cat * notes`), which a shell could run, a star in a Python string, and what the shell itself expands inside such a text. Nothing to do.
