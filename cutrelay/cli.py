"""Command line interface for mapping two cuts and reconforming their tracks."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import __version__
from .project import checked_map, make_project, save_json, write_project
from .tracks import read_tracks


def _track_args(parser):
    parser.add_argument(
        "--track",
        action="append",
        type=Path,
        default=[],
        metavar="SUBTITLES.srt",
        help="Old-cut UTF-8 SubRip file. Repeat for additional languages.",
    )
    parser.add_argument(
        "--notes",
        action="append",
        type=Path,
        default=[],
        metavar="NOTES.json",
        help="Old-cut timecoded notes. Repeat for additional departments.",
    )
    parser.add_argument(
        "--title",
        default="Picture revision",
        help="Project name shown in the review workbench.",
    )
    parser.add_argument(
        "--fail-on-review",
        action="store_true",
        help="Write all outputs, then exit 3 if an item needs review.",
    )
    parser.add_argument(
        "-o", "--out", required=True, type=Path, help="New output directory."
    )


def _video_args(parser):
    parser.add_argument("old", type=Path, help="The original picture cut.")
    parser.add_argument("new", type=Path, help="The revised picture cut.")
    parser.add_argument(
        "--check-audio",
        action="store_true",
        help="Also compare sound in matching picture spans and flag subtitle placements for review.",
    )
    parser.add_argument(
        "--fps",
        default=4,
        type=int,
        choices=[1, 2, 4, 5, 8],
        help="Visual samples per second. Default 4.",
    )


def parser():
    root = argparse.ArgumentParser(
        prog="cutrelay",
        description="Move subtitles and review notes between two picture edits.",
    )
    root.add_argument("--version", action="version", version=f"CutRelay {__version__}")
    sub = root.add_subparsers(dest="command", required=True)
    compare = sub.add_parser(
        "compare", help="Match two videos and build an offline review workbench."
    )
    _video_args(compare)
    _track_args(compare)
    compare.add_argument(
        "--include-media",
        action="store_true",
        help="Copy both source videos into the workbench so it can travel as a folder.",
    )
    mapping = sub.add_parser(
        "map", help="Build a reusable visual change map from two videos."
    )
    _video_args(mapping)
    mapping.add_argument(
        "-o", "--out", required=True, type=Path, help="New JSON map file."
    )
    conform = sub.add_parser(
        "conform", help="Apply an existing change map to additional tracks."
    )
    conform.add_argument("map_file", type=Path, help="A cutrelay.map.v1 JSON file.")
    _track_args(conform)
    apply = sub.add_parser(
        "apply",
        help="Deliver all tracks using decisions saved from the review workbench.",
    )
    apply.add_argument(
        "project_file", type=Path, help="project.json from the original handoff."
    )
    apply.add_argument(
        "decisions_file",
        type=Path,
        help="Decision packet downloaded from that workbench.",
    )
    apply.add_argument(
        "-o", "--out", required=True, type=Path, help="New delivery directory."
    )
    apply.add_argument(
        "--fail-on-review",
        action="store_true",
        help="Exit 3 if any item is still unresolved.",
    )
    return root


def _stamp(path):
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


def _sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sample_sha256(path, size):
    # The review UI can cheaply identify a multi-gigabyte master by reading
    # three slices. The full-file digest is also retained for exact verification.
    last = max(0, size - 65536)
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for offset in sorted({0, last // 2, last}):
            stream.seek(offset)
            digest.update(stream.read(65536))
    return digest.hexdigest()


def match_paths(old, new, fps, check_sound=False):
    # Loading the map/conform pathway does not import NumPy or invoke FFmpeg.
    from .matcher import analyze_videos

    paths = [p.resolve(strict=True) for p in (old, new)]
    if not all(p.is_file() for p in paths):
        raise ValueError("Give CutRelay two local video files.")
    stamps = [_stamp(p) for p in paths]
    result = analyze_videos(*paths, sample_fps=fps)
    if check_sound:
        from .audio import check_audio

        result["audio"] = check_audio(*paths, result)
        if result["audio"]["status"] != "compared":
            raise ValueError(
                "Audio comparison unavailable: "
                + result["audio"].get("reason", "check both soundtracks.")
            )
    for part, path, stamp in zip(("old", "new"), paths, stamps):
        result[part]["sha256"] = _sha256(path)
        result[part]["size_bytes"] = stamp[0]
        result[part]["sample_sha256"] = _sample_sha256(path, stamp[0])
        if stamp != _stamp(path):
            raise ValueError(
                f"{path.name} changed while matching. Run again with a finished render."
            )
    return checked_map(result)


def _new_output(path):
    if path.exists() or path.is_symlink():
        raise ValueError(
            f"The output already exists: {path}. Choose a new destination."
        )
    path.parent.mkdir(parents=True, exist_ok=True)


def _copy_media(old, new, directory, mapping):
    media = {}
    for side, path in (("old", old), ("new", new)):
        suffix = path.suffix.lower()
        if not suffix[1:].isalnum():
            suffix = ".video"
        dest = directory / (side + suffix)
        shutil.copyfile(path, dest)
        if _sha256(dest) != mapping[side]["sha256"]:
            raise ValueError(f"{path.name} changed while copying the review media.")
        media[side] = dest.name
    return media


def run(args):
    out = args.out.absolute()
    _new_output(out)
    if args.command == "apply":
        from .decisions import apply_decisions

        project = json.loads(args.project_file.read_text(encoding="utf-8-sig"))
        packet = json.loads(args.decisions_file.read_text(encoding="utf-8-sig"))
        with tempfile.TemporaryDirectory(prefix=".cutrelay-", dir=out.parent) as tmp:
            staged = Path(tmp) / "delivery"
            staged.mkdir()
            counts = apply_decisions(project, packet, staged)
            _new_output(out)
            staged.rename(out)
        print(
            f"{counts['exported']} delivered, {counts['omitted']} omitted, {counts['unresolved']} unresolved. {out}"
        )
        return 3 if args.fail_on_review and counts["unresolved"] else 0
    tracks = read_tracks(args.track, args.notes) if args.command != "map" else []
    if args.command == "conform":
        mapping = checked_map(json.loads(args.map_file.read_text(encoding="utf-8-sig")))
    else:
        mapping = match_paths(args.old, args.new, args.fps, args.check_audio)

    # Build beside the destination, so an interrupted export cannot leave a
    # half-populated workbench. Publish only when all outputs are ready.
    with tempfile.TemporaryDirectory(prefix=".cutrelay-", dir=out.parent) as tmp:
        if args.command == "map":
            staged = Path(tmp) / "map.json"
            save_json(staged, mapping)
            os.link(staged, out)
            print(f"{len(mapping['segments'])} matched spans. Map: {out}")
            return 0
        staged = Path(tmp) / "project"
        staged.mkdir()
        media = (
            _copy_media(args.old, args.new, staged, mapping)
            if getattr(args, "include_media", False)
            else None
        )
        project = make_project(mapping, tracks, args.title, media)
        counts = write_project(staged, project)
        _new_output(out)
        staged.rename(out)
    unresolved = sum(counts.values()) - counts["mapped"]
    print(
        f"{counts['mapped']} automatically placed, {unresolved} for review "
        f"({counts['ambiguous']} multiple placements, {counts['crossing']} crossing a boundary, "
        f"{counts['unmatched']} without a picture match, {counts['audio_changed']} with changed audio)."
    )
    print(f"Open {out / 'review.html'}")
    return 3 if args.fail_on_review and unresolved else 0


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        return run(args)
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"cutrelay: {exc}", file=sys.stderr)
        return 2
