#!/bin/bash
# Make sure the RAW decoders of the player (REDline for RED R3D, art-cmd for ARRIRAW) are installed and match the pinned SHA-256 in vendor/decoders/MANIFEST.json.
# No admin rights, no installer: the RED pkg is expanded with `pkgutil --expand-full` and its REDline + Qt frameworks copied (tools/relocate_redline.py rewrites the absolute Qt paths);
# ARRI's dmg is a plain folder. Present and matching: nothing is downloaded (works offline). Missing or different: downloaded from the pinned URL, download checked, result checked.
# Usage: fetch-decoders.sh [red|arri|all]   Exit 0 = every requested tool verified, 1 = something could not be verified (the app then reports "needs decoder", it never uses an unverified copy).
# Where: $DIT_DECODERS_DIR, else ~/Library/Application Support/2T5-DIT/decoders.   Offline copy for a second Mac: rsync -a that folder (the checksum is checked again on arrival by this script).
set -uo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
M="$SRC/vendor/decoders/MANIFEST.json"
D="${DIT_DECODERS_DIR:-$HOME/Library/Application Support/2T5-DIT/decoders}"
WHAT="${1:-all}"
[ -f "$M" ] || { echo "no manifest at $M"; exit 1; }
j() { /usr/bin/python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1]));
for k in sys.argv[2].split("."): d=d[k]
print(d)' "$M" "$1"; }
sha() { /usr/bin/shasum -a 256 "$1" 2>/dev/null | cut -d' ' -f1; }
# The older install location (~/.2t5-dit/vendor/decoders) is searched too, so a Mac that already holds verified decoders there downloads nothing and works offline (dit/decoders.py searches it as well).
LEGACY="$HOME/.2t5-dit/vendor/decoders"
ok() {
  local want d; want="$(j "files.$1.sha256" 2>/dev/null || true)"; [ -n "$want" ] || return 1
  for d in "$D" "$LEGACY"; do
    if [ -f "$d/$1" ] && [ "$(sha "$d/$1")" = "$want" ]; then return 0; fi
  done
  return 1
}
RC=0
fetch() {   # $1 = r3d | arri
  local tmp dl
  tmp="$(mktemp -d "${TMPDIR:-/tmp}/dit-decoders.XXXXXX")"
  dl="$tmp/download"
  echo "$1: downloading $(j downloads.$1.url)"
  /usr/bin/curl -fsSL -m 1800 -A "2T5-DIT/1.0" -o "$dl" "$(j downloads.$1.url)" || { echo "$1: download failed"; echo "left for you to delete: $tmp"; return 1; }
  [ "$(sha "$dl")" = "$(j downloads.$1.sha256)" ] || { echo "$1: download checksum mismatch"; echo "left for you to delete: $tmp"; return 1; }
  mkdir -p "$D"
  if [ "$1" = "r3d" ]; then
    /usr/sbin/pkgutil --expand-full "$dl" "$tmp/x" >/dev/null || { echo "r3d: pkg could not be expanded"; return 1; }
    local app="$tmp/x/REDCINE-X_PRO.pkg/Payload/REDCINE-X PRO.app/Contents/MacOS"
    [ -x "$app/REDline" ] || { echo "r3d: REDline not found in the pkg"; return 1; }
    mkdir -p "$D/redline.new/Frameworks"
    /bin/cp -R "$app/." "$D/redline.new/"
    /bin/rm -f "$D/redline.new/REDCINE-X PRO"
    /bin/cp -R "$tmp"/x/Support_Libs.pkg/Payload/Frameworks/Qt*.framework "$D/redline.new/Frameworks/"
    /usr/bin/python3 -I "$SRC/tools/relocate_redline.py" "$D/redline.new" || { echo "r3d: relocation failed"; return 1; }
    [ -d "$D/redline" ] && /bin/mv "$D/redline" "$D/redline.old-$(date +%Y%m%d-%H%M%S)"
    /bin/mv "$D/redline.new" "$D/redline"
  else
    mkdir -p "$tmp/mnt"
    /usr/bin/hdiutil attach -readonly -nobrowse -noautoopen -mountpoint "$tmp/mnt" "$dl" >/dev/null || { echo "arri: dmg could not be opened"; return 1; }
    mkdir -p "$D/art-cmd.new"
    /bin/cp -R "$tmp"/mnt/art-cmd_*/. "$D/art-cmd.new/"
    /usr/bin/hdiutil detach "$tmp/mnt" >/dev/null
    [ -d "$D/art-cmd" ] && /bin/mv "$D/art-cmd" "$D/art-cmd.old-$(date +%Y%m%d-%H%M%S)"
    /bin/mv "$D/art-cmd.new" "$D/art-cmd"
  fi
  echo "left for you to delete: $tmp   (expanded installer, safe to delete)"
}
check() {   # $1 = r3d | arri, $2 = file key
  if ok "$2"; then echo "$1 ok ($2)"; return 0; fi
  fetch "$1" || return 1
  if ok "$2"; then echo "$1 installed ($2)"; return 0; fi
  echo "$1: installed file does not match the pinned checksum ($2)"; return 1
}
[ "$WHAT" = "all" ] || [ "$WHAT" = "red" ] && { check r3d "redline/REDline" || RC=1; }
[ "$WHAT" = "all" ] || [ "$WHAT" = "arri" ] && { check arri "art-cmd/bin/art-cmd" || RC=1; }
exit $RC
