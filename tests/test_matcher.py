"""Map real encoded frames with known edit decisions."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np

from cutrelay.matcher import analyze_videos


def _motion(seed, count):
    """Independent moving textures make edit ground truth unambiguous."""
    rng = np.random.default_rng(seed)
    image = rng.integers(12, 240, size=(8, 12, 3), dtype=np.uint8)
    image = np.repeat(np.repeat(image, 8, axis=0), 8, axis=1)
    return [np.roll(image, shift=n * 2, axis=1) for n in range(count)]


def _encode(path, frames, crf=19, width=96):
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            "96x64",
            "-r",
            "8",
            "-i",
            "-",
            "-an",
            "-vf",
            f"scale={width}:-2",
            "-c:v",
            "libx264",
            "-crf",
            str(crf),
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        input=np.stack(frames).tobytes(),
        check=True,
        capture_output=True,
    )


def _destinations(report, old_ms):
    return sorted(
        s["new_start_ms"] + old_ms - s["old_start_ms"]
        for s in report["segments"]
        if s["old_start_ms"] <= old_ms < s["old_end_ms"]
    )


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg is required"
)
class MatcherTests(unittest.TestCase):
    def test_reordered_repeated_removed_and_inserted_footage(self):
        a, b, c, inserted = [_motion(seed, 24) for seed in (1, 2, 3, 7)]
        with tempfile.TemporaryDirectory() as root:
            old, new = Path(root, "old picture.mp4"), Path(root, "new picture.mp4")
            _encode(old, a + b + c)
            _encode(new, c + inserted + a + c, crf=26, width=64)
            report = analyze_videos(old, new)
        self.assertEqual(report["schema"], "cutrelay.map.v1")
        self.assertEqual(report["old"]["duration_ms"], 9000)
        self.assertEqual(report["new"]["duration_ms"], 12000)
        self.assertEqual(_destinations(report, 1500), [7500])
        self.assertEqual(_destinations(report, 4500), [])
        self.assertEqual(_destinations(report, 7500), [1500, 10500])
        self.assertFalse(
            any(s["new_start_ms"] <= 4500 < s["new_end_ms"] for s in report["segments"])
        )
        for segment in report["segments"]:
            self.assertEqual(
                segment["old_end_ms"] - segment["old_start_ms"],
                segment["new_end_ms"] - segment["new_start_ms"],
            )

    def test_visually_matching_repeat_with_different_encoding_is_preserved(self):
        footage = _motion(4, 24)
        # A small brightness change simulates an alternate delivery master.
        alternate = [
            np.clip(frame.astype(np.int16) + 3, 0, 255).astype(np.uint8)
            for frame in footage
        ]
        with tempfile.TemporaryDirectory() as root:
            old, new = Path(root, "v1.mp4"), Path(root, "v2.mp4")
            _encode(old, footage)
            _encode(new, footage + _motion(7, 24) + alternate)
            report = analyze_videos(old, new)
        self.assertEqual(_destinations(report, 1500), [1500, 7500])

    def test_still_frames_offer_no_temporal_evidence(self):
        # Exercise both black video and textured frames frozen for the whole clip.
        frame = _motion(8, 1)[0]
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            for label, image in (("black", frame * 0), ("still", frame)):
                path = root / (label + ".mp4")
                _encode(path, [image] * 22)
                self.assertEqual(analyze_videos(path, path)["segments"], [])

    def test_replacement_between_aligned_intervals_stays_unmapped(self):
        source = _motion(12, 40)
        with tempfile.TemporaryDirectory() as root:
            old, new = Path(root, "v1.mp4"), Path(root, "v2.mp4")
            _encode(old, source)
            _encode(new, source[:16] + _motion(21, 8) + source[24:])
            report = analyze_videos(old, new)
        self.assertEqual(_destinations(report, 1000), [1000])
        self.assertEqual(_destinations(report, 2500), [])
        self.assertEqual(_destinations(report, 4000), [4000])

    def test_missing_file_and_sample_rate_produce_actionable_errors(self):
        with self.assertRaisesRegex(ValueError, "sample_fps"):
            analyze_videos(Path("unused"), Path("unused"), 0)
        with (
            tempfile.TemporaryDirectory() as root,
            self.assertRaisesRegex(ValueError, "ffprobe"),
        ):
            analyze_videos(Path(root, "missing media.mp4"), Path("unused"))
