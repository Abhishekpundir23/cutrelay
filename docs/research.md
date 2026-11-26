# Why revisit picture changes?

A translator can finish a subtitle track and still have work left when the picture changes. An editor can move a whole scene, repeat a shot as a flashback, or remove a line of dialogue. The approved words and the review notes still belong to the production. The old timecodes belong to the old cut.

## What existing products establish

| Primary source | What it establishes |
| --- | --- |
| [CaptionHub, alternate versions](https://support.captionhub.com/projects--users/unCB1SZ9QdVYUcKQ3Egw28/alternate-versions/9abUcrSiDmcCkuegYFDcMj) and [caption realignment](https://support.captionhub.com/creating-and-editing-captions/uz47hySTrT5PGcSv3hNgUj/re-align-captions/fUs5hTUAwXVNSspwPPyx5y) | Caption vendors explicitly support revising timed text when a source video changes. |
| [Avid and The Cargo Cult, Matchbox](https://www.avid.com/fr/resource-center/matchbox) | Sound editors already use picture comparisons and reconforming in professional post-production. |
| [Sushi.Net](https://github.com/maxpiva/Sushi.Net) | Open-source tools can already reuse a shift script across subtitle tracks. |
| [AVSync](https://github.com/stinkybread/avsync) | Visual scene anchors also have open-source precedent in synchronization across different editions. |

## Product decision

Start with translators, independent editors and reviewers who receive two rendered cuts plus timecoded work. A useful handoff is a single offline review page showing both pictures, which notes can move automatically, and which decisions need an editor. A duplicate scene should yield two visible choices. A cue crossing a cut should retain its original text for review. Other tools can reuse the same millisecond map.

We considered photo-library migration and CI cache planning. The former needs independent inventories from both services to establish whether album membership survived. The latter needs historical cache events and counterfactual execution times that a current cache listing cannot recover. An edited film offers an independent test we can run now: render a controlled recut, withhold its edit list, and measure what the matcher gets right.

## What would change the decision

An editor can try the software with two actual production revisions, at least one subtitle track, and their usual method as a baseline. Measure false automatic transfers first, then time spent reviewing the whole handoff, including unresolved cues. Capture whether the editor would reuse the map for a second language or department. The public film benchmark establishes technical behavior on known edits. Adoption, time savings on a production, and willingness to pay remain open questions.
