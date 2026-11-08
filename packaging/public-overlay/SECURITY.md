# Security

## Reporting a problem

Please do not open a public issue for a security problem. Use GitHub's private vulnerability reporting: the **Security** tab of this repository, then **Report a vulnerability**. Include the app version, your macOS version and the steps to reproduce.

You can expect a first answer within a week. This is a free app maintained by a small studio, so there is no bug bounty.

## What the app does and does not do

- It listens on `127.0.0.1` only unless you switch on a network option in Setup.
- It never deletes media and reads cards read-only.
- It writes only to drives you prepared yourself.
- Writes through the local agent door need a token you issue yourself; tokens are stored as hashes.
- It sends nothing anywhere by default. The optional update check asks GitHub once a day for the latest release and sends no personal data. The optional Telegram messages and slate reader are off until you set them up.
- It is signed ad hoc and is not notarized by Apple. Check the SHA-256 on the release page before you open a download.

## Supported versions

The latest release only.
