"""Viewing LUTs for the built-in player (2026-11-08): log -> Rec.709, applied by the page on the GPU (WebGL), served as .cube files.

Sources, in order: (1) the LUTs DaVinci Resolve installs on this Mac (Blackmagic's own, free; only READ, Resolve itself is not touched or running-checked),
(2) two generated from the makers' PUBLISHED formulas where no cube ships with Resolve: ARRI LogC3 (EI 800, AWG3) and Apple Log (Rec.2020). Neutral: scene-linear to
Rec.709 OETF, no look. Found vendor files are never copied or edited; they are served from where they are.

A RAW clip that the vendor decoder already put through its own RAW-to-Rec.709 (BRAW, R3D, ARRIRAW proxies) needs no LUT (view_lut null, view_lut_baked true)."""
from __future__ import annotations
import math, os, re
from . import config

RESOLVE_LUT = os.environ.get("DIT_RESOLVE_LUT_DIR", "/Library/Application Support/Blackmagic Design/DaVinci Resolve/LUT")
SRC_RESOLVE = "DaVinci Resolve install (Blackmagic Design)"

# id, name, input log, output, file under RESOLVE_LUT, group
FOUND = [
    ("bmd-gen5-video", "Blackmagic Gen 5 Film to Video", "BMD Film Gen5", "Rec.709", "Blackmagic Design/Blackmagic Gen 5 Film to Video.cube", "Blackmagic"),
    ("bmd-gen5-extvideo", "Blackmagic Gen 5 Film to Extended Video", "BMD Film Gen5", "Rec.709 (extended)", "Blackmagic Design/Blackmagic Gen 5 Film to Extended Video.cube", "Blackmagic"),
    ("bmd-46k-rec709", "Blackmagic 4.6K Film to Rec709 v3", "BMD Film 4.6K", "Rec.709", "Blackmagic Design/Blackmagic 4.6K Film to Rec709 v3.cube", "Blackmagic"),
    ("bmd-4k-rec709", "Blackmagic 4K Film to Rec709 v3", "BMD Film 4K", "Rec.709", "Blackmagic Design/Blackmagic 4K Film to Rec709 v3.cube", "Blackmagic"),
    ("bmd-pocket4k-video", "Blackmagic Pocket 4K Film to Video v4", "BMD Film Pocket 4K", "Rec.709", "Blackmagic Design/Blackmagic Pocket 4K Film to Video v4.cube", "Blackmagic"),
    ("bmd-pocket6k-video", "Blackmagic Pocket 6K Film to Video v4", "BMD Film Pocket 6K", "Rec.709", "Blackmagic Design/Blackmagic Pocket 6K Film to Video v4.cube", "Blackmagic"),
    ("red-log3g10-709", "RED Log3G10 / RWG to Rec709 BT.1886 (soft)", "RED Log3G10", "Rec.709", "RED/RWG_Log3G10_to_REC709_BT1886_with_LOW_CONTRAST_and_R_3_Soft_size_33.cube", "RED"),
    ("sony-slog3-lc709", "Sony S-Log3 S-Gamut3.Cine to LC-709", "S-Log3", "Rec.709 (LC-709)", "Sony/SLog3SGamut3.CineToLC-709.cube", "Sony"),
    ("sony-slog3-lc709a", "Sony S-Log3 S-Gamut3.Cine to LC-709 Type A", "S-Log3", "Rec.709 (LC-709 Type A)", "Sony/SLog3SGamut3.CineToLC-709TypeA.cube", "Sony"),
    ("panasonic-vlog-709", "Panasonic V-Log to V-709", "V-Log", "V-709", "Panasonic/V-Log to V-709.cube", "Panasonic"),
    ("dji-dlog-x7", "DJI X7 D-Log to Rec709", "D-Log", "Rec.709", "DJI/DJI_X7_DLOG2Rec709.cube", "DJI"),
    ("dji-dlog-p4", "DJI Phantom 4 D-Log to Rec709", "D-Log", "Rec.709", "DJI/DJI_Phantom4_DLOG2Rec709.cube", "DJI"),
    ("leica-llog-709", "Leica L-Log to Rec.709 (gamma 2.4)", "L-Log", "Rec.709", "Leica/Leica L-Log to Rec.709 Gamma 2.4.cube", "Leica"),
    ("olympus-omlog400", "Olympus OM-Log400 to BT.709", "OM-Log400", "Rec.709", "Olympus/Olympus OM-Log400_to_BT.709_v1.0.cube", "Olympus"),
    ("samsung-log-709", "Samsung Log to Rec709", "Samsung Log", "Rec.709", "Samsung/Samsung Log to Rec709.cube", "Samsung"),
    ("hlg-to-g24", "HLG to Gamma 2.4", "HLG", "Rec.709 (gamma 2.4)", "HDR Hybrid Log-Gamma/HLG to Gamma 2.4.cube", "HDR"),
]
# the log name a clip is detected as -> the LUT that is the default for it
DEFAULT_FOR = {"LogC3": "arri-logc3-709", "Apple Log": "apple-log-709", "S-Log3": "sony-slog3-lc709", "BMD Film Gen5": "bmd-gen5-video", "BMD Film 4.6K": "bmd-46k-rec709",
               "BMD Film 4K": "bmd-4k-rec709", "RED Log3G10": "red-log3g10-709", "V-Log": "panasonic-vlog-709", "D-Log": "dji-dlog-x7", "L-Log": "leica-llog-709",
               "OM-Log400": "olympus-omlog400", "Samsung Log": "samsung-log-709", "HLG": "hlg-to-g24"}
GAPS = {"LogC4": "ARRI LogC4 -> Rec.709: no cube ships with Resolve on this Mac; ARRI publishes one with the ARRI Reference Tool / LUT generator (needs the download).",
        "GoPro GP-Log": "GoPro GP-Log -> Rec.709: GoPro's own LUT is a download from GoPro; standard GoPro video is already Rec.709 and HLG 10-bit uses the HLG LUT.",
        "Canon Log": "Canon Log: Resolve ships it as .ilut (not a cube); not served."}
_cube_meta = {}


def _read_header(path):
    """(dim, size) of a .cube file from its first lines, or None."""
    try:
        with open(path, "r", errors="ignore") as f:
            for _ in range(40):
                ln = f.readline()
                m = re.match(r"\s*LUT_(1D|3D)_SIZE\s+(\d+)", ln)
                if m:
                    return int(m.group(1)[0]), int(m.group(2))
    except OSError:
        pass
    return None


# ---------------------------------------------------------------------------------------------------------------- generated LUTs
def _oetf709(x):
    x = min(max(x, 0.0), 1.0)
    return 4.5 * x if x < 0.018 else 1.099 * (x ** 0.45) - 0.099


def _mat(m, r, g, b):
    return (m[0][0] * r + m[0][1] * g + m[0][2] * b, m[1][0] * r + m[1][1] * g + m[1][2] * b, m[2][0] * r + m[2][1] * g + m[2][2] * b)


def _logc3(t):
    cut, a, b, c, d, e, f = 0.010591, 5.555556, 0.052272, 0.247190, 0.385537, 5.367655, 0.092809
    return (10 ** ((t - d) / c) - b) / a if t > e * cut + f else (t - f) / e


AWG3_TO_709 = ((1.617523, -0.537287, -0.080237), (-0.070573, 1.334613, -0.264040), (-0.021102, -0.226954, 1.248056))
REC2020_TO_709 = ((1.660491, -0.587641, -0.072850), (-0.124550, 1.132900, -0.008349), (-0.018151, -0.100579, 1.118730))


def _applelog(p):
    r0, rt, c, beta, gamma, delta = -0.05641088, 0.01, 47.28711236, 0.00964052, 0.08550479, 0.69336945
    pt = c * (rt - r0) ** 2
    return (2 ** ((p - delta) / gamma) - beta) if p >= pt else (math.sqrt(max(p, 0.0) / c) + r0)


def _write_cube(path, title, fn, n=33):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.write('TITLE "%s"\nLUT_3D_SIZE %d\nDOMAIN_MIN 0.0 0.0 0.0\nDOMAIN_MAX 1.0 1.0 1.0\n' % (title, n))
        for bi in range(n):
            for gi in range(n):
                for ri in range(n):
                    o = fn(ri / (n - 1), gi / (n - 1), bi / (n - 1))
                    f.write("%.6f %.6f %.6f\n" % tuple(min(max(v, 0.0), 1.0) for v in o))
    os.rename(tmp, path)


def _gen_logc3(r, g, b):
    lin = _mat(AWG3_TO_709, _logc3(r), _logc3(g), _logc3(b))
    return tuple(_oetf709(v) for v in lin)


def _gen_applelog(r, g, b):
    lin = _mat(REC2020_TO_709, _applelog(r), _applelog(g), _applelog(b))
    return tuple(_oetf709(v) for v in lin)


GENERATED = [("arri-logc3-709", "ARRI LogC3 (EI 800, AWG3) to Rec.709 (neutral, generated)", "LogC3", "Rec.709", "ARRI", _gen_logc3, "ARRI published LogC3 / AWG3 constants"),
             ("apple-log-709", "Apple Log (Rec.2020) to Rec.709 (neutral, generated)", "Apple Log", "Rec.709", "Apple", _gen_applelog, "Apple's published Apple Log profile")]


def _gen_path(i):
    return config.path("luts", i + ".cube")


# ---------------------------------------------------------------------------------------------------------------- uploaded show LUTs (small text files, kept in the app data dir)
SHOW_MAX_BYTES = 20 * 1024 * 1024


def _show_dir():
    return config.path("luts", "show")


def _show_index():
    try:
        import json
        return json.load(open(os.path.join(_show_dir(), "index.json")))
    except (OSError, ValueError):
        return {}


def validate_cube(text):
    """-> (dim, size) of a well-formed .cube (3D: N^3 rows, 1D: N rows, values 0..1.x, DOMAIN default). Raises ValueError with the reason."""
    if len(text) > SHOW_MAX_BYTES:
        raise ValueError("the LUT is over 20 MB")
    dim = size = None
    rows = 0
    for ln in text.splitlines():
        s = ln.strip()
        if not s or s.startswith("#") or s.startswith("TITLE"):
            continue
        m = re.match(r"LUT_(1D|3D)_SIZE\s+(\d+)$", s)
        if m:
            if dim:
                raise ValueError("two LUT_xD_SIZE lines")
            dim, size = int(m.group(1)[0]), int(m.group(2))
            continue
        if s.startswith("DOMAIN_MIN") or s.startswith("DOMAIN_MAX"):
            parts = s.split()
            if len(parts) != 4 or any(not re.match(r"^-?\d+(\.\d+)?$", x) for x in parts[1:]):
                raise ValueError("bad DOMAIN line")
            if (s.startswith("DOMAIN_MIN") and any(float(x) != 0 for x in parts[1:])) or (s.startswith("DOMAIN_MAX") and any(float(x) != 1 for x in parts[1:])):
                raise ValueError("only DOMAIN 0 to 1 is supported")
            continue
        if re.match(r"^[A-Z_0-9]+\s", s) and not re.match(r"^-?[\d.]", s):
            raise ValueError("unknown keyword: %s" % s.split()[0])
        parts = s.split()
        if len(parts) != 3:
            raise ValueError("a data row needs three numbers: %r" % s[:40])
        try:
            vals = [float(x) for x in parts]
        except ValueError:
            raise ValueError("a data row is not numbers: %r" % s[:40])
        if any(v < -0.5 or v > 4.0 for v in vals):
            raise ValueError("a value is outside the sane range")
        rows += 1
    if not dim:
        raise ValueError("no LUT_3D_SIZE / LUT_1D_SIZE line")
    if dim == 3 and not 2 <= size <= 129 or dim == 1 and not 2 <= size <= 65536:
        raise ValueError("unsupported LUT size %d" % size)
    want = size ** 3 if dim == 3 else size
    if rows != want:
        raise ValueError("expected %d data rows for a %dD size %d LUT, found %d" % (want, dim, size, rows))
    return dim, size


def add_show(name, text):
    """Store an uploaded .cube. -> its catalogue entry. Same content under the same name is the same LUT (the id is a hash)."""
    import json, hashlib
    name = (name or "").strip()[:80]
    if not name:
        raise ValueError("the LUT needs a name")
    dim, size = validate_cube(text)
    i = "show-" + hashlib.sha1(text.encode()).hexdigest()[:10]
    os.makedirs(_show_dir(), exist_ok=True)
    p = os.path.join(_show_dir(), i + ".cube")
    if not os.path.isfile(p):
        with open(p + ".tmp", "w") as f:
            f.write(text)
        os.rename(p + ".tmp", p)
    idx = _show_index()
    idx[i] = {"name": name, "dim": dim, "size": size, "added": __import__("time").strftime("%Y-%m-%dT%H:%M:%S")}
    with open(os.path.join(_show_dir(), "index.json.tmp"), "w") as f:
        json.dump(idx, f)
    os.rename(os.path.join(_show_dir(), "index.json.tmp"), os.path.join(_show_dir(), "index.json"))
    return next(x for x in catalog() if x["id"] == i)


def _show_entries():
    out = []
    for i, m in sorted(_show_index().items(), key=lambda kv: kv[1].get("added", "")):
        if os.path.isfile(os.path.join(_show_dir(), i + ".cube")):
            out.append({"id": i, "name": m["name"], "group": "Show", "input": "show", "output": "show", "dim": m["dim"], "size": m["size"], "source": "uploaded show LUT", "url": "/api/luts/%s.cube" % i,
                        "show": True})
    return out


def resolve(cfg, log=None):
    """The LUT a job applies to one clip: cfg {on, source: auto|show|file, file_id}, `log` = the clip's detected log name. -> {id,name,path,dim,size} or None (no LUT)."""
    if not cfg or not cfg.get("on"):
        return None
    src = cfg.get("source") or "auto"
    if src == "auto":
        ref = lut_ref(log)
        i = ref["id"] if ref else None
    elif src == "show":
        from . import db
        i = cfg.get("file_id") or db.get_setting("show_lut_id", "") or (_show_entries() or [{}])[-1].get("id")
    else:
        i = cfg.get("file_id")
    if not i:
        return None
    p = file_for(i)
    ent = next((x for x in catalog() if x["id"] == i), None)
    return {"id": i, "name": ent["name"] if ent else i, "path": p, "dim": ent["dim"] if ent else 3, "size": ent["size"] if ent else 33} if p and ent else None


def catalog():
    """Every LUT that exists on this Mac right now: [{id, name, group, input, output, dim, size, source, default_for, url}]."""
    out = []
    for i, name, inp, outp, rel, grp in FOUND:
        p = os.path.join(RESOLVE_LUT, rel)
        if not os.path.isfile(p):
            continue
        k = (p, os.path.getmtime(p))
        if k not in _cube_meta:
            _cube_meta[k] = _read_header(p)
        h = _cube_meta[k]
        if not h:
            continue
        out.append({"id": i, "name": name, "group": grp, "input": inp, "output": outp, "dim": h[0], "size": h[1], "source": SRC_RESOLVE, "url": "/api/luts/%s.cube" % i})
    for i, name, inp, outp, grp, _fn, src in GENERATED:
        out.append({"id": i, "name": name, "group": grp, "input": inp, "output": outp, "dim": 3, "size": 33, "source": "generated from " + src, "url": "/api/luts/%s.cube" % i})
    out.extend(_show_entries())
    for x in out:
        x["default_for"] = sorted(k for k, v in DEFAULT_FOR.items() if v == x["id"])
    return out


def listing():
    cat = catalog()
    have = {x["id"] for x in cat}
    return {"luts": cat, "by_log": {k: v for k, v in DEFAULT_FOR.items() if v in have}, "gaps": GAPS, "resolve_dir": RESOLVE_LUT, "resolve_dir_present": os.path.isdir(RESOLVE_LUT)}


def file_for(lut_id):
    """Absolute path of the .cube for an id (generated ones are written on first request), or None."""
    if re.fullmatch(r"show-[0-9a-f]{10}", lut_id or ""):
        p = os.path.join(_show_dir(), lut_id + ".cube")
        return p if os.path.isfile(p) else None
    for i, _n, _inp, _o, rel, _g in FOUND:
        if i == lut_id:
            p = os.path.join(RESOLVE_LUT, rel)
            return p if os.path.isfile(p) else None
    for i, name, _inp, _o, _g, fn, _s in GENERATED:
        if i == lut_id:
            p = _gen_path(i)
            if not os.path.isfile(p):
                _write_cube(p, name, fn)
            return p
    return None


def lut_ref(log):
    """{id,name,url,input,output,dim,size} for a detected log name, or None."""
    i = DEFAULT_FOR.get(log or "")
    return next((x for x in catalog() if x["id"] == i), None) if i else None


# ---------------------------------------------------------------------------------------------------------------- which log is this clip
TOKENS = [(r"\blog[\s-]?c[\s-]?4\b", "LogC4"), (r"\blog[\s-]?c\b", "LogC3"), (r"apple\s*log", "Apple Log"), (r"s-?log\s*3|slog3", "S-Log3"), (r"v-?log", "V-Log"), (r"d-?log", "D-Log"), (r"l-?log", "L-Log"),
          (r"log3g10", "RED Log3G10"), (r"film\s*gen\s*5|gen\s*5\s*film|bmd\s*film", "BMD Film Gen5"), (r"\bhlg\b|arib-std-b67", "HLG"), (r"gp-?log", "GoPro GP-Log"), (r"canon\s*log|c-?log", "Canon Log")]
RAW_LOG = {"braw": "BMD Film Gen5", "r3d": "RED Log3G10", "arri": "LogC4"}


REC709_TRANSFERS = ("bt709", "smpte170m", "bt470bg", "iec61966-2-1", "iec61966-2-4", "bt1361e")


def is_rec709(tech, log_name=None, baked=False):
    """True when the file itself says it is a normal display picture (transfer bt709 / sRGB / BT.601 class) and no log was detected. Such a clip needs no LUT, which is not the same as
    'no LUT was found' (a GoPro HERO8 in its standard profile, most phones and cameras in a Rec.709 profile). A missing transfer tag proves nothing, so it stays False."""
    if baked or log_name:
        return False
    return str((tech or {}).get("transfer") or "").strip().lower() in REC709_TRANSFERS


def detect_log(tech, fam="ffmpeg", profile_id=None):
    """-> (log name or None, basis). Only what the file or the camera really says; the page can still pick any LUT by hand."""
    t = tech or {}
    if fam in RAW_LOG:
        return RAW_LOG[fam], "RAW format"
    fields = [str(t.get(k) or "").lower() for k in ("transfer", "look", "profile", "software", "model", "camera", "make", "codec")]
    for rx, name in TOKENS:
        if any(re.search(rx, f) for f in fields):                       # one field at a time: "Apple Log" then "Constrained Baseline" must not read as "log c"
            return name, "file metadata"
    make = (str(t.get("make") or "") + " " + str(t.get("camera") or "")).lower()
    if profile_id == "arri" or "arri" in make:
        return ("LogC4" if any("alexa 35" in f for f in fields) else "LogC3"), "assumed from camera"
    return None, None
