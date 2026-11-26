#!/usr/bin/env python3
"""Build and score a fixed off-grid delivery from the included 24 fps Sintel excerpt.

From an installed checkout: python benchmarks/offgrid.py --work /tmp/cutrelay-offgrid
The rendering recipe is used only to create the inputs and score the results.
Neither analyzer receives the recipe or the provenance of an individual frame.
"""

import argparse
from collections import Counter
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import subprocess

from cutrelay.audio import check_audio
from cutrelay.matcher import analyze_videos


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "docs/demo/original.mp4"
SOURCE_SHA = "7d23b55ad13efb43a1065da05af0db4c9b1e6c3c70115f0a1a586b5da32f9d5f"
FPS = 24
# Old start frame and frame count, in destination order. None is a new insert.
EDITS = [(293, 228), (1010, 169), (None, 77), (63, 192), (706, 190), (293, 134)]
# Replace the soundtrack at two retained placements, 4 seconds apiece.
REPLACE = [(57, 153), (691, 787)]


def command(*args):
    return subprocess.check_output([str(arg) for arg in args], stderr=None)


def ffmpeg(*args):
    return command("ffmpeg", "-nostdin", "-v", "error", "-y", *args)


def render(work):
    master, control, changed = [
        work / name for name in ("master.mkv", "control.mp4", "changed.mp4")
    ]
    filters = []
    for i, (start, length) in enumerate(EDITS):
        if start is None:
            vsrc, asrc, start = "1:v", "2:a", 0
        else:
            vsrc, asrc = "0:v", "0:a"
        stop = start + length
        filters += [
            f"[{vsrc}]trim=start_frame={start}:end_frame={stop},setpts=PTS-STARTPTS,"
            f"scale=384:164,setsar=1,format=yuv420p[v{i}]",
            f"[{asrc}]atrim=start_sample={2000 * start}:end_sample={2000 * stop},"
            f"asetpts=PTS-STARTPTS,aformat=sample_rates=48000:channel_layouts=stereo[a{i}]",
        ]
    for prefix, flags in (("v", "v=1:a=0"), ("a", "v=0:a=1")):
        sources = "".join(f"[{prefix}{i}]" for i in range(len(EDITS)))
        filters.append(f"{sources}concat=n={len(EDITS)}:{flags}[{prefix}]")
    ffmpeg(
        "-i",
        SOURCE,
        "-f",
        "lavfi",
        "-i",
        "testsrc2=s=384x164:r=24:d=4",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=48000:cl=stereo:d=4",
        "-filter_complex",
        ";".join(filters),
        "-map",
        "[v]",
        "-map",
        "[a]",
        "-c:v",
        "libx264",
        "-crf",
        "29",
        "-preset",
        "fast",
        "-c:a",
        "flac",
        master,
    )
    mask = "+".join(f"gte(t,{lo}/{FPS})*lt(t,{hi}/{FPS})" for lo, hi in REPLACE)
    replacement = f"aeval=exprs='if({mask},0.28*sin(2*PI*930*t),val(ch))':c=same"
    for dest, filters in ((control, []), (changed, ["-af", replacement])):
        ffmpeg(
            "-i",
            master,
            "-map",
            "0:v:0",
            "-map",
            "0:a:0",
            "-c:v",
            "copy",
            *filters,
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            dest,
        )
    # The altered delivery uses the identical compressed picture stream.
    hashes = [
        ffmpeg("-i", f, "-map", "0:v", "-c", "copy", "-f", "hash", "-")
        for f in (control, changed)
    ]
    if hashes[0] != hashes[1]:
        raise ValueError("Picture stream changed between audio variants")
    count = command(
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=nb_frames",
        "-of",
        "csv=p=0",
        control,
    )
    if int(count) != sum(length for _, length in EDITS):
        raise ValueError("Render frame count disagrees with the edit list")
    return control, changed


def score(mapping, baseline, changed):
    picture, audio, unique_errors = Counter(), Counter(), []
    dest_start = 0
    for source_start, length in EDITS:
        for f in range(dest_start, dest_start + length):
            t = Fraction((2 * f + 1) * 1000, 2 * FPS)
            expected = (
                None
                if source_start is None
                else t + Fraction((source_start - dest_start) * 1000, FPS)
            )
            candidates = {
                t + s["old_start_ms"] - s["new_start_ms"]
                for s in mapping["segments"]
                if s["new_start_ms"] <= t < s["new_end_ms"]
            }
            if expected is None:
                picture["insert_mapped" if candidates else "insert_abstained"] += 1
            elif not candidates:
                picture["retained_abstained"] += 1
            elif len(candidates) > 1:
                picture["retained_ambiguous"] += 1
            else:
                error = abs(next(iter(candidates)) - expected)
                band = (
                    "le_125ms"
                    if error <= 125
                    else "125_to_250ms"
                    if error <= 250
                    else "over_250ms"
                )
                picture["retained_unique_" + band] += 1
                if error > 250:
                    unique_errors.append(
                        {
                            "target_frame": f,
                            "target_ms": round(float(t), 3),
                            "expected_source_ms": round(float(expected), 3),
                            "predicted_source_ms": round(
                                float(next(iter(candidates))), 3
                            ),
                        }
                    )
                if error == 0:
                    picture["retained_unique_exact"] += 1
            replaced = any(lo <= f < hi for lo, hi in REPLACE)
            covered = bool(candidates)
            if replaced:
                audio["replaced"] += 1
                audio[
                    "replaced_covered" if covered else "replaced_visual_abstention"
                ] += 1
            if covered:
                audio["visually_covered"] += 1
            for name, report in (("control", baseline), ("changed", changed)):
                flagged = any(
                    r["new_start_ms"] <= t < r["new_end_ms"]
                    for r in report["differences"]
                )
                if flagged:
                    audio[
                        "control_false_flag"
                        if name == "control"
                        else "changed_true_flag"
                        if replaced
                        else "changed_false_flag"
                    ] += 1
        dest_start += length
    picture_keys = [
        "retained_unique_exact",
        "retained_unique_le_125ms",
        "retained_unique_125_to_250ms",
        "retained_unique_over_250ms",
        "retained_ambiguous",
        "retained_abstained",
        "insert_mapped",
        "insert_abstained",
    ]
    audio_keys = [
        "visually_covered",
        "replaced",
        "replaced_covered",
        "replaced_visual_abstention",
        "control_false_flag",
        "changed_true_flag",
        "changed_false_flag",
    ]
    return (
        {k: picture[k] for k in picture_keys},
        {k: audio[k] for k in audio_keys},
        unique_errors,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--work",
        type=Path,
        required=True,
        help="Directory for rendered deliveries and reports",
    )
    args = parser.parse_args()
    args.work.mkdir(parents=True, exist_ok=True)
    if hashlib.sha256(SOURCE.read_bytes()).hexdigest() != SOURCE_SHA:
        raise SystemExit("Source SHA-256 mismatch")
    control, changed = render(args.work)
    mapping = analyze_videos(SOURCE, control, sample_fps=4)
    baseline = check_audio(SOURCE, control, mapping)
    altered = check_audio(SOURCE, changed, mapping)
    if baseline["status"] != "compared" or altered["status"] != "compared":
        raise ValueError("Expected both soundtracks to be comparable")
    for name, report in (
        ("picture", mapping),
        ("preserved-audio", baseline),
        ("replaced-audio", altered),
    ):
        (args.work / (name + ".json")).write_text(json.dumps(report, indent=2) + "\n")
    picture, audio, errors = score(mapping, baseline, altered)
    result = {
        "source_sha256": SOURCE_SHA,
        "ffmpeg": command("ffmpeg", "-version").decode().splitlines()[0],
        "source_fps": FPS,
        "analysis_fps": 4,
        "target_frames": sum(length for _, length in EDITS),
        "edits_old_start_and_frame_count": EDITS,
        "audio_replacement_target_frame_ranges": REPLACE,
        "picture_frame_centers": picture,
        "unique_errors_above_250ms": errors,
        "audio_frame_centers": audio,
        "altered_audio_flag_intervals_ms": [
            [r["new_start_ms"], r["new_end_ms"]] for r in altered["differences"]
        ],
        "analyzer_sha256": {
            name: hashlib.sha256((ROOT / "cutrelay" / name).read_bytes()).hexdigest()
            for name in ("matcher.py", "audio.py")
        },
        "method": "Each output frame center gets one vote. Exact is a subset of within 125ms. Multiple source times count as ambiguous. A frame is audio-flagged if any visually mapped trajectory flags its target time.",
        "limits": "One excerpt, one recut, and two 4s tone replacements. This tests acoustic change against preserved audio, not the detection of subtle dialogue edits.",
    }
    text = json.dumps(result, indent=2) + "\n"
    (args.work / "offgrid-results.json").write_text(text)
    print(text, end="")


if __name__ == "__main__":
    main()
