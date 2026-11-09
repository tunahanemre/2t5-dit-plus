# File browser: the three read-only routes (feature/browser)

The browser (`ui/browser.js`, `ui/browser.css`) mostly uses what the drive index already serves (`/api/index/drives`, `/api/index/<drive>/archives`, `/api/index/browse`, `/api/index/file`).
Assets' Browse needs three things the index did not serve, so three routes were added. **All are GET, all are read only, none opens a drive or a card.** They read the index database (`index/index.db`) and DIT+'s own database (`dit.db`) and nothing else.

| Route | Reads | What it adds |
|---|---|---|
| `GET /api/index/find` | the saved lists (`ix_cur`, `ix_acur`, FTS) | one filtered, sorted, paged listing with facets across a folder, a drive, every drive, one archived list or all of them |
| `GET /api/browser/cards` | `job`, `project`, `shoot_day`, `camera` | every copied card (offload), newest first, for the sidebar |
| `GET /api/browser/card/<job_id>/files` | `job_file`, `job_file_dest`, `clip` | the files of one copied card as browser rows, with codec / length / picture size and the thumbnail DIT+ already made |

Why not the old routes: `/api/index/browse` shows ONE folder level (at most 500 folders and 500 files, no totals, no offset), and `/api/index/search` is a name search (100 hits, no filters, no sort, no paging).
`find` is what lets the browser show "1,242 files" for a drive, filter them by kind / extension / size / date, and page through a 1,200-file folder. Copied cards had no list route at all (`GET /api/job/<id>` lists names and sizes only, up to 5,000).

## GET /api/index/find

Query (all optional):

| param | meaning |
|---|---|
| `drive` | a drive key (`U-…`). Without it: every live list |
| `path` | a folder; everything below it (`A001` matches `A001/x.mov`, never `A001C001/x.mov`) |
| `archive` | one archived list (an archive id). Overrides `drive` for the scope |
| `include_archives=1` | also search archived lists (narrowed to `drive` when one is given) |
| `q` | name / folder words, prefix match, same rule as `/api/index/search` |
| `kind` | `video` `audio` `image` `doc` `other` |
| `ext` | one extension without the dot |
| `min_size`, `max_size` | bytes |
| `from`, `to` | `YYYY-MM-DD` (local day, `to` includes the whole day) |
| `sort` | `name` `size` `mtime` `kind` `path` `drive` |
| `order` | `asc` (default) or `desc` |
| `limit` (1 to 1000, default 200), `offset` | paging |

Answer:

```json
{"total": 1242, "offset": 0, "limit": 300, "capped": false,
 "facets": {"kind": [{"value": "video", "count": 1240}, ...], "ext": [{"value": "mov", "count": 1241}, ...]},
 "rows": [{"drive_key": "U-SONY-CARD-01", "drive": "SONY-CARD-01", "attached": true, "path": "A001/A001C001.mov", "name": "A001C001.mov", "size": 3000000, "mtime": 1762600000,
           "archived": false, "kind": "video", "ext": "mov", "icon": {...}, "facts": {...}|null, "thumb": "/api/thumb/<job>/<rel>"|null, "where_now": {...}}]}
```

Archived rows also carry `archive_id`, `archive_label`, `archive_project` and `note`. Rows have the same `icon`, `facts`, `thumb`, `where_now` as `/api/index/browse` (only what DIT+ already knows; no drive is read).
Facets count what choosing a chip would give: `kind` ignores the kind filter, `ext` respects it. `capped` is true when more than 400,000 rows matched before the filters (the list is then cut and says so).
Errors: 400 for a bad `kind`, `ext`, number, date or `..` in `path`; 404 for an unknown archive.

## GET /api/browser/cards

`?project=<id>&limit=<n>` (default 300). Newest first. Jobs of a deleted project that are settled are left out (the same rule as the Offload page).

```json
{"cards": [{"job_id": 7, "name": "A01", "state": "done", "card_label": "A01", "source_name": "CARD_A01", "roll": "A01", "total_files": 3, "total_bytes": 3000000000,
            "created": "...", "finished": "...", "project_id": 1, "project": "2026-11-AVSYNC", "day_n": 1, "day_date": "2026-11-07", "camera": "Cam A"}]}
```

## GET /api/browser/card/&lt;job_id&gt;/files

```json
{"card": {"job_id": 7, "name": "A01", "state": "done", "files": 3, "bytes": 3000000000, "finished": "..."},
 "capped": false,
 "files": [{"name": "C0001.MP4", "path": "PRIVATE/M4ROOT/CLIP/C0001.MP4", "size": 1000000000, "mtime": 1762600000|0|null, "job_id": 7, "icon": {...},
            "facts": {"codec": "XAVC", "duration": 4.0, "width": 3840, "height": 2160, "resolution": "3840x2160", "res_label": "4k uhd", "fps": 25, "audio": "...", "timecode": "...", "source": "offload"}|null,
            "thumb": "/api/thumb/7/<rel>"|null, "copies": [{"role": "A", "state": "verified"}, {"role": "B", "state": "verified"}]}]}
```

At most 20,000 files (then `capped: true`). 404 for a job that does not exist or is hidden. `mtime` is whole seconds from the stored nanoseconds.

## Tests

`tests/test_browser_api.py` (pytest, no network, a plain folder stands in for a drive): scope, filters, sort, paging, facets, dates, refused input, archives, offline rows, facts and thumbnail laid on offloaded clips, **`find` still answers with every `os` directory read switched off** (it reads the database only), copied cards list and files, the routes are GET only.
`tests/ui_browser.py` runs the real server and the page against them.
