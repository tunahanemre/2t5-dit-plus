# 2T5 SYNC+ UI and the DIT+ Sync tab additions: what the page does and what it expects

Branch `feature/syncplus-ui` (from `feature/ui2` d830397, merged with `feature/syncplus`). Spec: `agent-hub/specs/2026-11-09-dit-sync-plus-standalone-spec.md` v2. Service contract: `docs/SYNCPLUS-API.md`. Shell: `docs/sync-plus-shell.md`.

## Files

| File | What |
|---|---|
| `ui/sync-plus.html`, `sync-plus.js`, `sync-plus.css`, `sp-shim.js` | The SYNC+ window: header (session menu, theme, settings), lanes, add flow, batch progress, export drawer, Remove SYNC+ data. `sp-shim.js` gives kit.js / fieldrow.js / player.js the helpers app.js gives the main page. |
| `ui/lanes.js`, `lanes.css` | ONE lanes component for both apps (`DITLanes.create(host, {mode: 'sp' or 'dit', backend, ...})`). |
| `ui/lanes-wire.js` | The ONLY place that knows the service dialect: payload to model, lanes operations to routes. |
| `ui/clipbrowse.js`, `clipbrowse.css` | The Sync tab clip browser, per-instance state (`DITClipBrowse.create`). |
| `ui/sync-tab.js`, `sync-tab.css` | DIT+ Sync tab "Lanes" page: replaces `VIEWS.lanes` only when `GET /api/sync/lanes` answers (an older server keeps the previous page). |
| `ui/player.js` | One line: `DITPlayer.ratios` (the app's one aspect list; the drawer frame line reads it). |

## Layout contract (no jumps)

Fixed heights: toolbar 44, ruler 24, camera row 56, sound row 44, dashed row 40, strips 2 x 48, status 24. Fixed scale per zoom step; `Fit` only on press; the time origin freezes with the first clip that has a time and the extent only grows to the right; a pending block (`matching`) moves once, when final; polling re-renders only when the payload changed and never while a drag, rename, menu or field is active; no auto-scroll; selection is an inset ring; the empty state sits inside the same frame.

## What the page needs from the shell (docs/sync-plus-shell.md)

`PickFiles(trackId|'')`, `PickFolder('')`, `PickExportFolder(start)`, `Reveal(path)`, `PlaceDrop(dropId, 'auto'|'new-video'|'new-sound'|{track_id})`, `SetSession(id)`, `TextFocus(bool)`, `RemoveData()`. Events: `sync:drop`, `sync:added`, `sync:error`, `sync:undo`, `sync:redo`, `sync:menu {id}`. Not in the shell yet and used if present: `OpenDitPlus()` (the "Open 2T5 DIT+" button), `ConfirmDrop()` (re-send a dropped Google Drive folder with `confirm_drive_mirror`).
Per-track drop preview needs a drag-over coordinate event (`sync:dragover {x,y}`); the baseline (one outline over the lanes, `Drop to sort automatically`) does not.

## Test status

`tests/ui_syncplus.py` (mocked service and shell), `ui_sync_tab.py` (mocked new routes on a real DIT+ server), `ui_syncplus_real.py` (the REAL sync-only service, real export on sandbox media), `ui_sync_tab_real.py` (real `/api/sync/*`), `ui_no_jumps.py` (existing), `shots_syncplus.py` (screenshots). Real Wails drag coordinates, a real Resolve or Premiere import of the export, and the Go shell with this page are not run.

## Added 2026-11-09 (follow-ups)
* Channel names: the clip drawer lists one fieldrow per channel, a scope box (This file / This roll / This recorder, recorder hidden when its ref is null), On in exports, Reset, an in-page message with its own Undo, and the line "Used as track names in your export". Refs come from the block name_refs (`ui/lanes-wire.js`).
* Drawer preview (SYNC+): GET /clip/<key>/play, read-only; a playable file gets a video/audio element, otherwise the still frame and the server message.
* Shell: OpenDitPlus() for the not-set-up button, sync:confirm + ConfirmDrop(holdId, read). Theme: GET/POST /api/sp/settings theme. DIT+: media_mode and sync_multicam (bool) are persisted settings.
* ui/clips2.js no longer holds collections code: DITClipBrowse.collections (ui/clipbrowse.js), one instance per page (feature register F-077).
