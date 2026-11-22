"""Page test for the Proxies / dailies preview (fix/proxies-dialog): ONE large preview (no Before), its size at 1280 / 1920 / 390 px, the clean burn-in name,
the labeled "Source" scope line, nothing clipped, the "Choose LUT" link in the missing-LUT message, and the click to full size. Both the Dailies page and the Player's export panel (dialog).
ONE headless Chromium and ONE headless WebKit (a new context per size), temp profiles, the REAL app on a private data folder, the player/queue API from tests/player_fixture.py (fixture only).
Not collected by pytest.   usage: DIT_VENV_PY=<python> python3 tests/ui_proxies_dialog.py OUT_DIR"""
import json, os, subprocess, sys, tempfile, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for, quiet_first_run
import player_fixture as FX
OUT = sys.argv[1] if len(sys.argv) > 1 else __import__("tempfile").mkdtemp(prefix="uipd-shots-")
PORT = int(os.environ.get("DIT_TEST_PORT", 2643))
SB = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server"
here = os.path.dirname(os.path.abspath(__file__))
os.makedirs(OUT, exist_ok=True); os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uipxdlg-", dir=SANDBOX)
py = os.environ.get("DIT_VENV_PY", SB + "/av-venv/bin/python")
base_env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1")
subprocess.run([py, os.path.join(here, "ui_avsync_seed.py"), root], check=True, env=base_env)
vols = tempfile.mkdtemp(prefix="uipxdlgvols-", dir=SANDBOX)
env = dict(base_env, DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(root, "none.env"))
quiet_first_run(env["DIT_STATE_DIR"])
srv = subprocess.Popen([py, os.path.join(here, "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
media = FX.make_media(os.path.join(root, "fxmedia"))
results, errs = [], []
LONG = "GH018953.MP4 (3 chapters, +9 sidecars)"


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


def ok(name, cond, detail=None):
    results.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  " + json.dumps(detail, default=str)[:700]))


# every element that hides its overflow must show all of its content; text may not run past the window edge
CLIP_JS = """(host)=>{const H=document.querySelector(host);const bad=[];
 for(const e of H.querySelectorAll('*')){const cs=getComputedStyle(e);if(cs.display==='none'||!e.getClientRects().length)continue;
  if(e.closest('.px-fr'))continue;                                    // the picture crops its own frame on purpose
  const hid=['hidden','clip'].includes(cs.overflowY)||['hidden','clip'].includes(cs.overflowX);
  if(hid&&(e.scrollHeight>e.clientHeight+1||e.scrollWidth>e.clientWidth+1))bad.push([e.className||e.tagName,'overflow',e.scrollWidth+'x'+e.scrollHeight,e.clientWidth+'x'+e.clientHeight]);
  if(cs.textOverflow==='ellipsis'&&e.scrollWidth>e.clientWidth+1)bad.push([e.className||e.tagName,'ellipsis']);
  const own=[...e.childNodes].some(n=>n.nodeType===3&&n.textContent.trim());
  if(own){const r=e.getBoundingClientRect();if(r.right>innerWidth+1||r.left<-1)bad.push([e.className||e.tagName,'off-window',Math.round(r.left),Math.round(r.right)])}}
 return bad.slice(0,8)}"""
BOX_JS = """(s)=>{const e=document.querySelector(s);if(!e)return null;const r=e.getBoundingClientRect();return{l:r.left,t:r.top,r:r.right,b:r.bottom,w:r.width,h:r.height}}"""


def checks(pg, tag, mode, w, engine):
    ev = pg.evaluate
    # ---- ONE large preview, no Before
    ok("%s-no-before-frame" % tag, ev("document.querySelectorAll('#px-before').length") == 0 and ev("document.querySelectorAll('.px-fr').length") == 1 and "Before" not in ev("document.querySelector('#px-pvw').innerText"), ev("document.querySelector('#px-pvw').innerText"))
    f, pv = ev(BOX_JS, "#px-after"), ev(BOX_JS, "#px-pvw")
    par = ev("parseFloat(getComputedStyle(document.querySelector('#px-pvw')).getPropertyValue('--par'))||1.7778")
    inner = ev("(()=>{const p=document.querySelector('#px-pvw'),cs=getComputedStyle(p);return p.getBoundingClientRect().width-parseFloat(cs.paddingLeft)-parseFloat(cs.paddingRight)-parseFloat(cs.borderLeftWidth)-parseFloat(cs.borderRightWidth)})()")
    ok("%s-fills-width" % tag, abs(f["w"] - inner) <= 1.5, [f, inner])
    ok("%s-size-floor" % tag, f["w"] >= ({1280: 800, 1920: 1300, 390: 320}[w] if mode == "page" else {1280: 560, 1920: 560, 390: 270}[w]), f)
    ok("%s-16x9" % tag, abs(f["w"] / f["h"] - par) < .02 and abs(par - 16 / 9) < .02, [f, par])
    # ---- the burn-in is readable at that size, and carries the clean name
    its = ev("[...document.querySelectorAll('#px-after .px-it')].map(e=>({id:e.dataset.it,txt:e.textContent,fs:parseFloat(getComputedStyle(e).fontSize),r:e.getBoundingClientRect().toJSON()}))")
    nm = next((i for i in its if i["id"] == "name"), None)
    ok("%s-burn-in-name-clean" % tag, nm is not None and nm["txt"] == "GH018953.MP4", its)
    ok("%s-burn-in-readable" % tag, bool(its) and all(i["fs"] >= (16 if (w >= 1280 and mode == "page") else 12 if w >= 1280 else 10) for i in its), its)
    ok("%s-burn-in-inside-frame" % tag, all(i["r"]["left"] >= f["l"] - 1 and i["r"]["right"] <= f["r"] + 1 and i["r"]["top"] >= f["t"] - 1 and i["r"]["bottom"] <= f["b"] + 1 for i in its), [its, f])
    # ---- nothing clips
    host = "#px-page" if mode == "page" else ".dlg"
    ok("%s-nothing-clipped" % tag, not ev(CLIP_JS, host), ev(CLIP_JS, host))
    if mode == "dialog":      # the dialog body scrolls: its last line must be reachable and whole
        r = ev("""(()=>{const b=document.querySelector('.dlg-body')||document.querySelector('.dlg');b.scrollTop=1e6;const kids=[...b.querySelectorAll('*')].filter(e=>e.getClientRects().length&&e.getBoundingClientRect().height>0&&!(e.tagName==='INPUT'&&['radio','checkbox'].includes(e.type))&&getComputedStyle(e).opacity!=='0');
          const top=kids.reduce((m,e)=>e.getBoundingClientRect().bottom>m.getBoundingClientRect().bottom?e:m),last=top.getBoundingClientRect().bottom,br=b.getBoundingClientRect();const st=b.scrollTop;b.scrollTop=0;return{last,bottom:br.bottom,sh:b.scrollHeight,ch:b.clientHeight,st,who:top.tagName+'.'+top.className+' '+top.textContent.slice(0,40)}})()""")
        ok("%s-dialog-last-line-reachable" % tag, r["last"] <= r["bottom"] + 1, r)
    if mode == "page":
        n = ev("(()=>{const e=document.querySelector('.pxp-n');if(!e)return null;e.scrollIntoView({block:'center'});const r=e.getBoundingClientRect(),cs=getComputedStyle(e);return{txt:e.textContent.slice(-30),vis:r.bottom<=innerHeight&&r.top>=0,full:e.scrollHeight<=e.clientHeight+1,ov:cs.overflow,h:r.height,lh:parseFloat(cs.lineHeight)||16}})()")
        ok("%s-preset-note-whole" % tag, n and n["vis"] and n["full"] and n["txt"].endswith("change."), n)
        # ---- the scope line
        ev("window.scrollTo(0,0)")
        t = pg.inner_text(".pxp-tgt")
        ok("%s-scope-line-text" % tag, t.replace("\n", " ").lower().startswith("source") and "this card" in t and "·" not in t and " . " not in t and "." not in t.replace("Untitled", ""), t)
        g = ev("""(()=>{const s=document.querySelector('.pxp-tgt'),l=s.querySelector('.px-tl'),b=s.querySelector('.px-clr'),h=document.querySelector('.pxp-h');const R=e=>e.getBoundingClientRect();
          return{label:R(l).toJSON(),clr:R(b).toJSON(),sec:R(s).toJSON(),h:R(h).toJSON(),pvw:R(document.querySelector('#px-pvw')).toJSON(),btnVis:getComputedStyle(b).display}})()""")
        mid = lambda r: (r["top"] + r["bottom"]) / 2
        if w >= 560:
            ok("%s-scope-clear-same-row" % tag, abs(mid(g["label"]) - mid(g["clr"])) <= 8, g)
        ok("%s-scope-aligned-with-rows" % tag, abs(g["label"]["left"] - g["h"]["left"]) <= 1.5 and g["clr"]["right"] <= g["sec"]["right"] + .5 and abs(g["sec"]["left"] - g["pvw"]["left"]) <= 1 and abs(g["sec"]["right"] - g["pvw"]["right"]) <= 1, g)
    # ---- the LUT is missing: the message offers Choose LUT, which opens the picker
    note = ev("document.querySelector('#px-pvn').innerText")
    if "WebGL2" in note:
        ok("%s-choose-lut-link (no WebGL2 in this engine: message says so)" % tag, "needs WebGL2" in note, note)
    else:
        ok("%s-lut-message" % tag, "could not be found" in note and pg.locator("#px-pvn [data-pxchoose]").count() == 1 and "Choose LUT" in note, note)
        pg.locator("#px-pvn [data-pxchoose]").click(); pg.wait_for_timeout(250)
        ok("%s-choose-lut-focuses-picker" % tag, ev("document.activeElement && document.activeElement.hasAttribute('data-pxlm')"), ev("document.activeElement.outerHTML.slice(0,80)"))
        pg.keyboard.press("Escape"); pg.wait_for_timeout(150)
        if mode == "dialog" and not ev("!!document.querySelector('.dlg')"):
            return "closed"
    # ---- click the picture: full size view
    pg.locator("#px-after").scroll_into_view_if_needed(); fr = ev(BOX_JS, "#px-after")
    pg.mouse.click(fr["l"] + fr["w"] * .5, fr["t"] + fr["h"] * .5); pg.wait_for_selector(".px-lb .px-lbf", timeout=5000); pg.wait_for_timeout(900)
    lb = ev(BOX_JS, ".px-lbf"); big = ev("[...document.querySelectorAll('.px-lb .px-it')].map(e=>parseFloat(getComputedStyle(e).fontSize))")
    ok("%s-click-opens-full-size" % tag, lb is not None and lb["w"] >= fr["w"] - 1 and lb["r"] <= ev("innerWidth") + .5 and lb["b"] <= ev("innerHeight") + .5 and abs(lb["w"] / lb["h"] - par) < .02, [lb, fr])
    ok("%s-full-size-burn-in-readable" % tag, bool(big) and min(big) >= (16 if w >= 1280 else 10) and ev("!!document.querySelector('.px-lb .px-lbm')"), big)
    pg.screenshot(path=os.path.join(OUT, "proxies-fullsize-%s.png" % tag))
    pg.keyboard.press("Escape"); pg.wait_for_timeout(250)
    ok("%s-esc-closes-full-size-only" % tag, ev("document.querySelectorAll('.px-lb').length") == 0 and (mode == "page" or ev("!!document.querySelector('.dlg')")), None)
    pg.locator("[data-pxzoom]").focus(); pg.keyboard.press("Enter"); pg.wait_for_selector(".px-lb"); pg.click(".px-lbx"); pg.wait_for_timeout(200)
    ok("%s-full-size-button-and-close" % tag, ev("document.querySelectorAll('.px-lb').length") == 0 and ev("document.activeElement && document.activeElement.hasAttribute('data-pxzoom')"), None)
    return None


try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    pid = call("GET", "/projects")["projects"][0]["id"]; call("POST", "/project/active", {"id": pid})
    from playwright.sync_api import sync_playwright
    launched = 0
    with sync_playwright() as p:
        for engine in ("chromium", "webkit"):
            kw = {"args": ["--enable-unsafe-swiftshader", "--use-gl=angle", "--use-angle=swiftshader"]} if engine == "chromium" else {}
            b = getattr(p, engine).launch(headless=True, **kw); launched += 1
            for w, h in ((1280, 900), (1920, 1080), (390, 844)):
                for mode in ("page", "dialog"):
                    tag = "%s-%d-%s" % (engine, w, mode)
                    ST = {"scenario": "ready", "log": None}
                    ctx = b.new_context(viewport={"width": w, "height": h}); FX.install(ctx, ST, media)
                    ctx.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1');localStorage.setItem('dit-sse','0')}catch(e){}")
                    pg = ctx.new_page(); pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(e)[:200]))
                    pg.route("**/_fxlut/**", lambda r: r.fulfill(status=404, body="no"))        # the clip's LUT cannot be found
                    pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); pg.evaluate("DITQueue.live([])"); pg.wait_for_timeout(300)
                    pg.click('.tab[data-v="library"]'); pg.wait_for_selector("[data-sel]", state="attached", timeout=20000); pg.wait_for_timeout(1200)
                    job = pg.evaluate("(()=>{const c=DITSlate.L.clips.find(x=>x.kind!=='sound');c.name=%s;return c.job_id})()" % json.dumps(LONG))
                    if mode == "page":
                        pg.evaluate("DITProxies.open({roll:%s,label:'this card (Untitled)'})" % json.dumps(job))
                        pg.wait_for_selector("#px-set .px-tile", timeout=15000)
                    else:
                        pg.evaluate("DITProxies.open({hook:{label:'Export',html:()=>'',url:()=>'/proxy',body:()=>({}),reveal(){}},clips:[DITSlate.L.clips.find(x=>x.kind!=='sound')],label:'GoPro 8953'})")
                        pg.wait_for_selector(".dlg #px-pvw", timeout=15000)
                    for _ in range(40):
                        if pg.evaluate("!document.querySelector('#px-after').classList.contains('empty')") and pg.evaluate("document.querySelector('#px-pvn').innerText.length>10 && !/Looking/.test(document.querySelector('#px-pvn').innerText)"): break
                        pg.wait_for_timeout(250)
                    if mode == "page":
                        if pg.evaluate("document.querySelector('[data-pxlut]').getAttribute('aria-pressed')") != "true": pg.click("[data-pxlut]")
                    else:
                        pg.evaluate("(()=>{const l=document.querySelector('[data-pxlut]');if(l&&l.getAttribute('aria-pressed')!=='true')l.click()})()")
                    pg.evaluate("(()=>{const m=document.querySelector('[data-pxwm]');if(m&&m.getAttribute('aria-pressed')!=='true')m.click()})()"); pg.wait_for_timeout(500)
                    pg.evaluate("(()=>{const c=document.querySelector('[data-pxit=\"name:on\"]');if(c&&!c.checked)c.click()})()"); pg.wait_for_timeout(400)
                    pg.evaluate("(()=>{const s=document.querySelector('[data-pxo=burn]');if(s&&s.value==='off'){s.value='source';s.dispatchEvent(new Event('change',{bubbles:true}))}})()"); pg.wait_for_timeout(500)
                    pg.screenshot(path=os.path.join(OUT, "proxies-%s.png" % tag), full_page=(mode == "page"))
                    checks(pg, tag, mode, w, engine)
                    ctx.close()
            b.close()
    print("browser instances launched:", launched)
except Exception:
    import traceback; traceback.print_exc(); results.append(("harness", False, "exception"))
finally:
    srv.terminate()
    try: srv.wait(10)
    except Exception: pass
    bad = [r for r in results if not r[1]]
    print(json.dumps({"checks": len(results), "failed": len(bad), "console_errors": [e for e in errs if "400 (Bad Request)" not in e and "404" not in e][:5], "browser_instances": 2}))
    print("scratch (to delete):", root, vols)
    sys.exit(1 if bad else 0)
