# Player, proxies / dailies, queue, LUTs, power: API (feature/player-api)

All routes use the existing auth and routing: GET works on both listeners; POST follows the existing rules (loopback, or the tailnet listener with "remote actions").
`clip_id` = `"<job_id>~<url-encoded rel>"`, also in `/api/library` entries (`clip_id`, `proxy_state`). A chaptered take is ONE id (any member resolves to it).
Frame numbers (`f`, `start_frame`) are 0-based from the first frame of the take, chapters included. They are NOT timecode: add `tc_start` yourself.

## Player

`GET /api/clips/{id}/play` ->
```
{status: "ready"|"building"|"unsupported"|"needs_decoder", src, kind: "native"|"proxy"|null, fps, tc_start, duration_frames, width, height, codec,
 camera_log, view_lut: {id,name,url,input,output,dim,size}|null, audio: [{label, src, kind: "camera"|"recorder"|"camera_wav", offset_samples, sample_rate, channels}],
 chapters: [{file, start_frame, frames}], decoder_note,
 // added fields (nothing renamed):
 clip_id, job_id, rel, name, camera_log_basis, view_lut_baked, on_other_mac, location: "here"|"other_mac"|"missing", proxy_state, family, can_build_proxy, progress, signup, frame_numbering}
```
* `status: "building"`: the proxy is queued / being made; `progress` 0..1 when known. Poll or watch the live stream.
* `status: "needs_decoder"`: RAW with no decoder here; `decoder_note` names it, `signup` = {url, what, asks}.
* `status: "unsupported"` + `on_other_mac: true`: show "on other Mac". `can_build_proxy: true` + status unsupported: no proxy yet, `POST .../proxy` makes one.
* `view_lut`: null for RAW already put through the vendor RAW-to-Rec.709 (`view_lut_baked: true`). `offset_samples` = sample of the sound file that sits at the clip's first frame (av-sync); negative = the sound starts after the picture.
  `audio[].method` = how av-sync matched it, as `"tc"`, `"scene-take"`, `"waveform"`, `"clap"` or `"manual"` (`method_raw` keeps the av-sync string, e.g. `timecode+waveform`; a camera WAV reads as `tc`).
  Recorder / camera-WAV `src` is a cached MP3 mix (`/api/audio/...`, Range supported); the camera audio is inside `src` (`kind: "camera"`).

`POST /api/clip/fields` and `/api/clip/fields/bulk` accept `circled`, a field of its own (since 2026-11-08 it is no longer the same as `flag`; `flag` means "attention", `circled` means "circled take" and is the only one ALE, FCPXML, EDL and the Circled column export). The value a person typed wins, even when it is false; only when nobody typed it does the recorder's own iXML CIRCLED flag count. `/api/library` entries carry `circled: bool` and `recorder_circled: bool` (read-only).

`GET /api/clips/{id}/media[?kind=native|proxy]` -> the video, HTTP Range (200 / 206 / 416, `Accept-Ranges: bytes`).
`GET /api/clips/{id}/frame?f=<frame>&w=<px>[&lut=<lut id>|auto]` -> `image/jpeg` of EXACTLY that frame (proxy when ready, else the source, RAW decoded). 416 outside the take, 501 no decoder, 404 other Mac / unknown LUT.
`POST /api/clips/{id}/proxy` -> queue the player proxy at the top of the queue: `{ok, proxy: {state}}`.
`GET /api/luts` -> `{luts: [{id,name,group,input,output,dim,size,source,default_for,url,show?}], by_log: {"LogC3": id, ...}, gaps: {...}}`;
`GET /api/luts/{id}.cube` -> the .cube (WebGL: `dim` 3 -> 3D texture; `dim` 1 -> 1D curve);
`POST /api/luts {name, cube, make_default?}` -> uploads a project show LUT (validated, <= 20 MB) -> `{ok, lut}`.
`GET /api/decoders` -> what decodes what on this Mac + the bundled ffmpeg (version, checksum state). Each RAW row (`braw`, `r3d`, `arri`) has `installed`, `tool`, `version` and `pin`
(`ok` = the vendored tool's SHA-256 equals `vendor/decoders/MANIFEST.json`; `mismatch` = present but different, NOT used).

### RED R3D and ARRIRAW (measured on official samples, both Macs, 2026-11-08)
* **Tools**: `REDline` (inside REDCINE-X PRO 65.2.1; x86_64, Rosetta) and `art-cmd` 1.1.1 (universal, Metal). They live in `the decoders folder (DIT_DECODERS_DIR)/{redline,art-cmd}` (or `$DIT_DECODERS_DIR`),
  put there by `bin/fetch-decoders.sh` (no admin rights; checksum-pinned; nothing is fetched at run time; a second Mac gets an rsync of the folder). A tool whose checksum differs is not used.
* **Probe** (header only, nothing decoded): exact fps, frame count, size, camera, reel, start timecode. RED timecode = `Abs TC` (time of day / external), the one REDCINE-X shows, at the clip's
  PLAYBACK rate (a KOMODO shot at 59.94 and set to 23.976 reads 23.976). ARRIRAW lives in `.mxf`: `family` is `arri` when ffprobe cannot decode the picture; ARRI ProRes MXF stays `ffmpeg`.
* **Picture**: Rec.709 from the vendor (REDline default IPP2 look, NOT `--useMeta`; art-cmd `Rec.709/D65/BT.1886`), so `view_lut_baked: true`, `view_lut: null`. No LUT is stacked on top.
* **/frame**: one frame through the tool (RED: TIFF, ARRI: a one-frame ProRes MXF), then ffmpeg -> JPEG. It is frame `f` of the clip: against the whole-clip render the same frame differs by
  MAE 1.2-1.4 (ARRI's temporal noise reduction and the ProRes round trip), the neighbours by 4-10.
* **Proxy / dailies**: the tool writes the WHOLE clip as ONE ProRes file (`dit-px-*` folder next to the output; `lt`, or `hq` for ProRes / DNxHR presets), ffmpeg does everything else (burn-in,
  LUT, audio, timecode, reel). The header's frame count is the truth: a decoder that returns another number fails the verify. REDline uses `--enableGpuDecode` (same picture, ~5x less CPU).
* **Audio**: ARRI MXF carries 2 mono tracks, merged to stereo in the player proxy. R3D with in-camera audio is NOT tested (the sample has none).
* **Not covered**: a multi-segment R3D (`_001`, `_002`) was not available; ARRIRAW `.ari` / `.arx` sequences and ARRI HDE were not available; Canon RAW has no decoder.

## Proxies and dailies

`GET /api/proxy-presets` -> `{presets: [...]}` (built-in `edit`, `avid`, `dailies` + saved custom). `POST /api/proxy-presets {name, codec, res, audio, lut, tc_track, tc_burn, watermark, avid?, ale?}` saves one.
Preset / job schema:
```
codec: prores_proxy|prores_lt|prores_422|prores_hq|dnxhr_lb|dnxhr_sq|dnxhr_hq|h264|h265
res: {mode: "full"|"half"|"quarter"|"width"|"height"|"custom", value|width|height}      (aspect kept, never upscaled)
audio: "camera"|"synced"|"both"|"none"        (synced = recorder sound from av-sync; no link -> camera audio, said in the result)
lut: {on, source: "auto"|"show"|"file", file_id}       (baked with lut3d BEFORE scaling; auto = the clip's detected log)
tc_track: {mode: "source"|"zero"|"custom", start}      (the timecode written INTO the file; reel name always = source reel)
tc_burn: {mode: "off"|"source"|"file"|"frames", <item style>}   (source = running source TC, file = what tc_track says, frames = counter)
watermark: {on, items: [{field: "clip_name"|"scene_take"|"camera"|"date"|"custom_text", text?, x_pct, y_pct, anchor: tl|tc|tr|cl|c|cr|bl|bc|br, scale_pct,
            text_color, text_opacity, bg: "none"|"box"|"bar", bg_color, bg_opacity, padding_pct, outline, shadow}]}      (x/y/size are % of the OUTPUT frame)
avid: true -> DNxHR in MXF + an ALE per roll          (the older `position/size/opacity/box` shape is still accepted and mapped onto items)
```
`POST /api/proxies {clip_ids:[...] and/or roll: <job id | card label>, preset: "<id>" | {inline preset}, dest: {mode:"default"} | {mode:"custom", path}, name?, top?}` -> `{ok, job, skipped_other_mac}`.
Outputs: the SAME base name as the source (extension by codec: `.mov`, `.mxf` for Avid), the same folders below `<dest>/<preset>/<roll>/`, same fps, same frame count, same start TC + reel, camera audio layout kept,
chaptered takes 1:1 per file. Default dest: `_DIT-PROXIES/<preset>/<roll>/` on copy A. Never the data volume, the Drive-copy volume or the boot disk. Each clip is verified against its source (`verify.checks.name|fps|tc|reel|frames|audio`).

## Queue

`GET /api/queue[?clips=0][&all=1]` and `GET /api/proxy-jobs` -> `{jobs: [...], hold, paused, parallel, offload_running, worker, power}`; a job:
```
{id,name,kind,state: queued|running|paused|stopped|done|partial|failed|cancelled, pos, preset, dest, clips_total, clips_done, clips_ok, clips_failed, bytes_out, elapsed, eta_s,
 frames_done, frames_total, pct, free_bytes, waiting: "Waiting: battery 28%, floor 30%"|null, energy: {estimate_pct, spent_pct, joules, hardware_encode, basis},
 current: {rel, frames_done, frames_total, encode_fps, speed, pct, suspended}|null,
 clips: [{clip_id, rel, state, out, reason, frames, bytes, secs, verify: {ok, checks{name,fps,tc,reel,frames,audio}: {ok,want,got}}}]}
```
`POST /api/queue/{id}/move {to: "top"|"up"|"down"|<0-based position>}` · `/pause` (freezes the encode) · `/resume` · `/stop` (kills the encode, removes the half file, job "stopped", resumes at the unfinished clips) ·
`/cancel` (finished outputs are kept) · `/retry` (failed clips only) · `/start-now` (lifts the battery floor for that job).
`POST /api/queue/stop-all` (stops the running job and holds the whole queue) · `/pause-all` · `/resume-all`.
The queue is stored in the database: it survives a restart / reboot and resumes at the clip it was on. One encode at a time (`queue_parallel` 1..2). A running offload always wins: encodes are frozen while a card copies.
Live progress: the existing SSE stream `/api/live/stream` carries `dailies: [{id,name,state,clip,frames_done,frames_total,pct,fps,speed,suspended}]` next to the offload jobs.

## Power saver

`GET /api/power` -> `{battery: {has_battery, pct, ac, charging, minutes_remaining, unplugged_s, capacity_wh}, low_power_mode, power_saver: {on, auto, floor_pct}, power_saver_active, active_because, heavy_work_allowed, wait_reason, light_floor_pct}`.
`POST /api/power {power_saver: {on, auto, floor_pct}}` (or the three keys at top level). Heavy work (proxies, dailies, RAW decode) always runs at background priority; with Power saver active and on battery it waits below the floor
(default 30 %; sound sync / slate OCR 15 %). Auto turns Power saver on in macOS Low Power Mode and after 10 minutes unplugged. Offload / copy / verify are never held.

## Settings added
`make_proxies` (player proxy, ON), `auto_dailies_preset` ("" = OFF), `queue_parallel`, `queue_hold`, `queue_paused`, `proxy_presets`, `show_lut_id`, `power_saver`.
