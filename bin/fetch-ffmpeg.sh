#!/bin/bash
# Make sure the bundled ffmpeg + ffprobe (vendor/ffmpeg) are present and match the pinned SHA-256 in vendor/ffmpeg/MANIFEST.json.
# Present and matching: nothing is downloaded (no internet needed). Missing or different: downloaded from the pinned URL, zip checked, binary checked.
# Exit 0 = both verified, 1 = could not verify (the app then refuses to encode rather than fall back to a PATH ffmpeg).
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
V="$SRC/vendor/ffmpeg"
M="$V/MANIFEST.json"
[ -f "$M" ] || { echo "no manifest at $M"; exit 1; }
want() { /usr/bin/python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["files"][sys.argv[2]][sys.argv[3]])' "$M" "$1" "$2"; }
for f in ffmpeg ffprobe; do
  sha="$(want $f sha256)"
  if [ -f "$V/$f" ] && [ "$(/usr/bin/shasum -a 256 "$V/$f" | cut -d' ' -f1)" = "$sha" ]; then echo "$f ok"; continue; fi
  tmp="$(mktemp -d "${TMPDIR:-/tmp}/dit-ffmpeg.XXXXXX")"
  echo "$f: downloading $(want $f url)"
  /usr/bin/curl -fsSL -m 600 -o "$tmp/$f.zip" "$(want $f url)"
  [ "$(/usr/bin/shasum -a 256 "$tmp/$f.zip" | cut -d' ' -f1)" = "$(want $f zip_sha256)" ] || { echo "$f: zip checksum mismatch"; exit 1; }
  /usr/bin/unzip -o -q "$tmp/$f.zip" -d "$tmp/x"
  [ "$(/usr/bin/shasum -a 256 "$tmp/x/$f" | cut -d' ' -f1)" = "$sha" ] || { echo "$f: binary checksum mismatch"; exit 1; }
  /bin/cp "$tmp/x/$f" "$V/$f"; /bin/chmod 755 "$V/$f"
  echo "$f installed"
done
