# Agents fill unreadable slates (2T5 DIT+, 2026-11-08)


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
* The same three verbs exist on `/api/door/act`: `slate.claim`, `slate.fill`, `slate.skip` (args include `clip_id`). `post-agent` (rights `read`) is refused (403) on all of them; no token = 401; the tailnet listener never takes them.
* Person routes (the page, no token): `POST /api/clip/{clip_id}/slate/accept-suggestion {fields?: [...]}`, `.../dismiss-suggestion`, `.../undo-agent` (every `agent:` field goes back to empty, `slate_agent.result = "undone"`). Audit rows `slate_agent_accept`, `slate_agent_dismiss`, `slate_agent_undo`.
* `POST /api/clip/{clip_id}/slate/restore-suggestion` (Undo of Dismiss; a dismissed suggestion is open again). accept / dismiss / restore / undo-agent answer `{ok, user, suggestion}` (`suggestion` = the open one `{fields, agent, note}` or null); the library item also carries `suggestion`. `GET /api/door/slates/pending` also returns `{n, online}`; `?count=1` gives only `{enabled, n, online, clips:[{job_id, rel}]}`. `/api/state` settings carries `slate_agent_fill`.
* `GET /api/door/slates/status` -> `{enabled, pending, running, can_run_now, why_not, claude, last_event}`.
* `clip_id` = `<job_id>~<url-encoded rel>` as in the player API.

## Two Macs
* Clip rows are authored by the Mac that offloaded them and only that Mac's row travels (docs/DUAL-ACTIVE.md). An edit made on the other Mac to a clip it did not author stays on that Mac, for typed values too. So **a Mac only asks agents about clips it authored** and refuses to fill others (409 "other Mac"): two Macs can never both fill one clip. The claim covers overlapping runs on one Mac and is visible to the peer inside the clip row.
* Merge of a clip row arriving from its author (`dual._merge_clip_user`, `dual.entry_key`), per field, the larger wins: typed (3) > slate (2) > agent-undone (1) > agent (0); same rank: newer stamp wins (names too), except two agent fills where the older stays (no flip-flop). A typed value on either Mac therefore beats an agent value. `slate_suggest`, `slate_claim`, `slate_agent` merge by the newer `ts` (a dismissal stays dismissed). Undo travels as the `agent-undone` entry, so the other Mac loses the value too.

## The runner
`bin/slate-agent-run [--max-clips 8] [--only CLIP_ID] [--dry-run] [--model sonnet] [--include-checked]`. For each pending clip: claim, save the frames into its own scratch folder (fixed file names, overwritten, nothing grows), start ONE headless
`claude -p --model sonnet --tools Read --allowedTools Read --permission-mode dontAsk --strict-mcp-config --disable-slash-commands --setting-sources project --no-session-persistence --output-format json`, cwd and only readable folder = the scratch.
The model has the single tool Read: no Bash, no file writes, no web, no MCP, no skills, no user settings / CLAUDE.md. It answers with a JSON verdict per field (`clear` / `unsure` / `none`, with a reason). **The script, not the model, calls the door** with the dit token (the model never sees it): `clear` with a reason and a clean shape -> fill; `unsure` -> suggestion; nothing -> skip with the reason. Fields not wanted (already filled) are dropped.
The prompt forbids copying or counting up from neighbouring clips and says a blank box is `none`. Token: `bin/dit-door issue dit full --save` writes `<state>/door/dit.token` (0600) once; the runner also accepts `DIT_DOOR_TOKEN`. Lock: one run per Mac (`<scratch>/run.lock`, exit 3 when held).

### When it starts (events, no polling)
The server calls `slateagent.kick(reason)` on: a slate found but a field still empty (`found-unread`), a job's slates read (`job-read`, i.e. after an offload), server start-up (`start`, once), the setting switched on. Each kick restarts a 2-minute debounce (`DIT_SLATE_AGENT_DEBOUNCE`); when it fires the run starts only if ALL hold: setting on, pending clips, no run going, the `claude` CLI exists (`DIT_CLAUDE`, PATH, `~/.local/bin`, Homebrew), no offload running, Power saver allows light work (battery floor 15%), the internet is reachable (TCP to api.anthropic.com:443). A blocked start for a temporary reason (offload, battery, offline) is retried at most 3 times (10 min, 10 min, 30 min), then it waits for the next event. `DIT_SLATE_AGENT=0` turns the whole thing off. Logs: `<data>/logs/slate-agent.log`.

## Limits
The agent only reads frames; a board it cannot see stays "Slate found, couldn't read". The runner uses the Claude subscription of the Mac's logged-in `claude` (login ends about every 29 days: skill `claude-login-renew`); with no login the run logs the error and the clips stay pending.
Tests: `tests/test_slate_agents.py` (light, no disk images). Real boards: `tests/e2e_slate_agents_real.py` (private sandbox instance, real `claude`).
