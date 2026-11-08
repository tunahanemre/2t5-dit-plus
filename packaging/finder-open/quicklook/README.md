# Quick Look extensions (EXPERIMENT, kept OUT of the release)

`Thumbnail.swift` (Finder icons show a real frame for .braw / .r3d / .ari / .arx) and `Preview.swift` (space bar shows a poster frame). Built with plain `swiftc` by `build-quicklook.sh`, sandboxed, ad-hoc signed. They ask the local service for a picture (`GET /api/standalone/peek`, loopback + token); they decode nothing themselves.

## What was proven (2026-11-08, this Mac, macOS 26.4, Apple silicon)
* Both extensions build, sign (ad hoc, sandbox + network client + a narrow read of the token / port files) and are accepted by `pluginkit` (`pluginkit -a`, `-e use` listed them as "elected"). The binary starts (`An XPC Service cannot be run directly` = it reached the extension entry point).
* The service side works: `peek` returned a real frame of the RED sample in 2.7 s, and the PNG of a real R3D frame was correct.
* NOT proven: that Finder / Quick Look launches an ad-hoc-signed extension. `qlmanage -t` on a .r3d, a .mxf and a dummy .ari waited more than 75 s and never started the extension (no process, no request at the service). The same call on a JPEG answers at once, but it ALSO hangs for Blender's own Developer-ID thumbnailer (`org.blenderfoundation.blender.thumbnailer`). So this session (no Finder GUI) cannot launch any third-party extension, and the test says nothing for or against ad-hoc signing.
* NOT tested: a second Mac, the "Open Anyway" first-launch step, System Settings > Login Items & Extensions > Quick Look.
* Not built: a PLAYING preview. A data-based preview is a picture; a play control needs a view-based extension that streams from the service.

## Decision
Out of the release. The Player app is the main path. Ship the extensions only after someone has seen them work in Finder (a GUI session on each Mac): build with `build-quicklook.sh <dir>`, then `DIT_PLAYER_EXT=<dir> scripts/build-player.sh`, open the Player once, enable them in System Settings, check Finder. If macOS refuses an ad-hoc extension there, they need a Developer ID signature (paid Apple Developer account) and notarization.

## Side effect to know
Registering an extension that declares the four imported types makes macOS stop calling `.braw .r3d .ari .arx` "dyn.*" and use `com.blackmagic-design.braw`, `com.red.r3d`, `com.arri.ari`, `com.arri.arx` for as long as the registration exists. Default handlers are not touched by that. Undo: `pluginkit -r <appex>`, then move the folder away and `lsregister -u` / `-gc`.
