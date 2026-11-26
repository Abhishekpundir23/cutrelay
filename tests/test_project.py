import json
import tempfile
import unittest
from pathlib import Path

from cutrelay.cli import main
from cutrelay.project import checked_map, make_project, report_html


def segment(lo, hi, target):
    return dict(
        old_start_ms=lo,
        old_end_ms=hi,
        new_start_ms=target,
        new_end_ms=target + hi - lo,
        score=0.98,
    )


def change_map():
    return {
        "schema": "cutrelay.map.v1",
        "old": {"name": "v1", "duration_ms": 10000},
        "new": {"name": "v2", "duration_ms": 16000},
        "sample_fps": 4,
        "segments": [
            segment(0, 2000, 4000),
            segment(2000, 4000, 6000),
            segment(4000, 6000, 0),
            segment(5000, 6000, 10000),
        ],
    }


def cue(ident, a, b):
    return {"id": str(ident), "text": f"Cue {ident}", "start_ms": a, "end_ms": b}


class ConformTests(unittest.TestCase):
    def test_intervals_moves_duplicates_boundaries_and_gaps(self):
        items = [
            cue(1, 1500, 2200),
            cue(2, 4000, 5000),
            cue(3, 5000, 5500),
            cue(4, 3500, 4100),
            cue(5, 9000, 10000),
            cue(6, 4800, 5200),
        ]
        out = make_project(
            change_map(), [{"kind": "srt", "name": "a", "items": items}], "Test"
        )["tracks"][0]["items"]
        self.assertEqual(
            [i["status"] for i in out],
            ["mapped", "mapped", "ambiguous", "crossing", "unmatched", "crossing"],
        )
        self.assertEqual(out[0]["candidates"], [{"start_ms": 5500, "end_ms": 6200}])
        self.assertEqual(
            out[2]["candidates"],
            [{"start_ms": 1000, "end_ms": 1500}, {"start_ms": 10000, "end_ms": 10500}],
        )

    def test_shared_destination_requires_review_even_with_one_candidate(self):
        m = change_map()
        m["segments"] = [segment(0, 2000, 4000), segment(7000, 9000, 4000)]
        tr = {
            "name": "sound.json",
            "kind": "notes",
            "items": [cue("a", 200, 500), cue("b", 7200, 7500)],
        }
        result = make_project(m, [tr], "")["tracks"][0]["items"]
        self.assertTrue(
            all(
                i["status"] == "ambiguous" and i["reason"] == "shared_destination"
                for i in result
            )
        )

    def test_picture_boundaries_and_audio_flags_are_reviewed(self):
        m = change_map()
        m["method"] = {"boundary_resolution_ms": 250}
        m["audio"] = {"status": "compared", "differences": [segment(200, 700, 4200)]}
        items = [cue(1, 200, 500), cue(2, 0, 80)]
        result = make_project(
            m,
            [
                {"name": "en", "kind": "srt", "items": items},
                {"name": "notes", "kind": "notes", "items": items},
            ],
            "",
        )["tracks"]
        self.assertEqual(
            [i["status"] for i in result[0]["items"]], ["audio_changed", "crossing"]
        )
        self.assertEqual(result[0]["items"][1]["reason"], "sample_boundary")
        self.assertEqual(result[1]["items"][0]["status"], "mapped")

    def test_invalid_map_rejected(self):
        for field, value in (
            ("new_end_ms", 99999),
            ("old_start_ms", -1),
            ("new_end_ms", 6001),
            ("score", float("nan")),
        ):
            m = change_map()
            m["segments"][0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                checked_map(m)

    def test_project_scope_and_html_raw_text(self):
        m = change_map()
        a = make_project(m, [], "</script>")
        b = make_project(m, [], "New title", {"old": "old.mp4", "new": "new.mp4"})
        self.assertEqual(a["project_id"], b["project_id"])
        self.assertIn(r"\u003c/script>", report_html(a))
        m["segments"].pop()
        self.assertNotEqual(a["project_id"], make_project(m, [], "")["project_id"])

    def test_cli_writes_review_and_keeps_input_untouched(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            m, notes, out = root / "map.json", root / "notes.json", root / "out"
            m.write_text(json.dumps(change_map()))
            notes.write_text(json.dumps([cue(1, 5000, 5500), cue(2, 250, 750)]))
            args = [
                "conform",
                str(m),
                "--notes",
                str(notes),
                "-o",
                str(out),
                "--fail-on-review",
            ]
            self.assertEqual(main(args), 3)
            self.assertTrue((out / "review.html").exists())
            exported = json.loads((out / "automatic/01-notes.partial.json").read_text())
            self.assertEqual(exported, [{**cue(2, 4250, 4750)}])
            self.assertEqual(main(args), 2)
            self.assertEqual(len(json.loads(notes.read_text())), 2)
