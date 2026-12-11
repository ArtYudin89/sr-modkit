# RSON graph and SCR comparison

These are our own routines from `ArtYudin89/sr-lab`, revision
`49532303eb63afeb55d513a4d54948e278fc7eb1`, distributed here under the
GPL-3.0-or-later license of sr-modkit (see the repository's `LICENSE`).
No krlint, krsyntax or game source code is included.

`lexer.py` and `rsongraph.py` are copied unchanged. `source.py` contains only
the in-memory Unit/Script representation and graph helpers; file loading,
machine configuration and game discovery are omitted. `rsonscr.py` retains
the comparison but requires a caller-supplied parsed SCR. `checks.py` contains
only the misaligned UTF-16 detection used by the comparison.

The original file hashes are recorded in `_vendored.json`. No dependency on
an installed sr-lab or its working directory is required. The existing
sr-modkit decompiler setting supplies the SCR reader.

Comparison checks normalized code statements and their multiplicity. It
ignores string literal values and CT numbering and does not prove equality
of non-code data or instruction order. Unreadable SCR files produce a
warning; they are never reported as equal. Reader losses are checked against
raw UTF-16 strings following the original comparison algorithm.
