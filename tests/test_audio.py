import shutil
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

from cutrelay.audio import check_audio


RATE = 16000


def _tone(seconds, frequency):
    t = np.arange(round(seconds * RATE)) / RATE
    return 0.28 * np.sin(2 * np.pi * frequency * t)


def _video(path, signal=None, gain=1, bitrate="96k"):
    # Matching pictures in every fixture isolate the soundtrack comparison.
    command = [
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "color=c=gray:s=96x64:r=8",
    ]
    if signal is None:
        command += ["-t", "4", "-an"]
    else:
        wav = path.with_suffix(".wav")
        with wave.open(str(wav), "wb") as stream:
            stream.setparams((1, 2, RATE, len(signal), "NONE", "not compressed"))
            stream.writeframes((signal * (gain * 32767)).astype("<i2").tobytes())
        command += [
            "-i",
            str(wav),
            "-t",
            str(len(signal) / RATE),
            "-c:a",
            "aac",
            "-b:a",
            bitrate,
        ]
    subprocess.run(
        command + ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)],
        capture_output=True,
        check=True,
    )


def _mapping(*ranges):
    return {
        "sample_fps": 4,
        "segments": [
            {
                "old_start_ms": start,
                "old_end_ms": stop,
                "new_start_ms": target,
                "new_end_ms": target + stop - start,
            }
            for start, stop, target in ranges
        ],
    }


def _contains(report, t):
    return any(
        row["old_start_ms"] <= t < row["old_end_ms"] for row in report["differences"]
    )


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg is required"
)
class AudioGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.old = Path(self.tmp.name) / "old version.mp4"
        self.new = Path(self.tmp.name) / "new version.mp4"

    def test_transcode_gain_and_subsample_timing_shift(self):
        melody = np.concatenate(
            [_tone(0.16, f) for f in [210, 540, 890, 743, 1220] * 5]
        )
        shifted = np.r_[np.zeros(round(0.16 * RATE)), melody][: len(melody)]
        _video(self.old, melody)
        _video(self.new, shifted, gain=0.25, bitrate="32k")
        report = check_audio(self.old, self.new, _mapping((0, 4000, 0)))
        self.assertEqual(report["status"], "compared")
        self.assertEqual(report["differences"], [])

    def test_replacement_only_inside_mapped_picture_ranges(self):
        original = _tone(4, 260)
        changed = original.copy()
        changed[RATE : 3 * RATE] = _tone(2, 1100)
        _video(self.old, original)
        _video(self.new, changed)
        report = check_audio(self.old, self.new, _mapping((0, 4000, 0)))
        self.assertTrue(_contains(report, 2000))
        self.assertFalse(_contains(report, 500))
        self.assertFalse(_contains(report, 3500))
        partial = check_audio(
            self.old, self.new, _mapping((0, 750, 0), (3250, 4000, 3250))
        )
        self.assertEqual(partial["differences"], [])
        self.assertEqual(partial["compared_pair_ms"], 1500)

    def test_enabled_silence_differs_from_missing_stream(self):
        _video(self.old, _tone(3, 440))
        _video(self.new, np.zeros(3 * RATE))
        silent = check_audio(self.old, self.new, _mapping((0, 3000, 0)))
        self.assertEqual(silent["status"], "compared")
        self.assertTrue(_contains(silent, 1500))
        _video(self.new)
        absent = check_audio(self.old, self.new, _mapping((0, 3000, 0)))
        self.assertEqual(absent["status"], "unavailable")
        self.assertIn("new", absent["reason"])
        self.assertEqual(absent["differences"], [])

    def test_relocated_audio_matches_its_own_picture_interval(self):
        a, b = _tone(2, 230), _tone(2, 950)
        _video(self.old, np.r_[a, b])
        _video(self.new, np.r_[b, a])
        report = check_audio(
            self.old, self.new, _mapping((0, 2000, 2000), (2000, 4000, 0))
        )
        self.assertEqual(report["differences"], [])
        self.assertEqual(report["compared_pair_ms"], 4000)
