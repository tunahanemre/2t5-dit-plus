# Third-party notices

2T5 DIT+ itself is MIT licensed (see [LICENSE](LICENSE)). It uses the programs and libraries below. Each keeps its own licence. This file says what is **inside the app download**, what the app **fetches on your request**, and what it **never ships**.

## Inside the app download

| Component | Version | Licence | Notes |
|---|---|---|---|
| ffmpeg and ffprobe (static arm64 macOS build from ffmpeg.martin-riedl.de) | 9.0.2 | **GPL v3** (built with `--enable-gpl --enable-version3`: libx264, libx265) | The app starts it as a separate program and never links it. The exact files are pinned by SHA-256 in `vendor/ffmpeg/MANIFEST.json`. The full GPL v3 text is in the app (`Contents/Resources/COPYING.GPLv3`) and in `vendor/ffmpeg/COPYING.GPLv3`. **Source offer:** the corresponding source of ffmpeg 9.0.2 is at https://ffmpeg.org/releases/ffmpeg-9.0.2.tar.xz; x264 is at https://code.videolan.org/videolan/x264 and x265 at https://bitbucket.org/multicoreware/x265_git; the build recipe and the exact build (id `1789931890_9.0.2`) are published by its maker at https://ffmpeg.martin-riedl.de. If you cannot get the source there, open an issue on this repository and we will point you to it. You may replace the two files inside the app with a build of your own. |
| Montserrat font and the shared 2T5 UI kit tokens (vocabulary adapted from meta/astryx, MIT, Copyright (c) 2026 Meta Platforms, Inc.) | see the font notice in `dit/docassets/NOTICE.txt` | SIL Open Font License 1.1 (font), MIT (token vocabulary) | Embedded in the reports and the app pages. |
| python-build-standalone (Python 3.12 runtime) | 3.12.x | Python Software Foundation License, plus the licences of the libraries it carries (OpenSSL, SQLite, zlib, libffi and others, Apache-2.0 / public domain / zlib / MIT style) | Used unmodified. |
| xxhash (Python binding) | 4.0.2 | BSD 2-Clause | |
| reportlab | 5.1.0 | BSD 3-Clause style (ReportLab Open Source licence) | PDF reports. |
| ascmhl | 1.2 | MIT | ASC Media Hash List reference library. |
| numpy | 2.2.6 | BSD 3-Clause | |
| pyaaf2 | 1.7.1 | MIT | AAF export. |
| Blackmagic RAW runtime (BlackmagicRawAPI.framework, unmodified and signed by Blackmagic, in Contents/Frameworks) | 4.3 | Blackmagic Design's Developer License Agreement for the Blackmagic RAW SDK (the redistributable API library, royalty-free); its licence texts are in `Contents/Resources/Notices/` | Reads .braw files. The app is compatible with Blackmagic RAW; it is not made or endorsed by Blackmagic Design. Our two small helpers are built against Blackmagic's public SDK interface; none of the SDK's headers, samples or documents are in this repository or in the app. |
| Wails (Go) | 2.12.0 | MIT | The native window. Its Go dependencies (go-ansi-parser, slicer, u, pkg/browser, pkg/errors, uniseg, samber/lo, go-reflector, mimetype, golang.org/x/net, golang.org/x/text) are MIT, BSD or similar permissive licences; `app/go.sum` pins each one. |

Version numbers follow `requirements.lock`, `app/go.mod` and `vendor/ffmpeg/MANIFEST.json` at the time of each release.

## Fetched on your request (not in the download, not redistributed by us)

| Component | From | Terms |
|---|---|---|
| RED R3D decoder (REDline, part of REDCINE-X PRO) | RED's own download page, when you switch on RED support | RED's licence applies. We do not host or redistribute it. The app downloads it to your Mac, checks its SHA-256 and adjusts its library paths locally so it can run from the app's folder. |
| ARRIRAW decoder (art-cmd, ARRI Reference Tool) | ARRI's own download page, when you switch on ARRIRAW support | ARRI's licence applies. Not hosted or redistributed by us. |
| LocateAnything model (optional "find objects" feature) | Its public page, when you press Set it up | Research, non-commercial licence. You accept it yourself when you set it up. Not in the download. |

## Not shipped

- The ARRI Formats and Data Rate Calculator data file that earlier development builds kept as a pinned copy: ARRI publishes it on its own site and gives no redistribution licence, so it is **not** in this repository. The ARRI rows of the codec data library are figures, with their sources noted per row.
- Camera makers' names (ARRI, RED, Blackmagic, Sony, Canon and others) are used only to say which cameras the app reads. They are trademarks of their owners; 2T5 DIT+ is not affiliated with or endorsed by them.

## Reporting a problem

If you believe something here is wrong or missing, open an issue on the repository.
