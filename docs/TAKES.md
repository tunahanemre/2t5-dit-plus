# Takes: split and chaptered files as one take (reports and library)

`dit/takes.py` groups the files of ONE card into takes. Nothing on any drive is renamed, merged or hidden: every file keeps its own row, hash and copy
status, listed under its take in the JSON and CSV report (`Files in this take`) and in the take's note in HTML/PDF.

| camera | what is one take | basis |
|---|---|---|
| GoPro | `GH010007.MP4` + `GH020007.MP4` ... (GX, GOPR/GP forms) + `GL010007.LRV` + `GH010007.THM`; a missing chapter is said | same file number |
| Insta360 | `VID_<date>_<time>_00_<n>.insv` + `_10_` lens file + `LRV_..._01_<n>.lrv` | same stamp and number (unverified for multi-file long takes) |
| Sony, Canon FAT32 splits | consecutive clip numbers where the previous file is at the 4 GB limit | next file's start timecode = previous file's end timecode (+/-1 frame) when readable; otherwise only a piece of 3.9 GB or more is joined and the report says "size and clip number only, check by eye" |
| Fujifilm X (X-T20 ...) 4 GB splits | `DSCF0622.MOV` + `DSCF0623.MOV`: consecutive numbers, same folder, the previous file at the 4 GB limit (3 GB or more) | no timecode in these files. Fujifilm stamps `creation_time` when a file CLOSES, so the next file's time minus the previous file's time equals the next file's own duration (+/-3 s); without readable times only a piece of 3.9 GB or more is joined and the report says "size and clip number only, check by eye" |

**Kept separate on purpose:** Canon *relay* recording (the continuation is on the other card, so a different job: never grouped across cards); the
*6-hour limit* (a file of 4 GiB or more cannot be a FAT32 piece, and a clip within 15 min of 6 h is a limit clip: the camera started a new clip).
**Dedupe is by card, not by name** (`takes.card_key` = volume UUID, else card label): a card offloaded twice is listed once in the library (latest job wins),
the same file name on two cards stays two clips, and the same name with different bytes on one card is kept as two. No format rule here has been
checked against a real card (no real card has been seen); it is built from the makers' documented naming.
