""" no shipped source file may contain a call that erases, formats, partitions or zeroes a disk.

Every shipped file is scanned (dit/, server.py, bin/, app/ with the Go code and app/player, ui/, launcher/, launchd/, packaging/, scripts/, tools/). NO FILE IS EXEMPT today.
A future backup-drive format module (NOT built) will be the only allowed place, and it must itself refuse any camera card; when it exists it gets a named, narrow
allowance here, never a blanket one.

The patterns look for the way a disk is erased (a command name followed by its erasing verb, `dd` writing to a device, ...), not for the English words, so the safety
text that says "never format" does not trip it. Tests (tests/) are not shipped and are not scanned."""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHIPPED = ["dit", "server.py", "bin", "app", "ui", "launcher", "launchd", "packaging", "scripts", "tools"]
SKIP_DIRS = {"vendor", "node_modules", ".git", "__pycache__", "wailsjs", "build", "dist"}
SKIP_FILES = {".DS_Store"}
MAX_BYTES = 5_000_000

# (name, regex). Each is matched per line, case-insensitive.
PATTERNS = [
    ("diskutil erase*", r"diskutil\W+(?:\S+\s+)*?(?:erase\w*|reformat|partitionDisk|zeroDisk|randomDisk|secureErase|splitPartition|mergePartitions|resizeVolume)\b"),
    ("diskutil apfs delete*/erase", r"diskutil\W+(?:\S+\s+)*?apfs\s+(?:deleteContainer|deleteVolume|eraseVolume|eraseDisk|resizeContainer)\b"),
    ("diskutil as list items", r"[\"'](?:eraseDisk|eraseVolume|reformat|partitionDisk|zeroDisk|randomDisk|secureErase|eraseDVD|eraseCD)[\"']"),
    ("newfs_*", r"\bnewfs(?:_\w+)?\b"),
    ("mkfs", r"\bmkfs(?:\.\w+)?\b"),
    ("mke2fs / mkdosfs / mkexfatfs", r"\b(?:mke2fs|mkdosfs|mkexfatfs|mkntfs|mkfs\.\w+)\b"),
    ("fdisk / gpt write", r"\b(?:fdisk\s+-\w*[iyc]|gpt\s+(?:destroy|create|add|remove|recover|migrate|resize))\b"),
    ("asr restore / erase", r"\basr\b.*(?:\brestore\b|--erase|-erase)"),
    ("dd of=/dev", r"\bdd\b[^\n]*\bof=\s*/dev/"),
    ("write to a raw device", r"[\"']/dev/r?disk\d"),
    ("shred / srm on a device", r"\b(?:shred|srm)\b[^\n]*/dev/"),
    ("hdiutil erase/format", r"\bhdiutil\b[^\n]*\b(?:erase|-format\s+\w+\s+-fs)\b"),
    ("Disk Utility scripting", r"\bDisk Utility\b[^\n]*\b(?:erase|format|partition)\b"),
    ("Swift/ObjC DiskArbitration erase", r"\bDADiskErase\w*|\bDADisk(?:Eject|Unmount)\w*\s*\([^)]*kDADiskUnmountOptionForce"),
]
COMPILED = [(n, re.compile(p, re.I)) for n, p in PATTERNS]


def shipped_files():
    for top in SHIPPED:
        p = os.path.join(ROOT, top)
        if os.path.isfile(p):
            yield p
            continue
        for dp, dns, fns in os.walk(p):
            dns[:] = [d for d in dns if d not in SKIP_DIRS]
            for fn in fns:
                if fn in SKIP_FILES or fn.startswith("._"):
                    continue
                fp = os.path.join(dp, fn)
                try:
                    if os.path.getsize(fp) > MAX_BYTES or os.path.islink(fp):
                        continue
                except OSError:
                    continue
                yield fp


def _text(fp):
    try:
        with open(fp, "rb") as f:
            raw = f.read()
    except OSError:
        return None
    if b"\0" in raw[:4096]:                       # a binary (an icon, a compiled helper): nothing to read as source
        return None
    return raw.decode("utf-8", "replace")


def scan(files=None):
    hits = []
    for fp in (files if files is not None else shipped_files()):
        t = _text(fp)
        if t is None:
            continue
        for i, line in enumerate(t.splitlines(), 1):
            for name, rx in COMPILED:
                if rx.search(line):
                    hits.append("%s:%d [%s] %s" % (os.path.relpath(fp, ROOT), i, name, line.strip()[:160]))
    return hits


def test_scan_covers_the_shipped_tree():
    files = list(shipped_files())
    rel = {os.path.relpath(f, ROOT) for f in files}
    assert "server.py" in rel
    assert any(r.startswith("dit" + os.sep) and r.endswith("chain.py") for r in rel)
    assert any(r.startswith("ui" + os.sep) and r.endswith("player.js") for r in rel)
    assert any(r.startswith("app" + os.sep) and r.endswith(".go") for r in rel)
    assert any(r.startswith(os.path.join("app", "player") + os.sep) and r.endswith(".go") for r in rel)
    assert any(r.startswith("bin" + os.sep) for r in rel)
    assert len(files) > 100


def test_no_shipped_file_can_erase_or_format_a_disk():
    hits = scan()
    assert not hits, "a shipped file contains a disk-erasing call. DIT+ never formats or erases a card or a drive:\n" + "\n".join(hits)


def test_the_patterns_catch_every_known_way_to_erase(tmp_path):
    """The scanner must be able to fail: each of these lines is a real erase, in the shapes a script, Python, Go or Swift would write it."""
    bad = [
        'subprocess.run(["diskutil", "eraseDisk", "ExFAT", "X", "/dev/disk4"])',
        "diskutil eraseVolume HFS+ X /Volumes/CARD",
        "/usr/sbin/diskutil reformat /Volumes/CARD",
        "diskutil partitionDisk /dev/disk4 GPT JHFS+ X 0b",
        "diskutil zeroDisk /dev/disk4", "diskutil randomDisk 3 disk4", "diskutil secureErase 0 disk4",
        "diskutil apfs deleteContainer disk5", "diskutil apfs eraseVolume disk5s1 -name X",
        'exec.Command("diskutil", "eraseDisk", "APFS", "X", "disk4")',
        "newfs_exfat /dev/rdisk4s1", "newfs_msdos -F 32 /dev/disk4s1", "mkfs.ext4 /dev/sdb1", "mkfs -t vfat /dev/sdb1",
        "asr restore --source a.dmg --target /Volumes/X --erase", "asr -restore x",
        "dd if=/dev/zero of=/dev/disk4 bs=1m", "gpt destroy disk4", "hdiutil erase x",
        "DADiskEraseWhatever(d)", 'open("/dev/disk4", "wb")', "shred -n3 /dev/disk4",
    ]
    f = tmp_path / "bad.txt"
    f.write_text("\n".join(bad) + "\n")
    caught = {re.match(r".*?:(\d+) \[", h).group(1) for h in scan([str(f)])}
    missed = [b for i, b in enumerate(bad, 1) if str(i) not in caught]
    assert not missed, "the scanner misses: %s" % missed


def test_the_patterns_leave_safety_text_and_harmless_calls_alone(tmp_path):
    fine = [
        'NEVER = {"volume.format", "volume.erase", "media.delete", "card.format", "drive.format"}',
        "# never format a card: the Prepare button writes one small file",
        'subprocess.run(["diskutil", "info", "-plist", root])', 'subprocess.run(["diskutil", "mount", "readOnly", dev])',
        'subprocess.run(["diskutil", "eject", mount])', "diskutil unmount /Volumes/X",
        "dd is not used here", "the drive was formatted by the maker", "a card reformat is refused",
    ]
    f = tmp_path / "fine.txt"
    f.write_text("\n".join(fine) + "\n")
    assert scan([str(f)]) == []
