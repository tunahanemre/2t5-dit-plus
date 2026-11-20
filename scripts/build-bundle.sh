#!/bin/bash
# Build the shareable 2T5 DIT+ app: a self-contained arm64 "2T5 DIT+.app" and a .dmg, from a CLEAN tree (git archive of HEAD: no .bak files,
# no __pycache__, nothing untracked). BUILD ONLY: installs nothing, starts nothing, needs no sudo, no Homebrew on the target Mac.
#
#   scripts/build-bundle.sh                       -> $DIT_BUNDLE_OUT/build-<stamp>/{2T5 DIT+.app, 2T5-DIT-plus-<ver>-macos-arm64.dmg, .zip, SHA256SUMS.txt, BUILD-REPORT.txt}
#
# Inside Contents/Resources/runtime/:  python/ (python-build-standalone 3.12, trimmed)  site-packages/ (prebuilt wheels from requirements.lock)
#                                      app/ (server.py dit/ ui/ data/ tools/ vendor/ + prebuilt helpers in bin/)  ffmpeg in app/vendor/ffmpeg (checksum-verified)
#                                      MANIFEST.json (every Mach-O with its minimum macOS; the floor is the maximum).
# Everything Mach-O is signed ad hoc (arm64 kills unsigned code), then the app. No Apple Developer ID, no notarization ("free").
#
# Inputs (environment):
#   DIT_VERSION          optional; the version is dit.VERSION (dit/__init__.py). If set (CI: the tag without the v) it must equal it, else the build stops
#   DIT_BUNDLE_OUT       output folder, default <repo>/app/build/bundle (git-ignored)
#   DIT_ASSETS_FROM      another checkout that holds the git-IGNORED assets (wheelhouse/, vendor/ffmpeg/{ffmpeg,ffprobe}); default: this repo.
#                        Missing wheels are downloaded from PyPI (binary wheels only); missing ffmpeg is downloaded from the pinned URL. Both are checked.
#   DIT_PYTHON_HOME      a python-build-standalone 3.12 install folder. Default: the one `uv python find 3.12` reports (CI: `uv python install 3.12`).
#   DIT_BRAW_PREBUILT_DIR  folder with prebuilt braw2raw and dit-braw-frame to include. OFF by default: they compile Blackmagic's SDK dispatch source, so
#                        shipping them needs a licence decision first (see packaging/WIRING.md).
#   DIT_ALLOW_DIRTY=1    build although tracked files have uncommitted changes (the build still uses HEAD, not your edits)
#   DIT_SKIP_GO_TEST=1   skip the Go unit tests of the shell
#   DIT_ALLOW_LEAKS=1    package although the leak scan found names of the build machine (private test builds only; never publish the result)
# Go modules come from the module cache or the Go proxy (needs the network on a clean machine; go.sum pins every module by hash).
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# ONE version value: dit/__init__.py VERSION. An explicit DIT_VERSION (CI passes the tag) must equal it, or the build stops.
CODE_VERSION="$(sed -n 's/^VERSION *= *["'"'"']\([^"'"'"']*\)["'"'"'].*/\1/p' "$REPO/dit/__init__.py" | head -1)"
[ -n "$CODE_VERSION" ] || { echo "cannot read VERSION from $REPO/dit/__init__.py"; exit 1; }
if [ -n "${DIT_VERSION:-}" ] && [ "$DIT_VERSION" != "$CODE_VERSION" ]; then echo "DIT_VERSION=$DIT_VERSION differs from dit.VERSION=$CODE_VERSION (dit/__init__.py): change one of them"; exit 1; fi
VERSION="$CODE_VERSION"
ASSETS="${DIT_ASSETS_FROM:-$REPO}"
OUTROOT="${DIT_BUNDLE_OUT:-$REPO/app/build/bundle}"
STAMP="$(date +%Y%m%d-%H%M%S)"
BUILD_ID="$(git -C "$REPO" rev-parse --short HEAD)-$STAMP"
B="$OUTROOT/build-$STAMP"
APPNAME="2T5 DIT+.app"
APP="$B/dmgroot/$APPNAME"
RT="$APP/Contents/Resources/runtime"
SCRATCH="$B/scratch"
say() { echo "==> $*"; }
die() { echo "build-bundle: $*" >&2; exit 1; }

# ---- 0. preflight -----------------------------------------------------------------------------------------------------------------
[ "$(uname -s)" = "Darwin" ] && [ "$(uname -m)" = "arm64" ] || die "this build is Apple silicon only (arm64)"
for t in git go codesign hdiutil ditto rsync vtool lipo shasum curl swiftc; do command -v "$t" >/dev/null || die "missing tool: $t"; done
if [ -n "$(git -C "$REPO" status --porcelain --untracked-files=no)" ] && [ "${DIT_ALLOW_DIRTY:-0}" != "1" ]; then die "tracked files have uncommitted changes (commit, or set DIT_ALLOW_DIRTY=1)"; fi
PYHOME="${DIT_PYTHON_HOME:-}"
if [ -z "$PYHOME" ]; then
  exe="$(uv python find 3.12 --managed-python 2>/dev/null || true)"
  [ -n "$exe" ] || die "no standalone Python 3.12: set DIT_PYTHON_HOME, or run: uv python install 3.12"
  PYHOME="$("$exe" -I -c 'import sys; print(sys.base_prefix)')"
fi
[ -x "$PYHOME/bin/python3.12" ] && [ -f "$PYHOME/lib/libpython3.12.dylib" ] || die "$PYHOME is not a python-build-standalone 3.12 install"
case "$PYHOME" in */Cellar/*|*/Frameworks/*|*/.pyenv/*) die "$PYHOME is a Homebrew/pyenv Python, not relocatable: use a python-build-standalone build";; esac
if otool -L "$PYHOME/bin/python3.12" | tail -n +2 | grep -E '/opt/homebrew|/usr/local|/Users/' >/dev/null; then die "the Python links to a fixed non-system path: not relocatable"; fi
mkdir -p "$B/dmgroot" "$SCRATCH" "$RT"
say "build $B  version $VERSION  python $PYHOME"

# ---- 1. code from a clean tree ----------------------------------------------------------------------------------------------------
say "code (git archive HEAD)"
mkdir -p "$RT/app" "$SCRATCH/src"
git -C "$REPO" archive HEAD server.py dit ui data tools requirements.lock vendor/ffmpeg/MANIFEST.json vendor/decoders/MANIFEST.json | tar -x -C "$RT/app"
cp "$RT/app/requirements.lock" "$SCRATCH/requirements.lock"
find "$RT/app" \( -name '*.bak*' -o -name '.DS_Store' -o -name '._*' \) | while read -r f; do echo "unexpected file in the archive: $f" >&2; exit 1; done

# ---- 2. Python runtime (trimmed copy; nothing is deleted, unwanted parts are simply not copied) ------------------------------------
say "python runtime"
rsync -a \
  --exclude 'bin/2to3*' --exclude 'bin/idle*' --exclude 'bin/pydoc*' --exclude 'bin/pip*' --exclude 'bin/python3*-config' --exclude 'bin/python-config' \
  --exclude 'include/' --exclude 'share/' --exclude 'BUILD' \
  --exclude 'lib/tcl*' --exclude 'lib/tk*' --exclude 'lib/itcl*' --exclude 'lib/thread*' --exclude 'lib/pkgconfig' --exclude 'lib/Tk*' --exclude 'lib/tdbc*' \
  --exclude 'lib/python3.12/test/' --exclude 'lib/python3.12/idlelib/' --exclude 'lib/python3.12/tkinter/' --exclude 'lib/python3.12/turtledemo/' \
  --exclude 'lib/python3.12/turtle.py' --exclude 'lib/python3.12/ensurepip/' --exclude 'lib/python3.12/config-3.12-darwin/' --exclude 'lib/python3.12/site-packages/' \
  --exclude 'lib/python3.12/lib-dynload/_tkinter*' --exclude '__pycache__/' \
  "$PYHOME/" "$RT/python/"
mkdir -p "$RT/python/lib/python3.12/site-packages"

# ---- 3. wheels -> site-packages ---------------------------------------------------------------------------------------------------
say "site-packages from requirements.lock"
WH="$ASSETS/wheelhouse"
if ls "$WH"/*.whl >/dev/null 2>&1; then
  "$PYHOME/bin/python3.12" -I -m pip install -q --no-index --find-links "$WH" --target "$SCRATCH/sp-raw" --no-compile --no-warn-script-location -r "$SCRATCH/requirements.lock"
else
  "$PYHOME/bin/python3.12" -I -m pip install -q --only-binary=:all: --target "$SCRATCH/sp-raw" --no-compile --no-warn-script-location -r "$SCRATCH/requirements.lock"
fi
mkdir -p "$RT/site-packages"
# Tests and test fixtures are never shipped: a wheel may install a TOP-LEVEL tests/ (ascmhl does, with sample card names in it), which '*/tests/' does not match.
rsync -a --exclude '__pycache__/' --exclude 'bin/' --exclude '/tests/' --exclude '/test/' --exclude 'conftest.py' --exclude '*/tests/' --exclude '*/test/' --exclude 'numpy/_core/tests/' --exclude 'numpy/*/tests/' --exclude 'numpy/f2py/' \
  --exclude 'numpy/typing/tests/' --exclude 'PIL/*.pyi' --exclude '*.dist-info/RECORD' "$SCRATCH/sp-raw/" "$RT/site-packages/"
if find "$RT" \( -type d \( -name tests -o -name test \) -o -name 'conftest.py' -o -name 'test_*.py' -o -name '*_test.py' \) -not -path "$RT/python/*" | grep -q .; then
  find "$RT" \( -type d \( -name tests -o -name test \) -o -name 'conftest.py' -o -name 'test_*.py' -o -name '*_test.py' \) -not -path "$RT/python/*" >&2
  die "test files or folders are inside the app (listed above): tests are never shipped"
fi

# ---- 4. ffmpeg, checksum-verified -------------------------------------------------------------------------------------------------
say "ffmpeg (verified against vendor/ffmpeg/MANIFEST.json)"
PYB="$PYHOME/bin/python3.12"
want() { "$PYB" -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["files"][sys.argv[2]][sys.argv[3]])' "$RT/app/vendor/ffmpeg/MANIFEST.json" "$1" "$2"; }
sum() { shasum -a 256 "$1" | cut -d' ' -f1; }
for f in ffmpeg ffprobe; do
  src="$ASSETS/vendor/ffmpeg/$f"
  if [ ! -f "$src" ] || [ "$(sum "$src")" != "$(want $f sha256)" ]; then
    echo "$f: not present or different here, downloading the pinned build"
    curl -fsSL -m 600 -A "2T5-DIT-Plus-build" -o "$SCRATCH/$f.zip" "$(want $f url)"
    [ "$(sum "$SCRATCH/$f.zip")" = "$(want $f zip_sha256)" ] || die "$f: zip checksum mismatch"
    unzip -o -q "$SCRATCH/$f.zip" -d "$SCRATCH/ff-$f"
    src="$SCRATCH/ff-$f/$f"
  fi
  [ "$(sum "$src")" = "$(want $f sha256)" ] || die "$f: checksum does not match the manifest"
  cp "$src" "$RT/app/vendor/ffmpeg/$f"; chmod 755 "$RT/app/vendor/ffmpeg/$f"
  echo "$f ok  $(sum "$RT/app/vendor/ffmpeg/$f")"
done

# ---- 5. helpers built here, shipped prebuilt (no compiler on the user's Mac) -------------------------------------------------------
say "prebuilt helpers"
mkdir -p "$RT/app/bin"
swiftc -O -target arm64-apple-macos12.0 "$RT/app/tools/dit-slate-ocr.swift" -o "$RT/app/bin/dit-slate-ocr" 2>"$SCRATCH/swiftc.log" || { cat "$SCRATCH/swiftc.log" >&2; die "slate reader helper did not build"; }
BRAW_SDK="${DIT_BRAW_SDK:-/Applications/Blackmagic RAW/Blackmagic RAW SDK}"
BRAW_FW=""; BRAW_VER=""
if [ -n "${DIT_BRAW_PREBUILT_DIR:-}" ]; then
  for h in braw2raw dit-braw-frame; do [ -x "$DIT_BRAW_PREBUILT_DIR/$h" ] || die "$DIT_BRAW_PREBUILT_DIR/$h missing"; cp "$DIT_BRAW_PREBUILT_DIR/$h" "$RT/app/bin/$h"; done
  echo "BRAW helpers included from $DIT_BRAW_PREBUILT_DIR"
elif [ -f "$BRAW_SDK/Mac/Include/BlackmagicRawAPI.h" ] && [ -f "$BRAW_SDK/Mac/Include/BlackmagicRawAPIDispatch.cpp" ] && [ -d "$BRAW_SDK/Mac/Libraries/BlackmagicRawAPI.framework" ]; then
  # The SDK on this build Mac gives (1) the headers and dispatch file our two small helpers are compiled with (the compiled helpers ship, the SDK files do NOT), and
  # (2) Blackmagic's own signed BlackmagicRawAPI.framework, shipped UNMODIFIED inside the app (Contents/Frameworks). Nothing of the SDK goes into the repository.
  BRAW_FW="$BRAW_SDK/Mac/Libraries/BlackmagicRawAPI.framework"
  codesign --verify --deep --strict "$BRAW_FW" || die "the Blackmagic RAW framework in the SDK does not verify"
  lipo -archs "$BRAW_FW/Versions/A/BlackmagicRawAPI" | grep -q arm64 || die "the Blackmagic RAW framework has no arm64 slice"
  BRAW_VER="$(plutil -extract CFBundleShortVersionString raw "$BRAW_FW/Resources/Info.plist")"
  INC="$BRAW_SDK/Mac/Include"; BRAW_DEF=""; case "$BRAW_VER" in 0.*|1.*|2.*|3.*|4.*|5.*) ;; *) BRAW_DEF="-DDIT_BRAW6";; esac      # SDK 6 and later: the audio callback is part of the interface
  clang++ -std=c++17 -O2 -arch arm64 -mmacosx-version-min=11.0 $BRAW_DEF -I"$INC" "$RT/app/tools/braw2raw.cpp" "$INC/BlackmagicRawAPIDispatch.cpp" -framework CoreFoundation -o "$RT/app/bin/braw2raw" 2>"$SCRATCH/braw.log" \
    || { cat "$SCRATCH/braw.log" >&2; die "braw2raw did not build"; }
  clang++ -std=c++17 -O2 -arch arm64 -mmacosx-version-min=11.0 $BRAW_DEF -I"$INC" "$RT/app/tools/dit-braw-frame.cpp" "$INC/BlackmagicRawAPIDispatch.cpp" -framework CoreFoundation -framework CoreServices -framework ImageIO -framework CoreGraphics -o "$RT/app/bin/dit-braw-frame" 2>>"$SCRATCH/braw.log" \
    || { cat "$SCRATCH/braw.log" >&2; die "dit-braw-frame did not build"; }
  mkdir -p "$RT/app/data"; printf "%s\n" "$BRAW_VER" > "$RT/app/data/braw-sdk-version.txt"      # the helpers are built for this version: dit/decoders.py never uses a framework of another major version
  echo "BRAW helpers built; Blackmagic RAW runtime $BRAW_VER from $BRAW_SDK will be bundled unmodified"
else
  echo "BRAW helpers and runtime NOT included (no Blackmagic RAW SDK at $BRAW_SDK; set DIT_BRAW_SDK). A build without them reads no .braw files."
fi

# ---- 6. precompile (paths in the .pyc are made generic: no build-machine paths) -----------------------------------------------------
say "make the staged Python location-independent"
# a local Python may carry its own install path in sysconfig data and in its dylib id; a python-build-standalone download uses /install. Same result either way.
SYSCFG="$RT/python/lib/python3.12/_sysconfigdata__darwin_darwin.py"
[ -f "$SYSCFG" ] && sed -i '' -E -e "s#/[^\"' ]*/cpython-3\.12[^/\"' ]*#/install#g" "$SYSCFG"
install_name_tool -id @rpath/libpython3.12.dylib "$RT/python/lib/libpython3.12.dylib"
say "precompile"
"$RT/python/bin/python3.12" -I -m compileall -q -f -j0 -s "$RT" -p "/2T5-DIT-plus/runtime" "$RT/python/lib" "$RT/site-packages" "$RT/app/dit" "$RT/app/server.py" >/dev/null

# ---- 7. Wails shell ---------------------------------------------------------------------------------------------------------------
say "shell (Go + Wails)"
if [ "${DIT_SKIP_GO_TEST:-0}" != "1" ]; then
  ( cd "$REPO/app" && DIT_APP_NO_LAUNCHD=1 CGO_LDFLAGS="-framework UniformTypeIdentifiers" GOFLAGS=-mod=readonly go test ./... )
fi
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
( cd "$REPO/app" && CGO_LDFLAGS="-framework UniformTypeIdentifiers -mmacosx-version-min=11.0" GOFLAGS=-mod=readonly \
  go build -tags production -trimpath -ldflags "-X main.buildStamp=$BUILD_ID" -o "$APP/Contents/MacOS/2T5DIT" . )
git -C "$REPO" show "HEAD:ui/assets/brand/AppIcon.icns" > "$APP/Contents/Resources/AppIcon.icns"
printf 'APPL????' > "$APP/Contents/PkgInfo"
# licence texts travel with the program (GPL v3 ffmpeg is inside): the MIT licence, the notices and the GPL text next to the app's own files
for f in LICENSE THIRD-PARTY-NOTICES.md; do
  git -C "$REPO" show "HEAD:$f" > "$APP/Contents/Resources/$f" 2>/dev/null || git -C "$REPO" show "HEAD:packaging/public-overlay/$f" > "$APP/Contents/Resources/$f"
done
git -C "$REPO" show "HEAD:vendor/ffmpeg/COPYING.GPLv3" > "$APP/Contents/Resources/COPYING.GPLv3"
[ -s "$APP/Contents/Resources/LICENSE" ] && [ -s "$APP/Contents/Resources/THIRD-PARTY-NOTICES.md" ] && [ -s "$APP/Contents/Resources/COPYING.GPLv3" ] || die "licence files missing from the bundle"
# the About card lists what is in Contents/Resources/Notices (GET /api/about/notice reads only there): the licence texts of the program and of ffmpeg go in beside Blackmagic's two
mkdir -p "$APP/Contents/Resources/Notices"
for f in LICENSE THIRD-PARTY-NOTICES.md COPYING.GPLv3; do [ -s "$APP/Contents/Resources/$f" ] && cp "$APP/Contents/Resources/$f" "$APP/Contents/Resources/Notices/$f"; done
if [ -n "$BRAW_FW" ]; then
  # Blackmagic's framework, byte for byte (ditto keeps symlinks, the seal and the signature), and its two licence files in the notices folder. Never signed or edited here.
  mkdir -p "$APP/Contents/Frameworks" "$APP/Contents/Resources/Notices"
  ditto "$BRAW_FW" "$APP/Contents/Frameworks/BlackmagicRawAPI.framework"
  cp "$BRAW_SDK/Documents/License.rtf" "$APP/Contents/Resources/Notices/Blackmagic-RAW-SDK-License.rtf"
  cp "$BRAW_SDK/Documents/Third Party Licenses.rtf" "$APP/Contents/Resources/Notices/Blackmagic-RAW-Third-Party-Licenses.rtf"
  [ "$(shasum -a 256 "$BRAW_FW/Versions/A/BlackmagicRawAPI" | cut -d' ' -f1)" = "$(shasum -a 256 "$APP/Contents/Frameworks/BlackmagicRawAPI.framework/Versions/A/BlackmagicRawAPI" | cut -d' ' -f1)" ] || die "the Blackmagic RAW framework was changed while copying"
fi

# ---- 7b. the two small companion apps, side by side in Contents/Resources: "2T5 DIT+ Player.app" and "2T5 SYNC+.app" -----------------------
# dit/installer.py places them in ~/Applications at install; dit/filetypes.player_app() finds the Player here too. Built by their own scripts (each runs its Go tests).
say "companion apps (Player, SYNC+)"
for s in build-player.sh build-sync.sh; do DIT_APP_STAMP="$BUILD_ID" DIT_APP_VERSION="$VERSION" "$REPO/scripts/$s"; done
for A in "2T5 DIT+ Player.app" "2T5 SYNC+.app"; do
  [ -d "$REPO/app/build/bin/$A" ] || die "$A was not built"
  ditto "$REPO/app/build/bin/$A" "$APP/Contents/Resources/$A"
done

# ---- 8. manifest, macOS floor, Info.plist -----------------------------------------------------------------------------------------
say "manifest and macOS floor"
TOOLS="$REPO/packaging/bundle_tools.py"
"$RT/python/bin/python3.12" -I "$TOOLS" manifest "$RT" "$RT/MANIFEST.json" "$VERSION" "$BUILD_ID"
FLOOR_LINE="$("$RT/python/bin/python3.12" -I "$TOOLS" floor "$RT" "$APP/Contents/MacOS/2T5DIT")"
FLOOR="${FLOOR_LINE%% *}"
case "$FLOOR" in 1[0-3].*|[0-9].*|14) FLOOR="14.0"; FLOOR_LINE="14.0 (the one minimum macOS of the whole release: DIT+, Player+ and Sync+)";; esac      # one floor for all three apps
echo "macOS floor of the whole bundle: $FLOOR  (set by ${FLOOR_LINE#* })"
sed -e "s/__VERSION__/$VERSION/" -e "s/__BUILD__/$BUILD_ID/" -e "s/__FLOOR__/$FLOOR/" "$REPO/packaging/Info.plist.template" > "$APP/Contents/Info.plist"

# ---- 9. leak scan: nothing of the build machine inside the app ---------------------------------------------------------------------
say "leak scan"
PATFILE="$REPO/packaging/leak-patterns.txt"      # maintainer-only file (not in the public tree): his strings that must not appear in a build
PATS=()
if [ -f "$PATFILE" ]; then
  while IFS= read -r l; do case "$l" in ""|"#"*) ;; *) PATS+=("$l");; esac; done < "$PATFILE"
else
  # the public tree has no maintainer file: a neutral built-in set still runs, so a CI build can never skip the check
  # written with one character in a bracket so this file itself passes the export grep gate
  PATS=('GoogleDrive[-]' '\.tail[0-9a-f]{4,}\.ts\.ne[t]' '/Users/[A-Za-z0-9._-]+/Library/CloudStorage' '\bASK-[0-9]{3,}' '\bSTD-[a-z]+-[0-9]{3}' 'claude\.ai/code/sessio[n]'
        '\b[0-9]{8,10}:AA[A-Za-z0-9_-]{30,}' 'BEGIN [A-Z ]*PRIVATE KE[Y]' '\bsk-ant-[A-Za-z0-9_-]{20,}')
  echo "no packaging/leak-patterns.txt: using the built-in neutral patterns"
fi
# A hit STOPS the build: no dmg, zip or checksums are made from a bundle that carries the build machine's names.
# DIT_ALLOW_LEAKS=1 builds anyway for a private test (the report then says LEAKS FOUND and the release must not be published).
LEAKS=0
if ! "$RT/python/bin/python3.12" -I "$TOOLS" leakscan "$APP" "${PATS[@]}"; then
  LEAKS=1
  if [ "${DIT_ALLOW_LEAKS:-0}" != "1" ]; then die "the leak scan found the build machine's names inside the app (LEAK lines above). Nothing was packaged. Finish the config strip, or set DIT_ALLOW_LEAKS=1 for a private test build"; fi
  echo "DIT_ALLOW_LEAKS=1: building anyway. DO NOT PUBLISH THIS BUILD."
fi

# ---- 10. sign every Mach-O ad hoc, then the app -------------------------------------------------------------------------------------
say "codesign (ad hoc)"
"$RT/python/bin/python3.12" -I "$TOOLS" machos "$APP" | grep -v "/Contents/Frameworks/BlackmagicRawAPI.framework/" | while read -r f; do codesign --force --timestamp=none -s - "$f" >/dev/null 2>&1 || { echo "codesign failed: $f" >&2; exit 1; }; done
# Signing rewrites ffmpeg / ffprobe, and dit/meta.py re-hashes them against vendor/ffmpeg/MANIFEST.json at run time (tool() is None on a mismatch = no probe, frames, playback or exports).
# So the bundle's own manifest now gets the POST-sign hash; the pre-sign pin stays in it as pre_sign_sha256 (it was only for the download check above).
"$RT/python/bin/python3.12" -I "$TOOLS" ffpin "$RT" || die "could not pin ffmpeg after signing"
for A in "2T5 DIT+ Player.app" "2T5 SYNC+.app"; do codesign --force --timestamp=none -s - "$APP/Contents/Resources/$A" >/dev/null; done      # inside-out: the companions first
codesign --force --timestamp=none -s - "$APP" >/dev/null
codesign --verify --deep --strict "$APP" && echo "signature ok"
if [ -n "$BRAW_FW" ]; then      # Blackmagic's own signature must still be the one on the framework in the app (nothing re-signed it)
  FWSIG="$(codesign -dv "$APP/Contents/Frameworks/BlackmagicRawAPI.framework" 2>&1 || true)"      # into a variable: `grep -q` closing the pipe early would fail the pipeline under pipefail
  case "$FWSIG" in *"TeamIdentifier=9ZGFBWLSYP"*) ;; *) die "the Blackmagic RAW framework in the app lost its Blackmagic signature";; esac
  echo "Blackmagic RAW $BRAW_VER bundled unmodified, Blackmagic signature intact"
fi
say "tool check: meta.tool(ffmpeg) and meta.tool(ffprobe) must resolve inside the signed app (a -version run is not enough)"
"$RT/python/bin/python3.12" -I "$TOOLS" toolcheck "$RT" || die "ffmpeg / ffprobe do not resolve through dit.meta in the signed bundle (checksum mismatch after signing)"
for A in "2T5 DIT+ Player.app" "2T5 SYNC+.app"; do codesign --verify --deep --strict "$APP/Contents/Resources/$A" && echo "$A signature ok"; done

# ---- 11. dmg + zip + checksums -----------------------------------------------------------------------------------------------------
say "dmg and zip"
ln -s /Applications "$B/dmgroot/Applications"
DMG="$B/2T5-DIT-plus-$VERSION-macos-arm64.dmg"; ZIP="$B/2T5-DIT-plus-$VERSION-macos-arm64.zip"
hdiutil create -quiet -volname "2T5 DIT+" -srcfolder "$B/dmgroot" -fs HFS+ -format UDZO "$DMG"
ditto -c -k --keepParent "$APP" "$ZIP"
( cd "$B" && shasum -a 256 "$(basename "$DMG")" "$(basename "$ZIP")" > SHA256SUMS.txt )

# ---- 12. report --------------------------------------------------------------------------------------------------------------------
{
  echo "2T5 DIT+ $VERSION build $BUILD_ID"
  echo "app unpacked: $(du -sk "$APP" | cut -f1) KB   dmg: $(stat -f %z "$DMG") bytes   zip: $(stat -f %z "$ZIP") bytes"
  echo "macOS floor: $FLOOR (set by ${FLOOR_LINE#* })"
  echo "python: $("$RT/python/bin/python3.12" -I -c 'import sys; print(sys.version.split()[0])')   source: $PYHOME"
  du -sk "$RT/python" "$RT/site-packages" "$RT/app" "$APP/Contents/MacOS" | sed 's/^/  KB /'
  cat "$B/SHA256SUMS.txt"
  [ "${LEAKS:-0}" = 1 ] && echo "LEAKS FOUND (see build log)" || echo "leak scan clean"
} | tee "$B/BUILD-REPORT.txt"
echo "$B" > "$OUTROOT/LAST"
echo "scratch (not deleted): $SCRATCH"
