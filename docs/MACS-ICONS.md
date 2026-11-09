# Mac icons, the Mac popup and the shared popup size (fix/rel-icons)

## Header icons
- ui/macs.js draws ONE computer icon per Mac from a LIST (`macs` of `GET /api/node/macs`), this Mac first. A third Mac is one more entry. No fixed slots.
- State is colour and shape: this Mac neutral with a filled screen and a bar under it; connected green with a check mark ("Catching up" stays green, with a note); away or paused red with a cross.
- Hover or keyboard focus opens the app's own tooltip `#mac-tip` (role=tooltip, stays open while the pointer is on it, Esc or opening the popup closes it). Each icon is a `<button>` whose aria-label is
  "name. state. last seen". Peer names reach the page only through textContent / setAttribute.
- The block has a fixed width (room for three Macs), icons left aligned in it, so a colour change or a new icon never moves the header.
- The "Other Mac away" alert stays in Alerts. It is raised only after the Mac has been gone for 60 s (`away_s` from the server), so a one-poll blip is no alert (ui/repl.js `AWAY_AFTER_S`).

## State code (server, never parsed from text)
`dual.NodeSync` sets a code per look at a peer: `ok | catching_up | away | paused_version | clock | held | paused`. `dual.mac_entry` turns it into
`state` (connected / paused / away), `cause` ("Not reachable from this Mac", "Different version, sync paused", "Clocks differ", "Some changes held"), `note` ("Catching up"), `away_s`.
Per-peer facts live in `NodeSync.pinfo` (one entry per address, persisted to `node_meta peer_seen:<addr>` at most once a minute): works for a bearer pair (no grp_member rows) and for a group.

## Routes (all loopback only; the tailnet listener answers 403)
- `GET /api/node/macs` -> `{macs:[...]}`. `/api/node/link` keeps exactly its old fields.
- `GET /api/node/mac?id=<id|self>` -> status, sync, the Tailscale device (allow-list: host, dns, ipv4, ipv6, online, last_seen, os, direct, relay, latency_ms), port, version, sync version.
  The device is matched on the address the pairing recorded, never on a name the peer sent.
- `POST /api/node/name {name}` -> renames THIS Mac in the app (trimmed, 32 characters, empty = macOS Computer Name, best-effort duplicate check). The Computer Name is never written.
  The other Macs read the name from this Mac's hello (`display_name`, `computer_name`, `name_at`, additive). "Not synced to X yet" lasts until X has read it.

## Tailscale (dit/tsinfo.py)
Read only. The only command is `<fixed absolute path> status --json` (Tailscale.app, Homebrew), list form, no shell, no PATH lookup, cached 5 s. tests/test_macs.py fails if any other argv is built.
Missing / signed out / off are said plainly. Latency is not in `status --json`, so it says "Not reported by Tailscale" (a ping would be a probe).

## One popup size
`:root{--dlg-w:min(640px,100% - 32px);--dlg-h:min(560px,100dvh - 32px)}` in ui/app.css. `.dlg`, `.dlg.wide`, `.dlg.nd` (nudge), `.dlg.px-solo` (Player settings) and `.dv` (drive prompt) all use them; the header is fixed, `.dlg-body` scrolls,
the phone gutter is 16 px. Not popups, left alone: the docked panels `.dw-panel`, `.fm-panel`, `.drw-panel` and the anchored popovers (`.dx-pop`, the alerts panel, the theme menu, the More sheet, `KIT.pop`).
tests/ui_popups.py opens every popup at 390, 768 and 1440 and fails on any difference of even a pixel.
