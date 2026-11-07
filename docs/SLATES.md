# Slate reader (2026-11-08)



After a clip is copied and verified, the app looks for a clapperboard in it, in the background, and fills the clip's EMPTY scene / shot / take from it. Setting **Read slates**
(Setup tab, "Slates", next to the key-rotation switch), ON by default.

## What it does
1. **When.** The copy chain calls `slatereader.schedule()` once a job's metadata is built (`chain._settle`). One daemon thread, `nice 12`, waits while ANY job is `running`, so the offload is never slowed. It reads the verified copy, never the card. Each clip is scanned once (`slate_scan` table, local, not synced); POST `/api/job/N/slates` reads a job again.
2. **Frames.** Video clips only (stills, audio and R3D / ARRI / Canon RAW are skipped: no decoder here). First 10 s and last 10 s, 2 frames per second, 1280 px, through ffmpeg pipes (nothing is written to disk, nothing to delete). BRAW: `tools/dit-braw-frame.cpp`, built against the SDK in /Applications (ffmpeg cannot decode BRAW; the thumbnail path skips it). A clap in the audio (8 kHz, 10 ms windows) decides which frames are read first; a denser look (6 fps) around it if nothing was found.
3. **OCR.** Native macOS Vision (`tools/dit-slate-ocr.swift`, adapted from an internal OCR script): free, offline, word boxes, handwriting. A frame whose words contain slate labels (EN: SCENE/SC, SHOT, TAKE/TK, ROLL, CAM(ERA), PROD, DIRECTOR/DIR, DOP, DATE, TC; TR: SAHNE, PLAN, CEKIM/CEK, KAMERA, YONETMEN, TARIH, PROJE; Turkish letters folded; one wrong letter forgiven in long labels) is a slate frame. Upside-down boards: a frame that shows labels but no values is read again rotated 180 degrees.
4. **Values by position** (`dit/slateparse.py`): glued to the label (SC12), the word to its right, or the word below it; all label / value pairs of the board matched at once, cheapest first, each word used once; the value must fit the field (scene 12A, 73/74; take a number or one letter; date). A value that ends on `/` or `-` is half a value and is not read. Fields the board prints but this reader does not keep (SLATE no., FPS, DISC ...) claim their own value so it is not taken for the scene.
5. **A second look** at frames that showed labels but lost a value (a lone digit is what OCR drops first): the frame is cut again at 2560 px, read plain and with more contrast. At most 2 frames.
6. **Consensus.** Readings of the same slate vote per field; a value with half the votes or less is dropped; confidence = mean of the readings x their share (x 0.85 when read once). Two readings agreeing on a complete slate stop the scan.

## What is written
* `user.scene / shot / take` = `{"v", "ts", "by", "src": "slate", "conf"}` **only where there is no entry yet and the camera file itself carries no value**. A value a person typed, or cleared, is never touched; typing over a slate value removes the mark (`src`), and a later re-read never changes it. The Clips row shows `Scene 12A  from slate` (dashed chip, tooltip with the confidence) and, in the editor, the slate frame and "read from the slate".
* `slate_read` in the clip record: region (head / tail), time, upside down, labels, every field read with confidence / votes / how (glued, right, below), roll / camera / date / production / director / DOP / timecode (kept, not written into fields), the raw OCR text, the filled list, a 480 px thumbnail (`thumbs/<job>/<hash>-slate.jpg`, upright even when the board was upside down).
  Flat copies for other readers: `slate_read.scene / shot / take` (the values), `clap_s` and `clap_frame` (the audio clap in the region the slate was found in, when there was one; used by the sound-sync work, which reads `meta["slate_read"] = {scene, shot, take, clap_frame}`).
* No slate: nothing at all in the clip, no alert, no event.

## Dual-active
The record is authored by the Mac that offloaded the clip and travels like every clip row (change-log trigger on UPDATE). The slate thumbnail is fetched by the file sync (`sync_files`). On receipt, `dual._merge_clip_user` keeps a value typed on THIS Mac: a slate value never beats a typed one whatever the stamps; otherwise newer stamp per field.

## Limits (measured, see the report `agent-hub/reports/2026-11-08-backend-agent-dit-slate-reader.html`)
Vertical (90 degree) labels, Cyrillic boards, faint chalk and half-lost values (73/74) are not read; a lone handwritten digit is the usual miss. Roll / camera / date are read but not written into fields (the app has no such clip fields; they are in `slate_read`).

## Files
`dit/slatereader.py` (frames, worker, write rules), `dit/slateparse.py` (labels, positions, values), `tools/dit-slate-ocr.swift`, `tools/dit-braw-frame.cpp`, built into `<state>/tools/` by `bin/install.sh` (or on first use). Tests: `tests/test_slate_reader.py`, fixtures `tests/slate_fixtures.py`, `tests/make_slate_fixtures.py`, measuring script `tests/eval_slate_reader.py`.
