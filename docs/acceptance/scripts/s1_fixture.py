"""S1 pilot Linux acceptance: build ONE new disposable test folder with the minimum fixture.

Usage: python s1_fixture.py SOURCE_DIR DECK NEW_DIR MANIFEST_JSON [--omit NAME]

Copies only DECK and the files its *INCLUDE cards name (by file name, followed through included files) from
SOURCE_DIR into NEW_DIR. NEW_DIR must not exist (it is created; an existing folder is never reused, cleared or
overwritten). SOURCE_DIR is only read. --omit NAME leaves one named include out (the missing-include case).
The manifest (SHA-256 of every source file read) is written to MANIFEST_JSON, which must not exist.
Exit 0 = fixture ready; 2 = a problem (nothing is deleted).
"""
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

from champion.specialists.pydyna.include_paths import includes  # read-only *INCLUDE parser of F9/F10

args = sys.argv[1:]
omit = None
if "--omit" in args:
    i = args.index("--omit")
    omit = args[i + 1]
    del args[i:i + 2]
if len(args) != 4:
    sys.exit(__doc__)
source, deck, dest, manifest = Path(args[0]).resolve(), args[1], Path(args[2]), Path(args[3])
if dest.exists() or dest.is_symlink() or manifest.exists():
    sys.exit(f"STOP: {dest} or {manifest} already exists; use a new name (nothing was changed)")
if Path(deck).name != deck or not (source / deck).is_file():
    sys.exit(f"STOP: {deck} is not a file name in {source}")

sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
wanted, seen, absent, names = [deck], set(), [], []
while wanted:
    name = wanted.pop(0)
    if name in seen:
        continue
    seen.add(name)
    for inc in includes((source / name).read_bytes()):
        base = Path(inc.name.replace("\\", "/")).name
        names.append(base)
        if base in seen or base in wanted:
            continue
        if (source / base).is_file():
            wanted.append(base)
        else:
            absent.append(base)
if omit is not None and omit not in seen:
    sys.exit(f"STOP: --omit {omit} is not an include of {deck} found in {source}: {sorted(seen - {deck})}")
if absent:
    sys.exit(f"STOP: include(s) not in {source}: {sorted(set(absent))} (the present case needs them; "
             "nothing was changed)")
os.mkdir(dest)                                          # fails if it appeared meanwhile: never reuse a folder
record = {"source": str(source), "dest": str(dest.resolve()), "deck": deck, "omitted": omit, "files": {}}
for name in sorted(seen):
    record["files"][name] = sha(source / name)
    if name != omit:
        shutil.copy2(source / name, dest / name)
        assert sha(dest / name) == record["files"][name]
with open(manifest, "x") as out:
    json.dump(record, out, indent=1)
print(f"fixture {dest}: {len(seen) - (omit is not None)} file(s) copied "
      f"({', '.join(n for n in sorted(seen) if n != omit)}); omitted: {omit}")
