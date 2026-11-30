# 2T5 DIT+

A free, open-source Mac app that offloads camera cards safely: two verified copies, ASC MHL files, checked by reading every file back, with reports, dailies and a player.

> **Apple Silicon Macs (M1 or later) only.** There is no Intel build, and no install from a git clone: install the app from the disk image on the Releases page.

For working DoPs and DITs. MIT licence. English only.

## What it does

- Copies a camera card to two drives at once and verifies every file by reading it back (xxHash), then writes ASC MHL.
- Never deletes or changes your media, and reads the card read-only. The only thing that erases anything is **Prepare drive**: it formats a drive you pick, after you type its name and wait out a countdown. It never touches a camera card unless you switch that on, never runs for an agent and never over the network. A report or project you delete in the app is only hidden: its files are kept in a `_deleted` folder, with an Undo.
- Writes copies only to drives you have prepared yourself (Prepare drive, with the confirmations above).
- Makes offload reports (PDF, CSV, ALE), dailies and proxies with ffmpeg, and plays clips in the app.
- Reads clapperboards (slates) and matches sound files to clips.
- Four looks to choose from: Dark (the default), Light, Blue, or System (follows your Mac). The player, SYNC+ and the reports use the same look.
- Optional: RED and ARRIRAW support, and Blackmagic RAW (.braw) files, a second Mac, your iPhone as a second screen: watch the offload and, after a one-time pairing, control it (see [docs/PHONE.md](docs/PHONE.md); the same-Wi-Fi access is off until you switch it on in Setup, Phone, and Tailscale access works while Tailscale runs), messages to Telegram.

## Also in this release: Player+ and Sync+

Two small apps made from the same code, each its own download and its own app (you do not need DIT+ to use them):

- **2T5 Player+** plays camera files straight from a folder or the Finder: ProRes, H.264, HEVC, Blackmagic RAW and, with the maker's decoder, RED and ARRIRAW. Frames, sound, and exports. It only reads your files and has no offload, no card formatting and no network service.
- **2T5 Sync+** matches separate sound recordings to clips (timecode, clapper and waveform) and shows the result on lanes, with undo. It can also line up the clips of different cameras with each other by their sound alone, with no recorder; a clip it cannot place says why, and sound that repeats exactly is marked ambiguous and never guessed. It works on your files in place and writes nothing next to them.

Install them the same way as DIT+: open the disk image, drag the app to Applications, and confirm the first start (see Install above).

## Requirements

| What | Needed |
|---|---|
| Mac | Apple silicon (M1 or later). Intel Macs are not supported |
| macOS | 14 (Sonoma) or later, for DIT+, Player+ and Sync+ alike |
| Disk space | about 300 MB for the app, plus room for your footage |
| Python, ffmpeg, the program parts | included in the app. Nothing to install |
| RED R3D (optional) | Rosetta, and the RED decoder, which the app downloads for you on request (about 216 MB) |
| ARRIRAW (optional) | the ARRI decoder, which the app downloads on request (about 76 MB) |
| Blackmagic RAW (.braw) | included in the app (Blackmagic's own runtime). Nothing to install |

## Install

1. Download `2T5-DIT-plus-<version>-macos-arm64.dmg` from the [Releases page](../../releases) (every 0.x release is marked pre-release). Check it before you open it: `shasum -a 256 <file>` must match `SHA256SUMS.txt` on the same page, and the SHA-256 listed on the product page. Nothing in the app proves who published a download, so take it only from this project's own Releases page.
2. Open the disk image and drag **2T5 DIT+** into your **Applications** folder. Do not run it from Downloads.
3. Open it. macOS says it cannot verify the app. This app is free and is not notarized by Apple (that needs a paid developer account), so macOS stops it once:
   - **macOS 14:** Control-click the app, choose **Open**, then click **Open** again.
   - **macOS 15 and later** (Control-click no longer works there): open the app once. macOS says "2T5 DIT+" Not Opened, with the buttons **Done** and **Move to Bin**. Click **Done**. Then open **System Settings**, then **Privacy & Security**, scroll down to the message about "2T5 DIT+" being blocked and click **Open Anyway**. Confirm with your password or Touch ID, then open the app again and click **Open**.
4. You only do this once. After that the app opens normally.

The same applies to **Player+** and **Sync+**, which come as their own disk images on the same Releases page. DIT+ is signed ad hoc; Player+ and Sync+ carry the studio's own signing identity. None of the three is notarized by Apple, so each needs the first-open step above.
Prefer Terminal? `xattr -dr com.apple.quarantine "/Applications/2T5 DIT+.app"` and then open the app.

The wording of the macOS buttons can differ a little between versions.

## First run

The app asks before it installs its background service (the part that watches for cards). macOS then says "2T5 DIT+ added items that can run in the background": leave it allowed (System Settings, General, Login Items & Extensions). Nothing is unmounted, remounted or copied until you confirm a drive.

Everything the app stores (database, reports, thumbnails, logs) lives in `~/Library/Application Support/2T5 DIT+`. To remove 2T5 DIT+, use **Uninstall** in the app. It stops the background service and moves its launch file aside (nothing is deleted). Your data folder stays where it is, so a new install from the disk image finds it again. A second choice, "Also move my data to the Bin", moves that folder to the Bin as well, reports and history with it. Then drag the app to the Bin. Your footage, drives and other apps are never touched.

## Safety in five lines

1. Your media is never deleted or changed by the app. Reports and projects you delete are hidden and kept in a `_deleted` folder.
2. The card is read, never written.
3. Every file is verified by reading it back.
4. Copies are written only to drives you prepared. Prepare drive is the one function that erases a drive, and only one you choose, behind confirmations.
5. The app listens on this Mac only, apart from the optional phone access: the same Wi-Fi when you switch it on, and Tailscale when it is running. A phone controls nothing until you pair it with a code.

## For AI agents

See [AGENTS.md](AGENTS.md).

## Build from source

For contributors only (users install the disk image from Releases). You need Apple silicon, Go, Xcode Command Line Tools and a python-build-standalone 3.12 (`uv python install 3.12`).

```
scripts/build-bundle.sh
```

builds `2T5 DIT+.app` and the `.dmg` in `app/build/bundle`. That build is signed ad hoc, so it needs no signing identity.

The **Player+** and **Sync+** builds (`scripts/build-standalone.sh`) are signed by the maintainer's signing helper: they need `DIT_SIGN_SCRIPT` (a script that signs every Mach-O file and the app) and, when the app carries Blackmagic's runtime, `DIT_SIGN_IDENTITY`. That script has no unsigned or ad hoc mode; to build them yourself, point `DIT_SIGN_SCRIPT` at a script of your own that signs ad hoc (`codesign --force -s -`).

## Updates

Once a day the app asks GitHub's public releases list whether a newer version exists. That one request carries a fixed generic name and nothing about you or your Mac (GitHub sees your IP address, as with any web request). Switch it off with the setting `update_check`. It only tells you; it never installs by itself. When you click **Install the update**, the app downloads that release's disk image and its checksum list from this repository, checks the download against the checksum published with that release and that the app bundle is intact (this does not prove who published it: update only from this project's own releases), moves the old app aside (not deleted), starts the new one and checks it is healthy, and puts the old one back if it is not. It never does this while an offload is running. Your data folder is kept. You can always do it by hand from the [Releases](../../releases) page.

## Which cameras have been tested

Card rules (folder layout, file names, sidecar files, serial numbers) are written from each maker's published documentation. They have **not** yet been checked against real cards from every camera, and the app marks each rule "unverified" in Setup until that is done. The RAW decoders were tried on one RED KOMODO clip and one ARRI ALEXA 35 clip. Split files from Sony and Canon cards, and long takes from GoPro and Insta360, are joined by the same documented rules and are also unverified. Your first offload copies and verifies every file byte for byte whatever the camera, but if the app groups or names a card wrongly, please [open an issue](../../issues) with the folder layout.

## Support

- Problems and ideas: [Issues](../../issues)
- Security: [SECURITY.md](SECURITY.md)
- Like it? Follow [instagram.com/tunahanemre](https://instagram.com/tunahanemre). A Donate link will appear here and in the app when GitHub Sponsors is open.

## Honest limits

- Apple silicon and macOS 14 or later only. No Intel build, no Windows, no Linux.
- Not notarized: macOS asks you to confirm the first start.
- RED and ARRIRAW support needs each maker's own decoder, which the app fetches from the maker on your request. It is not part of this repository.
- Compatible with Blackmagic RAW: .braw files are read with Blackmagic's runtime version 6.0 that comes inside the app. If Blackmagic RAW Player carries a newer 6.x runtime, you can choose it in Setup, Blackmagic RAW.
- English only.
- Camera rules are unverified against real cards for most cameras (see above).

## Licence

MIT licence, Copyright (c) 2026 2T5 Film. The app includes ffmpeg (GPL v3), which it runs as a separate program. Every bundled component and its licence is listed in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md). Changes are listed in [CHANGELOG.md](CHANGELOG.md).
