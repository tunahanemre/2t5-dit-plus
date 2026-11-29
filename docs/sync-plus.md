# 2T5 SYNC+ (backend notes)

Spec: `the maintainer's design notes` (v2). Contract for the page: `docs/SYNCPLUS-API.md`. The Go shell: `docs/sync-plus-shell.md`.

## What runs

* The app (`app/sync`, "2T5 SYNC+.app") starts a private child: the installed DIT+ server (`the installed Python and server.py`) with `DIT_SYNC_ONLY=1` and a scrubbed environment.
* In that mode `server.py` runs `main_sync_only()` / `boot_sync_only()`: the database and the sound/video sweeps only. No volume watcher, offload, disk index, dual-active, replication (no `repl_*` triggers, no role is seeded), slate agent, tailnet listener, first-run check, group, home copy or clearance. `_live()` is true; `/api/sp/*` is exempt from the 409 and cookie gates (the shell token is its credential); every other `/api/*` route answers 404.
* The port is an ephemeral one chosen by the shell (never 2560 or 2561, which are the DIT+ servers). `/api/health` answers `sync_only`, `protocol` (`syncplus-1`), `nonce`: the shell checks all three against `sync-plus.pid` before it sends the token.

## Where it keeps its data

`~/Library/Application Support/2T5 SYNC+/` (set by `DIT_STANDALONE_DIR`; `DIT_DATA`, `DIT_STATE_DIR` and `DIT_DB_PATH` must resolve inside it, or the service does not start):

```
sync-plus.db                the private database (sessions = project rows; clips; sync results; track rows)
sync-plus.token/.port/.pid  per launch, 0600, deleted on a clean stop. Never the Player's standalone.token.
thumbs/ reports/ logs/      cache: thumbnails, waveform previews, audio previews (purgeable); logs/server.log rotates
```
SYNC+'s extra tables (private DB only): `sp_session`, `sp_dailies`, `sp_log` (Undo, 50 steps), `sp_track_auto`. Track existence/order is `track_name` rows of scope `lane` (the same store in DIT+).
Uninstall: Settings > `Remove SYNC+ data...` deletes the contents of that folder. Dragging the app to the Trash leaves it. Exports and your media are never part of it.

## Reading in place

Each add makes one pseudo job per (folder, recording date): state `inplace`, one `job_dest` (role A, the folder's realpath), one `job_file` per media file with `src_hash = "inplace:<size>:<mtime_ns>"` (a replaced file changes it; `Refresh changed files` re-reads it). No row is ever a copy: nothing here can say "safe to format". The only writes are the data folder and the export folder the person chose. `ffmpeg`/`ffprobe` get `-protocol_whitelist file` (`syncplus.guard_argv`, installed as a `subprocess` wrapper in this mode).
an off-limits drive is refused as a source; every other drive is a read-only source and never a write target.

**Camera against camera (no recorder needed).** Every clip of every camera is compared with the clips of every OTHER camera by its sound alone: no date, timecode or shoot day decides whether two clips are compared (`dit/camalign.py`, `multicam.candidates`). The search is the one camera-to-recorder uses (`avsync.wave_align`): the shorter clip's whole audio against the other's whole audio at every shift where they overlap, the evenly spaced stretches of the clip each aligned on its own and counted, the tie-break and the "ambiguous: check" state. Camera against camera adds one rule for music that repeats exactly (a sampled loop): a second shift at which two or more stretches fit and nearly all of them agree is ambiguous too, and nothing is placed on a guess. Each clip's audio is read ONCE (16 kHz mono, 16-bit, in memory, `camalign.CAP_BYTES`), then all the pairs run from memory: about 75 s for 48 clips and 2.5 hours of audio on this Mac (the drive reads are on top). Clips of one camera are never placed on top of each other (`multicam.OVERLAP_TOL_S`: an edge that would is refused and the clip says why), a 360 take's second lens file sits where the first does, and clips that only line up with each other (no clock, no recorder) form an island: matched to each other, laid out one island after the other. BRAW sound is read as sound like any other camera's (`.braw` is no longer in `avsync.NO_AUDIO_DECODE`). `tests/test_syncplus_cam2cam.py`.

**What a camera file is read for (sound only).** Adding a clip reads its container header once (one `ffprobe`, shared by the quick look and the clip record, `meta.ffprobe_json`), the few frames of its thumbnails (seek first, one decode each) and nothing else of the picture. Sync reads the camera's AUDIO stream and nothing of the picture: `-vn -sn -dn`, so the demuxer skips the picture data, `-blocksize 4096` (an MP4 that interleaves its audio in small pieces, like an Insta360 `.insv`, is not read 32 KB per piece) and, for the mov / mp4 family, a 32 KB stream probe. The audio is decoded in ONE pass; the fine stage cuts its stretches from the blocks of that pass (kept in memory up to 400 MB, `avsync.PCM_KEEP_BYTES`) instead of reading the file again. `tests/test_syncplus_audio_only.py` pins it.

## Track model

* Auto-sort is virtual (nothing written). A hand placement writes exactly one clip user field: `angle` (video), `lane` (sound), `bound_angle` (sound bound to one camera). Present = locked.
* `names.angle_of(m, card)` reads `angle` first, else the original `camera_label` (so `<Angle> | <file>` names still appear for a placement). `avsync.recorder_key` returns `user:<lane>` for a placed sound file and `_unit_known` is false for those keys (an overlapping second file gets a `#2` lane). `avsync._sig` includes the three fields.
* Every edit is a list of ops (`field`, `lane`, `name`) with an inverse: SYNC+ stores it in `sp_log`; the DIT+ page keeps it for the window.

## Exports (`dit/nle.py`)

`nle._track_el` is the ONE place that writes a `<track>` and its name (`TRACK_NAME_ATTR = "MZ.TrackName"`); `nle._marker` writes markers; `SEQ_START` is 01:00:00:00; `seq_rate` picks the most common rate. Change the carrier or the per-track structure there once the PluralEyes reference XML is read.
