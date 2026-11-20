# Changelog

All notable changes to 2T5 DIT+. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow [Semantic Versioning](https://semver.org/). Pre-releases are marked `-pre.N`.

## [Unreleased]

## [0.1.0] - pre-release

### Added
- Two more downloads from the same source (all three need macOS 14 or later): **2T5 Player+** (a stand-alone clip player) and **2T5 Sync+** (sound and picture sync on lanes). Each has its own app, its own data folder and its own small private service; neither needs DIT+.
- First public source release (pre-release line `0.x`). The repository carries the complete history, cleaned of private data.
- Four looks: Dark (default), Light, Blue and System. The player, SYNC+ and the offload reports share them. New app icon.
- A phone page for your iPhone (`/m`): watch the live view and, once paired, control offloads. Off until you switch it on; follows the same look. See `docs/PHONE.md`.
- Blackmagic RAW (.braw) files are read out of the box: Blackmagic's own runtime (version 6.0, with support for the newest Blackmagic cameras) is inside the app. An optional "Use a newer Blackmagic RAW from..." choice in Setup uses the copy of Blackmagic RAW Player or DaVinci Resolve when it is a 6.x version.
- The Tailscale phone address works while Tailscale is running on the Mac (read-only until a phone is paired).
- Once-a-day update check (it only tells you; installing is your click) and **Uninstall** in the app (nothing is deleted; your data stays unless you choose the Bin).
- `THIRD-PARTY-NOTICES.md`: every bundled component with its licence, what is fetched on request, what is never shipped.

### Notes
- Apple silicon only. The app is signed ad hoc, not notarized: macOS asks you to confirm the first start (see the README).
- The app checks once a day whether a newer version exists and installs it only on your click (see the README).
