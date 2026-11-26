"""Classify complete cue intervals and create an offline editorial handoff."""

import hashlib
import json
import math
from collections import Counter, defaultdict
from importlib.resources import files

from .tracks import export_stem, serialize_track, validate_track_name


def checked_map(data):
    if not isinstance(data, dict) or data.get("schema") != "cutrelay.map.v1":
        raise ValueError("Expected a cutrelay.map.v1 change map.")
    for side in ("old", "new"):
        meta = data.get(side)
        if not isinstance(meta, dict) or not isinstance(meta.get("name"), str):
            raise ValueError(f"The {side} cut needs a name.")
        if type(meta.get("duration_ms")) is not int or meta["duration_ms"] <= 0:
            raise ValueError(
                f"The {side} cut needs a positive duration in milliseconds."
            )
    if not isinstance(data.get("segments"), list):
        raise ValueError("The change map needs an array of segments.")
    for segment in data["segments"]:
        if not isinstance(segment, dict):
            raise ValueError("Invalid segment in change map.")
        for side in ("old", "new"):
            start, end = segment.get(side + "_start_ms"), segment.get(side + "_end_ms")
            if not (
                type(start) is int
                and type(end) is int
                and 0 <= start < end <= data[side]["duration_ms"]
            ):
                raise ValueError(f"Invalid {side} interval in change map.")
        if (
            segment["old_end_ms"] - segment["old_start_ms"]
            != segment["new_end_ms"] - segment["new_start_ms"]
        ):
            raise ValueError("Version 1 maps support unchanged playback speed only.")
        score = segment.get("score")
        if (
            type(score) not in (int, float)
            or not math.isfinite(score)
            or not 0 <= score <= 1
        ):
            raise ValueError("Segment similarity must be between zero and one.")
    if "method" in data and not isinstance(data["method"], dict):
        raise ValueError("A map's method metadata must be an object.")
    audio = data.get("audio")
    if audio is not None:
        if not isinstance(audio, dict) or audio.get("status") not in (
            "compared",
            "unavailable",
        ):
            raise ValueError("Invalid audio status in change map.")
        if not isinstance(audio.get("differences"), list):
            raise ValueError("Audio differences must be a list of mapped intervals.")
        for interval in audio["differences"]:
            if not isinstance(interval, dict):
                raise ValueError("Invalid audio difference interval.")
            for side in ("old", "new"):
                a, b = interval.get(side + "_start_ms"), interval.get(side + "_end_ms")
                if not (
                    type(a) is int
                    and type(b) is int
                    and 0 <= a < b <= data[side]["duration_ms"]
                ):
                    raise ValueError("Audio difference exceeds video bounds.")
    return data


def _placements(segments):
    # Unite adjacent supporting intervals on the same time shift. Intervals
    # separated by even a small unconfirmed gap stay separate.
    by_offset = defaultdict(list)
    for seg in segments:
        by_offset[seg["new_start_ms"] - seg["old_start_ms"]].append(
            (seg["old_start_ms"], seg["old_end_ms"])
        )
    placements = []
    for offset, intervals in by_offset.items():
        ordered = sorted(intervals)
        start, end = ordered[0]
        for lo, hi in ordered[1:]:
            if lo <= end:
                end = max(end, hi)
            else:
                placements.append((start, end, offset))
                start, end = lo, hi
        placements.append((start, end, offset))
    return sorted(placements)


def classify(item, placements, margin_ms=0):
    start, end = item["start_ms"], item["end_ms"]
    full = set()
    partial = set()
    for lo, hi, offset in placements:
        if lo >= end:
            break
        if hi <= start:
            continue
        if lo <= start and end <= hi:
            full.add(offset)
        else:
            partial.add(offset)
    if len(full) > 1:
        status = "ambiguous"
    elif partial - full:
        status = "crossing"
    elif full:
        status = "mapped"
    else:
        status = "unmatched"
    candidates = [{"start_ms": start + d, "end_ms": end + d} for d in sorted(full)]
    result = {**item, "status": status, "candidates": candidates}
    if status == "mapped":
        dest = candidates[0]
        offset = dest["start_ms"] - start
        # A unique forward projection is insufficient when another old scene
        # also projects to these new frames (a repeated shot in the old cut).
        if any(
            d != offset and a + d < dest["end_ms"] and dest["start_ms"] < b + d
            for a, b, d in placements
        ):
            result.update(status="ambiguous", reason="shared_destination")
        elif margin_ms and not any(
            d == offset and a + margin_ms <= start and end <= b - margin_ms
            for a, b, d in placements
        ):
            result.update(status="crossing", reason="sample_boundary")
    return result


def project_id(mapping, tracks):
    canonical = json.dumps(
        [mapping, tracks],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def make_project(mapping, tracks, title, media=None, credit=None, credit_url=None):
    checked_map(mapping)
    names = [validate_track_name(t["name"]).casefold() for t in tracks]
    if len(set(names)) != len(names):
        raise ValueError("Track filenames must be distinct.")
    placements = _placements(mapping["segments"])
    differences = mapping.get("audio", {}).get("differences", [])
    resolution = mapping.get("method", {}).get("boundary_resolution_ms", 0)
    if type(resolution) is not int or resolution < 0:
        raise ValueError(
            "A sample boundary resolution must be a nonnegative integer in milliseconds."
        )
    margin = (resolution + 1) // 2
    conformed = []
    for track in tracks:
        items = [classify(item, placements, margin) for item in track["items"]]
        if track["kind"] == "srt" and differences:
            for item in items:
                if item["status"] != "mapped":
                    continue
                target = item["candidates"][0]
                offset = target["start_ms"] - item["start_ms"]
                if any(
                    d["new_start_ms"] - d["old_start_ms"] == offset
                    and d["old_start_ms"] < item["end_ms"]
                    and item["start_ms"] < d["old_end_ms"]
                    for d in differences
                ):
                    item["status"] = "audio_changed"
        conformed.append({**track, "items": items})
    # Editorial decisions are portable between two copies of the same project.
    # Presentation title, file location, and links do not affect identity.
    result = {
        "schema": "cutrelay.project.v1",
        "project_id": project_id(mapping, conformed),
        "title": title,
        "map": mapping,
        "tracks": conformed,
        "media": media or {"old": None, "new": None},
    }
    if credit:
        result.update(credit=credit, credit_url=credit_url)
    return result


def report_html(project):
    template = files("cutrelay").joinpath("workbench.html").read_text(encoding="utf-8")
    # Escape text for an HTML script raw-text element, including literal close tags.
    payload = json.dumps(
        project, ensure_ascii=True, separators=(",", ":"), allow_nan=False
    ).replace("<", "\\u003c")
    marker = "__CUTRELAY_DATA__"
    if template.count(marker) != 1:
        raise RuntimeError("The workbench template has an invalid data slot.")
    return template.replace(marker, payload)


def save_json(path, value):
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def write_project(directory, project):
    save_json(directory / "change-map.json", project["map"])
    save_json(directory / "project.json", project)
    (directory / "review.html").write_text(report_html(project), encoding="utf-8")
    mapped = directory / "automatic"
    mapped.mkdir()
    counts = Counter()
    for number, track in enumerate(project["tracks"], 1):
        ready = []
        for item in track["items"]:
            counts[item["status"]] += 1
            if item["status"] == "mapped":
                ready.append(
                    {"id": item["id"], "text": item["text"], **item["candidates"][0]}
                )
        suffix = ".srt" if track["kind"] == "srt" else ".json"
        label = "complete" if len(ready) == len(track["items"]) else "partial"
        filename = f"{number:02}-{export_stem(track['name'])}.{label}{suffix}"
        (mapped / filename).write_text(
            serialize_track(track["kind"], ready), encoding="utf-8"
        )
    return counts
