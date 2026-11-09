# How a card is matched to a camera (rule table)

Evidence comes from the CARD (folder structure, file naming, reel or clip prefix, volume UUID / serial / ID file) and from the FILES
(sidecar records on the card, clip metadata through ffprobe / exiftool). `dit/ident.py::FORMAT_RULES` is the table; `dit/cameras.py::CATALOGUE`
lists every camera model (Setup > Cameras, and the model picker when adding a camera). The page shows both; the project report prints the rules.

Decision rule (`ident.decide`): card known and files agree -> start; card unknown but files clearly name ONE project camera -> start, note it;
disagree or nothing matches -> still copied and verified into `_UNRESOLVED/`, alert, one choice files it.

## Evidence words (every claim carries exactly one)
* **official doc** - the maker's manual / help guide / spec page was read for that claim;
* **sample file** - a real card or clip from that camera was opened (NONE yet, 2026-11-01);
* **unverified** - knowledge, third-party pages, or the hand-made synthetic Sony sample.
A rule with unverified claims is a hint only; a rule that finds nothing yields no evidence and the chain asks. Unverified never means "decide less often".

## Rule table (2026-11-01)
| rule | cameras | card + file system | evidence |
|---|---|---|---|
| sony | FX3, FX30, FX6, FX9 | CFexpress A + SD; exFAT (CFexpress A, SDXC), FAT32 (SDHC); both slots must match to record; SDHC XAVC S splits every 4 GB. **No HFS+** | official: cards, fs, split (FX3 help guide). unverified: M4ROOT tree, MEDIAPRO/M01 fields, serial, naming; FX6/FX9 whole row |
| bmd | Pocket 6K Pro | CFast 2.0 + SD UHS-II + USB-C SSD; camera formats **exFAT or HFS+** | official: cards, fs. unverified: naming, serial in BRAW, folder, split |
| canon | C70 (read), R5 C, C100/200/300/500 families | C70: 2 x SD, FAT / FAT32 / exFAT by size; C300 III, C500 II: CFexpress + SD exFAT; C300 II: CFast. **No HFS+** | official (C70 manual): fs, naming `A001C001_yymmddXX_CANON_01P`, 4 GB SDHC split, relay = separate clips. unverified: CONTENTS/CLIPS001 tree, XML serial, every other model's media |
| canon-eos | EOS R5 | CFexpress + SD; CFexpress/SDXC exFAT, SD/SDHC FAT32; >4 GB not recorded to SD. **No HFS+** | official: fs, split. unverified: folder, naming, serial |
| gopro | HERO6 Black to HERO13, MAX, MAX2, HERO, LIT HERO | microSD; exFAT / FAT32 (4 GB chapters) | unverified (third-party): everything but the current model list (gopro.com) |
| insta360 | X3-X6, Ace, GO | microSD | official: naming `VID_/LRV_<date>_<time>_<lens>_<n>`, X3 two files per take. unverified: rest |
| dji | Osmo Action / Pocket / 360, Ronin 4D | microSD exFAT | unverified |
| arri, red, phone | - | - | unverified |

## What the server does with each file system on the primary Mac (tested, `tests/test_cameras.py`)
* exFAT, FAT32, HFS+J cards all mount; macOS reads all three. **An HFS+ card remounts read-only** (`diskutil mount readOnly`): `WritableVolume` goes false,
  writes, `mkdir .Spotlight-V100` and `chmod` fail with "Read-only file system". The unclean-journal case (card pulled mid-write) is NOT tested.
* The **0444 lock applies only to our verified copies** on the backup drives, never to the card; on a read-only card chmod is refused by the OS anyway.
* Cameras that can use HFS+ cards: **only the Blackmagic Pocket (official, BMD tech specs)**. Sony, Canon: exFAT/FAT32 only (official). GoPro, Insta360, DJI: no HFS+ (unverified).

## Spanned / split clips (design)
A take can be several files: Sony XAVC S on FAT32 (4 GB), Canon SDHC (4 GB stream split, stream number in proxy names), GoPro chapters (GH01/GH02xxxx), Insta360 X3
(_00_/_10_) and every .insv with its LRV. Canon relay recording and a Canon 6 h limit create SEPARATE clips on purpose. The whole card tree is copied, so nothing is
split by the server; the report must GROUP files into takes (Sony: shared clip stem; Canon: name minus stream number; GoPro: same last 4 digits; Insta360: same date-time stamp).
Grouping is not built yet.

## Open: real clips needed (a few seconds per format)
See the session report. exiftool is not installed on the primary Mac (ffprobe/ffmpeg are): serial reads for Canon/RED/ARRI/Blackmagic need `brew install exiftool`.
