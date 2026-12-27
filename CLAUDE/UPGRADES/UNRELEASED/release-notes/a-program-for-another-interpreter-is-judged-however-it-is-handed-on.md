# Callout: Two more ways to hand a program to another interpreter are judged again

**Plan**: 00672

**Audience**: everyone

v3.88.1 reads a quoted shell program with the regular expressions of its `grep`
calls left out, and still judges a program meant for another interpreter. It had
a known gap: a text that a here-string gives to a program which passes it on to
such an interpreter, and a text printed behind a keyword such as `if`, were
allowed, where v3.88.0 refused them. Both are judged again.
