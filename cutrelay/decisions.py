"""Apply a portable CutRelay workbench decision file to its original project."""

import json
from pathlib import Path

from .project import checked_map, project_id
from .tracks import (
    MAX_SAFE_INTEGER,
    export_stem,
    serialize_track,
    validate_item,
    validate_track_name,
)


STATES = ("automatic", "confirmed", "omitted", "unresolved")
MAPPING_STATES = {"mapped", "ambiguous", "crossing", "unmatched", "audio_changed"}


def _interval(value, limit, where):
    if isinstance(value, dict):
        a, b = value.get("start_ms"), value.get("end_ms")
        if type(a) is int and type(b) is int and 0 <= a < b <= limit:
            return {"start_ms": a, "end_ms": b}
    raise ValueError(
        f"{where} requires a positive interval in integer milliseconds within the recut."
    )


def _project_index(project):
    if not isinstance(project, dict) or project.get("schema") != "cutrelay.project.v1":
        raise ValueError("Expected a cutrelay.project.v1 project.")
    mapping = checked_map(project.get("map"))
    duration = mapping["new"]["duration_ms"]
    if max(duration, mapping["old"]["duration_ms"]) > MAX_SAFE_INTEGER:
        raise ValueError("The cut duration exceeds the workbench's integer precision.")
    tracks = project.get("tracks")
    if not isinstance(tracks, list):
        raise ValueError("Project tracks must be an array.")
    if project.get("project_id") != project_id(mapping, tracks):
        raise ValueError("Project identity does not match its map and tracks.")
    names = set()
    keys = {}
    for track in tracks:
        if not isinstance(track, dict) or track.get("kind") not in ("srt", "notes"):
            raise ValueError("Each track must be an SRT or notes track.")
        name = validate_track_name(track.get("name"))
        if name.casefold() in names or not isinstance(track.get("items"), list):
            raise ValueError("Tracks require distinct filenames and an array of items.")
        names.add(name.casefold())
        for item in track["items"]:
            validate_item(item, name)
            ident = item.get("id")
            if not isinstance(ident, str) or not ident.strip() or (name, ident) in keys:
                raise ValueError(f"{name} requires unique nonempty string cue IDs.")
            if item["end_ms"] > MAX_SAFE_INTEGER:
                raise ValueError(
                    f"{name} has a cue beyond the workbench's integer precision."
                )
            keys[(name, ident)] = (track["kind"], item)
            status, candidates = item.get("status"), item.get("candidates")
            if (
                not isinstance(status, str)
                or status not in MAPPING_STATES
                or not isinstance(candidates, list)
            ):
                raise ValueError(f"{name} cue {ident} has an invalid classification.")
            if (status in ("mapped", "audio_changed") and len(candidates) != 1) or (
                status == "unmatched" and candidates
            ):
                raise ValueError(
                    f"{name} cue {ident} has inconsistent mapping candidates."
                )
            for c in candidates:
                _interval(c, duration, f"{name} cue {ident}")
    return keys, duration


def _copy_placements(row, source, duration):
    kind, item = source
    values = row["placements"]
    if kind != "srt" or not isinstance(values, list) or len(values) < 2:
        raise ValueError(
            "Multiple placements require an SRT cue with at least two offered locations."
        )
    checked = [_interval(r, duration, "Copy placement") for r in values]
    offered = {(c["start_ms"], c["end_ms"]) for c in item["candidates"]}
    received = {(r["start_ms"], r["end_ms"]) for r in checked}
    if (
        len(checked) != len(received)
        or len(offered) != len(item["candidates"])
        or received != offered
    ):
        raise ValueError("Copies must contain each offered candidate exactly once.")
    return sorted(checked, key=lambda r: (r["start_ms"], r["end_ms"]))


def _read_decisions(packet, expected_id, keys, duration):
    if not isinstance(packet, dict) or packet.get("format") != "cutrelay-decisions/1":
        raise ValueError("Expected a cutrelay-decisions/1 browser decision file.")
    if packet.get("project_id") != expected_id:
        raise ValueError("These decisions belong to a different project.")
    records = packet.get("decisions")
    if not isinstance(records, list) or len(records) > len(keys):
        raise ValueError("Invalid decision count for this project.")
    result = {}
    for row in records:
        if not isinstance(row, dict) or not all(
            isinstance(row.get(k), str) for k in ("track", "id")
        ):
            raise ValueError("Every decision must identify a track and cue.")
        key = (row["track"], row["id"])
        if key not in keys or key in result:
            raise ValueError(f"Unknown or repeated decision for {key!r}.")
        required = {"track", "id", "action"}
        if row.get("action") == "time" and set(row) == required | {
            "start_ms",
            "end_ms",
        }:
            result[key] = [_interval(row, duration, f"Decision {key!r}")]
        elif row.get("action") == "copies" and set(row) == required | {"placements"}:
            result[key] = _copy_placements(row, keys[key], duration)
        elif row.get("action") == "omit" and set(row) == required:
            result[key] = []
        else:
            raise ValueError(f"Invalid decision action or fields for {key!r}.")
    return result


def _resolve(item, key, review):
    if key in review:
        targets = review[key]
        return ("confirmed" if targets else "omitted"), targets
    if item["status"] == "mapped":
        target = item["candidates"][0]
        return "automatic", [
            {"start_ms": target["start_ms"], "end_ms": target["end_ms"]}
        ]
    return "unresolved", []


def apply_decisions(project: dict, packet: dict, directory: Path) -> dict:
    """Write a delivery to the caller's staging directory. Never overwrite a file.

    A reviewed omission completes a cue. A cue that still needs review has no
    destination in the manifest and is withheld from the exported track.
    """
    keys, duration = _project_index(project)
    review = _read_decisions(packet, project["project_id"], keys, duration)
    directory = Path(directory)
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("Delivery requires an existing staging directory.")

    totals = dict.fromkeys((*STATES, "exported"), 0)
    manifest = {
        "schema": "cutrelay.delivery.v1",
        "project_id": project["project_id"],
        "tracks": [],
    }
    files = {}
    for number, track in enumerate(project["tracks"], 1):
        counts = dict.fromkeys(STATES, 0)
        accepted, items = [], []
        for item in track["items"]:
            state, targets = _resolve(item, (track["name"], item["id"]), review)
            counts[state] += 1
            source = {"start_ms": item["start_ms"], "end_ms": item["end_ms"]}
            items.append(
                {
                    "id": item["id"],
                    "text": item["text"],
                    "mapping_status": item["status"],
                    "state": state,
                    "source": source,
                    "destinations": targets,
                    "destination": targets[0] if len(targets) == 1 else None,
                }
            )
            for target in targets:
                accepted.append({"id": item["id"], "text": item["text"], **target})

        complete = counts["unresolved"] == 0
        label = "complete" if complete else "partial"
        ext = "srt" if track["kind"] == "srt" else "json"
        # The numeric prefix is unique even when different filenames have the
        # same stem. Keep room for the status and extension on common filesystems.
        stem = export_stem(track["name"])
        filename = f"{number:02}-{stem}.{label}.{ext}"
        files[filename] = serialize_track(track["kind"], accepted)
        counts["exported"] = len(accepted)
        for key, value in counts.items():
            totals[key] += value
        manifest["tracks"].append(
            {
                "name": track["name"],
                "kind": track["kind"],
                "file": filename,
                "complete": complete,
                "counts": counts,
                "items": items,
            }
        )

    manifest["counts"] = totals
    files["delivery.json"] = (
        json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    )
    for name in files:
        target = directory / name
        if target.is_symlink() or target.exists():
            raise ValueError(f"Delivery file already exists: {name}")
    for name, text in files.items():
        with (directory / name).open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
    return totals
