"""Headless UI check for "Get this Mac ready" (first run) and Setup's "Slate reading AI" picker. ONE Playwright Chromium (temp profile, a new context per scenario, closed at the end), not collected by pytest.
The REAL server and UI run on a seeded private data folder. The first-run API is MOCKED with Playwright routes in the shapes of docs/first-run.md (feature/first-run-api 7b9ca89): GET /api/setup/deps, /api/setup/gates,
POST /api/setup/deps/<id>/install, /api/setup/done, /api/queue/<job id>/stop|resume|cancel, /api/state.setup_needed. tests/ui_first_run_real.py runs the same screen against that real server (no installs).
The slate AI settings and POST /api/slates/ai/key|test are mocked too (feature/first-run-api has no routes for them).
Checks: opens by itself, required first, every action kind, unknown permissions are not errors, install + Stop / Resume / Cancel, copy, re-check, Continue vs Continue anyway, once per session, offline (an install waits),
inline "Needs X: Install" in the player / Setup / Group, the AI picker, look A (radius 0, no left stripe), keyboard focus, no native dialog, no console error, 390 px, screenshots dark/light x 1440/390.
usage: DIT_VENV_PY=<venv with numpy> python3 tests/ui_first_run.py SHOT_DIR"""
import copy, json, os, subprocess, sys, tempfile, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for
import player_fixture as FX
PORT = 2578
SB = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server"
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uifr-", dir=SANDBOX)
py = os.environ.get("DIT_VENV_PY", SB + "/av-venv/bin/python")
base_env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0")
subprocess.run([py, os.path.join(os.path.dirname(__file__), "ui_avsync_seed.py"), root], check=True, env=base_env)
vols = tempfile.mkdtemp(prefix="uifrvols-")
env = dict(base_env, DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(root, "none.env"))
srv = subprocess.Popen([py, os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
media = FX.make_media(os.path.join(root, "fxmedia"))
PANE = "x-apple.systempreferences:com.apple.preference.security?Privacy_RemovableVolume"


def how(kind, label, **kw):
    d = {"kind": kind, "label": label}; d.update(kw); return d


def item(id, name, required, nf, status, h, **kw):
    d = {"id": id, "name": name, "required": required, "needed_for": nf, "status": status, "version": kw.pop("version", None), "found_at": kw.pop("found_at", None), "how": h,
         "can_install": h["kind"] == "auto" and status != "ok", "install": None}
    d.update(kw); return d


PROV = lambda cl, ge, co: [
    {"id": "claude", "name": "Claude", "installed": True, "signed_in": cl, "has_key": False, "usable": cl, "found_at": "/opt/homebrew/bin/claude", "version": "2.1", "how": how("link", "Open the Claude install page", url="https://docs.claude.com/en/docs/claude-code/setup", note="Install it, then open Terminal, type claude and sign in.")},
    {"id": "gemini", "name": "Gemini", "installed": ge, "signed_in": False, "has_key": False, "usable": False, "found_at": None, "version": None, "how": how("link", "Open the Gemini install page", url="https://github.com/google-gemini/gemini-cli", note="Install it, then open Terminal, type gemini and sign in.")},
    {"id": "openai", "cli": "codex", "name": "ChatGPT (Codex)", "installed": True, "signed_in": co, "has_key": False, "usable": co, "found_at": "/opt/homebrew/bin/codex", "version": "0.4", "how": how("link", "Open the ChatGPT (Codex) install page", url="https://github.com/openai/codex")}]


def fresh():
    return {"needed": True, "first_run": True, "calls": [], "posts": [], "polls": {}, "key_set": {}, "hold": False, "ai": {"slate_ai_provider": "none", "slate_ai_mode": "cli", "slate_ai_model": ""}, "items": [
        item("python_runtime", "Python", True, ["Everything: this is what runs 2T5 DIT+"], "ok", how("command", "Install Python", command="brew install python@3.12"), version="3.12"),
        item("python_parts", "Program parts (checksums, reports, MHL)", True, ["Copying cards and checking every file", "Reports"], "outdated", how("auto", "Repair the program parts", note="Uses the copies the app keeps.")),
        item("ffmpeg", "Video tools (ffmpeg)", True, ["Previews and player", "Proxies and dailies"], "missing", how("auto", "Install video tools", note="About 80 MB.")),
        item("removable_volumes", "Permission to read cards and drives", True, ["Copying cards", "Checking copies"], "unknown", how("settings", "Open Privacy settings", url=PANE)),
        item("clt", "Apple Command Line Tools", False, ["Reading clapperboards (slates)", "Blackmagic RAW"], "missing", how("command", "Install the Command Line Tools", command="xcode-select --install")),
        item("redline", "RED decoder (REDline)", False, ["RED R3D files: playing, thumbnails, proxies"], "missing", how("auto", "Install the RED decoder", note="No password.")),
        item("art_cmd", "ARRIRAW decoder (art-cmd)", False, ["ARRIRAW files: playing, thumbnails, proxies"], "outdated", how("auto", "Update the ARRIRAW decoder"), version="1.0"),
        item("braw_sdk", "Blackmagic RAW SDK", False, ["Blackmagic RAW (.braw): playing, thumbnails, proxies, slates"], "missing", how("link", "Open the Blackmagic RAW download page", url="https://www.blackmagicdesign.com/developer/products/braw/sdk-and-software", note="Both are installers that ask for your Mac password.")),
        item("slate_ai", "Slate reading AI", False, ["Reading clapperboards with an AI (scene, shot, take)"], "broken", how("settings", "Open Setup: Slates", url="app:setup/slates", note="Claude is installed but not signed in."), providers=PROV(False, False, True), chosen=None),
        item("tailscale", "Tailscale", False, ["Sharing with your other Mac or a group when you are not on the same Wi-Fi"], "missing", how("link", "Open the Tailscale download page", url="https://tailscale.com/download/mac")),
        item("local_network", "Permission to find other Macs on your Wi-Fi", False, ["Sharing with your other Mac or a group on the same Wi-Fi"], "unknown", how("settings", "Open Privacy settings", url="x-apple.systempreferences:com.apple.preference.security?Privacy_LocalNetwork")),
        item("notifications", "Notifications", False, ["A message when the app cannot start"], "unknown", how("settings", "Open Notification settings", url="x-apple.systempreferences:com.apple.Notifications-Settings.extension"))]}


M = fresh()


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


def by(id):
    return next(i for i in M["items"] if i["id"] == id)


def gates():
    g = {k: None for k in ("r3d", "arri", "braw", "slate_reading", "slate_ai", "slate_agents", "group_sync", "sound_sync", "aaf_export", "video_tools")}
    def mk(feature, dep, error):
        i = by(dep)
        return None if i["status"] == "ok" else {"error": error, "feature": feature, "dep": dep, "name": i["name"], "status": i["status"], "required": i["required"], "message": "Needs %s." % i["name"], "how": i["how"], "can_install": i["can_install"]}
    g["r3d"] = mk("r3d", "redline", "needs_decoder"); g["arri"] = mk("arri", "art_cmd", "needs_decoder"); g["braw"] = mk("braw", "braw_sdk", "needs_decoder"); g["slate_ai"] = g["slate_agents"] = mk("slate_agents", "slate_ai", "needs_tool"); g["group_sync"] = mk("group_sync", "tailscale", "needs_tool")
    return g


def lacking_required():
    return [i for i in M["items"] if i["required"] and i["status"] in ("missing", "outdated", "broken")]


def install(pg):
    def deps(route):
        for i in M["items"]:                                   # a running install moves on every time the page asks
            x = i.get("install")
            if x and x["state"] == "running":
                M["polls"][i["id"]] = M["polls"].get(i["id"], 0) + 1
                if M["hold"]:
                    x["pct"] = 0.4; x["phase"] = "Downloading"
                else:
                    x["pct"] = min(1.0, M["polls"][i["id"]] * .45)
                    if x["pct"] >= 1.0:
                        i["status"] = "ok"; i["version"] = "1.0"; i["can_install"] = False; i["install"] = {"job_id": x["job_id"], "state": "done", "pct": 1.0, "phase": "Done", "reason": None}
        route.fulfill(json={"product": "2T5 DIT+", "mac": {"host": "Mac mini", "macos": "15.6", "arch": "arm64", "id": "x"}, "first_run": M["first_run"], "setup_needed": M["needed"], "items": copy.deepcopy(M["items"])})
    def inst(route):
        id = route.request.url.split("/setup/deps/")[1].split("/")[0]; M["calls"].append(("install", id)); i = by(id)
        i["install"] = {"job_id": 900 + len(M["calls"]), "state": "running", "pct": 0.0, "phase": "Starting", "reason": None}
        route.fulfill(json={"ok": True, "job_id": i["install"]["job_id"]})
    def qact(route):
        rest = route.request.url.split("/queue/")[1].split("?")[0]; jid, what = int(rest.split("/")[0]), rest.split("/")[1]; M["calls"].append((what, jid))
        for i in M["items"]:
            x = i.get("install")
            if x and x["job_id"] == jid:
                x["state"] = {"stop": "stopped", "resume": "running", "cancel": "cancelled"}[what]
        route.fulfill(json={"ok": True})
    def done(route):
        M["calls"].append(("done",)); M["first_run"] = False
        M["needed"] = bool(lacking_required())
        route.fulfill(json={"ok": True, "first_run": False, "setup_needed": M["needed"]})
    def state(route):
        r = route.fetch(); j = r.json(); j["setup_needed"] = M["needed"]
        s = j.setdefault("settings", {}); s.update(M["ai"]); s["slate_agent_fill"] = True; s["slate_ai_key_set"] = dict(M["key_set"]); route.fulfill(json=j)
    def settings(route):
        b = json.loads(route.request.post_data or "{}")
        if any(k.startswith("slate_ai_") for k in b):
            M["posts"].append(b); M["ai"].update({k: v for k, v in b.items() if k in M["ai"]}); return route.fulfill(json={"ok": True})
        route.continue_()
    def key(route):
        b = json.loads(route.request.post_data or "{}"); M["calls"].append(("key", b["provider"], bool(b["key"])))
        M["key_set"][b["provider"]] = bool(b["key"]); route.fulfill(json={"ok": True})
    def test(route):
        M["calls"].append(("test",)); route.fulfill(json={"ok": True, "fields": {"scene": "12A", "shot": "3", "take": "2"}, "confidence": .93, "note": "Read from a built-in sample board."})
    pg.route("**/api/door/slates/pending", lambda r: r.fulfill(json={"n": 0, "online": True, "clips": []}))
    pg.route("**/api/setup/deps", deps); pg.route("**/api/setup/deps?refresh=1", deps); pg.route("**/api/setup/gates", lambda r: r.fulfill(json={"gates": gates()}))
    pg.route("**/api/setup/deps/*/install", inst); pg.route("**/api/queue/*/*", qact); pg.route("**/api/setup/done", done)
    pg.route("**/api/state", state); pg.route("**/api/settings", settings); pg.route("**/api/slates/ai/key", key); pg.route("**/api/slates/ai/test", test)


AUDIT = """() => {
  const sel = '.rdy-row, .rdy-row *, .rdy-need, .rdy-need *, .rdy-panel, .rdy-bar *, .rdy-cmd *, .rdy-prog *, .ai-opt, .ai-svc, .ai-box *, #sl-ai input, .rdy-warn, .rdy-off';
  const bad = [];
  document.querySelectorAll(sel).forEach((e) => { const cs = getComputedStyle(e);
    if (e.tagName === 'INPUT' && e.type === 'radio') return;
    const r = ['borderTopLeftRadius','borderTopRightRadius','borderBottomLeftRadius','borderBottomRightRadius'].some((k) => parseFloat(cs[k]) > 0);
    const left = parseFloat(cs.borderLeftWidth) > parseFloat(cs.borderRightWidth) || /inset\\s+[1-9]/.test(cs.boxShadow || '');
    if (r || left) bad.push(String(e.className && e.className.baseVal === undefined ? e.className : e.tagName) + (r ? ' radius' : '') + (left ? ' left-stripe' : '')); });
  return { n: document.querySelectorAll(sel).length, bad };
}"""


def nrm(t):
    return " ".join(t.split()).lower().replace(" :", ":")


def shut(ctx):
    for q in ctx.pages:
        q.unroute_all(behavior="ignoreErrors")
    ctx.unroute_all(behavior="ignoreErrors"); ctx.close()


NEEDS = {"error": "needs_decoder", "feature": "r3d", "dep": "redline", "name": "REDline", "status": "missing", "required": False, "message": "Needs REDline.", "how": {"kind": "auto", "label": "Install"}, "can_install": True}
out = {"ok": False, "browser_instances": 1}
errs, dialogs = [], []
try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    pid = call("GET", "/projects")["projects"][0]["id"]; call("POST", "/project/active", {"id": pid})
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)

        def page(w, h, theme="dark", offline=False, ST=None):
            ctx = b.new_context(viewport={"width": w, "height": h})
            ctx.add_init_script("try{localStorage.setItem('dit-theme','%s')}catch(e){}" % theme)
            ctx.add_init_script("Object.defineProperty(navigator,'onLine',{get:()=>%s,configurable:true})" % ("false" if offline else "true"))
            FX.install(ctx, ST if ST is not None else {"scenario": "needs_decoder"}, media)
            pg = ctx.new_page(); install(pg)

            def wff(js, timeout=30000, _pg=pg, **kw):          # the page's CSP forbids the string predicate of wait_for_function: poll an evaluate instead
                import time as _t
                t0 = _t.time()
                while (_t.time() - t0) * 1000 < timeout:
                    if _pg.evaluate("!!(" + js + ")"):
                        return
                    _pg.wait_for_timeout(250)
                raise TimeoutError("until: " + js[:120])
            pg.wait_for_function = wff
            pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(e)[:200])); pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
            pg.on("response", lambda r: r.status == 404 and out.setdefault("404s", []).append(r.url[-90:]))
            return ctx, pg

        def goto(pg):
            pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab", timeout=20000); pg.wait_for_timeout(700)

        def shot(pg, name, tag):
            if shots:
                pg.screenshot(path=os.path.join(shots, "%s-%s.png" % (name, tag)))

        # ---------- first run: opens by itself, required first, every kind of action ----------
        M.update(fresh()); ctx, pg = page(1440, 1700); goto(pg)
        out["opens_by_itself"] = pg.inner_text("#main h1") == "Get this Mac ready" and "Mac mini" in pg.inner_text("#main .pgh") and "macOS 15.6" in pg.inner_text("#main .pgh")
        out["lead_first_run"] = "first time 2T5 DIT+ runs" in pg.inner_text(".rdy-lead")
        ids = pg.evaluate("[...document.querySelectorAll('.rdy-row')].map(e=>e.dataset.id)")
        out["required_first"] = ids[:4] == ["python_parts", "ffmpeg", "removable_volumes", "python_runtime"] and "redline" in ids[4:] and pg.locator("h2.sec").nth(0).inner_text().lower() == "required"
        out["optional_grouped_by_feature"] = len(pg.locator(".rdy-g").all_inner_texts()) == 8 and pg.locator(".rdy-g").first.inner_text().lower().startswith("reading clapperboards (slates)")
        out["status_text_not_colour_only"] = pg.locator("#rdy-ffmpeg .chip").first.inner_text() == "Missing" and pg.locator("#rdy-art_cmd .chip").first.inner_text() == "Needs an update" and pg.locator("#rdy-python_runtime .chip").first.inner_text() == "Ready"
        out["why_line"] = "needed for previews and player and proxies and dailies." in nrm(pg.inner_text("#rdy-ffmpeg"))
        out["auto_install_button"] = pg.locator("#rdy-ffmpeg [data-rdy-install]").inner_text() == "Install video tools"
        a = pg.locator("#rdy-braw_sdk a.btn")
        out["link_new_tab"] = a.get_attribute("target") == "_blank" and "noopener" in (a.get_attribute("rel") or "") and "blackmagicdesign.com" in a.get_attribute("href") and "opens in a new tab" in a.inner_text()
        out["permission_unknown_is_not_an_error"] = pg.locator("#rdy-removable_volumes .chip").first.inner_text() == "Check if blocked" and "does not let an app ask" in pg.inner_text("#rdy-removable_volumes") and "bad" not in (pg.locator("#rdy-removable_volumes .chip").first.get_attribute("class") or "")
        s = pg.locator("#rdy-removable_volumes a.btn")
        out["settings_opens_pane"] = (s.get_attribute("href") or "").startswith("x-apple.systempreferences:") and "System Settings" in pg.inner_text("#rdy-removable_volumes")
        out["command_copy_and_password_note"] = pg.locator("#rdy-clt code").inner_text() == "xcode-select --install" and pg.locator("#rdy-clt [data-rdy-copy]").count() == 1 and "Mac password" in pg.inner_text("#rdy-clt")
        out["unknown_never_counts_as_missing"] = "2 required items to fix" in pg.inner_text(".rdy-sum").lower()
        out["warn_names_what_wont_work"] = (lambda t: "will not work" in t and "copying cards and checking every file" in t and "previews and player" in t)(pg.inner_text(".rdy-warn").lower())
        out["continue_anyway_label"] = pg.locator("[data-rdy-go]").first.inner_text() == "Continue anyway"
        ai = pg.locator("#rdy-slate_ai")
        out["slate_ai_item_opens_picker_button"] = "pick yours" in ai.inner_text().lower() and ai.locator("[data-rdy-app='setup/slates']").inner_text() == "Open Setup: Slates"
        out["no_unsafe_href"] = pg.evaluate("[...document.querySelectorAll('#main a[href]')].every(a=>/^(https?:|x-apple\\.systempreferences:)/.test(a.getAttribute('href')))")
        a1 = pg.evaluate(AUDIT); out["look_a_first_run"] = a1["n"] > 40 and not a1["bad"]
        if not out["look_a_first_run"]:
            out["look_a_detail"] = a1
        pg.click("#rdy-clt [data-rdy-copy]"); pg.wait_for_timeout(300)
        out["copy_says_copied"] = pg.inner_text("#rdy-clt [data-rdy-copy]") in ("Copied", "Select and copy it by hand")
        # keyboard: Tab onto Install shows a focus ring and Enter starts it; progress and Stop appear
        M["hold"] = True
        for _ in range(60):
            pg.keyboard.press("Tab")
            if pg.evaluate("document.activeElement && document.activeElement.dataset && document.activeElement.dataset.rdyInstall === 'ffmpeg'"):
                break
        out["install_focus_ring"] = pg.evaluate("(() => { const e = document.activeElement, c = getComputedStyle(e); return e.dataset.rdyInstall === 'ffmpeg' && c.outlineStyle !== 'none' && parseFloat(c.outlineWidth) >= 2; })()")
        pg.keyboard.press("Enter"); pg.wait_for_selector("#rdy-ffmpeg .rdy-prog", timeout=6000); pg.wait_for_timeout(1800)
        out["install_posted"] = ("install", "ffmpeg") in M["calls"]
        out["progress_shown"] = pg.locator("#rdy-ffmpeg [role=progressbar]").get_attribute("aria-valuenow") == "40" and "Downloading 40%" in pg.inner_text("#rdy-ffmpeg .rdy-pt")
        out["stop_button"] = pg.locator("#rdy-ffmpeg [data-rdy-stop]").inner_text() == "Stop"
        shot(pg, "2-install-progress", "dark-1440")
        pg.click("#rdy-ffmpeg [data-rdy-stop]"); pg.wait_for_selector("#rdy-ffmpeg [data-rdy-resume]", timeout=6000)
        out["stop_then_resume_or_cancel"] = any(c[0] == "stop" for c in M["calls"]) and "Stopped. Nothing was changed." in pg.inner_text("#rdy-ffmpeg") and pg.locator("#rdy-ffmpeg [data-rdy-cancel]").count() == 1
        pg.click("#rdy-ffmpeg [data-rdy-resume]"); pg.wait_for_selector("#rdy-ffmpeg [data-rdy-stop]", timeout=6000); pg.wait_for_timeout(300)
        out["resume_runs_again"] = any(c[0] == "resume" for c in M["calls"]) and by("ffmpeg")["install"]["state"] == "running"
        pg.click("#rdy-ffmpeg [data-rdy-stop]"); pg.wait_for_selector("#rdy-ffmpeg [data-rdy-cancel]", timeout=6000); pg.click("#rdy-ffmpeg [data-rdy-cancel]"); pg.wait_for_selector("#rdy-ffmpeg [data-rdy-install]", timeout=6000)
        out["cancel_returns_to_install"] = any(c[0] == "cancel" for c in M["calls"])
        # a full install finishes by itself
        M["hold"] = False; M["polls"] = {}
        pg.click("#rdy-ffmpeg [data-rdy-install]"); pg.wait_for_function("document.querySelector('#rdy-ffmpeg .chip') && document.querySelector('#rdy-ffmpeg .chip').textContent === 'Ready'", timeout=12000)
        out["install_finishes_ready"] = by("ffmpeg")["status"] == "ok" and pg.locator("#rdy-ffmpeg [data-rdy-install]").count() == 0
        # re-check after the other required item is fixed outside the page: only optional items left -> plain Continue
        by("python_parts")["status"] = "ok"
        pg.click("[data-rdy-check]"); pg.wait_for_function("document.querySelector('[data-rdy-go]').textContent === 'Continue'", timeout=6000)
        out["recheck_updates_and_continue_plain"] = pg.locator(".rdy-warn").count() == 0 and "Everything required is ready" in pg.inner_text(".rdy-sum") and "Checked" in pg.inner_text("#rdy-msg")
        shot(pg, "3-required-ready-continue", "dark-1440")
        pg.click("[data-rdy-go]"); pg.wait_for_function("document.querySelector('.tab[aria-selected=true]') && document.querySelector('.tab[aria-selected=true]').dataset.v === 'offload'", timeout=8000)
        out["continue_posts_done_and_leaves"] = ("done",) in M["calls"] and M["needed"] is False
        pg.reload(); pg.wait_for_selector(".tab"); pg.wait_for_timeout(700)
        out["not_reopened_when_ready"] = pg.locator("#main h1", has_text="Get this Mac ready").count() == 0
        shut(ctx)

        # ---------- continue anyway: once per browser session, then Setup, This Mac ----------
        M.update(fresh()); ctx, pg = page(1440, 1400); goto(pg)
        pg.click("[data-rdy-go]"); pg.wait_for_function("document.querySelector('.tab[aria-selected=true]').dataset.v === 'offload'", timeout=8000)
        out["anyway_posts_done_but_needed_stays"] = ("done",) in M["calls"] and M["needed"] is True
        pg.reload(); pg.wait_for_selector(".tab"); pg.wait_for_timeout(700)
        out["not_reopened_same_session"] = pg.locator("#main h1", has_text="Get this Mac ready").count() == 0
        pg2 = ctx.new_page(); install(pg2); pg2.goto("http://127.0.0.1:%d/" % PORT); pg2.wait_for_selector(".tab"); pg2.wait_for_timeout(800)
        out["reminds_in_a_new_session"] = pg2.locator("#main h1", has_text="Get this Mac ready").count() == 1
        pg2.close()
        pg.click('.tab[data-v="more"]'); pg.click('.mitem[data-go="setup"]'); pg.wait_for_selector(".rdy-panel", timeout=10000)
        out["setup_this_mac_panel"] = "2 required items to fix" in pg.inner_text(".rdy-panel").lower() and pg.inner_text("#main h2.sec >> nth=0").lower() == "this mac"
        pg.click('.rdy-panel [data-go="ready"]'); pg.wait_for_selector("#main h1")
        out["reopen_from_setup"] = pg.inner_text("#main h1") == "Get this Mac ready"
        shut(ctx)

        # ---------- offline: links need internet, an install waits and starts by itself when the Mac is online ----------
        M.update(fresh()); ctx, pg = page(1440, 1700, offline=True); goto(pg)
        out["offline_note"] = (lambda t: "offline" in t and "links need internet" in t and "wait until it is online again" in t)(pg.inner_text(".rdy-off").lower())
        out["offline_link_hint"] = "Needs internet" in pg.inner_text("#rdy-braw_sdk")
        out["offline_auto_hint"] = "installs as soon as it is online" in pg.inner_text("#rdy-ffmpeg")
        pg.click("#rdy-ffmpeg [data-rdy-install]"); pg.wait_for_selector("#rdy-ffmpeg .rdy-prog", timeout=6000)
        out["offline_install_waits"] = "Waiting until this Mac is online" in pg.inner_text("#rdy-ffmpeg .rdy-pt") and ("install", "ffmpeg") not in M["calls"]
        shot(pg, "4-offline", "dark-1440")
        M["hold"] = True
        pg.evaluate("Object.defineProperty(navigator,'onLine',{get:()=>true,configurable:true}); window.dispatchEvent(new Event('online'))"); pg.wait_for_selector("#rdy-ffmpeg [data-rdy-stop]", timeout=8000)
        out["online_again_starts_install"] = ("install", "ffmpeg") in M["calls"] and pg.locator(".rdy-off").count() == 0
        shut(ctx)

        # ---------- inline "Needs X: Install" where a feature cannot work, and the AI picker ----------
        M.update(fresh()); M["needed"] = False; M["first_run"] = False
        ST = {"scenario": "needs_decoder", "extra": {"needs": NEEDS}}
        ctx, pg = page(1440, 1100, ST=ST); goto(pg)
        pg.click('.tab[data-v="reports"]'); pg.click('#phead [data-go="library"]'); pg.wait_for_selector(".clr.vid", timeout=20000)
        pg.locator(".clr.vid .th").first.click(); pg.wait_for_selector(".plyr.on"); pg.wait_for_selector("#pl-state:not([hidden])", timeout=10000); pg.wait_for_timeout(600)
        out["player_needs_inline_from_the_document"] = "needs redline: install" in nrm(pg.inner_text("#pl-state")) and pg.locator("#pl-state [data-ready-item=redline][data-ready-auto]").count() == 1
        pg.click("#pl-state [data-ready-item=redline]"); pg.wait_for_selector("#rdy-redline", timeout=8000); pg.wait_for_timeout(700)
        out["inline_install_starts_and_opens_row"] = ("install", "redline") in M["calls"] and pg.locator(".plyr").count() == 0 and pg.evaluate("document.activeElement.closest('#rdy-redline') !== null") and pg.locator("#rdy-redline .rdy-prog").count() == 1
        shut(ctx)

        M.update(fresh()); M["needed"] = False
        ctx, pg = page(1440, 1400); goto(pg)
        pg.click('.tab[data-v="more"]'); pg.click('.mitem[data-go="group"]'); pg.wait_for_selector(".rdy-inline", timeout=8000)
        out["group_needs_inline"] = "needs tailscale: install" in nrm(pg.inner_text(".rdy-inline")) and "cannot work" in nrm(pg.inner_text(".rdy-inline"))
        pg.click('.tab[data-v="more"]'); pg.click('.mitem[data-go="setup"]'); pg.wait_for_selector("#sl-ai", timeout=10000); pg.wait_for_timeout(500)
        out["agents_needs_inline_in_setup"] = "needs slate reading ai: install" in nrm(pg.inner_text("#sl-agent >> xpath=ancestor::div[contains(@class,'rule')]"))
        out["agents_switch_still_there"] = pg.is_checked("#sl-agent")
        # the picker
        out["picker_default_none"] = pg.is_checked('input[name="ai-p"][value="none"]') and "Nothing leaves this Mac" in pg.inner_text("#ai-svc")
        out["picker_options"] = pg.locator('input[name="ai-p"]').count() == 4 and [t.strip() for t in pg.locator(".ai-opt").all_inner_texts()[:4]] == ["None", "Claude", "Gemini", "ChatGPT"]
        pg.check('input[name="ai-p"][value="claude"]'); pg.wait_for_selector("#sl-ai [data-ai-check]", timeout=6000); pg.wait_for_timeout(500)
        out["pick_claude_saved"] = M["ai"]["slate_ai_provider"] == "claude"
        out["cli_found_not_signed_in"] = "Found, not signed in" in pg.inner_text("#sl-ai .ai-box") and "type claude and sign in" in pg.inner_text("#sl-ai .ai-box")
        out["service_line_claude"] = "Anthropic" in pg.inner_text("#ai-svc") and "one frame" in pg.inner_text("#ai-svc")
        pg.check('input[name="ai-p"][value="gemini"]'); pg.wait_for_timeout(700)
        out["cli_not_found_with_install_link"] = "Not found on this Mac" in pg.inner_text("#sl-ai .ai-box") and pg.locator("#sl-ai a.btn[href^='https://github.com/google-gemini']").count() == 1 and "Google" in pg.inner_text("#ai-svc")
        pg.check('input[name="ai-p"][value="openai"]'); pg.wait_for_timeout(700)
        out["cli_found_signed_in"] = "Found and signed in" in pg.inner_text("#sl-ai .ai-box") and "OpenAI" in pg.inner_text("#ai-svc")
        pg.check('input[name="ai-p"][value="claude"]'); pg.wait_for_timeout(500)
        pg.check('input[name="ai-m"][value="api_key"]'); pg.wait_for_selector("#ai-key", timeout=6000)
        k = pg.locator("#ai-key")
        out["key_field_masked"] = k.get_attribute("type") == "password" and k.get_attribute("autocomplete") == "off" and "Keychain" in pg.inner_text("#sl-ai")
        k.fill("sk-ant-SECRET-1234"); pg.click("[data-ai-save]"); pg.wait_for_selector("#sl-ai .chip.ok", timeout=6000); pg.wait_for_timeout(300)
        out["key_saved_to_keychain_route"] = ("key", "claude", True) in M["calls"]
        out["key_never_in_settings"] = all("SECRET" not in json.dumps(x) for x in M["posts"]) and pg.input_value("#ai-key") == "" and "SECRET" not in pg.content()
        out["key_saved_state"] = "Key saved" in pg.inner_text("#sl-ai") and pg.locator("[data-ai-rm]").count() == 1
        pg.fill("#ai-model", "claude-sonnet-x"); pg.press("#ai-model", "Enter"); pg.locator("#ai-model").blur(); pg.wait_for_timeout(600)
        out["model_saved"] = M["ai"]["slate_ai_model"] == "claude-sonnet-x"
        pg.click("[data-ai-test]"); pg.wait_for_function("document.querySelector('#ai-res') && /It works/.test(document.querySelector('#ai-res').textContent)", timeout=8000)
        out["test_result"] = "Scene 12A · Shot 3 · Take 2 (93% sure)" in pg.inner_text("#ai-res") and ("test",) in M["calls"]
        pg.click("[data-ai-rm]"); pg.wait_for_timeout(600)
        out["key_removed"] = M["key_set"].get("claude") is False and pg.locator("[data-ai-rm]").count() == 0
        pg.check('input[name="ai-p"][value="none"]'); pg.wait_for_timeout(600)
        out["none_hides_the_rest"] = pg.locator("[data-ai-test]").count() == 0 and pg.locator('input[name="ai-m"]').count() == 0 and "Nothing leaves this Mac" in pg.inner_text("#ai-svc")
        a2 = pg.evaluate(AUDIT); out["look_a_picker"] = a2["n"] > 10 and not a2["bad"]
        # the first-run item opens the same picker (app:setup/slates)
        pg.click('.tab[data-v="more"]'); pg.click('.mitem[data-go="setup"]'); pg.wait_for_selector(".rdy-panel"); pg.click('.rdy-panel [data-go="ready"]'); pg.wait_for_selector("#rdy-slate_ai")
        pg.click("#rdy-slate_ai [data-rdy-app]"); pg.wait_for_selector("#sl-ai", timeout=8000); pg.wait_for_timeout(600)
        out["first_run_item_opens_picker"] = pg.evaluate("document.activeElement && document.activeElement.name === 'ai-p'") and pg.evaluate("S.view") == "setup"
        shut(ctx)

        # ---------- screenshots: dark / light x 1440 / 390 ----------
        for theme in ("dark", "light"):
            for w, h in ((1440, 1900), (390, 3700)):
                tag = "%s-%d" % (theme, w)
                M.update(fresh()); ctx, pg = page(w, h, theme); goto(pg)
                if w == 390:
                    out["phone_no_hscroll_ready_%s" % theme] = pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
                    sz = pg.evaluate("[...document.querySelectorAll('.rdy-row .btn, .rdy-bar .btn')].map(e=>e.getBoundingClientRect().height)")
                    out["phone_tap_targets_%s" % theme] = bool(sz) and min(sz) >= 30
                shot(pg, "1-first-run-required-missing", tag)
                M["hold"] = True; pg.click("#rdy-ffmpeg [data-rdy-install]"); pg.wait_for_selector("#rdy-ffmpeg .rdy-prog"); pg.click("#rdy-redline [data-rdy-install]"); pg.wait_for_selector("#rdy-redline .rdy-prog"); pg.wait_for_timeout(2000)
                shot(pg, "2-install-progress", tag)
                M["hold"] = False
                for i in M["items"]:
                    i["install"] = None
                by("ffmpeg")["status"] = "ok"; by("python_parts")["status"] = "ok"
                pg.click("[data-rdy-check]"); pg.wait_for_function("document.querySelector('[data-rdy-go]').textContent === 'Continue'", timeout=8000); pg.wait_for_timeout(300)
                shot(pg, "3-required-ready-continue", tag)
                shut(ctx)
                M.update(fresh()); ctx, pg = page(w, h, theme, offline=True); goto(pg); shot(pg, "4-offline", tag); shut(ctx)
                # inline needs: the player banner, the Group page, then Setup (This Mac + the AI picker)
                M.update(fresh()); M["needed"] = False; M["ai"]["slate_ai_provider"] = "claude"
                ctx, pg = page(w, 1100 if w == 1440 else 1500, theme, ST={"scenario": "needs_decoder", "extra": {"needs": NEEDS}}); goto(pg)
                pg.click('.tab[data-v="reports"]'); pg.click('#phead [data-go="library"]'); pg.wait_for_selector(".clr.vid", timeout=20000)
                pg.locator(".clr.vid .th").first.click(); pg.wait_for_selector("#pl-state:not([hidden])", timeout=10000); pg.wait_for_timeout(800)
                shot(pg, "5-inline-needs-player", tag)
                pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
                pg.click('.tab[data-v="more"]'); pg.click('.mitem[data-go="group"]'); pg.wait_for_selector(".rdy-inline"); pg.wait_for_timeout(300)
                shot(pg, "6-inline-needs-group", tag)
                pg.click('.tab[data-v="more"]'); pg.click('.mitem[data-go="setup"]'); pg.wait_for_selector("#sl-ai"); pg.wait_for_timeout(600)
                if shots:
                    pg.locator(".rdy-panel").screenshot(path=os.path.join(shots, "7-setup-this-mac-panel-%s.png" % tag))
                    pg.locator("#sl-ai").scroll_into_view_if_needed(); pg.locator("#sl-ai").screenshot(path=os.path.join(shots, "8-slate-ai-picker-cli-%s.png" % tag))
                pg.check('input[name="ai-m"][value="api_key"]'); pg.wait_for_selector("#ai-key"); pg.fill("#ai-key", "sk-ant-XXXX"); pg.click("[data-ai-save]"); pg.wait_for_selector("#sl-ai .chip.ok"); pg.click("[data-ai-test]")
                pg.wait_for_function("/It works/.test(document.querySelector('#ai-res').textContent)", timeout=8000); pg.wait_for_timeout(300)
                if shots:
                    pg.locator("#sl-ai").screenshot(path=os.path.join(shots, "9-slate-ai-picker-key-and-test-%s.png" % tag))
                if w == 390:
                    out["phone_no_hscroll_setup_%s" % theme] = pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
                shut(ctx)
        out["console_errors"] = errs
        out["native_dialogs"] = dialogs
        b.close()
    checks = {k: v for k, v in out.items() if isinstance(v, bool) and k != "ok"}
    out["failed"] = [k for k, v in checks.items() if not v]
    out["ok"] = not out["failed"] and not out["console_errors"] and not out["native_dialogs"]
finally:
    srv.terminate()
    try: srv.wait(10)
    except Exception: srv.kill()
    print(json.dumps(out, indent=1))
    print("root:", root, "vols:", vols)
sys.exit(0 if out["ok"] else 1)
