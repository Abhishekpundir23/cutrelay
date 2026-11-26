"""Exercise the shipped review workbench offline, including its batch delivery handoff."""

import argparse
import json
import os
from pathlib import Path
import tempfile

from playwright.sync_api import sync_playwright

from cutrelay.decisions import apply_decisions
from cutrelay.tracks import read_srt


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshot", type=Path)
    args = parser.parse_args()
    with sync_playwright() as runner, tempfile.TemporaryDirectory() as tmp:
        browser = runner.chromium.launch(
            channel=os.environ.get("CUTRELAY_CHROME_CHANNEL")
        )
        context = browser.new_context(
            offline=True, viewport={"width": 1440, "height": 1080}
        )
        page = context.new_page()
        errors, requests = [], []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on(
            "request",
            lambda req: requests.append(req.url)
            if req.url.startswith(("http://", "https://"))
            else None,
        )
        page.goto((ROOT / "docs/index.html").as_uri())
        page.wait_for_function(
            "['old-player','new-player'].every(id => document.getElementById(id).readyState >= 2)"
        )
        project = json.loads(page.locator("#project").text_content())
        assert len(project["tracks"]) == 3
        assert page.locator("#old-player").evaluate("(p) => p.duration") == 57
        assert page.locator("#new-player").evaluate("(p) => p.duration") == 65
        page.get_by_role("button", name="Preview candidate 1").wait_for()
        if args.screenshot:
            # Wait for a decoded frame from the review cue in each player.
            page.wait_for_function(
                "Array.from(document.querySelectorAll('video')).every(p => !p.seeking && p.readyState >= 3)"
            )
            page.wait_for_timeout(
                1400
            )  # Allow the native media loading indicator to fade.
            page.screenshot(path=str(args.screenshot))

        media_path = ROOT / "docs/demo/original.mp4"
        wrong = bytearray(media_path.read_bytes())
        wrong[-1] ^= 1
        old_src = page.locator("#old-player").get_attribute("src")
        page.locator("#old-file").set_input_files(
            {"name": "other.mp4", "mimeType": "video/mp4", "buffer": bytes(wrong)}
        )
        page.wait_for_function(
            "document.querySelector('#old-media-status').textContent.includes('differs')"
        )
        assert page.locator("#old-player").get_attribute("src") == old_src
        page.locator("#old-file").set_input_files(media_path)
        page.wait_for_function(
            "document.querySelector('#old-media-status').textContent.includes('Full file verified')"
        )
        page.locator("#keep-all-placements").click()
        with page.expect_download() as get_decisions:
            page.locator("#save-decisions").click()
        packet = json.loads(
            Path(get_decisions.value.path()).read_text(encoding="utf-8")
        )
        delivery = Path(tmp)
        counts = apply_decisions(project, packet, delivery)
        assert counts["confirmed"] == 1 and counts["unresolved"] > 0
        with page.expect_download() as get_track:
            page.locator("#export-track").click()
        srt = get_track.value
        browser_track = read_srt(Path(srt.path()))["items"]
        cli_track = read_srt(next(delivery.glob("*en*.srt")))["items"]
        assert browser_track == cli_track
        assert [
            i["start_ms"]
            for i in cli_track
            if i["text"] == "This blade has a dark past."
        ] == [21250, 59250]
        # A decision file must survive a fresh page load.
        page.reload()
        page.locator("#decision-file").set_input_files(
            {
                "name": "review.json",
                "mimeType": "application/json",
                "buffer": json.dumps(packet).encode(),
            }
        )
        page.wait_for_function(
            "document.querySelector('#notice').textContent.includes('Loaded')"
        )
        page.locator("#track-select").select_option("1")
        assert page.locator("#cue-list").get_by_role("button").count() >= 7
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate(
            "document.documentElement.scrollWidth <= window.innerWidth"
        )
        assert not requests, requests
        assert not errors, errors
        browser.close()
    print(
        "Offline review passed: playback, candidate selection, saved decisions, CLI/browser export parity, Spanish track and mobile layout."
    )


if __name__ == "__main__":
    main()
