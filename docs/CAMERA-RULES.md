# How a card is matched to a camera (rule table)

Evidence comes from the CARD (folder structure, file naming, reel or clip prefix, volume UUID / serial / ID file) and from the FILES
(sidecar records on the card, clip metadata through ffprobe / exiftool). `dit/ident.py::FORMAT_RULES` is the table; the page shows it
under System, and the project report prints it.

Decision rule (`ident.decide`):
* card known and files agree (or name no camera) -> start;
* card unknown but the files clearly name ONE project camera (body serial match, or a model only one camera has) -> start, note it;
* card and files disagree, or nothing matches -> **still copied and verified**, into `<project>/_UNRESOLVED/<date-time>-<card id>/` on
  both drives, alert on Telegram showing what disagreed; one choice on the action card files it (a rename on the same drive, checksums kept).

| format | looks for | verified? |
|---|---|---|
| Sony XAVC / XDCAM | `PRIVATE/M4ROOT`, `MEDIAPRO.XML`, `<clip>M01.XML` with `<Device modelName serialNo>` and `LensUnitMetaData` | **synthetic only**: parser follows Sony's published NonRealTimeMeta structure; tested on a hand-made sample, never on a real Sony card |
| ARRI | clip name `A001C002_...`, exiftool headers | **no** (no real file seen) |
| RED | `.RDM/.RDC/.R3D/.RMD`, name letter+reel, exiftool | **no** |
| Blackmagic | `.braw` name `A001_date_C001`, header via SDK/exiftool | **no** |
| Canon | `CONTENTS/CLIPS001`, `<clip>.XML` | **no** |
| DJI | `DJI_xxxx.MP4` + `.SRT` | **no** |
| GoPro | `MISC/version.txt`, GPMF | **no** |
| iPhone / Android | QuickTime/EXIF tags | **no** |

"No" rows are written from documentation knowledge; no sample file was available and the vendor pages were not fetched in this run. They only
ever add evidence: a rule that finds nothing makes the chain ask (via `_UNRESOLVED`), never guess. **Each one needs a real card from that
camera before it is trusted.** exiftool is not installed on the MacBook (ffprobe/ffmpeg are), so RED/ARRI/Canon serial reads need `brew install exiftool`.
