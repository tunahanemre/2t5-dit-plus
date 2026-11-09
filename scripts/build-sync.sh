#!/usr/bin/env bash
# Build "2T5 SYNC+.app": the separate app that syncs sound to picture from files where they are (spec 2026-11-09-dit-sync-plus-standalone-spec.md, section 3).
# BUILD ONLY: it never installs, never registers file types, never launches the app and never changes a default handler.
#   scripts/build-sync.sh        -> app/build/bin/2T5 SYNC+.app
# Env: DIT_APP_SIGN="<identity>" (default ad-hoc "-"), DIT_APP_STAMP=<text>, DIT_SYNC_ICON=<path to .icns> (default the 2T5 launcher icon).
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$REPO/app/build/bin"
APP="$OUT/2T5 SYNC+.app"
SIGN="${DIT_APP_SIGN:--}"
VERSION="${DIT_APP_VERSION:-$(sed -n 's/^VERSION *= *["'"'"']\([^"'"'"']*\)["'"'"'].*/\1/p' "$REPO/dit/__init__.py" | head -1)}"      # dit.VERSION unless build-bundle.sh passes it
BUILD_ID="${DIT_APP_STAMP:-dev}"
ICON="${DIT_SYNC_ICON:-$REPO/launcher/2T5 DIT.app/Contents/Resources/AppIcon.icns}"
mkdir -p "$OUT"
echo "==> go test"
( cd "$REPO/app" && DIT_NO_GUI_OPEN=1 DIT_NO_MACOS_NOTIFY=1 CGO_LDFLAGS="-framework UniformTypeIdentifiers" GOFLAGS=-mod=mod GOPROXY=off go test ./sync )
echo "==> go build"
( cd "$REPO/app" && CGO_LDFLAGS="-framework UniformTypeIdentifiers -mmacosx-version-min=11.0" GOFLAGS=-mod=mod GOPROXY=off go build -tags production -trimpath -ldflags "-X main.buildStamp=${BUILD_ID}" -o "$OUT/2T5SyncPlus" ./sync )
echo "==> bundle"
if [ -e "$APP.tmp" ]; then mv "$APP.tmp" "$APP.tmp.stale-$(date +%Y%m%d-%H%M%S)"; fi   # never deletes: a leftover is renamed
mkdir -p "$APP.tmp/Contents/MacOS" "$APP.tmp/Contents/Resources"
cp "$OUT/2T5SyncPlus" "$APP.tmp/Contents/MacOS/2T5SyncPlus"
cp "$ICON" "$APP.tmp/Contents/Resources/AppIcon.icns"
sed -e "s/__VERSION__/$VERSION/" -e "s/__BUILD__/$BUILD_ID/" "$REPO/packaging/sync-plus/Info.plist.template" > "$APP.tmp/Contents/Info.plist"
printf 'APPL????' > "$APP.tmp/Contents/PkgInfo"
plutil -lint "$APP.tmp/Contents/Info.plist"
if [ -d "$APP" ]; then mv "$APP" "$APP.old-$(date +%Y%m%d-%H%M%S)"; fi   # never deletes: the previous build is renamed
mv "$APP.tmp" "$APP"
echo "==> codesign ($SIGN)"
codesign --force -s "$SIGN" "$APP"
codesign --verify --deep --strict "$APP" && echo "signature ok"
echo "built: $APP"
