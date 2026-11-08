# 2T5 DIT+ Player: standalone playback of files opened from Finder (feature/finder-open)

The Player is a SMALL SEPARATE APP ("2T5 DIT+ Player", bundle id `com.2t5.dit-plus-player`). Double-click, Open With or a drop on its Dock icon opens ONLY the Player window. The main DIT+ window is never opened. The Player has the same features as the in-app player (look A, frame-exact stepping, LUTs, audio sync, proxies) and runs on the same background service (the launchd server). Quitting the Player leaves the service and everything else as it was.

ONE window, ONE playlist (a drawer on the left). Several files, a folder, several Finder opens in a row: all go into that one playlist.

## How a file reaches the page
```
Finder -> Player (Go shell, one instance) -> POST /api/standalone/open {paths}  (shell only; header token)
       -> window shows /standalone.html  (the shell's proxy adds the token header to every /api/standalone/* request)
page   -> GET /api/standalone/playlist, /{id}/play, /{id}/frame ... (no token in the page, none in URLs)
```
The page never sees the token and never sends a path to a media route. Only the shell opens paths (Finder events, drops, the folder dialog).
The page calls the shell for native things through the bound object `window.go.main.Shell` (all return promises): `PickFolder(defaultDir) string` ("" = cancelled; the export folder: put it in the export body or POST it to `/settings`), `PickFiles() []string` (Open dialog; the page then POSTs the paths to `/open`), `PickOpenFolder() string` (a folder of clips; POST it to `/open`), `PickSounds() []string` (sound dialog; the page POSTs each path to `/{id}/sound`), `PickLutFolder() string` (POST it to `/settings` as `lut_library_dir`), `Reveal(path)` (Finder), `Quit()`. Menu: File > Open (Cmd-O), Open Folder (Shift-Cmd-O; the shell queues those itself).
Paths from the page: the shell's proxy lets `POST /open {paths}` and `POST /{id}/sound {path}` through ONLY when every path was just chosen in one of those native dialogs (the dialog "grants" the paths for one use, 10 minutes); any other path, or a second use, answers 403. A page that has no shell (a plain browser) simply cannot open files. There is no folder-listing route (`/standalone/folders` does not exist and will not: it would be a directory listing of the whole disk for anything holding the token); the native dialogs replace it.
Exports have Stop, retry and remove, no pause: Stop kills the encode and removes the half file, Power saver and a running card copy hold the queue by themselves (state `waiting`).
Events from the shell (Wails runtime `EventsOn(name, cb)`): `standalone:playlist` (the playlist changed: reload `GET /playlist`), `standalone:sound` (a sound was attached: reload `/play` of the current clip), `standalone:error` (the shell could not reach or start the service: reload the page to see the plain reason page).
The page cannot invent a path: see "Paths from the page" below. Finder events and window drops are handled by the shell itself; `POST /{id}/sound {aid}` (a candidate) needs no path and is fine from the page.
Dropping files on the window: the shell receives the paths (Wails file drop). Audio files (.wav .bwf .aif .aiff .mp3 .m4a .flac .caf) are attached as sound to the CURRENT clip; anything else is opened into the playlist. Several Finder opens within 250 ms become one `open` call (one playlist, one window).
Window start page: the shell serves `/` as `/standalone.html` (the frontend page; static files of the service's `ui/` folder). If the service is down or not set up, the shell shows its own plain reason page with "Try again".
Files in `~/Library/Application Support/2T5 DIT+/`: `standalone.token` (0600), `standalone.port`, `player-settings.json`, `player-presets.json`, `player-playlist.json` (+ `.last.json`), `finder-open.json`, `standalone/` (cache: probe, proxy, thumbs, peek, audio).

## Security of the routes (all `/api/standalone/*`)
* Loopback listener only. Refused on the tailnet/read-only listener (403) and for any client address that is not 127.0.0.1 / ::1. The existing Host check (DNS rebinding) and cross-origin POST check still apply.
* Header `X-DIT-Standalone: <token>`. The token is made fresh at every server start and written to `~/Library/Application Support/2T5 DIT+/standalone.token` (mode 0600, folder 0700). No token or a wrong one: 401, nothing else is revealed (not even whether an id exists). Compared in constant time.
* Read-only toward the opened file. Writes only: the cache (`~/Library/Application Support/2T5 DIT+/standalone/`), the settings/presets/playlist JSON there, and export output in the folder the user chose.
* The ONLY paths the server will ever read are: files given to `/open` (existing regular files with a known media extension, symlinks resolved), their take siblings found at open time (`_001.R3D` ... of the same prefix in the same folder; GoPro chapters), sound files given to `/sound` (audio extensions) or found as sound candidates, and cache files it made itself. Ids are random; media routes take an id, never a path. No `..` can reach anything: there is nothing to traverse.
* Opening a file does NOT start the card/drive flow: no volume watcher call, no job, no "ask once" prompt, no remount, no DB row, no write to the card. The service's library DB is not touched.
* Heavy work (RAW decode, proxy, export) follows Power saver exactly as the rest of DIT+ and runs at background priority.

## Routes
Errors: `{error}`. `{id}` = standalone id (16 hex). Everything below needs the token.

### Open and playlist
`POST /api/standalone/open {paths: [str], recursive?: bool, play?: bool}` -> `{ok, added: [item], existing: [id], skipped: [{path, reason}], current}`. A path may be a file or a folder. A folder is listed read-only (one level, or `recursive` to depth 3, at most 500 clips) and playable files are grouped into takes as the card logic does (`dit/takes.py`: R3D `_001/_002` segments, GoPro `GX01/GX02` chapters, Sony/Canon spans). One take = one playlist item; the item's `files` lists every member. Opening the same take twice gives the same id (`existing`). `play: true` makes the first one current.
`GET /api/standalone/playlist` -> `{items: [item], current, session: "<id>", last_session_available}`.
item = `{id, name, dir, files: [{name, size}], family: "ffmpeg"|"braw"|"r3d"|"arri"|..., fps, frames, duration_s, width, height, codec, tc_start, camera, reel, size, status: "ok"|"needs_decoder"|"unsupported"|"missing", needs, thumb: "/api/standalone/{id}/thumb", added}`. Light probe only (header/ffprobe), cached; RAW rows use the vendor header read.
`POST /api/standalone/playlist {order: [id], current: id}` reorder / choose current. `POST /api/standalone/playlist/remove {ids}` removes from the LIST only (nothing on disk is touched). `POST /api/standalone/playlist/clear`.
The playlist is saved to `player-playlist.json` after every change. `GET /api/standalone/playlist/last` -> items of the previous Player session by path with `exists: bool` (nothing is opened); `POST /api/standalone/playlist/restore {}` re-opens those that still exist.
`GET /api/standalone/{id}/thumb[?w=240]` -> `image/jpeg` poster (frame ~10 %, cached under the cache folder; RAW goes through the decoder, at background priority). 404 while impossible (decoder missing).

`GET /api/standalone/peek?path=<abs path>&w=<px>[&f=<frame>]` -> `image/jpeg` of one frame (default 10 % into the clip) of a media file WITHOUT putting it in the playlist. For the Quick Look extensions. Only files of the known video / RAW types (404 otherwise), returns a picture and never file bytes, cached under `standalone/peek/`, at most two decodes at once (503 when busy), Power saver applies. Same token and loopback rules.

### One clip: the in-app player's contract, same shapes
`GET /api/standalone/{id}/play` -> exactly the document of `GET /api/clips/{id}/play` in docs/player-api.md (`status, src, kind, fps, tc_start, duration_frames, width, height, codec, camera_log, view_lut, view_lut_baked, audio[], chapters[], decoder_note, family, can_build_proxy, progress, signup, frame_numbering, ...`) with `src` / `audio[].src` already pointing at the standalone routes, plus:
  `standalone: true`, `id`, `path_name`, `needs` (when `needs_decoder`: the first-run gate `{error, feature, dep, name, status, how:{kind,label,url?,command?}, can_install, message}`, id as in the first-run probes: `art_cmd`, `redline`, `braw`), `probe` = `{container, codec, profile, pix_fmt, color_range, color_space, color_transfer, color_primaries, bit_depth, bitrate, camera, lens, iso, shutter, wb, reel, tc_start, tc_source, audio_tracks, raw_family, log: {name, basis}}` (the false-color and log-curve scale choose from `log`), `exports` (running jobs for this clip).
`GET /api/standalone/{id}/media[?kind=native|proxy]` -> the video, HTTP Range (200/206/416). A non-native file is played from the proxy the service makes in the cache folder (`status: "building"` with `progress` until it is ready; it starts by itself when the clip becomes current, `make_proxies` on).
`GET /api/standalone/{id}/frame?f=<frame>&w=<px>[&lut=<id>|auto]` -> JPEG of exactly that frame (0-based, chapters included). 416 outside the take, 501 no decoder.
`GET /api/standalone/{id}/luts` -> `GET /api/luts` listing plus the user's own LUT library (settings `lut_library_dir`, read-only scan, ids `lib-xxxxxxxx`). `GET /api/standalone/{id}/luts/{lut id}.cube` the .cube. `POST /api/standalone/{id}/luts {name, cube, make_default?}` as `POST /api/luts` (stored in the app data folder, not next to anything).
`POST /api/standalone/{id}/proxy` -> queue the player proxy now (cache) `{ok, state}`.

### Sound without a project
`GET /api/standalone/{id}/sound` -> `{attached: [audio entry], candidates: [{aid, name, kind, method, offset_samples, confidence, why}], searched: [folders]}` where an entry is the same object as `play.audio[]`.
Finding (read-only, setting `sibling_sound` on by default): same-named WAV/BWF next to the file (`camera_wav`, offset 0); a GoPro WAV; every WAV/BWF in the same folder and its parent whose timecode (bext time reference / iXML) overlaps the clip's (`tc`, offset from the timecode difference, from `dit/avsync.py` helpers); scene/take from the slate name where both carry it. Nothing is written; candidates are offered, not attached, except an exact same-name camera WAV, which is attached by itself.
`POST /api/standalone/{id}/sound {path | aid}` attach a file (shell sends the path from a drop or `PickSounds`) or a candidate; offset = timecode when both have it, else 0 with `method: "manual"` so the page can nudge. `POST /api/standalone/{id}/sound/offset {aid, offset_samples}` nudge. `POST /api/standalone/{id}/sound/detach {aid}`.
`GET /api/standalone/{id}/audio/{aid}[?track=mix|N]` -> MP3 mix (Range supported) made in the cache folder.

### Export (single clip or batch), transcode of the individual video
`POST /api/standalone/{id}/export {preset: "<id>" | {inline preset}, name?, out_dir, in_frame?, out_frame?, lut?, watermark?, audio?, tc_burn?, tc_track?, codec?, res?}` -> `{ok, job}`; fields override the chosen preset (same schema as docs/player-api.md "Preset / job schema"); `audio`: `camera | recorder (the attached sound) | both | none`.
`POST /api/standalone/export {ids: [id], ...same...}` batch of the selected playlist items, one job per item, one at a time. `out_dir` required.
* `in_frame` / `out_frame` are 0-based frames of the take (out inclusive). With a range the frame-count and timecode checks are made against the range and the file's TC starts at the in point; without a range the strict name / fps / TC / frame / audio checks apply exactly as for DIT+ dailies (`verify.checks`).
* `out_dir`: the user's folder (default `export_dir` setting, `~/Movies/2T5 DIT+`). Refused (400, plain reason): the source's own folder (or inside it), a camera card (DCIM / PRIVATE / CLIP / BPAV / MP_ROOT / .rdm / .RDC / ARRI / BRAW folders at its root, or a volume the service knows as a card), `/Volumes/STUDIO-SYS-02`, the boot-disk system folders, an unmounted/unproven volume. A folder is made one level only inside an existing folder the user picked. A name that exists gets `-2`, `-3`: nothing is ever overwritten.
* Runs in the Player's own export queue inside the service (NOT the DIT+ offload/dailies queue in the database: a file opened from Finder has no job or card row, and nothing is written to that database). One encode at a time; the same encoder (`dailies.encode_clip`), the same verification, the same Power saver gate (state `waiting` with the reason) and background priority as DIT+ dailies. It starts no job while a card copies on this Mac (state `waiting`, "Waiting: a card is copying").
`GET /api/standalone/exports` -> `{jobs: [{id, clip_id, name, state: queued|running|stopped|done|failed|waiting, pct, eta_s, out, bytes, waiting, verify, reason, started, finished}], paused}`; `POST /api/standalone/exports/{job}/stop` (kills the encode, removes the half file, state `stopped`) / `/retry` / `/remove` (list only); `POST /api/standalone/exports/{job}/reveal` -> opens Finder on the result (`open -R`).
Presets:
`GET /api/standalone/presets` -> `{builtin: [..], custom: [..], last_used, default}`. `POST /api/standalone/presets {name, preset}` saves a named custom preset (validated by the same normaliser as DIT+, id `u-<slug>`, name unique) -> `{ok, preset}`; `POST /api/standalone/presets/delete {id}` deletes ONLY a custom preset made here (built-ins answer 400); `POST /api/standalone/presets/last {id}` records the last used. Stored per Mac in `player-presets.json`.

### Settings (per Mac) and decoders
`GET /api/standalone/settings` / `POST /api/standalone/settings {key: value, ...}` -> the merged settings:
`export_dir` (default `~/Movies/2T5 DIT+`), `default_preset`, `lut_library_dir` (folder of .cube, read-only), `default_lut` (`auto | none | <lut id>`, = DIT+ `show_lut_id` when set there), `zebra` `{hi_pct, lo_pct}` (50..100, 0..50), `false_color` `{scale: "ire"|"arri"|"red", clip_pct}`, `overlays` (list of overlay names the page uses, <= 24), `sibling_sound` (bool), `power_saver` `{on, auto, floor_pct}` (the DIT+ setting, same keys, shared), `theme` (`system|light|dark`), `open_raw_by_default` (the Finder default, see below; shown, set through the route below), `make_proxies` (DIT+ key). Unknown keys are refused (400). Player-only keys live in `player-settings.json` in the app folder; shared keys are read and written through DIT+'s own settings.
`GET /api/standalone/decoders` -> `{decoders: GET /api/decoders, gates: GET /api/setup/gates (when the first-run API is present, else a minimal gate per family built from the same data)}`. A missing decoder shows "Needs X: Install"; install = `POST /api/setup/deps/{dep}/install` (owner action, loopback).
`GET /api/standalone/info` -> `{version, player_bundle, cache_dir, cache_bytes, token: "ok"}` (no secret).

### Open RAW files with the Player by default (user control, OFF by default)
`GET /api/standalone/finder-open` -> `{enabled, types: [{uti, label, handler, previous}], player_installed, player_bundle_id}`.
`POST /api/standalone/finder-open {enabled: bool}` -> same. ON: for each Player file type, remembers the current default handler (`previous`) and sets `com.2t5.dit-plus-player` through LaunchServices (`LSSetDefaultRoleHandlerForContentType`); only the RAW types, never `.mov/.mp4/.mxf` generally. OFF: puts the remembered handler back for each type (only where the Player is still the default: a handler the user chose in the meantime is left alone). If no earlier handler was known, an app cannot remove its own claim: the answer carries a plain `note` per type ("pick another app in Finder, Get Info, Open with, Change All"). It is never switched on at install. Refused with 400 and "not installed" when the Player is not installed.
`.mov/.mp4/.mxf` are offered under Open With only (handler rank Alternate), never default.

## What the Player app registers (Info.plist)
Role Viewer, rank Default only for the RAW types, Alternate for others:
| Kind | Extensions | UTI (declared as IMPORTED in the Player Info.plist) | Rank |
|---|---|---|---|
| Blackmagic RAW | .braw | `com.blackmagic-design.braw` | Default |
| RED | .r3d (a `_001.R3D` segment set opens as one take) | `com.red.r3d` | Default |
| ARRIRAW | .ari | `com.arri.ari` | Default |
| ARRIRAW | .arx | `com.arri.arx` | Default |
| ARRIRAW in MXF, ProRes RAW in MOV | .mxf, .mov | system types `org.smpte.mxf`, `com.apple.quicktime-movie` (no own type exists) | Alternate (Open With) |
| Other video | .mp4 | `public.mpeg-4` | Alternate (Open With) |

Measured on this Mac (UTType, 2026-11-08): `.braw .r3d .ari .arx` have NO system type, and not even Blackmagic RAW Player declares one (macOS makes `dyn.*` types), so the imported declarations give them a stable type. `.mxf` is `org.smpte.mxf`, `.mov` is `com.apple.quicktime-movie`, `.mp4` is `public.mpeg-4`. A "Default" rank only means the Player is offered first among apps with no stronger claim; it becomes THE default only through the setting above.
