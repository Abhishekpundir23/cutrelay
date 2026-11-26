"""Align unchanged footage across two edits, using corroborated visual sequences."""

from __future__ import annotations

import json
import math
import subprocess
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import numpy as np


_WIDTH, _HEIGHT = 24, 16
_BANDS, _BITS = 6, 16
_MAX_BUCKET = 96
_MAX_MAE = 5.0  # Mean absolute error on a 0–255 RGB thumbnail.
_MIN_MOTION = 0.9


@dataclass
class _Video:
    name: str
    duration_ms: int
    frames: np.ndarray
    hashes: np.ndarray
    textured: np.ndarray
    motion: np.ndarray


@dataclass
class _Run:
    start: int
    stop: int
    offset: int
    error: float
    anchors: int


def _run(command: list[str]) -> bytes:
    try:
        result = subprocess.run(command, capture_output=True, check=False)
    except FileNotFoundError as exc:
        raise ValueError(f"{command[0]} is required on PATH.") from exc
    if result.returncode:
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise ValueError(
            f"{command[0]} failed: {detail[-1000:] or 'unable to read the video'}"
        )
    return result.stdout


def _hashes(luminance: np.ndarray) -> np.ndarray:
    # The same fixed pixel comparisons are applied to both timelines. Independent
    # bands allow an encoding change to flip some bits without losing the pair.
    rng = np.random.default_rng(1607)
    pixels = luminance.shape[1]
    pairs = rng.integers(0, pixels, size=(_BANDS, _BITS, 2))
    hashes = np.empty((len(luminance), _BANDS), dtype=np.uint16)
    weights = np.left_shift(np.uint32(1), np.arange(_BITS, dtype=np.uint32))
    for band, indices in enumerate(pairs):
        bits = luminance[:, indices[:, 0]] > luminance[:, indices[:, 1]]
        hashes[:, band] = bits @ weights
    return hashes


def _describe(path: Path, fps: int) -> _Video:
    path = Path(path).resolve()
    probe = _run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "V:0",
            "-show_entries",
            "stream=duration",
            "-of",
            "json",
            str(path),
        ]
    )
    streams = json.loads(probe).get("streams", [])
    if not streams:
        raise ValueError(f"No video stream in {path.name}.")
    # Align zero to the first displayed video frame, including media with nonzero PTS.
    filters = (
        f"setpts=PTS-STARTPTS,fps={fps},"
        f"scale={_WIDTH}:{_HEIGHT}:flags=area,format=rgb24"
    )
    pixels = _run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(path),
            "-map",
            "0:V:0",
            "-vf",
            filters,
            "-an",
            "-sn",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-",
        ]
    )
    stride = _WIDTH * _HEIGHT * 3
    if not pixels or len(pixels) % stride:
        raise ValueError(f"No complete sampled video frames in {path.name}.")
    rgb = np.frombuffer(pixels, dtype=np.uint8).reshape(-1, _HEIGHT, _WIDTH, 3)
    # Spatial area averages preserve coarse layout and color through re-encoding.
    rgb = rgb.reshape(-1, _HEIGHT // 2, 2, _WIDTH // 2, 2, 3).mean(
        axis=(2, 4), dtype=np.float32
    )
    # Chroma subsampling and scaler differences can dominate RGB errors along
    # high-contrast edges. Keep full luminance and compare color at half scale.
    luma = rgb[..., 0] * 0.299 + rgb[..., 1] * 0.587 + rgb[..., 2] * 0.114
    luma = luma.round().astype(np.uint8).reshape(len(rgb), -1)
    coarse = rgb.reshape(len(rgb), _HEIGHT // 4, 2, _WIDTH // 4, 2, 3).mean(axis=(2, 4))
    frames = np.concatenate(
        [luma, coarse.round().astype(np.uint8).reshape(len(rgb), -1)], axis=1
    )
    textured = rgb.reshape(len(rgb), -1, 3).std(axis=1).max(axis=1) >= 5
    motion = np.zeros(len(frames), dtype=np.float32)
    # Bound the scratch memory even on a feature-length source.
    for i in range(1, len(frames), 2048):
        end = min(i + 2048, len(frames))
        motion[i:end] = np.abs(
            frames[i:end].astype(np.int16) - frames[i - 1 : end - 1]
        ).mean(axis=1)
    raw_duration = streams[0].get("duration", "")
    try:
        duration_ms = round(float(raw_duration) * 1000)
    except (ValueError, TypeError, OverflowError):
        # A stream such as Matroska need not advertise a duration. Avoid using
        # container duration, which can include audio extending beyond the image.
        duration_ms = 0
    if duration_ms <= 0:
        duration_ms = round(len(frames) * 1000 / fps)
    return _Video(path.name, duration_ms, frames, _hashes(luma), textured, motion)


def _informative(video: _Video) -> np.ndarray:
    neighbor_motion = np.maximum(video.motion, np.r_[video.motion[1:], 0])
    return np.flatnonzero(video.textured & (neighbor_motion >= _MIN_MOTION))


def _anchors(old: _Video, new: _Video, fps: int) -> dict[int, list[int]]:
    index: list[dict[int, list[int]]] = [defaultdict(list) for _ in range(_BANDS)]
    for j in _informative(new):
        for band, code in enumerate(new.hashes[j]):
            bucket = index[band][int(code)]
            # Once saturated, this band cannot give a discriminating match.
            if len(bucket) <= _MAX_BUCKET:
                bucket.append(int(j))

    diagonals: dict[int, list[int]] = defaultdict(list)
    radius = max(1, fps // 2)
    for i in _informative(old):
        candidates = set()
        for band, code in enumerate(old.hashes[i]):
            bucket = index[band].get(int(code), ())
            if len(bucket) <= _MAX_BUCKET:
                candidates.update(bucket)
        if not candidates:
            continue
        positions = np.fromiter(candidates, dtype=np.intp)
        distances = np.abs(new.frames[positions].astype(np.int16) - old.frames[i]).mean(
            axis=1
        )
        # Only nearby candidates compete: a cleaner first encoding is no reason
        # to discard a visibly corroborated repeat elsewhere in the new edit.
        errors = {
            int(j): float(error)
            for j, error in zip(positions, distances)
            if error <= _MAX_MAE
        }
        for j, error in errors.items():
            nearby = (
                errors.get(k, _MAX_MAE) for k in range(j - radius, j + radius + 1)
            )
            if error <= min(nearby) + 1.0:
                diagonals[int(j - i)].append(int(i))
    return diagonals


def _clusters(positions: list[int], max_gap: int):
    start = 0
    for i in range(1, len(positions)):
        if positions[i] - positions[i - 1] > max_gap:
            yield positions[start:i]
            start = i
    yield positions[start:]


def _candidate_runs(old: _Video, new: _Video, fps: int) -> list[_Run]:
    runs = []
    min_samples = max(3, math.ceil(fps * 0.75))
    margin = max(1, fps // 2)
    for offset, positions in _anchors(old, new, fps).items():
        for anchors in _clusters(positions, max(2, fps)):
            if len(anchors) < 2:
                continue
            lo = max(0, -offset, anchors[0] - margin)
            hi = min(
                len(old.frames), len(new.frames) - offset, anchors[-1] + margin + 1
            )
            if hi - lo < min_samples:
                continue
            old_frames = old.frames[lo:hi]
            new_frames = new.frames[lo + offset : hi + offset]
            errors = np.abs(old_frames.astype(np.int16) - new_frames).mean(axis=1)
            valid = errors <= _MAX_MAE
            # Each failing frame splits a diagonal. This prevents a short insert
            # or replacement lying between two true matches from being swallowed.
            edges = np.flatnonzero(np.diff(np.r_[False, valid, False]))
            anchor_array = np.asarray(anchors)
            for begin, end in zip(edges[::2], edges[1::2]):
                start, stop = lo + int(begin), lo + int(end)
                witness = anchor_array[(anchor_array >= start) & (anchor_array < stop)]
                if len(witness) < 2 or stop - start < min_samples:
                    continue
                if witness[-1] - witness[0] < min_samples - 1:
                    continue
                # Motion at a boundary alone is evidence about the adjacent shot.
                # Require multiple visual changes inside the candidate itself.
                moving = old.motion[start + 1 : stop] >= _MIN_MOTION
                moving_new = (
                    new.motion[start + offset + 1 : stop + offset] >= _MIN_MOTION
                )
                if np.count_nonzero(moving & moving_new) < 2:
                    continue
                runs.append(
                    _Run(
                        start,
                        stop,
                        offset,
                        float(errors[begin:end].mean()),
                        len(witness),
                    )
                )
    return runs


def _suppress_jitter(runs: list[_Run], fps: int) -> list[_Run]:
    # Nearby frame offsets can describe the same slow pan. Select the best
    # supported alignment locally. A duplicate at another destination survives.
    by_offset: dict[int, list[_Run]] = defaultdict(list)
    kept = []
    radius = max(1, fps // 2)
    ranked = sorted(
        runs,
        key=lambda run: (
            -run.anchors / (1 + run.error * 0.3),
            run.error,
            -(run.stop - run.start),
            run.start,
            run.offset,
        ),
    )
    for run in ranked:
        redundant = False
        for offset in range(run.offset - radius, run.offset + radius + 1):
            for other in by_offset.get(offset, ()):
                overlap = min(run.stop, other.stop) - max(run.start, other.start)
                shorter = min(run.stop - run.start, other.stop - other.start)
                if overlap >= 0.5 * shorter:
                    redundant = True
                    break
            if redundant:
                break
        if not redundant:
            by_offset[run.offset].append(run)
            kept.append(run)
    return sorted(kept, key=lambda run: (run.start, run.offset, run.stop))


def _resolve_conflicts(runs: list[_Run], fps: int) -> list[_Run]:
    """Reject weak near-time shifts competing for the same destination images.

    A slow pan can match itself a second early. For a materially worse run to
    be dropped, most of its destination must already be explained by a cleaner
    nearby shift. A repeated scene elsewhere in the new cut has a different
    destination interval and therefore keeps its own placement.
    """
    ordered = sorted(runs, key=lambda r: r.start + r.offset)
    active = []
    dominated = defaultdict(list)
    for run in ordered:
        lo, hi = run.start + run.offset, run.stop + run.offset
        active = [r for r in active if r.stop + r.offset > lo]
        for other in active:
            shift_distance = abs(run.offset - other.offset)
            if not 0 < shift_distance <= fps * 3:
                continue
            better, worse = sorted((run, other), key=lambda r: r.error)
            if worse.error < max(better.error * 2.5, better.error + 1.0):
                continue
            end = min(hi, other.stop + other.offset)
            dominated[id(worse)].append((lo, end))
        active.append(run)

    def explained_length(intervals):
        end = covered = 0
        for a, b in sorted(intervals):
            covered += max(0, b - max(a, end))
            end = max(end, b)
        return covered

    return [
        r for r in runs if explained_length(dominated[id(r)]) < 0.6 * (r.stop - r.start)
    ]


def analyze_videos(old: Path, new: Path, sample_fps: int = 4) -> dict:
    """Map old intervals to one or more visually corroborated new intervals.

    Boundaries use the sample grid. Each interval is half-open and uses the same
    playback rate on both sides. A score measures thumbnail agreement and is not
    a calibrated probability. Unsupported time stretches are left unmapped.
    """
    if (
        isinstance(sample_fps, bool)
        or not isinstance(sample_fps, int)
        or not 1 <= sample_fps <= 24
    ):
        raise ValueError("sample_fps must be an integer between 1 and 24.")
    source = _describe(old, sample_fps)
    target = _describe(new, sample_fps)
    runs = _resolve_conflicts(
        _suppress_jitter(_candidate_runs(source, target, sample_fps), sample_fps),
        sample_fps,
    )
    segments = []
    for run in runs:
        start = round(run.start * 1000 / sample_fps)
        dest = round((run.start + run.offset) * 1000 / sample_fps)
        # Keep both sides the same length even when a video ends between samples.
        length = min(
            round(run.stop * 1000 / sample_fps) - start,
            source.duration_ms - start,
            target.duration_ms - dest,
        )
        if length > 0:
            segments.append(
                {
                    "old_start_ms": start,
                    "old_end_ms": start + length,
                    "new_start_ms": dest,
                    "new_end_ms": dest + length,
                    "score": round(max(0.0, 1 - run.error / 255), 4),
                }
            )
    return {
        "schema": "cutrelay.map.v1",
        "sample_fps": sample_fps,
        "old": {"name": source.name, "duration_ms": source.duration_ms},
        "new": {"name": target.name, "duration_ms": target.duration_ms},
        "segments": segments,
        "method": {
            "name": "visual-sequence-v1",
            "boundary_resolution_ms": round(1000 / sample_fps),
            "score": "1 minus mean absolute luminance and color feature error divided by 255",
            "limits": "Constant playback speed; short, still, or visually indistinct footage can remain unmapped.",
        },
    }
