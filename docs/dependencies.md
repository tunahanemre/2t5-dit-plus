# What 2T5 DIT+ needs on a Mac

Generated from `dit/firstrun.py` (`python3 -m dit.firstrun docs`). Do not edit by hand: a test fails if this page and the code differ.
The first time the app opens on a Mac, and again whenever something goes missing, it shows this list and tells you how to get each item. Nothing needs the 2T5 studio, its drives or its tools.

| Name | Required? | Used for | How to get it |
|---|---|---|---|
| Python | Required | Everything: this is what runs 2T5 DIT+ | Paste in Terminal: `brew install python@3.12` |
| Program parts (checksums, reports, MHL) | Required | Copying cards and checking every file; Reports; ASC MHL files | Put in place by the 2T5 DIT+ installer. The app can repair them itself from the copies it keeps (button). |
| Video tools (ffmpeg) | Required | Previews and player; Proxies and dailies; Reading clip details | The app installs it itself (button). |
| Permission to read cards and drives | Required | Copying cards; Checking copies | System Settings: Open Privacy settings |
| Sound sync parts (numpy) | Optional | Matching sound files to clips; Sound checks | The app installs it itself from the copies it keeps (button). |
| AAF export part (pyaaf2) | Optional | AAF file for Avid | The app installs it itself from the copies it keeps (button). |
| Apple Command Line Tools | Optional | Reading clapperboards (slates); Blackmagic RAW; Making the RED decoder ready | Paste in Terminal: `xcode-select --install` |
| Apple text reading (Vision) | Optional | Reading clapperboards (slates) | System Settings: Open Software Update |
| Rosetta | Optional | RED R3D files | Paste in Terminal: `softwareupdate --install-rosetta --agree-to-license` |
| RED decoder (REDline) | Optional | RED R3D files: playing, thumbnails, proxies | The app downloads it, checks it and installs it for you only (button). No password. Needs the Command Line Tools and, on Apple Silicon, Rosetta. |
| ARRIRAW decoder (art-cmd) | Optional | ARRIRAW files: playing, thumbnails, proxies | The app installs it itself (button). |
| Blackmagic RAW SDK | Optional | Blackmagic RAW (.braw): playing, thumbnails, proxies, slates | Download page: https://www.blackmagicdesign.com/developer/products/braw/sdk-and-software |
| Slate reading AI | Optional | Reading clapperboards with an AI (scene, shot, take) | Use whichever you already have: the Claude, Gemini or ChatGPT (Codex) command line tool from its official page, a key saved in Setup: Slates, or a local model server. |
| Tailscale | Optional | Sharing with your other Mac or a group when you are not on the same Wi-Fi | Download page: https://tailscale.com/download/mac |
| Permission to find other Macs on your Wi-Fi | Optional | Sharing with your other Mac or a group on the same Wi-Fi | System Settings: Open Privacy settings |
| Full Disk Access | Optional | Only if macOS still blocks a card after you allowed removable drives | System Settings: Open Privacy settings |
| Notifications | Optional | A message when the app cannot start | System Settings: Open Notification settings |

Required means the app cannot copy cards or check files without it. Optional means only the named feature needs it; the rest keeps working and the app says "Needs X: Install" at the spot where you use it.
