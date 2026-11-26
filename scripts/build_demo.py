"""Render the public workbench from its shipped map and the real subtitle tracks."""

import json
from pathlib import Path

from cutrelay.project import make_project, report_html, save_json
from cutrelay.tracks import read_tracks

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "docs/demo"


def build():
    mapping = json.loads((ASSETS / "change-map.json").read_text())
    tracks = read_tracks(
        [ASSETS / "en.srt", ASSETS / "es.srt"], [ASSETS / "notes.json"]
    )
    project = make_project(
        mapping,
        tracks,
        "Sintel · Dialogue recut",
        {"old": "demo/original.mp4", "new": "demo/recut.mp4"},
        "Sintel excerpts and adapted subtitles · © copyright Blender Foundation | durian.blender.org · CC BY 3.0",
        "https://durian.blender.org/sharing/",
    )
    save_json(ASSETS / "project.json", project)
    (ROOT / "docs/index.html").write_text(report_html(project), encoding="utf-8")
    return project


if __name__ == "__main__":
    build()
