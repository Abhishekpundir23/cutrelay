"""Flag sustained soundtrack changes inside visually aligned picture intervals.

Mono log-frequency spectra are compared in short windows at the mapped time and
at nearby offsets to allow for picture sampling and codec delay. Normalizing
the spectra makes ordinary gain changes largely irrelevant; silence versus
clearly audible material is checked separately. The guard measures acoustic
differences, not speech content, speaker identity, translation, or sync quality.
Subtle dialogue under loud music and short changes can go undetected.
"""

from __future__ import annotations

import json
import math
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np


_RATE = 8000
_FRAME = 512
_HOP = 256
_HOP_MS = _HOP * 1000 / _RATE
_BLOCK_MS = 250
_MIN_DIFFERENCE_MS = 750
_METHOD = "mono-spectral-change-v1"


@dataclass
class _Track:
    start_ms: float
    spectral: np.ndarray
    rms: np.ndarray


def _number(value, fallback=0.0):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return fallback
    return value if math.isfinite(value) else fallback


def _track_offset(path: Path) -> float | None:
    args = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "stream=codec_type,start_time:stream_disposition=attached_pic",
        "-of",
        "json",
        str(path.resolve()),
    ]
    try:
        proc = subprocess.run(args, capture_output=True)
    except FileNotFoundError as exc:
        raise ValueError("ffprobe is required on PATH.") from exc
    if proc.returncode:
        raise ValueError(
            f"ffprobe failed for {path.name}: {proc.stderr.decode('utf-8', 'replace')[-400:]}"
        )
    streams = json.loads(proc.stdout).get("streams", [])
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if audio is None:
        return None
    video = next(
        (
            s
            for s in streams
            if s.get("codec_type") == "video"
            and not s.get("disposition", {}).get("attached_pic")
        ),
        {},
    )
    return (_number(audio.get("start_time")) - _number(video.get("start_time"))) * 1000


def _read_track(path: Path, start_ms: float) -> _Track:
    # Process about 13 seconds at a time. Memory grows with compact feature
    # frames, not the full decoded waveform or the full FFT matrix.
    args = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(path.resolve()),
        "-map",
        "0:a:0",
        "-af",
        f"asetpts=PTS-STARTPTS,aresample={_RATE}:async=1:first_pts=0",
        "-ac",
        "1",
        "-ar",
        str(_RATE),
        "-f",
        "f32le",
        "-",
    ]
    window = np.hanning(_FRAME).astype(np.float32)
    edges = np.unique(np.r_[1, np.geomspace(4, _FRAME // 2, 31).round().astype(int)])
    magnitudes, levels = [], []
    carry = np.empty(0, dtype=np.float32)
    with tempfile.TemporaryFile() as error_log:
        try:
            decoder = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=error_log)
        except FileNotFoundError as exc:
            raise ValueError("ffmpeg is required on PATH.") from exc
        with decoder:
            assert decoder.stdout is not None
            while data := decoder.stdout.read(_HOP * 400 * 4):
                samples = np.concatenate([carry, np.frombuffer(data, dtype="<f4")])
                if len(samples) < _FRAME:
                    carry = samples
                    continue
                frames = np.lib.stride_tricks.sliding_window_view(samples, _FRAME)[
                    ::_HOP
                ]
                levels.append(np.sqrt(np.mean(frames * frames, axis=1)))
                power = np.abs(np.fft.rfft(frames * window, axis=1)) ** 2
                bands = np.sqrt(np.add.reduceat(power, edges, axis=1)).astype(
                    np.float32
                )
                norms = np.linalg.norm(bands, axis=1, keepdims=True)
                magnitudes.append(bands / np.maximum(norms, 1e-10))
                carry = samples[len(frames) * _HOP :].copy()
        if decoder.returncode:
            error_log.seek(0)
            detail = error_log.read().decode("utf-8", "replace")
            raise ValueError(f"ffmpeg failed for {path.name}: {detail[-400:]}")
    if not levels:
        return _Track(
            start_ms, np.zeros((0, len(edges)), np.float32), np.zeros(0, np.float32)
        )
    return _Track(start_ms, np.concatenate(magnitudes), np.concatenate(levels))


def _lookup(track: _Track, times: np.ndarray):
    # Query by the center of each analysis frame. Before/after the stream, the
    # corresponding part of the picture has no audio samples.
    indices = np.rint((times - track.start_ms - _FRAME * 500 / _RATE) / _HOP_MS).astype(
        np.int64
    )
    levels = np.zeros(indices.shape, np.float32)
    spectra = np.zeros((*indices.shape, track.spectral.shape[-1]), np.float32)
    valid = (indices >= 0) & (indices < len(track.rms))
    if np.any(valid):
        levels[valid] = track.rms[indices[valid]]
        spectra[valid] = track.spectral[indices[valid]]
    return spectra, levels


def _different_block(
    old: _Track,
    new: _Track,
    old_times: np.ndarray,
    time_offset: int,
    wiggle: np.ndarray,
    dest_start: int,
    dest_stop: int,
) -> bool:
    source, source_level = _lookup(old, old_times)
    target_times = old_times[None, :] + time_offset + wiggle[:, None]
    in_range = (target_times >= dest_start) & (target_times < dest_stop)
    target, target_level = _lookup(new, target_times)
    similarity = (source[None, :, :] * target).sum(axis=2)
    # A quiet delivery master still carries its spectral shape. Classify it as
    # silence only when the other side is clearly audible and much louder.
    near_silence = np.minimum(source_level, target_level) < 0.0005
    audible = np.maximum(source_level, target_level) > 0.006
    spectral_change = (~near_silence) & audible & (similarity < 0.76)
    changes = spectral_change | (near_silence & audible)
    # All allowed alignments must show a mismatch for most of this window.
    # Do not borrow out-of-cut audio to explain a mismatch at an edit boundary.
    counts = in_range.sum(axis=1)
    eligible = counts >= max(3, math.ceil(0.7 * len(old_times)))
    rates = (changes & in_range).sum(axis=1)[eligible] / counts[eligible]
    return bool(len(rates) and np.all(rates >= 0.6))


def check_audio(old: Path, new: Path, mapping: dict) -> dict:
    """Compare first audio tracks only along the visual map's 1:1 intervals.

    Results use half-open paired milliseconds. An empty differences list means
    no sustained acoustic difference was detected in the compared intervals.
    """
    paths = (Path(old), Path(new))
    offsets = [_track_offset(path) for path in paths]
    if None in offsets:
        missing = ", ".join(
            side for side, offset in zip(("old", "new"), offsets) if offset is None
        )
        return {
            "method": _METHOD,
            "status": "unavailable",
            "reason": f"No audio stream in {missing} video.",
            "differences": [],
        }
    segments = mapping.get("segments", [])
    result = {
        "method": _METHOD,
        "status": "compared",
        "differences": [],
        "minimum_difference_ms": _MIN_DIFFERENCE_MS,
        "compared_pair_ms": 0,
    }
    if not segments:
        return result
    old_track, new_track = [
        _read_track(path, offset) for path, offset in zip(paths, offsets)
    ]
    if not len(old_track.rms) or not len(new_track.rms):
        return {
            **result,
            "status": "unavailable",
            "reason": "An audio stream is too short to compare.",
        }
    sample_fps = max(1, _number(mapping.get("sample_fps"), 4))
    # A cap keeps gross soundtrack desynchronization visible at low sample rates.
    radius = math.ceil(min(350, 1000 / sample_fps) / _HOP_MS)
    wiggle = np.arange(-radius, radius + 1) * _HOP_MS
    for s in segments:
        start, dest = s["old_start_ms"], s["new_start_ms"]
        length = min(s["old_end_ms"] - start, s["new_end_ms"] - dest)
        if length <= 0:
            continue
        result["compared_pair_ms"] += length
        offset = dest - start
        stop = start + length
        opened = None
        for chunk in range(start, stop, _BLOCK_MS):
            end = min(chunk + _BLOCK_MS, stop)
            times = np.arange(chunk + _HOP_MS / 2, end, _HOP_MS)
            changed = len(times) >= 3 and _different_block(
                old_track, new_track, times, offset, wiggle, dest, dest + length
            )
            if changed and opened is None:
                opened = chunk
            if opened is not None and (not changed or end == stop):
                closing = end if changed else chunk
                if closing - opened >= _MIN_DIFFERENCE_MS:
                    result["differences"].append(
                        {
                            "old_start_ms": opened,
                            "old_end_ms": closing,
                            "new_start_ms": opened + offset,
                            "new_end_ms": closing + offset,
                        }
                    )
                opened = None
    return result
