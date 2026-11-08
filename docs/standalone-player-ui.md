# 2T5 DIT+ Player window: the page side

Branch `feature/finder-open-ui`. The routes, token and security are the backend's: **`docs/standalone-player.md` of `feature/finder-open`** (built against commit 0e27124). This page only describes how `ui/standalone.html` uses them.

Files: `ui/standalone.html` (the one page), `ui/solo.js` (window logic), `ui/solo-shim.js` (the helpers the main page gives the shared modules, plus the route mapping below), `ui/solo.css`, and the unchanged shared modules `player.js`, `player-gl.js`, `proxies.js`, `kit.js`, `theme.js`, `brand.css`. Small marked `SOLO` hooks in `player.js` (own route base per clip, Esc does not close the window, info chips TC + duration, `addAudio`, `solo()`, a waveform under each recorder track) and `proxies.js` (a `hook` for Range and Output, the export body, title, drawer class). The window never opens the main DIT+ window, has no project / card / offload screen, no link into DIT+, no "Add to a project".

## What the page calls
| Page action | Route |
|---|---|
| the list (polled every 3 s while visible, and on the shell's `standalone:playlist` event) | `GET /playlist`; reorder / current `POST /playlist {order, current}`; remove `POST /playlist/remove`; "Open the last session again" `POST /playlist/restore` |
| Add files (shell dialog), a folder | `Shell.PickFiles()` then `POST /open {paths, play:true}` |
| a clip | `GET /{id}/play`, `/{id}/frame?f=&w=`, `/{id}/thumb?w=`, `POST /{id}/proxy`, `GET /{id}/luts` |
| sound beside the clip | `GET /{id}/sound` (attached + candidates), `POST /{id}/sound {aid | path}`, `/sound/offset`, `/sound/detach`; the shell's `standalone:sound` event |
| Export (single) / batch | `POST /{id}/export` / `POST /export {ids}`: `{preset: <inline preset of the dailies maker>, out_dir, name?, in_frame?, out_frame?, audio}` |
| progress, Stop, Show in Finder | `GET /exports` (mapped to a queue job so `proxies.js` draws it), `POST /exports/{job}/stop|retry|remove|reveal` |
| presets | `GET /presets` (builtin + custom, `last_used`, `default`), `POST /presets`, `POST /presets/last` |
| settings | `GET|POST /settings` with the contract's keys only: `export_dir, default_preset, lut_library_dir, default_lut, zebra{hi_pct,lo_pct}, false_color{scale,clip_pct}, overlays, sibling_sound, power_saver{on,auto,floor_pct}, theme`; Finder default `GET|POST /finder-open {enabled}` |
| decoders | `GET /decoders` (gates) and the item's / play document's `needs`; Install = `POST /api/setup/deps/{dep}/install` |

`solo-shim.js api()` maps the calls the shared modules make for the main app onto these routes: `/luts` -> `/standalone/{cur}/luts`, `/proxy-presets` -> `/standalone/presets`, `GET /queue` -> `/standalone/exports` (as queue jobs), `/queue/{id}/stop|pause|resume|retry|cancel` -> `/standalone/exports/{id}/stop|stop|retry|retry|remove`, `/power` -> `/standalone/settings` `power_saver`.

## The shell (Go) side the page expects
`window.go.main.Shell`: `PickFolder(defaultDir)`, `PickFiles()`, `PickSounds()`, `PickLutFolder()`, `Reveal(path)`. Without it (a plain browser) the page falls back to a small in-page folder list (`GET /standalone/folders?path=`, **not in the backend contract**: only for browser testing) and decodes a dropped WAV itself. With the shell, drops are the shell's: it opens or attaches the paths and emits `standalone:playlist` / `standalone:sound`.

## What cannot work without a project (hidden)
Flag / rating / Circle take / scene / shot / take / episode fields, Match pairing, "Add to a project". The recorder sound is the service's finding (sibling WAV, timecode candidates, a file from the dialog or a drop).

## Keys
All of the in-app player (Space, J, K, Shift+L, arrows, Shift+arrows, I / [ , O cycles overlays, ] or Shift+O, R, X, A, L, F, Z, P) plus Cmd+E export, Cmd+P playlist, Cmd+, settings, Cmd+Up / Cmd+Down (or Cmd+[ / Cmd+]) previous / next clip. In the playlist: Up / Down, Enter, Space (select), Delete, Alt+Up / Down (reorder), Cmd+A.

Tests: `tests/ui_solo.py` (84 checks, the contract's routes mocked); a smoke test against the real backend lives in the sandbox (`00-SANDBOX/dit-server/finder-open-ui/tools/ui_solo_real.py`, needs the merged tree).
