"""Acceptance floor on the development fixture, allowing platform decode variation."""

import json
import sys
from pathlib import Path

data = json.loads(Path(sys.argv[1]).read_text())
for name in ("en.srt", "es.srt"):
    track = data["tracks"][name]
    if track["incorrect_automatic"] != 0 or track["correct_automatic"] < 4:
        raise SystemExit(f"Caption placement regression in {name}: {track}")
print("Independent edit-list check passed for both translation tracks.")
