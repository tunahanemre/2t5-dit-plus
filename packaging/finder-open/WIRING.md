# Wiring needed for feature/finder-open (installer, first-run)

New files only, plus three small marked edits (server.py: import + token start + a route pair; dit/dailies.py: `facts["range"]` and `facts["sound"]`, marked `finder-open`). Nothing here changes a default file handler.

1. **scripts/build-bundle.sh (feature/installer)**: after the main `.app` is assembled, run `scripts/build-player.sh` (same repo) and copy `app/build/bin/2T5 DIT+ Player.app` to `$APP/Contents/Resources/2T5 DIT+ Player.app`. Sign it with the same identity as the main app (inside-out: Player first).
2. **dit/installer.py `install()`**: copy the Player to `~/Applications/2T5 DIT+ Player.app` (or `/Applications` when writable), then `lsregister -f` it so Finder lists it under Open With. This registers the file types; it does NOT make the Player the default (the user's switch does, Settings > "Open RAW files with 2T5 DIT+ Player by default", `POST /api/standalone/finder-open`). `uninstall` removes the copy and `lsregister -u`.
3. **dit/filetypes.py `player_app()`** already looks in `/Applications`, `~/Applications` and inside the main app's Resources.
4. **dit/firstrun.py (feature/first-run-api)**: `dit/standalone.py needs_for()` calls `firstrun.gate("r3d" | "arri" | "braw")` when it exists and falls back to a minimal gate otherwise. Dependency ids used by the page: `redline`, `art_cmd`, `braw`.
5. **app/main.go + app/app.go**: untouched (the Player is a separate package, `app/player/`). The main app's Info.plist gets NO document types: only the Player handles files. `app/go.mod` is unchanged.
6. **launchd plist** `com.2t5.dit-server` keeps the same label (the Player kickstarts exactly that name, never `-k`).
7. **Player icon**: `build-player.sh` uses the launcher's AppIcon.icns; feature/branding's icon replaces it through `DIT_PLAYER_ICON`.
8. **docs**: docs/standalone-player.md is the page contract for the frontend (`ui/standalone.html`, written by the frontend-developer; the Player maps `/` to it).
9. **Quick Look**: out of the release (packaging/finder-open/quicklook/README.md).
