# First-run check of 2T5 DIT+ (API contract)

The list of what the app needs, per item, is generated: `docs/dependencies.md` (from `dit/firstrun.py`, `python3 -m dit.firstrun docs`). This page is the contract.

Nothing here assumes one studio. No drive names, no 2T5 tools, no private folders: only this Mac's own standard places. Nothing runs `sudo`.

## When it runs
- When the page asks (`GET /api/setup/deps`). A 60 s cache keeps `/api/state` cheap; `?refresh=1` forces a fresh look. Nothing polls.
- Once at every server start (background) and once when the native app opens.
- When a feature that needs an item is used (`firstrun.gate(feature)` looks again at just that item). If the answer changed, the cache is dropped, so `setup_needed` follows.
- So a tool that goes missing later brings the setup screen back (a required item) or shows "Needs X: Install" where it is used (an optional item).

## GET /api/setup/deps
```
{ "product": "2T5 DIT+",
  "mac": {"host", "macos", "arch", "id"},
  "first_run": bool,          // this Mac has not been marked done (see the marker)
  "setup_needed": bool,       // first_run OR a required item is missing / broken / outdated
  "items": [ {
      "id", "name", "required": bool, "needed_for": ["plain feature names"],
      "status": "ok" | "missing" | "outdated" | "broken" | "unknown",
      "version": str|null, "found_at": str|null,
      "how": {"kind": "auto"|"link"|"settings"|"command", "label", "url"?, "action"?, "command"?, "note"?},
      "can_install": bool,    // true only for kind "auto" that can run right now
      "install": null | {"job_id", "state", "pct", "phase", "reason"}   // the latest install job of this item
  } ] }
```
- `how` is always an object, also for items that are `ok` (it says how to get or repair it).
- kinds: `auto` the app installs it itself (no admin) with POST below; `link` a vendor download page (`url`); `settings` an `x-apple.systempreferences:` pane (`url`), or `app:setup/slates` which means "open Setup, Slates inside the app"; `command` a one-line command to copy (`command`), for things only an admin step can do.
- `unknown` means macOS does not let anyone ask (the permissions). It never blocks `setup_needed`. Items 'removable_volumes' becomes `ok` once this Mac has finished a copy itself.
- The four required items: `python_runtime`, `python_parts`, `ffmpeg`, `removable_volumes`.
- `slate_ai` also carries `providers: [{id: claude|gemini|codex, name, installed, signed_in, has_key, usable, found_at, version, how}]` and `chosen`. Settings read: `slate_ai_provider` (claude, gemini, codex or empty = any), `slate_ai_mode` (`off` = nothing needed). Keys in the Keychain: service `2T5 DIT+ slate AI`, account `anthropic`, `gemini` or `openai` (existence only, the key is never read). The `claude` CLI is optional and only for slate reading.

## POST /api/setup/deps/{id}/install
Only items with `how.kind == "auto"`. Answers: `200 {ok, job_id, job}` (also `already_queued` when one is running, `already` when the item is fine), `409 {error, how}` for anything the app may not install, `404` for an unknown id.
It is a job of kind `setup` in the normal queue: shown by `GET /api/queue?all=1`, stopped with `POST /api/queue/{job_id}/stop`, progress in `pct` and `current`/live `phase`. Downloads are checked against the SHA-256 pinned in `vendor/ffmpeg/MANIFEST.json` or `vendor/decoders/MANIFEST.json`; nothing unverified is put in place; the old copy is moved aside, never deleted. Audit lines: `setup_install_start`, `setup_install_done` / `_failed` / `_stopped`. A failed job's reason is plain English and may carry `needs` (e.g. `clt`).
Owner-only: it is refused over the tailnet listener, and a standby Mac may use it.

## First-run marker
`<state dir>/setup.json` on this Mac's internal disk, with this Mac's hardware id. Synced rows, a restored backup or a copy of the file on the other Mac do not count there (the id differs). `POST /api/setup/done` writes it (owner-only) and answers `{ok, first_run: false, setup_needed, required_missing, optional_skipped}`. Marking done with a required item missing is allowed; `setup_needed` then stays true.

## /api/state
Carries `setup_needed` (bool).

## Feature gating
`GET /api/setup/gates` -> `{gates: {feature: null | gate}}` for `r3d, arri, braw, slate_reading, slate_ai, sound_sync, aaf_export, video_tools`.
A gate: `{error: "needs_decoder" (r3d/arri/braw) | "needs_tool", feature, dep, name, status, required, message, how, can_install}`.
The same object is added as `needs` to: the player document when `status == "needs_decoder"`, the proxy result, each family row of `GET /api/decoders`, and `GET /api/export/nle/targets` (`aaf_needs`). The UI shows "Needs REDline: Install" and calls the install route with `dep`.

## Native app (no server)
If the server cannot start because of something missing (no Python, not set up, a program part missing), the native window shows a plain page: what is missing, the command to copy and an "Open Terminal" button, "Check again". Same wording as the screen above.

## Contract notes
Item ids use underscores (`art_cmd`, `slate_ai`). Nothing from the first brief was renamed; additions: `can_install`, `install`, `product`, `providers`/`chosen` on `slate_ai`, `setup_needed` in `/api/state`, `needs`/`aaf_needs`, `GET /api/setup/gates`.
