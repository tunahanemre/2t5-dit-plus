"""One screenshot of the 2T5 ASSETS file browser (Disks tab, Browse) for comparison with the DIT+ browser. NEVER the live Assets server: this builds its OWN sandbox
(a private HOME, its own asset DB and disk-index DB, port 2865, no backups, no media pass) from a plain scratch folder, starts a second copy of Assets' server.py on it (read only: nothing in 01-APPS/assets is changed),
takes the pictures in ONE headless Chromium, and stops the server it started (its own PID). usage: python3 tools/assets_browse_shot.py <shots dir>      env ASSETS_SBX_PORT (default 2865)"""
import json, os, shutil, subprocess, sys, tempfile, time, urllib.request
ASSETS = "/Volumes/STUDIO-SYS-01/01-APPS/assets/code"
SB = "/Volumes/STUDIO-SYS-01/02-AI-PROJECTS/00-SANDBOX"
PORT = int(os.environ.get("ASSETS_SBX_PORT", "2865"))
assert 2860 <= PORT <= 2869
shots = sys.argv[1]
os.makedirs(shots, exist_ok=True)
root = tempfile.mkdtemp(prefix="assets-sbx-", dir=SB + "/_tmp")
home = tempfile.mkdtemp(prefix="assets-sbx-home-")          # on the internal disk: Assets checks that HOME is not on the STUDIO-SYS-01 volume
mroot = tempfile.mkdtemp(prefix="assets-sbx-mnt-", dir=SB + "/_tmp")
mnt = os.path.join(mroot, "SONY-CARD-01")
T0 = time.time()
for i in range(1, 25):
    p = os.path.join(mnt, "A001", "A001C%03d_261108_R1AB.mov" % i); os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "wb").write(b"x" * (2000 + i * 37)); os.utime(p, (T0 - i * 3600, T0 - i * 3600))
for i in range(1, 6):
    p = os.path.join(mnt, "A001", "SOUND", "S01T%02d.wav" % i); os.makedirs(os.path.dirname(p), exist_ok=True); open(p, "wb").write(b"x" * 1500)
for rel, n in {"A001/README.txt": 300, "MEDIA/LUT.cube": 900, "MEDIA/stills/pic1.jpg": 4000, "DOCS/call-sheet.pdf": 2500, "DOCS/notes.md": 120}.items():
    p = os.path.join(mnt, rel); os.makedirs(os.path.dirname(p), exist_ok=True); open(p, "wb").write(b"x" * n)
env = dict(os.environ, HOME=home, ASSETS_PORT=str(PORT), ASSETS_DB=os.path.join(root, "assets.db"), ASSETS_DISKINDEX_DB=os.path.join(root, "diskindex.db"), ASSETS_NO_BACKUP="1", ASSETS_BACKUP_NOCHECK="1",
           ASSETS_MEDIA_AUTO="0", ASSETS_OWNER_CONFIG=os.path.join(root, "owner.json"), ASSETS_TOKENS_FILE=os.path.join(root, "tokens.json"), ASSETS_DISK_BACKUP_DIR=os.path.join(root, "bk"), ASSETS_TEST_ENV="1")
# the sandbox disk index, built with Assets' own module on a plain folder
sys.path.insert(0, ASSETS)
sys.dont_write_bytecode = True
import diskindex
from indexer import IndexConfig
idx = diskindex.DiskIndex(env["ASSETS_DISKINDEX_DB"], config=IndexConfig(min_free_bytes=0, batch_size=50, identity_required=False), extra_paths=[])
conn = idx._connect()
did = conn.execute("INSERT INTO drives (name, mount_path, kind, hardware_id, volume_uuid, serial_number) VALUES (?,?,?,?,?,?)", ("SONY-CARD-01", mnt, "volume", None, None, None)).lastrowid
conn.commit(); conn.close()
r = idx.start_scan(did); assert r.get("ok"), r
idx.wait_scan(did, 60)
srv = subprocess.Popen([sys.executable, ASSETS + "/server.py"], env=dict(env, PYTHONDONTWRITEBYTECODE="1"), stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
try:
    for _ in range(80):
        try:
            if json.loads(urllib.request.urlopen("http://127.0.0.1:%d/api/health" % PORT, timeout=2).read()).get("ok") is not None: break
        except Exception:
            time.sleep(0.4)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        for w, h in ((1440, 900), (390, 844)):
            ctx = b.new_context(viewport={"width": w, "height": h}); pg = ctx.new_page()
            pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector("#tabs button, #tabs a", timeout=20000)
            pg.evaluate("localStorage.setItem('assets.theme','dark')")
            tab = pg.locator("#tabs >> text=/Disks/i").first; tab.click(); pg.wait_for_timeout(2500)
            if not pg.locator("[data-browse]").count(): print("TABS", pg.inner_text("#tabs")[:200], "MAIN", pg.inner_text("#main")[:700]); print("LOG", open(os.path.join(root, "srv.log")).read()[-1500:]); 
            try: urllib.request.urlopen("http://127.0.0.1:%d/api/drives" % PORT)
            except Exception as e: print("DRIVES", e.read()[:400])
            pg.wait_for_selector("[data-browse]", timeout=5000)
            pg.click("[data-browse]"); pg.wait_for_selector("#fx-pane.open", timeout=20000); pg.wait_for_timeout(1200)
            if w == 1440:
                for name in ("A001",):
                    r = pg.locator("#fx-lb .fx-r", has_text=name).first
                    if r.count(): r.locator(".fx-dc").click(); pg.wait_for_timeout(600)
                r = pg.locator("#fx-lb .fx-r", has_text="A001C002").first
                if r.count(): r.click(); pg.wait_for_timeout(300); pg.keyboard.press("Space"); pg.wait_for_timeout(500)
            for th in ("dark", "light"):
                pg.evaluate("t=>{document.documentElement.setAttribute('data-theme',t)}", th); pg.wait_for_timeout(300)
                pg.screenshot(path=os.path.join(shots, "assets-browser-%s-%d.png" % (th, w)))
            ctx.close()
        b.close()
    print("browser instances: 1; screenshots in", shots)
finally:
    srv.terminate()
    try: srv.wait(10)
    except Exception: srv.kill()
    shutil.rmtree(root, ignore_errors=True); shutil.rmtree(mroot, ignore_errors=True); shutil.rmtree(home, ignore_errors=True)
