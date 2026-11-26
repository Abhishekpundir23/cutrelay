#!/usr/bin/env python3
"""Score a change map and optional review project against a hidden editorial recipe."""

import argparse
from collections import Counter
import json
import re
from pathlib import Path


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def ratio(num, den):
    return round(num / den, 5) if den else None


def offsets(segments, t):
    return {
        s["old_start_ms"] - s["new_start_ms"]
        for s in segments
        if s["new_start_ms"] <= t < s["new_end_ms"]
    }


def picture_score(truth, prediction, step=50):
    duration = truth["new_duration_ms"]
    if (
        prediction["new"]["duration_ms"] != duration
        or prediction["old"]["duration_ms"] != truth["old_duration_ms"]
    ):
        raise ValueError("Map duration does not match the fixture")
    units = Counter()
    placement = [0] * len(truth["segments"])
    candidate_hits = candidate_errors = 0
    for start in range(0, duration, step):
        width = min(step, duration - start)
        t = start + width / 2
        expected = offsets(truth["segments"], t)
        predicted = offsets(prediction["segments"], t)
        if len(expected) > 1:
            raise ValueError("Edit recipe assigns simultaneous origins")
        candidate_hits += len(expected & predicted) * width
        candidate_errors += len(predicted - expected) * width
        if predicted == expected:
            category = "exact_unique" if expected else "correctly_unmapped_insert"
            for i, s in enumerate(truth["segments"]):
                if s["new_start_ms"] <= t < s["new_end_ms"]:
                    placement[i] += width
                    break
        elif not expected:
            category = "mapped_insert"
        elif not predicted:
            category = "missed_transfer"
        elif len(predicted) == 1:
            category = "wrong_unique"
        elif expected <= predicted:
            category = "ambiguous_including_correct"
        else:
            category = "ambiguous_excluding_correct"
        units[category] += width
    retained = sum(s["new_end_ms"] - s["new_start_ms"] for s in truth["segments"])
    return {
        "new_duration_ms": duration,
        "retained_duration_ms": retained,
        "inserted_duration_ms": duration - retained,
        "grid_ms": step,
        "offset_tolerance_ms": 0,
        "outcomes_ms": {
            k: units[k]
            for k in (
                "exact_unique",
                "correctly_unmapped_insert",
                "missed_transfer",
                "wrong_unique",
                "ambiguous_including_correct",
                "ambiguous_excluding_correct",
                "mapped_insert",
            )
        },
        "all_cells_exact_fraction": ratio(
            units["exact_unique"] + units["correctly_unmapped_insert"], duration
        ),
        "retained_unique_recall": ratio(units["exact_unique"], retained),
        "candidate_precision": ratio(candidate_hits, candidate_hits + candidate_errors),
        "any_correct_candidate_recall": ratio(candidate_hits, retained),
        "placement_recall": [
            {
                "old_start_ms": s["old_start_ms"],
                "new_start_ms": s["new_start_ms"],
                "exact_unique_ms": n,
                "duration_ms": s["new_end_ms"] - s["new_start_ms"],
            }
            for s, n in zip(truth["segments"], placement)
        ],
    }


def cue_oracle(item, spans):
    start, end = item["start_ms"], item["end_ms"]
    full = set()
    partial = set()
    for s in spans:
        if s["old_start_ms"] >= end or s["old_end_ms"] <= start:
            continue
        offset = s["new_start_ms"] - s["old_start_ms"]
        if s["old_start_ms"] <= start and end <= s["old_end_ms"]:
            full.add(offset)
        else:
            partial.add(offset)
    return {(start + d, end + d) for d in full}, bool(partial - full)


def cue_score(truth, prediction, project):
    if project["map"]["segments"] != prediction["segments"]:
        raise ValueError("Project and prediction use different visual maps")
    result = {}
    for track in project["tracks"]:
        totals = Counter()
        mistakes = []
        for item in track["items"]:
            possible, partial = cue_oracle(item, truth["segments"])
            eligible = len(possible) == 1 and not partial
            totals["total"] += 1
            totals["oracle_eligible"] += eligible
            if item["status"] != "mapped":
                totals["sent_to_review"] += 1
                totals["eligible_sent_to_review"] += eligible
                continue
            candidate = {(c["start_ms"], c["end_ms"]) for c in item["candidates"]}
            ok = eligible and candidate == possible
            totals["automatic"] += 1
            totals["correct_automatic" if ok else "incorrect_automatic"] += 1
            if not ok:
                mistakes.append(item["id"])
        result[track["name"]] = {
            k: totals[k]
            for k in (
                "total",
                "oracle_eligible",
                "automatic",
                "correct_automatic",
                "incorrect_automatic",
                "sent_to_review",
                "eligible_sent_to_review",
            )
        }
        result[track["name"]]["incorrect_automatic_ids"] = mistakes
    return result


def track_items(path, kind):
    if kind == "notes":
        return load(path)
    result = []
    for i, block in enumerate(
        re.split(r"\n[ \t]*\n+", path.read_text(encoding="utf-8-sig").strip()), 1
    ):
        if not block:
            continue
        _, times, text = block.split("\n", 2)
        ends = []
        for stamp in times.split(" --> "):
            hour, minute, sec, fraction = map(int, re.split("[:,]", stamp))
            ends.append(((hour * 60 + minute) * 60 + sec) * 1000 + fraction)
        result.append(
            {"id": str(i), "text": text, "start_ms": ends[0], "end_ms": ends[1]}
        )
    return result


def check_exports(project, project_path, sources):
    # Compare the actual shipped artifact, including its original-language text.
    # Comparing only the review project's status could miss a serializer bug.
    counts = {}
    for i, track in enumerate(project["tracks"], 1):
        name, kind = track["name"], track["kind"]
        if Path(name).name != name:
            raise ValueError("Track name must be a basename")
        source_rows = track_items(sources / name, kind)
        original = [
            {key: item[key] for key in ("id", "text", "start_ms", "end_ms")}
            for item in track["items"]
        ]
        if original != source_rows:
            raise ValueError(f"Project input diverged from source track: {name}")
        expected = []
        for item in track["items"]:
            if item["status"] == "mapped":
                expected.append(
                    (
                        item["candidates"][0]["start_ms"],
                        item["candidates"][0]["end_ms"],
                        item["text"],
                    )
                )
        label = "complete" if len(expected) == len(source_rows) else "partial"
        suffix = ".srt" if kind == "srt" else ".json"
        exported = (
            project_path.parent
            / "automatic"
            / f"{i:02}-{Path(name).stem}.{label}{suffix}"
        )
        actual = [
            (row["start_ms"], row["end_ms"], row["text"])
            for row in track_items(exported, kind)
        ]
        if sorted(expected) != sorted(actual):
            raise ValueError(f"Exported track diverged from mapped items: {name}")
        counts[name] = len(actual)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("truth", type=Path)
    parser.add_argument("map", type=Path)
    parser.add_argument("--project", type=Path)
    parser.add_argument(
        "--sources",
        type=Path,
        help="Verify original tracks and each automatic export alongside --project.",
    )
    args = parser.parse_args()
    if args.sources and not args.project:
        parser.error("--sources needs --project")
    truth, predicted = load(args.truth), load(args.map)
    report = {
        "case": truth["name"],
        "method": predicted.get("method", {}).get("name"),
        "sample_fps": predicted.get("sample_fps"),
        "media_sha256": {s: predicted[s].get("sha256") for s in ("old", "new")},
        "picture": picture_score(truth, predicted),
    }
    if args.project:
        project = load(args.project)
        report["tracks"] = cue_score(truth, predicted, project)
        if "audio" in predicted:
            report["audio_check"] = {
                "status": predicted["audio"]["status"],
                "flagged_intervals": len(predicted["audio"]["differences"]),
            }
        if args.sources:
            report["verified_automatic_export_counts"] = check_exports(
                project, args.project, args.sources
            )
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
