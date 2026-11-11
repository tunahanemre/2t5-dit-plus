"""Test fixtures: fake camera cards and backup drives are real disk images mounted under a private mount root,
so the watcher, diskutil probing, device checks and read-only remount are exercised for real (no hardware touched)."""
import json, os, plistlib, shutil, subprocess, sys, tempfile, time, random, hashlib, threading, http.server
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: F401  the shared test environment: a page script that only imports helpers gets the same rig as pytest

SANDBOX = os.environ.get("DIT_TEST_ROOT", __import__("tempfile").gettempdir() + "/dit-sandbox/_tmp/dit-server")
FFMPEG = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"


_PORTS_GIVEN = set()
_PORTS_LOCK = threading.Lock()


def free_port():
    """A port nothing listens on. One shared helper for every test file; a port handed out once is never handed out again in this run,
    so two nodes started a moment apart cannot be given the same number (the 'Address already in use' flake)."""
    import socket
    while True:
        s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close()
        with _PORTS_LOCK:
            if p not in _PORTS_GIVEN:
                _PORTS_GIVEN.add(p)
                return p


def sh(*a, check=True):
    r = subprocess.run(a, capture_output=True, text=True)
    if check and r.returncode:
        raise RuntimeError("%s -> %s %s" % (a, r.stdout, r.stderr))
    return r


_LIVE_IMGS = []                 # every Imgs of this process: the exit hook detaches whatever a failed or timed-out test left attached


def _whole(dev):
    return "/dev/" + __import__("re").match(r"/dev/(disk\d+)", dev).group(1)


def detach_all_live():
    """Session end / interpreter exit: detach every image this process still has attached (a test that failed or timed out never ran its cleanup)."""
    for im in list(_LIVE_IMGS):
        for n in list(im.attached):
            try:
                im.detach(n)
            except Exception:
                pass


import atexit
atexit.register(detach_all_live)


def _pid_alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


def sweep_stale_images(max_age_s=20 * 60):
    """Session start: detach images that EARLIER runs left attached. Only an image whose file lies under 00-SANDBOX/_tmp/, whose test folder is gone or older than 20 minutes,
    and which no live process owns (the owner marker of its Imgs). Plain detach, never -force. Returns the number of images detached."""
    n = 0
    try:
        info = plistlib.loads(subprocess.run(["hdiutil", "info", "-plist"], capture_output=True, timeout=60).stdout)
    except Exception:
        return 0
    for im in info.get("images", []):
        path = im.get("image-path") or ""
        if "/00-SANDBOX/_tmp/" not in path:
            continue
        folder = os.path.dirname(path)                                   # .../<test folder>/img
        marker = os.path.join(folder, ".owner-pid")
        if os.path.isdir(folder):
            try:
                if os.path.exists(marker) and _pid_alive(open(marker).read().strip()):
                    continue                                              # a live pytest owns it
                if time.time() - os.stat(folder).st_mtime < max_age_s:
                    continue                                              # too recent: a run that has not written its marker yet
            except OSError:
                continue
        devs = [e.get("dev-entry") for e in im.get("system-entities", []) if e.get("dev-entry")]
        if devs:
            r = subprocess.run(["hdiutil", "detach", _whole(devs[0])], capture_output=True)
            n += 1 if r.returncode == 0 else 0
    return n


class Imgs:
    def __init__(self, root):
        self.root = root
        os.makedirs(root, exist_ok=True)
        try:
            open(os.path.join(root, ".owner-pid"), "w").write(str(os.getpid()))
        except OSError:
            pass
        _LIVE_IMGS.append(self)
        # mount points are empty directories; hdiutil refuses a mount root on the external volume, so they live on the internal temp dir
        self.vols = os.path.realpath(tempfile.mkdtemp(prefix="ditvols-"))
        self.stage = os.path.realpath(tempfile.mkdtemp(prefix="ditstage-"))
        self.attached = {}

    def make(self, name, mb=96, fs="ExFAT"):
        img = os.path.join(self.root, "%s.dmg" % name)
        if os.path.exists(img):
            return img
        sh("hdiutil", "create", "-size", "%dm" % mb, "-fs", fs, "-volname", name, "-type", "UDIF", *([] if fs == "ExFAT" else ["-layout", "SPUD"]), img)
        return img

    def prefill(self, name, fn):
        """Fill an image off to the side (an unwatched mount root), then detach: the 'plug-in' later finds finished content."""
        img = os.path.join(self.root, "%s.dmg" % name)
        r = sh("hdiutil", "attach", "-nobrowse", "-mountroot", self.stage, "-plist", img)
        ent = [e for e in plistlib.loads(r.stdout.encode())["system-entities"] if e.get("mount-point")][0]
        try:
            fn(ent["mount-point"])
        finally:
            whole = "/dev/" + __import__("re").match(r"/dev/(disk\d+)", ent["dev-entry"]).group(1)
            sh("hdiutil", "detach", whole, check=False)

    def attach(self, name, readonly=False, img=None):
        img = img or os.path.join(self.root, "%s.dmg" % name)
        args = ["hdiutil", "attach", "-nobrowse", "-mountroot", self.vols, "-plist", img]
        if readonly:
            args.insert(2, "-readonly")
        r = sh(*args)
        pl = plistlib.loads(r.stdout.encode())
        ent = [e for e in pl["system-entities"] if e.get("mount-point")][0]
        self.attached[name] = (ent["dev-entry"], ent["mount-point"])
        from dit import sysguard
        sysguard.register_attached(ent["mount-point"], ent["dev-entry"], img)     # the test's own image goes into the fake volume registry (one real look, by the test); servers read it from there
        return ent["mount-point"]

    def detach(self, name, force=True):
        dev, mp = self.attached.pop(name, (None, None))
        from dit import sysguard
        if mp:
            sysguard.unregister(mp)
        if dev:
            sysguard.unregister_unmounted_image(dev)          # an image attached with -nomount (tests/ui_copy_dropdowns.py) is registered under its whole disk
        if dev:
            whole = "/dev/" + __import__("re").match(r"/dev/(disk\d+)", dev).group(1)
            sh("hdiutil", "detach", whole, *(["-force"] if force else []), check=False)

    def cleanup(self):
        for n in list(self.attached):
            self.detach(n)
        time.sleep(0.5)
        for d in (self.vols, self.stage):
            try: os.rmdir(d)
            except OSError: pass
        shutil.rmtree(self.root, ignore_errors=True)
        if self in _LIVE_IMGS:
            _LIVE_IMGS.remove(self)


def tree_hash(root, skip=()):
    h = hashlib.sha256()
    for r, ds, fs in os.walk(root):
        ds[:] = sorted(d for d in ds if d not in skip)
        for f in sorted(fs):
            if f in skip: continue
            p = os.path.join(r, f)
            h.update(os.path.relpath(p, root).encode())
            with open(p, "rb") as fh:
                for b in iter(lambda: fh.read(1 << 20), b""):
                    h.update(b)
    return h.hexdigest()


def tree_listing(root):
    out = {}
    for r, ds, fs in os.walk(root):
        for f in fs:
            p = os.path.join(r, f); st = os.stat(p)
            out[os.path.relpath(p, root)] = (st.st_size, st.st_mtime_ns)
        for d in ds:
            out[os.path.relpath(os.path.join(r, d), root) + "/"] = None
    return out


def make_clip(path, seconds=1, fps=25):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    sh(FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=%d" % fps, "-t", str(seconds), "-pix_fmt", "yuv420p", "-timecode", "10:00:00:00", path)


SONY_XML = """<?xml version="1.0" encoding="UTF-8"?>
<NonRealTimeMeta xmlns="urn:schemas-professionalDisc:nonRealTimeMeta:ver.2.00" lastUpdate="2026-11-01T10:00:00+03:00">
<Duration value="25"/><LtcChangeTable tcFps="25" halfStep="false"><LtcChange frameCount="0" value="10000000" status="increment"/></LtcChangeTable>
<Device manufacturer="Sony" modelName="ILME-FX6" serialNo="%s"/>
<LensUnitMetaData><LensModelName value="FE 24-70mm F2.8 GM"/></LensUnitMetaData>
</NonRealTimeMeta>"""


def fill_sony_card(root, serial="4201234", clips=3, size_kb=300, seed=1):
    """Sony-like card: PRIVATE/M4ROOT/CLIP/C0001.MP4 + C0001M01.XML + MEDIAPRO.XML (+ random bulk bytes so sizes are real)."""
    rnd = random.Random(seed)
    clipdir = os.path.join(root, "PRIVATE", "M4ROOT", "CLIP")
    os.makedirs(clipdir, exist_ok=True)
    base = os.path.join(os.path.dirname(__file__), "_sample_clip.mp4")
    if not os.path.exists(base):
        make_clip(base)
    for i in range(1, clips + 1):
        n = "C%04d" % i
        shutil.copy(base, os.path.join(clipdir, n + ".MP4"))
        with open(os.path.join(clipdir, n + ".MP4"), "ab") as f:      # make each file unique and sized
            f.write(rnd.randbytes(size_kb * 1024))
        open(os.path.join(clipdir, n + "M01.XML"), "w").write(SONY_XML % serial)
    open(os.path.join(root, "PRIVATE", "M4ROOT", "MEDIAPRO.XML"), "w").write("<MediaProfile/>")
    os.makedirs(os.path.join(root, "PRIVATE", "M4ROOT", "SUB"), exist_ok=True)
    open(os.path.join(root, "PRIVATE", "M4ROOT", "SUB", "C0001S03.MP4"), "wb").write(rnd.randbytes(20000))


class FakeTelegram:
    def __init__(self):
        self.msgs, self.fail = [], False
        outer = self
        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(s):
                body = s.rfile.read(int(s.headers.get("Content-Length", 0))).decode()
                if outer.fail:
                    s.send_response(503); s.end_headers(); return
                outer.msgs.append((s.path, body)); s.send_response(200); s.send_header("Content-Type", "application/json"); s.end_headers(); s.wfile.write(b'{"ok":true}')
            def log_message(s, *a): pass
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = "http://127.0.0.1:%d" % self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def texts(self):
        import urllib.parse
        return [urllib.parse.parse_qs(b)["text"][0] for _, b in self.msgs]

    def stop(self):
        self.srv.shutdown(); self.srv.server_close()


def wait_for(fn, timeout=60, step=0.25, what="condition"):
    t = time.time()
    while time.time() - t < timeout:
        try:
            v = fn()
        except (OSError, ValueError, KeyError):
            v = None
        if v:
            return v
        time.sleep(step)
    raise AssertionError("timed out waiting for " + what)


def quiet_first_run(state_dir):
    """Page scripts that are not about the first-run screen: leave this Mac's 'set-up done' marker in the private state folder, so the 'Get this Mac ready' screen does not open over the page under test."""
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from dit import firstrun
    os.makedirs(state_dir, exist_ok=True)
    json.dump({"mac_id": firstrun.mac_id(), "host": "test", "done_at": "2026-11-08T00:00:00+0000", "required_missing": [], "optional_skipped": []}, open(os.path.join(state_dir, "setup.json"), "w"))
