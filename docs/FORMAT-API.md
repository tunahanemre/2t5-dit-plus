# Format a backup drive: the API the page uses

Branch `feature/format` (backend). The page is built on `feature/format-ui`. Spec v2: `agent-hub/specs/2026-11-09-backend-agent-dit-format-backup-drive-spec.md`.
**DIT+ never formats a camera card. It can format a backup drive, here, behind these checks.** There is no door verb and no override: an agent cannot reach any of this.

## Rules for every call

- Same origin as the page. Every **POST** must carry an `Origin` header (a browser `fetch` does this by itself) and the page cookie (`dit_page_<port>`, set with the page). A request through a proxy or the tailnet
  (`X-Forwarded-*`, `Tailscale-*`, `Forwarded`, `Via`, `X-Real-IP`), over the read-only address, or with an `Authorization` / `X-DIT-Agent` header is refused with 403.
- A fenced or standby Mac answers 409 (`code: "fenced"`/`"not_primary"`).
- Success is `200` with the JSON below. An error is `{ "error": "<plain words, show it>", "code": "<machine code>", ...extra }` with the status in the table.
- Nothing on the drive is changed by `review`, `status`, `cancel`, `eligible`. The only call that can erase is `run`, and only after `arm` and the server-timed countdown.

## The states of a session

`checking` -> `indexing` -> `ready` | `refused` | `canceled` -> (`arm`) `armed` -> (`run`) `running` -> `done` | `failed` | `unknown`

`unknown` = diskutil has been running more than 15 minutes; DIT+ keeps waiting and never stops it. The page shows "Still formatting… Do not unplug the drive." and keeps polling `status`; the state later becomes `done` or `failed`.
A reload of the page cannot lose a running format and cannot resume one silently: call `GET /api/drive/format/status` (no `session`) and show whatever it returns.

## The session object (every call returns this, except where noted)

```json
{ "session": "32 hex", "state": "ready", "drive": "T7 Spare", "mount": "/Volumes/T7 Spare",
  "counter": { "files": 4210, "phase": "reading 2 drive(s)" },        // while state = indexing: "Reading the drive for a fresh list… 4,210 files so far"
  "step": null,                                                         // while running: "checking the drive" | "saving the file list" | "erasing" | "checking the new volume"
  "message": null,                                                      // a plain sentence to show under the title (cancel reason, failure text)
  "token": "nonce.issued.mac",                                          // only while state = ready: send it back to arm. Single use, 10 minutes. A new one comes with every cancel of an armed session
  "refusals": [ { "code": "keep_two", "text": "14 clips would have fewer than 2 copies. …", "clears_by_waiting": false, "short": [ … ] } ],
  "review": { …panel… } | null,
  "choices": { …choices… } | null,
  "ticks": [ { "id": "peer_unknown" | "unknown_files", "n": 1, "text": "…", "files": 1204, "bytes": 214000000000 } ],
  "armed": { "go_after_ms": 4210, "expires_ms": 14210, "countdown_s": 5, "name": "4TEX01", "fs": "JHFS+" } | null,
  "result": { …result… } | null,
  "new_mount": "/Volumes/4TEX01" | null }
```

`refusals` is empty when the drive may be formatted. Show the FIRST one as the reason (permanent ones come first, then the ones that clear by waiting: `clears_by_waiting`). With any refusal the page shows no choices.
Codes and their exact texts are in `dit/driveformat.py` (`TEXT`) and spec section 9; use the `text` field as sent.

### `review` (the panel; verdict first)

```json
{ "verdict": { "ok": true, "text": "Can be formatted: every clip keeps 2 copies." },
  "header": { "name": "T7 Spare", "capacity": 2000398934016, "format": "Journaled HFS+", "bus": "USB", "scheme": "GPT", "serial": "AB12CD" | null, "mounted_at": "/Volumes/T7 Spare" },
  "on_drive": { "files": 12480, "bytes": 1820000000000, "top_folders": [ { "name": "2026-11-X", "files": 900, "bytes": 1000 } ], "show_all_cap": 50 },
  "offloads": [ { "job": 12, "project": "…", "day": "2026-11-02", "camera": "Cam A", "card_label": "A001", "role": "A", "files": 12, "bytes": 3400, "finished": "…", "state": "done" } ],
  "projects": [ { "project_id": 3, "project": "…", "jobs": 3, "delivery": "DIT+ cannot check this copy. Delivered 2026-11-02. LTO tape ID LT-0412. Entered by Ayse Yilmaz on 2026-11-03." | null } ],
  "other_copies": [ { "job": 12, "role": "B", "drive": "LaCie 2", "plugged_in": true, "checked_just_now": true, "counted": true, "text": "Copy on LaCie 2. Plugged in. Checked just now." } ],
  "unknown": { "files": 1204, "bytes": 214000000000, "samples": ["…"] } | null,
  "ending": [ { "project": "…", "role": "B", "text": "It will stop being Copy B for …." } ],
  "copies_counted": { "T7 Spare": 12 }, "delivery_notes": [ … ], "short": [ … ] }
```

### `choices` (only in `ready`)

```json
{ "formats": [ { "id": "JHFS+" | "APFS" | "ExFAT", "label": "HFS+ Journaled", "help": "…", "enabled": true, "why_disabled": null | "…", "default": true, "warning": null | "…" } ],
  "project_guess": "2026-11-X" | null,                         // prefill for "This drive was used for:" (newest job on the drive, else its assignment)
  "taken_names": ["4tex02", "lacie 2"],                          // normalized (case-folded) names of mounted and known drives, NOT this drive: flag a clash while typing
  "suggested_name": "4TEX01" | null, "name_pattern": "letters, numbers, - and _, up to 11 characters", "current_name": "T7 Spare" }
```

Render a disabled format with its `why_disabled` text (described by `aria-describedby`). APFS is enabled only for a drive that is APFS already (macOS cannot erase another format into APFS without erasing the whole disk, which DIT+ never does).
Field label: **New name** (never "Name"). The format radio default is the one with `default: true`.

### `result`

`done`: `{ "erased": true, "mounted": true, "new_name": "4TEX01", "new_mount": "/Volumes/4TEX01", "fs": "JHFS+", "saved_list": 7 | null, "saved_list_files": 12480, "text": "Formatted. 4TEX01 is empty. This is not a secure erase.", "list_text": "File list saved as T7 Spare, as it was for …." | "Nothing to save: the drive was empty.", "ended": [ { "project": "…", "role": "B" } ] }`
 - `mounted: false` means "Formatted. The drive has not mounted yet." (not an error).
 - Buttons: **Prepare as backup drive** (focused; `POST /api/drive/prepare {"mount": new_mount}` after you re-read `new_mount` from `status`) and **Not now**. Not preparing is allowed: the new empty drive then asks once, with "Formatted by DIT+ today".

`failed`: `{ "erased": false|true, "code": "did_not_start" | "partway" | "lost" | "archive_failed" | "changed" | "<refusal code>", "text": "…", "saved_list": 7 | null }`
 - Show `text` as sent. Buttons **Close** and **Try again** (Try again = a new `review`, which returns a fresh token).

## Calls

### `POST /api/drive/format/review`  `{ "drive": "<mount path | drive_key | volume uuid | serial>" }`
Starts the review: stage 0 (facts only, a protected drive is never read), stage 1 (allowlist), then a fresh read-only index of the drive and of each plugged-in other copy drive. Returns the session (`state: "indexing"`, or `refused` at once).
Poll `GET /api/drive/format/review?session=<id>` (every ~700 ms) until `state` is `ready` or `refused`. The counter shows progress.
404 `not_found` (not plugged in), 409 `ambiguous`.

### `POST /api/drive/format/arm`
```json
{ "session": "…", "token": "…", "name": "4TEX01", "fs": "JHFS+", "project": "2026-11-X", "who": "Ayse Yilmaz",
  "typed": "T7 Spare", "ticks": ["unknown_files"] }
```
- `typed` = the drive's CURRENT volume name, exactly (case-sensitive, NFC; an empty name is `Untitled`). Wrong -> 400 `typed` ("Type the current name exactly, including capital letters."). **Enter in the field never arms; only the button.**
- `ticks` must contain every id in `session.ticks` (missing -> 409 `ticks` with `missing`); an unknown id -> 409.
- `project` ("This drive was used for:", 2 to 80 characters) is required when the drive has files; `who` is 2 to 60 characters; `name` follows `name_pattern`; `fs` must be enabled in `choices`.
- Re-checks everything, including a non-force unmount probe of the drive (and remounting it at once). Any refusal -> 409 with `code`, `error`, `refusals`.
- Returns `{ "armed_id": "…", "go_after_ms": 5000, "expires_ms": 15000, "state": "armed" }`. The countdown is **server-timed (5 s, floor 5)**: start the visible 5… 4… 3… and announce once; at 0 call `run`.
- Errors: 400 `typed|who|fs|project|ticks|name_bad|name_taken|name_protected`, 409 `changed` ("The drive changed while you were reviewing. Start again."), 409 `stale`, 409 `format_busy`.

### `POST /api/drive/format/run`  `{ "session": "…", "armed_id": "…" }`
Allowed only from `go_after_ms` until `expires_ms` after `arm`: earlier -> 409 `early` ("Countdown not finished."), later -> 409 `stale`. `armed_id` is single use. Returns `{ "state": "running", "session": "…" }` at once;
the work runs on the server. Poll `GET /api/drive/format/status?session=…` (every ~1 s). Closing the drawer while running does not stop the format.

### `POST /api/drive/format/cancel`  `{ "session": "…", "reason": "page hidden" }` (reason optional)
Idempotent. `indexing` -> `canceled` ("Canceled. Nothing was erased."). `armed` -> back to `ready` with a **fresh token** and the same `message` (the page returns to the Confirm step with that reason line).
`running`/`unknown` -> 409 `running` (a running format cannot be stopped).
Cancel, Esc, the close button, the page being hidden, the link dropping and navigating away during the countdown all call this.

### `GET /api/drive/format/status?session=<id>`
The session object. Without `session`: the active (armed/running) one, else the newest, with `{ "interrupted": { "drive", "since", "text" } }` when a format was interrupted by a crash ("A format on this drive was interrupted. Do not trust it. Format it again, or use Disk Utility."), or `{ "state": "idle" }`.

### `GET /api/drive/format/eligible[?refresh=1]`
```json
{ "drives": [ { "drive": "<drive_key|mount>", "mount": "…", "name": "T7 Spare", "format": "show" | "disabled", "reason": null | "A copy is using this drive. Wait for it to finish.", "code": null | "in_use_job",
                "quarantined": false, "quarantine_note": null } ],
  "disk_utility": [ { "disk": "disk7", "size": 2000398934016, "text": "A new drive macOS cannot write to. Initialize it in Disk Utility, then come back." } ] }
```
- `drives` lists only drives that may show a **Format…** item. Cards, system and protected drives, ignored and unclassified drives, and look-alikes are NOT in it (show no Format item at all). `format: "disabled"` = show the item disabled and put `reason` as text under it.
- `disk_utility` = one plain row each, facts only, **no button** (nothing runs; DIT+ never erases a whole disk).
- Cached for 15 s on the server; call with `refresh=1` after a plug event.

### `POST /api/drive/format/checked`  `{ "who": "…" }` (optional `uuid` / `serial`)
The person says "I checked this drive": ends the quarantine of an interrupted format. Audited.

### `POST /api/project/delivery`
Set: `{ "kind": "set", "project_id": 3, "state": "delivered" | "archived", "where_kind": "lto" | "cloud" | "post_house" | "other", "ref": "LT-0412", "who": "Ayse Yilmaz", "on_date": "2026-11-02", "note": "" }`
(`ref` 3 to 200 characters, `who` 2 to 60, `on_date` defaults to today, `note` up to 500). Withdraw: `{ "kind": "withdraw", "project_id": 3, "who": "…" }`. Returns the stored row. Append-only and replicated to the other Mac.
Labels: LTO tape ID · Cloud location · Post-house receipt · Other.

## Settings

`drive_format_enabled` (default true) and `format_countdown_s` (default 5, the server floor is 5) are owner-only settings (`POST /api/settings` on this Mac's own window).

## Alert

`drive_formatted` (warn, Telegram on): "<new name> was formatted on <Mac> by <who>. Earlier file list kept." The alerts drawer needs a title for the kind (`Drive formatted`).

## Camera cards: the opt-in (2026-11-10, branch `feat/card-format-optin`)

Requirement: camera cards are formatted on the camera; a setting can allow it in the app.

* **Setting** `card_format_allowed` (default **false**), Setup -> Drives, "Allow formatting camera cards in the app" with the line "Cards are normally formatted on the camera." It is an owner setting: `POST /api/settings` from this Mac's own window only. The read-only tailnet listener, a forwarded request, an `Authorization` / `X-DIT-Agent` header, a missing page cookie and any value that is not a JSON boolean are refused (403 / 400) and change nothing. Every change is in the audit log (`card_format_switch`).
* **OFF** (the default, and any unreadable value): nothing about cards changes. The card is refused with the same codes as before (`card_kind`, `card_layout`, `card_remembered`, ...), `eligible` lists no card, the page draws no Format item. With the switch ON but no stored role, `card_role` says to mark the drive as a Camera card first.
* **ON**: a drive is a card for Format only when its STORED role (Drives) is **Camera card**. A look-alike is never promoted. Then every gate below must hold. They are all reported (permanent ones first), never only the first:

| code | gate |
|---|---|
| `card_role` / `kind_ignore` / `not_eligible` | the stored role is Camera card (Ignore and Off limits refuse; no answer refuses) |
| `card_off_limits` | never a drive named A001, never an Off-limits drive (stored role, the launch list `DIT_OFF_LIMITS_VOLUMES`, or the UUID of an Off-limits row). Answered before anything else is read |
| `protected_name` / `protected_uuid` / `sibling_protected` / `lists_missing` | the protected lists (names, regex, UUIDs, serials) work exactly as for a backup drive and run first |
| `boot_internal` / `not_external` / `partition_model` / `not_mounted` | not the boot or an internal disk; one partition; mounted (a card the app protected is mounted read-only: that is accepted, an unmounted or hardware-locked card is not) |
| `sentinel` | a card carrying the DIT+ backup-drive marker is a backup drive, not a card |
| `card_id` | the card has a volume UUID, so its offloads can be found |
| `card_never_copied` | at least one offload of this card exists (job.source_uuid = the card's UUID) |
| `card_job_not_done` | every offload of this card is `done` and not `unsafe` |
| `card_copy_running` (waits) | no offload of this card is queued, running or paused |
| `card_copies` | **every file on the card** has >= 2 copies that are checksum-verified (`job_file_dest.state = verified`, a stored hash, equal to the source hash when there is one), on **2 different backup drives** (role A and B, never the Drive copy D; one physical drive by serial, else UUID), not flipped to erased, not marked by a failed re-verify |
| `card_new_files` | the card as it is NOW (a live listing) holds nothing the offloads do not cover by name, size and time |
| `in_use_job` / `in_use_index` / `peer_using` / `index_fresh` / `format_busy` / `in_use_app` | the same waiting checks as for a backup drive; the unmount probe puts the card back **read-only** |

* **Re-checked, not only drawn:** `eligible` (the button) uses the cheap gates; `review` does the full set with the live listing; `arm` evaluates all of them again; `run` evaluates them once more, and the last full gate set runs a final time **inside the erase start hook, immediately before diskutil** (a failing gate there stops the erase, nothing is written to the audit log as started). Turning the switch off, changing the role or the offload between any two steps refuses the next one.
* **Formats:** a card is offered exFAT only. Its name is kept when it is valid. The role survives the format: the stored row takes the new volume ID and name, so the emptied card is not asked about again and is not re-attached by this code.
* **Confirm (in the page, no native dialog):** the session's `ticks` carry `card_clips`: "Erase card <name>: N clips. Each has 2 verified copies, on <drive> and <drive>." plus the typed current name and the server-timed countdown. `review.card` = `{volume, uuid, clips, files, bytes, drives, projects, jobs, card_ids, labels}`.
* **Audit:** `card_format` rows, `phase: started` (written immediately before diskutil) and `phase: done`: `card_id` (card rows of the offloads), `card_label`, `volume`, `uuid`, `serial`, `clips`, `files`, `copy_drives` (the drives that verified it), `jobs`, `who`, `host`, `session`, `audit_ref`; the usual `drive_format_*` rows are written too.
* **Telegram:** one line through the existing alert path: alert kind `card_formatted` (warn, `telegram` on): "Card <name> (N clips, verified on <A> and <B>) was formatted on <Mac> by <who>."
* **Not covered by this code:** the app never formats a card by itself, an agent has no way to set the switch or format, and the gates cannot be turned off one by one.

## Not part of this contract

No door verb, no `eraseDisk`, no whole-disk erase, no secure erase. With the card switch OFF the page never shows a Format item for a card.
