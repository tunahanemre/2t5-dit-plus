# 2T5 DIT+

A free, open-source Mac app that offloads camera cards safely: two verified copies, ASC MHL files, checked by reading every file back, with reports, dailies and a player.

> **Apple Silicon Macs (M1 or later) only.** There is no Intel build.

Made by 2T5 Film for working DoPs and DITs. MIT licence. English only.

## What it does

- Copies a camera card to two drives at once and verifies every file by reading it back (xxHash), then writes ASC MHL.
- Never deletes anything, and reads the card read-only.
- Writes only to drives you have prepared yourself with one click.
- Makes offload reports (PDF, CSV, ALE), dailies and proxies with ffmpeg, and plays clips in the app.
- Reads clapperboards (slates) and matches sound files to clips.
- Optional: RED, ARRIRAW and Blackmagic RAW support, a second Mac, a read-only page for your phone, messages to Telegram.

## Requirements

| What | Needed |
|---|---|
| Mac | Apple silicon (M1 or later). Intel Macs are not supported |
| macOS | 12 (Monterey) or later |
| Disk space | about 300 MB for the app, plus room for your footage |
| Python, ffmpeg, the program parts | included in the app. Nothing to install |
| RED R3D (optional) | Rosetta, and the RED decoder, which the app downloads for you on request (about 216 MB) |
| ARRIRAW (optional) | the ARRI decoder, which the app downloads on request (about 76 MB) |
| Blackmagic RAW (optional) | Blackmagic's free Blackmagic RAW Player and SDK from their website |
| Apple Command Line Tools (optional) | only for Blackmagic RAW until a prebuilt helper ships: `xcode-select --install` |

## Install

1. Download `2T5-DIT-plus-<version>-macos-arm64.dmg` from the [latest release](../../releases/latest). Check it if you like: `shasum -a 256 <file>` must match `SHA256SUMS.txt` on the same page.
2. Open the disk image and drag **2T5 DIT+** into your **Applications** folder. Do not run it from Downloads.
3. Open it. macOS says it cannot verify the app. This app is free and is not notarized by Apple (that needs a paid developer account), so macOS stops it once:
   1. macOS says "2T5 DIT+" Not Opened, with the buttons **Done** and **Move to Bin**. Click **Done**.
   2. Open **System Settings**, then **Privacy & Security**. Scroll down to the message about "2T5 DIT+" being blocked and click **Open Anyway**.
   3. Confirm with your password or Touch ID, then open the app again and click **Open**.
4. You only do this once. After that the app opens normally.

On macOS 14 and earlier you can instead Control-click the app, choose Open, then Open again. On macOS 15 and later that shortcut does not work.
Prefer Terminal? `xattr -dr com.apple.quarantine "/Applications/2T5 DIT+.app"` and then open the app.

The wording of the macOS buttons can differ a little between versions.

## First run

The app asks before it installs its background service (the part that watches for cards). macOS then says "2T5 DIT+ added items that can run in the background": leave it allowed (System Settings, General, Login Items & Extensions). Nothing is unmounted, remounted or copied until you confirm a drive.

Everything the app stores (database, reports, thumbnails, logs) lives in `~/Library/Application Support/2T5 DIT+`. Uninstalling the service from the app's menu leaves that folder alone.

## Safety in five lines

1. Nothing is ever deleted by the app.
2. The card is read, never written.
3. Every file is verified by reading it back.
4. Copies are written only to drives you prepared.
5. No network service is on by default. The app listens on this Mac only.

## For AI agents

See [AGENTS.md](AGENTS.md).

## Build from source

You need Apple silicon, Go, Xcode Command Line Tools and a python-build-standalone 3.12 (`uv python install 3.12`).

```
scripts/build-bundle.sh
```

builds `2T5 DIT+.app` and the `.dmg` in `app/build/bundle`.

## Updates

The app asks GitHub once a day whether a newer version exists. Nothing about you or your Mac is sent. Switch it off in Setup. It never downloads or installs anything by itself.

## Support

- Problems and ideas: [Issues](../../issues)
- Security: [SECURITY.md](SECURITY.md)
- Like it? [Sponsor on GitHub](https://github.com/sponsors/tunahanemre) or follow [instagram.com/tunahanemre](https://instagram.com/tunahanemre)

MIT licence, Copyright (c) 2026 2T5 Film. The app includes ffmpeg (GPL v3), which it runs as a separate program.
