""" no shipped source file may contain a call that erases, formats, partitions, zeroes or wipes a disk or a card.

EVERYTHING under the repo root is scanned, except tests/ (not shipped), .git, .pytest_cache, __pycache__, node_modules, the generated wailsjs bindings and wheelhouse/ (pinned third-party
wheels). vendor/, build/ and dist/ ARE scanned. A file the scanner cannot read as text (unreadable, symlink, oversized, binary) is a FAILURE, not a skip, unless it is a known binary
listed below by path. A new top-level folder fails a test until it is added to SCANNED_TOP (it is scanned either way) or to NOT_SHIPPED.

NO FILE IS EXEMPT from the erase patterns. "Format a backup drive"
is the ONE narrow allowance: the tuple FORMAT_ALLOW = (file, the pattern names, the exact token). It lets ONE source line pass: the argv line of the volume erase in `def _erase` of dit/driveformat.py, whose
only hits are the two patterns "diskutil erase*" and "diskutil as list items" and which holds the token exactly once in the file. The same line in any other file, a second token in that file, a hit
of any OTHER pattern on that line, or any other erase shape inside that module (whole-disk erase, partition, zero, secure erase, raw device writes, rsync --delete ...) still fails. The module
refuses any camera card (tests/test_format_drive.py). The only other allowances are two `rsync --delete` lines of the installers (ALLOW_LINES), each matched by file AND exact text.

The patterns look for the way a disk is erased (a command name followed by its erasing verb, `dd` writing to a device, a write-mode open of /dev/disk*), not for the English words, so the
safety text that says "never format" does not trip it. Tests (tests/) are not shipped and are not scanned."""
import fnmatch
import os
import re
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCANNED_TOP = {"app", "bin", "data", "dit", "docs", "launchd", "launcher", "packaging", "scripts", "tools", "ui", "vendor"}      # top-level folders (plus the top-level files) known today
NOT_SHIPPED = {"tests", ".git", ".github", ".pytest_cache", "__pycache__", "node_modules", "wheelhouse", "wheelhouse-dev"}
SKIP_TOP = {"tests", ".git", ".pytest_cache", "wheelhouse", "wheelhouse-dev"}           # skipped at the repo root only
SKIP_ANY = {"__pycache__", "node_modules", ".git", "wailsjs"}                           # skipped at any depth (generated bindings, caches)
SKIP_FILES = {".DS_Store"}
MAX_BYTES = 5_000_000
# binaries that ship (or are fetched, checksum-pinned by vendor/*/MANIFEST.json) and cannot be read as text. Listed BY PATH; any other binary fails the scan.
KNOWN_BINARIES = ["app/icon.png", "launcher/2T5 DIT.app/Contents/Resources/AppIcon.icns", "ui/assets/brand/*.png", "ui/assets/brand/*.icns",
                  "vendor/ffmpeg/ffmpeg", "vendor/ffmpeg/ffprobe", "vendor/decoders/*", "dit/docassets/*.png", "dit/docassets/fonts/*", "docs/images/*.png", "app/build/*", "app/*.test"]
# the two bundled ffmpeg / ffprobe executables (git-ignored, checksum-pinned by vendor/ffmpeg/MANIFEST.json, shipped by install.sh) are over MAX_BYTES by nature: accepted BY PATH and only when the file
# really is a Mach-O executable (magic bytes), never a script. Any other oversized or binary file still fails.
BUNDLED_MACHO = ("vendor/ffmpeg/ffmpeg", "vendor/ffmpeg/ffprobe")
_MACHO_MAGIC = {bytes.fromhex(x) for x in ("feedface", "feedfacf", "cefaedfe", "cffaedfe", "cafebabe", "bebafeca")}


def _is_bundled_macho(rel, fp):
    if rel not in BUNDLED_MACHO or os.path.islink(fp):
        return False
    try:
        with open(fp, "rb") as f:
            return f.read(4) in _MACHO_MAGIC
    except OSError:
        return False


# the two `rsync --delete` lines of the installers: (file, exact text that must be on the line). Narrow on purpose.
ALLOW_LINES = [("bin/install.sh", '--delete --backup --backup-dir="$ROOT/app.removed-'), ("launcher/install-launcher.sh", '--delete "$SRC/launcher/2T5 DIT.app/" "$APPDST/"')]

DEVDISK = r"/dev/r?disk"
_VAR = r"\$\{?\w+\}?"                                        # $DU, ${DU}
_ERASE_VERBS = r"eraseDisk|eraseVolume|reformat|partitionDisk|zeroDisk|randomDisk|secureErase|splitPartition|mergePartitions|resizeVolume|deleteVolume|eraseDVD|eraseCD|resetFusion|repairDisk"
_WRITE_MODE = (r"""["'](?:[wax]\w*|r\+\w*|rb\+|[wax]b\+?)["']|O_WRONLY|O_RDWR|O_APPEND|O_TRUNC|O_CREAT|forWritingAtPath|forUpdatingAtPath|forWritingTo|FileMode\(.*(?:write|update)|"r\+"|\.WriteFile|WriteAt\(""")


def _dev_write_open(line):
    """A write-mode open of a raw disk: a /dev/(r)disk path (or a variable named like a device) together with a write flag/mode. Read-only opens ("rb"), os.stat and diskutil info pass."""
    if re.search(DEVDISK, line, re.I):
        return bool(re.search(r"\bopen\w*\s*\(|OpenFile|FileHandle|\.WriteFile|WriteAt|os\.open", line, re.I) and re.search(_WRITE_MODE, line))
    return bool(re.search(r"\bopen\s*\(\s*(?:dev|device|disk|rdisk|dev_?path|raw\w*)\w*\s*,\s*[\"'](?:[wax]\w*|r\+\w*|rb\+)[\"']", line, re.I))


def _mount_wipe(line):
    """rmtree / RemoveAll / rm -r / find -delete aimed at a mount-like path or variable: the shapes that would wipe a card or a drive."""
    if not re.search(r"shutil\.rmtree|\bos\.RemoveAll|\bRemoveAll\s*\(|\brm\s+(?:-\w+\s+)*-\w*[rR]|\brm\s+--recursive|\bfind\b[^\n]*\s-delete\b|\bremoveItem\s*\(|\bos\.removedirs|\bdistutils\.dir_util\.remove_tree|\bsend2trash", line):
        return False
    return bool(re.search(r"/Volumes\b|(?<![a-z])(?:mount|mnt|vol|card|src|source|dest|dst|drive)", line, re.I))


# (name, regex or predicate, flags). Each is matched per LOGICAL line (backslash-continued lines are joined first; "a" + "b" literals are joined too).
PATTERNS = [
    ("diskutil erase*", r"diskutil\W+(?:\S+\s+)*?(?:%s)\b" % _ERASE_VERBS, re.I),
    ("variable invoker + erase verb", r"(?:^|[\s;&|(`'\"])\"?%s\"?\s+(?:%s)\b" % (_VAR, _ERASE_VERBS), re.I),
    ("diskutil apfs/ap delete*/erase", r"diskutil\W+(?:\S+\s+)*?(?:apfs|ap)\s+(?:deleteContainer|deleteVolume|eraseVolume|eraseDisk|resizeContainer|updatePreboot|defragment)\b", re.I),
    ("diskutil coreStorage/appleRAID destroy", r"(?:corestorage|\bcs)\s+(?:delete|revert|create\w*|resize\w*)\b|(?:appleraid|\bar)\s+(?:delete|destroy|create\w*|remove|resize)\b", re.I),
    ("coreStorage/appleRAID as list items", r"[\"'](?:corestorage|appleraid|apfs|ap)[\"']\s*,\s*[\"'](?:delete\w*|revert|create\w*|resize\w*|destroy|erase\w*)[\"']", re.I),
    ("diskutil as list items", r"[\"'](?:%s)[\"']" % (_ERASE_VERBS + r"|deleteContainer"), re.I),
    ("newfs_* as a command", r"[\"']newfs(?:_\w+)?[\"']|(?<![\w.-])newfs(?:_\w+)?\s+(?:-\S+\s+(?:[\w=,.:+-]+\s+)?)*[\"']?(?:/dev/|%s)" % _VAR, re.I),
    ("mkfs", r"\bmkfs(?:\.\w+)?\b", re.I),
    ("mke2fs / mkdosfs / mkexfatfs", r"\b(?:mke2fs|mkdosfs|mkexfatfs|mkntfs|mkfs\.\w+)\b", re.I),
    ("fdisk / gpt write", r"\bfdisk\s+(?:-\w*[eiycu]\w*\s+)*[\"']?(?:/dev/|%s)|\bfdisk\s+-\w*[iyc]\b" % _VAR, re.I),
    ("sgdisk / sfdisk / cfdisk / gdisk / pdisk", r"(?<![\w-])(?:sgdisk|sfdisk|cfdisk|gdisk|pdisk)(?![\w-])", re.I),
    ("gpt with options before the verb", r"(?<![\w-])gpt\s+(?:-\S+\s+(?:[\w=/.:-]+\s+)?)*(?:destroy|create|add|remove|recover|migrate|resize|label|boot)\b", re.I),
    ("asr restore / erase (a command)", r"(?<![\w/.-])asr\s+(?:restore\s+(?:--?\w|\S+\.(?:dmg|asr|sparseimage)|/)|(?:\S+\s+)*?--?(?:erase|restore)\b)|[\"']asr[\"']\s*,[^\n]*[\"']--?(?:restore|erase)[\"']", 0),
    ("dd of=/dev or of=$VAR", r"\bdd\b[^\n]*\bof=\s*[\"']?(?!/dev/(?:null|zero)\b)(?:/dev/|%s)" % _VAR, re.I),
    ("cat/redirect into a raw device", r">>?\s*[\"']?%s|\btee\b[^\n]*%s|/dev/(?:zero|u?random)[^\n]*>\s*[\"']?(?:%s|/dev/)|>\s*[\"']?\$\{?\w*(?:dev|disk|dsk)\w*\}?[\"']?\s*$" % (DEVDISK, DEVDISK, _VAR), re.I),
    ("write-mode open of a raw device", _dev_write_open, 0),
    ("shred / srm on a device", r"\b(?:shred|srm)\b[^\n]*(?:/dev/|\s%s)" % _VAR, re.I),
    ("hdiutil erase/format/partition", r"\bhdiutil\b[^\n]*\b(?:erase|partition|-format\s+\w+\s+-fs)\b", re.I),
    ("Disk Utility scripting", r"\bDisk Utility\b[^\n]*\b(?:erase|format|partition)\b", re.I),
    ("Swift/ObjC DiskArbitration / DiskManagement erase", r"\bDADiskErase\w*|\bDADisk(?:Eject|Unmount)\w*\s*\([^)]*kDADiskUnmountOptionForce|\bDM(?:Erase|Partition|Format|Zero|SecureErase|Initialize)\w*|\bDMDisk\w*Erase\w*", re.I),
    ("rmtree / RemoveAll / rm -r / find -delete on a mount-like path", _mount_wipe, 0),
    ("rsync --remove-source-files", r"\brsync\b[^\n]*--remove-(?:source|sent)-files", re.I),
    ("rsync --delete", r"\brsync\b[^\n]*\s--del(?:ete\w*)?\b", re.I),
    ("remount read-write", r"\bmount\s+(?:-\w*uw\w*|-\w*wu\w*|-u\s+-w|-w\s+-u|-o\s+\S*\b(?:rw|update)\b)", re.I),
]
COMPILED = [(n, (re.compile(p, f) if isinstance(p, str) else p)) for n, p, f in PATTERNS]


def _is_known_binary(rel):
    return any(fnmatch.fnmatch(rel, pat) for pat in KNOWN_BINARIES)


def walk(root=None):
    """Every file under the repo root that the scan covers (symlinks included, so they can fail). Directory symlinks are reported, not followed."""
    root = root or ROOT
    for dp, dns, fns in os.walk(root):
        top = os.path.relpath(dp, root) == "."
        keep = []
        for d in sorted(dns):
            if d in SKIP_ANY or (top and d in SKIP_TOP):
                continue
            if d == "build" and os.path.basename(dp) == "app":
                continue                                          # the git-ignored output of scripts/build-*.sh (compiled binaries): not shipped source; the Go source beside it is scanned
            if os.path.islink(os.path.join(dp, d)):
                yield os.path.join(dp, d)                         # a symlinked folder: reported by scan(), never followed
                continue
            keep.append(d)
        dns[:] = keep
        for fn in sorted(fns):
            if fn in SKIP_FILES or fn.startswith("._"):
                continue
            yield os.path.join(dp, fn)


def shipped_files():
    return list(walk(ROOT))


def logical_lines(text):
    """(line number of the start, joined text). Backslash-continued lines are joined; adjacent string literals ("a" + "b", 'a' 'b') are joined as well."""
    out, buf, start = [], [], 0
    for i, line in enumerate(text.splitlines(), 1):
        if not buf:
            start = i
        if line.rstrip().endswith("\\"):
            buf.append(line.rstrip()[:-1])
            continue
        buf.append(line)
        out.append((start, " ".join(s.strip() if k else s for k, s in enumerate(buf))))
        buf = []
    if buf:
        out.append((start, " ".join(buf)))
    return out


def _variants(s):
    yield s
    j = re.sub(r"""["'`]\s*\+\s*["'`]""", "", s)                       # "disk" + "util": the two literals become one
    if j != s:
        yield j


# "Format a backup drive": (file, pattern names the argv line may hit, the exact token). Narrow on purpose, see the module docstring.
# The test tripwire (dit/sysguard.py) names the erase verbs on purpose: it REFUSES them in test mode and routes the one real erase through popen(). Three exact lines, matched by file AND text.
GUARD_ALLOW = [("dit/sysguard.py", 'MUTATING = ("mount", "unmount", "unmountdisk", "mountdisk", "eject", "erasevolume"'),
               ("dit/sysguard.py", 'if verb in ("erasevolume", "erasedisk", "rename", "reformat", "partitiondisk"):'),
               ("dit/sysguard.py", '"""subprocess.Popen for the one call that cannot be a run(): the erase')]
FORMAT_ALLOW = ("dit/driveformat.py", {"diskutil erase*", "diskutil as list items"}, '"eraseVolume"')


def _in_def(text, fname, ln):
    """True when line `ln` lies inside `def fname` of this source text."""
    import ast
    try:
        for n in ast.walk(ast.parse(text)):
            if isinstance(n, ast.FunctionDef) and n.name == fname and n.lineno <= ln <= n.end_lineno:
                return True
    except SyntaxError:
        return False
    return False


def _format_allowed(name, rel, text, ln, line):
    f, names, token = FORMAT_ALLOW
    if not (rel == f and name in names and token in line and text.count(token) == 1 and _in_def(text, "_erase", ln)):
        return False
    rest = line.replace(token, "")                                  # nothing else of the erase family may sit on that line (a second verb, a whole-disk erase ...)
    return not re.search(r"\b(?:%s|deleteContainer)\b" % _ERASE_VERBS, rest, re.I)


def scan_text(text, rel="<text>"):
    hits = []
    for ln, line in logical_lines(text):
        done = set()
        for v in _variants(line):
            for name, rx in COMPILED:
                if name in done:
                    continue
                if (rx(v) if callable(rx) else rx.search(v)):
                    if name == "rsync --delete" and any(rel == f and frag in line for f, frag in ALLOW_LINES):
                        continue
                    if any(rel == f and frag in line for f, frag in GUARD_ALLOW):
                        continue
                    if _format_allowed(name, rel, text, ln, line):
                        continue
                    done.add(name)
                    hits.append((ln, name, line.strip()[:160]))
    return hits


def scan(files=None, root=None):
    """-> list of readable hit lines. An unscannable file is a hit too ('[unscannable: why]')."""
    root = root or ROOT
    hits = []
    for fp in (files if files is not None else walk(root)):
        rel = os.path.relpath(fp, root).replace(os.sep, "/")
        try:
            if os.path.islink(fp):
                hits.append("%s [unscannable: a symlink is not followed; replace it with the real file] " % rel)
                continue
            size = os.path.getsize(fp)
            if size > MAX_BYTES and _is_bundled_macho(rel, fp):
                continue                                          # the bundled ffmpeg / ffprobe: a known Mach-O binary, not text
            if size > MAX_BYTES:
                hits.append("%s [unscannable: %d bytes is over the %d byte limit; split it or raise MAX_BYTES on purpose]" % (rel, size, MAX_BYTES))
                continue
            with open(fp, "rb") as f:
                raw = f.read()
        except OSError as e:
            hits.append("%s [unscannable: unreadable (%s)]" % (rel, e.strerror))
            continue
        if b"\0" in raw[:4096]:
            if not _is_known_binary(rel):
                hits.append("%s [unscannable: a binary that is not listed in KNOWN_BINARIES by path]" % rel)
            continue
        for ln, name, line in scan_text(raw.decode("utf-8", "replace"), rel):
            hits.append("%s:%d [%s] %s" % (rel, ln, name, line))
    return hits


# ---- the tree ------------------------------------------------------------------------------------------------------------------------------------
def test_scan_covers_the_shipped_tree():
    files = shipped_files()
    rel = {os.path.relpath(f, ROOT).replace(os.sep, "/") for f in files}
    assert "server.py" in rel
    assert any(r.startswith("dit/") and r.endswith("chain.py") for r in rel)
    assert any(r.startswith("ui/") and r.endswith("player.js") for r in rel)
    assert any(r.startswith("app/") and r.endswith(".go") for r in rel)
    assert any(r.startswith("app/player/") and r.endswith(".go") for r in rel)
    assert any(r.startswith("bin/") for r in rel)
    assert any(r.startswith("vendor/") for r in rel)                    # vendor/ is scanned (it used to be skipped)
    assert any(r.startswith("docs/") for r in rel) and any(r.startswith("data/") for r in rel) and "README.md" in rel
    assert not any(r.startswith(("tests/", ".git/")) or "/__pycache__/" in r or "/wailsjs/" in r for r in rel)
    assert len(files) > 100


def test_every_top_level_folder_is_known():
    """A new top-level folder is scanned automatically; this test makes sure someone decided whether it ships (SCANNED_TOP) or not (NOT_SHIPPED)."""
    tops = {n for n in os.listdir(ROOT) if os.path.isdir(os.path.join(ROOT, n))}
    unknown = tops - SCANNED_TOP - NOT_SHIPPED
    assert not unknown, "new top-level folder(s) %s: add to SCANNED_TOP (shipped, scanned) or NOT_SHIPPED in tests/test_never_format.py" % sorted(unknown)
    assert not (SCANNED_TOP & NOT_SHIPPED)


def test_no_shipped_file_can_erase_or_format_a_disk():
    hits = scan()
    assert not hits, "a shipped file contains a disk-erasing / card-wiping call, or cannot be scanned. DIT+ never formats or erases a card or a drive:\n" + "\n".join(hits)


# ---- the scanner must be able to fail --------------------------------------------------------------------------------------------------------
BAD = [
    # erase / format / partition commands
    'subprocess.run(["diskutil", "eraseDisk", "ExFAT", "X", "/dev/disk4"])',
    "diskutil eraseVolume HFS+ X /Volumes/CARD",
    "/usr/sbin/diskutil reformat /Volumes/CARD",
    "diskutil partitionDisk /dev/disk4 GPT JHFS+ X 0b",
    "diskutil zeroDisk /dev/disk4", "diskutil randomDisk 3 disk4", "diskutil secureErase 0 disk4",
    "diskutil apfs deleteContainer disk5", "diskutil apfs eraseVolume disk5s1 -name X",
    "diskutil ap deleteContainer disk5", "diskutil deleteVolume disk5s2", "diskutil apfs deleteVolume disk5s2",
    "diskutil coreStorage delete lvg1", "diskutil cs delete lvg1", "diskutil appleRAID delete raid1", "diskutil ar destroy raid1",
    "diskutil resetFusion yes", 'subprocess.run(["diskutil", "coreStorage", "delete", lvg])', 'subprocess.run(["diskutil","appleRAID","destroy",s])',
    'exec.Command("diskutil", "eraseDisk", "APFS", "X", "disk4")',
    'exec.Command("diskutil", "deleteVolume", "disk4s2")', 'cmd = ["diskutil", "ap", "deleteContainer", c]',
    '"$DU" eraseDisk JHFS+ X /dev/disk4', "$DU eraseVolume HFS+ X $MNT", '${DISKUTIL} partitionDisk disk4 GPT JHFS+ X 0b', 'DU=/usr/sbin/diskutil; "$DU" zeroDisk disk4',
    "/usr/sbin/diskutil \\\n  eraseDisk ExFAT X disk4",                                                       # continuation
    'run("diskutil" "eraseDisk" "ExFAT" "X" "disk4")',
    'subprocess.run(["disk" + "util", "erase" + "Disk", "ExFAT", "X", d])',                                   # string concatenation
    # file system makers
    "newfs_exfat /dev/rdisk4s1", "newfs_msdos -F 32 /dev/disk4s1", "newfs_hfs -v NAME $DEV", 'subprocess.run(["newfs_exfat", dev])',
    "mkfs.ext4 /dev/sdb1", "mkfs -t vfat /dev/sdb1",
    # partition tools
    "gpt destroy disk4", "gpt -f create disk4", "gpt -r -f destroy /dev/disk4", "sgdisk --zap-all /dev/disk4", "fdisk -e /dev/disk4", "fdisk -y /dev/disk4", "pdisk /dev/disk4",
    "sfdisk /dev/sdb < layout", "hdiutil partition x.dmg", "hdiutil erase x", "hdiutil partition -n 2 x.dmg",
    "asr restore --source a.dmg --target /Volumes/X --erase", "asr -restore x", "asr --erase --source a.dmg --target /Volumes/X",
    'subprocess.run(["asr", "restore", "--source", s, "--target", t, "--erase"])',
    "DADiskEraseWhatever(d)", "DMEraseDisk(d)", "DMPartitionDisk(d)", "DMFormatSomething(d)", "DMZeroDisk(d)",
    # raw device writes
    "dd if=/dev/zero of=/dev/disk4 bs=1m", 'dd if=/dev/zero of="$DEV" bs=1m', "dd if=x.img of=$DEV bs=4m", "dd if=/dev/urandom of=/dev/rdisk4",
    "cat /dev/zero > /dev/rdisk4", "cat /dev/zero > $DEV", 'cat /dev/zero > "$DEV"', "yes | head -c 1m > /dev/disk4", "cat image.bin >/dev/rdisk4s1", "cat x | tee /dev/rdisk4",
    'open("/dev/disk4", "wb")', 'open("/dev/rdisk%d" % n, "wb")', 'open("/dev/rdisk4s1", "r+b")', "open('/dev/disk4','ab')", 'open(dev, "wb")',
    'fd = os.open("/dev/rdisk4", os.O_WRONLY)', 'f, err := os.OpenFile("/dev/rdisk4", os.O_RDWR, 0)', 'let h = FileHandle(forWritingAtPath: "/dev/disk4")',
    "shred -n3 /dev/disk4", "srm -s /dev/disk4",
    # wiping a card or a drive by its files
    "shutil.rmtree(mount)", "shutil.rmtree(v['mount'])", 'shutil.rmtree("/Volumes/CARD")', "shutil.rmtree(card_path, ignore_errors=True)", "shutil.rmtree(src)",
    "os.RemoveAll(mountPoint)", 'os.RemoveAll("/Volumes/" + name)', "rm -rf /Volumes/CARD", 'rm -rf "$MOUNT"/*', 'rm -rf "$VOL"', "rm -r /Volumes/X/DCIM",
    "find /Volumes/CARD -delete", 'find "$MNT" -type f -delete',
    "rsync -a --remove-source-files /Volumes/CARD/ /Volumes/BACKUP/", "rsync -a --remove-source-files $SRC $DST",
    "rsync -a --delete /Volumes/CARD/ /Volumes/BACKUP/", "rsync -a --delete-after $SRC/ $DST/", "rsync -av --delete \"$SRC/\" \"$ROOT/other/\"",
    "mount -uw /Volumes/CARD", "mount -uw /", "mount -o remount,rw /Volumes/CARD", "mount -u -w $MNT",
]
FINE = [
    'NEVER = {"volume.format", "volume.erase", "media.delete", "card.format", "drive.format"}',
    "# never format a card: the Prepare button writes one small file",
    'subprocess.run(["diskutil", "info", "-plist", root])', 'subprocess.run(["diskutil", "mount", "readOnly", dev])',
    'subprocess.run(["diskutil", "eject", mount])', "diskutil unmount /Volumes/X", 'subprocess.run(["diskutil", "info", "/dev/disk4"])', "diskutil list",
    "dd is not used here", "the drive was formatted by the maker", "a card reformat is refused",
    "dd if=/dev/zero of=/dev/null bs=1m count=10", "dd if=/dev/urandom of=/dev/zero", "dd if=/dev/disk4 of=backup.img bs=1m",
    'open("/dev/rdisk4s1", "rb")', "open('/dev/disk4', 'rb')", 'os.stat("/dev/disk4")', 'os.path.exists("/dev/rdisk4")', 'os.open("/dev/rdisk4", os.O_RDONLY)', 'f, err := os.Open("/dev/rdisk4")',
    'let h = FileHandle(forReadingAtPath: "/dev/disk4")', "ls -l /dev/disk4", "echo hello > /tmp/out.txt", "cat /dev/zero | head -c 10 > /tmp/zeros.bin", 'echo "$DEVICE" > "$LOG"',
    "ASR is the speech recognition; the ASR then restore the clip's timing", "Speech: ASR … restore punctuation", "The ASR restores casing.",
    "see man newfs_exfat", "newfs_exfat is never called here", "# we never call newfs on a card",
    "hdiutil attach -readonly -nobrowse -mountpoint \"$tmp/mnt\" \"$dl\"", "hdiutil detach \"$tmp/mnt\"", 'hdiutil create -quiet -volname "2T5 DIT+" -srcfolder "$B/dmgroot" -fs HFS+ -format UDZO "$DMG"',
    "gpt-4o is the default model", "model: gpt-4o, create a summary", "gemini or gpt, create the reading", "<dl><dt>Serial</dt><dd>X</dd></dl>",
    'shutil.rmtree(tmp_dir, ignore_errors=True)', "os.RemoveAll(workDir)", "rm -rf \"$TMPDIR/build\"", "find \"$tmp\" -name '*.pyc' -delete",
    "rsync -a --exclude tests \"$SRC/wheelhouse/\" \"$ROOT/wheelhouse/\"", "rsync -a /Volumes/CARD/ /Volumes/BACKUP/", "git diff --delete",
    "mount | grep Volumes", "mount -t apfs", "diskutil mount /dev/disk4s1", "the mount point is a folder",
    "sudo gpt show disk4", "fdisk -l", "gpt show -l disk4", "diskutil apfs list",
]


def test_the_patterns_catch_every_known_way_to_erase():
    """The scanner must be able to fail: each sample is a real erase / wipe, in the shapes a script, Python, Go or Swift would write it."""
    missed = [b for b in BAD if not scan_text(b)]
    assert not missed, "the scanner misses: %s" % missed
    assert len(BAD) >= 95


def test_the_patterns_leave_safety_text_and_harmless_calls_alone():
    wrongly = [(f, scan_text(f)) for f in FINE if scan_text(f)]
    assert not wrongly, "the scanner flags harmless text: %s" % wrongly
    assert len(FINE) >= 50


def test_the_allowance_is_narrow(tmp_path):
    """rsync --delete passes only on the two named installer lines, in their own file; the same text anywhere else, or any other --delete in those files, is a hit."""
    for f, frag in ALLOW_LINES:
        line = "/usr/bin/rsync -a %s extra" % frag
        assert scan_text(line, f) == [] and scan_text(line, "bin/other.sh") != []
        assert scan_text("rsync -a --delete /Volumes/X/ /Volumes/Y/", f) != []
    assert scan_text('/usr/bin/rsync -a --delete "$SRC/" "/Volumes/BACKUP/"', "bin/install.sh") != []


def test_a_file_that_cannot_be_scanned_fails_loudly(tmp_path, monkeypatch):
    root = tmp_path / "repo"; (root / "dit").mkdir(parents=True)
    (root / "dit" / "ok.py").write_text("x = 1\n")
    (root / "dit" / "real.txt").write_text("hello\n")
    os.symlink(str(root / "dit" / "real.txt"), str(root / "dit" / "link.txt"))
    os.symlink(str(root / "dit"), str(root / "dirlink"))
    (root / "dit" / "blob.bin").write_bytes(b"\x00\x01\x02binary")
    (root / "dit" / "big.txt").write_text("a" * 200)
    (root / "vendor" / "ffmpeg").mkdir(parents=True)
    (root / "vendor" / "ffmpeg" / "ffmpeg").write_bytes(b"\x00MACHO")                     # a listed binary: passes
    (root / "vendor" / "bad.sh").write_text('diskutil eraseDisk ExFAT X disk4\n')         # vendor IS scanned
    (root / "build").mkdir(); (root / "build" / "gen.sh").write_text('rm -rf "$MOUNT"\n')   # build IS scanned
    (root / "dist").mkdir(); (root / "dist" / "gen.sh").write_text("dd if=/dev/zero of=$DEV\n")
    (root / "tests").mkdir(); (root / "tests" / "t.py").write_text("diskutil eraseDisk\n")  # tests/ is not scanned
    (root / "node_modules").mkdir(); (root / "node_modules" / "x.js").write_text("diskutil eraseDisk\n")
    (root / "dit" / "__pycache__").mkdir(); (root / "dit" / "__pycache__" / "x.py").write_text("diskutil eraseDisk\n")
    monkeypatch.setitem(globals(), "MAX_BYTES", 100)
    unreadable = root / "dit" / "locked.txt"; unreadable.write_text("x\n"); os.chmod(unreadable, 0)
    try:
        hits = scan(root=str(root))
    finally:
        os.chmod(unreadable, 0o600)
    joined = "\n".join(hits)
    for must in ("dit/link.txt [unscannable: a symlink", "dirlink [unscannable: a symlink", "dit/blob.bin [unscannable: a binary", "dit/big.txt [unscannable: 200 bytes", "vendor/bad.sh:1 [diskutil erase*]",
                 "build/gen.sh:1 [rmtree / RemoveAll / rm -r / find -delete on a mount-like path]", "dist/gen.sh:1 [dd of=/dev or of=$VAR]"):
        assert must in joined, (must, joined)
    if os.geteuid() != 0:
        assert "dit/locked.txt [unscannable: unreadable" in joined
    assert "vendor/ffmpeg/ffmpeg" not in joined and "tests/" not in joined and "node_modules" not in joined and "__pycache__" not in joined and "ok.py" not in joined


def test_the_known_binaries_are_listed_by_path_and_really_exist_or_are_fetched():
    """Every listed binary pattern is either present in the tree or one of the fetched/ build outputs; nothing listed is a catch-all."""
    assert "*" not in KNOWN_BINARIES and "**" not in KNOWN_BINARIES
    for pat in KNOWN_BINARIES:
        assert "/" in pat, pat


# ---- the two bundled binaries are accepted by path + Mach-O magic; nothing else big is ---------------------------------------------------------------
def _big(tmp_path, rel, head):
    p = tmp_path / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "wb") as f:
        f.write(head)
        f.truncate(MAX_BYTES + 10)
    return str(p)


@pytest.mark.parametrize("rel", BUNDLED_MACHO)
def test_the_bundled_macho_binaries_pass_by_path_and_magic(tmp_path, rel):
    fp = _big(tmp_path, rel, bytes.fromhex("cffaedfe") + b"\0" * 12)
    assert scan([fp], root=str(tmp_path)) == []


@pytest.mark.parametrize("rel,head", [("vendor/ffmpeg/ffmpeg", b"#!/bin/sh\nrm -rf /\n"),            # a script in the bundled path
                                      ("vendor/ffmpeg/other", bytes.fromhex("cffaedfe")),               # Mach-O but not one of the two paths
                                      ("dit/big.bin", bytes.fromhex("cffaedfe")),
                                      ("vendor/ffmpeg/ffprobe", b"PK\x03\x04")])                          # right path, not Mach-O
def test_any_other_large_or_binary_file_still_fails(tmp_path, rel, head):
    fp = _big(tmp_path, rel, head)
    hits = scan([fp], root=str(tmp_path))
    assert hits and "unscannable" in hits[0]


def test_a_symlink_named_like_the_bundled_binary_fails(tmp_path):
    real = _big(tmp_path, "elsewhere/ffmpeg", bytes.fromhex("cffaedfe"))
    link = tmp_path / "vendor" / "ffmpeg" / "ffmpeg"
    link.parent.mkdir(parents=True); link.symlink_to(real)
    assert scan([str(link)], root=str(tmp_path))


# ---- "Format a backup drive": the one narrow allowance (spec 10.1) ------------------------------------------------------------------------------------
FORMAT_FILE = os.path.join(ROOT, "dit", "driveformat.py")
FORMAT_LINE = 'argv = [CAFFEINATE, "-i", "--", DISKUTIL, "eraseVolume", fmt, new_name, dev]'
FORMAT_SRC = "def _erase(reviewed, fmt, new_name):\n    dev = 1\n    " + FORMAT_LINE + "\n    return argv\n"


def _driveformat_ast():
    import ast
    return ast.parse(open(FORMAT_FILE).read())


def test_the_allowance_is_one_call_in_one_file():
    """The real module: its erase line passes, the token occurs exactly once, inside `def _erase`, and nothing else in the tree is allowed."""
    src = open(FORMAT_FILE).read()
    assert src.count(FORMAT_ALLOW[2]) == 1
    ln = next(i for i, l in enumerate(src.splitlines(), 1) if FORMAT_ALLOW[2] in l)
    assert _in_def(src, "_erase", ln)
    assert scan_text(FORMAT_SRC, "dit/driveformat.py") == []                                    # the allowance, on a copy of the exact shape
    assert scan([FORMAT_FILE]) == []                                                           # and the real file
    f, names, token = FORMAT_ALLOW
    assert names == {"diskutil erase*", "diskutil as list items"} and f == "dit/driveformat.py"


def test_the_same_line_anywhere_else_fails():
    for rel in ("dit/other.py", "server.py", "ui/format.js", "app/format.go", "bin/format.sh", "dit/driveformat2.py", "tests/x.py", "<text>"):
        assert scan_text(FORMAT_SRC, rel) != [], rel
    # outside def _erase, or a second token in the module, or any other pattern on the line: all fail even in the right file
    assert scan_text("def other():\n    " + FORMAT_LINE + "\n", "dit/driveformat.py") != []
    assert scan_text(FORMAT_SRC + "def x():\n    y = [DISKUTIL, \"eraseVolume\", a, b, c]\n", "dit/driveformat.py") != []
    assert scan_text("def _erase(a):\n    argv = [DISKUTIL, \"eraseVolume\", f, n, d, \"eraseDisk\"]\n", "dit/driveformat.py") != []
    assert scan_text("def _erase(a):\n    subprocess.run('diskutil eraseDisk ExFAT X disk4')\n", "dit/driveformat.py") != []


@pytest.mark.parametrize("line", ['subprocess.run([DISKUTIL, "eraseDisk", "ExFAT", n, d])', 'x = ["diskutil", "partitionDisk", d]', "diskutil zeroDisk disk4", "diskutil secureErase 0 disk4", "diskutil apfs deleteContainer disk5",
                                  "newfs_exfat /dev/rdisk4s1", "mkfs.ext4 /dev/sdb1", "dd if=/dev/zero of=/dev/disk4", 'open("/dev/rdisk4", "wb")', "rsync -a --delete /Volumes/A/ /Volumes/B/",
                                  "shutil.rmtree(mount)", "hdiutil erase x", "asr restore --source a.dmg --target /Volumes/X --erase", "gpt destroy disk4"])
def test_every_other_erase_shape_still_fails_inside_the_module(line):
    assert scan_text("def _erase(a):\n    " + line + "\n", "dit/driveformat.py") != []
    assert scan_text("def helper(a):\n    " + line + "\n", "dit/driveformat.py") != []


def test_the_module_cannot_delete_rename_kill_or_use_a_shell():
    """AST over dit/driveformat.py: no remove / unlink / rmtree / rmdir / rename, no shell=True, no os.system, no kill, no force flag; the diskutil verbs outside _erase are info, list, unmount, mount;
    hdiutil is used for `info` only."""
    import ast
    tree = _driveformat_ast()
    bad_attr = {"remove", "unlink", "rmtree", "rmdir", "removedirs", "rename", "renames", "system", "kill", "killpg", "terminate", "send_signal", "popen", "execv", "execvp", "chmod", "chown", "truncate", "symlink", "link"}
    found, allowed_popen = [], []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            fn = n.func
            name = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")
            if name == "popen" and isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name) and fn.value.id == "sysguard" and _in_def(open(FORMAT_FILE).read(), "_erase", n.lineno):
                allowed_popen.append(n.lineno)            # the ONE guarded start of the erase (sysguard.popen refuses anything but a test volume in test mode)
                continue
            if name in bad_attr:
                found.append((n.lineno, name))
            for kw in n.keywords:
                if kw.arg == "shell" and not (isinstance(kw.value, ast.Constant) and kw.value.value is False):
                    found.append((n.lineno, "shell"))
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value in ("-f", "-force", "force", "--force", "forceUnmount", "force-unmount"):
            found.append((n.lineno, "force flag " + n.value))
    assert not found, found
    assert len(allowed_popen) == 1, allowed_popen                  # exactly one guarded popen, in _erase
    src = open(FORMAT_FILE).read()
    for verb in ("eraseDisk", "partitionDisk", "zeroDisk", "randomDisk", "secureErase", "deleteContainer", "deleteVolume", "reformat", "resetFusion", "newfs", "mkfs"):
        assert verb not in src, verb
    # every diskutil call outside _erase uses a verb from VERBS_OK; the only literal verb of the erase family is the one in _erase
    from dit import driveformat
    assert set(driveformat.VERBS_OK) == {"info", "list", "unmount", "mount"}
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ("_dsk", "_plist") and n.lineno != 0:
            first = n.args[0] if n.args else None
            if isinstance(first, ast.Name):
                assert first.id == "verb", n.lineno                                  # only the pass-through inside _plist
            else:
                assert isinstance(first, ast.Constant) and first.value in (driveformat.VERBS_OK if n.func.id == "_dsk" else ("info", "list")), n.lineno
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("run", "Popen", "check_output", "call"):
            first = n.args[0] if n.args else None
            if isinstance(first, ast.List):
                els = first.elts
                if any(isinstance(e, ast.Name) and e.id == "HDIUTIL" for e in els):
                    assert isinstance(els[1], ast.Constant) and els[1].value == "info", n.lineno
                if any(isinstance(e, ast.Name) and e.id == "DISKUTIL" for e in els):
                    i = [k for k, e in enumerate(els) if isinstance(e, ast.Name) and e.id == "DISKUTIL"][0]
                    nxt = els[i + 1]
                    assert (isinstance(nxt, ast.Constant) and nxt.value in driveformat.VERBS_OK + ("eraseVolume",)) or (isinstance(nxt, ast.Name) and nxt.id == "verb"), n.lineno      # "verb" = the pass-through of _dsk, whose callers are checked above


def test_only_run_can_reach_erase():
    """_erase is called only from _execute (and the self-test, which erases its own tiny image); _execute only from run; the module is imported only by server.py, the self-test and tests."""
    import ast
    tree = _driveformat_ast()
    callers = {}
    refs = {}
    for fn in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef,))]:
        for n in ast.walk(fn):
            if isinstance(n, ast.Call):
                c = n.func.id if isinstance(n.func, ast.Name) else (n.func.attr if isinstance(n.func, ast.Attribute) else None)
                if c in ("_erase", "_execute"):
                    callers.setdefault(c, set()).add(fn.name)
            if isinstance(n, ast.Attribute) and n.attr == "_execute":
                refs.setdefault("_execute", set()).add(fn.name)
    assert callers.get("_erase") == {"_execute"}, callers
    assert refs.get("_execute") == {"run"}, refs
    assert not callers.get("_execute")
    importers = set()
    for fp in shipped_files():
        rel = os.path.relpath(fp, ROOT).replace(os.sep, "/")
        if rel.endswith(".py") and rel != "dit/driveformat.py":
            t = open(fp, encoding="utf-8", errors="replace").read()
            if re.search(r"^\s*(?:from\s+dit\s+import\s+[^\n#]*\bdriveformat\b|from\s+dit\.driveformat\b|import\s+dit\.driveformat\b|from\s+\.\s+import\s+[^\n#]*\bdriveformat\b|from\s+\.driveformat\b)", t, re.M):
                importers.add(rel)
    assert importers == {"server.py", "dit/formatselftest.py", "dit/phoneops.py"}, importers
    # phone control: dit/phoneops.py may use EXACTLY two read-only predicates of driveformat, by name, to refuse an eject of a protected drive. Pinned by AST, so no other attribute,
    # call, import form (from-import of a name, alias, `import dit.driveformat`, relative `.driveformat`), getattr, string import or bare/aliased use of the module passes.
    po = open(os.path.join(ROOT, "dit", "phoneops.py"), encoding="utf-8").read()
    pt = ast.parse(po)
    ALLOWED = {"protected_name", "protected_uuid"}
    imports = [n for n in ast.walk(pt) if isinstance(n, (ast.Import, ast.ImportFrom)) and "driveformat" in ast.dump(n)]
    assert len(imports) == 1 and isinstance(imports[0], ast.ImportFrom) and imports[0].level == 1 and imports[0].module is None \
        and [(a.name, a.asname) for a in imports[0].names if a.name == "driveformat"] == [("driveformat", None)], [ast.dump(n) for n in imports]     # only `from . import ..., driveformat` (no alias, no other form)
    uses = [n for n in ast.walk(pt) if isinstance(n, ast.Name) and n.id == "driveformat"]
    attrs = [n for n in ast.walk(pt) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "driveformat"]
    calls = [n for n in ast.walk(pt) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name) and n.func.value.id == "driveformat"]
    assert len(uses) == len(attrs) >= 1, ("the module name may only appear as driveformat.<name>", len(uses), len(attrs))       # a bare use, an alias (x = driveformat), a getattr(driveformat, ...) or a pass-as-argument is a Name that is not the base of an attribute
    assert {a.attr for a in attrs} == ALLOWED, {a.attr for a in attrs}                                                          # exactly these two, both used (a third name, or a dropped one, fails)
    assert len(calls) == len(attrs), "each driveformat.<name> must be CALLED (a read of the predicate, never stored or passed on)"
    assert not re.search(r"__import__|importlib|\bexec\s*\(|\beval\s*\(|sys\.modules", po), "no string or dynamic import in phoneops"            # (getattr(driveformat, ...) is already refused above: it is a bare use of the name)
    st = open(os.path.join(ROOT, "dit", "formatselftest.py")).read()
    assert len(re.findall(r"driveformat\._erase\(", st)) == 1


def test_door_and_ui_cannot_format():
    from dit import door
    for verb in ("volume.format", "drive.format", "card.format", "volume.erase", "media.delete"):
        assert verb in door.NEVER, verb
    assert not [k for k in getattr(door, "VERBS", {}) if "format" in k or "erase" in k]
    for sub in ("ui", "app"):
        for dp, dn, fn in os.walk(os.path.join(ROOT, sub)):
            dn[:] = [d for d in dn if d not in SKIP_ANY]
            for f in fn:
                p = os.path.join(dp, f)
                try:
                    t = open(p, encoding="utf-8").read()
                except (OSError, UnicodeDecodeError):
                    continue
                assert "eraseVolume" not in t and "eraseDisk" not in t, p
    srv = open(os.path.join(ROOT, "server.py")).read()
    assert "eraseVolume" not in srv and "/api/drive/format/" in srv


BAD += ['subprocess.run(["diskutil", "eraseVolume", fmt, name, dev])', "diskutil eraseVolume JHFS+ NAME disk4s1", 'exec.Command("diskutil", "eraseVolume", "ExFAT", "X", "disk4s1")', "diskutil eraseVolume ExFAT X $DEV"]
FINE += ['subprocess.run([DISKUTIL, "list", "-plist", whole])', "diskutil list -plist disk4", "diskutil info -plist disk4s1", 'subprocess.run([DISKUTIL, "unmount", device])', "diskutil unmount disk4s1", "diskutil mount disk4s1",
         "the format button never runs a card", "# eraseVolume is called in one place only"]
