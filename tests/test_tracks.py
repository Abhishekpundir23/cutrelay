import tempfile
import unittest
from pathlib import Path

from cutrelay.tracks import (
    export_stem,
    read_notes,
    read_srt,
    read_tracks,
    serialize_track,
)


class TrackIO(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_round_trip_utf8_multiline_bom_and_crlf(self):
        path = self.root / "film.srt"
        original = (
            "1\r\n00:00:02,250 --> 00:00:03,500\r\n¿Dónde?\r\n<i>Right here.</i>\r\n"
        )
        path.write_bytes(original.encode("utf-8-sig"))
        track = read_srt(path)
        self.assertEqual(track["items"][0]["start_ms"], 2250)
        path.write_text(serialize_track("srt", track["items"]), encoding="utf-8")
        self.assertEqual(read_srt(path), track)

    def test_invalid_interval_and_duplicate_note_ids(self):
        path = self.root / "en.srt"
        path.write_text("1\n00:00:03,000 --> 00:00:02,000\nHello", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "start_ms"):
            read_srt(path)
        path = self.root / "notes.json"
        path.write_text(
            '[{"id":1,"text":"a","start_ms":1,"end_ms":2},{"id":"1","text":"b","start_ms":1,"end_ms":3}]'
        )
        with self.assertRaisesRegex(ValueError, "twice"):
            read_notes(path)

    def test_portable_export_name_preserves_source_label(self):
        self.assertEqual(export_stem("Episode 01: English.srt"), "Episode 01_ English")
        with self.assertRaises(ValueError):
            export_stem("../original.srt")

    def test_tracks_with_same_basename_are_ambiguous(self):
        p = self.root / "en.srt"
        p.touch()
        with self.assertRaisesRegex(ValueError, "distinct filename"):
            read_tracks([p, p], [])
