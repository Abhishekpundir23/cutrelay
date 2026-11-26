# CutRelay

**Keep the work when the picture changes.** CutRelay compares two rendered video edits and carries subtitles and timecoded review notes onto the new timeline. It builds one reusable change map for every language and department. An offline workbench lets an editor audition uncertain placements in both cuts and choose what ships.

[Open the Sintel workbench](https://abhishekpundir23.github.io/cutrelay/) · [Download the offline demo](https://github.com/Abhishekpundir23/cutrelay/releases/download/v0.1.0/cutrelay-sintel-demo.zip) · [Inspect the benchmark](benchmarks/README.md)

[![CutRelay comparing the same line in two Sintel edits, with timelines and two possible subtitle placements](docs/workbench.png)](https://abhishekpundir23.github.io/cutrelay/)

*Footage and adapted subtitles from Sintel. © copyright Blender Foundation | [durian.blender.org](https://durian.blender.org/). [CC BY 3.0 and excerpt credits](docs/demo/CREDITS.md).*

## Try the editorial decision

The first English subtitle starts at **00:03.250** in the old cut. The editor reused that footage twice. In the new cut the line could begin at **00:21.250** or **00:59.250**. Open the demo and click **Preview** on each candidate. Keep one placement, or keep both if both performances need subtitles. Export the English track or save the decision and finish the remaining cues later. The Spanish track and the editor’s notes use the same picture map.

## Use your own footage

Install Python 3.10 or newer and [FFmpeg](https://ffmpeg.org/download.html), including `ffprobe`. Install the tagged wheel in a Python environment:

```sh
python -m pip install https://github.com/Abhishekpundir23/cutrelay/releases/download/v0.1.0/cutrelay-0.1.0-py3-none-any.whl
```

Build a handoff with an old render, a new render, and any number of original tracks:

```sh
cutrelay compare original.mp4 recut.mp4 \
  --track english.srt --track spanish.srt --notes editor.json \
  --check-audio --include-media --title "Episode 4 · Picture revision" -o review-v2
```

Open **review-v2/review.html** locally. The workbench runs in a browser and the matcher runs on your machine. The command writes the picture map, the review project, and automatic exports. Files with unresolved items include `.partial` in their names. The review project retains all the source cues.

- **`--check-audio`** also compares sound in matched picture intervals. A substantial sound change sends the affected subtitle for review. It can flag music or effects as well as speech. Both renders need a readable audio stream for this option.
- **`--include-media`** copies the videos into the review folder. For large renders, leave it off and use **Choose video** in each monitor to attach the local files. When Web Crypto is available, the workbench checks the full hash for files up to 16 MiB, or compares file size and three hashed samples for larger renders. MP4 with H.264 picture and AAC sound works in the demo.
- **`--fail-on-review`** writes the handoff and exits with code 3 when a cue still needs an editor. Successful commands exit 0. Invalid input or processing errors exit 2.

### Carry the approved work into delivery

Use **Save decisions** in the workbench. Apply that file to all tracks in a batch:

```sh
cutrelay apply review-v2/project.json review-decisions.json -o delivery --fail-on-review
```

Use the downloaded decision filename in place of `review-decisions.json`. Delivery contains the retimed tracks and a JSON manifest explaining which cues were automatic, confirmed, omitted, or unresolved. Decisions carry the identity of their source project. All output commands take a new destination.

### Reuse a map for another language

```sh
cutrelay map original.mp4 recut.mp4 --fps 4 -o picture-map.json
cutrelay conform picture-map.json --track japanese.srt -o japanese-review
```

Subtitles use UTF-8 SRT. Notes use a JSON array with interval times in milliseconds relative to the start of the old video:

```json
[{"id":"mix-18","start_ms":3250,"end_ms":6500,"text":"Check the level of this line."}]
```

## How it decides

CutRelay samples picture frames, computes coarse luminance and color features, and indexes perceptual hashes. A sequence of corroborating frames establishes a run with a constant time shift. Runs can occur in a different order or have multiple destinations. Regions with weak evidence can stay blank. Maps record the media hashes, intervals, sampling resolution, and matching method. [Example map](docs/demo/change-map.json)

A cue can move automatically when its entire interval has one supported destination. Competing origins, partial repeats, intervals across cuts, and cues close to estimated boundaries go to review. At the default four samples per second, CutRelay reserves half a sample on either side of a matched-span boundary. A sound comparison can also veto an automatic subtitle placement.

## What the tests actually show

We created two controlled recuts of Blender’s *Sintel*. The matcher received only the videos. An independent scorer compared its output against the edit recipes, including inserted footage and duplicate placements.

| Test | Measured result |
| --- | --- |
| Dialogue recut, 65 s, used during development | 51.5 of 59 retained seconds matched uniquely at the exact offset. All 6 inserted seconds stayed unmapped. The matcher abstained on 7.5 retained seconds. |
| English and Spanish subtitles | 10 of 24 cues transferred automatically. Every automatic cue retained its wording and matched the edit list’s exact in/out times. The other 14 went to review. |
| Second scene, 48.5 s, held out of matcher development | All 44 retained seconds and all 4.5 inserted seconds agreed with the edit list. |
| Cuts between sampling instants, 24 fps source | Of 913 retained frame centers, 616 mapped within 125 ms, 295 received no match, and 2 were assigned to the wrong shot next to a cut. All 77 inserted frame centers stayed unmapped. |

The same frozen matcher was also tested on a separate live-action film, *Tears of Steel*. Of 1,280 retained frame centers, 1,107 mapped within 125 ms, 168 were unresolved, and five mapped to the wrong time by more than 250 ms. One frame from an insert also received a spurious match. Thirteen of seventeen eligible synthetic notes were automatically placed within 125 ms. [Independent live-action results](benchmarks/live-action-results.json)

 The release is an **editorial review tool**. Fast cuts, repeated or static images, reframing, changed playback speed, and dialogue revisions need human judgment. The optional sound check measures spectral differences and has no linguistic understanding. [Benchmark methods](benchmarks/README.md) · [Off-grid results](benchmarks/offgrid-results.json) · [Product research and prior art](docs/research.md)

## Develop

```sh
python -m pip install -e '.[browser-tests]'
python -m unittest discover -s tests
python scripts/build_demo.py
python -m playwright install chrome
CUTRELAY_CHROME_CHANNEL=chrome python scripts/browser_check.py
```

The source is MIT-licensed. The film excerpts, film imagery and adapted translations have separate attribution terms. [Code license](LICENSE) · [Media credits](docs/demo/CREDITS.md)
