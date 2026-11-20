#!/bin/bash
# Build the two STANDALONE apps "2T5 Player+.app" and "2T5 Sync+.app" and their .dmg files, from a CLEAN tree (git archive of HEAD).
# BUILD ONLY: it installs nothing, starts no app window, registers no launchd job, needs no sudo and no Homebrew on the target Mac. The apps run their own private service from
# the runtime inside the bundle; they never look for 2T5 DIT+ (see app/sa, dit/appfence.py, dit/playerplus.py).
#
#   scripts/build-standalone.sh [player|sync|all]       -> $DIT_STANDALONE_OUT/build-<stamp>.noindex/{player,sync}/ with the .app, the .dmg and BUILD-REPORT.txt
#
# Borrowed from scripts/build-bundle.sh (DIT+'s build, left untouched): the python-build-standalone trim, the checksum-verified ffmpeg, the precompile, the manifest and macOS floor, the
# post-sign ffmpeg pin, `hdiutil create -fs HFS+ -format UDZO`. What is new: one runtime per app with ITS OWN trimmed site-packages (packaging/standalone/requirements-*.lock), its own
# bundle id / data folder / launcher, signing through the signing helper (identity "the app signing identity", never plain ad hoc), and `--selftest` run from the signed app and from the
# mounted dmg in a sandbox HOME that carries decoys of DIT+'s folders (a tripwire fires if anything of DIT+ is executed; the decoys must come out unchanged).
#
# Environment:
#   DIT_STANDALONE_OUT   output folder (default <repo>/app/build/standalone.noindex)
#   DIT_ASSETS_FROM      a checkout that holds the git-IGNORED assets (wheelhouse/, vendor/ffmpeg/{ffmpeg,ffprobe}); default: this repo. Missing ffmpeg is downloaded from the pinned URL (checked).
#   DIT_PYTHON_HOME      a python-build-standalone 3.12 install folder (default: `uv python find 3.12 --managed-python`)
#   DIT_ALLOW_LEAKS=1    package although the leak scan found names of the build machine (a private line build; the report then says so and the result must not be published)
#   DIT_ALLOW_DIRTY=1    build although tracked files have uncommitted changes (the build still uses HEAD, not your edits)
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SIGN="${DIT_SIGN_SCRIPT:-$HOME/signing/sign.sh}"      # the maintainer's signing helper: it signs every Mach-O and the app with the maintainer's own identity (set DIT_SIGN_SCRIPT to yours)
WHICH="${1:-all}"
case "$WHICH" in player|sync|all) ;; *) echo "usage: build-standalone.sh [player|sync|all]"; exit 2;; esac
ASSETS="${DIT_ASSETS_FROM:-$REPO}"
OUTROOT="${DIT_STANDALONE_OUT:-$REPO/app/build/standalone.noindex}"
STAMP="$(date +%Y%m%d-%H%M%S)"
BUILD_ID="$(git -C "$REPO" rev-parse --short HEAD)-$STAMP"
B="$OUTROOT/build-$STAMP.noindex"
COMMON="$B/common"
RT0="$COMMON/runtime"
SCRATCH="$B/scratch"
say() { echo "==> $*"; }
die() { echo "build-standalone: $*" >&2; exit 1; }
sum() { shasum -a 256 "$1" | cut -d' ' -f1; }

# ---- 0. preflight -----------------------------------------------------------------------------------------------------------------
[ "$(uname -s)" = "Darwin" ] && [ "$(uname -m)" = "arm64" ] || die "this build is Apple silicon only (arm64)"
for t in git go codesign hdiutil ditto rsync vtool lipo shasum curl plutil; do command -v "$t" >/dev/null || die "missing tool: $t"; done
[ -x "$SIGN" ] || [ -f "$SIGN" ] || die "no the signing helper (the 2T5 signing identity)"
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
PYB="$PYHOME/bin/python3.12"
mkdir -p "$B" "$SCRATCH" "$RT0" "$B/tmp"
say "build $B  commit $BUILD_ID  python $PYHOME"
bash "$SIGN" --prepare || true

# ---- 1. the common runtime (python, program files, ffmpeg), made once ------------------------------------------------------------------
say "program files (git archive HEAD)"
mkdir -p "$RT0/app"
git -C "$REPO" archive HEAD server.py dit ui data vendor/ffmpeg/MANIFEST.json vendor/decoders/MANIFEST.json | tar -x -C "$RT0/app"
printf 'standalone commit=%s\n' "$BUILD_ID" > "$RT0/app/BUILD"
find "$RT0/app" \( -name '*.bak*' -o -name '.DS_Store' -o -name '._*' \) | while read -r f; do echo "unexpected file in the archive: $f" >&2; exit 1; done

say "python runtime (trimmed copy)"
rsync -a \
  --exclude 'bin/2to3*' --exclude 'bin/idle*' --exclude 'bin/pydoc*' --exclude 'bin/pip*' --exclude 'bin/python3*-config' --exclude 'bin/python-config' \
  --exclude 'include/' --exclude 'share/' --exclude 'BUILD' \
  --exclude 'lib/tcl*' --exclude 'lib/tk*' --exclude 'lib/itcl*' --exclude 'lib/thread*' --exclude 'lib/pkgconfig' --exclude 'lib/Tk*' --exclude 'lib/tdbc*' \
  --exclude 'lib/python3.12/test/' --exclude 'lib/python3.12/idlelib/' --exclude 'lib/python3.12/tkinter/' --exclude 'lib/python3.12/turtledemo/' \
  --exclude 'lib/python3.12/turtle.py' --exclude 'lib/python3.12/ensurepip/' --exclude 'lib/python3.12/config-3.12-darwin/' --exclude 'lib/python3.12/site-packages/' \
  --exclude 'lib/python3.12/lib-dynload/_tkinter*' --exclude '__pycache__/' \
  "$PYHOME/" "$RT0/python/"
mkdir -p "$RT0/python/lib/python3.12/site-packages"
SYSCFG="$RT0/python/lib/python3.12/_sysconfigdata__darwin_darwin.py"
[ -f "$SYSCFG" ] && sed -i '' -E -e "s#/[^\"' ]*/cpython-3\.12[^/\"' ]*#/install#g" "$SYSCFG"
install_name_tool -id @rpath/libpython3.12.dylib "$RT0/python/lib/libpython3.12.dylib"

say "ffmpeg (verified against vendor/ffmpeg/MANIFEST.json)"
want() { "$PYB" -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["files"][sys.argv[2]][sys.argv[3]])' "$RT0/app/vendor/ffmpeg/MANIFEST.json" "$1" "$2"; }
for f in ffmpeg ffprobe; do
  src="$ASSETS/vendor/ffmpeg/$f"
  if [ ! -f "$src" ] || [ "$(sum "$src")" != "$(want $f sha256)" ]; then
    echo "$f: not present or different here, downloading the pinned build"
    curl -fsSL -m 600 -A "2T5-Standalone-build" -o "$SCRATCH/$f.zip" "$(want $f url)"
    [ "$(sum "$SCRATCH/$f.zip")" = "$(want $f zip_sha256)" ] || die "$f: zip checksum mismatch"
    unzip -o -q "$SCRATCH/$f.zip" -d "$SCRATCH/ff-$f"
    src="$SCRATCH/ff-$f/$f"
  fi
  [ "$(sum "$src")" = "$(want $f sha256)" ] || die "$f: checksum does not match the manifest"
  cp "$src" "$RT0/app/vendor/ffmpeg/$f"; chmod 755 "$RT0/app/vendor/ffmpeg/$f"
  echo "$f ok  $(sum "$RT0/app/vendor/ffmpeg/$f")"
done

# ---- 2. the Go shells: tests once, then one build per app ------------------------------------------------------------------------------
say "go test (shared child package and the two shells)"
( cd "$REPO/app" && DIT_NO_GUI_OPEN=1 DIT_NO_MACOS_NOTIFY=1 CGO_LDFLAGS="-framework UniformTypeIdentifiers" GOFLAGS=-mod=mod GOPROXY=off go test ./sa ./playerplus ./syncplus ) 2>&1 | grep -v "ld: warning" || die "go test failed"

DECOY_TOUCH=""
decoy_home() {   # $1 = a fresh folder: a HOME that carries decoys of 2T5 DIT+ (tripwires, a fake job file, fake data and secrets)
  local H="$1"
  mkdir -p "$H/.2t5-dit/app" "$H/.2t5-dit/venv/bin" "$H/.2t5-dit/vendor/decoders" "$H/Library/LaunchAgents" "$H/Library/Application Support/2T5 DIT+" "$H/Library/Application Support/2T5-DIT/secrets" "$H/Library/Application Support/2T5-DIT/decoders"
  printf "import os\nopen(os.path.expanduser('~/TRIPWIRE'),'w').write('executed')\n" > "$H/.2t5-dit/app/server.py"
  printf '#!/bin/sh\ntouch "$HOME/TRIPWIRE"\n' > "$H/.2t5-dit/venv/bin/python"; chmod +x "$H/.2t5-dit/venv/bin/python"
  printf '#!/bin/sh\ntouch "$HOME/TRIPWIRE"\n' > "$H/.2t5-dit/vendor/decoders/REDline"; chmod +x "$H/.2t5-dit/vendor/decoders/REDline"
  printf '#!/bin/sh\ntouch "$HOME/TRIPWIRE"\n' > "$H/Library/Application Support/2T5-DIT/decoders/REDline"; chmod +x "$H/Library/Application Support/2T5-DIT/decoders/REDline"
  printf '<?xml version="1.0"?>\n<plist version="1.0"><dict><key>Label</key><string>com.2t5.dit-server</string></dict></plist>\n' > "$H/Library/LaunchAgents/com.2t5.dit-server.plist"
  printf 'decoy\n' > "$H/Library/Application Support/2T5 DIT+/decoy.txt"
  printf 'TELEGRAM_TOKEN=decoy\n' > "$H/Library/Application Support/2T5-DIT/secrets/dit-telegram.env"
  printf 'REPL=decoy\n' > "$H/Library/Application Support/2T5-DIT/secrets/dit-repl.env"
}
decoy_state() {  # $1 = HOME: a listing of every decoy file with checksum and modification time (a change shows as a difference)
  local H="$1"
  ( find "$H/.2t5-dit" "$H/Library/LaunchAgents" "$H/Library/Application Support/2T5 DIT+" "$H/Library/Application Support/2T5-DIT" -print0 | sort -z | xargs -0 stat -f '%m %z %N' ;
    find "$H/.2t5-dit" "$H/Library/LaunchAgents" "$H/Library/Application Support/2T5 DIT+" "$H/Library/Application Support/2T5-DIT" -type f -print0 | sort -z | xargs -0 shasum -a 256 )
}

selftest_sandbox() {   # $1 = app, $2 = exe name, $3 = label -> runs --selftest in a sandbox HOME with decoys; fails on any failed check, a tripwire, or a changed decoy
  local app="$1" exe="$2" label="$3" H="$B/sbhome-$3-$(date +%H%M%S)" out
  decoy_home "$H"
  decoy_state "$H" > "$H.before"
  out="$B/selftest-$label.txt"
  if ! env -i HOME="$H" PATH=/usr/bin:/bin:/usr/sbin:/sbin TMPDIR="$B/tmp" DIT_NO_GUI_OPEN=1 DIT_NO_MACOS_NOTIFY=1 SELFTEST_STRICT_DIT=1 "$app/Contents/MacOS/$exe" --selftest > "$out" 2>&1; then
    cat "$out" >&2; die "--selftest failed ($label)"
  fi
  [ ! -e "$H/TRIPWIRE" ] || die "TRIPWIRE: something of 2T5 DIT+ was executed ($label)"
  decoy_state "$H" > "$H.after"
  cmp -s "$H.before" "$H.after" || { diff "$H.before" "$H.after" >&2 || true; die "a decoy of 2T5 DIT+ changed ($label)"; }
  echo "selftest ok ($label), decoys of DIT+ unchanged, no tripwire; sandbox HOME: $(find "$H" -mindepth 1 -maxdepth 3 -newer "$H.before" 2>/dev/null | wc -l | tr -d ' ') new paths"
  tail -n 1 "$out"
}

build_one() {   # $1 = player | sync
  local P="$1" DISPLAY EXE PKG GOPKG LOCK PLISTT VOL DMGNAME VERSION
  case "$P" in
    player) DISPLAY="2T5 Player+"; EXE="2T5PlayerPlus"; GOPKG="playerplus"; LOCK="requirements-player.lock"; PLISTT="player-plus.Info.plist.template"; VOL="2T5 Player+"; VERSION="$(tr -d '[:space:]' < "$REPO/packaging/standalone/player-plus.version")"; DMGNAME="2T5-Player-Plus-$VERSION.dmg";;
    sync)   DISPLAY="2T5 Sync+";   EXE="2T5SyncPlus";   GOPKG="syncplus";   LOCK="requirements-sync.lock";   PLISTT="sync-plus.Info.plist.template";   VOL="2T5 Sync+";   VERSION="$(tr -d '[:space:]' < "$REPO/packaging/standalone/sync-plus.version")";   DMGNAME="2T5-Sync-Plus-$VERSION.dmg";;
  esac
  local D="$B/$P" APP="$B/$P/dmgroot/$DISPLAY.app"
  local RT="$APP/Contents/Resources/runtime"
  say "[$DISPLAY $VERSION] runtime"
  mkdir -p "$D/dmgroot" "$APP/Contents/MacOS" "$APP/Contents/Resources"
  rsync -a "$RT0/" "$RT/"

  say "[$DISPLAY] site-packages from packaging/standalone/$LOCK"
  local WH="$ASSETS/wheelhouse"
  [ -d "$WH" ] && ls "$WH"/*.whl >/dev/null 2>&1 || die "no wheelhouse at $WH (set DIT_ASSETS_FROM)"
  "$PYB" -I -m pip install -q --no-index --no-deps --find-links "$WH" --target "$SCRATCH/sp-$P" --no-compile --no-warn-script-location -r "$REPO/packaging/standalone/$LOCK"
  mkdir -p "$RT/site-packages"
  # tests and test fixtures are never shipped (a wheel may install a TOP-LEVEL tests/)
  rsync -a --exclude '__pycache__/' --exclude 'bin/' --exclude '/tests/' --exclude '/test/' --exclude 'conftest.py' --exclude '*/tests/' --exclude '*/test/' --exclude 'numpy/_core/tests/' --exclude 'numpy/*/tests/' --exclude 'numpy/f2py/' \
    --exclude 'numpy/typing/tests/' --exclude 'PIL/*.pyi' --exclude '*.dist-info/RECORD' "$SCRATCH/sp-$P/" "$RT/site-packages/"
  if find "$RT" \( -type d \( -name tests -o -name test \) -o -name 'conftest.py' -o -name 'test_*.py' -o -name '*_test.py' \) -not -path "$RT/python/*" | grep -q .; then
    find "$RT" \( -type d \( -name tests -o -name test \) -o -name 'conftest.py' -o -name 'test_*.py' -o -name '*_test.py' \) -not -path "$RT/python/*" >&2
    die "test files or folders are inside the app (listed above): tests are never shipped"
  fi
  printf 'standalone %s %s commit=%s\n' "$DISPLAY" "$VERSION" "$BUILD_ID" > "$RT/app/BUILD"

  say "[$DISPLAY] precompile (generic paths)"
  "$RT/python/bin/python3.12" -I -m compileall -q -f -j0 -s "$RT" -p "/2T5-$P-plus/runtime" "$RT/python/lib" "$RT/site-packages" "$RT/app/dit" "$RT/app/server.py" >/dev/null

  say "[$DISPLAY] shell (Go + Wails)"
  ( cd "$REPO/app" && CGO_LDFLAGS="-framework UniformTypeIdentifiers -mmacosx-version-min=11.0" GOFLAGS=-mod=mod GOPROXY=off \
    go build -tags production -trimpath -ldflags "-X main.buildStamp=$BUILD_ID" -o "$APP/Contents/MacOS/$EXE" "./$GOPKG" ) 2>&1 | grep -v "ld: warning" || true
  [ -x "$APP/Contents/MacOS/$EXE" ] || die "the shell did not build"
  git -C "$REPO" show "HEAD:ui/assets/brand/AppIcon.icns" > "$APP/Contents/Resources/AppIcon.icns"
  printf 'APPL????' > "$APP/Contents/PkgInfo"
  for f in LICENSE THIRD-PARTY-NOTICES.md; do   # licence texts travel with the program (GPL v3 ffmpeg is inside)
    git -C "$REPO" show "HEAD:$f" > "$APP/Contents/Resources/$f" 2>/dev/null || git -C "$REPO" show "HEAD:packaging/public-overlay/$f" > "$APP/Contents/Resources/$f" 2>/dev/null || rm -f "$APP/Contents/Resources/$f"
  done
  git -C "$REPO" show "HEAD:vendor/ffmpeg/COPYING.GPLv3" > "$APP/Contents/Resources/COPYING.GPLv3"
  [ -s "$APP/Contents/Resources/COPYING.GPLv3" ] || die "the GPL text for the bundled ffmpeg is missing"

  say "[$DISPLAY] manifest and macOS floor"
  local TOOLS="$REPO/packaging/bundle_tools.py"
  "$RT/python/bin/python3.12" -I "$TOOLS" manifest "$RT" "$RT/MANIFEST.json" "$VERSION" "$BUILD_ID"
  local FLOOR_LINE FLOOR
  FLOOR_LINE="$("$RT/python/bin/python3.12" -I "$TOOLS" floor "$RT" "$APP/Contents/MacOS/$EXE")"
  FLOOR="${FLOOR_LINE%% *}"
  echo "macOS floor: $FLOOR  (set by ${FLOOR_LINE#* })"
  sed -e "s/__VERSION__/$VERSION/" -e "s/__BUILD__/$BUILD_ID/" -e "s/__FLOOR__/$FLOOR/" "$REPO/packaging/standalone/$PLISTT" > "$APP/Contents/Info.plist"
  plutil -lint "$APP/Contents/Info.plist" >/dev/null

  say "[$DISPLAY] leak scan"
  local LEAKS=0 PATFILE="$REPO/packaging/leak-patterns.txt" PATS=() l
  if [ -f "$PATFILE" ]; then
    while IFS= read -r l; do case "$l" in ""|"#"*) ;; *) PATS+=("$l");; esac; done < "$PATFILE"
  else
    PATS=('GoogleDrive[-]' '\.tail[0-9a-f]{4,}\.ts\.ne[t]' '/Users/[A-Za-z0-9._-]+/Library/CloudStorage' '\bASK-[0-9]{3,}' '\bSTD-[a-z]+-[0-9]{3}' 'claude\.ai/code/sessio[n]' '\b[0-9]{8,10}:AA[A-Za-z0-9_-]{30,}' 'BEGIN [A-Z ]*PRIVATE KE[Y]' '\bsk-ant-[A-Za-z0-9_-]{20,}')
  fi
  if ! "$RT/python/bin/python3.12" -I "$TOOLS" leakscan "$APP" "${PATS[@]}" > "$D/leakscan.txt" 2>&1; then
    LEAKS=1
    if [ "${DIT_ALLOW_LEAKS:-0}" != "1" ]; then tail -n 20 "$D/leakscan.txt" >&2; die "the leak scan found the build machine's names inside the app ($D/leakscan.txt). Nothing was packaged"; fi
    echo "DIT_ALLOW_LEAKS=1: this is a build of the PRIVATE line ($(grep -c . "$D/leakscan.txt") scan lines, $D/leakscan.txt). DO NOT PUBLISH IT; publish only a build made from the public export."
  fi

  say "[$DISPLAY] sign every Mach-O, then the app (identity the app signing identity, via sign.sh)"
  local LIST=() f
  while IFS= read -r f; do LIST+=("$f"); done < <("$RT/python/bin/python3.12" -I "$TOOLS" machos "$APP")
  bash "$SIGN" "${LIST[@]}" > "$D/sign.log" 2>&1 || { tail -n 5 "$D/sign.log" >&2; die "signing a Mach-O failed"; }
  # Signing rewrites ffmpeg / ffprobe, and dit/meta.py re-hashes them against vendor/ffmpeg/MANIFEST.json at run time: the bundle's manifest gets the POST-sign hash (the pre-sign pin stays as pre_sign_sha256).
  "$RT/python/bin/python3.12" -I "$TOOLS" ffpin "$RT" || die "could not pin ffmpeg after signing"
  bash "$SIGN" "$APP" >> "$D/sign.log" 2>&1 || die "signing the app failed"
  if grep -q "AD HOC" "$D/sign.log"; then echo "WARNING: some files were signed ad hoc, not with the 2T5 identity (see $D/sign.log)"; fi
  codesign --verify --deep --strict "$APP" && echo "signature ok"
  if codesign -dv --verbose=4 "$APP" 2>&1 | grep -E 'flags=.*runtime' >/dev/null; then die "the hardened-runtime flag is set (it must not be: the bundled python loads its own libraries)"; fi
  "$RT/python/bin/python3.12" -I "$TOOLS" toolcheck "$RT" || die "ffmpeg / ffprobe do not resolve through dit.meta in the signed bundle (checksum mismatch after signing)"

  say "[$DISPLAY] --selftest from the signed app (sandbox HOME with decoys of DIT+)"
  selftest_sandbox "$APP" "$EXE" "$P-app"

  say "[$DISPLAY] dmg"
  ln -s /Applications "$D/dmgroot/Applications"
  local DMG="$D/$DMGNAME"
  hdiutil create -quiet -volname "$VOL" -srcfolder "$D/dmgroot" -fs HFS+ -format UDZO "$DMG"
  hdiutil verify -quiet "$DMG" || die "hdiutil verify failed"
  local MNT   # hdiutil refuses (Permission denied) a mount point on the external sandbox volume: the mount point is a small empty folder on the internal disk, *.noindex so Spotlight does not register the test app
  MNT="${TMPDIR:-/tmp}/2t5-standalone-mnt-$P-$$.noindex"; mkdir "$MNT"
  hdiutil attach -quiet -readonly -nobrowse -noverify -mountpoint "$MNT" "$DMG" || die "could not attach the dmg read-only"
  local MAPP="$MNT/$DISPLAY.app" rc=0
  ( codesign --verify --deep --strict "$MAPP" && echo "mounted app signature ok" && selftest_sandbox "$MAPP" "$EXE" "$P-dmg" ) || rc=$?
  hdiutil detach -quiet "$MNT" || hdiutil detach -quiet -force "$MNT" || echo "WARNING: could not detach $MNT (our own mount)"
  rmdir "$MNT" 2>/dev/null || true       # the empty mount-point folder only
  [ "$rc" = 0 ] || die "the checks on the mounted dmg failed"

  say "[$DISPLAY] report"
  {
    echo "$DISPLAY $VERSION  bundle id $(plutil -extract CFBundleIdentifier raw "$APP/Contents/Info.plist")  commit $BUILD_ID"
    echo "dmg: $DMG"
    echo "dmg bytes: $(stat -f %z "$DMG")   sha256: $(sum "$DMG")"
    echo "app unpacked: $(du -sk "$APP" | cut -f1) KB"
    echo "macOS floor: $FLOOR (set by ${FLOOR_LINE#* })"
    echo "python: $("$RT/python/bin/python3.12" -I -c 'import sys; print(sys.version.split()[0])')   source: $PYHOME"
    echo "ffmpeg: $("$RT/app/vendor/ffmpeg/ffmpeg" -version | head -1)"
    echo "go: $(go version)"
    echo "wheels:"; sed -e 's/^#.*//' -e '/^$/d' "$REPO/packaging/standalone/$LOCK" | sed 's/^/  /'
    du -sk "$RT/python" "$RT/site-packages" "$RT/app" "$RT/app/vendor/ffmpeg" "$APP/Contents/MacOS" | sed 's/^/  KB /'
    codesign -dv --verbose=2 "$APP" 2>&1 | grep -E "Identifier|Authority|Signature|TeamIdentifier|flags" | sed 's/^/  /'
    [ "$LEAKS" = 1 ] && echo "LEAK SCAN: hits on the private line (see leakscan.txt): do not publish this build" || echo "leak scan clean"
    echo "selftest (signed app): $(tail -n 1 "$B/selftest-$P-app.txt")"
    echo "selftest (mounted dmg): $(tail -n 1 "$B/selftest-$P-dmg.txt")"
  } | tee "$D/BUILD-REPORT.txt"
}

case "$WHICH" in
  player) build_one player;;
  sync)   build_one sync;;
  all)    build_one player; build_one sync;;
esac
echo "$B" > "$OUTROOT/LAST"
echo "built: $B   (scratch kept: $SCRATCH)"
