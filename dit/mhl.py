"""ASC MHL v2 history through the official `ascmhl` library, fed with hashes we already verified.

The official library does the format work (XML, directory content+structure hashes, the C4-referenced chain). Its own
file hashing is replaced by a lookup of the read-back hash recorded by the copier, so the card/drive is not read again
just to write the manifest. Anything not in the lookup (a stray file) is hashed for real by the library.
"""
from __future__ import annotations
import os, subprocess, sys, threading, shutil
_lock = threading.Lock()


def available():
    try:
        import ascmhl  # noqa
        return True
    except Exception:
        return False


def write_generation(root, known, algo="xxh64", comment=None, location=None):
    """root: folder to seal. known: {absolute path: hexdigest}. Returns the new .mhl path, or raises."""
    from ascmhl import commands, hasher as _h
    real = commands.multiple_format_hash_file
    def lookup(path, formats):
        h = known.get(path)
        if h is not None and tuple(formats) == (algo,):
            return {algo: h}
        if h is not None:                       # extra formats are never asked for by us; stay honest if they are
            r = real(path, [f for f in formats if f != algo])
            r[algo] = h
            return r
        return real(path, formats)
    with _lock:
        commands.multiple_format_hash_file = lookup
        try:
            commands.create_for_folder_subcommand(root, False, False, (algo,), False, "2T5 DIT+", None, None, "DIT",
                                                  location, comment, ("*.partial",), None)
        finally:
            commands.multiple_format_hash_file = real
    d = os.path.join(root, "ascmhl")
    mhl = sorted(f for f in os.listdir(d) if f.endswith(".mhl"))
    return os.path.join(d, mhl[-1]) if mhl else None


def entries(mhl_path):
    """Relative paths listed in an ASC MHL file (every <path> element). Used to prove a generation is not empty and lists what we verified."""
    import xml.etree.ElementTree as ET
    out = set()
    for el in ET.parse(mhl_path).iter():
        if el.tag.split("}")[-1] == "path" and (el.text or "").strip():
            out.add(el.text.strip())
    return out


def official_check(root):
    """Independent completeness check with the official CLI (`ascmhl diff`: nothing added or missing against the
    history). Returns (ok, text). Never writes to `root`. Hash re-verification is `ascmhl create` (tests only)."""
    exe = shutil.which("ascmhl") or os.path.join(os.path.dirname(sys.executable), "ascmhl")
    if not os.path.exists(exe):
        return None, "ascmhl CLI not found"
    r = subprocess.run([exe, "diff", root], capture_output=True, text=True, timeout=3600)
    return r.returncode == 0, (r.stdout + r.stderr).strip()[-1500:]
