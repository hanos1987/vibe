#!/usr/bin/env python3
"""Every function, constant and global of the compiler is named somewhere besides its definition.

  python3 compiler/tests/dead_names.py [compiler folder]

Reads compiler/*.vibe, leaves out comments, and prints each name that only its definition holds;
exit 1 if there is one. A name that only itself calls is not found. Stdlib only.
"""
import collections
import glob
import os
import re
import sys

folder = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# a string, a character literal (`x or `\x) or a comment: only the comment goes
TOKEN = re.compile(r'("(?:\\.|[^"\\])*"|`\\?.)|;.*')
code = {}
for path in sorted(glob.glob(os.path.join(folder, "*.vibe"))):
    with open(path) as fh:
        code[path] = "\n".join(TOKEN.sub(lambda m: m.group(1) or "", line) for line in fh.read().split("\n"))
if not code:
    sys.exit("dead_names: no .vibe files in " + folder)
words = collections.Counter(w for text in code.values() for w in re.findall(r"\w+", text))
dead = [(os.path.basename(path), m.group(1)) for path, text in code.items()
        for m in re.finditer(r"^(?:@|\$\$|\$~?) (\w+)", text, re.M) if words[m.group(1)] == 1]
for path, name in dead:
    print("%s: %s is never used" % (path, name))
print("%d files, %d unused names" % (len(code), len(dead)))
sys.exit(1 if dead else 0)
