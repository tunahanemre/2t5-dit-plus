# 2T5 SYNC+ and DIT+ Sync tab: API contract (v1)

Spec: `the maintainer's design notes` (v2). Branch `feature/syncplus`. This file is what the frontend (`feature/syncplus-ui`) codes against.
Status words: **built** = in the branch and covered by a test; **structure only** = written, behavior in a real editing app unverified.

Two servers speak almost the same dialect:

| | SYNC+ (`/api/sp/*`) | DIT+ Sync tab (`/api/sync/*`, `/api/mc/*`, `/api/names`) |
|---|---|---|
| Process | private child service of the SYNC+ app (`DIT_SYNC_ONLY=1`) | the normal DIT+ server |
| Credential | header `X-DIT-Standalone: <token>`, added by the Go shell proxy; the page never sees it | page cookie (window only), as the existing sync routes |
| Unit of work | a **session** (a private-DB `project` row; `session` = its id) | the real **project** (`project_id`) |
| Track edits | `POST /api/sp/track`; Undo/Redo are server side (`sp_log`) | `POST /api/sync/track`; the response carries `inverse` ops, the page keeps them (window-session Undo) |

Every lanes/track/browse payload below has the same shape in both; only the prefix and the id name differ.

## 0. Conventions

* JSON in, JSON out. Errors: `{"error": "plain sentence"}` with 400 (bad value), 403 (not allowed), 404, 409 (conflict / refused by a rule), 422 (a name clash). Never a stack.
* A **clip key** is `"<job_id>|<rel>"` (the rel is the path inside the registered folder). Bodies carry `{job_id, rel}` objects; URLs carry the key URL-encoded.
* A **track** is `{kind: "video"|"sound", label: string}`. `label` is the stable identity (the original camera label, or `user:<lane>` style label for a sound lane); `name` is what the person sees (rename rows applied). `id` = `"<kind>|<label>"`.
* Times: `start_s` / `dur_s` in seconds on the session's time axis: `(day number - 1) * 86400 + time of day` (from timecode, else recording time, else `null`). A block with `start_s: null` has no time: draw it at the end of its lane in file order. Synced sound sits where its link puts it; the members of a multicam group are lined up by their synced offsets.
* Track `label` rules: a camera track's label is the clip's ORIGINAL camera label (SYNC+ derives it once per body `Make Model <last 4 of serial>`, else reel letter `A cam`, else `Camera N` per source folder) or the label a hand placement wrote; a sound track's label is the recorder key (`Make|Model|Serial`) or, for a recorder with no serial, the card/folder name, or the lane a hand placement wrote. Use `name` for display and `id` for every call.
* Text rules (spec 13) are applied on the server for every sentence it returns (`message`, `reason`, `warnings`). The page puts every name on the screen with `textContent`.

## 1. SYNC+ service: `/api/sp/*`

Auth: every request carries `X-DIT-Standalone`; loopback only; unknown token -> 401; non-loopback -> 403. Everything outside `/api/sp/*`, `/api/health` and the static pages answers **404** in this mode.

### 1.1 Boot / identity (for the Go shell)

`GET /api/health` (no token needed) -> `{ok, sync_only: true, protocol: "syncplus-1", build, version, nonce, pid, ppid}`.
The service writes `sync-plus.pid` (JSON `{pid, ppid, nonce, port, protocol, started}`), `sync-plus.port`, `sync-plus.token` (0600) into `DIT_STANDALONE_DIR` and removes them on a clean stop. The shell must see the same `nonce` in `/api/health` as in the pid file before it sends the token (a foreign listener cannot know it).

Child environment (scrubbed; the shell passes ONLY these): `PATH, HOME, LANG, DIT_SYNC_ONLY=1, DIT_DATA, DIT_STATE_DIR, DIT_DB_PATH, DIT_STANDALONE_DIR, DIT_PORT (ephemeral), DIT_BIND_TAILNET=0, DIT_NO_GUI_OPEN (if set)` + the guard variables copied from the installed launchd plist `DIT_EXCLUDED_VOLUMES, DIT_EXCLUDED_UUIDS, DIT_SYSTEM_VOLUMES, DIT_DRIVE_COPY_VOLUME`. `DIT_PARENT_PID=<shell pid>` is also passed: the child exits within 2 s of its parent's death.

### 1.2 Sessions

| Route | Body / query | Answer |
|---|---|---|
| `GET /api/sp/sessions` | | `{sessions: [{id, name, clips, video, sound, updated, removed}], last: id|null}` (10 recent first; removed ones only with `?removed=1`) |
| `POST /api/sp/sessions` | `{name}` | `{id, name}` |
| `POST /api/sp/sessions/<id>/rename` | `{name}` | `{ok}` |
| `POST /api/sp/sessions/<id>/remove` | | `{ok, message: "Removed from SYNC+ only. Your files are not touched."}` (soft) |
| `POST /api/sp/sessions/<id>/restore` | | `{ok}` |
| `POST /api/sp/sessions/<id>/open` | | `{ok, session}` (remembers it as the last one) |
| `GET/POST /api/sp/settings` | `{export_folder?, media_mode?, multicam?, theme?}` | `{export_folder, media_mode: "raw"|"dailies", multicam: "auto"|"off", theme: "system"|"light"|"dark", data_dir}`. `export_folder` only after a native dialog (the shell passes the granted folder). **An unknown key is a 400** (`no such setting: x`), never silently ignored. **`theme` lives here, in the service database, not in the page's localStorage:** the ephemeral port changes the page's origin at every launch, so browser storage would forget it. |

DIT+ (`POST /api/settings`, window only, owner action): `media_mode` (`"raw"|"dailies"`, default `raw`) and `sync_multicam` (bool) are accepted and persisted; any other unknown key is a 400. `media_mode` is one value for DIT+ and SYNC+ (lanes player, export link, `Dailies` switch).

### 1.3 Adding files (shell only: the page never sends a path)

`POST /api/sp/add` `{session, paths: [string], target: "auto"|"new-video"|"new-sound"|{track_id}, confirm_drive_mirror?: bool}` -> `{batch: "<id>"}` at once, or
`{needs_confirm: "drive_mirror", root, message}` (ask once per session, then repeat with `confirm_drive_mirror: true`), or `409 {error}` for a refused root (`/`, `/Volumes`, home: `Choose a folder with media in it, not a whole drive.`; an off-limits drive: `an off-limits drive is off limits and cannot be added.`).

`GET /api/sp/batch/<id>` -> `{id, state: "reading"|"matching"|"done"|"error", read: n, of: n, added: {video, sound}, skipped: [{name, reason}], skipped_n, message, warnings: [..], finished: bool}`; `message` is e.g. `Added 12 video and 4 sound files. 2 skipped.` while reading `Reading 120 of 340 files`.
Walk limits: depth 8, 3,000 media files and 100,000 entries per drop, 20,000 media files per session, 60 s wall clock; `ffprobe`/`ffmpeg` run with `-protocol_whitelist file`.

**Undo of an add (soft hide, never a delete):** every finished add writes an `add files` step to the Undo log; `POST /api/sp/undo` hides the files that add brought in (`sp_added.removed_at` is set; the lanes, the sync and the exports no longer see them; the rows and the media stay) and `redo` restores them. Directly: `GET /api/sp/added?session=` -> `{batches: [{batch, n, added_at, hidden}]}`, `POST /api/sp/added` `{session, batch, hidden: true|false}` -> `{ok, files, message}` (`Removed from SYNC+ only. Your files are not touched.`). A hidden file can be added again.

**Takes (`dit/takes.py`, as the Player groups them):** `GET /api/sp/takes?session=&day_id=` -> `{takes: [{id, title, kind: "chapters"|"segments"|"lens files"|"parts"..., basis, note, flags, members: ["<job>|<rel>"...], sidecars}]}` (multi-file takes only). Every lane block also carries `take: null | {id, kind, parts, leader, basis}`; every file keeps its own block and row.

`POST /api/sp/refresh` `{session}` -> `{batch}` re-reads files whose size or mtime changed (`Changed since it was added` clears) and re-matches them.

Shell events (Go shell, not HTTP; see `docs/sync-plus-shell.md`): `sync:drop {dropId,x,y,nVideo,nSound,nFolder,folder?:{name,nVideo,nSound}}` (`folder` only when ONE folder was dropped; `sync:dragover` carries the same fields while a drag is over the window) -> the page answers `Shell.PlaceDrop(dropId, target)`; `sync:added {batch}` / `sync:error`; `sync:undo` / `sync:redo` (Cmd-Z; the page calls `Shell.TextFocus(bool)`); `sync:menu {id}`. The page tells the shell which session is open with `Shell.SetSession(id)`.

### 1.4 Lanes

`GET /api/sp/lanes?session=<id>` (DIT+: `GET /api/sync/lanes?project_id=&day_id=`):

```json
{
  "session": 3, "names_version": 12, "media_mode": "raw", "multicam": "auto",
  "extent": {"start_s": 36000.0, "end_s": 36120.0},
  "tracks": {
    "video": [{"id": "video|A cam", "kind": "video", "label": "A cam", "name": "A cam", "auto": true, "added": false, "pos": 0, "n": 4, "locked_n": 1, "clips": [ClipBlock]}],
    "sound": [{"id": "sound|Sound Devices 833 ...0100", "kind": "sound", "label": "...", "name": "Boom rig", "auto": true, "pos": 0, "n": 2, "clips": [ClipBlock]}]
  },
  "no_track": [ClipBlock],
  "no_match": [ClipBlock],
  "groups": [{"gid": "g1a2b3c4d", "name": "Scene 5", "span_s": 61.2, "members": ["<clip key>", "..."], "locked": false}],
  "warnings": ["12 clips could not be told apart by camera and are on one track. Drop each camera's files on its own track."],
  "counts": {"video": 8, "sound": 4, "synced": 6, "no_match": 1, "no_track": 0, "pending": 0},
  "status": "Matching 2 clips"
}
```

`ClipBlock`:

```json
{"key": "5|CLIP.mov", "job_id": 5, "rel": "CLIP.mov", "name": "CLIP.mov", "kind": "video", "track": "video|A cam",
 "state": "matched|locked|check_drift|candidates|not_synced|matching|no_match",
 "state_text": "Matched", "reason": null, "note": null,
 "start_s": 36012.36, "dur_s": 4.0, "tc": "10:00:12:09", "fps": 25.0, "folder": "CARD1", "drive": "2T5-a system volume",
 "placed_by_hand": false, "bound_to": null, "other_mac": false,
 "offline": false, "changed": false, "scratch_only": false, "not_confirmed": false,
 "link_mode": "raw|dailies|raw (no dailies)|raw (timecode differed)", "dailies": false,
 "links": [{"key": "6|SOUND/S1.WAV", "name": "S1.WAV", "method": "timecode", "confidence": 0.93, "offset_frames": 0.0, "offset_samples": 0, "drift_frames": 0.1, "pair": "p1a2b3c4d", "lane": 1}],
 "group": "g1a2b3c4d", "angle_offset_frames": 0, "channels": [{"ch": 1, "name": "Boom", "on": true}]}
```
`thumb` is a URL **only when a thumbnail file exists**, else `null` (SYNC+: `/api/sp/clip/<key>/thumb`; DIT+ lanes and `GET /api/sync/browse` rows: `/api/thumb/<job>/<rel>`): draw a placeholder for `null`, never request a URL that is not there. `name_refs` lists the refs a rename needs (below). `state` is the machine word, `state_text` the exact UI word of spec 13. `reason` carries the no-match sentence (`no camera audio`, `weak match (best 0.31, needs 0.50)`, `RAW with no audio decode here`, `no timecode and no audio`, `tied between two groups`). `placed_by_hand` = a lock mark is shown (`Placed by hand`). A block with `state: "matching"` is **pending**: draw hatched and do not move it until its state changes (it moves once, when final).

### 1.5 Track and placement edits

`POST /api/sp/track` (DIT+: `POST /api/sync/track` with `project_id` instead of `session`). Body `{session, action, ...}`:

| `action` | extra fields | effect | answer extras |
|---|---|---|---|
| `add` | `kind: "video"|"sound"` | a new empty track (`Camera 3`, `Sound 2`) | `{track}` |
| `remove` | `track: "<id>"` | SYNC+: the track is removed, its clips lose their hand lock and go to `No track`. DIT+: the track is only **hidden** (a camera row is never deleted) | `message` (`Removed track B cam. Its 4 clips now have no track. Your files are not touched.` / `Hid track B cam. Its 4 clips now have no track.`), `n` |
| `assign` | `clips: [{job_id, rel}], track: "<id>"` or `"new-video"` / `"new-sound"` / `"auto"` ; `whole_drop_sound?: bool` | hand placement (user field `angle` for video, `lane` for sound). `auto` clears the placement. Sound onto a camera track binds it (`bound_angle`) only when `whole_drop_sound` is true; in a mixed drop it falls to auto | `message`, `moved: n`, `refused: [{key, reason}]` (`Sound tracks hold sound only. Drop picture on a camera track.`) |
| `unbind` | `clips` | clears `bound_angle` | |
| `release` | `clips` | `Release to automatic`: clears the placement | |
| `sort` | | `Sort clips without a track`: gives each no-track clip the best fitting EXISTING track; never touches a placed clip; never creates a track | `moved: n` |
| `move` | `clips`, `track` | same as `assign` (drag between tracks / `M` menu); `Moved C0004 to B cam.` | |
| `reorder` | `track`, `pos` | order | |

Every answer carries `{ok, message, inverse: [Op], redo: [Op], log_id}`; the lanes payload is not repeated (call `GET lanes` again, or use the `lanes` key when the request has `"return_lanes": true`).
`Op` = `{op: "field", job_id, rel, fields: {angle?: str, lane?: str, bound_angle?: str}}` | `{op: "lane", kind, label, on?: bool, pos?: int}` | `{op: "name", project_id?, scope, ref, ch, name}`. `POST /api/sync/ops` `{project_id, ops: [Op]}` replays a list (that is how the DIT+ page applies an `inverse`).

Rename (any track, channel, group) uses the existing `POST /api/names` (DIT+) / `POST /api/sp/names` (same body, `project_id` replaced by `session`): `angle` scope for a camera track (ref = `names.cam_ref(label)`, i.e. JSON `{"label":"<casefolded label>"}`), `recorder_label` for a sound track (ref = the recorder key).

**Rename refs (`POST /api/names` in DIT+, `POST /api/sp/names` in SYNC+; body `{scope, ref, ch, name, [from_name], [swap_with], [on]}`, `name: ""` resets).** Every block carries `name_refs`; use these values as `ref`:

| scope | `ref` | `ch` | reaches |
|---|---|---|---|
| `file` | `name_refs.file` (JSON `{"job":J,"rel":R}`) | 1..64 | that one sound file's channel `ch` |
| `roll` | `name_refs.roll` (the job id as text) | 1..64 | channel `ch` of every sound file of that offload / folder-day whose recorder-written name is empty or equals the one it was made from (a mixer's own re-plotted names are kept: the answer's `overridden_by` / `mixer_wrote` says so) |
| `recorder` | `name_refs.recorder` (recorder key `Make|Model|Serial`) | 1..64 | the same channel on every file of that recorder. **`null` for a recorder with no serial: do not offer it** (the server answers 400 `This recorder has no serial number ...`) |
| `recorder_label` | `name_refs.recorder_label` | 0 | the sound TRACK's name (what `POST /api/sp/track {action:"rename"}` writes) |
| `angle` | `name_refs.angle` (JSON `{"label":"<casefolded camera label>"}`) | 0 | the camera TRACK's name |
`on: true|false` (instead of `name`) switches a channel on or off in exports for the `file`, `roll` and `recorder` scopes. The answer has `effective` (what the channel is called now) and `previous`. A video block carries only `angle` and `file`.

### 1.6 Undo / Redo (SYNC+ only)

`GET /api/sp/undo?session=` -> `{can_undo, can_redo, undo_label, redo_label, depth}` (50 steps per session). `POST /api/sp/undo` `{session, redo?: bool}` -> `{ok, message, lanes_changed: true}`. The toolbar Undo button reads `can_undo` and never depends on the status line.

### 1.7 Clip preview (Dailies or RAW per `media_mode`)

`GET /api/sp/clip/<key>/play` (the clip drawer's preview; read-only, nothing is transcoded or written) -> `{url, poster, audio, kind: "video"|"sound", mode: "raw"|"dailies", fallback: bool, playable: bool, read_only: true, file, message}`. The file is the dailies the person dropped in when `media_mode` is `dailies` and they pass the timecode / length check, else the original. `playable: true` -> `url` streams it as it is (`GET .../media`, byte ranges; only a file a browser can play as it is: H.264 + AAC / MP3 or none in .mp4 / .m4v / .mov; sound: wav, mp3, m4a, aiff, flac). `playable: false` (RAW, MXF, PCM-in-.mov ...) -> `url` is `null`, `poster` is a still JPEG frame decoded from the original, `message` says `This file cannot play in the window. Showing a still frame.`. Sound clips also carry `audio` (an MP3 preview, per channel with `?track=<n>`). An offline file answers 404 `That file is offline.`. Other routes: `GET .../media` (byte ranges); `/frame?t=`, `/thumb`, `/audio?track=mix|<n>` (MP3 made from the file, cached in `cache/`).
`POST /api/sp/dailies/treat` `{clip: {job_id, rel}, as: "picture"|"dailies_of", of?: {job_id, rel}}` -> `{ok, message}`. `POST /api/sp/media-mode` `{session, mode}` -> `{ok, mode}`; `lanes.media` = `{mode, dailies_available, dailies_label}`: when no clip has dailies `dailies_available` is false, `dailies_label` is `Dailies (none yet)` (the choice is disabled) and `lanes.media_mode` stays `raw` whatever was stored. **There is no route that makes dailies.**

### 1.8 Multicam, names, hand sync (session-scoped copies of the DIT+ contracts)

`GET /api/sp/mc/groups?session=` and `POST /api/sp/mc/{regroup|split|nudge|rename|release}` take and answer exactly the `/api/mc/*` bodies of `docs/AV-SYNC.md`, with `session` in place of `project_id`.
`GET /api/sp/names?session=` / `POST /api/sp/names` = `/api/names`. `POST /api/sp/sync/{pair|unpair|nudge|release}` = `/api/sync/*`. `GET /api/sp/sync/state?job_id=&rel=`.

### 1.9 Export

`GET /api/sp/export/preview?session=&target=resolve|premiere|avid|fcpx|edl&scope=session|selected&clips=<key,key>` ->

```json
{"target": "resolve", "files": ["<stem> - Resolve.xml"],
 "link_to": "raw", "warnings": [{"id": "no_dailies", "text": "3 clips have no dailies: playing RAW.", "n": 3}],
 "rates": [{"fps": 25.0, "n": 6}, {"fps": 23.976, "n": 1}], "sequence_fps": 25.0, "can_split_by_rate": true,
 "folder": "/Users/.../Movies/2T5 SYNC+/Exports/<session>", "track_names": "Track names are in the file. Whether your editing software shows them on the track header is checked on first import.",
 "stale_names": 0}
```
Warning ids: `no_dailies, mixed_rates, drift, no_track, changed, offline, removable, track_names_unverified, hand_pair_no_proof, low_confidence`.

`POST /api/sp/export` `{session, target, scope?, clips?, folder?, media?: "raw"|"dailies", multicam?: "auto"|"off"|"tracks"|"fcpx", track_attr?: true, omit_camera_sound?: false, one_per_rate?: false, path_prefix?: {from, to} (kept for old callers; the UI does not send it: relinking is left to Resolve), unsynced_to_end?: false, resolve_flavor?: "xmeml"|"fcpxml", drift?: "segments"|"off", channels_on?: "default"|"all"}` -> `{export: "<id>"}`.
`GET /api/sp/export/<id>` -> `{id, state: "running"|"done"|"cancelled"|"error", pct, files: [{name, path, bytes}], warnings: [..], recheck: "Sound offsets re-checked to the frame: all match.", relink_note, error?}`; `POST /api/sp/export/<id>/cancel` -> `{ok}`.
Folder rule: the folder is refused (400, `Choose a folder that is not one of your media folders.`) when it is the same as, inside, or an ancestor of a registered source root, or is the SYNC+ data folder, iCloud Drive, a card volume, or any excluded / system / drive-copy volume (the Drive-copy volume and any cloud mirror included). Default `~/Movies/2T5 SYNC+/Exports/<session>/` with the marker `.2t5-sync-plus-output`.

Files (`<stem>` = `export._safe(session name)`; an existing name is never overwritten: `-2`, `-3`): ONLY the timeline file (plain export, no `Resolve track names.py`, no `names and angles.json`): Resolve `<stem> - Resolve.xml` (or `.fcpxml` with `resolve_flavor: "fcpxml"`); Premiere `<stem> - Premiere.xml`; Final Cut `<stem> - Final Cut Pro.fcpxml`; EDL `<stem>.edl`; Avid `<stem>.ale` + `<stem>.aaf` (if pyaaf2), Avid's own pair.
`unsynced_to_end: true` (default false; same option for every target and for the DIT+ NLE export): clips with no sound linked are written after the last synced clip, in their original order; synced clips keep their order and positions. Lanes and the session are untouched. `nle.options_for` lists it (`enabled` only when some clip has no sound linked).

Export file content (**structure only** until the editors have opened it):

* xmeml: `MZ.TrackName` on every `<track>` (video AND audio) when `track_attr` (default **on** in SYNC+); the one place that writes it is `nle._track_el` (change the carrier there once PluralEyes' own XML is known). Sequence and group sequences start at timecode `01:00:00:00`. One video track per angle in a group sequence; each angle clip carries a `SYNC` clip marker, the sequence a `SYNC` marker at its start.
* Mixed rates: the sequence rate is the most common clip rate; `one_per_rate: true` writes one sequence per rate instead.
* Track names live in the XML only (`MZ.TrackName`); there is no side file.

### About card (all three apps: DIT+, Sync+, Player+; )
`GET /api/health` carries `about: true` (and `update: true` where an update check exists: DIT+). `GET /api/about` -> `{app: "dit-plus"|"sync-plus"|"player-plus", version, build, commit, components: [{name, version}] (Python, ffmpeg, Blackmagic RAW), notices: [{name, file}]}`. `GET /api/about/notice?name=<name>` -> the text of ONE bundled notice (`text/plain`; RTF files come back as plain text), read-only, only from `Contents/Resources/Notices` of the running app and only for a name `/api/about` lists (anything else is 404). Both are GET-only and answer in the fenced SYNC+ and Player+ services too.

## 2. DIT+ Sync tab additions (main server)

Window-only writes (page cookie, refused on the tailnet, audited), like `/api/names`.

* `GET /api/sync/lanes?project_id=&day_id=` -> same shape as 1.4 (camera tracks = the project's camera roster plus added lane tracks).
* `POST /api/sync/track` -> 1.5 (`remove` = hide). `POST /api/sync/ops` replays `inverse` ops (Undo in the window session only: `Undo covers this window session.`).
* `GET /api/sync/browse?project_id=&kind=video|sound&day=&camera=&card=&scene=&take=&rating=&label=&flag=&synced=synced|not_synced|candidates&q=&collection=<id>&limit=&offset=` -> `{total, rows: [{key, job_id, rel, name, kind, camera, card, day, scene, take, rating, label, flag, dur_s, tc, synced, state_text, track, thumb}]}`; the collections list and `GET /api/collections/<id>/clips` stay the Clips tab's own routes (hide the list when the server answers 404 to them).
* A hand placement on a clip offloaded on the OTHER Mac stays on this Mac: the block has `other_mac: true` (`Placed on this Mac only`).

## 3. What a client must never do

Send a path from the page (SYNC+ paths come from the shell only); show a clip's `rel` as a heading without `textContent`; assume a track exists because a clip says so (use `tracks`); write a `lane` or `angle` field itself (use the routes).
