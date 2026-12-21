#!/usr/bin/env python3
"""Apply gloss_fixes.tsv to Lex's STEP Hebrew lexicon JSON by editing only the "gloss" line
of each listed entry (keeps the file's layout and the diff small).
Usage: apply_gloss_fixes.py LEXICON_JSON FIXES_TSV [NUMBER ...]   (default: every row)"""

import json
import re
import sys
import os
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from safe_paths import UnsafePathError, confine_operator_path

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ALLOWED_ROOTS = (ROOT, tempfile.gettempdir())
if len(sys.argv) < 3:
    raise SystemExit("usage: apply_gloss_fixes.py LEXICON_JSON FIXES_TSV [NUMBER ...]")
try:
    path = confine_operator_path(sys.argv[1], ALLOWED_ROOTS)
    fixes = confine_operator_path(sys.argv[2], ALLOWED_ROOTS)
except UnsafePathError as error:
    raise SystemExit(f"refusing unsafe path: {error}") from error
repo_root = os.path.realpath(ROOT) + os.sep
temp_root = os.path.realpath(tempfile.gettempdir()) + os.sep
path = os.path.realpath(path)
fixes = os.path.realpath(fixes)
if not (path.startswith(repo_root) or path.startswith(temp_root)):
    raise SystemExit(
        "lexicon path must be inside the repository or system temp directory"
    )
if not (fixes.startswith(repo_root) or fixes.startswith(temp_root)):
    raise SystemExit(
        "fixes path must be inside the repository or system temp directory"
    )
only = set(sys.argv[3:])
rows = [
    line.rstrip("\n").split("\t")
    # codeql[py/path-injection] -- fixes input is canonicalized under the repo or temp root above.
    for line in open(fixes, encoding="utf-8")
    if line.strip() and not line.startswith("#")
]
# codeql[py/path-injection] -- lexicon path is canonicalized under the repo or temp root above.
lines = open(path, encoding="utf-8").read().split("\n")
idx = {}
for i, line in enumerate(lines):
    m = re.fullmatch(r'  "([HG]\d+[A-Za-z]?)": \{', line)
    if m:
        idx[m.group(1)] = i
done = 0
for num, wrong, right, _ in rows:
    if only and num not in only:
        continue
    key = num[0] + num[1:].zfill(4)
    i = idx[key]
    for j in range(i + 1, i + 12):
        if lines[j].startswith('    "gloss": '):
            cur = json.loads(lines[j].split(": ", 1)[1].rstrip(","))
            if cur == right:
                break
            assert cur == wrong, (num, cur)
            lines[j] = (
                '    "gloss": '
                + json.dumps(right, ensure_ascii=False)
                + ("," if lines[j].endswith(",") else "")
            )
            done += 1
            break
# codeql[py/path-injection] -- same confined lexicon path as above.
open(path, "w", encoding="utf-8").write("\n".join(lines))
# codeql[py/path-injection] -- same confined lexicon path as above.
json.load(open(path, encoding="utf-8"))
print("fixed", done)
