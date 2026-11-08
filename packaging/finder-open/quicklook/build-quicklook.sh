#!/usr/bin/env bash
# Build the two Quick Look extensions (EXPERIMENT, not part of the release until README.md says it works): swiftc only, no Xcode project.
#   packaging/finder-open/quicklook/build-quicklook.sh <out dir>      -> <out dir>/DITThumb.appex and DITPreview.appex (signed ad hoc, sandboxed)
# Pass the folder to scripts/build-player.sh as DIT_PLAYER_EXT=<out dir> to embed them in the Player.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:?usage: build-quicklook.sh <out dir>}"
SIGN="${DIT_APP_SIGN:--}"
TYPES='<array><string>com.blackmagic-design.braw</string><string>com.red.r3d</string><string>com.arri.ari</string><string>com.arri.arx</string></array>'
imp() { printf '<dict><key>UTTypeIdentifier</key><string>%s</string><key>UTTypeDescription</key><string>%s</string><key>UTTypeConformsTo</key><array><string>%s</string></array><key>UTTypeTagSpecification</key><dict><key>public.filename-extension</key><array><string>%s</string></array></dict></dict>' "$1" "$2" "$3" "$4"; }
# the same four imported types as the Player's Info.plist, so the extension matches even if the Player has not been registered with LaunchServices
IMPORTED="<array>$(imp com.blackmagic-design.braw 'Blackmagic RAW movie' public.movie braw)$(imp com.red.r3d 'RED R3D movie' public.movie r3d)$(imp com.arri.ari 'ARRIRAW image' public.data ari)$(imp com.arri.arx 'ARRIRAW movie (ARX)' public.data arx)</array>"
mkdir -p "$OUT"
make_one() {   # name, extension point, principal class, extra plist keys
  local NAME="$1" POINT="$2" CLASS="$3" EXTRA="$4" SRC="$5" FW="$6"
  local X="$OUT/$NAME.appex"
  if [ -e "$X" ]; then mv "$X" "$X.old-$(date +%Y%m%d-%H%M%S)"; fi
  mkdir -p "$X/Contents/MacOS" "$X/Contents/Resources"
  swiftc -O -parse-as-library -application-extension -module-name "$NAME" -target arm64-apple-macos12.0 -framework "$FW" -framework AppKit \
    -Xlinker -e -Xlinker _NSExtensionMain -o "$X/Contents/MacOS/$NAME" "$HERE/$SRC"
  printf '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n<plist version="1.0"><dict>
<key>CFBundleName</key><string>%s</string><key>CFBundleIdentifier</key><string>com.2t5.dit-plus-player.%s</string><key>CFBundleExecutable</key><string>%s</string>
<key>CFBundlePackageType</key><string>XPC!</string><key>CFBundleShortVersionString</key><string>1.0</string><key>CFBundleVersion</key><string>1</string><key>LSMinimumSystemVersion</key><string>12.0</string>
<key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
<key>NSExtension</key><dict><key>NSExtensionPointIdentifier</key><string>%s</string><key>NSExtensionPrincipalClass</key><string>%s.%s</string>
<key>NSExtensionAttributes</key><dict><key>QLSupportedContentTypes</key>%s%s</dict></dict>
<key>UTImportedTypeDeclarations</key>%s
</dict></plist>\n' "$NAME" "$NAME" "$NAME" "$POINT" "$NAME" "$CLASS" "$TYPES" "$EXTRA" "$IMPORTED" > "$X/Contents/Info.plist"
  cp "$HERE/entitlements.plist" "$X/Contents/Resources/entitlements.plist"
  plutil -lint "$X/Contents/Info.plist" >/dev/null
  codesign --force -s "$SIGN" --entitlements "$HERE/entitlements.plist" "$X"
  echo "built $X"
}
make_one DITThumb com.apple.quicklook.thumbnail ThumbnailProvider '<key>QLThumbnailMinimumDimension</key><integer>16</integer>' Thumbnail.swift QuickLookThumbnailing
make_one DITPreview com.apple.quicklook.preview PreviewProvider '<key>QLIsDataBasedPreview</key><true/><key>QLSupportsSearchableItems</key><false/>' Preview.swift QuickLookUI
