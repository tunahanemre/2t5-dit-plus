"""Report logos (R2, dit-practice-08): the person picks or drops an image in the page instead of typing a file path.

The image is checked (type by its first bytes, not by the file name; under 2 MB), stored in the app data folder under a hash name (same picture = same file, nothing is
overwritten) and its path is added to the `report_header` setting's `logos` list, which the reports already read. Taking a logo off the list only changes the list:
this server never erases a file."""
from __future__ import annotations
import base64, binascii, hashlib, os, re
from . import config, db

MAX_BYTES = 1_999_999                                        # reports2.header() reads files under 2 000 000 bytes
MAX_LOGOS = 8
MAX_FILES = 32                                               # pictures kept on disk, listed or not (drop never erases)


def _dir():
    return config.path("report-logos")


def _kind(raw: bytes):
    """-> 'png' | 'jpg' | 'svg' | None, from the content itself."""
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "jpg"
    head = raw[:2048].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if (head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in raw[:4096].lower())) and _svg_clean(raw.lower()):
        return "svg"
    return None


_SVG_BAD = re.compile(rb"<\s*(script|foreignobject|iframe|embed|object|audio|video|animate|set|handler|listener)\b|\bon[a-z]+\s*=|javascript\s*:|vbscript\s*:|@import|<!entity|url\(\s*[\"']?\s*(https?:|//)")
_SVG_HREF = re.compile(rb"(?:xlink:)?href\s*=\s*[\"']?\s*([^\"'\s>]*)")


def _svg_clean(low: bytes) -> bool:
    """An SVG logo may draw, never act: no script or event handler, no embedded page, no link out, no external load. Only an in-file '#id' or an embedded
    data:image/ picture may be referenced. (Reports show a logo through <img>, where none of this runs; this is the second wall.)"""
    if _SVG_BAD.search(low):
        return False
    return all(h.startswith(b"#") or h.startswith(b"data:image/") for h in _SVG_HREF.findall(low))


def _header():
    return dict(db.get_setting("report_header", {}) or {})


def listing():
    out = []
    for p in _header().get("logos") or []:
        try:
            size = os.path.getsize(p) if os.path.isfile(p) else None
        except OSError:
            size = None
        out.append({"path": p, "name": os.path.basename(p), "size": size, "found": size is not None})
    return out


def add(name, b64):
    """Store one uploaded image. -> the logo list. Raises ValueError with a plain sentence when the file is not acceptable."""
    if not isinstance(b64, str) or not b64:
        raise ValueError("no picture was sent")
    try:
        raw = base64.b64decode(b64.split(",", 1)[-1], validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("the picture could not be read")
    if not raw:
        raise ValueError("the picture is empty")
    if len(raw) > MAX_BYTES:
        raise ValueError("the picture is %.1f MB: use one under 2 MB" % (len(raw) / 1e6))
    kind = _kind(raw)
    if not kind:
        raise ValueError("only PNG, JPG or SVG pictures can be used as a logo")
    h = _header()
    cur = list(h.get("logos") or [])
    base = re.sub(r"[^A-Za-z0-9._-]+", "-", os.path.splitext(os.path.basename(str(name or "logo")))[0]).strip("-.")[:40] or "logo"
    tag = "-%s.%s" % (hashlib.sha1(raw).hexdigest()[:10], kind)
    p = os.path.join(_dir(), base + tag)
    if any(x.endswith(tag) for x in cur):                  # the same picture again, whatever its file name was
        return listing()
    if len(cur) >= MAX_LOGOS:
        raise ValueError("a report header holds up to %d logos: take one off first" % MAX_LOGOS)
    os.makedirs(_dir(), exist_ok=True)
    if not os.path.isfile(p):
        if len([f for f in os.listdir(_dir()) if not f.endswith(".tmp")]) >= MAX_FILES:      # files stay when a logo is taken off the list, so the folder is capped on its own
            raise ValueError("the logo folder is full (%d pictures kept): ask the maintainer to clear old logos" % MAX_FILES)
        with open(p + ".tmp", "wb") as f:
            f.write(raw)
        os.rename(p + ".tmp", p)                           # the target does not exist (checked above): nothing is overwritten
    h["logos"] = cur + [p]
    db.set_setting("report_header", h)
    return listing()


def drop(path):
    """Take a logo off the header's list (the file stays where it is). -> the logo list."""
    h = _header()
    cur = list(h.get("logos") or [])
    if path not in cur:
        raise ValueError("that logo is not on the list")
    h["logos"] = [x for x in cur if x != path]
    db.set_setting("report_header", h)
    return listing()
