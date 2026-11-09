# Player, proxies and queue UI (look A, branch feature/player-ui)

Requirement: a built-in player in the app that also plays BRAW, RED RAW and ARRIRAW if possible, then LUT / no LUT, false color, zebra, focus peaking, camera or recorded sound toggle, overlays and aspect frames with opacity sliders,
false color "like in blackmagic in camera", dailies / proxies from the raw files (same names, same frame rate), a progress bar, a queue, Stop, power saver mode.

| file | what |
|---|---|
| `ui/player.js` + `ui/player.css` | the viewer (opens from a thumbnail, the Play button on a clip row, or Space on a row; a bottom sheet on a phone) |
| `ui/player-gl.js` | WebGL2: .cube LUT, false color, zebra, peaking in ONE fragment shader; the camera log curves (JS and GLSL) |
| `ui/proxies.js` + `ui/proxies.css` | Make proxies / dailies dialog, queue panel, header job + battery indicators, Settings switches, `DITPower` |
| `ui/slate.js` | `Play` button on a video row, `Make proxies...` in the selection bar, exports `edit`, `val`, `cname` |
| `ui/app.js`, `ui/live.js` | `Proxies` button on a card; `state.proxy_queue` / live `proxy_queue` feed the queue |

## Keys
Space play/pause · J reverse shuttle (more presses faster) · K pause · **Shift+L** forward shuttle · arrows 1 frame · Shift+arrows 1 s · `[` or I mark in · `]` or Shift+O mark out · R loop · X clear marks ·
A sound source (Camera / Recorder / Both) · **L LUT on / No LUT** · F false color · Z zebra · P peaking · **O cycles the saved overlay sets** · double-click the picture = full screen.
Two collisions were settled by The owner's newest wording: L is the LUT (so forward shuttle moved to Shift+L) and O is overlays (so Out is `]` or Shift+O).

## What the server must send (contract the UI is built to)
* `GET /api/clips/<job_id>~<url-encoded rel>/play` (the id format of `dit/proxy.py clip_id`): `status` ready | building | needs_decoder | unsupported | other_mac, `src`, `kind` native | proxy, `fps`, `tc_start` ("HH:MM:SS:FF"), `duration_frames`, `width`, `height`, `codec`,
  `camera_log` (text: "S-Log3", "LogC4", "BMD Film Gen5", "Log3G10", "Apple Log", "V-Log", "GoPro Flat", Rec.709 or empty), `view_lut` (id or name), `view_lut_baked`, `audio[]` {label, src, kind camera | recorder | camera_wav, offset_samples, sample_rate, channels, **method** (new: "timecode+waveform")},
  `chapters[]` {file, start_frame, frames}, `decoder_note`, `progress` (0 to 1, while building), `peer` (for other_mac).
  `offset_samples` is the recorder sample that lines up with the first frame (`a_at_v0` in dit/avsync.py): recorder position = video time + offset_samples / sample_rate.
* `GET /api/clips/<id>/frame?f=&w=` JPEG, `POST /api/clips/<id>/proxy`, `GET /api/luts` ({luts:[{id, name, url}]}), `.cube` files at `url`.
* Proxy / dailies: `GET|POST /api/proxy-presets`, `POST /api/proxies {clip_ids | roll, preset, preset_id, queue}`, `GET /api/queue` ({queue:[job], paused_all, offload_active}),
  `POST /api/queue/<id>/move {to:'top'|n}|pause|resume|stop|cancel|retry|start`, `POST /api/queue/all/pause|resume|stop`.
  job = {id, name, preset, state running|queued|paused|stopped|done|failed|cancelled|waiting_battery|paused_offload, done, total, frac, current:{name, frac}, fps, speed, eta_s, elapsed_s, bytes, dest_free, battery_floor,
  clips:[{name, rel, state, frac, verify:{name, fps, tc, frames}, error, error_text}]}.
* Push: put the same object under `proxy_queue` in `/api/state` and in the live stream frame (the plain `queue` there is the offload queue). Without it the page polls `/api/queue` every 1.5 s while a job runs, 15 s idle, never while hidden.
* State: `battery` {pct, charging, runtime_min, low_power, floor, cost_pct_per_clip}. Settings keys: `dailies_after_offload` (false), `dailies_preset`, `power_saver` (false), `power_saver_auto` (true), `battery_floor` (30). Unlisted keys are kept in this browser.
* `POST /api/clip/fields` must accept `circled` (the player's Circle take button; today the server answers 400 "unknown clip field" and the UI says so calmly).

## False color
Blackmagic's scheme (Pocket Cinema Camera manual, March 2025, "False Color": chart 95%WC / 80%WC / MG+1 / 18%MG / NBDL / BDL). Colors are sampled from the manual's chart; band edges are read off the chart and expressed in stops around 18% grey:
purple (119,22,119) below -3 · blue (30,0,219) -3 to -2 · green (86,200,60) +-0.4 · pink (241,179,188) +0.5 to +1.25 · yellow (252,247,24) from clip-0.45 · red (226,12,2) from clip-0.15 · the rest greyscale.
It always measures the ORIGINAL signal (never the LUT'd picture): the code value goes through the clip's camera log curve to scene exposure. Rec.709 clips are measured as IRE on the 709 signal; an unknown curve says "curve unknown, IRE on raw signal".

## Tests
`tests/ui_player.py` (114 checks) and `tests/ui_proxies.py` (77 checks) run a real server and a Playwright Chromium; the new API is answered by `tests/player_fixture.py` (fixture only, never shipped). `tests/shots_player.py <dir>` writes the shots and the CPU numbers.
Playwright's bundled Chromium has no H.264, so the fixture video is VP9 webm; the real proxies are H.264 mp4. The sync API answers fixture routes only while inside a Playwright call: use `pg.wait_for_timeout`, not `time.sleep`.
