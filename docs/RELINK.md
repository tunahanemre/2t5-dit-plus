# Relink Media

Requirement: relink clips that cannot be found or were moved outside the app; an offline clip shows an offline thumbnail; no change-source-folder function.

A clip whose file is not where DIT+ recorded it (moved, renamed or deleted outside the app, or its drive is unplugged) is **Media Offline**, the way DaVinci Resolve says it. It can be relinked
by folder, and a known drive that comes back relinks itself. **Nothing on a drive is ever moved, renamed or changed**: only DIT+'s own paths are kept, per Mac, with Undo.
There is **no "Change Source Folder"** and no bulk old-root to new-root replacement (his word).

## What it looks like (Resolve's names)

| Where | What |
|---|---|
| Clips (grid card and list row) | red Media Offline thumbnail, status line "Media Offline - <reason>", a `Relink...` button, a banner "N clips offline" with `Relink Selected Clips...` / `Relink All Offline Clips...` |
| right-click on a clip | `Relink Selected Clips...`, `Relink All Offline Clips...`, `Find Moved Files on <drive>...` |
| Player (in app) | red Media Offline picture, "Media Offline - <reason>", `Relink...`; a relinked clip plays from the relinked path |
| Player (separate app) | the same page; an old recorded path of a relinked clip opens the relinked file (`relink.recover_path`) |
| Sync tab (lanes) | the bar is red "Media Offline", the reason in the tooltip / drawer, the filmstrip shows the offline picture |
| Dailies | "N of M clips are Media Offline and will be skipped", `Relink...`, the preview is the offline picture |
| In-app lists everywhere | the thumbnail route itself answers the offline picture (`GET /api/thumb/<job>/<rel>`, the filmstrip frame routes, SYNC+ `clip/<k>/thumb`), and answers the real one again the moment the clip is back. The PDF / HTML reports read the files themselves and keep the real thumbnail |

Reasons: `Drive <name> not plugged in` (every copy's drive is gone; two: `Drives A and B not plugged in`) - `File not found at <recorded path>` (the drive is there, the file is not).

## The Relink Media dialog

1. Pick a folder or a drive with the existing file browser (`Browse...`; the in-page list; no native dialog in tests).
2. DIT+ searches it and every folder inside it. **File name + size find the candidates, the checksum recorded at the offload (xxh64) confirms them.** Only candidates whose size (and name) match are hashed.
   A renamed file with the same content is found by the checksum ("Renamed: same checksum"). Same name and size but other content is never linked.
3. A preview lists clip -> found path -> match quality. **Two different files that both match = ambiguous: the list asks** (default: skip). A clip with no checksum on record needs "Use this file anyway".
4. `Relink` applies. A toast offers **Undo**. If something is not found, `Search a Disk...` searches a whole drive for what is left (Resolve's disk search).

## Automatic

* **A known drive returns** (same volume UUID, maybe another mount path or name): every copy on it whose recorded folder is not there is relinked by itself (`dest_link`, kind `auto`, undoable).
  Hooked into the Hub's mount watcher (start, wake and every mount). The old `_DIT-OFFLOADS/<project>/...` layout and the new project-folder-at-the-drive-root layout are both tried
  (the fix/project-root-docs layout): a copy recorded under one answers under the other.
* **Moved inside the same drive**: `Find Moved Files on <drive>...` scans the drive and relinks by checksum; certain matches are relinked at once (Undo), ambiguous ones are asked.

## Data and API

Per-Mac tables (never replicated; mount paths differ per Mac): `clip_link(job_id, rel, path)`, `dest_link(job_id, role, root, rel_dir)`, `relink_log(batch, kind, old_json, new_json, undone)`.
`dit/relink.py` `locate(job_id, rel)` is THE resolver; `avsync.media_path` (Player, Sync, Dailies, proxies, SYNC+) calls it. Every change is in the audit log (`relink`, `relink-auto`, `relink-undo`).

`GET /api/relink/missing` - `GET /api/relink/clip?clip_id=` - `POST /api/relink/search {folder, clips:[{job_id,rel}] | all_missing}` -> `{id}` - `GET /api/relink/search/<id>` -
`POST /api/relink/search/<id>/cancel` - `POST /api/relink/apply {search, picks:[{job_id,rel,path}]}` (confirmed results + the person's picks; every path is re-checked: size and checksum) -
`POST /api/relink/find-moved {drive}` - `POST /api/relink/undo {batch}` - `GET /api/relink/log`. The library payload carries `offline: null | {reason, kind, drive, missing[]}`.
The Player's `/api/clips/<id>/play` answers `status: "offline"` + `offline{reason, kind, drive, expected, missing[]}`; `/media` answers 404 `Media Offline: <reason>`.

## Tests

`tests/test_relink.py` (14, folders as drives), `tests/test_relink_e2e.py` (real offload onto two disk images, unplug, return at another mount path), `tests/ui_relink.py`
(Chromium and WebKit, real app).
