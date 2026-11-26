# Recut benchmark

A media-change matcher has to recover which part of the original cut appears at *each destination time*. This benchmark uses independent edits of two non-overlapping extracts from Blender's *Sintel*. Each recut contains hard edits, moved footage, a repeated source section, and footage absent from its original. The two versions use different image dimensions and H.264 quality settings.

The recipes were set before scoring. FFmpeg reads those recipes to make the videos. CutRelay receives only the original and revised videos when creating its change map. The scorer compares that map to the recipe afterward. The English and Spanish dialogue tracks share timings.

## Results

CutRelay 0.1.0, visual sequence matcher v1, 4 samples per second. We inspected the dialogue case during development to improve conflict handling. We kept the snow scene out of matcher tuning. The dialogue run also enabled audio checks, which flagged zero intervals. These are two constructed recuts of one animated film. They do not measure performance on unrelated productions, dialogue changes, dissolves, variable playback speeds, or frame-rate conversion.

| Measure | Dialogue (published demo) | Snow (separate, held-out footage) |
| --- | ---: | ---: |
| Recuts scored | 65.00 s | 48.50 s |
| Retained destination time, including repeat placements | 59.00 s | 44.00 s |
| Exact and uniquely mapped retained time | 51.50 s | 44.00 s |
| Correctly unmapped new footage | 6.00 s | 4.50 s |
| Missed retained time | 7.50 s | 0.00 s |
| Ambiguous retained time | 0.00 s | 0.00 s |
| Confidently wrong destination time | 0.00 s | 0.00 s |
| Exact answer across **all** destination cells | 88.46% | 100% |

CutRelay automatically transferred 5 of the 12 cues in each language. All ten exported subtitle entries preserved the source wording, and their exact start and end times agreed with the edit list. Eight cues per language had one complete placement and no partial or repeated copies. Three of those eight were sent to review. The other four cues in each track required an editorial decision. All four review notes went to the editor, including one eligible for automatic transfer. The picture matcher left 7.5 seconds of retained dialogue footage unmapped.

Both results files contain media SHA-256 values, per-placement coverage, and the numeric breakdown. The dialogue result includes the caption and note evaluation. [Dialogue results](dialogue-results.json) · [Snow results](snow-results.json)

## Reproduce

From the repository root with CutRelay installed, FFmpeg with the H.264 and AAC encoders available on PATH, and Python 3.10 or newer:

```sh
cutrelay compare docs/demo/original.mp4 docs/demo/recut.mp4 \
    --track docs/demo/en.srt --track docs/demo/es.srt --notes docs/demo/notes.json --check-audio \
    -o /tmp/cutrelay-dialogue
python3 benchmarks/score.py benchmarks/truth.json /tmp/cutrelay-dialogue/change-map.json \
    --project /tmp/cutrelay-dialogue/project.json --sources docs/demo
```

The second case uses a different scene from the same film. Run the following to rebuild it:

```sh
python3 benchmarks/sintel.py --cache /tmp/cutrelay-sources --out /tmp/cutrelay-snow --variant held-out
cutrelay map /tmp/cutrelay-snow/original.mp4 /tmp/cutrelay-snow/recut.mp4 -o /tmp/cutrelay-snow-map.json
python3 benchmarks/score.py benchmarks/held-out.truth.json /tmp/cutrelay-snow-map.json
```

To regenerate the published footage and the two clipped translations, run `benchmarks/sintel.py` with `--variant dialogue` and a separate output directory. The builder downloads the first 256 MiB of the official movie plus its original English and Spanish SRTs. Each source is checked against its SHA-256. Output encode bytes can vary with FFmpeg/libx264 versions. The checked-in media was generated with FFmpeg 9.0.2.

## Scoring

Timeline intervals are half-open. At the midpoint of every 50 ms destination cell, the evaluator compares the full set of predicted source offsets to the true set, with **zero offset tolerance**. Every cut and predicted boundary in the reported cases falls on this grid. A cell passes only when the sets coincide. This counts an ambiguous answer against exact accuracy even if it contains the right source time. The new footage legitimately has no source time. Every appearance of repeated footage is scored separately.

Candidate precision counts correct retrieved offsets divided by all retrieved offsets. Candidate recall counts retained cells for which any candidate is correct. Unique recall counts retained cells for which the correct candidate is the only candidate. The JSON gives the duration of each outcome and separate scores for each true placement.

For each tracked cue or note, the scorer checks its entire original interval against the true edit list. Automatic transfer is eligible only when there is exactly one complete destination placement and no distinct partial copy. A mapped item passes if its exact output start and end match that eligible placement. The score reports both wrongly auto-placed and unnecessarily deferred items. The snow excerpt contains no dialogue cues in the supplied subtitle tracks, so only its picture is scored.

## Source and license

*Sintel* (2010), **© copyright Blender Foundation | [durian.blender.org](https://durian.blender.org/)**. The excerpts and subtitle tracks retain [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/). [Blender's license and attribution terms](https://durian.blender.org/sharing/) · [Official download page](https://durian.blender.org/download/) · [Subtitle-specific copyright notice](https://media.xiph.org/sintel/subtitles/README.txt)

| Source | Pinned SHA-256 |
| --- | --- |
| First 268435456 bytes of [official film MKV](https://download.blender.org/durian/movies/Sintel.2010.1080p.mkv) | `721f05d4a0f60ec734f2ad5f078ebe41b97a115b8c3e5b3a44cdf7b19ea745f4` |
| [Official English subtitles](https://durian.blender.org/wp-content/content/subtitles/sintel_en.srt) | `4ed7e1f1bc5ff69fe33606960e4c048ba6766237bf33b132fef76e1a92cb64b2` |
| [Official Spanish subtitles](https://durian.blender.org/wp-content/content/subtitles/sintel_es.srt) | `02672e534f02321121ea2b8cc7fdac634112b6689021d1f8ed01ed26adc0e639` |

For the dialogue fixture the original film interval is 01:44–02:41, with six seconds from 01:17 inserted in the new cut. For the snow fixture the original is 00:18–01:07, with a 4.5-second insert from 01:10.750. Both are downscaled and re-encoded. See the [dialogue](truth.json) and [snow](held-out.truth.json) recipes for the exact edit boundaries.

## Recut between sample instants

A third test made five picture placements with shifts between the default four-per-second sampling instants. It then replaced two four-second intervals of audio while preserving the compressed picture. At the centers of 913 retained destination frames, 616 placements were within 125 ms, 295 were unresolved, and two landed in a different shot immediately following a cut. For the 77 inserted frame centers, the matcher produced zero placements.

The preserved soundtrack raised zero alerts. Of 192 frame centers with replaced sound, the picture map covered 96. The sound comparison flagged 87 of those and three unchanged centers just before a replacement. Sound checks operate only where the picture map establishes a correspondence.

Run `python benchmarks/offgrid.py --work /tmp/cutrelay-offgrid` from an installed checkout to recreate the experiment from the bundled original. [Full results](offgrid-results.json)

## Independent live-action footage

A fourth recipe uses a 72-second extract of *Tears of Steel*, filmed with real actors, and a separate insert from the same film. The live-action review used the frozen matcher and synthetic editorial notes, with the recipe fixed before matching. In the 57.625-second recut, 1,107 of 1,280 retained frame centers had a unique match within 125 ms. The matcher abstained on 168 and exceeded 250 ms error on five. It left 102 of 103 insert frame centers unmapped. Thirteen of 17 eligible notes were automatically placed within 125 ms, and 23 of 36 total notes went to review.

Run `python benchmarks/live_action.py --help` for the configurable work directory and source download. The result file records the download URL, source checksum, exact frame recipe and the wrong placements. Video files from this experiment are excluded from the distribution. [Results](live-action-results.json) · [Film and attribution](https://mango.blender.org/about/)
