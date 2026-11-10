# Finding Objects in Clips (Object Finder)

2T5 DIT+ includes an optional, on-device object finder powered by `LocateAnything-3B`. It inspects sampled frames from player proxies or verified backup copies on this Mac and indexes objects, people, vehicles, animals, everyday items, and slates for search, collections, reports, and NLE hand-off files.

## Safety guarantees

- **Card safety first:** The object finder never reads a camera card, never modifies or deletes any media file, and pauses immediately whenever a card offload, verification, player scrub, or dailies job is active.
- **100% local after setup:** Frames, labels, and bounding boxes never leave your Macs. When two Macs are paired in dual-active mode, only compact label/box database rows sync over your group link.
- **Honest labeling:** Every surface carries the reminder: *"AI-estimated, not verified. Not found is not proof of absence."* Partial runs always show the exact percentage of analyzed frames.

## One-click start and in-app setup

Press **Find objects** in any of three places:

1. **Clips toolbar** (or **Setup -> Project**) to analyze every un-analyzed video clip in the project.
2. **Any clip card** (or clip **Details** drawer) to analyze that clip immediately.
3. **Selection bar** in Clips to analyze the ticked clips.

There is no setup wizard or terminal step:

- If the Python environment and model weights (`~7.3 GB`) are already on this Mac, analysis starts immediately with your current settings.
- If they are not set up yet, the same button offers a single confirmation button for the model's research/non-commercial license, creates the isolated environment, downloads and hash-checks the pinned weights in the background, and then begins analyzing automatically.
- Live status appears right on the control (`Analyzing · 12% · ~18m left`), with **Pause** and **Stop** beside it. Stopping keeps every frame already analyzed.

## Settings (`Settings -> Objects`)

Settings apply per Mac, with an optional per-project override (`Use different settings for <Project>`):

- **Labels:**
  - **Full** (45 labels across 7 groups — people and animals, slate and chart, vehicles and roads, devices and hazards, everyday things, rooms and structures, nature and sky)
  - **Standard** (18 labels across 3 groups — people and animals, slate and chart, vehicles and roads)
  - **Basic** (7 labels in 1 group — people and animals, 1 prompt per frame)
  - **Custom** (pick any combination of label groups, including optional unproven set gear, and/or add your own words, 8 per prompt)
- **Frame interval:** `1 s`, `2 s`, `5 s`, `10 s`, or any custom interval (`0.5 s` to `600 s`).
- **Near-duplicate skip:** When enabled (default), frames that match the previous analyzed frame reuse its detections instead of running the model again (at least one frame every 10 seconds is still checked).
- **Schedule on this Mac:**
  - **Any time** — runs in the background whenever the Mac is awake, plugged into mains power, and idle (never on battery unless you start a clip or project explicitly).
  - **Only in these hours** — runs inside user-set time windows and days of the week, keeping the Mac awake only during open windows.
  - **Only when I start it** — runs only when you press **Find objects**.
- **Live speed estimate:** Computed directly from this Mac's measured seconds per prompt and duplicate-skip rate:
  `prompts_per_frame * (3600 / interval_s) * (1 - skip_rate) * seconds_per_prompt`.

Changing settings affects clips that have not started yet. To re-run already analyzed clips under new settings, click **Re-analyze with new settings...** on the project; the old result stays visible until the new run has covered at least as many frames.

## Searching, filtering, and viewing boxes

- **Object chips on clip cards:** Each analyzed clip shows its top labels with frame support (`car 7/9`) and coverage (`40%` while partial).
- **Search filter:** Filter the Clips view with `object:car` or `object:"steering wheel"`, or click any object chip.
- **Instant "Find in the picture" box:** Type natural phrases (`red car`, `clapperboard`); aliases map to known labels and note when attributes such as color are not indexed.
- **Collections per object:** In Clips -> **Collections**, create smart collections per detected object.
- **Player box overlay:** Open any clip in the player and press **Objects** to toggle bounding boxes on the frame nearest the playhead.

## Reports and NLE exports

- **Card, Clip, Thumbnail, Shooting-Day, and Project reports** (HTML, PDF, CSV, JSON):
  - Before analysis runs, reports state `Objects: not analyzed yet.`
  - Partial coverage displays a clear banner (`Objects: partial, analyzed 40% of frames...`) and per-clip coverage percentages.
  - **Project Object Index:** Lists clip counts per detected object (`Clips with: car 12 · person 28 ...`) with clickable links in HTML reports that open Clips filtered to that object, a clip-name table in PDF/CSV/HTML, and a **Slate and color chart flags** summary (`clapperboard` marked *found*; `color chart` marked *possible*, AI-estimated).
  - **Automatic & manual refresh:** When `Refresh the card reports with the objects when they are ready` is enabled, card and preset reports issue a new revision automatically at most twice per job (once after head frames finish on every clip, and once at 100% coverage). You can also press **Refresh reports with objects** under `Settings -> Objects -> More` at any time; earlier report revisions are always preserved.
- **ALE, Final Cut Pro, Resolve, Premiere, and EDL exports:**
  - **ALE:** Includes a `Keywords` column populated with detected object labels (`possible color chart` when gated).
  - **FCPXML (Final Cut Pro & Resolve):** Writes `<keyword>` ranges on clips with `note="AI-estimated, not verified"`.
  - **FCP7 XML (`xmeml` for Premiere & Resolve):** Writes `Objects (AI-estimated): ...` in `<mastercomment3>`.
  - **CMX 3600 EDL & JSON sidecar:** Adds `* KEYWORDS: ...` comment lines and a `keywords` array per clip.

## Troubleshooting in the app

- **Fix it:** If the model worker stalls, runs low on memory, or hits repeated errors, click **Fix it** on the status banner to restart the worker cleanly and resume from the last saved frame.
- **Check this Mac:** In `Settings -> Objects`, click **Check this Mac** to verify the model files, Python environment, free memory, and power state.
- **Show details:** Opens the recent object-finder log right inside the app window.

For local automation via the loopback agent door, see `AGENTS.md`.
