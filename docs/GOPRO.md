# GoPro naming, grouping and identity (dit/gopro.py)

ONE module for everything that knows a GoPro card. Called by `takes.group` (takes), `ident` (`detect`, `decide`, `read_evidence`), the reports and the sound-sync work.

## Naming (verified against GoPro's "GoPro Camera File Naming Convention" article and a real HERO8 Black card, 2026-11-11)
| Name | Meaning |
|---|---|
| `GH` / `GX` + chapter(2) + number(4) `.MP4` | H = AVC, X = HEVC. `GH011234` first video, `GH021234` its 2nd chapter: the number is the take |
| `GL` + chapter + number `.LRV` | low-resolution proxy of that chapter (sample card) |
| `GH...` `.THM` | thumbnail of that chapter (sample card); not used on its own (GoPro: "What are .thm and .lrv files") |
| `GH...` `.WAV` | RAW audio of that chapter: the CAMERA's own sound, never a sound-recorder file |
| `GOPR`+number `.MP4/.JPG`, `GP`+chapter+number `.MP4` | older HD HERO2 to HERO (2018): GOPR is the first chapter, GP01.. the following ones |
| `G`+group(3)+number(4) `.JPG` | burst / time-lapse photo series (`G0231111`..`G0231120` = one 10-photo burst) |
| `GPAA####.JPG`, `GS_####`, `GP_####`, `GPFR/GPBK####`, `GS######.360` | HERO time-lapse photo, MAX / Fusion photos, MAX video |
| `.GPR` | RAW photo; the stem rule is not documented where fetched, so it only follows the photo stem |
| `MISC/version.txt` | `"camera type":"HERO8 Black"` |

## API
`parse(name)`, `group(files)`, `label(take, seconds)` ("GoPro 8953 · 3 chapters · 10:58"), `is_camera_audio(name)`, `identity(items)`, `full_name(model)`.

## Display
A take is ONE clip: "GoPro 8953 · 3 chapters", then a muted line "GH018953–GH038953 · RAW audio (WAV) · with low-res proxies and thumbnails". The proxy and thumbnail FILE NAMES appear only in the verification file list (report appendix). They stay in the copy, the checksums and the MHL.

## Identity
Weight order: the camera type in `MISC/version.txt`, the encoder name in the clip metadata ("GoPro AVC encoder"), then the GoPro names / `100GOPRO`. A generic folder or naming guess for another maker (Canon EOS R5, a sound recorder) never outweighs them (`read_evidence` no longer adds them for a GoPro card; old jobs show them as "overruled" in the report appendix). `ident.decide` then says "GoPro HERO8 Black was detected from the card's own files, but this project has no camera for it yet", and the card tile offers ONE step: "Add GoPro HERO8 Black as Cam A and file this card under it" (`POST /api/job/<id>/resolve-detected`).
