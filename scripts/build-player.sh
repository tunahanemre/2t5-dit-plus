#!/usr/bin/env bash
# Build "2T5 DIT+ Player.app": the small separate app that opens video / RAW files from Finder in one window (feature/finder-open).
# BUILD ONLY: it never installs, never registers file types, never launches the app and never changes a default handler (that is the user's switch in the app).
#   scripts/build-player.sh        -> app/build/bin/2T5 DIT+ Player.app
# Env: DIT_APP_SIGN="<identity>" (default ad-hoc "-"), DIT_APP_STAMP=<text>, DIT_PLAYER_ICON=<path to .icns> (default the 2T5 launcher icon),
#      DIT_PLAYER_EXT=<folder with built Quick Look .appex bundles> (optional, see packaging/finder-open/quicklook/README.md).
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$REPO/app/build/bin"
APP="$OUT/2T5 DIT+ Player.app"
SIGN="${DIT_APP_SIGN:--}"
VERSION="${DIT_APP_VERSION:-$(sed -n 's/^VERSION *= *["'"'"']\([^"'"'"']*\)["'"'"'].*/\1/p' "$REPO/dit/__init__.py" | head -1)}"      # dit.VERSION unless build-bundle.sh passes it
BUILD_ID="${DIT_APP_STAMP:-dev}"
ICON="${DIT_PLAYER_ICON:-$REPO/launcher/2T5 DIT.app/Contents/Resources/AppIcon.icns}"
mkdir -p "$OUT"
echo "==> go test"
( cd "$REPO/app" && CGO_LDFLAGS="-framework UniformTypeIdentifiers" GOFLAGS=-mod=mod GOPROXY=off go test ./player )
echo "==> go build"
( cd "$REPO/app" && CGO_LDFLAGS="-framework UniformTypeIdentifiers -mmacosx-version-min=11.0" GOFLAGS=-mod=mod GOPROXY=off go build -tags production -trimpath -ldflags "-X main.buildStamp=${BUILD_ID}" -o "$OUT/2T5DITPlayer" ./player )
echo "==> bundle"
if [ -e "$APP.tmp" ]; then mv "$APP.tmp" "$APP.tmp.stale-$(date +%Y%m%d-%H%M%S)"; fi   # never deletes: a leftover is renamed
mkdir -p "$APP.tmp/Contents/MacOS" "$APP.tmp/Contents/Resources"
cp "$OUT/2T5DITPlayer" "$APP.tmp/Contents/MacOS/2T5DITPlayer"
cp "$ICON" "$APP.tmp/Contents/Resources/AppIcon.icns"
sed -e "s/__VERSION__/$VERSION/" -e "s/__BUILD__/$BUILD_ID/" "$REPO/packaging/finder-open/Info.plist.template" > "$APP.tmp/Contents/Info.plist"
printf 'APPL????' > "$APP.tmp/Contents/PkgInfo"
plutil -lint "$APP.tmp/Contents/Info.plist"
if [ -n "${DIT_PLAYER_EXT:-}" ] && [ -d "$DIT_PLAYER_EXT" ]; then
  mkdir -p "$APP.tmp/Contents/PlugIns"
  for x in "$DIT_PLAYER_EXT"/*.appex; do [ -e "$x" ] && cp -R "$x" "$APP.tmp/Contents/PlugIns/"; done
fi
if [ -d "$APP" ]; then mv "$APP" "$APP.old-$(date +%Y%m%d-%H%M%S)"; fi   # never deletes: the previous build is renamed
mv "$APP.tmp" "$APP"
echo "==> codesign ($SIGN)"
if [ -d "$APP/Contents/PlugIns" ]; then
  for x in "$APP"/Contents/PlugIns/*.appex; do
    ent="$x/Contents/Resources/entitlements.plist"
    if [ -f "$ent" ]; then codesign --force -s "$SIGN" --entitlements "$ent" "$x"; else codesign --force -s "$SIGN" "$x"; fi
  done
fi
codesign --force -s "$SIGN" "$APP"
codesign --verify --deep --strict "$APP" && echo "signature ok"
echo "built: $APP"
