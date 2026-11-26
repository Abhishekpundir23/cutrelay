"""Read and write the portable timecoded materials a picture editor receives."""

import json
import re
from pathlib import Path


STAMP = r"(\d{2,}):([0-5]\d):([0-5]\d)[,.](\d{3})"
TIMING = re.compile(rf"^\s*{STAMP}\s*-->\s*{STAMP}\s*$")


MAX_SAFE_INTEGER = 2**53 - 1


def _millis(parts):
    hours, minutes, seconds, fraction = map(int, parts)
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + fraction


def timestamp(value):
    seconds, millis = divmod(value, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02},{millis:03}"


def validate_track_name(value):
    if not isinstance(value, str) or not value.strip() or value in {".", ".."}:
        raise ValueError("Each track needs a filename.")
    if re.match(r"^[A-Za-z]:", value) or any(ord(c) < 32 or c in "/\\" for c in value):
        raise ValueError(f"Unsafe track filename: {value!r}")
    return value


def export_stem(name):
    """Retain the source label in the review and give outputs portable filenames."""
    validate_track_name(name)
    stem = re.sub(r'[<>:"|?*]', "_", Path(name).stem).rstrip(" .")
    return stem.encode("utf-8")[:180].decode("utf-8", "ignore") or "track"


def validate_item(item, label):
    if not isinstance(item, dict) or not isinstance(item.get("text"), str):
        raise ValueError(f"{label} needs a text string.")
    start, end = item.get("start_ms"), item.get("end_ms")
    if type(start) is not int or type(end) is not int or start < 0 or end <= start:
        raise ValueError(
            f"{label} needs integer milliseconds with 0 <= start_ms < end_ms."
        )
    if end > MAX_SAFE_INTEGER:
        raise ValueError(
            f"{label} exceeds the browser's integer precision in milliseconds."
        )


def read_srt(path):
    raw = path.read_text(encoding="utf-8-sig").strip("\n")
    items = []
    for position, block in enumerate(re.split(r"\n[ \t]*\n+", raw), 1):
        if not block.strip():
            continue
        lines = block.split("\n")
        if lines[0].strip().isdigit():
            lines = lines[1:]
        match = TIMING.match(lines[0]) if lines else None
        if not match or len(lines) < 2:
            raise ValueError(
                f"{path.name}, cue {position}: expected a SubRip time range followed by text."
            )
        item = {
            "id": str(position),
            "text": "\n".join(lines[1:]),
            "start_ms": _millis(match.groups()[:4]),
            "end_ms": _millis(match.groups()[4:]),
        }
        validate_item(item, f"{path.name}, cue {position}")
        items.append(item)
    return {"name": path.name, "kind": "srt", "items": items}


def read_notes(path):
    rows = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(rows, list):
        raise ValueError(f"{path.name} must contain a JSON array of notes.")
    items = []
    ids = set()
    for index, row in enumerate(rows, 1):
        label = f"{path.name}, note {index}"
        validate_item(row, label)
        ident = row.get("id", str(index))
        if (
            not isinstance(ident, (int, str))
            or isinstance(ident, bool)
            or not str(ident).strip()
        ):
            raise ValueError(f"{label} needs a string or integer ID.")
        ident = str(ident)
        if ident in ids:
            raise ValueError(f"{path.name} contains the same note ID twice: {ident!r}.")
        ids.add(ident)
        items.append(
            {
                "id": ident,
                "text": row["text"],
                "start_ms": row["start_ms"],
                "end_ms": row["end_ms"],
            }
        )
    return {"name": path.name, "kind": "notes", "items": items}


def read_tracks(srts, notes):
    result = [read_srt(Path(p)) for p in srts] + [read_notes(Path(p)) for p in notes]
    names = [validate_track_name(t["name"]).casefold() for t in result]
    if len(set(names)) != len(names):
        raise ValueError(
            "Give each input track a distinct filename so the review and export names are unambiguous."
        )
    return result


def serialize_track(kind, items):
    items = sorted(items, key=lambda i: (i["start_ms"], i["end_ms"]))
    if kind == "notes":
        return json.dumps(items, ensure_ascii=False, indent=2) + "\n"
    blocks = [
        f"{i}\n{timestamp(item['start_ms'])} --> {timestamp(item['end_ms'])}\n{item['text']}"
        for i, item in enumerate(items, 1)
    ]
    return "\n\n".join(blocks) + ("\n" if blocks else "")
