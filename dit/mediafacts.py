"""What a file in the drive index is: media facts (codec, length, resolution), a type icon, and where it is now (UI round 2, 2026-11-09).

BORROWED from 2T5 Assets (01-APPS/assets/code, copies; Assets was not changed): the ffprobe parsing and the type classes of mediaprobe.py (RAW_STILL_EXTS, ARCHIVE_EXTS,
type_class_py, _int/_float/_rational/_fps/_depth/_audio_depth/_chroma/derive_log/derive_hdr/_lc/parse_ffprobe, res_label, as they stood on 2026-11-09), the optional NSWorkspace type
icon of icons.py (only when PyObjC is installed; the server's Python has none today, so the page falls back to the type class), and the idea and states of history.where_is_now
(unchanged / moved / copy / missing) re-built on DIT+'s own index. The DIT+ parts are marked below. Register row: 01-APPS/_shared/feature-register.json.

Reads nothing from a drive unless a person asks for one file's details of a plugged-in drive (probe()): ffprobe on that one file, read-only, never a hydrating cloud path.
A list row gets its facts from what DIT+ already knows (the clip record of a file it offloaded), so listing a drive never opens a file on it."""
from __future__ import annotations
import json, os, re, subprocess, threading
from . import config, db, decoders

# ============================================================ borrowed from Assets mediaprobe.py (verbatim) ============================================================
RAW_STILL_EXTS = {'.cr2', '.cr3', '.nef', '.arw', '.dng', '.orf', '.rw2', '.raf',
                  '.sr2', '.raw', '.iiq', '.3fr', '.pef', '.srw', '.x3f', '.erf'}
ARCHIVE_EXTS = {'.zip', '.rar', '.7z', '.tar', '.gz', '.tgz', '.bz2', '.xz',
                '.zst', '.dmg', '.iso', '.pkg', '.sparsebundle', '.sparseimage'}

_KIND_TO_CLASS = {'video': 'video', 'audio': 'audio', 'image': 'image',
                  'project': 'project', 'document': 'doc', 'code': 'code'}


def type_class_py(kind, ext, is_dir=False):
    if is_dir:
        return 'folder'
    if ext in RAW_STILL_EXTS:
        return 'raw'
    if ext in ARCHIVE_EXTS:
        return 'archive'
    return _KIND_TO_CLASS.get(kind, 'other')


LOG_TRANSFERS = {"log", "log100", "log316", "log_sqrt"}
HDR_TRANSFERS = {"arib-std-b67": "hlg", "smpte2084": "hdr10"}
LOG_HINTS = ("logc", "s-log", "slog", "v-log", "vlog", "c-log", "clog",
             "n-log", "f-log", "blackmagic film", "bmd film", "redlogfilm",
             "log3g10", "d-log")
ALPHA_FMTS = ("yuva", "rgba", "bgra", "argb", "abgr", "ya8", "ya16", "gbra")


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _rational(v):
    try:
        n, d = str(v).split('/')
        n, d = int(n), int(d)
        return (n, d) if d else (None, None)
    except Exception:
        return (None, None)


def _fps(s):
    n, d = _rational(s.get('r_frame_rate'))
    if not n or n / d > 1000:             # 90000/1 style timebase, not a frame rate
        n, d = _rational(s.get('avg_frame_rate'))
    if not n or n / d > 1000:
        return None, None, None
    txt = str(n) if d == 1 else f'{n / d:.3f}'.rstrip('0').rstrip('.')
    return n, d, txt


def _depth(s):
    for k in ("bits_per_raw_sample", "bits_per_sample"):
        v = _int(s.get(k))
        if v:
            return v
    pf = s.get("pix_fmt") or ""
    for n in ("16", "14", "12", "10", "9"):
        if n + "le" in pf or n + "be" in pf:
            return int(n)
    return 8 if pf else None


_SAMPLE_BITS = {'u8': 8, 's16': 16, 's32': 32, 's64': 64, 'flt': 32, 'dbl': 64}


def _audio_depth(s):
    for k in ("bits_per_raw_sample", "bits_per_sample"):
        v = _int(s.get(k))
        if v:
            return v
    return _SAMPLE_BITS.get((s.get('sample_fmt') or '').rstrip('p'))


def _chroma(pf):
    if not pf:
        return None
    for key, label in (('420', '4:2:0'), ('422', '4:2:2'), ('444', '4:4:4'),
                       ('411', '4:1:1'), ('440', '4:4:0')):
        if key in pf:
            return label
    if pf.startswith(('gray', 'ya')):
        return 'mono'
    if pf.startswith(('rgb', 'bgr', 'gbr', 'argb', 'abgr', 'bgra')):
        return '4:4:4 (RGB)'
    if pf.startswith('nv12') or pf.startswith('nv21'):
        return '4:2:0'
    if pf.startswith('nv16'):
        return '4:2:2'
    return None


def derive_log(transfer, encoder, handler, primaries, name):
    """is_log is NULL when unknown: 'not known to be log' is not 'Rec.709'.
    Every verdict carries its evidence (vendored from vault_media)."""
    t = (transfer or "").lower()
    if t in LOG_TRANSFERS:
        return 1, f"transfer={transfer}"
    if t in HDR_TRANSFERS:
        return 0, f"{HDR_TRANSFERS[t].upper()} transfer={transfer} (not log)"
    blob = " ".join(x for x in (encoder, handler, name) if x).lower()
    for h in LOG_HINTS:
        if h in blob:
            return 1, f"hint='{h}'"
    if t in ("bt709", "smpte170m", "iec61966-2-1", "srgb"):
        return 0, f"transfer={transfer}"
    if (primaries or "").lower().startswith("bt2020"):
        return None, f"wide-gamut primaries={primaries}, transfer unset, verify visually"
    return None, f"undetermined (transfer={transfer or 'unset'})"


def derive_hdr(s, is_log):
    t = (s.get('color_transfer') or '').lower()
    for sd in s.get('side_data_list') or []:
        typ = str(sd.get('side_data_type', '')).lower()
        if 'dovi' in typ or 'dolby vision' in typ:
            return 'dolby vision'
    if t in HDR_TRANSFERS:
        return HDR_TRANSFERS[t]
    if is_log:
        return 'log-flagged'
    return 'none'


def _lc(d):
    return {str(k).lower(): v for k, v in (d or {}).items()}


def parse_ffprobe(d, name=''):
    """ffprobe JSON -> (media_file dict, [media_stream dict]). Pure."""
    fmt = d.get('format') or {}
    ftags = _lc(fmt.get('tags'))
    streams = d.get('streams') or []
    rows = []
    first_v = first_a = tc_stream = None
    counts = {'video': 0, 'audio': 0, 'subtitle': 0, 'data': 0}
    for s in streams:
        typ = s.get('codec_type') or 'data'
        if typ == 'attachment':
            counts['data'] += 0
        else:
            counts[typ if typ in counts else 'data'] += 1
        tg = _lc(s.get('tags'))
        pf = s.get('pix_fmt') or ''
        fn, fd, ftxt = _fps(s) if typ == 'video' else (None, None, None)
        fo = s.get('field_order')
        is_log, ev = (derive_log(s.get('color_transfer'), tg.get('encoder'),
                                 tg.get('handler_name'), s.get('color_primaries'), name)
                      if typ == 'video' else (None, None))
        rot = None
        for sd in s.get('side_data_list') or []:
            if sd.get('rotation') is not None:
                rot = _int(sd['rotation'])
        if rot is None and tg.get('rotate'):
            rot = _int(tg['rotate'])
        sd_types = [str(x.get('side_data_type')) for x in s.get('side_data_list') or []
                    if x.get('side_data_type')]
        extra = {k: v for k, v in {
            'codec_tag': s.get('codec_tag_string'), 'time_base': s.get('time_base'),
            'start_time': s.get('start_time'), 'side_data': sd_types or None,
            'is_log': is_log, 'log_evidence': ev,
            'tags': {k: str(v)[:200] for k, v in list(tg.items())[:30]} or None,
        }.items() if v not in (None, [], {})}
        r = {
            'idx': s.get('index'), 'type': typ, 'codec': s.get('codec_name'),
            'codec_long': s.get('codec_long_name'), 'profile': s.get('profile'),
            'level': str(s['level']) if s.get('level') is not None else None,
            'width': s.get('width'), 'height': s.get('height'),
            'sar': s.get('sample_aspect_ratio'), 'dar': s.get('display_aspect_ratio'),
            'fps_num': fn, 'fps_den': fd, 'fps_text': ftxt,
            'frame_count': _int(s.get('nb_frames')),
            'scan_type': (None if not fo or fo == 'unknown' else
                          'progressive' if fo == 'progressive' else 'interlaced')
            if typ == 'video' else None,
            'field_order': fo if typ == 'video' else None,
            'pix_fmt': pf or None,
            'bit_depth': _depth(s) if typ == 'video' else None,
            'chroma_subsampling': _chroma(pf) if typ == 'video' else None,
            'color_range': s.get('color_range'),
            'color_primaries': s.get('color_primaries'),
            'color_transfer': s.get('color_transfer'),
            'color_matrix': s.get('color_space'),
            'hdr': derive_hdr(s, is_log) if typ == 'video' else None,
            'has_alpha': (1 if any(x in pf for x in ALPHA_FMTS) or
                          str(tg.get('alpha_mode')) == '1' else 0) if typ == 'video' else None,
            'rotation': rot,
            'timecode': tg.get('timecode'),
            'bitrate': _int(s.get('bit_rate')),
            'duration_s': _float(s.get('duration')),
            'sample_rate': _int(s.get('sample_rate')) if typ == 'audio' else None,
            'bit_depth_audio': _audio_depth(s) if typ == 'audio' else None,
            'channels': s.get('channels') if typ == 'audio' else None,
            'channel_layout': s.get('channel_layout') if typ == 'audio' else None,
            'language': tg.get('language'),
            'title': tg.get('title') or tg.get('handler_name'),
            'disposition': ','.join(k for k, v in (s.get('disposition') or {}).items() if v) or None,
            'extra_json': json.dumps(extra, ensure_ascii=False) if extra else None,
            '_is_log': is_log, '_log_ev': ev,
        }
        rows.append(r)
        if typ == 'video' and first_v is None and not (s.get('disposition') or {}).get('attached_pic'):
            first_v = (s, r)
        if typ == 'audio' and first_a is None:
            first_a = (s, r)
        if tg.get('timecode') and tc_stream is None:
            tc_stream = r
    if first_v is None:
        v = next((x for x in rows if x['type'] == 'video'), None)
        first_v = ({}, v) if v else None

    vr = first_v[1] if first_v else None
    ar = first_a[1] if first_a else None
    mk = (ftags.get('com.apple.quicktime.make') or ftags.get('make')
          or ftags.get('com.android.manufacturer'))
    mo = (ftags.get('com.apple.quicktime.model') or ftags.get('model')
          or ftags.get('com.android.model'))
    reel = next((_lc(s.get('tags')).get('reel_name') for s in streams
                 if _lc(s.get('tags')).get('reel_name')), None) or ftags.get('reel_name')
    chapters = d.get('chapters') or []
    fextra = {k: v for k, v in {
        'format_tags': {k: str(v)[:200] for k, v in list(ftags.items())[:40]} or None,
        'nb_programs': fmt.get('nb_programs'), 'probe_score': fmt.get('probe_score'),
        'start_time': fmt.get('start_time'), 'chapters': [
            {'start': c.get('start_time'), 'end': c.get('end_time'),
             'title': _lc(c.get('tags')).get('title')} for c in chapters[:50]] or None,
    }.items() if v not in (None, [], {})}
    m = {
        'container': fmt.get('format_name'), 'format_long': fmt.get('format_long_name'),
        'duration_s': _float(fmt.get('duration')),
        'overall_bitrate': _int(fmt.get('bit_rate')),
        'start_timecode': (tc_stream or {}).get('timecode'),
        'creation_time': ftags.get('creation_time') or ftags.get('com.apple.quicktime.creationdate'),
        'encoder': ftags.get('encoder') or (vr or {}).get('_enc'),
        'n_video': counts['video'], 'n_audio': counts['audio'],
        'n_subtitle': counts['subtitle'], 'n_data': counts['data'],
        'n_chapters': len(chapters),
        'camera_make': mk, 'camera_model': mo,
        'camera_serial': ftags.get('serial_number') or ftags.get('camera_serial_number'),
        'lens': ftags.get('com.apple.quicktime.camera.lens_model') or ftags.get('lens'),
        'clip_name': ftags.get('clip_name') or ftags.get('title'),
        'reel': reel,
        'has_video': 1 if first_v else 0, 'has_audio': 1 if first_a else 0,
        'v_codec': (vr or {}).get('codec'), 'v_profile': (vr or {}).get('profile'),
        'v_width': (vr or {}).get('width'), 'v_height': (vr or {}).get('height'),
        'v_fps': ((vr['fps_num'] / vr['fps_den']) if vr and vr.get('fps_den') else None),
        'v_fps_text': (vr or {}).get('fps_text'),
        'v_bit_depth': (vr or {}).get('bit_depth'), 'v_pix_fmt': (vr or {}).get('pix_fmt'),
        'a_codec': (ar or {}).get('codec'), 'a_channels': (ar or {}).get('channels'),
        'a_sample_rate': (ar or {}).get('sample_rate'),
        'a_bit_depth': (ar or {}).get('bit_depth_audio'),
        'a_channel_layout': (ar or {}).get('channel_layout'),
        'hdr': (vr or {}).get('hdr'),
        'is_log': (vr or {}).get('_is_log'), 'log_evidence': (vr or {}).get('_log_ev'),
        'extra_json': json.dumps(fextra, ensure_ascii=False) if fextra else None,
    }
    for r in rows:
        r.pop('_is_log', None)
        r.pop('_log_ev', None)
    return m, rows


def res_label(w, h):
    if not w or not h:
        return None
    m = max(w, h)
    return ('8k' if m >= 7680 else '4k uhd' if m >= 3840 else '1440p' if m >= 2560 else '1080p' if m >= 1920
            else '720p' if m >= 1280 else 'sd')


# ============================================================ DIT+ part ============================================================
VIDEO_EXTS = {'.mov', '.mp4', '.m4v', '.mxf', '.avi', '.mkv', '.braw', '.r3d', '.ari', '.arx', '.crm', '.mts', '.m2ts', '.webm', '.wmv', '.cine', '.nev', '.dpx', '.exr'}
AUDIO_EXTS = {'.wav', '.bwf', '.aif', '.aiff', '.mp3', '.aac', '.m4a', '.flac', '.caf', '.ogg'}
IMAGE_EXTS = {'.jpg', '.jpeg', '.png', '.tif', '.tiff', '.gif', '.bmp', '.heic', '.psd', '.svg', '.webp'}
DOC_EXTS = {'.pdf', '.txt', '.md', '.doc', '.docx', '.pages', '.rtf', '.csv', '.xls', '.xlsx', '.numbers', '.key', '.ppt', '.pptx', '.html', '.xml', '.json', '.ale', '.edl', '.mhl'}
PROJECT_EXTS = {'.drp', '.drt', '.prproj', '.fcpxml', '.fcpbundle', '.aep', '.avp', '.blend', '.xml'}
KIND_BY_EXT = {**{e: 'video' for e in VIDEO_EXTS}, **{e: 'audio' for e in AUDIO_EXTS}, **{e: 'image' for e in IMAGE_EXTS}, **{e: 'document' for e in DOC_EXTS}, **{e: 'project' for e in PROJECT_EXTS - {'.xml'}}}


def icon_for(name, is_dir=False):
    """-> {kind, ext, url}. `kind` is the type class (video, audio, image, raw, archive, doc, project, folder, other) the page draws a glyph for; `url` is the macOS icon of the file TYPE
    (no file is opened) when this server can ask macOS for it, else null."""
    ext = os.path.splitext(name or "")[1].lower()
    kind = type_class_py(None if is_dir else KIND_BY_EXT.get(ext), ext, is_dir)
    return {"kind": kind, "ext": ext.lstrip(".") or None, "url": ("/api/index/icon/%s.png" % ext.lstrip(".")) if (ext and appkit_ok()) else None}


_ak = {"ws": None, "failed": False}
_AK = threading.Lock()


def appkit_ok():
    if _ak["ws"] is None and not _ak["failed"]:
        try:
            import AppKit                                                          # noqa: F401  borrowed from Assets icons.py: optional
            _ak["ws"] = AppKit.NSWorkspace.sharedWorkspace()
        except Exception:
            _ak["failed"] = True
    return _ak["ws"] is not None


def type_icon_png(ext):
    """PNG of the macOS icon for a file TYPE (extension without the dot), or None (borrowed from Assets icons.py workspace_type_png; 64 px)."""
    if not re.fullmatch(r"[A-Za-z0-9_+-]{1,16}", ext or "") or not appkit_ok():
        return None
    try:
        import io, AppKit
        from PIL import Image
        with _AK:
            img = _ak["ws"].iconForFileType_(ext)
            if img is None:
                return None
            cg = img.CGImageForProposedRect_context_hints_(None, None, None)
            cg = cg[0] if isinstance(cg, tuple) else cg
            rep = AppKit.NSBitmapImageRep.alloc().initWithCGImage_(cg)
            data = rep.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, {})
        if not data:
            return None
        with Image.open(io.BytesIO(bytes(data))) as im:
            im.load()
            im = im.convert("RGBA")
            im.thumbnail((64, 64))
            out = io.BytesIO()
            im.save(out, "PNG", optimize=True)
            return out.getvalue()
    except Exception:
        return None


def summary(m):
    """The page's short facts from a parse_ffprobe() media dict: codec, length, resolution, rate, audio."""
    w, h = m.get("v_width"), m.get("v_height")
    return {"codec": m.get("v_codec") or m.get("a_codec"), "duration": m.get("duration_s"), "width": w, "height": h,
            "resolution": ("%dx%d" % (w, h)) if w and h else None, "res_label": res_label(w, h), "fps": m.get("v_fps_text"),
            "audio": ("%s %sch" % (m.get("a_codec"), m.get("a_channels"))) if m.get("a_codec") else None, "timecode": m.get("start_timecode"), "source": "probe"}


def probe(path, timeout=30):
    """ffprobe ONE file that is on a plugged-in drive: read-only, low priority. -> summary dict or {"error": ...}. Never a cloud (Google Drive) path, never a symlink."""
    low = "/" + str(path).replace("\\", "/").strip("/").lower() + "/"
    if "/library/cloudstorage/" in low or any("/" + f in low for f in config.CLOUD_FOLDER_NAMES):
        return {"error": "a Google Drive path is never opened (it would download the file)"}
    if os.path.islink(path) or not os.path.isfile(path):
        return {"error": "the file is not there"}
    fp = decoders.ffprobe()
    if not fp:
        return {"error": "ffprobe is missing"}
    cmd = [fp, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path]
    if os.access("/usr/bin/nice", os.X_OK):
        cmd = ["/usr/bin/nice", "-n", "10"] + cmd
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
        d = json.loads(r.stdout.decode() or "{}") if r.returncode == 0 else {}
    except (OSError, subprocess.SubprocessError, ValueError):
        d = {}
    if not d.get("streams"):
        return {"error": "ffprobe could not read the file"}
    m, _rows = parse_ffprobe(d, os.path.basename(path))
    return summary(m)


# ---- what DIT+ already knows: a file it offloaded ---------------------------------------------------------------------------------------------------------
def known(pairs):
    """{(name, size): {job_id, rel, facts, thumb, copies}} for the (file name, size) pairs that DIT+ offloaded (clip records). One query by size, then matched by file name. No drive is read."""
    want = {(n, int(s)) for n, s in pairs if n and s}
    if not want:
        return {}
    sizes = sorted({s for _n, s in want})
    out = {}
    for i in range(0, len(sizes), 500):
        part = sizes[i:i + 500]
        for r in db.q("SELECT job_id, rel, size FROM job_file WHERE size IN (%s)" % ",".join("?" * len(part)), part):
            k = (os.path.basename(r["rel"]), r["size"])
            if k in want and k not in out:
                out[k] = {"job_id": r["job_id"], "rel": r["rel"]}
    for k, v in out.items():
        c = db.one("SELECT meta_json, thumb FROM clip WHERE job_id=? AND rel=?", (v["job_id"], v["rel"]))
        t = {}
        if c:
            try:
                t = (json.loads(c["meta_json"] or "{}").get("technical") or {})
            except ValueError:
                t = {}
        w, h = t.get("width"), t.get("height")
        v["facts"] = {"codec": t.get("codec"), "duration": t.get("duration"), "width": w, "height": h, "resolution": ("%sx%s" % (w, h)) if w and h else None,
                      "res_label": res_label(_int(w), _int(h)), "fps": t.get("fps"), "audio": t.get("audio"), "timecode": t.get("timecode"), "source": "offload"} if t else None
        v["thumb"] = ("/api/thumb/%d/%s" % (v["job_id"], __import__("urllib.parse", fromlist=["x"]).quote(v["rel"]))) if c and c["thumb"] else None
        v["copies"] = [{"role": d["role"], "root": d["root"], "name": os.path.basename((d["root"] or "").rstrip("/"))} for d in
                       db.q("SELECT role, root FROM job_dest WHERE job_id=? AND state='complete' AND root IS NOT NULL ORDER BY role", (v["job_id"],))]
    return out


def where_now(row, holders, kn=None, attached_roots=None):
    """Where a file is now, in plain words. Re-built on DIT+'s index after Assets' history.where_is_now (states unchanged / copy / moved / missing).
    row: {drive_key, drive, attached, path, name, size, archived}. holders: live index rows [{drive_key, drive, attached, path}] with the same file name and size.
    kn: the offload record from known(). -> {state, text, locations: [{drive, attached, path, via}]}"""
    locs = []
    seen = set()
    for h in holders:
        k = (h["drive_key"], h["path"])
        if k in seen:
            continue
        seen.add(k)
        locs.append({"drive": h["drive"], "attached": bool(h["attached"]), "path": h["path"], "via": "index", "drive_key": h["drive_key"]})
    for c in (kn or {}).get("copies") or []:
        if not any(l["drive"] == c["name"] for l in locs):
            locs.append({"drive": c["name"], "attached": os.path.isdir(c["root"] or "/nonexistent"), "path": None, "via": "offload", "drive_key": None})
    here = next((l for l in locs if l["via"] == "index" and l["drive_key"] == row["drive_key"] and l["path"] == row["path"]), None)
    others = [l for l in locs if l is not here]
    if not row.get("archived"):
        state = "copy" if others else "unchanged"
        text = "On %s%s" % (row["drive"], "" if row.get("attached") else ", not plugged in")
    elif here:
        state = "unchanged" if not others else "copy"
        text = "Archived, and still on %s%s" % (row["drive"], "" if row.get("attached") else " (not plugged in)")
    elif others:
        state = "moved"
        text = "Archived. No longer on %s" % row["drive"]
    else:
        state = "missing"
        text = "Archived. No longer on %s, and not in any other list" % row["drive"]
    if others:
        text += ". Also on " + ", ".join("%s%s" % (l["drive"], "" if l["attached"] else " (not plugged in)") for l in others[:4])
    return {"state": state, "text": text, "locations": [{k: v for k, v in l.items() if k != "drive_key"} for l in locs[:12]]}
