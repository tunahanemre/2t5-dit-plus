"""First-run installer for the self-contained 2T5 DIT+ app bundle. The native shell (app/firstrun.go) runs it after the person presses "Set up 2T5 DIT+" on its first-run screen (python -m dit.installer install --yes).

What it does, only after the user said OK (`consent=True`; the module refuses without it):

  1. copies the runtime out of the app bundle (Contents/Resources/runtime) into
        ~/Library/Application Support/2T5 DIT+/runtime
     The copy is written by our own process, so it carries no quarantine flag and it does not move when the user moves or
     re-downloads the .app (a quarantined app run from Downloads is "translocated" to a random read-only path).
  2. writes a user LaunchAgent  ~/Library/LaunchAgents/<label>.plist  that starts the bundled Python on the copied runtime, with
     the data folder, logs and secrets all under the user's own Library. No Homebrew, no repo, no pip.
  3. bootstraps it with launchctl (gui/<uid>) unless `load=False`.

Rules this module keeps:
  * nothing is ever deleted: an older runtime is renamed `runtime.old-<time>`, an uninstalled plist is moved to `removed/`;
  * the data folder (database, reports, thumbnails) is never touched by install or uninstall;
  * everything that touches the machine can be pointed elsewhere (`home`, `label`, `port`, `load`, `runner`) so tests and the
    clean-HOME check run without the real LaunchAgents folder or the real launchd;
  * the plist carries the single-machine defaults the server needs on a stranger's Mac: role "node" slot 0 (no pair, no group), empty
    drive-protection lists (the maintainer's defaults are baked into config.py until the strip lands), tailnet listener off, secrets
    and decoders inside the Application Support folder.

Stdlib only.  CLI:  python -m dit.installer plan|status|install|uninstall [--home H] [--label L] [--port N] [--no-load] [--yes]
"""
from __future__ import annotations
import argparse, hashlib, json, os, plistlib, shutil, subprocess, sys, time

APP_NAME = "2T5 DIT+"
LEGACY_DATA_NAME = "2T5-DIT"          # the maintainer's own Macs: an existing folder of this name is kept, nothing is moved
DEFAULT_LABEL = "com.2t5.dit-server"  # app/app.go starts and kickstarts exactly this label
DEFAULT_PORT = 2560


class InstallError(Exception):
    pass


class ConsentRequired(InstallError):
    pass


class Translocated(InstallError):
    pass


class UnsupportedMac(InstallError):
    pass


def check_supported(machine=None, sysctl=None):
    """2T5 DIT+ ships for Apple silicon only (M1 or later). An Intel Mac gets a plain message and nothing is installed."""
    import platform
    m = machine or platform.machine()
    if m == "arm64":
        return True
    try:                                              # a Python running under Rosetta reports x86_64 on an Apple silicon Mac
        v = sysctl() if sysctl else subprocess.run(["/usr/sbin/sysctl", "-n", "hw.optional.arm64"], capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:
        v = ""
    if v == "1":
        return True
    raise UnsupportedMac("2T5 DIT+ needs a Mac with Apple silicon (M1 or later). This Mac has an Intel processor, so the app cannot run here.")


def _home(home=None):
    return os.path.abspath(home or os.environ.get("DIT_INSTALL_HOME") or os.path.expanduser("~"))


def paths(home=None, label=DEFAULT_LABEL):
    """Every location the installer uses, derived from one home folder."""
    h = _home(home)
    lib = os.path.join(h, "Library")
    legacy = os.path.join(lib, "Application Support", LEGACY_DATA_NAME)
    support = os.path.join(lib, "Application Support", APP_NAME)
    data = legacy if os.path.isdir(legacy) and not os.path.isdir(support) else support       # the old folder wins only if the new one does not exist yet
    return {
        "home": h,
        "support": support,
        "data": data,
        "runtime": os.path.join(support, "runtime"),
        "secrets": os.path.join(support, "secrets"),
        "decoders": os.path.join(support, "decoders"),
        "removed": os.path.join(support, "removed"),
        "state": os.path.join(support, "install.json"),
        "logs": os.path.join(lib, "Logs", APP_NAME),
        "plist": os.path.join(lib, "LaunchAgents", label + ".plist"),
    }


def bundle_runtime_dir(app_path):
    """`<App>.app/Contents/Resources/runtime` for an app path (or for the runtime folder itself). Raises if it is not there."""
    app_path = os.path.abspath(app_path)
    for cand in (app_path, os.path.join(app_path, "Contents", "Resources", "runtime")):
        if os.path.isfile(os.path.join(cand, "python", "bin", "python3.12")) and os.path.isdir(os.path.join(cand, "app")):
            return cand
    raise InstallError("no runtime inside %s (expected Contents/Resources/runtime with python/ and app/)" % app_path)


def check_not_translocated(app_path):
    if "/AppTranslocation/" in os.path.abspath(app_path):
        raise Translocated("macOS is running this app from a temporary read-only copy. Move 2T5 DIT+ to your Applications folder, open it from there, then try again.")


def runtime_version(runtime):
    try:
        with open(os.path.join(runtime, "MANIFEST.json")) as f:
            return json.load(f).get("version")
    except (OSError, ValueError):
        return None


def build_plist(p, label=DEFAULT_LABEL, port=DEFAULT_PORT, extra_env=None):
    """The LaunchAgent as a dict (plistlib writes it). The interpreter is the COPIED bundled Python."""
    rt = p["runtime"]
    env = {
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",          # no Homebrew on a stranger's Mac
        "PYTHONUNBUFFERED": "1",
        "PYTHONNOUSERSITE": "1",
        "PYTHONPATH": os.pathsep.join([os.path.join(rt, "app"), os.path.join(rt, "site-packages")]),
        "DIT_PORT": str(port),
        "DIT_DATA": p["data"],
        "DIT_STATE_DIR": os.path.join(p["support"], "state"),
        "DIT_TELEGRAM_ENV": os.path.join(p["secrets"], "dit-telegram.env"),
        "DIT_REPL_TOKEN_FILE": os.path.join(p["secrets"], "dit-repl.env"),
        "DIT_DECODERS_DIR": p["decoders"],
        "DIT_VENDOR_FFMPEG": os.path.join(rt, "app", "vendor", "ffmpeg"),
        # single-machine first start (server.py main() seeds the role from DIT_ROLE once; the role file wins afterwards)
        "DIT_ROLE": "node",
        "DIT_SLOT": "0",
        "DIT_NODE_RECOVERING": "0",
        # drive-protection lists start EMPTY for a stranger (config.py's own defaults are empty too, and these lines keep them empty even if a
        # variable is set in the user's shell). There is no screen for these lists: they are launch-file variables only.
        "DIT_EXCLUDED_UUIDS": "",
        "DIT_EXCLUDED_VOLUMES": "",
        "DIT_SYSTEM_VOLUMES": "",
        "DIT_DRIVE_COPY_VOLUME": "",
        "DIT_BIND_TAILNET": "1",          # the read-only tailnet listener binds only while Tailscale gives this Mac a tailnet address (server.tailnet_loop); a phone still has to be paired to control
    }
    for var, rel in (("DIT_SLATE_OCR", "dit-slate-ocr"), ("DIT_BRAW2RAW", "braw2raw"), ("DIT_BRAW_FRAME", "dit-braw-frame")):     # prebuilt helpers shipped in the bundle: no compiler on the user's Mac
        f = os.path.join(rt, "app", "bin", rel)
        if os.path.isfile(f):
            env[var] = f
    env.update(extra_env or {})
    return {
        "Label": label,
        "ProgramArguments": [os.path.join(rt, "python", "bin", "python3.12"), os.path.join(rt, "app", "server.py")],
        "EnvironmentVariables": env,
        "WorkingDirectory": p["support"],
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 10,
        "ProcessType": "Interactive",
        "StandardOutPath": os.path.join(p["logs"], "launchd.out.log"),     # launchd needs these on the internal disk
        "StandardErrorPath": os.path.join(p["logs"], "launchd.err.log"),
    }


def plan(app_path=None, home=None, label=DEFAULT_LABEL, port=DEFAULT_PORT):
    """What install() would do, in plain words, for the consent screen. Writes nothing."""
    p = paths(home, label)
    rt = bundle_runtime_dir(app_path) if app_path else None
    return {
        "will_copy": "the program files from the app (%s MB) to %s" % (_mb(rt) if rt else "?", p["runtime"]),
        "will_write": p["plist"],
        "will_create": [p["support"], p["logs"]],
        "background": "A background service starts at login and watches for camera cards. macOS will say '%s added items that can run in the background'; leave it allowed." % APP_NAME,
        "data_folder": p["data"],
        "never": "Nothing is deleted. Your data folder is never touched by install or uninstall.",
        "paths": p,
        "state": status(home, label),
    }


def status(home=None, label=DEFAULT_LABEL):
    p = paths(home, label)
    out = {"installed": False, "plist": os.path.isfile(p["plist"]), "runtime": os.path.isdir(p["runtime"]), "version": runtime_version(p["runtime"]), "needs_repair": False}
    if out["plist"]:
        try:
            with open(p["plist"], "rb") as f:
                pl = plistlib.load(f)
            py = pl["ProgramArguments"][0]
            out["python"] = py
            out["needs_repair"] = not os.path.isfile(py)
        except (OSError, ValueError, KeyError, IndexError):
            out["needs_repair"] = True
    out["installed"] = out["plist"] and out["runtime"] and not out["needs_repair"]
    return out


def _mb(path):
    total = 0
    for root, _d, files in os.walk(path):
        for fn in files:
            try:
                total += os.lstat(os.path.join(root, fn)).st_size
            except OSError:
                pass
    return round(total / 1e6)


def _stamp():
    return time.strftime("%Y%m%d-%H%M%S")


def _launchctl(args):
    r = subprocess.run(["/bin/launchctl"] + list(args), capture_output=True, text=True, timeout=30)
    return r.returncode, (r.stdout + r.stderr).strip()


def copy_runtime(src, p):
    """Copy the bundle runtime to <support>/runtime. An existing runtime is renamed aside, never deleted. Returns the aside path or None."""
    os.makedirs(p["support"], exist_ok=True)
    new = p["runtime"] + ".new-" + _stamp()
    shutil.copytree(src, new, symlinks=True)
    aside = None
    if os.path.isdir(p["runtime"]):
        aside = p["runtime"] + ".old-" + _stamp()
        os.rename(p["runtime"], aside)
    os.rename(new, p["runtime"])
    return aside


def _free_name(path):
    """A name nothing uses yet (two moves within one second must not collide): path, else path-2, path-3 ..."""
    cand, k = path, 1
    while os.path.exists(cand):
        k += 1
        cand = "%s-%d" % (path, k)
    return cand


COMPANIONS = ("2T5 DIT+ Player.app", "2T5 SYNC+.app")        # small separate apps carried inside the main app's Resources; placed side by side in the user's Applications folder
LSREGISTER = "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"


def companion_apps(app_path):
    """[(name, path)] of the companion apps found in <app>/Contents/Resources (the Player and SYNC+)."""
    base = os.path.join(app_path.rstrip("/") if app_path.endswith(".app") or app_path.endswith(".app/") else app_path, "Contents", "Resources")
    if not os.path.isdir(base):                                       # app_path may be the runtime folder: <app>/Contents/Resources/runtime
        base = os.path.dirname(app_path.rstrip("/"))
    return [(n, os.path.join(base, n)) for n in COMPANIONS if os.path.isdir(os.path.join(base, n))]


def place_companions(app_path, p, register=False):
    """Copy the Player and SYNC+ to <home>/Applications, side by side. An older copy is moved aside to <support>/removed/ (never deleted). Never launches anything, never touches the Dock.
    `register` runs lsregister -f on each so Finder lists them (their file types are Alternate rank: no default handler changes). -> [placed paths]."""
    placed = []
    dest = os.path.join(p["home"], "Applications")
    for name, src in companion_apps(app_path):
        os.makedirs(dest, exist_ok=True)
        dst = os.path.join(dest, name)
        new = dst + ".new-" + _stamp()
        shutil.copytree(src, new, symlinks=True)
        if os.path.isdir(dst):
            os.makedirs(p["removed"], exist_ok=True)
            os.rename(dst, _free_name(os.path.join(p["removed"], name + "." + _stamp())))
        os.rename(new, dst)
        placed.append(dst)
        if register and os.path.exists(LSREGISTER):
            subprocess.run([LSREGISTER, "-f", dst], capture_output=True, timeout=60)
    return placed


def remove_companions(p, register=False):
    """Uninstall: the placed copies are moved to <support>/removed/ (lsregister -u first when asked). -> [moved paths]."""
    moved = []
    for name in COMPANIONS:
        dst = os.path.join(p["home"], "Applications", name)
        if os.path.isdir(dst):
            if register and os.path.exists(LSREGISTER):
                subprocess.run([LSREGISTER, "-u", dst], capture_output=True, timeout=60)
            os.makedirs(p["removed"], exist_ok=True)
            to = _free_name(os.path.join(p["removed"], name + "." + _stamp()))
            os.rename(dst, to)
            moved.append(to)
    return moved


def _write_plist_atomic(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp-%d" % os.getpid()
    with open(tmp, "wb") as f:
        plistlib.dump(data, f)
    os.rename(tmp, path)


def install(app_path, *, consent=False, home=None, label=DEFAULT_LABEL, port=DEFAULT_PORT, load=True, runner=None, extra_env=None):
    """Copy the runtime, write the LaunchAgent, bootstrap it. `consent` must be True (the user pressed the button).
    `runner(args) -> (returncode, text)` replaces launchctl (tests); `load=False` writes the plist and does not talk to launchd at all."""
    if not consent:
        raise ConsentRequired("the user has not agreed to install the background service")
    check_supported()
    check_not_translocated(app_path)
    src = bundle_runtime_dir(app_path)
    p = paths(home, label)
    for d in (p["support"], p["logs"], p["secrets"], p["decoders"], p["data"], os.path.join(p["support"], "state")):
        os.makedirs(d, exist_ok=True)
    os.chmod(p["secrets"], 0o700)
    aside = copy_runtime(src, p)
    extra = dict(extra_env or {})
    fw = os.path.normpath(os.path.join(src, "..", "..", "Frameworks"))       # <App>.app/Contents/Frameworks: the unmodified Blackmagic RAW runtime shipped with the app, when it has one
    if os.path.isdir(os.path.join(fw, "BlackmagicRawAPI.framework")):
        extra.setdefault("DIT_BRAW_LIB", fw)
    pl = build_plist(p, label, port, extra)
    if os.path.isfile(p["plist"]):                                   # an earlier plist is kept, renamed
        os.makedirs(p["removed"], exist_ok=True)
        os.rename(p["plist"], os.path.join(p["removed"], os.path.basename(p["plist"]) + "." + _stamp()))
    _write_plist_atomic(p["plist"], pl)
    res = {"plist": p["plist"], "runtime": p["runtime"], "old_runtime": aside, "loaded": False, "launchctl": None, "apps": [], "apps_error": None}
    try:                                                             # the Player and SYNC+ travel in the same app; a failure here never fails the install of the service
        res["apps"] = place_companions(app_path, p, register=bool(load and runner is None))
    except (OSError, shutil.Error, subprocess.SubprocessError) as e:
        res["apps_error"] = "The Player and SYNC+ could not be placed in Applications: %s" % e
    if load:
        run = runner or _launchctl
        dom = "gui/%d" % os.getuid()
        run(["bootout", "%s/%s" % (dom, label)])                     # an old copy of the job first; not-loaded is fine
        rc, txt = run(["bootstrap", dom, p["plist"]])
        res["loaded"], res["launchctl"] = (rc == 0), txt
        if rc != 0:
            raise InstallError("launchd would not load the service: %s" % txt)
    with open(p["state"], "w") as f:
        json.dump({"installed": time.strftime("%Y-%m-%dT%H:%M:%S"), "version": runtime_version(p["runtime"]), "label": label, "port": port,
                   "app_path": os.path.abspath(app_path), "loaded": res["loaded"]}, f, indent=1)
    return res


def uninstall_plan(home=None, label=DEFAULT_LABEL):
    """what an uninstall removes and what stays, in words (nothing is changed)."""
    p = paths(home, label)
    return {"label": label, "plist": p["plist"], "data": p["data"], "removed_folder": p["removed"],
            "removes": ["The background service of 2T5 DIT+ (%s) is stopped, and its launch file is moved to %s (not deleted)." % (label, p["removed"]),
                        "The Player and SYNC+ apps, if they sit in your Applications folder, are moved to the same folder."],
            "stays": ["Your data stays where it is: %s. It holds the database, reports, thumbnails, logs and history, and a new install from the disk image finds it again." % p["data"],
                      "Your footage, your drives and your other apps are never touched.",
                      "After this, drag the 2T5 DIT+ app to the Bin yourself."],
            "also_option": "Also move my data to the Bin: the data folder above goes to the Bin, and with it every report and the history. You can still bring it back from the Bin until you empty it."}


def uninstall_preflight(*, home=None, label=DEFAULT_LABEL, busy=lambda: False):
    """Refusals before anything changes: a copy that was not installed from the app download (source installs, the maintainer's own Macs) is never uninstalled from here."""
    p = paths(home, label)
    if busy():
        raise InstallError("An offload is running. Uninstall waits until it is finished.")
    if not os.path.isfile(p["state"]):
        raise InstallError("This copy was not installed from the app download, so it cannot be uninstalled from here.")
    return p


def trash_data(home=None, label=DEFAULT_LABEL, trash_dir=None):
    """Move the data folder to the Bin (never deleted). Only a folder inside <home>/Library/Application Support qualifies. -> the new path."""
    p = paths(home, label)
    data = os.path.abspath(p["data"])
    base = os.path.join(p["home"], "Library", "Application Support") + os.sep
    if not data.startswith(base) or not os.path.isdir(data):
        raise InstallError("The data folder %s is not where 2T5 DIT+ keeps it: it is left alone." % data)
    trash = trash_dir or os.path.join(p["home"], ".Trash")
    os.makedirs(trash, exist_ok=True)
    dst = _free_name(os.path.join(trash, os.path.basename(data) + " " + _stamp()))
    os.rename(data, dst)
    return dst


def uninstall(*, home=None, label=DEFAULT_LABEL, load=True, runner=None, data="keep", before_data=None, trash_dir=None):
    """Stop the job and move the plist to <support>/removed/. The runtime and the data folder stay, unless data="bin": then the data folder is MOVED to the Bin (after `before_data()` ran, which writes the audit line)."""
    p = paths(home, label)
    res = {"stopped": False, "plist_moved_to": None}
    if load:
        rc, _ = (runner or _launchctl)(["bootout", "gui/%d/%s" % (os.getuid(), label)])
        res["stopped"] = (rc == 0)
    if os.path.isfile(p["plist"]):
        os.makedirs(p["removed"], exist_ok=True)
        dst = os.path.join(p["removed"], os.path.basename(p["plist"]) + "." + _stamp())
        os.rename(p["plist"], dst)
        res["plist_moved_to"] = dst
    res["apps_moved"] = remove_companions(p, register=bool(load and runner is None))
    if data == "bin":
        if before_data:
            before_data(p["data"])
        res["data_moved_to"] = trash_data(home, label, trash_dir)
    return res


UNINSTALLER_SUFFIX = ".uninstaller"


def start_uninstaller(*, home=None, label=DEFAULT_LABEL, data="keep", launchctl=None):
    """The service is about to stop itself, so the work runs in a separate one-shot launchd job (<label>.uninstaller) with the service's own python and environment. Result: <logs>/uninstall-result.json."""
    launchctl = launchctl or _launchctl
    p = paths(home, label)
    try:
        with open(p["plist"], "rb") as f:
            pl = plistlib.load(f)
    except (OSError, ValueError):
        raise InstallError("The service's launch file was not found.")
    job = {"Label": label + UNINSTALLER_SUFFIX, "ProgramArguments": [pl["ProgramArguments"][0], "-m", "dit.installer", "uninstall", "--yes", "--oneshot", "--data", data, "--home", p["home"], "--label", label],
           "EnvironmentVariables": pl.get("EnvironmentVariables", {}), "WorkingDirectory": p["logs"], "RunAtLoad": True, "KeepAlive": False,
           "StandardOutPath": os.path.join(p["logs"], "uninstaller.out.log"), "StandardErrorPath": os.path.join(p["logs"], "uninstaller.err.log")}
    path = os.path.join(p["logs"], label + UNINSTALLER_SUFFIX + ".plist")
    os.makedirs(p["logs"], exist_ok=True)
    _write_plist_atomic(path, job)
    dom = "gui/%d" % os.getuid()
    launchctl(["bootout", "%s/%s" % (dom, label + UNINSTALLER_SUFFIX)])
    rc, txt = launchctl(["bootstrap", dom, path])
    if rc != 0:
        raise InstallError("The uninstall could not be started: %s" % txt[:160])
    return {"started": True, "job": label + UNINSTALLER_SUFFIX}


def repair(app_path, **kw):
    """The app moved or the runtime vanished: same as install (consent was given once; the caller passes it again after asking)."""
    return install(app_path, **kw)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m dit.installer")
    ap.add_argument("cmd", choices=["plan", "status", "install", "uninstall"])
    ap.add_argument("--app", help="path of the .app (or its runtime folder)")
    ap.add_argument("--home"); ap.add_argument("--label", default=DEFAULT_LABEL); ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--no-load", action="store_true", help="write files only; do not talk to launchd")
    ap.add_argument("--yes", action="store_true", help="the user agreed")
    ap.add_argument("--data", choices=["keep", "bin"], default="keep", help="uninstall: keep the data folder (default) or move it to the Bin")
    ap.add_argument("--oneshot", action="store_true", help="uninstall, run by its own launchd job: write the result file and stop that job")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "plan":
            out = plan(a.app, a.home, a.label, a.port)
        elif a.cmd == "status":
            out = status(a.home, a.label)
        elif a.cmd == "install":
            out = install(a.app, consent=a.yes, home=a.home, label=a.label, port=a.port, load=not a.no_load)
        else:
            if not a.yes:
                raise ConsentRequired("the user has not confirmed the uninstall")

            def _audit(data_path):
                try:
                    from . import audit
                    audit.log("uninstall_data_to_bin", data=data_path)
                except Exception:
                    pass
            out = uninstall(home=a.home, label=a.label, load=not a.no_load, data=a.data, before_data=_audit)
            if a.oneshot:
                p = paths(a.home, a.label)
                os.makedirs(p["logs"], exist_ok=True)
                with open(os.path.join(p["logs"], "uninstall-result.json"), "w") as f:
                    json.dump({"ok": True, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), **out}, f, indent=1)
                if not a.no_load:
                    _launchctl(["bootout", "gui/%d/%s" % (os.getuid(), a.label + UNINSTALLER_SUFFIX)])
    except InstallError as e:
        print(json.dumps({"ok": False, "error": str(e)})); return 2
    print(json.dumps({"ok": True, **out} if isinstance(out, dict) else out, indent=1, default=str)); return 0


if __name__ == "__main__":
    sys.exit(main())
