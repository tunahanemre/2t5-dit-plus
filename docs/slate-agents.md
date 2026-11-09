# Agents fill unreadable slates (2T5 DIT+, 2026-11-08)

Requirement: connected AI agents can fill in the slate info as an option for unreadable slates.
The slate reader (docs/SLATES.md) never writes a value it is not sure of, so many real handwritten boards end as "Slate found, couldn't read" with the frame kept.
With this option the `dit` agent (Claude subscription, no paid API) looks at those frames and fills what is plainly written. Code: `dit/slateagent.py`, `bin/slate-agent-run`.

## Setting
`slate_agent_fill` (bool, default true), label "Agents can fill unreadable slates". Set with `POST /api/settings {"slate_agent_fill": false}`. Off: every fill / claim / skip is refused (409, logged in
`door_log`), no runner starts. **Settings in this code base are per Mac (the `setting` table is not in the sync set), exactly like `read_slates`**; switch it on both Macs.

## Provenance of a slate field
`clip.user[field]` (fields `scene shot take roll camera`; `roll` and `camera` are new optional text fields, added to `dit/slate.py FIELDS`, an agent may fill them, they never make a clip pending):

| entry | meaning |
|---|---|
| no `src` | typed (or cleared) by a person: **'typed'** |
| `src: "slate"` | filled by the OCR reader: **'slate'** |
| `src: "agent:<name>"` (+ `conf: "clear"`) | filled by an agent: **'agent:dit'** |
| `src: "agent-undone"`, `v: ""` | an agent's value a person took back: stays empty, neither the reader nor an agent fills it again |

A field is **empty** only when it has no entry at all and the camera file does not carry it. A typed-then-cleared field is not empty. An agent never overwrites anything; the OCR reader still never overwrites typed or
OCR values, and a value that passes its vote may replace an agent value. Accepting a suggestion writes the value **as typed** (a person agreed; `from: "agent:dit"` records who suggested it).
The page gets the marks in the library payload: `slate.provenance`, `slate.suggestion {agent, fields, note, ts}`, `slate.agent {agent, result, note, ts}` (and `user[field].src` as before).

## Door (loopback only for writes; reads need no token)
* `GET /api/door/slates/pending?limit=20&project=&include_checked=0&scope=mine` -> `{enabled, clips:[{clip_id, clip_name, rel, job_id, project, card, frames:[{url, tc, t, kind}], board_crops:[url], ocr_partial:{field:{v,conf}}, ocr_maybe, ocr_text, upside_down, empty_fields:[...], optional_fields:[...], neighbours:{previous, next}, claimed_by}]}`.
  `neighbours.*` = `{clip_id, clip_name, scene, shot, take, roll, camera, provenance}` of the previous/next clip of the same card. Not listed: clips with no empty field, a live claim, an open suggestion, or one the agent already answered for **this reading** of the slate (a new reading, e.g. a rescan, makes it eligible again). Only clips this Mac authored (see "Two Macs"), `scope=all` lists the other Mac's too.
* `GET /api/door/slates/{clip_id}/frame?t=<s>&w=<px>` -> JPEG cut on request from the verified copy (upright, up to 3840 px, nothing stored); `.../crop?t=<s>` -> the straightened board (Vision rectangle) or the whole frame at 2400 px. 404 when the copy is not connected; `frames[0]` is the small stored slate frame (`/api/thumb/<job>/<rel>?kind=slate`).
* `POST /api/door/slates/{clip_id}/claim` -> claims the clip for 20 minutes (`slate_claim` in the clip record). Another owner's live claim: 409.
* `POST /api/door/slates/{clip_id}/fill {fields:{...}, agent, confidence:"clear"|"unsure", note}` (agent token, rights `full`):
  * `clear`: only EMPTY fields are written, marked `agent:<name>`. Answer `{ok, result:"filled"|"nothing", filled, skipped:{field:why}, rejected:{field:why}, undo}`.
  * `unsure`: stores `slate_suggest {status:"open", fields, agent, note, ts}` and fills nothing (the page shows "Agent suggests ... Accept / Dismiss"). Answer `{result:"suggested", suggested, ...}`.
  * Values are checked like the reader's own (scene/shot shape, take = number 1-40 or letter A-E, no date-shaped scene, no decimal shot; roll/camera short text); a bad value is `rejected`, never written. Unknown field = 400. No slate on the clip = 409.
  * The token decides who `agent` is: a different name in the body is 400. Audit rows `slate_agent_fill` / `slate_agent_suggest` (hash-chained audit log) plus `door_log`. The claim is released.
* `POST /api/door/slates/{clip_id}/skip {note}` -> "I looked and could not tell": remembered with the reason, not asked again for this reading.
* The same three verbs exist on `/api/door/act`: `slate.claim`, `slate.fill`, `slate.skip` (args include `clip_id`). `the read-only agent` (rights `read`) is refused (403) on all of them; no token = 401; the tailnet listener never takes them.
* Person routes (the page, no token): `POST /api/clip/{clip_id}/slate/accept-suggestion {fields?: [...]}`, `.../dismiss-suggestion`, `.../undo-agent` (every `agent:` field goes back to empty, `slate_agent.result = "undone"`). Audit rows `slate_agent_accept`, `slate_agent_dismiss`, `slate_agent_undo`.
* `POST /api/clip/{clip_id}/slate/restore-suggestion` (Undo of Dismiss; a dismissed suggestion is open again). accept / dismiss / restore / undo-agent answer `{ok, user, suggestion}` (`suggestion` = the open one `{fields, agent, note}` or null); the library item also carries `suggestion`. `GET /api/door/slates/pending` also returns `{n, online}`; `?count=1` gives only `{enabled, n, online, clips:[{job_id, rel}]}`. `/api/state` settings carries `slate_agent_fill`.
* `GET /api/door/slates/status` -> `{enabled, pending, running, can_run_now, why_not, claude, last_event}`.
* `clip_id` = `<job_id>~<url-encoded rel>` as in the player API.

## Two Macs
* Clip rows are authored by the Mac that offloaded them and only that Mac's row travels (docs/DUAL-ACTIVE.md). An edit made on the other Mac to a clip it did not author stays on that Mac, for typed values too. So **a Mac only asks agents about clips it authored** and refuses to fill others (409 "other Mac"): two Macs can never both fill one clip. The claim covers overlapping runs on one Mac and is visible to the peer inside the clip row.
* Merge of a clip row arriving from its author (`dual._merge_clip_user`, `dual.entry_key`), per field, the larger wins: typed (3) > slate (2) > agent-undone (1) > agent (0); same rank: newer stamp wins (names too), except two agent fills where the older stays (no flip-flop). A typed value on either Mac therefore beats an agent value. `slate_suggest`, `slate_claim`, `slate_agent` merge by the newer `ts` (a dismissal stays dismissed). Undo travels as the `agent-undone` entry, so the other Mac loses the value too.

## The AI that reads
The runner does not depend on our `dit` agent: outside DoPs have none. Code: `dit/slateai.py` (runs inside the server; `bin/slate-agent-run` only starts a run by hand and waits). **Per-Mac settings, never synced** (`POST /api/settings`):

| setting | values | |
|---|---|---|
| `slate_ai_provider` | `none` (default on a fresh Mac) · `claude` · `gemini` · `openai` · `local` | `local` = any OpenAI-compatible server (Ollama, LM Studio) at `slate_ai_base_url` (default `http://127.0.0.1:11434/v1`) |
| `slate_ai_mode` | `cli` (default) · `api_key` | cli = the vendor's own command line tool, logged in by the user · api_key = the vendor's API |
| `slate_ai_model` | `""` = default | defaults: claude cli `sonnet` / api `claude-sonnet-4-5` · gemini `gemini-2.5-flash` · openai api `gpt-4o` (codex cli: its own default) · local `llava` |
| `slate_agent_fill` | bool, default true | the master switch from above (also gates the door); with provider `none` nothing runs |

Adapters: claude = `claude -p` (single tool Read on the scratch folder, no Bash/MCP/skills/user settings, no saved session) or the Messages API; gemini = `gemini -p` with the frames attached by `@file`, `--approval-mode plan` (read-only) or `generateContent`; openai = `codex exec -i <frames> --sandbox read-only` or Chat Completions with `response_format json_object`; local = Chat Completions at the given address. **Keys only in the macOS Keychain** (service `2T5 DIT+ slate AI`, account = provider) via `POST /api/slate-ai/key {provider, key}` (this Mac's own address only; empty key = remove); never in the database, a sync, a log, an audit line, a report or any answer (tested). A key travels only in a request header.
Every provider gets the same prompt and must return the same strict JSON per field: `{board_visible, scene|shot|take|roll|camera: {value, certainty: clear|unsure|none, why}, note}` (the short form `{fields:{f:v}, confidence, note}` is accepted too; it carries no reason, so it can only suggest). The answer is judged by the same rules for all providers: every value's shape is checked (`slateagent.clean_value`), `clear` needs a reason, anything invalid is dropped (never a fill), only wanted (empty) fields count, nothing is ever written over a value, `unsure` is a suggestion. The model never calls the door; the server fills through `dit/slateagent.py` with the provider as the agent (`agent:claude`, `agent:gemini`, `agent:openai`, `agent:local`). The door stays for connected agents (`agent:dit`).
**What leaves the Mac:** the frames of an unreadable slate (stored frame, 2 to 3 cuts, the board crop; at most 5 small JPEGs), what the reader half-read, the scene/shot/take of the neighbouring clips. No project, client, card or file names. `GET /api/slate-ai/status` returns the plain sentence in `sends_to`, e.g. "The frames of an unreadable slate (...) are sent to Google (Gemini) through the gemini command line tool you are logged in to." The page shows it next to the setting. With provider `none` nothing is ever sent.

API for the page:
* `GET /api/slate-ai/status` -> `{provider, mode, model, model_default, base_url, sends_to, ready, why_not, running, last_run_at, last_run:{clips,filled,suggested,skipped,errors}, providers:{claude|gemini|openai|local:{label, key_saved, cli_found, cli_logged_in (true/false/null=unknown)}}, agent:{...}, agent_fill}`. `cli_logged_in` is a cheap local check (never sends anything); the real proof is the test below.
* `POST /api/slate-ai/key {provider, key}` (loopback only) -> `{ok, key_saved}`.
* `POST /api/slate-ai/test` "Test with a sample slate": sends ONE synthetic printed board (scene 12A, shot 3, take 4; nothing real) to the chosen provider -> `{ok, matched, wrong, answer, ms, error}`.
* `POST /api/slate-ai/run {max_clips?, only?, dry_run?}` -> starts a run now (409 when nothing is chosen / one is going); `bin/slate-agent-run` wraps it.
* Settings validated: unknown provider/mode, a model name with odd characters, a non-http(s) address = 400.
A run asks clips one at a time (claim, frames cut from the verified copy into the scratch folder with fixed names, answer, fill/suggest/skip). Two provider errors in a row stop the run (the clips stay pending). One run at a time per Mac (thread lock + `<scratch>/run.lock`).

### When it starts (events, no polling)
The server calls `slateagent.kick(reason)` on: a slate found but a field still empty (`found-unread`), a job's slates read (`job-read`, i.e. after an offload), server start-up (`start`, once), the setting switched on. Each kick restarts a 2-minute debounce (`DIT_SLATE_AGENT_DEBOUNCE`); when it fires the run starts only if ALL hold: setting on, pending clips, no run going, the chosen provider is usable (its CLI is found: `DIT_CLAUDE` / `DIT_GEMINI` / `DIT_CODEX`, PATH, `~/.local/bin`, Homebrew; or its API key is in the Keychain), no offload running, Power saver allows light work (battery floor 15%), the provider's service answers on TCP 443 (a local model server needs none). A blocked start for a temporary reason (offload, battery, offline) is retried at most 3 times (10 min, 10 min, 30 min), then it waits for the next event. When the block was the battery, connecting the charger is such an event (`kick("charger")`). `DIT_SLATE_AGENT=0` turns the whole thing off. Logs: `<data>/logs/slate-agent.log`.

## Limits
The AI only reads frames; a board it cannot see stays "Slate found, couldn't read". A CLI that is logged out, or a service that refuses, makes the run log the error (without secrets) and stop; the clips stay pending. Seen on the dev Mac 2026-11-08: the `gemini` CLI 0.46 answers "This client is no longer supported for Gemini Code Assist for individuals" (Google moved individuals to Antigravity), so Gemini there needs an API key; the `codex` CLI is not installed. `cli_logged_in` for gemini is only "credentials file exists"; use "Test with a sample slate".
The `gemini` and `codex` command lines are built from their help text and covered by mocked tests only (no logged-in tool here); the Claude CLI and every API adapter's request shape are covered (API ones mocked, no paid call was made).
Tests: `tests/test_slate_agents.py`, `tests/test_slate_ai.py` (light, no disk images). Real boards: `tests/e2e_slate_agents_real.py` (private sandbox instance, `--provider claude --mode cli`).
Deploy note: a fresh Mac has provider `none`. On The owner's two Macs set it once: `POST /api/settings {"slate_ai_provider":"claude","slate_ai_mode":"cli"}`.
