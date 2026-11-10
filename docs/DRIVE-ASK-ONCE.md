# Every new drive asks once

Requirement: every drive asks once; the user stays in control and nothing offloads automatically.
Code: `dit/choice.py`, `Hub._gate / choose_drive / copy_card / forget_drive` in `dit/chain.py`. Tests: `tests/test_drive_ask_once.py`.

## What happens when a volume is plugged in

Not the data volume, not the boot disk (those are never asked about). Anything else, on this Mac, that has no remembered answer:

* state `needs_choice`. No remount, no job, no write. Only the top-level listing is read (the same read-only look as before) to offer a suggestion.
* a macOS notification "New drive: choose what it is" (one per volume, sent when the question is created, not polled), an info alert on the page, a line in the audit log.
* the live stream (`/api/live/stream`) carries `drives_pending` (a count); `/api/state` carries `pending_drives`.

The user answers once with one click: **card**, **target** (backup drive) or **ignore**. The answer is remembered.

## Contract

`GET /api/drives/pending` -> `{pending: [{drive_key, name, mount, size, fs, suggestion: card|target|ignore, why, card_family, seen_at, card_allowed, card_blocked_why}]}`
(`card_allowed:false` hides the Card option: see "Safety nets". Also in `/api/state` as `pending_drives`, and readable by agents through the door verb `drives_pending`.)

`POST /api/drives/{drive_key}/choose` `{role: "card"|"target"|"ignore", project_id?, copy?: "A"|"B"}` (human only, audited)

* `card` -> the existing card flow **now**: read-only remount + job. "Copy this card" always means copy now, whatever `card_start` says. Refused (400) if the volume can never be a card. Response `{ok, role:"card", copying:true}`.
* `target` -> Prepare (writes the drive marker `.2t5-dit-drive`, the one write, on this click), then, if `project_id` and `copy` ("A" or "B") are sent, the existing assign. Without them the response is `{ok, role:"target", drive_id, next:"assign"}` and the page assigns with `POST /api/drive/assign` as before. `project_id` without `copy` is a 400 ("which copy: A or B?"). An excluded volume or the locked Drive copy volume is refused (400) and leaves nothing behind.
* `ignore` -> never touched again, never asked again.

Human only: a request carrying `Authorization` or `X-DIT-Agent` gets 400 ("belongs to the person at the keyboard"). The agent door has no verb for it, only the read verb `drives_pending`.

`POST /api/drives/{drive_key}/copy` (human only): the "Copy this card" button for a remembered card that is waiting (`card_start` = ask). In `/api/state` such a card has `awaiting_copy: true`, `state: "waiting_copy"`, `drive_key`.

Setup -> Drives:

* `GET /api/drives/remembered` -> `{drives: [{drive_key, name, role, size, fs, serial, volume_uuid, source: user|seed|prepared, chosen_at, last_seen, attached, mount, card_allowed}], card_start}`
* `POST /api/drives/{drive_key}/role` `{role}` change the answer. Never touches the volume. `{ok, was, role, needs_prepare, applies:"next time it is plugged in"}`; `needs_prepare` is true for target (use `POST /api/drive/prepare`).
* `POST /api/drives/{drive_key}/forget` -> `{ok, forgot, asks_again}`. The drive row and its project assignments stay; the next plug-in asks again (a prepared drive too: the sentinel no longer answers for it).
* `POST /api/settings {card_start: "auto"|"ask"}` (anything else is a 400).

## card_start (per Mac)

* `ask` (default on a fresh Mac): a remembered card is **protected at insert** (read-only remount, so macOS adds nothing to it) and waits for **Copy this card**. Nothing is copied, no job is made. Chosen over "remount only at Copy" because the user already said this IS a card, and macOS indexes a card within seconds of mounting; an unknown drive is never remounted. A card that was already mounted when the server started is not touched at all until the click.
* `auto`: a remembered card starts copying as soon as it is inserted (how both Macs work today). Seeded `auto` on a Mac that already has projects, jobs or drives. It only applies to the next insert; a first-seen prompt always copies now when answered Card.
* A remount still refuses while a process has files open on the volume.

## Identity and the reformat question

A drive is the same drive when either holds: the **volume UUID** is the same, or the **hardware serial** (from the I/O Registry, the USB bridge/reader serial; diskutil does not print it) is the same **and the volume label is the same**. Without a serial and a UUID: name + size (weakest).

* A card **reformatted in camera** gets a new UUID. If it is read through the same reader and the camera gives it the same label ("NO NAME", "Untitled"), it is still remembered and does **not** ask again; the remembered row takes the new UUID. If the label differs, or the reader exposes no serial and the UUID changed, it asks again. That is on purpose: asking again is cheap, mistaking a drive for a card is not.
* Because the serial belongs to the reader, two cards with the same label in the same reader count as one remembered card. Both are cards, which is what the answer meant.

## Safety nets (unchanged, and they hide the Card option)

Names matching the launch-file archive pattern (DIT_NEVER_CARD_NAME_RE), the configured system volumes, any `.2t5-*` marker file and a DIT drive sentinel are never cards: `card_allowed:false`, `choose card` is refused, `role card` is refused, and a remembered card whose volume later carries such a marker is shown as unclassified, not copied. The suggestion for them is ignore.

## Deploy seeding (one time per Mac, database rows only)

On the first start of this build: every drive already registered on that Mac (`drive` table) becomes a remembered **target** (`source: seed`); `card_start` becomes `auto` if the Mac has any project, job or drive, else `ask`. Nothing is remounted, probed or written during the upgrade. Everything else asks once, an archive drive on the standby Mac included (the owner picks Ignore or target). A volume already mounted at upgrade time gets the question, nothing else.

## Sync

Remembered choices, `card_start` and the seed flag are per Mac and are **not** replicated (`drive_choice` is not in `repl.TABLES`; settings never are). Drives are plugged into one Mac at a time, and the Mac without the drive has nothing to answer. The `new_drive` alert row is an ordinary alert and replicates like the others.

## Switch off (tests only)

`DIT_DRIVE_ASK=0` in the environment or the setting `drive_ask` = false restores the old automatic chain. The test suite sets it for the older tests.

## Drive roles are his, in the app (2026-11-10, branch feat/drive-roles-in-app)

Requirement: no exclusion list; the app shows every drive and the user sets its role in the app.

* Four roles, stored in `drive_choice.role`: **Camera card** (`card`), **Backup drive** (`target`), **Ignore** (`ignore`), **Off limits** (`off_limits`). Set only from the app window (`POST /api/drives/<key>/role` or `/choose`, human only: an agent header is refused).
* **Off limits** = the app never probes, reads, scans, lists, copies to or writes the drive (the early branch in `Hub._attach` holds it by name before any look at it). Leaving it needs a second click that shows one plain warning line.
* **No list decides a role any more.** `DIT_EXCLUDED_VOLUMES`, `DIT_EXCLUDED_UUIDS`, `DIT_OFF_LIMITS_VOLUMES` and `DIT_DRIVE_COPY_VOLUME` are read ONCE (`choice.seed_roles`, setting `role_seed_v2`) to give the defaults: STUDIO-SYS-01 = Ignore, STUDIO-SYS-02 = Ignore, A001 = Off limits (by name and by UUID). Rows are `source = default`; his later choice is never overwritten. A 2T5- name, a vault marker or a `DIT_SYSTEM_VOLUMES` entry no longer makes a drive "system, never a backup drive": the popup asks. Only the boot / internal disk (by device class) is "this Mac's system disk" and is not selectable.
* `DIT_SYSTEM_VOLUMES`, `DIT_OTHER_SENTINELS` and the `DIT_FORMAT_*` lists stay for what they still mean: never a camera card, the `_DIT-OFFLOADS` dedicated folder, and **format protection, which is independent of roles** (a protected UUID no longer has to be in an exclusion list; `lists_missing` fails closed on a malformed UUID instead). A drive set to Ignore or Off limits is never formattable.
* `GET /api/drives/all` lists EVERY drive: plugged in and remembered, role, free space (last known, with its date, when unplugged), format protection, last-seen Mac. The Drives tab shows it, with an "Other drives" group (ignored, off limits, system) that is visible but not offered as backup targets.
* Roles replicate: `drive_choice` is in the dual-active table set (`dual.SHARED` / `STAMPED`), so a role set on one Mac reaches the other (tests/test_drive_roles_sync.py). The earlier statement above that nothing here syncs is superseded; forgetting a drive (a delete) stays local.
* Stale rows: `choice.repair_stale_system_ignores_once` (setting `role_repair_v2`) deletes the `Ignore` rows that the old system rule left for drives named in `DIT_SYSTEM_VOLUMES`, so those drives ask again. Each deleted row is in the audit log in full.
