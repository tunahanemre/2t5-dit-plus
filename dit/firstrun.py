"""First-run check of 2T5 DIT+ (2026-11-08): what this Mac needs, what is missing, and how to get it. Contract and wording rules: docs/first-run.md.

Nothing here polls. A check runs when the page asks (GET /api/setup/deps), and a short cache (60 s) keeps /api/state cheap. Every probe is offline, read-only and
never starts a prompt (no volume is listed, no password is read, no installer is launched). Nothing runs with sudo. Only items whose `how.kind` is "auto" can be installed
by the app, and only through the existing job queue (pjob kind "setup"): progress, Stop, checksum check, audit line.

Nothing assumes one particular studio: no drive names, no hub, no private secrets folder. Everything is looked up from this Mac's own standard places.

The first-run marker is a file on this Mac's INTERNAL disk (`<STATE_DIR>/setup.json`), tied to the hardware id of the Mac. Rows that sync from the other Mac never touch it, and
a copy of the file on another Mac (backup, migration) does not count there because the hardware id differs."""
from __future__ import annotations
import glob, hashlib, importlib, importlib.util, json, os, platform, re, shutil, socket, subprocess, sys, threading, time, urllib.error, urllib.request, zipfile
from . import config, db, decoders, meta, audit

NAME = "2T5 DIT+"
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_TTL = 60.0
KEYCHAIN_SERVICE = "2T5 DIT+ slate AI"        # one generic-password item per provider; account = the provider name: claude | gemini | openai | local (same as dit/slateai.py, which stores them)
KEYCHAIN_ACCOUNTS = {"claude": "claude", "gemini": "gemini", "openai": "openai", "local": "local"}
AI_PROVIDERS = ("none", "claude", "gemini", "openai", "local")       # = dit/slateai.PROVIDERS (setting slate_ai_provider); slate_ai_mode is cli | api_key. The ChatGPT command line tool is called `codex`.

SETTINGS = {
    "removable": "x-apple.systempreferences:com.apple.preference.security?Privacy_RemovableVolumes",
    "fda": "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles",
    "local_network": "x-apple.systempreferences:com.apple.preference.security?Privacy_LocalNetwork",
    "notifications": "x-apple.systempreferences:com.apple.Notifications-Settings.extension",
    "software_update": "x-apple.systempreferences:com.apple.Software-Update-Settings.extension",
}
IN_APP_SLATES = "app:setup/slates"             # a settings link that starts with app: opens this screen inside 2T5 DIT+, not a macOS pane


class SetupError(Exception):
    """A plain-English reason an install did not happen. `needs` names another item to fix first."""
    def __init__(self, msg, needs=None):
        super().__init__(msg)
        self.needs = needs


# ---------------------------------------------------------------------------------------------------------------- seams (tests replace these)
def _exists(p):
    return os.path.exists(p)


def _is_exe(p):
    return os.path.isfile(p) and os.access(p, os.X_OK)


def _read1(p):
    """Read one byte (Full Disk Access probe: macOS answers PermissionError, it never shows a prompt for this)."""
    with open(p, "rb") as f:
        f.read(1)


def _spec(name):
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _cmd_env(argv):
    """The Tailscale CLI needs TAILSCALE_BE_CLI=1 under launchd's bare environment (else it tries to start its GUI and fails); every other command keeps the plain environment."""
    if argv and os.path.basename(str(argv[0])).lower() == "tailscale":
        return {**os.environ, "TAILSCALE_BE_CLI": "1"}
    return None


def _cmd(argv, timeout=5):
    """-> (returncode, text) or None when it could not run. Never raises."""
    try:
        r = subprocess.run(argv, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL, env=_cmd_env(argv))
        return r.returncode, (r.stdout + r.stderr).decode(errors="replace").strip()
    except (OSError, subprocess.SubprocessError):
        return None


def _mac_ver():
    return platform.mac_ver()[0] or "0"


def _arch():
    return platform.machine()


def _home():
    return os.path.expanduser("~")


def _which(name, extra=()):
    dirs = list(extra) + [os.path.join(_home(), ".local", "bin"), "/opt/homebrew/bin", "/usr/local/bin", os.path.join(_home(), ".npm-global", "bin"), os.path.join(_home(), ".bun", "bin"),
                          os.path.join(_home(), ".volta", "bin"), os.path.join(_home(), ".claude", "local")] + sorted(glob.glob(os.path.join(_home(), ".nvm", "versions", "node", "*", "bin")))
    for d in dirs:
        p = os.path.join(d, name)
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return shutil.which(name)


_ver_cache = {}


def _version_of(path, args=("--version",)):
    try:
        key = (path, os.stat(path).st_mtime_ns)
    except OSError:
        return None
    if key not in _ver_cache:
        r = _cmd([path, *args], 8)
        m = re.search(r"\d+(?:\.\d+)+", r[1]) if r and r[0] == 0 else None
        _ver_cache[key] = m.group(0) if m else None
    return _ver_cache[key]


def _major(v):
    try:
        return int(str(v).split(".")[0])
    except ValueError:
        return 0


# ---------------------------------------------------------------------------------------------------------------- how
def _how(kind, label, **kw):
    d = {"kind": kind, "label": label}
    d.update({k: v for k, v in kw.items() if v is not None})
    return d


def _auto(label, note):
    return _how("auto", label, action="install", note=note)


def _item(id, name, required, needed_for, status, version=None, found_at=None, how=None, **extra):
    return {"id": id, "name": name, "required": required, "needed_for": needed_for, "status": status, "version": version, "found_at": found_at, "how": how, **extra}


# ---------------------------------------------------------------------------------------------------------------- probes
def _wheelhouse():
    for d in ([config.WHEELHOUSE] if config.WHEELHOUSE else []) + [os.path.join(APP, "wheelhouse")]:
        if glob.glob(os.path.join(d, "*.whl")):
            return d
    return None


def _pins():
    out = {}
    try:
        for ln in open(os.path.join(APP, "requirements.txt")):
            m = re.match(r"^([A-Za-z0-9_.-]+)==([\w.]+)", ln.strip())
            if m:
                out[m.group(1).lower()] = m.group(2)
    except OSError:
        pass
    return out


def _pkg_version(pkg):
    try:
        from importlib import metadata
        return metadata.version(pkg)
    except Exception:
        return None


def _installer_cmd():
    return '/bin/bash "%s"' % os.path.join(APP, "bin", "install.sh")


def _has_installer():
    """False in the downloaded app: it carries its own Python and parts and has no install.sh, so no row may send a person to brew or an installer."""
    return os.path.isfile(os.path.join(APP, "bin", "install.sh"))


def _slate_reader_prebuilt():
    p = os.environ.get("DIT_SLATE_OCR")
    return bool(p) and os.path.isfile(p)


_BUNDLE_FIX = "This copy of 2T5 DIT+ is incomplete. Download 2T5 DIT+ again from where you got it and replace this one."


def _py_how(pkgs):
    if _wheelhouse():
        return _auto("Install the missing program parts", "Installs the parts that are already on this Mac, no internet needed.")
    if not _has_installer():
        return _how("info", "Download 2T5 DIT+ again", note=_BUNDLE_FIX)
    return _how("command", "Run the installer again", command=_installer_cmd(), note="Paste this in Terminal. It puts the missing program parts back.")


def p_python_runtime():
    v = "%d.%d.%d" % sys.version_info[:3]
    st = "ok" if sys.version_info >= (3, 11) else "outdated"
    how = (_how("command", "Install Python", command="brew install python@3.12", note="Python 3.11 or newer runs the program. Install Homebrew from brew.sh first if you do not have it, then run the 2T5 DIT+ installer again.")
           if _has_installer() else _how("info", "Download 2T5 DIT+ again", note="Python comes inside 2T5 DIT+. " + _BUNDLE_FIX))
    return _item("python_runtime", "Python", True, ["Everything: this is what runs 2T5 DIT+"], st, v, sys.executable, how)


def p_python_parts():
    need = {"xxhash": "xxhash", "reportlab": "reportlab", "ascmhl": "ascmhl"}
    miss = [n for n, m in need.items() if not _spec(m)]
    ver = ", ".join("%s %s" % (n, _pkg_version(n) or "?") for n in need if n not in miss)
    return _item("python_parts", "Program parts (checksums, reports, MHL)", True, ["Copying cards and checking every file", "Reports", "ASC MHL files"], "missing" if miss else "ok", ver or None,
                 os.path.dirname(os.path.dirname(sys.executable)), _py_how(miss), missing=miss)


def p_python_sync():
    ok = _spec("numpy")
    return _item("python_sync", "Sound sync parts (numpy)", False, ["Matching sound files to clips", "Sound checks"], "ok" if ok else "missing", _pkg_version("numpy") if ok else None, None, _py_how(["numpy"]))


def p_python_aaf():
    ok = _spec("aaf2")
    return _item("python_aaf", "AAF export part (pyaaf2)", False, ["AAF file for Avid"], "ok" if ok else "missing", _pkg_version("pyaaf2") if ok else None, None, _py_how(["pyaaf2"]))


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


_sha_memo = {}


def _sha_cached(path):
    st = os.stat(path)
    k = (path, st.st_mtime_ns, st.st_size)
    if k not in _sha_memo:
        _sha_memo[k] = _sha(path)
    return _sha_memo[k]


def _manifest(path):
    try:
        return json.load(open(path))
    except (OSError, ValueError):
        return {}


def p_ffmpeg():
    man = _manifest(os.path.join(meta.VENDOR, "MANIFEST.json"))
    files = man.get("files") or {}
    states = {}
    for n in ("ffmpeg", "ffprobe"):
        p = os.path.join(meta.VENDOR, n)
        want = (files.get(n) or {}).get("sha256")
        if not os.path.isfile(p):
            states[n] = "missing"
        elif not want:
            states[n] = "broken"
        else:
            try:
                states[n] = "ok" if _sha_cached(p) == want else "broken"
            except OSError:
                states[n] = "broken"
    st = "ok" if all(v == "ok" for v in states.values()) else ("broken" if "broken" in states.values() else "missing")
    return _item("ffmpeg", "Video tools (ffmpeg)", True, ["Previews and player", "Proxies and dailies", "Reading clip details"], st, man.get("version"), meta.VENDOR if st != "missing" else None,
                 _auto("Download and check the video tools", "Downloads two small programs (about 80 MB) from their maker and checks them against the list this app was built with. Needs internet once."))


def _rosetta_needed():
    return _arch() == "arm64"


def p_rosetta():
    if not _rosetta_needed():
        return _item("rosetta", "Rosetta", False, ["RED R3D files"], "ok", None, None, _how("command", "Install Rosetta", command="softwareupdate --install-rosetta --agree-to-license",
                                                                                                       note="Not needed on this Mac."))
    ok = _exists("/Library/Apple/usr/share/rosetta/rosetta") or _exists("/Library/Apple/usr/libexec/oah/libRosettaRuntime")
    return _item("rosetta", "Rosetta", False, ["RED R3D files"], "ok" if ok else "missing", None, "/Library/Apple/usr/share/rosetta" if ok else None,
                 _how("command", "Install Rosetta", command="softwareupdate --install-rosetta --agree-to-license",
                      note="RED's decoder was made for older Macs and needs Rosetta. Paste this in Terminal. macOS asks for your Mac password."))


def _clt_path():
    r = _cmd(["/usr/bin/xcode-select", "-p"], 5)
    if not r or r[0] != 0 or not r[1]:
        return None
    base = r[1].splitlines()[0]
    return base if all(_exists(os.path.join(base, "usr", "bin", t)) for t in ("clang++", "swiftc")) else None


def p_clt():
    p = _clt_path()
    return _item("clt", "Apple Command Line Tools", False, (["Reading clapperboards (slates)"] if not _slate_reader_prebuilt() else []) + ["Blackmagic RAW", "Making the RED decoder ready"], "ok" if p else "missing", None, p,
                 _how("command", "Install the Command Line Tools", command="xcode-select --install", note="Paste this in Terminal. A window from Apple opens: click Install and wait. No password needed."))


def p_apple_vision():
    v = _mac_ver()
    ok = _major(v) >= 13
    return _item("apple_vision", "Apple text reading (Vision)", False, ["Reading clapperboards (slates)"], "ok" if ok else "outdated", v, "built into macOS" if ok else None,
                 _how("settings", "Open Software Update", url=SETTINGS["software_update"], note="Reading text on a slate needs macOS 13 or newer. It comes with macOS, nothing to download here."))


def _dec_item(id, name, fam_label, rel, finder, needs_fam, link):
    path = finder()
    st_v = decoders.vendored(rel)[1]
    if path and st_v in ("ok", "unpinned", "missing"):
        st, vv = "ok", (decoders.tool_version(needs_fam) if path else None)
    elif st_v == "mismatch":
        st, vv, path = "broken", None, decoders.vendored(rel)[0]
    else:
        st, vv = "missing", None
    return _item(id, name, False, [fam_label], st, vv, path,
                 _auto("Download and install %s" % name.split(" (")[0], "Downloads it from its maker, checks it against the list this app was built with, and installs it for you only. No password needed."), pin=st_v)


def p_redline():
    it = _dec_item("redline", "RED decoder (REDline)", "RED R3D files: playing, thumbnails, proxies", decoders.REDLINE_REL, decoders.redline, "r3d", None)
    if it["status"] == "ok" and _rosetta_needed() and p_rosetta()["status"] != "ok":
        it["status"] = "broken"
        it["how"] = _how("command", "Install Rosetta first", command="softwareupdate --install-rosetta --agree-to-license", note="REDline is installed but needs Rosetta to run. Paste this in Terminal.")
    return it


def p_art_cmd():
    return _dec_item("art_cmd", "ARRIRAW decoder (art-cmd)", "ARRIRAW files: playing, thumbnails, proxies", decoders.ARTCMD_REL, decoders.art_cmd, "arri", None)


def p_braw_sdk():
    lib, inc = decoders.braw_lib(), decoders._sdk_include()
    built = decoders.braw_bin(build=False)
    if built or (lib and inc and _clt_path()):
        st, note = "ok", None
    elif lib and not inc:
        st = "broken"
    elif lib:
        st = "broken"
    else:
        st = "missing"
    how = _how("link", "Open the Blackmagic RAW download page", url="https://www.blackmagicdesign.com/developer/products/braw/sdk-and-software",
               note="Install the free Blackmagic RAW Player and the Blackmagic RAW SDK from this page (both are installers that ask for your Mac password). We build our own small reader from the SDK the first time it is needed.")
    if st == "broken":
        how["note"] = ("The Player is here but the SDK folder is missing. " if lib and not inc else "The Blackmagic files are here but the Command Line Tools are missing: install those first. ") + how["note"]
    return _item("braw_sdk", "Blackmagic RAW SDK", False, ["Blackmagic RAW (.braw): playing, thumbnails, proxies, slates"], st, None, lib, how)


def _providers():
    """The slate-reading AIs this Mac could use: command line tools (claude, gemini, codex for openai) and keys kept in the Keychain. Looks only in standard places.
    Ids are the provider names of the slate side (claude | gemini | openai | local)."""
    out = []
    specs = [("claude", "Claude", "https://docs.claude.com/en/docs/claude-code/setup", "claude",
              lambda: _exists(os.path.join(_home(), ".claude", ".credentials.json")) or _keychain("Claude Code-credentials", None) or bool(os.environ.get("ANTHROPIC_API_KEY"))),
             ("gemini", "Gemini", "https://github.com/google-gemini/gemini-cli", "gemini",
              lambda: _exists(os.path.join(_home(), ".gemini", "oauth_creds.json")) or bool(os.environ.get("GEMINI_API_KEY"))),
             ("openai", "ChatGPT (Codex)", "https://github.com/openai/codex", "codex",
              lambda: _exists(os.path.join(_home(), ".codex", "auth.json")) or bool(os.environ.get("OPENAI_API_KEY")))]
    for pid, name, url, exe, signed in specs:
        path = _which(exe)
        key = _keychain(KEYCHAIN_SERVICE, KEYCHAIN_ACCOUNTS[pid])
        sin = bool(path and signed())
        if pid == "claude" and path:                         # a credentials file can be left behind after a logout: the tool itself knows (`claude auth status` prints {"loggedIn": ...}, no network)
            r = _cmd([path, "auth", "status"], 8)
            try:
                if r and r[0] in (0, 1):
                    sin = bool(json.loads(r[1]).get("loggedIn"))
            except (ValueError, AttributeError, TypeError):
                pass
        out.append({"id": pid, "name": name, "installed": bool(path), "signed_in": sin, "has_key": key, "usable": bool(sin or key), "found_at": path, "cli": exe,
                    "version": _version_of(path) if path else None,
                    "how": _how("link", "Open the %s install page" % name, url=url, note="Install it, then open Terminal, type %s and sign in." % exe)})
    try:
        base = (db.get_setting("slate_ai_base_url", "") or "").strip()
    except Exception:
        base = ""
    out.append({"id": "local", "name": "A local model server", "installed": False, "signed_in": False, "has_key": _keychain(KEYCHAIN_SERVICE, KEYCHAIN_ACCOUNTS["local"]),
                "usable": bool(base), "found_at": base or None, "cli": None, "version": None,        # not probed over the network here: usable = an address is set (Test in Setup: Slates proves it)
                "how": _how("settings", "Open Setup: Slates", url=IN_APP_SLATES, note="Type the address of an Ollama or LM Studio server in Setup: Slates.")})
    return out


def _keychain(service, account):
    argv = ["/usr/bin/security", "find-generic-password", "-s", service] + (["-a", account] if account else [])
    r = _cmd(argv, 5)
    return bool(r and r[0] == 0)


def p_slate_ai():
    prov = _providers()
    try:
        chosen = (db.get_setting("slate_ai_provider", "none") or "none").strip().lower()
        mode = (db.get_setting("slate_ai_mode", "cli") or "cli").strip().lower()
    except Exception:
        chosen, mode = "none", "cli"
    if chosen not in AI_PROVIDERS:
        chosen = "none"
    if mode not in ("cli", "api_key"):
        mode = "cli"
    by = {p["id"]: p for p in prov}
    name = "Slate reading AI"
    nf = ["Reading clapperboards with an AI (scene, shot, take)"]
    pick = _how("settings", "Open Setup: Slates", url=IN_APP_SLATES, note="Choose which AI reads your slates.")
    extra = dict(providers=prov, chosen=(None if chosen == "none" else chosen), mode=mode)
    if chosen == "none":                                     # nothing chosen: nothing is ever sent. The item says what this Mac could use.
        real = [p for p in prov if p["id"] != "local"]
        use = next((p for p in real if p["usable"]), None)
        if use:
            return _item("slate_ai", name, False, nf, "ok", use["version"], use["found_at"], pick, **extra)
        inst = next((p for p in real if p["installed"]), None)
        if inst:
            how = _how("settings", "Open Setup: Slates", url=IN_APP_SLATES, note="%s is installed but not signed in. Open Terminal, type %s and sign in, or add a key in Setup: Slates." % (inst["name"], inst["cli"]))
            return _item("slate_ai", name, False, nf, "broken", inst["version"], inst["found_at"], how, **extra)
        how = dict(prov[0]["how"])
        how["note"] = "Slate reading with an AI needs one of Claude, Gemini or ChatGPT (Codex) on this Mac, or a key saved in Setup: Slates. Use whichever you already have. " + how["note"]
        return _item("slate_ai", name, False, nf, "missing", None, None, how, **extra)
    p = by[chosen]                                           # one is chosen: it must work the way it was chosen (command line tool signed in | key in the Keychain | a local address)
    ok = p["usable"] if chosen == "local" else (p["signed_in"] if mode == "cli" else p["has_key"])
    if ok:
        return _item("slate_ai", name, False, nf, "ok", p["version"] if mode == "cli" else None, p["found_at"], pick, **extra)
    if mode == "cli" and p["installed"]:
        how = _how("settings", "Open Setup: Slates", url=IN_APP_SLATES, note="%s is installed but not signed in. Open Terminal, type %s and sign in, or add a key in Setup: Slates." % (p["name"], p["cli"]))
        return _item("slate_ai", name, False, nf, "broken", p["version"], p["found_at"], how, **extra)
    if mode == "api_key":
        how = _how("settings", "Open Setup: Slates", url=IN_APP_SLATES, note="Add your %s key in Setup: Slates. It is kept in this Mac's Keychain." % p["name"])
        return _item("slate_ai", name, False, nf, "missing", None, None, how, **extra)
    how = dict(p["how"])
    how["note"] = "%s is chosen for slate reading but is not on this Mac. %s" % (p["name"], how["note"])
    return _item("slate_ai", name, False, nf, "missing", None, None, how, **extra)


_ts_cache = {"t": 0, "v": None}


def p_tailscale():
    cands = ["/Applications/Tailscale.app/Contents/MacOS/Tailscale", "/opt/homebrew/bin/tailscale", "/usr/local/bin/tailscale"]
    path = next((c for c in cands if _is_exe(c)), None)
    nf = ["Sharing with your other Mac or a group when you are not on the same Wi-Fi"]
    link = _how("link", "Open the Tailscale download page", url="https://tailscale.com/download/mac", note="Free for personal use. Only needed to reach another Mac away from the same Wi-Fi.")
    if not path:
        return _item("tailscale", "Tailscale", False, nf, "missing", None, None, link)
    if time.time() - _ts_cache["t"] > CACHE_TTL or _ts_cache.get("p") != path:
        r = _cmd([path, "status", "--json"], 4)
        try:
            _ts_cache.update(t=time.time(), p=path, v=json.loads(r[1]).get("BackendState") if r and r[0] == 0 else None)
        except ValueError:
            _ts_cache.update(t=time.time(), p=path, v=None)
    state = _ts_cache["v"]
    if state == "Running":
        return _item("tailscale", "Tailscale", False, nf, "ok", _version_of(path), path, link)
    return _item("tailscale", "Tailscale", False, nf, "broken", None, path,
                 _how("command", "Open Tailscale", command="open -a Tailscale", note="Tailscale is installed but not connected. Open it from the menu bar and sign in."))


def p_removable_volumes():
    seen = False
    try:                                                      # evidence = a card THIS Mac copied; rows synced from the other Mac prove nothing here
        from . import node
        seen = any(node.slot() < 0 or node.slot_of(r["id"]) == node.slot() for r in db.q("SELECT id FROM job WHERE state IN ('done','one_copy') ORDER BY id DESC LIMIT 200"))
    except Exception:
        seen = False
    return _item("removable_volumes", "Permission to read cards and drives", True, ["Copying cards", "Checking copies"], "ok" if seen else "unknown", None, None,
                 _how("settings", "Open Privacy settings", url=SETTINGS["removable"], note="The first time you plug in a card, macOS asks to let Python read removable drives: click Allow. If you clicked Don't Allow, switch 2T5 DIT+ on in this list (it may be listed as Python)."))


def p_full_disk_access():
    p = os.path.join(_home(), "Library", "Safari", "Bookmarks.plist")
    try:
        _read1(p)
        st = "ok"
    except PermissionError:
        st = "missing"
    except OSError:
        st = "unknown"
    return _item("full_disk_access", "Full Disk Access", False, ["Only if macOS still blocks a card after you allowed removable drives"], st, None, None,
                 _how("settings", "Open Privacy settings", url=SETTINGS["fda"], note="Most people do not need this. If a card still cannot be read, switch 2T5 DIT+ on in this list (it may be listed as Python)."))


def p_local_network():
    if _major(_mac_ver()) < 15:
        st = "ok"
    else:
        st = "unknown"
    return _item("local_network", "Permission to find other Macs on your Wi-Fi", False, ["Sharing with your other Mac or a group on the same Wi-Fi"], st, None, None,
                 _how("settings", "Open Privacy settings", url=SETTINGS["local_network"], note="macOS 15 and newer asks once. If sharing on the same Wi-Fi does not work, switch 2T5 DIT+ on in this list (it may be listed as Python)."))


def p_notifications():
    return _item("notifications", "Notifications", False, ["A message when the app cannot start"], "unknown", None, None,
                 _how("settings", "Open Notification settings", url=SETTINGS["notifications"], note="2T5 DIT+ sends these through macOS. If you never see one when something goes wrong, switch Script Editor on in this list."))


PROBES = [p_python_runtime, p_python_parts, p_ffmpeg, p_removable_volumes, p_python_sync, p_python_aaf, p_clt, p_apple_vision, p_rosetta, p_redline, p_art_cmd, p_braw_sdk, p_slate_ai, p_tailscale, p_local_network,
          p_full_disk_access, p_notifications]
REQUIRED_IDS = {"python_runtime", "python_parts", "ffmpeg", "removable_volumes"}
AUTO_IDS = {"ffmpeg", "redline", "art_cmd", "python_parts", "python_sync", "python_aaf"}
PROBE_BY_ID = {f.__name__[2:]: f for f in PROBES}
# feature -> the items it needs (used by gate())
FEATURES = {"r3d": ["rosetta", "redline"], "arri": ["art_cmd"], "braw": ["braw_sdk"], "slate_reading": ["apple_vision", "clt"], "slate_ai": ["slate_ai"], "sound_sync": ["python_sync"],
            "aaf_export": ["python_aaf"], "video_tools": ["ffmpeg"],
            "slate_agents": ["slate_ai"],           # an AI (command line tool, key or local server) reads the slates the built-in reader cannot (the UI asks DITReady.need('agents'))
            "group_sync": ["tailscale"]}            # the other Mac / a group away from the same Wi-Fi (the UI asks DITReady.need('group'))
DECODER_FEATURES = {"r3d", "arri", "braw"}


# ---------------------------------------------------------------------------------------------------------------- the check (cached)
_lock = threading.Lock()
_cache = {"t": 0.0, "items": None}


_need = {"t": 0.0, "v": False}


def invalidate():
    with _lock:
        _cache["t"] = 0.0
        _need["t"] = 0.0


def _run_probe(fn):
    try:
        it = fn()
    except Exception as e:                                   # a probe that breaks says "unknown", never a 500
        pid = fn.__name__[2:]
        it = _item(pid, pid, pid in REQUIRED_IDS, [], "unknown", None, None, _how("command", "Run the installer again", command=_installer_cmd(), note="This check could not run (%s)." % type(e).__name__))
    it["required"] = it["id"] in REQUIRED_IDS
    return it


def items(refresh=False, only_required=False):
    with _lock:
        fresh = _cache["items"] is not None and time.time() - _cache["t"] < CACHE_TTL
        got = _cache["items"]
    if not (fresh and not refresh):
        if only_required:                                    # the cheap path for /api/state: not stored, the full list stays as it was
            return [{**_run_probe(f), "can_install": False, "install": None} for f in PROBES if f.__name__[2:] in REQUIRED_IDS]
        got = [_run_probe(f) for f in PROBES]
        with _lock:
            _cache.update(t=time.time(), items=got)
    inst = _install_states()
    out = []
    for it in got:
        if only_required and it["id"] not in REQUIRED_IDS:
            continue
        out.append({**it, "can_install": it["how"]["kind"] == "auto" and it["id"] in AUTO_IDS and (it["id"] not in ("python_parts", "python_sync", "python_aaf") or bool(_wheelhouse())), "install": inst.get(it["id"])})
    return out


def _install_states():
    try:
        rows = db.q("SELECT id,preset_json,state,reason FROM pjob WHERE kind='setup' ORDER BY id DESC LIMIT 60")
    except Exception:
        return {}
    out = {}
    for r in rows:
        dep = (json.loads(r["preset_json"] or "{}")).get("dep")
        if dep and dep not in out:
            live = {}
            try:
                from . import dailies
                live = dailies.LIVE.get(r["id"]) or {}
            except Exception:
                pass
            out[dep] = {"job_id": r["id"], "state": r["state"], "reason": r["reason"], "pct": live.get("pct"), "phase": live.get("phase")}
    return out


def problems(its):
    """Required items that are missing, broken or outdated (an `unknown` one cannot be proven and never blocks)."""
    return [i for i in its if i["required"] and i["status"] in ("missing", "broken", "outdated")]


# ---------------------------------------------------------------------------------------------------------------- the marker (per Mac)
_mid = {"v": None}


def mac_id():
    if os.environ.get("DIT_MAC_ID"):
        return os.environ["DIT_MAC_ID"]
    if _mid["v"] is None:
        r = _cmd(["/usr/sbin/ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], 5)
        m = re.search(r'"IOPlatformUUID"\s*=\s*"([0-9A-Fa-f-]+)"', r[1]) if r else None
        _mid["v"] = m.group(1) if m else "host:" + socket.gethostname()
    return _mid["v"]


def _marker_path():
    return os.path.join(config.STATE_DIR, "setup.json")


def marker():
    try:
        d = json.load(open(_marker_path()))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) and d.get("mac_id") == mac_id() else None


def first_run():
    return marker() is None


def mark_done():
    its = items(refresh=True)
    miss = [i["id"] for i in problems(its)]
    skipped = [i["id"] for i in its if not i["required"] and i["status"] in ("missing", "broken", "outdated")]
    rec = {"mac_id": mac_id(), "host": socket.gethostname(), "done_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "required_missing": miss, "optional_skipped": skipped}
    if miss:                                                          # "Continue anyway": the person saw the list and went on. The screen stays quiet for exactly these items; a DIFFERENT required item going missing brings it back.
        rec["skipped"] = {"at": rec["done_at"], "items": list(miss)}
    os.makedirs(config.STATE_DIR, exist_ok=True)                    # internal disk, never a guarded volume
    tmp = _marker_path() + ".tmp"
    with open(tmp, "w") as f:
        json.dump(rec, f, indent=1, sort_keys=True)
        f.flush(); os.fsync(f.fileno())
    os.rename(tmp, _marker_path())
    audit.log("setup_done", host=rec["host"], required_missing=miss, optional_skipped=skipped, continued_anyway=bool(miss))
    invalidate()
    return {"ok": True, "first_run": False, "setup_needed": bool(miss), "required_missing": miss, "optional_skipped": skipped, "skipped": bool(miss), "quiet": True}


def skipped_items():
    """Required items the person chose to go on without ('Continue anyway'), [] when none."""
    m = marker() or {}
    s = m.get("skipped") or {}
    return list(s.get("items") or []) if isinstance(s, dict) else []


def needed():
    """For /api/state: this Mac is new, or a required item is missing. Cheap (required probes only, cached), never raises."""
    try:
        if first_run():
            return True
        if time.time() - _need["t"] > CACHE_TTL:
            _need.update(t=time.time(), v=bool([i for i in problems(items(only_required=True)) if i["id"] not in skipped_items()]))      # items the person already continued without stay quiet
        return _need["v"]
    except Exception:
        return False


def mac_info():
    return {"host": socket.gethostname(), "macos": _mac_ver(), "arch": _arch(), "id": mac_id()[:8]}


def deps_doc(refresh=False):
    its = items(refresh=refresh)
    sk = skipped_items()
    return {"mac": mac_info(), "product": NAME, "first_run": first_run(), "setup_needed": first_run() or bool(problems(its)), "skipped": sk, "quiet": not first_run() and not [i for i in problems(its) if i["id"] not in sk], "items": its}


# ---------------------------------------------------------------------------------------------------------------- feature gating
def gate(feature):
    """None when the feature can run; else {error, dep, name, message, how} for the UI ("Needs REDline: Install")."""
    deps = FEATURES.get(feature) or []
    cached = {i["id"]: i["status"] for i in (_cache["items"] or [])}
    for d in deps:
        it = _run_probe(PROBE_BY_ID[d])                       # a fresh look at just this item (cheap): something that went missing later flips here, the screen does not wait for the cache
        if cached.get(d) not in (None, it["status"]):
            invalidate()
        it["can_install"] = it["how"]["kind"] == "auto" and d in AUTO_IDS and (d not in ("python_parts", "python_sync", "python_aaf") or bool(_wheelhouse()))
        if it["status"] in ("missing", "broken", "outdated"):
            return {"error": "needs_decoder" if feature in DECODER_FEATURES else "needs_tool", "feature": feature, "dep": d, "name": it["name"], "status": it["status"],
                    "required": it["required"], "message": "Needs %s." % it["name"], "how": it["how"], "can_install": it["can_install"]}
    return None


def gates():
    return {f: gate(f) for f in FEATURES}


# ---------------------------------------------------------------------------------------------------------------- the installers (auto items only)
def _tmpdir(dep):
    d = os.path.join(config.STATE_DIR, "setup-tmp", "%s-%s" % (dep, time.strftime("%Y%m%d-%H%M%S")))
    os.makedirs(d, exist_ok=True)
    return d


def _stopped(runner):
    if runner.stop_ev.is_set():
        from . import dailies
        raise dailies.Stopped()


def _download(runner, url, dest, sha, label, lo=0.0, hi=1.0):
    """Download with progress and Stop; the file is accepted only when its SHA-256 equals the pinned one. (Tests replace this function.)"""
    req = urllib.request.Request(url, headers={"User-Agent": "2T5-DIT/1.0"})
    h = hashlib.sha256()
    got = 0
    try:
        with urllib.request.urlopen(req, timeout=30) as r, open(dest, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            while True:
                _stopped(runner)
                b = r.read(1 << 20)
                if not b:
                    break
                f.write(b); h.update(b); got += len(b)
                runner.progress.update(pct=lo + (hi - lo) * (got / total if total else 0), bytes=got, phase="Downloading %s" % label)
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        if isinstance(e, OSError) and not isinstance(e, urllib.error.URLError) and getattr(e, "errno", None) not in (None, 54, 60, 61, 64, 65):
            raise SetupError("Could not save the download: %s" % e)
        raise SetupError("The download did not work. Check the internet connection and try again.")
    if h.hexdigest() != sha:
        raise SetupError("The download of %s does not match the checksum this app was built with, so it was not installed." % label)
    return dest


def _exec(runner, argv, label, env=None):
    """Run a helper program; Stop kills it. (Tests replace this function.) -> output tail. Raises SetupError."""
    from . import dailies
    runner.progress["phase"] = label
    try:
        p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env={**os.environ, **(env or {})})
    except OSError as e:
        raise SetupError("Could not start %s: %s" % (os.path.basename(argv[0]), e))
    runner.procs = [p]
    out = p.communicate()[0].decode(errors="replace")
    if runner.stop_ev.is_set():
        raise dailies.Stopped()
    if p.returncode != 0:
        raise SetupError("%s did not finish: %s" % (label, " / ".join(out.strip().splitlines()[-2:])[-200:]))
    return out


def _install_ffmpeg(runner, tmp):
    man = _manifest(os.path.join(meta.VENDOR, "MANIFEST.json"))
    files = man.get("files") or {}
    if not files:
        raise SetupError("The list of video tools (MANIFEST.json) is missing from this copy of the app. Run the installer again.")
    sums = {}
    names = ("ffmpeg", "ffprobe")
    for i, n in enumerate(names):
        want, p = files[n]["sha256"], os.path.join(meta.VENDOR, n)
        if os.path.isfile(p) and _sha(p) == want:
            sums[n] = want
            continue
        z = _download(runner, files[n]["url"], os.path.join(tmp, n + ".zip"), files[n]["zip_sha256"], n, i / 2.0, (i + 0.9) / 2.0)
        runner.progress.update(phase="Unpacking %s" % n)
        with zipfile.ZipFile(z) as zf:
            member = next((m for m in zf.namelist() if os.path.basename(m) == n and not m.endswith("/")), None)
            if not member:
                raise SetupError("The %s download does not contain %s." % (n, n))
            ext = os.path.join(tmp, n + ".bin")
            with zf.open(member) as src, open(ext, "wb") as dst:
                shutil.copyfileobj(src, dst)
        if _sha(ext) != want:
            raise SetupError("%s does not match the checksum this app was built with, so it was not installed." % n)
        new = os.path.join(meta.VENDOR, n + ".new")
        shutil.copyfile(ext, new)
        os.chmod(new, 0o755)
        if _sha(new) != want:
            raise SetupError("%s was damaged while copying, so it was not installed." % n)
        os.rename(new, p)                                    # atomic; an old copy is overwritten, never deleted by hand
        sums[n] = want
    meta._vendor_ok.clear()                                  # the rest of the app re-checks the bundled tools
    return sums


def _decoders_home():
    return os.environ.get("DIT_DECODERS_DIR") or os.path.join(_home(), "Library", "Application Support", "2T5-DIT", "decoders")


def _swap_in(newdir, final):
    if os.path.isdir(final):
        os.rename(final, "%s.old-%s" % (final, time.strftime("%Y%m%d-%H%M%S")))      # the old copy is moved aside, never deleted
    os.rename(newdir, final)


def _install_arri(runner, tmp):
    man = _manifest(decoders.MANIFEST)
    dl = man["downloads"]["arri"]
    dmg = _download(runner, dl["url"], os.path.join(tmp, "arri.dmg"), dl["sha256"], "ART CMD", 0.0, 0.85)
    mnt = os.path.join(tmp, "mnt")
    os.makedirs(mnt, exist_ok=True)
    D = _decoders_home()
    os.makedirs(D, exist_ok=True)
    _exec(runner, ["/usr/bin/hdiutil", "attach", "-readonly", "-nobrowse", "-noautoopen", "-mountpoint", mnt, dmg], "Opening the ART CMD download")
    try:
        src = next(iter(glob.glob(os.path.join(mnt, "art-cmd_*"))), None)
        if not src:
            raise SetupError("The ART CMD download has an unexpected layout.")
        new = os.path.join(D, "art-cmd.new")
        shutil.copytree(src, new, symlinks=True)
    finally:
        _exec(runner, ["/usr/bin/hdiutil", "detach", mnt], "Closing the download")
    _swap_in(new, os.path.join(D, "art-cmd"))


def _install_redline(runner, tmp):
    if not _clt_path():
        raise SetupError("The RED decoder needs Apple's Command Line Tools to be set up. Install those first.", needs="clt")
    man = _manifest(decoders.MANIFEST)
    dl = man["downloads"]["r3d"]
    pkg = _download(runner, dl["url"], os.path.join(tmp, "red.pkg"), dl["sha256"], "REDCINE-X PRO", 0.0, 0.7)
    x = os.path.join(tmp, "x")
    _exec(runner, ["/usr/sbin/pkgutil", "--expand-full", pkg, x], "Unpacking the RED installer")
    runner.progress["pct"] = 0.8
    macos = os.path.join(x, "REDCINE-X_PRO.pkg", "Payload", "REDCINE-X PRO.app", "Contents", "MacOS")
    if not os.path.isfile(os.path.join(macos, "REDline")):
        raise SetupError("REDline was not found inside the RED download.")
    D = _decoders_home()
    os.makedirs(D, exist_ok=True)
    new = os.path.join(D, "redline.new")
    shutil.copytree(macos, new, symlinks=True, ignore=shutil.ignore_patterns("REDCINE-X PRO"))
    os.makedirs(os.path.join(new, "Frameworks"), exist_ok=True)
    for fw in glob.glob(os.path.join(x, "Support_Libs.pkg", "Payload", "Frameworks", "Qt*.framework")):
        shutil.copytree(fw, os.path.join(new, "Frameworks", os.path.basename(fw)), symlinks=True)
    _exec(runner, [sys.executable, "-I", os.path.join(APP, "tools", "relocate_redline.py"), new], "Making REDline ready to run")
    _swap_in(new, os.path.join(D, "redline"))


def _install_wheels(runner, tmp, pkgs):
    wh = _wheelhouse()
    if not wh:
        raise SetupError("The program parts are not on this Mac. Run the installer again.")
    pins = _pins()
    reqs = ["%s==%s" % (p, pins[p.lower()]) if p.lower() in pins else p for p in pkgs]
    _exec(runner, [sys.executable, "-m", "pip", "install", "--no-index", "--find-links", wh, "--disable-pip-version-check", "-q", *reqs], "Installing program parts")
    importlib.invalidate_caches()
    return {p: _pkg_version(p) for p in pkgs}


def _verify(dep):
    """After an install: the same probe must now say ok (cache dropped). -> the item."""
    invalidate()
    for m in (decoders._cache,):
        m.clear()
    return _run_probe(PROBE_BY_ID[dep])


def run_install(dep, runner):
    """Worker entry for a pjob of kind 'setup'. -> {ok, reason, bytes, secs}. Never installs anything that is not an auto item."""
    from . import dailies
    t0 = time.time()
    if dep not in AUTO_IDS:
        return {"ok": False, "reason": "This item cannot be installed by the app."}
    tmp = _tmpdir(dep)
    audit.log("setup_install_start", dep=dep)
    try:
        if dep == "ffmpeg":
            detail = _install_ffmpeg(runner, tmp)
        elif dep == "art_cmd":
            _install_arri(runner, tmp); detail = {}
        elif dep == "redline":
            _install_redline(runner, tmp); detail = {}
        elif dep == "python_parts":
            detail = _install_wheels(runner, tmp, ["xxhash", "reportlab", "ascmhl"])
        elif dep == "python_sync":
            detail = _install_wheels(runner, tmp, ["numpy"])
        else:
            detail = _install_wheels(runner, tmp, ["pyaaf2"])
        it = _verify(dep)
        if it["status"] != "ok":
            raise SetupError("It was installed but the check still says %s. The files are checked against the list this app was built with; they did not match." % it["status"])
        runner.progress["pct"] = 1.0
        audit.log("setup_install_done", dep=dep, found_at=it["found_at"], version=it["version"], sha256=detail if isinstance(detail, dict) else None)
        return {"ok": True, "secs": round(time.time() - t0, 1), "reason": None, "bytes": runner.progress.get("bytes") or 0}
    except dailies.Stopped:
        audit.log("setup_install_stopped", dep=dep)
        raise
    except SetupError as e:
        audit.log("setup_install_failed", dep=dep, reason=str(e), needs=e.needs)
        return {"ok": False, "reason": str(e) + ("  (leftover download folder, safe to delete: %s)" % tmp), "needs": e.needs}
    except Exception as e:
        audit.log("setup_install_failed", dep=dep, reason=type(e).__name__)
        return {"ok": False, "reason": "Something went wrong (%s: %s)." % (type(e).__name__, e)}


# ---------------------------------------------------------------------------------------------------------------- API entry points
def queue_install(dep):
    """POST /api/setup/deps/<id>/install -> (status, body)."""
    from . import dailies
    if dep not in PROBE_BY_ID:
        return 404, {"error": "no such item: %s" % dep}
    it = next((i for i in items(refresh=True) if i["id"] == dep), None)
    if dep not in AUTO_IDS or it["how"]["kind"] != "auto":
        return 409, {"error": "%s cannot be installed by the app: %s" % (it["name"], it["how"].get("note") or it["how"]["label"]), "how": it["how"]}
    if not it["can_install"]:
        return 409, {"error": "Not possible on this Mac right now.", "how": it["how"]}
    if it["status"] == "ok":
        return 200, {"ok": True, "already": True, "item": it}
    for r in db.q("SELECT id,preset_json FROM pjob WHERE kind='setup' AND state IN ('queued','running','paused','stopped') ORDER BY id"):
        if (json.loads(r["preset_json"] or "{}")).get("dep") == dep:
            return 200, {"ok": True, "job_id": r["id"], "job": dailies.job_view(r["id"]), "already_queued": True}
    pid = create_job(dep, it["name"])
    return 200, {"ok": True, "job_id": pid, "job": dailies.job_view(pid)}


def create_job(dep, name):
    from . import dailies
    pos = db.one("SELECT COALESCE(MIN(pos),1)-1 p FROM pjob WHERE state IN ('queued','running','paused','stopped')")["p"]     # an install goes first: it is something the person is waiting on
    pid = db.run("INSERT INTO pjob(name,kind,preset_json,dest_json,state,pos,created,auto) VALUES(?,?,?,?,?,?,?,?)",
                 ("Install " + name, "setup", json.dumps({"dep": dep, "name": name}), "{}", "queued", pos, db.now(), 0))
    db.run("INSERT OR IGNORE INTO pjob_clip(pjob,job_id,rel,state) VALUES(?,?,?,?)", (pid, 0, dep, "queued"))
    dailies.WORKER and dailies.WORKER.wake()
    return pid


# ---------------------------------------------------------------------------------------------------------------- docs/dependencies.md (one source of truth: this file's probes)
# Items whose `how` depends on this Mac get a fixed sentence here so the generated page is the same on every machine.
DOC_HOW = {
    "python_parts": "Put in place by the 2T5 DIT+ installer. The app can repair them itself from the copies it keeps (button).",
    "python_sync": "The app installs it itself from the copies it keeps (button).",
    "python_aaf": "The app installs it itself from the copies it keeps (button).",
    "redline": "The app downloads it, checks it and installs it for you only (button). No password. Needs the Command Line Tools and, on Apple Silicon, Rosetta.",
    "slate_ai": "Use whichever you already have: the Claude, Gemini or ChatGPT (Codex) command line tool from its official page, a key saved in Setup: Slates, or a local model server.",
}
DOC_KIND = {"auto": "The app installs it itself (button).", "info": "Included in the app.", "link": "Download page: %s", "settings": "System Settings: %s", "command": "Paste in Terminal: `%s`"}


def catalog():
    out = []
    for f in PROBES:
        it = _run_probe(f)
        h = it["how"]
        if it["id"] in DOC_HOW:
            how = DOC_HOW[it["id"]]
        else:
            k = h["kind"]
            arg = h["label"] if k == "settings" else (h.get("url") or h.get("command") or h["label"])
            how = DOC_KIND[k] % arg if "%s" in DOC_KIND[k] else DOC_KIND[k]
        out.append({"id": it["id"], "name": it["name"], "required": it["id"] in REQUIRED_IDS, "needed_for": it["needed_for"], "how": how})
    return out


def render_dependencies_md():
    rows = catalog()
    L = ["# What 2T5 DIT+ needs on a Mac", "", "Generated from `dit/firstrun.py` (`python3 -m dit.firstrun docs`). Do not edit by hand: a test fails if this page and the code differ.",
         "The first time the app opens on a Mac, and again whenever something goes missing, it shows this list and tells you how to get each item. Nothing needs the 2T5 studio, its drives or its tools.", "",
         "| Name | Required? | Used for | How to get it |", "|---|---|---|---|"]
    for r in rows:
        L.append("| %s | %s | %s | %s |" % (r["name"], "Required" if r["required"] else "Optional", "; ".join(r["needed_for"]), r["how"]))
    L += ["", "Required means the app cannot copy cards or check files without it. Optional means only the named feature needs it; the rest keeps working and the app says \"Needs X: Install\" at the spot where you use it.", ""]
    return "\n".join(L)


if __name__ == "__main__":
    if sys.argv[1:] == ["docs"]:
        p = os.path.join(APP, "docs", "dependencies.md")
        with open(p, "w") as f:
            f.write(render_dependencies_md())
        print("wrote", p)
    else:
        print(json.dumps(deps_doc(refresh=True), indent=1))
