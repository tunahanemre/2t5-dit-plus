# Security

## Reporting a problem

Please do not open a public issue for a security problem. Use GitHub's private vulnerability reporting: the **Security** tab of this repository, then **Report a vulnerability**. Include the app version, your macOS version and the steps to reproduce.

You can expect a first answer within a week. This is a free app maintained by a small studio, so there is no bug bounty.

## What the app does and does not do

- It listens on `127.0.0.1`. Two phone listeners exist and accept no write until a phone is paired with a one-time code: **Phone on this network** (off until you switch it on in Setup, Phone; a private Wi-Fi or hotspot address of this Mac, never the internet) and a tailnet address, which is used only while Tailscale is running on this Mac. Every paired phone can be forgotten there at once. The phone can never format, erase or sign off a card.
- Reading is a different matter from acting. On the tailnet address, any device on your tailnet can read project and client names, the drive and report lists and the audit tail without pairing; footage and thumbnails stay behind the `tailnet_media` setting, and pairing is needed to act. An unpaired phone on the local network gets only a minimal status (version, role, alerts). The local-network listener is plain http: the pairing code and the phone's token cross that Wi-Fi in cleartext, so pair on a network you trust, or over the tailnet.
- It never deletes or changes your media, and reads cards read-only. The only thing that erases anything is Prepare drive: it formats one drive you pick, after you type its name and a countdown; never a camera card unless you switch that on, never for an agent, never over the network. Reports and projects you delete in the app are hidden and kept in a `_deleted` folder.
- It writes only to drives you prepared yourself.
- Writes through the local agent door need a token you issue yourself; tokens are stored as hashes.
- Apart from one daily update check (below), it sends nothing anywhere by default. The optional Telegram messages and the slate reading AI are off until you set them up. (The built-in slate reader runs on this Mac only.) Once a day it asks GitHub's public releases list for a newer version (fixed generic name, nothing about you or your Mac; switch it off with the setting `update_check`). It installs an update only when you click Install. What it verifies: the download against the checksum published with the release, and that the app bundle is intact. It does not prove who published it, so update only from this project's own releases and compare the SHA-256 on the release page.
- It is signed ad hoc and is not notarized by Apple. Check the SHA-256 on the release page before you open a download.

## Supported versions

The latest release only.
