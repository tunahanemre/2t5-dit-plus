"""UI check of New folder / Rename in the file browser (feat/browser-mkdir). Not named test_*: run it by path with the project venv.
    ~/.2t5-dit/test-venv/bin/python -m pytest tests/ui_browser_mkdir.py -q -s
The server runs IN this process against sandbox disk images (hdiutil -nobrowse, detached at the end), loopback on a free port, private data folder. Never :2560 / :2561, never a real drive.
The browser half (tests/ui_browser_mkdir_page.py) runs in the Python that has playwright: ONE headless engine at a time, Chromium first, then WebKit (the app is a WKWebView), each closed before the next.
Env: DIT_UI_PY (python with playwright), DIT_UI_SHOTS (folder for screenshots)."""
import json, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from conftest import card, drive, new_project, plug          # noqa: E402
from helpers import wait_for                                  # noqa: E402
from dit import choice, db                                    # noqa: E402
from test_fs_mkdir import _http_Server                        # noqa: E402

PY = os.environ.get("DIT_UI_PY", "/Users/user/.pyenv/versions/3.10.12/bin/python3")


def _run(cfg, tmp):
    p = os.path.join(tmp, "cfg-%s-%s.json" % (cfg["engine"], cfg["phase"]))
    json.dump(cfg, open(p, "w"))
    r = subprocess.run([PY, os.path.join(HERE, "ui_browser_mkdir_page.py"), p], capture_output=True, text=True, timeout=300)
    line = [x for x in r.stdout.splitlines() if x.startswith("{")]
    assert line, "no result from the page script: %s %s" % (r.stdout[-500:], r.stderr[-800:])
    return json.loads(line[-1])


def test_ui_browser_mkdir(w, monkeypatch):
    new_project(w)
    idx, p_rw, p_ro, srv_rw, srv_ro = _http_Server(w, monkeypatch)
    try:
        from dit import volumes as volmod
        mp_bak = drive(w, "BACKUP-UI", "A")
        k_bak = idx.see(w.hub.vols[mp_bak], "drive")
        assert idx.reindex(k_bak, wait=True)["ok"]
        w.imgs.make("SHUTTLE-UI", 64, "Journaled HFS+")
        mp_ign = w.imgs.attach("SHUTTLE-UI")
        vi = volmod.probe(mp_ign)
        db.run("INSERT OR REPLACE INTO drive_choice(drive_key,role,name,serial,volume_uuid,size,fs,family,source,chosen_at,last_seen) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
               (choice.make_key(vi), "ignore", vi["name"], vi.get("hw_serial"), vi.get("volume_uuid"), vi.get("capacity") or 0, vi.get("fs"), None, "user", db.now(), db.now()))
        choice.refresh_registry()
        k_ign = idx.see(vi, "drive")
        assert idx.reindex(k_ign, wait=True)["ok"]
        card(w, "CAMA_A099", clips=1, size_kb=64)
        mp_card = plug(w, "CAMA_A099")
        wait_for(lambda: mp_card in w.hub.vols, 20, what="card seen")
        k_card = idx.see(w.hub.vols[mp_card], "card")
        assert idx.reindex(k_card, wait=True)["ok"]
        shots = os.environ.get("DIT_UI_SHOTS")
        if shots:
            os.makedirs(shots, exist_ok=True)
        results = []
        tmp = w.root
        before = {d: set(os.listdir(d)) for d in (mp_bak, mp_ign)}
        for eng in ("chromium", "webkit"):                    # one at a time, each closed before the next
            cfg = {"port": p_rw, "engine": eng, "phase": "main", "keys": {"bak": k_bak, "ign": k_ign, "card": k_card}, "mounts": {"bak": mp_bak, "ign": mp_ign}, "shots": shots}
            r = _run(cfg, tmp)
            print(json.dumps(r))
            results.append(r)
            assert not r["fails"], r
            if eng == "chromium":
                # the second engine starts from a fresh drive: remove only what the first run created (all inside the sandbox image)
                import shutil
                for d in (mp_bak, mp_ign):
                    for n in set(os.listdir(d)) - before[d]:
                        shutil.rmtree(os.path.join(d, n), ignore_errors=True)
                idx.reindex(k_bak, wait=True); idx.reindex(k_ign, wait=True)
        # unplugged: the saved index keeps the folders, the button says why
        w.imgs.detach("BACKUP-UI")
        idx.gone(mp_bak)
        r = _run({"port": p_rw, "engine": "chromium", "phase": "unplugged", "keys": {"bak": k_bak}, "mounts": {}, "shots": shots}, tmp)
        print(json.dumps(r))
        assert not r["fails"], r
    finally:
        srv_rw.shutdown()
        srv_ro.shutdown()
