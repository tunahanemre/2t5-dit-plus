# Sound / video sync, sound clips, NLE export, camera behaviour profiles

Scripted, free, offline: numpy + ffmpeg (+ pyaaf2 for the AAF). Install adds `numpy==2.2.6` and `pyaaf2==1.7.1` to `requirements.txt` (wheels go in `wheelhouse/`; `bin/build-wheelhouse.sh`).
Without numpy the sync still runs on timecode and slate evidence; the waveform, QC numbers and waveform thumbnails say so and are skipped.

| module | what |
|---|---|
| `dit/tc.py` | timecode label <-> frames <-> real seconds, NTSC rates exact (24000/1001), drop frame |
| `dit/bwf.py` | WAV / RF64 chunk reader: format, bext (originator, time_reference), iXML (scene, take, tape, note, circled, wild, track names, TC rate), truncation / unfinalized verdict, recorder identity |
| `dit/soundqc.py` | samples (16/24/32 bit, float), peak / RMS / LUFS (ffmpeg ebur128) per track, QC chips, waveform PNG, MP3 preview of the mix or one track |
| `dit/soundclip.py` | the clip record of a sound file (what `meta.probe` + thumbs give a video clip) |
| `dit/avsync.py` | matching: evidence, waveform alignment (envelope NCC then GCC-PHAT to the sample), drift, many-to-many links, lanes, live sweep + worker, manual pair / unpair / nudge / release |
| `dit/nle.py` | FCPXML 1.10, FCP7 XML, ALE (+ Sound TC), EDL, AAF |
| `dit/camprofile.py` | camera behaviour profiles as data: detection from card folders, marker files, metadata, naming |

## Matching
* A **link** is (video clip, sound file, `a_at_v0`, covered stretch). `a_at_v0` = the sound file's sample that coincides with the clip's first frame (negative = the file starts later).
* Evidence: timecode overlap (bext time_reference vs the clip's TC, NTSC exact), scene/take (iXML vs the clip's own slate; values copied between linked clips are marked and never count), recording-time proximity, waveform search.
* Offset: `timecode+waveform` (TC agrees with the waveform within a frame: sample-exact waveform offset, confidence >= 0.97), `waveform` (also when the TC was wrong; the note says by how much), `timecode` (no camera audio, BRAW, ...), `clap`, `camera-wav` / `camera-wav+waveform` (the camera's own WAV next to the video).
* Confidence >= 0.5 = matched; 0.25 to 0.5 = candidates (a person confirms); below = unmatched. Drift: alignment near the start and the end of takes over 45 s; > 1 frame is flagged.
* Sequential files of one recorder share a lane (end to end, the gap measured); other recorders get their own lane. Several clips can link to one WAV (A/B cameras, consecutive takes).
* Live: `avsync.sweep()` compares a fingerprint of each clip's evidence with the one stored with its last result; the Hub's worker runs it every 15 s and `avsync.kick()` wakes it (offload finished, slate/TC edited, peer rows applied, manual action). Waveform work waits while a copy is running.
* Storage: append-only table `av_sync` (auto rows and manual rows, authored by the Mac that made them, replicated like the other authored tables). Effective = newest manual (or release) row, else newest auto row. **A schema change: both Macs must run this build before they sync again** (`dual.schema_sig` differs).

## API
`GET /api/library` (clip list; every clip has `kind`, `link` {state, locked, links[], cands[]}, `sound`, `detected`, `take_flags`, `sidecars`), `GET /api/sync/state?job_id&rel`, `GET /api/sync/unmatched`,
`POST /api/sync/pair|unpair|nudge|release`, `POST /api/export/nle` {target: fcpx|premiere|resolve|avid|edl, scope}, `GET /api/export/nle/targets`, `GET /api/audio/<job>/<rel>?track=mix|N`.
Library search filters: `kind:sound qc:clipping scene:12 take:3 circled:yes wild:yes roomtone:yes track:boom recorder:zoom state:unmatched locked:yes rate:44100`.
Setting `sync_sound` (default on), `project_sample_rate` (48000).

## Known limits
* BRAW / R3D / ARRIRAW audio cannot be decoded by ffmpeg: those clips sync on timecode / slate only.
* FCP7 XML, EDL and ALE carry whole frames: a sub-frame offset is rounded (FCPXML keeps the sample).
* Edits to a clip row authored by the other Mac stay on this Mac until the existing clip-row replication carries them (unchanged behaviour of the clip table).
* The AAF is linked media written with pyaaf2 and read back; it has not been imported into Avid.
