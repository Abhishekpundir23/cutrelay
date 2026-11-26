import copy
import json
import tempfile
import unittest
from pathlib import Path

from cutrelay.decisions import apply_decisions
from cutrelay.project import make_project, project_id


def handoff():
    def segment(a, b, new):
        return {
            "old_start_ms": a,
            "old_end_ms": b,
            "new_start_ms": new,
            "new_end_ms": new + b - a,
            "score": 0.95,
        }

    def item(ident, text, a, b):
        return {"id": ident, "text": text, "start_ms": a, "end_ms": b}

    mapping = {
        "schema": "cutrelay.map.v1",
        "old": {"name": "old.mp4", "duration_ms": 10000},
        "new": {"name": "new.mp4", "duration_ms": 15000},
        "segments": [
            segment(0, 3000, 4000),
            segment(4000, 6000, 0),
            segment(5000, 6000, 10000),
        ],
    }
    tracks = [
        {
            "name": "en.srt",
            "kind": "srt",
            "items": [
                item("1", "Original line", 2500, 2700),
                item("2", "Repeated line", 5200, 5500),
                item("3", "Spans an edit", 2800, 3100),
                item("4", "Removed line", 8500, 9000),
            ],
        },
        {
            "name": "mix.json",
            "kind": "notes",
            "items": [
                item("a", "Ambience", 4100, 4500),
                item("b", "Overture", 8000, 8250),
            ],
        },
    ]
    return make_project(mapping, tracks, "Delivery compatibility fixture")


# Captured from the workbench's Save decisions download for handoff().
BROWSER_PACKET = {
    "format": "cutrelay-decisions/1",
    "project_id": "3685ce77259f9e7efc14d7a3d84b98ceac0feefca49cdda5f37e342d8f07cca8",
    "decisions": [
        {
            "track": "en.srt",
            "id": "2",
            "action": "time",
            "start_ms": 10200,
            "end_ms": 10500,
        },
        {"track": "en.srt", "id": "4", "action": "omit"},
        {
            "track": "mix.json",
            "id": "b",
            "action": "time",
            "start_ms": 50,
            "end_ms": 100,
        },
    ],
}


class DecisionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.stage = self.root / "delivery"
        self.stage.mkdir()
        self.project = handoff()
        self.packet = copy.deepcopy(BROWSER_PACKET)

    def test_browser_decisions_deliver_complete_notes_and_partial_subtitles(self):
        counts = apply_decisions(self.project, self.packet, self.stage)
        self.assertEqual(
            counts,
            {
                "automatic": 2,
                "confirmed": 2,
                "omitted": 1,
                "unresolved": 1,
                "exported": 4,
            },
        )
        manifest = json.loads((self.stage / "delivery.json").read_text())
        self.assertEqual(manifest["counts"], counts)
        captions, notes = manifest["tracks"]
        self.assertEqual(captions["file"], "01-en.partial.srt")
        self.assertEqual(notes["file"], "02-mix.complete.json")
        srt = (self.stage / captions["file"]).read_text()
        self.assertIn("00:00:06,500 --> 00:00:06,700\nOriginal line", srt)
        self.assertIn("00:00:10,200 --> 00:00:10,500\nRepeated line", srt)
        self.assertNotIn("Removed line", srt)
        self.assertNotIn("Spans an edit", srt)
        self.assertEqual(
            [i["state"] for i in captions["items"]],
            ["automatic", "confirmed", "unresolved", "omitted"],
        )
        self.assertEqual(
            captions["items"][1]["source"], {"start_ms": 5200, "end_ms": 5500}
        )
        self.assertEqual(
            captions["items"][1]["destination"], {"start_ms": 10200, "end_ms": 10500}
        )
        self.assertIsNone(captions["items"][2]["destination"])
        rows = json.loads((self.stage / notes["file"]).read_text())
        self.assertEqual([i["id"] for i in rows], ["b", "a"])

    def test_omitted_unresolved_cue_completes_track_without_fabricating_timing(self):
        self.packet["decisions"].append(
            {"track": "en.srt", "id": "3", "action": "omit"}
        )
        counts = apply_decisions(self.project, self.packet, self.stage)
        self.assertEqual(counts["unresolved"], 0)
        self.assertEqual(counts["omitted"], 2)
        self.assertTrue((self.stage / "01-en.complete.srt").exists())

    def test_keep_all_subtitle_placements_counts_source_once_and_exports_in_order(self):
        repeated = self.project["tracks"][0]["items"][1]
        offers = repeated["candidates"]
        self.packet["decisions"][0] = {
            "track": "en.srt",
            "id": "2",
            "action": "copies",
            "placements": list(reversed(offers)),
        }
        counts = apply_decisions(self.project, self.packet, self.stage)
        self.assertEqual(
            counts,
            {
                "automatic": 2,
                "confirmed": 2,
                "omitted": 1,
                "unresolved": 1,
                "exported": 5,
            },
        )
        report = json.loads((self.stage / "delivery.json").read_text())
        srt = report["tracks"][0]
        self.assertEqual(srt["counts"]["confirmed"], 1)
        self.assertEqual(srt["counts"]["exported"], 3)
        self.assertEqual(srt["items"][1]["destinations"], offers)
        self.assertIsNone(srt["items"][1]["destination"])
        text = (self.stage / srt["file"]).read_text()
        self.assertEqual(text.count("Repeated line"), 2)
        self.assertIn("1\n00:00:01,200 --> 00:00:01,500\nRepeated line", text)
        self.assertIn("3\n00:00:10,200 --> 00:00:10,500\nRepeated line", text)

    def test_copies_require_all_distinct_offered_intervals_of_the_same_subtitle(self):
        offers = self.project["tracks"][0]["items"][1]["candidates"]
        row = {"track": "en.srt", "id": "2", "action": "copies", "placements": offers}
        for bad in [
            {**row, "placements": []},
            {**row, "placements": offers[:1]},
            {**row, "placements": [offers[0], offers[0]]},
            {**row, "placements": [offers[0], {**offers[1], "start_ms": 10000}]},
            {**row, "placements": [offers[0], {**offers[1], "end_ms": 16000}]},
            {**row, "placements": "multiple"},
            {**row, "track": "mix.json", "id": "a"},
        ]:
            with self.subTest(row=bad), self.assertRaises(ValueError):
                apply_decisions(
                    self.project, {**self.packet, "decisions": [bad]}, self.stage
                )
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_wrong_scope_and_tampered_project_leave_staging_empty(self):
        with self.assertRaisesRegex(ValueError, "different project"):
            apply_decisions(
                self.project, {**self.packet, "project_id": "old"}, self.stage
            )
        self.project["tracks"][0]["items"][0]["text"] = "changed after review"
        with self.assertRaisesRegex(ValueError, "identity"):
            apply_decisions(self.project, self.packet, self.stage)
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_bad_decision_rejected_before_any_output(self):
        row = self.packet["decisions"][0]
        for bad in [
            {**row, "track": "unknown"},
            {**row, "id": "absent"},
            {**row, "id": 2},
            {**row, "start_ms": True},
            {**row, "end_ms": 15001},
            {**row, "end_ms": 5},
            {**row, "start_ms": 0.25},
            {**row, "action": "omit"},
            {**row, "action": []},
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                apply_decisions(
                    self.project, {**self.packet, "decisions": [bad]}, self.stage
                )
        with self.assertRaisesRegex(ValueError, "repeated"):
            apply_decisions(
                self.project, {**self.packet, "decisions": [row, row]}, self.stage
            )
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_invalid_project_structure_identifiers_and_output_names(self):
        for key, value in [
            ("name", "../escape.srt"),
            ("name", r"..\escape.srt"),
            ("name", "C:escape"),
            ("name", "mix.json"),
            ("kind", "script"),
            ("items", "bogus"),
        ]:
            project = handoff()
            project["tracks"][0][key] = value
            digest = project_id(project["map"], project["tracks"])
            project["project_id"] = digest
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                apply_decisions(
                    project, {**self.packet, "project_id": digest}, self.stage
                )
        project = handoff()
        project["tracks"][0]["items"][1]["id"] = "1"
        project["project_id"] = project_id(project["map"], project["tracks"])
        with self.assertRaisesRegex(ValueError, "unique"):
            apply_decisions(
                project,
                {**self.packet, "project_id": project["project_id"]},
                self.stage,
            )
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_existing_files_and_symlinks_are_not_followed_or_overwritten(self):
        marker = self.stage / "delivery.json"
        marker.write_text("keep")
        with self.assertRaisesRegex(ValueError, "already exists"):
            apply_decisions(self.project, self.packet, self.stage)
        self.assertEqual(marker.read_text(), "keep")
        self.assertEqual(list(self.stage.iterdir()), [marker])
        marker.unlink()
        external = self.root / "outside"
        try:
            marker.symlink_to(external)
        except OSError:
            self.skipTest("Symlinks unavailable on this runner")
        with self.assertRaisesRegex(ValueError, "already exists"):
            apply_decisions(self.project, self.packet, self.stage)
        self.assertFalse(external.exists())
