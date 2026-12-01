#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
DEMO=$(mktemp -d)
trap 'rm -rf "$DEMO"' EXIT
git -C "$DEMO" init -q
git -C "$DEMO" config user.name Demo
git -C "$DEMO" config user.email demo@example.invalid
mkdir -p "$DEMO/src"
printf 'old value\n' > "$DEMO/src/login.py"
git -C "$DEMO" add src/login.py
git -C "$DEMO" commit -qm "checkpoint: add initial file"
printf 'def add_google_login():\n    return True\n' > "$DEMO/src/login.py"
git -C "$DEMO" add src/login.py
cd "$DEMO"
PYTHONPATH="$ROOT" python3 - "$DEMO/.git/COMMIT_EDITMSG" <<'PY'
import sys
from whackiest.classifier import suggestion, staged_text
subject, comments = suggestion(staged_text())
open(sys.argv[1], "w", encoding="utf-8").write(subject + "\n\n" + comments + "\n")
print("Suggested commit subject:")
print(subject)
print("\nEdit this subject in Git's commit editor before approving.")
PY
