"""Folder browse for every "Browse..." button.

  * GET /api/fs/browse?path=  an in-page folder list for a plain browser: {path, parent, dirs:[{name,path}], volumes:[{name,path}]}. Folders only (never a file name, never a
    file's content); hidden (dot) folders are left out; symbolic links are not followed. `volumes` are the MOUNTED volumes a person may pick from (plus Home): a system volume, an
    excluded volume (config.EXCLUDED_VOLUMES / UUIDs) and the drive-copy volume are not listed AND cannot be browsed into by typing their path (403), so the page can never show
    their contents. The list is read-only: nothing is created, written, opened or deleted.
  * POST /api/fs/choose {start}  the NATIVE macOS folder chooser. The chooser belongs to the app window (the Wails shell answers this route itself and shows the dialog);
    a request that reaches this server instead is a plain browser: 501 {unavailable:true}, and the page opens the in-page browser. With DIT_NO_GUI_OPEN=1 (tests, sandboxes)
    no dialog is ever shown: the answer is a mock path (DIT_FS_CHOOSE_MOCK, or `cancel` to answer {cancelled:true})."""
from __future__ import annotations
import errno, os, re, tempfile, time, unicodedata
from . import audit, choice, config, engine, guard, sysguard, volumes as volmod, wildcards

MAX_DIRS = 2000
ILLEGAL_CHARS = set('/\\:*?"<>|')
ILLEGAL_RE = re.compile(r'[/\\:*?"<>|]+')


class Protected(Exception):
    def __init__(self, msg, *, read_only_view=False):
        super().__init__(msg)
        self.read_only_view = bool(read_only_view)


class BadFolderName(ValueError):
    def __init__(self, msg, fix=""):
        super().__init__(msg)
        self.fix = fix


class DuplicateFolderName(ValueError):
    def __init__(self, msg, suggestion=""):
        super().__init__(msg)
        self.suggestion = suggestion


class UnpluggedDrive(ValueError):
    pass


def volumes_dir():
    v = os.environ.get("DIT_FS_VOLUMES_DIR")
    if v:
        return v
    return config.VOLUMES if os.environ.get("DIT_TEST_MODE") == "1" else "/Volumes"      # test mode: never the real /Volumes


def home():
    return os.environ.get("DIT_FS_HOME") or os.path.expanduser("~")


def _hidden_volume(name, path):
    """True for the volumes a person must never reach from here."""
    if str(name).lower() in config.OFF_LIMITS_VOLUMES or os.path.basename(path.rstrip("/")).lower() in config.OFF_LIMITS_VOLUMES:
        return True
    uuid = guard.volume_uuid(path) if config.EXCLUDED_UUIDS else None
    return bool(guard.silent_system(name, os.path.basename(path.rstrip("/")), uuid=uuid))


def volumes():
    """Mounted volumes that may be browsed: mount roots under /Volumes, no symlinks (the boot disk shows up there as a link), no system / excluded / drive-copy volume."""
    out = []
    vd = volumes_dir()
    try:
        names = sorted(os.listdir(vd), key=str.casefold)
    except OSError:
        return out
    for n in names:
        if n.startswith("."):
            continue
        p = os.path.join(vd, n)
        if n.lower() in config.OFF_LIMITS_VOLUMES or sysguard.hidden_name(vd, n):                  # off limits: never even stat'ed (A001: the hard stop)
            continue
        if os.path.islink(p) or not os.path.isdir(p) or not guard.ismount(p):
            continue
        if _hidden_volume(n, p):
            continue
        out.append({"name": n, "path": p})
    return out


def _check(path):
    """realpath of an allowed folder, or Protected / ValueError / FileNotFoundError."""
    if not isinstance(path, str) or "\0" in path:
        raise ValueError("path is a folder path")
    p = os.path.realpath(os.path.expanduser(path)) if path else os.path.realpath(home())
    if not os.path.isdir(p):
        raise FileNotFoundError("that folder does not exist")
    vd = os.path.realpath(volumes_dir())
    if p == vd:
        return p
    if p.startswith(vd + os.sep):
        name = p[len(vd) + 1:].split(os.sep)[0]
        root = os.path.join(vd, name)
        if _hidden_volume(name, root):
            raise Protected("this drive is protected: its folders are not shown here")
    return p


def browse(path=""):
    p = _check(path)
    vd = os.path.realpath(volumes_dir())
    dirs = []
    if p == vd:
        dirs = [{"name": v["name"], "path": v["path"]} for v in volumes()]
    else:
        try:
            with os.scandir(p) as it:
                for e in it:
                    if e.name.startswith("."):
                        continue
                    try:
                        if e.is_dir(follow_symlinks=False):
                            dirs.append({"name": e.name, "path": e.path})
                    except OSError:
                        continue
        except PermissionError:
            raise Protected("this folder can not be opened (no permission)")
        dirs.sort(key=lambda d: d["name"].casefold())
    parent = os.path.dirname(p) if p != "/" else None
    if parent and p.startswith(vd + os.sep) and parent == vd:
        parent = vd                                               # a volume's parent is the volume list
    vols = [{"name": "Home", "path": os.path.realpath(home())}] + volumes()
    return {"path": p, "parent": parent, "dirs": dirs[:MAX_DIRS], "truncated": len(dirs) > MAX_DIRS, "volumes": vols}


def choose(start=""):
    """-> (status, body)."""
    if os.environ.get("DIT_NO_GUI_OPEN"):
        m = os.environ.get("DIT_FS_CHOOSE_MOCK") or os.path.join(tempfile.gettempdir(), "dit-chosen-folder")
        if m == "cancel":
            return 200, {"cancelled": True, "mock": True}
        return 200, {"path": m, "mock": True}
    return 501, {"error": "The folder chooser belongs to the 2T5 DIT+ window. In a browser, use the folder list instead.", "unavailable": True}


# ---- manual folder creation & rename in the file browser (feat/browser-mkdir) -------------------------------------------------------
CARD_READONLY_MSG = "Camera cards are read-only in DIT+: nothing is ever written to a card."
OFF_LIMITS_MSG = "This drive is Off limits: DIT+ never reads or writes to it."
BOOT_DISK_MSG = "Folders can only be created on a plugged-in drive, never on this Mac's system disk."
TAILNET_RO_MSG = "Read-only view: create folders on the Mac itself."
UNPLUGGED_MSG = "Plug the drive in to create folders."
IGNORE_CONFIRM_MSG = "This drive is set to Ignore. Create the folder anyway?"


def _fold(name):
    return unicodedata.normalize("NFC", name or "").casefold()


def _truncate_name(s, max_utf8=240, max_u16=240):
    out = []
    b8 = u16 = 0
    for ch in s:
        c8 = len(ch.encode("utf-8"))
        c16 = len(ch.encode("utf-16-le")) // 2
        if b8 + c8 > max_utf8 or u16 + c16 > max_u16:
            break
        out.append(ch)
        b8 += c8
        u16 += c16
    return "".join(out)


def clean_folder_name(raw, existing_folded=None):
    """Turn any raw user string into a valid macOS + exFAT folder name (and non-colliding when `existing_folded` is given)."""
    s = unicodedata.normalize("NFC", str(raw or ""))
    s = "".join(ch for ch in s if ord(ch) >= 32 and ord(ch) != 0x7F and unicodedata.category(ch) not in ("Cc", "Cf"))
    s = ILLEGAL_RE.sub("-", s)
    s = re.sub(r"\s*-\s*", "-", s) if any(c in str(raw or "") for c in ILLEGAL_CHARS) else s
    s = s.lstrip(".").strip().rstrip(".").strip()
    if not s or s in (".", ".."):
        s = "New folder"
    if wildcards.reserved(s):
        head, dot, tail = s.partition(".")
        s = head + "-folder" + (dot + tail if dot else "")
    if len(s.encode("utf-8")) > 255 or len(s.encode("utf-16-le")) // 2 > 255:
        s = _truncate_name(s).rstrip(".").strip() or "New folder"
        if wildcards.reserved(s):
            head, dot, tail = _truncate_name(s, 220, 220).rstrip(".").strip().partition(".")
            s = (head or "New") + "-folder" + (dot + tail if dot else "")
    if existing_folded and _fold(s) in existing_folded:
        s = suggest_unique_name(s, existing_folded)
    return s


def suggest_unique_name(name, existing_folded):
    """Offer 'name (2)', 'name (3)', ... for an existing folder/file name."""
    nfc = unicodedata.normalize("NFC", str(name or "").strip()) or "New folder"
    m = re.match(r"^(.*?) \((\d+)\)$", nfc)
    stem = m.group(1) if m else nfc
    n = max(2, (int(m.group(2)) + 1) if m else 2)
    while True:
        cand = "%s (%d)" % (stem, n)
        if len(cand.encode("utf-8")) > 255:
            stem = _truncate_name(stem, 230, 230).rstrip(".").strip() or "New folder"
            cand = "%s (%d)" % (stem, n)
        if _fold(cand) not in existing_folded:
            return cand
        n += 1


def validate_folder_name(raw, existing_folded=None):
    """Return NFC-normalised `name` when legal on macOS and exFAT, or raise BadFolderName(message, fix=...)."""
    if not isinstance(raw, str):
        raise BadFolderName("Enter a folder name.", fix=clean_folder_name("", existing_folded))
    nfc = unicodedata.normalize("NFC", raw)
    fix = clean_folder_name(nfc, existing_folded)
    if not nfc or not nfc.strip():
        raise BadFolderName("Enter a folder name.", fix=fix)
    if nfc.strip() in (".", ".."):
        raise BadFolderName("“.” and “..” cannot be used as a folder name. Try “%s”." % fix, fix=fix)
    if any(ord(ch) < 32 or ord(ch) == 0x7F or unicodedata.category(ch) in ("Cc", "Cf") for ch in nfc):
        raise BadFolderName("Folder names cannot contain control or invisible characters. Try “%s”." % fix, fix=fix)
    bad = [ch for ch in ('/', '\\', ':', '*', '?', '"', '<', '>', '|') if ch in nfc]
    if bad:
        shown = " ".join("“%s”" % c for c in bad)
        raise BadFolderName("Cannot use %s in a folder name on macOS or exFAT. Try “%s”." % (shown, fix), fix=fix)
    if nfc.startswith("."):
        raise BadFolderName("Folder names here cannot start with a dot. Try “%s”." % fix, fix=fix)
    if nfc != nfc.strip():
        raise BadFolderName("Folder names on exFAT cannot start or end with a space. Try “%s”." % fix, fix=fix)
    if nfc.endswith("."):
        raise BadFolderName("Folder names on exFAT cannot end with a dot. Try “%s”." % fix, fix=fix)
    if wildcards.reserved(nfc):
        raise BadFolderName("“%s” is a reserved device name on exFAT. Try “%s”." % (nfc, fix), fix=fix)
    if len(nfc.encode("utf-8")) > 255 or len(nfc.encode("utf-16-le")) // 2 > 255:
        raise BadFolderName("Folder name is too long (maximum 255 characters on macOS and exFAT). Try “%s”." % fix, fix=fix)
    return nfc


def _is_off_limits(*names, uuid=None):
    for n in names:
        if n and (guard._in_list(n, config.OFF_LIMITS_VOLUMES) or guard.excluded_name(n, include_ignore=False)):
            return True
    if uuid and guard.excluded_uuid(uuid, include_ignore=False):
        return True
    return False


def _norm_rel(rel):
    if rel is None or rel == "":
        return ""
    if not isinstance(rel, str) or "\x00" in rel or len(rel) > 4096:
        raise ValueError("Invalid folder path.")
    segs = []
    for s in rel.split("/"):
        if s == "":
            continue
        if s in (".", ".."):
            raise ValueError("“..” is not allowed in a folder path.")
        segs.append(s)
    return "/".join(segs)


def _choice_role(v):
    try:
        r = choice.find(v)
        return r["role"] if r else None
    except Exception:
        return None


def _allowed_vol_dirs(hub=None):
    """Raw + realpath pairs of the volume parent directories (`HUB.volumes_dir` in sandboxes, `/Volumes` in production)."""
    hvd = getattr(hub, "volumes_dir", None) if hub is not None else None
    env_fs = os.environ.get("DIT_FS_VOLUMES_DIR")
    if hvd and os.path.realpath(hvd) != os.path.realpath("/Volumes"):
        raws = [hvd] + ([env_fs] if env_fs else [])
    else:
        raws = [volumes_dir(), config.VOLUMES] + ([hvd] if hvd else [])
    out = []
    seen = set()
    for r in raws:
        if not r:
            continue
        rp = os.path.realpath(r).rstrip("/") or "/"
        rr = r.rstrip("/") or "/"
        if (rr, rp) not in seen:
            seen.add((rr, rp))
            out.append((rr, rp))
    return out


def mkdir_policy_for_drive(d, hub=None, read_only=False):
    """What `/api/index/drives` tells the browser toolbar for one indexed drive `d`: `{ok, confirm, why}`. Never stats an Off-limits drive."""
    if read_only:
        return {"ok": False, "confirm": None, "why": TAILNET_RO_MSG}
    name = d.get("name") or ""
    uuid = d.get("uuid")
    role = d.get("role") or guard.role_of(uuid, name)
    if role == "off_limits" or _is_off_limits(name, uuid=uuid):
        return {"ok": False, "confirm": None, "why": OFF_LIMITS_MSG}
    blocked_card = choice.name_blocked(name) is not None
    if (role == "card" and not blocked_card) or d.get("kind_label") == "card" or (d.get("kind") == "card" and role not in ("target", "ignore") and not blocked_card):
        return {"ok": False, "confirm": None, "why": CARD_READONLY_MSG}
    mount = d.get("mount") or ""
    if mount:
        mbase = os.path.basename(mount.rstrip("/"))
        if _is_off_limits(mbase):
            return {"ok": False, "confirm": None, "why": OFF_LIMITS_MSG}
    if not d.get("attached") or not mount or os.path.islink(mount) or not os.path.isdir(mount) or not guard.ismount(mount):
        return {"ok": False, "confirm": None, "why": UNPLUGGED_MSG}
    if guard._is_boot(mount):
        return {"ok": False, "confirm": None, "why": BOOT_DISK_MSG}
    if any(guard.is_drive_copy(n) for n in (name, os.path.basename(mount.rstrip("/"))) if n) and not guard.drive_copy_enabled():
        return {"ok": False, "confirm": None, "why": guard.PROTECTED_DRIVE_TEXT}
    hv = (hub.vols.get(mount) if hub and getattr(hub, "vols", None) else None) or {}
    if hv.get("kind") == "card":
        return {"ok": False, "confirm": None, "why": CARD_READONLY_MSG}
    if role not in ("target", "ignore") and not blocked_card and not guard.never_card_reason(mount, name) and not guard.sentinel_of(mount) and volmod.is_card_root(mount):
        return {"ok": False, "confirm": None, "why": CARD_READONLY_MSG}
    if hub and hub.format_held(mount, hv):
        return {"ok": False, "confirm": None, "why": "This drive is busy with format checks right now."}
    if hv.get("readonly_mount") or not os.access(mount, os.W_OK):
        return {"ok": False, "confirm": None, "why": "This drive is mounted read-only."}
    if role == "ignore":
        return {"ok": True, "confirm": "ignore", "why": ""}
    return {"ok": True, "confirm": None, "why": ""}


def _resolve_target(path, drive_key, *, confirm_ignore=False, precheck_name=None, hub=None, idx=None, read_only=False):
    """Verify every server-side rule and return `(mount, rel_parent, vol_name, dkey, eff_role, v_info)` before touching any directory inside `mount`."""
    if read_only:
        raise Protected(TAILNET_RO_MSG, read_only_view=True)
    if path is not None and (not isinstance(path, str) or "\x00" in path):
        raise ValueError("Invalid folder path.")

    d_row = None
    mount = None
    rel_parent = ""

    if drive_key:
        if not isinstance(drive_key, str) or not drive_key.strip():
            raise ValueError("Invalid drive key.")
        if idx is not None:
            with idx._c() as c:
                r = c.execute("SELECT * FROM ix_drive WHERE key=?", (drive_key.strip(),)).fetchone()
                d_row = dict(r) if r else None
        if not d_row:
            raise FileNotFoundError("Unknown drive.")
        d_name, d_uuid = d_row.get("name") or "", d_row.get("uuid")
        d_role = (idx.role_lookup(d_row) if idx and idx.role_lookup else None) or guard.role_of(d_uuid, d_name)
        if d_role == "off_limits" or _is_off_limits(d_name, uuid=d_uuid):
            raise Protected(OFF_LIMITS_MSG)
        blocked_card = choice.name_blocked(d_name) is not None
        if (d_role == "card" and not blocked_card) or (d_row.get("kind") == "card" and d_role not in ("target", "ignore") and not blocked_card):
            raise Protected(CARD_READONLY_MSG)
        mount = d_row.get("mount") or ""
        if mount and _is_off_limits(os.path.basename(mount.rstrip("/"))):
            raise Protected(OFF_LIMITS_MSG)
        if not d_row.get("attached") or not mount or os.path.islink(mount) or not os.path.isdir(mount) or not guard.ismount(mount):
            raise UnpluggedDrive(UNPLUGGED_MSG)
        p_str = (path or "").strip()
        if p_str.startswith("/"):
            m_clean = mount.rstrip("/")
            m_real = os.path.realpath(mount).rstrip("/")
            if p_str == m_clean or p_str == m_real:
                rel_parent = ""
            elif p_str.startswith(m_clean + "/"):
                rel_parent = _norm_rel(p_str[len(m_clean) + 1:])
            elif p_str.startswith(m_real + "/"):
                rel_parent = _norm_rel(p_str[len(m_real) + 1:])
            else:
                raise Protected("Folder path lies outside the selected drive.")
        else:
            rel_parent = _norm_rel(p_str)
    else:
        p_str = (path or "").strip()
        if not p_str or not p_str.startswith("/"):
            raise ValueError("Folder path must be an absolute path on a mounted drive.")
        raw_segs = [s for s in p_str.split("/") if s != ""]
        if any(s in (".", "..") for s in raw_segs):
            raise ValueError("“..” is not allowed in a folder path.")
        if not raw_segs:
            raise Protected(BOOT_DISK_MSG)
        # Pre-stat Off-limits check on any /Volumes/<seg> or allowed volume root <seg>
        if len(raw_segs) >= 2 and raw_segs[0] == "Volumes" and _is_off_limits(raw_segs[1]):
            raise Protected(OFF_LIMITS_MSG)
        matched_vp = None
        for raw_vp, real_vp in _allowed_vol_dirs(hub):
            for base_vp in (raw_vp, real_vp):
                if p_str == base_vp or p_str == base_vp + "/":
                    raise Protected(BOOT_DISK_MSG)
                if p_str.startswith(base_vp + "/"):
                    rest = p_str[len(base_vp) + 1:]
                    parts = [s for s in rest.split("/") if s != ""]
                    if not parts:
                        raise Protected(BOOT_DISK_MSG)
                    vol_seg = parts[0]
                    if _is_off_limits(vol_seg):
                        raise Protected(OFF_LIMITS_MSG)
                    raw_m = os.path.join(raw_vp, vol_seg)
                    real_parent_m = os.path.join(real_vp, vol_seg)
                    if os.path.islink(raw_m) or os.path.islink(real_parent_m):
                        raise Protected(BOOT_DISK_MSG)
                    matched_vp = real_parent_m
                    rel_parent = _norm_rel("/".join(parts[1:]))
                    break
            if matched_vp:
                break
        if not matched_vp:
            # Check if `p_str` refers to a known unplugged drive in `idx`
            if idx is not None:
                with idx._c() as c:
                    for r in c.execute("SELECT * FROM ix_drive").fetchall():
                        rd = dict(r)
                        rm = (rd.get("mount") or "").rstrip("/")
                        if rm and (p_str == rm or p_str.startswith(rm + "/")):
                            if _is_off_limits(rd.get("name"), uuid=rd.get("uuid")):
                                raise Protected(OFF_LIMITS_MSG)
                            if not rd.get("attached") or not guard.ismount(rm):
                                raise UnpluggedDrive(UNPLUGGED_MSG)
            raise Protected(BOOT_DISK_MSG)
        mount = matched_vp
        if idx is not None:
            with idx._c() as c:
                r = c.execute("SELECT * FROM ix_drive WHERE mount=? ORDER BY attached DESC, last_seen DESC LIMIT 1", (mount,)).fetchone()
                d_row = dict(r) if r else None
        if d_row:
            d_role = (idx.role_lookup(d_row) if idx and idx.role_lookup else None) or guard.role_of(d_row.get("uuid"), d_row.get("name"))
            if d_role == "off_limits" or _is_off_limits(d_row.get("name"), uuid=d_row.get("uuid")):
                raise Protected(OFF_LIMITS_MSG)
            blocked_card = choice.name_blocked(d_row.get("name")) is not None
            if (d_role == "card" and not blocked_card) or (d_row.get("kind") == "card" and d_role not in ("target", "ignore") and not blocked_card):
                raise Protected(CARD_READONLY_MSG)
        if not os.path.isdir(mount) or not guard.ismount(mount):
            raise UnpluggedDrive(UNPLUGGED_MSG)

    # Mount-level hardware & role checks (never reached for Off-limits drives)
    if guard._is_boot(mount):
        raise Protected(BOOT_DISK_MSG)
    hv = (hub.vols.get(mount) if hub and getattr(hub, "vols", None) else None)
    v_info = dict(hv) if hv else (volmod.probe(mount) or {
        "name": os.path.basename(mount.rstrip("/")),
        "volume_name": os.path.basename(mount.rstrip("/")),
        "mount": mount,
        "volume_uuid": guard.volume_uuid(mount),
        "internal": False,
        "disk_image": True,
    })
    vol_name = v_info.get("name") or os.path.basename(mount.rstrip("/"))
    vol_label = v_info.get("volume_name") or vol_name
    v_uuid = v_info.get("volume_uuid") or (d_row.get("uuid") if d_row else None)
    if v_uuid and not v_info.get("volume_uuid"):
        v_info["volume_uuid"] = v_uuid

    eff_role = _choice_role(v_info) or (d_row and idx and idx.role_lookup and idx.role_lookup(d_row)) or guard.role_of(v_uuid, vol_name, vol_label)
    if eff_role == "off_limits" or _is_off_limits(vol_name, vol_label, uuid=v_uuid):
        raise Protected(OFF_LIMITS_MSG)
    if v_info.get("internal") and not v_info.get("disk_image"):
        raise Protected(BOOT_DISK_MSG)
    if any(guard.is_drive_copy(n) for n in (vol_name, vol_label) if n) and not guard.drive_copy_enabled():
        raise Protected(guard.PROTECTED_DRIVE_TEXT)

    blocked_card = choice.name_blocked(vol_name) is not None
    if hv and hv.get("kind") == "card":
        raise Protected(CARD_READONLY_MSG)
    if eff_role == "card" and not blocked_card:
        raise Protected(CARD_READONLY_MSG)
    if d_row and d_row.get("kind") == "card" and eff_role not in ("target", "ignore") and not blocked_card:
        raise Protected(CARD_READONLY_MSG)
    if eff_role not in ("target", "ignore") and not blocked_card and not guard.never_card_reason(mount, vol_name, vol_label) and not guard.sentinel_of(mount) and volmod.is_card_root(mount):
        raise Protected(CARD_READONLY_MSG)
    if hub and hub.format_held(mount, v_info):
        raise Protected("This drive is busy with format checks right now.")
    if v_info.get("readonly_mount") or not os.access(mount, os.W_OK):
        raise Protected("This drive is mounted read-only, so folders cannot be created on it.")

    if eff_role == "ignore" and not confirm_ignore:
        if precheck_name is not None:
            validate_folder_name(precheck_name)
        raise choice.NeedsConfirm(IGNORE_CONFIRM_MSG, "confirm_ignore", "Create anyway")

    dkey = d_row["key"] if d_row else (idx.drive_key_for(v_info) if idx else (v_uuid or "name:" + vol_name))
    return mount, rel_parent, vol_name, dkey, eff_role, v_info, d_row


def _open_parent_fd(mount, rel_parent):
    """Walk from `mount` to `rel_parent` with O_NOFOLLOW | O_DIRECTORY and verify every step stays on `mount`'s device."""
    try:
        cur_fd = os.open(mount, guard._DIRFLAGS)
    except OSError as e:
        raise Protected("Could not open drive: %s" % guard.friendly_oserror(e))
    try:
        base_dev = os.fstat(cur_fd).st_dev
        if base_dev == guard.dev("/"):
            os.close(cur_fd)
            raise Protected(BOOT_DISK_MSG)
        for seg in ([s for s in rel_parent.split("/") if s] if rel_parent else []):
            try:
                nxt = os.open(seg, guard._DIRFLAGS, dir_fd=cur_fd)
            except FileNotFoundError:
                os.close(cur_fd)
                raise FileNotFoundError("That parent folder does not exist on this drive.")
            except OSError as e:
                os.close(cur_fd)
                if e.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise Protected("Symbolic links and files are never followed when creating folders.")
                raise Protected("Could not open parent folder: %s" % guard.friendly_oserror(e))
            os.close(cur_fd)
            cur_fd = nxt
            if os.fstat(cur_fd).st_dev != base_dev:
                os.close(cur_fd)
                raise Protected("Refusing to cross into another mounted filesystem.")
        return cur_fd, base_dev
    except BaseException:
        raise


def _scan_names_folded(dir_fd):
    dup_fd = os.dup(dir_fd)
    with os.scandir(dup_fd) as it:
        return {_fold(e.name) for e in it}


def mkdir(path="", name="", *, drive=None, confirm_ignore=False, hub=None, idx=None, read_only=False):
    """Create one folder inside `path` (or inside `drive` + relative `path`), audit-log it, and record it in `idx`."""
    mount, rel_parent, vol_name, dkey, eff_role, v_info, d_row = _resolve_target(
        path, drive, confirm_ignore=confirm_ignore, precheck_name=name, hub=hub, idx=idx, read_only=read_only
    )
    parent_fd, _base_dev = _open_parent_fd(mount, rel_parent)
    try:
        existing = _scan_names_folded(parent_fd)
        nfc_name = validate_folder_name(name, existing)
        if _fold(nfc_name) in existing:
            sug = suggest_unique_name(nfc_name, existing)
            raise DuplicateFolderName("“%s” already exists in this folder." % nfc_name, suggestion=sug)
        try:
            os.mkdir(nfc_name, 0o777, dir_fd=parent_fd)
        except FileExistsError:
            existing.add(_fold(nfc_name))
            sug = suggest_unique_name(nfc_name, existing)
            raise DuplicateFolderName("“%s” already exists in this folder." % nfc_name, suggestion=sug)
        except OSError as e:
            if e.errno == errno.EROFS:
                raise Protected("This drive is mounted read-only, so folders cannot be created on it.")
            raise ValueError("Could not create folder: %s" % guard.friendly_oserror(e))
        st = os.stat(nfc_name, dir_fd=parent_fd, follow_symlinks=False)
        mtime = int(st.st_mtime)
    finally:
        os.close(parent_fd)

    rel_created = (rel_parent + "/" + nfc_name) if rel_parent else nfc_name
    full_created = os.path.join(mount, rel_created)
    if idx is not None:
        if not d_row:
            dkey = idx.see({**v_info, "name": vol_name, "mount": mount}, "drive")
        idx.add_folder(dkey, rel_created, mtime=mtime, user_created=True)
    audit.log(
        "fs_mkdir",
        drive=vol_name,
        drive_key=dkey,
        path=rel_created,
        full_path=full_created,
        role=eff_role or "backup",
        ignore_confirmed=bool(confirm_ignore and eff_role == "ignore"),
    )
    return {
        "ok": True,
        "drive_key": dkey,
        "folder": {
            "name": nfc_name,
            "path": rel_created,
            "full_path": full_created,
            "mtime": mtime,
            "files": 0,
            "bytes": 0,
            "user_created": True,
        },
    }


def rename(path="", name="", *, drive=None, confirm_ignore=False, hub=None, idx=None, read_only=False):
    """Rename an empty folder that the user created in the browser (`ix_dir.user_created = 1`). Never deletes anything."""
    mount, rel_target, vol_name, dkey, eff_role, _v_info, d_row = _resolve_target(
        path, drive, confirm_ignore=confirm_ignore, precheck_name=name, hub=hub, idx=idx, read_only=read_only
    )
    if not rel_target:
        raise Protected("A drive root cannot be renamed here.")
    if idx is None or not d_row or not idx.is_user_folder(dkey, rel_target):
        raise Protected("Only folders you created here can be renamed.")

    parts = rel_target.split("/")
    old_name = parts[-1]
    rel_parent = "/".join(parts[:-1])
    parent_fd, base_dev = _open_parent_fd(mount, rel_parent)
    try:
        # Verify target is a real directory on the same device and has no user files/subfolders inside
        try:
            target_fd = os.open(old_name, guard._DIRFLAGS, dir_fd=parent_fd)
        except FileNotFoundError:
            raise FileNotFoundError("That folder no longer exists on the drive.")
        except OSError as e:
            if e.errno in (errno.ELOOP, errno.ENOTDIR):
                raise Protected("Symbolic links and files cannot be renamed here.")
            raise ValueError("Could not open folder: %s" % guard.friendly_oserror(e))
        try:
            if os.fstat(target_fd).st_dev != base_dev:
                raise Protected("Refusing to rename a mounted filesystem.")
            with os.scandir(os.dup(target_fd)) as it:
                non_empty = any(not engine.skip(e.name) for e in it)
            if non_empty:
                raise ValueError("Only an empty folder you created can be renamed.")
        finally:
            os.close(target_fd)

        existing = _scan_names_folded(parent_fd)
        existing_others = existing - {_fold(old_name)}
        nfc_name = validate_folder_name(name, existing_others)
        if nfc_name == old_name:
            st = os.stat(old_name, dir_fd=parent_fd, follow_symlinks=False)
            return {
                "ok": True,
                "drive_key": dkey,
                "folder": {
                    "name": nfc_name,
                    "path": rel_target,
                    "full_path": os.path.join(mount, rel_target),
                    "mtime": int(st.st_mtime),
                    "files": 0,
                    "bytes": 0,
                    "user_created": True,
                },
            }
        if _fold(nfc_name) in existing_others:
            sug = suggest_unique_name(nfc_name, existing)
            raise DuplicateFolderName("“%s” already exists in this folder." % nfc_name, suggestion=sug)
        try:
            os.rename(old_name, nfc_name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
        except OSError as e:
            if e.errno == errno.EROFS:
                raise Protected("This drive is mounted read-only.")
            raise ValueError("Could not rename folder: %s" % guard.friendly_oserror(e))
        st = os.stat(nfc_name, dir_fd=parent_fd, follow_symlinks=False)
        mtime = int(st.st_mtime)
    finally:
        os.close(parent_fd)

    new_rel = (rel_parent + "/" + nfc_name) if rel_parent else nfc_name
    full_new = os.path.join(mount, new_rel)
    idx.rename_folder(dkey, rel_target, new_rel, mtime=mtime)
    audit.log(
        "fs_rename",
        drive=vol_name,
        drive_key=dkey,
        old_path=rel_target,
        path=new_rel,
        full_path=full_new,
        role=eff_role or "backup",
        ignore_confirmed=bool(confirm_ignore and eff_role == "ignore"),
    )
    return {
        "ok": True,
        "drive_key": dkey,
        "folder": {
            "name": nfc_name,
            "path": new_rel,
            "full_path": full_new,
            "mtime": mtime,
            "files": 0,
            "bytes": 0,
            "user_created": True,
        },
    }
