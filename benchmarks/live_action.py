#!/usr/bin/env python3
"""Evaluate a frozen visual matcher on a locally rendered Tears of Steel recut.

Run with an installed CutRelay: python benchmarks/live_action.py --work /tmp/cutrelay-live
Downloads the 372 MB original into the work directory unless --source is given.
The renderer removes audio. Analysis receives only the two rendered picture files.
Source and benchmark renders are not distributed with this repository.
"""

import argparse
from collections import Counter
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
from urllib.request import urlopen

from cutrelay.matcher import analyze_videos
from cutrelay.project import make_project


URL = "https://download.blender.org/demo/movies/ToS/tears_of_steel_720p.mov"
SHA256 = "efa9062d9cdb7a338e40ad530dfdf234806743f29ae6a1a136b97ece4e588e8f"
FPS = 24
EXCERPT_START = 205
INSERT_START = 345
OLD_FRAMES = 72 * FPS
# Start frame in the original excerpt, frame count in the target. The insert
# comes from a different part of the same film to retain its cinematography.
EDITS = [(421, 347), (36, 289), (None, 103), (1096, 331), (1574, 146), (481, 167)]


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def video_info(path):
    output = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=nb_frames,avg_frame_rate,time_base,width,height",
            "-of",
            "json",
            str(path),
        ]
    )
    return json.loads(output)["streams"][0]


def render(work, source):
    old, target = work / "original.mp4", work / "recut.mp4"
    base = ["ffmpeg", "-nostdin", "-v", "error", "-y"]
    encode = ["-an", "-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p"]
    subprocess.run(
        base
        + [
            "-ss",
            str(EXCERPT_START),
            "-i",
            str(source),
            "-map",
            "0:v:0",
            "-frames:v",
            str(OLD_FRAMES),
            "-vf",
            "scale=640:-2,setsar=1",
            *encode,
            "-crf",
            "19",
            str(old),
        ],
        check=True,
    )
    filters = []
    for i, (start, length) in enumerate(EDITS):
        stream, lo = ("1:v", 0) if start is None else ("0:v", start)
        filters.append(
            f"[{stream}]trim=start_frame={lo}:end_frame={lo + length},"
            f"setpts=PTS-STARTPTS,scale=384:-2,setsar=1[v{i}]"
        )
    filters.append(
        "".join(f"[v{i}]" for i in range(len(EDITS)))
        + f"concat=n={len(EDITS)}:v=1:a=0[v]"
    )
    subprocess.run(
        base
        + [
            "-i",
            str(old),
            "-ss",
            str(INSERT_START),
            "-t",
            "6",
            "-i",
            str(source),
            "-filter_complex",
            ";".join(filters),
            "-map",
            "[v]",
            *encode,
            "-crf",
            "28",
            str(target),
        ],
        check=True,
    )
    return old, target


def ms(frames):
    return Fraction(frames) * 1000 / FPS


def ground_truth():
    dest, spans = 0, []
    for start, count in EDITS:
        if start is not None:
            spans.append((ms(start), ms(start + count), ms(dest - start)))
        dest += count
    return spans


def score_picture(mapping):
    counts, mistakes = Counter(), []
    spans = ground_truth()
    for f in range(sum(length for _, length in EDITS)):
        t = ms(Fraction(2 * f + 1, 2))
        real = next((t - d for lo, hi, d in spans if lo + d <= t < hi + d), None)
        candidates = {
            t + s["old_start_ms"] - s["new_start_ms"]
            for s in mapping["segments"]
            if s["new_start_ms"] <= t < s["new_end_ms"]
        }
        if real is None:
            counts["insert_mapped" if candidates else "insert_abstained"] += 1
        elif not candidates:
            counts["retained_abstained"] += 1
        elif len(candidates) != 1:
            counts["retained_ambiguous"] += 1
        else:
            estimate = next(iter(candidates))
            error = abs(estimate - real)
            key = (
                "le_125ms"
                if error <= 125
                else "125_to_250ms"
                if error <= 250
                else "over_250ms"
            )
            counts["retained_unique_" + key] += 1
            if error > 250:
                mistakes.append(
                    {
                        "target_frame": f,
                        "expected_source_ms": round(float(real), 3),
                        "predicted_source_ms": round(float(estimate), 3),
                    }
                )
    keys = [
        "retained_unique_le_125ms",
        "retained_unique_125_to_250ms",
        "retained_unique_over_250ms",
        "retained_ambiguous",
        "retained_abstained",
        "insert_mapped",
        "insert_abstained",
    ]
    return {k: counts[k] for k in keys}, mistakes


def score_notes(mapping):
    # Predetermined 750ms notes every two seconds, independent of scene boundaries.
    items = [
        {"id": str(i), "text": f"Review {i}", "start_ms": i, "end_ms": i + 750}
        for i in range(1000, 72000, 2000)
    ]
    track = {"name": "synthetic-notes.json", "kind": "notes", "items": items}
    reviewed = make_project(mapping, [track], "Live-action benchmark")["tracks"][0][
        "items"
    ]
    spans, rows = ground_truth(), []
    for item in reviewed:
        a, b = item["start_ms"], item["end_ms"]
        complete = {d for lo, hi, d in spans if lo <= a and b <= hi}
        partial = {d for lo, hi, d in spans if lo < b and a < hi} - complete
        eligible = len(complete) == 1 and not partial
        ok = None
        if item["status"] == "mapped":
            projected = item["candidates"][0]["start_ms"]
            ok = eligible and abs(projected - a - next(iter(complete))) <= 125
        rows.append(
            {
                "start_ms": a,
                "eligible": eligible,
                "status": item["status"],
                "automatic_correct_125ms": ok,
            }
        )
    return {
        "total": len(rows),
        "eligible": sum(row["eligible"] for row in rows),
        "correct_automatic_125ms": sum(
            row["automatic_correct_125ms"] is True for row in rows
        ),
        "incorrect_automatic_125ms": sum(
            row["automatic_correct_125ms"] is False for row in rows
        ),
        "sent_to_review": sum(row["status"] != "mapped" for row in rows),
        "notes": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--source", type=Path, help="Already downloaded official MOV")
    args = parser.parse_args()
    args.work.mkdir(parents=True, exist_ok=True)
    source = args.source or args.work / "tears_of_steel_720p.mov"
    if args.source is None and not source.exists():
        temporary = source.with_suffix(".download")
        with urlopen(URL, timeout=120) as src, temporary.open("wb") as dst:
            shutil.copyfileobj(src, dst)
        if digest(temporary) != SHA256:
            raise SystemExit("Download SHA-256 mismatch")
        temporary.replace(source)
    if digest(source) != SHA256:
        raise SystemExit("Source SHA-256 mismatch")
    info = video_info(source)
    if info["avg_frame_rate"] != "24/1":
        raise SystemExit("Source timebase does not match the edit list")
    old, new = render(args.work, source)
    if int(video_info(old)["nb_frames"]) != OLD_FRAMES or int(
        video_info(new)["nb_frames"]
    ) != sum(n for _, n in EDITS):
        raise SystemExit("Render differs from expected frame count")
    mapping = analyze_videos(old, new, sample_fps=4)
    picture, wrong = score_picture(mapping)
    (args.work / "picture.json").write_text(json.dumps(mapping, indent=2) + "\n")
    result = {
        "source": {
            "title": "Tears of Steel",
            "credit": "(CC) Blender Foundation | mango.blender.org",
            "license": "Creative Commons Attribution 3.0",
            "license_source": "https://mango.blender.org/about/",
            "download_page": "https://mango.blender.org/download/",
            "url": URL,
            "sha256": SHA256,
            "video_stream": info,
        },
        "ffmpeg": subprocess.check_output(["ffmpeg", "-version"])
        .decode()
        .splitlines()[0],
        "matcher_sha256": digest(
            Path(__file__).resolve().parents[1] / "cutrelay/matcher.py"
        ),
        "excerpt_start_s": EXCERPT_START,
        "excerpt_frames": OLD_FRAMES,
        "insert_start_s": INSERT_START,
        "edits_old_start_and_frame_count": EDITS,
        "sample_fps": 4,
        "target_frames": sum(n for _, n in EDITS),
        "picture_frame_centers": picture,
        "wrong_unique_over_250ms": wrong,
        "synthetic_notes": score_notes(mapping),
        "limits": "One 72s excerpt of a live-action/VFX film, transformed by hard cuts, resolution change and recompression. Each target frame center has one vote; wrong timings and abstentions are included. The notes are synthetic.",
    }
    content = json.dumps(result, indent=2) + "\n"
    (args.work / "live-action-results.json").write_text(content)
    print(json.dumps(picture, sort_keys=True))
    print(
        json.dumps({k: v for k, v in result["synthetic_notes"].items() if k != "notes"})
    )


if __name__ == "__main__":
    main()
