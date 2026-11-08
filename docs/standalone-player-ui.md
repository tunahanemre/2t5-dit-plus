# 2T5 DIT+ Player window: the UI and the routes it is built against

Branch `feature/finder-open-ui`. Page: `ui/standalone.html` (+ `solo.js`, `solo-shim.js`, `solo.css`; it reuses `player.js`, `player-gl.js`, `proxies.js`, `kit.js`, `theme.js`, `brand.css` unchanged except the small marked `SOLO` hooks).
The backend's own contract is `docs/standalone-player.md` on `feature/finder-open`; **this page was written before that file existed, so every route below is an ASSUMPTION and a one-place adapter** (`base()` / the `api('/standalone/...')` calls in `ui/solo.js`). Reconcile when the backend contract lands.

The window is the player. It never opens the main DIT+ window, has no project, card or offload screen, no link into DIT+, and no "Add to a project".

## Page
`/standalone.html?id=<clip id>` (the clip to show first; the rest comes from the session).

## Routes used (all JSON under `/api`, loopback only)
| route | answer |
|---|---|
| `GET /standalone/session` | `{items:[item], current}`: every clip the window has been asked to open (polled every 3 s while visible, so a second Finder open lands in the same window) |
| `POST /standalone/open {paths}` | `{items:[item], skipped}`: a file or a folder (a folder adds every playable clip in it). The native shell calls it with Finder / drop paths (Wails `OnFileDrop`) |
| `POST /standalone/forget {ids}` | remove from the session |
| `GET /standalone/<id>/play` | the same document as `GET /clips/<id>/play` (docs/player-api.md) plus `name`, and `needs` (the first-run gate object) when `status == "needs_decoder"`; `audio[]` already contains the sound the backend found beside the clip (same name, matching TC, GoPro WAVs) unless setting `player_find_sound` is false |
| `GET /standalone/<id>/frame?f=&w=`, `POST /standalone/<id>/proxy` | as the clip routes |
| `POST /standalone/export` | body of the dailies maker (`preset`, `clip_ids`, `dest`) plus `range {mode: whole | marks, in_frame, out_frame}`, `out_dir`, `name` (empty = the source name): `{ok, job:{id}}`; progress through the normal `GET /api/queue`, Stop / Pause / Cancel through `/api/queue/<id>/...` |
| `POST /standalone/reveal {job_id, path}` | Show in Finder |
| `GET /standalone/folders?path=` | `{path, parent, dirs:[name], home}` for the in-page folder picker (no native dialog); `POST /standalone/mkdir {path, name}` |
| `GET /api/luts`, `GET /api/state` (`settings`), `POST /api/settings`, `GET /api/setup/deps`, `POST /api/setup/deps/<id>/install` | existing |

`item` = `{id, name, path, dir, duration (s), fps, codec, tc, camera, res, mtime, sound_count}`.

## Settings keys (shared with DIT+ where the key already exists)
`power_saver`, `power_saver_auto` (existing). New, plain keys the server must accept in `config.DEFAULTS` or they are silently ignored: `player_export_dir` (default `~/Movies/2T5 DIT+`), `player_export_preset`, `player_find_sound` (true), `player_default_for_raw` (false; the backend/Go side registers or releases the file types), `lut_library_dir`, `player_default_lut`.
Browser-side, same keys as the in-app player (so both stay in sync on this Mac): `dit-pl-view` (zebra level, skin zebra, peaking), `dit-pl-ov` (overlay sets), `dit-pl-aud`, `dit-px-last` (last export preset), theme `dit-theme`.

## What cannot work without a project
Flag / rating / Circle take / scene / shot / take / episode fields (hidden), the slate fields, Match pairing of recorder files (replaced by "sound found beside the clip" and a dropped WAV, lined up by its BWF timecode, else started with the picture), "Add to a project".

## Keys
All of the in-app player (Space, J, K, Shift+L, arrows, Shift+arrows, I / [ , O cycles overlays, ] or Shift+O, R, X, A, L, F, Z, P), plus Cmd+E export, Cmd+P playlist, Cmd+, settings, Cmd+Up / Cmd+Down (or Cmd+[ / Cmd+]) previous / next clip. In the playlist: Up / Down, Enter, Space (select), Delete, Alt+Up / Alt+Down (reorder), Cmd+A.
Tests: `tests/ui_solo.py` (real server for the files, the routes above mocked).
