# Phone companion API (pairing, controls, local network, both Macs)

The phone page `/m` and a later native app use only these routes plus the live stream `GET /api/live/stream`. Rules and shapes live here and on the server, never only in the page.

## Who may do what
| Where the request comes from | Reads | Actions |
|---|---|---|
| This Mac's own window (loopback, page token) | everything | everything it could before |
| Tailscale address (read-only listener) | the same read-only API as before. Any device on this tailnet can read it without pairing: project and client names, the drive and report lists and the audit tail. Footage, frames and thumbnails stay behind `tailnet_media` | a PAIRED phone, with `remote_actions` on, only the list below. Pairing is needed to act, not to read |
| Local network (third listener, setting `phone_lan`, off by default) | before pairing: the page, `/api/health`, `/api/live/stream`, `/api/alerts`, `/api/phone/status` and a MINIMAL `/api/state` (see below); after pairing: the tailnet's read-only set | as the tailnet |

An unpaired phone on the local network gets `GET /api/state` as `{version, now, role, live, read_only: true, minimal: true, paired: false, alerts: [{id, kind, level, text, created}], seq}`: no user name, project, day, settings, cards, drive names or paths. The same request from a paired phone, or from the tailnet, returns the full state. The local-network listener speaks plain http, so the pairing code and the paired-device token cross the Wi-Fi in cleartext: pair on a network you trust, or use the tailnet address (encrypted by Tailscale).
Never `0.0.0.0`. The local-network listener binds ONE private address (the Wi-Fi, Ethernet or iPhone-hotspot address), refuses a source that is not private (RFC 1918, link-local, loopback), is rebound when the address changes and is closed, with every open connection, the moment the switch goes off. Footage, frames and sound stay behind `tailnet_media` on both.

## Credentials
* Paired-device token: header `X-DIT-Phone: <token>` (never `Authorization` or `X-DIT-Agent`: those mean "an agent" and are refused for a phone). The Mac keeps `sha256(salt:dev:token)` only.
* Every action carries `X-DIT-Request-Id` (8 to 64 of `A-Z a-z 0-9 _ -`). The same id from the same device acts once; the first answer is returned again with `"replayed": true`. A second request with the id still running answers 409 `busy`.
* Proxy headers (`X-Forwarded-*`, `Tailscale-*`, `Via`, ...) on a phone action are refused (403 `forwarded`).

## Pairing
| Route | Who | Body | Answer |
|---|---|---|---|
| `POST /api/phone/pair/start` | Mac window | none | `{code: "XXXX-XXXX", expires_in_s: 300, expires_at, tailnet: {ip, url, qr_svg, home_screen_name}, lan: {...}}` |
| `POST /api/phone/pair/cancel` | Mac window | none | `{ok}` |
| `POST /api/phone/pair` | the phone | `{code, name}` | `{ok, token, device: {id, name}, kind}` (the token is shown once). 403 with the reason: no pairing in progress, expired, wrong code (n tries left), locked (25 wrong tries in all); 429 for an address that tried too often. `GET /api/phone/pairing` (Mac window) says none / active / used / expired / locked |
| `GET /api/phone/status` | anyone | | `{paired, device, kind: tailnet|lan|loopback, remote_actions, can_act, primary, role, lan, stale_hours, start_over, version}` |
| `POST /api/phone/forget` | the phone | none | `{ok, forgot}`; works with `remote_actions` off |
| `POST /api/phone/device/revoke` | Mac window | `{id}` | `{ok, forgot}`; a device is switched off, never deleted |
| `GET /api/phone/setup` | Mac window | | switches, addresses with QR, paired devices, pairing state, jobs removed from the list |
The code: 8 characters from `A-Z` and `2-9` without `0 O 1 I L`, 5 minutes, one use, one active code, held in memory as a salted hash. The Home Screen names are `2T5 DIT+` (Tailscale) and `2T5 DIT+ LAN` (local network): two icons, two origins, each pairs once.

## Controls (one door for this Mac and for the other Mac of the group)
`POST /api/mac/<slot>/act`  body `{verb, job?, key?, mount?}`. `slot` is this Mac's slot or another member's (`GET /api/phone/macs`).

| verb | needs | what it does |
|---|---|---|
| `start` | `key` of a waiting card | Start offload (the existing Copy click) |
| `stop` | `job` | the existing pause: halts at a file boundary, deletes nothing |
| `restart` | `job` | the existing resume: only unfinished files are redone |
| `cancel` | `job` | only a job that has copied nothing |
| `retry` | `job` | redo failed files / a failed MHL |
| `dismiss` / `undismiss` | `job` | "Remove from list": a flag in a per-Mac table, only for a stale job. A phone may undo for 5 minutes, later only the Mac |
| `start-over` | `job` | off until `phone_start_over` is on: abandon a stopped job (kept, marked cancelled) and copy the same card again into a new folder |
| `eject` | `mount` | `diskutil eject` after the strict check below |
There is no verb that formats, erases or deletes media, changes a setting, signs clearance or answers for a drive's role. Answers: `200 {ok, ...}` or the refusal `{error: "<plain words>"}` with 400 / 403 / 404 / 409 / 503.

A phone may POST exactly two routes: `POST /api/mac/<slot>/act` (every button) and `POST /api/phone/forget`, plus the pairing exchange `POST /api/phone/pair`. Everything else answers 403 to a phone: no project, day, card, drive-role, drive-assignment or camera/card-name route (so nothing can redirect the next offload or write onto a card). The same default-deny list is in `dit/phone.py` (`POST_ALLOWED`), `ui/m-shim.js` (`M_POST_OK`) and this page; `tests/test_phone.py::test_the_phone_list_is_exactly_its_buttons_and_every_source_of_it_agrees` fails when they drift.

Read routes for the phone page (a paired token, or the Mac's own window): `GET /api/phone/status`, `/api/phone/controls[?mac=]`, `/api/phone/safe[?drive=]`, `/api/phone/macs`, `/api/phone/hidden` (jobs this phone's Mac took off the list, with `undo_ok` and `undo_left_s`).

Request ids: a refusal or an error is never kept under its id (the Mac re-checks every time, so a retry from the same sheet can succeed); only a success is replayed. The same id for a different request answers 422 `request_id_reused`.

### Reasons before the tap
`GET /api/phone/controls[?mac=<slot>]` -> `{mac, away, primary, stale_hours, start_over, pending: [{key, name, camera}], jobs: [{id, card, state, copied, can: {stop, restart, cancel, retry, dismiss, start_over}}], drives: [...]}` where every `can.*` is `{ok, why}`.
`GET /api/phone/safe[?drive=<mount>]` -> `{ok, name, kind, mount, reasons, notes, why}`: "Safe" is `ok` with no `why`; "Not safe yet: <why>" otherwise. The same function runs again when the action arrives.

Eject is refused ("Not safe yet") while: the volume is protected or a system volume; a copy reads or writes it (verify and MHL steps included); a card is not copied and verified on both drives; a drive holds an unverified copy, or a queued, stopped, failed or partial copy; the day needs clearance and the card is not cleared ("Needs clearance on the Mac": the phone never signs).

A job is stale (may be removed from the list) only when ALL hold: failed, cancelled, or stopped / waiting with its card gone; not running; no activity for `phone_stale_hours` (default 6); and not the only record of verified files that a report lists.

## Both Macs from one page
`GET /api/phone/macs` -> `{macs: [{slot, name, this, up, state?, cause?, controllable?}], this}`. A Mac that is away shows `away: true` in `controls?mac=` with no jobs and no drives, and an action for it answers 503 "nothing was done". A Mac that answers but cannot show its controls (older DIT+, a refusal) shows its own error text, not "away".
Job ids are per Mac (`id >> 40` is the Mac's slot) and the other Mac's jobs replicate in, so every action on a job is refused unless the Mac holding it is the one acting (409 "that job belongs to the other Mac"); this Mac's list shows its own jobs only. The action RUNS on the Mac that owns the card: the receiving Mac forwards `POST /api/node/act` over the signed node link (`{verb, args, origin: {kind: phone|mac, device, mac}, rid}`); the owning Mac checks its own `remote_actions` (for a phone origin), runs the same preconditions at that moment, acts, and audits `via=other-mac` with `from_mac`, `device` and `origin`. `GET /api/node/controls` (signed) gives the owning Mac's controls.

## Audit
Every phone action is `via=phone` with `device` and `device_id` on every line it writes (including the lines a started-over copy writes later), plus one `phone_action` line `{path, rid, status, kind, verb, job|mount|key}`. Other lines: `phone_paired`, `phone_forgotten`, `phone_pair_failed` (address, never the code), `phone_pair_locked`, `phone_lan_open`, `phone_lan_closed`, `phone_lan_switch`, `job_dismissed`, `job_undismissed`, `job_start_over`, `phone_eject`, `node_act`.

## Settings (owner only, this Mac's own window)
`remote_actions` (paired phones may act), `phone_lan` (the network listener), `phone_stale_hours` (1 to 720, default 6), `phone_start_over` (default off).
