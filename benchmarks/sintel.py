#!/usr/bin/env python3
"""Rebuild the media benchmark from Blender's original film and translations."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import urllib.request


HERE = Path(__file__).resolve().parent
MOVIE_URL = "https://download.blender.org/durian/movies/Sintel.2010.1080p.mkv"
SUBS_URL = "https://durian.blender.org/wp-content/content/subtitles/sintel_{}.srt"
MOVIE_PREFIX_BYTES = 256 * 1024 * 1024
MOVIE_SHA = "721f05d4a0f60ec734f2ad5f078ebe41b97a115b8c3e5b3a44cdf7b19ea745f4"
SUB_SHA = {
    "en": "4ed7e1f1bc5ff69fe33606960e4c048ba6766237bf33b132fef76e1a92cb64b2",
    "es": "02672e534f02321121ea2b8cc7fdac634112b6689021d1f8ed01ed26adc0e639",
}
CREDIT = "© copyright Blender Foundation | durian.blender.org"
LICENSE = "Excerpt and edit for CutRelay. Film licensed CC BY 3.0: https://creativecommons.org/licenses/by/3.0/."
FPS = 24
RATE = 48000


def get_source(url, path, expected, prefix_bytes=None):
    if not path.exists():
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            partial = Path(tmp.name)
        try:
            request = urllib.request.Request(
                url,
                headers={"Range": f"bytes=0-{prefix_bytes - 1}"}
                if prefix_bytes
                else {},
            )
            with (
                urllib.request.urlopen(request, timeout=90) as response,
                partial.open("wb") as out,
            ):
                while True:
                    block = (
                        min(1024 * 1024, prefix_bytes - out.tell())
                        if prefix_bytes
                        else 1024 * 1024
                    )
                    if not block or not (chunk := response.read(block)):
                        break
                    out.write(chunk)
            if digest(partial) != expected:
                raise SystemExit(f"Checksum differs from the pinned source: {url}")
            partial.replace(path)
        finally:
            partial.unlink(missing_ok=True)
    elif digest(path) != expected:
        raise SystemExit(f"Checksum mismatch in cached file {path}")
    return path


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def ffmpeg(*args):
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            *map(str, args),
        ],
        check=True,
    )


def encode(title, quality):
    return [
        "-r",
        str(FPS),
        "-c:v",
        "libx264",
        "-threads",
        "2",
        "-preset",
        "fast",
        "-crf",
        str(quality),
        "-pix_fmt",
        "yuv420p",
        "-ac",
        "2",
        "-ar",
        str(RATE),
        "-c:a",
        "aac",
        "-b:a",
        "80k",
        "-movflags",
        "+faststart",
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-metadata",
        f"title=Sintel — CutRelay {title}",
        "-metadata",
        f"artist={CREDIT}",
        "-metadata",
        f"comment={LICENSE}",
    ]


def excerpt(movie, start_ms, duration_ms, path):
    ffmpeg(
        "-ss",
        f"{start_ms / 1000:.3f}",
        "-i",
        movie,
        "-map",
        "0:v:0",
        "-map",
        "0:a:0",
        "-t",
        f"{duration_ms / 1000:.3f}",
        "-vf",
        "scale=640:-2,setsar=1",
        *encode("reference excerpt", 24),
        path,
    )


def recut(recipe, original, movie, out, temp):
    # Audio is trimmed by samples, video by whole frames. The same half-open
    # intervals form the score key. The matcher sees only the rendered movies.
    sections = [
        (row["new_start_ms"], row["old_start_ms"], row["old_end_ms"], 0)
        for row in recipe["segments"]
    ]
    inputs = ["-i", original]
    for index, row in enumerate(recipe["inserts"], 1):
        insert = temp / f"insert-{index}.mp4"
        length = row["new_end_ms"] - row["new_start_ms"]
        excerpt(movie, row["film_start_ms"], length, insert)
        inputs.extend(["-i", insert])
        sections.append((row["new_start_ms"], 0, length, index))

    filters = []
    pairs = []
    for i, (_, start, end, src) in enumerate(sorted(sections)):
        if (start * FPS) % 1000 or (end * FPS) % 1000:
            raise ValueError("Cut must fall on a frame boundary")
        filters.append(
            f"[{src}:v:0]trim=start_frame={start * FPS // 1000}:end_frame={end * FPS // 1000},setpts=PTS-STARTPTS[v{i}]"
        )
        filters.append(
            f"[{src}:a:0]atrim=start_sample={start * RATE // 1000}:end_sample={end * RATE // 1000},asetpts=PTS-STARTPTS[a{i}]"
        )
        pairs.append(f"[v{i}][a{i}]")
    filters.append("".join(pairs) + f"concat=n={len(pairs)}:v=1:a=1[video][audio]")
    filters.append("[video]scale=480:-2,setsar=1[out]")
    ffmpeg(
        *inputs,
        "-filter_complex",
        ";".join(filters),
        "-map",
        "[out]",
        "-map",
        "[audio]",
        *encode("editorial recut", 28),
        out,
    )


def millis(time):
    hours, minutes, seconds, ms = map(int, re.split("[:,]", time))
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + ms


def timestamp(value):
    seconds, ms = divmod(value, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02},{ms:03}"


def subtitles(path, start, end):
    output = []
    for block in re.split(r"\n\s*\n", path.read_text(encoding="utf-8-sig").strip()):
        lines = block.splitlines()
        first, last = map(millis, lines[1].split(" --> "))
        if start <= first and last <= end:
            output.append(
                f"{len(output) + 1}\n{timestamp(first - start)} --> {timestamp(last - start)}\n"
                + "\n".join(lines[2:])
            )
    return "\n\n".join(output) + ("\n" if output else "")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cache",
        type=Path,
        required=True,
        help="Directory for the pinned 256 MiB movie prefix and subtitle originals.",
    )
    parser.add_argument(
        "--out", type=Path, required=True, help="Output directory for this fixture."
    )
    parser.add_argument(
        "--variant", default="dialogue", choices=["dialogue", "held-out"]
    )
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    args.out.mkdir(parents=True, exist_ok=True)
    recipe_file = "truth.json" if args.variant == "dialogue" else "held-out.truth.json"
    recipe = json.loads((HERE / recipe_file).read_text())
    movie = get_source(
        MOVIE_URL,
        args.cache / "Sintel.2010.prefix256.mkv",
        MOVIE_SHA,
        MOVIE_PREFIX_BYTES,
    )
    start = recipe["film_start_ms"]
    duration = recipe["old_duration_ms"]
    with tempfile.TemporaryDirectory() as tmp:
        original = args.out / "original.mp4"
        excerpt(movie, start, duration, original)
        recut(recipe, original, movie, args.out / "recut.mp4", Path(tmp))
    if args.variant == "dialogue":
        for lang, sha in SUB_SHA.items():
            source = get_source(
                SUBS_URL.format(lang), args.cache / f"sintel_{lang}.srt", sha
            )
            (args.out / f"{lang}.srt").write_text(
                subtitles(source, start, start + duration), encoding="utf-8"
            )
        notes = [
            {
                "id": "mix-01",
                "text": "Check the dialogue level on the first line.",
                "start_ms": 3300,
                "end_ms": 6200,
            },
            {
                "id": "edit-02",
                "text": "Let the reaction play through the end of this line.",
                "start_ms": 17750,
                "end_ms": 20800,
            },
            {
                "id": "sub-03",
                "text": "Check subtitle readability on the short reply.",
                "start_ms": 21250,
                "end_ms": 22300,
            },
            {
                "id": "grade-04",
                "text": "Match the warmth of the close-up.",
                "start_ms": 31200,
                "end_ms": 33300,
            },
        ]
        (args.out / "notes.json").write_text(
            json.dumps(notes, indent=2) + "\n", encoding="utf-8"
        )
    print(f"Built {recipe['name']} at {args.out}")


if __name__ == "__main__":
    main()
