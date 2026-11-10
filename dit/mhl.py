"""ASC MHL v2 history through the official `ascmhl` library, fed with hashes we already verified.

The official library does the format work (XML, directory content+structure hashes, the C4-referenced chain). Its own
file hashing is replaced by a lookup of the read-back hash recorded by the copier, so the card/drive is not read again
just to write the manifest. Anything not in the lookup (a stray file) is hashed for real by the library.
"""
from __future__ import annotations
import os, subprocess, sys, threading, shutil
_lock = threading.Lock()
CLI_ENTRY = "import sys; from ascmhl.cli.ascmhl import mhltool_cli; sys.argv[0] = 'ascmhl'; sys.exit(mhltool_cli())"


def available():
    try:
        import ascmhl  # noqa
        return True
    except Exception:
        return False


def write_generation(root, known, algo="xxh64", comment=None, location=None, author=None):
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
            # creatorinfo: the DIT's own name when the project has one (role DIT), else the tool name as before; the project's location fills the location slot
            commands.create_for_folder_subcommand(root, False, False, (algo,), False, (author or "").strip() or "2T5 DIT+", None, None, "DIT",
                                                  location, comment, ("*.partial",), None)
        finally:
            commands.multiple_format_hash_file = real
    d = os.path.join(root, "ascmhl")
    from . import flush
    flush.seal_tree(d)                          # the generation, the chain file and the folder are on the disk before the copy is called sealed (a pulled card cannot leave a torn MHL)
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
    # Run the library's own command-line entry through THIS interpreter. A console script (bin/ascmhl) is not there in the app bundle
    # (scripts are not copied with the site-packages), so looking for one made every check say "not run".
    if not available():
        return None, "ascmhl library not found"
    r = subprocess.run([sys.executable, "-s", "-c", CLI_ENTRY, "diff", root], capture_output=True, text=True, timeout=3600)
    return r.returncode == 0, (r.stdout + r.stderr).strip()[-1500:]
