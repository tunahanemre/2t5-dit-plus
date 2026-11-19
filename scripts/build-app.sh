#!/usr/bin/env bash
# Build the native 2T5 DIT+ app (Wails v2 + Go, same approach as 2T5 DECK+: Go shell + webview). BUILD ONLY: it never installs to /Applications or the Dock
# and never launches the app. Install happens at the live switch, with The owner's go (docs/DUAL-ACTIVE.md).
#   scripts/build-app.sh                -> app/build/bin/2T5 DIT+.app
# Needs: go, the Wails module in the Go module cache (no internet: GOPROXY=off), Xcode command line tools. The `wails` CLI is NOT required.
# Env: DIT_APP_SIGN="<identity>" (default ad-hoc "-"), DIT_APP_STAMP=<text> build id.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$REPO/app/build/bin"
APP="$OUT/2T5 DIT+.app"
SIGN="${DIT_APP_SIGN:--}"
mkdir -p "$OUT"
echo "==> go test"
( cd "$REPO/app" && CGO_LDFLAGS="-framework UniformTypeIdentifiers" GOFLAGS=-mod=mod GOPROXY=off go test ./... )
echo "==> go build"
( cd "$REPO/app" && CGO_LDFLAGS="-framework UniformTypeIdentifiers -mmacosx-version-min=11.0" GOFLAGS=-mod=mod GOPROXY=off go build -tags production -ldflags "-X main.buildStamp=${DIT_APP_STAMP:-dev}" -o "$OUT/2T5DIT" . )
echo "==> bundle"
if [ -e "$APP.tmp" ]; then mv "$APP.tmp" "$APP.tmp.stale-$(date +%Y%m%d-%H%M%S)"; fi   # never deletes: a leftover is renamed
mkdir -p "$APP.tmp/Contents/MacOS" "$APP.tmp/Contents/Resources"
cp "$OUT/2T5DIT" "$APP.tmp/Contents/MacOS/2T5DIT"
cp "$REPO/ui/assets/brand/AppIcon.icns" "$APP.tmp/Contents/Resources/AppIcon.icns"   # the 2T5 icon (same as the Dock launcher)
VERSION="${DIT_APP_VERSION:-$(sed -n 's/^VERSION *= *["'"'"']\([^"'"'"']*\)["'"'"'].*/\1/p' "$REPO/dit/__init__.py" | head -1)}"
sed -e "s/__VERSION__/${VERSION:-1.0}/" -e "s/__BUILD__/${DIT_APP_STAMP:-dev}/" -e "s/__FLOOR__/11.0/" "$REPO/packaging/Info.plist.template" > "$APP.tmp/Contents/Info.plist"
plutil -replace CFBundleShortVersionString -string "${VERSION:-1.0}" "$APP.tmp/Contents/Info.plist"
plutil -replace CFBundleVersion -string "${DIT_APP_STAMP:-dev}" "$APP.tmp/Contents/Info.plist"
plutil -replace NSRemovableVolumesUsageDescription -string "2T5 DIT+ reads your camera cards and drives to copy and verify them." "$APP.tmp/Contents/Info.plist"
plutil -lint "$APP.tmp/Contents/Info.plist"
printf 'APPL????' > "$APP.tmp/Contents/PkgInfo"
if [ -d "$APP" ]; then mv "$APP" "$APP.old-$(date +%Y%m%d-%H%M%S)"; fi   # never deletes: the previous build is renamed
mv "$APP.tmp" "$APP"
echo "==> codesign ($SIGN)"
codesign --force --deep -s "$SIGN" "$APP"
codesign --verify --deep --strict "$APP" && echo "signature ok"
echo "==> selftest (no window): port from this Mac's server plist, health + DIT+ identity (launchd untouched when DIT_APP_NO_LAUNCHD=1)"
DIT_APP_NO_LAUNCHD=1 "$APP/Contents/MacOS/2T5DIT" --selftest || echo "selftest: no DIT+ server answered on this Mac (informational at build time)"
echo "built: $APP"
