"""The header Mac icons, their tooltip and the Mac popup (fix/rel-icons). Headless page check, ONE Chromium with a temp profile, closed at the end; not collected by pytest.
The server is real (tests/ui2_rig.py, DIT_NO_GUI_OPEN=1 DIT_NO_MACOS_NOTIFY=1); the team list, the popup facts and the rename are mocked on the page (page.route) so every state can be shown.
usage: ~/.pyenv/versions/3.10.12/bin/python3 tests/ui_macs.py [SHOT_DIR]      env UI_PORT (default 2890)"""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui2_rig import Rig

PORT = int(os.environ.get("UI_PORT", "2890"))
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
T = {}


def ok(name, cond, info=""):
    T[name] = bool(cond)
    print(("PASS " if cond else "FAIL ") + name, "" if cond else info)


NOW = time.time()
ME = {"id": "u-me", "self": True, "name": "Edit Suite", "computer_name": "Edit Suite", "state": "self", "cause": None, "note": None, "last_seen": None, "url": None, "slot": 0,
      "version": "2.0.0", "protocol": 5, "custom": False, "pending_for": []}
PEER = {"id": "u-b", "self": False, "name": "DIT Cart", "computer_name": "DIT Cart", "state": "connected", "cause": None, "note": None, "last_seen": NOW, "url": "http://100.64.0.2:2560",
        "slot": 1, "code": "ok", "away_s": 0, "rtt_ms": 42, "version": "2.0.0", "protocol": 5, "sync_state": "synced", "synced_at": NOW - 30, "rows_waiting": 0, "files_waiting": 0}
STATE = {"macs": [dict(ME), dict(PEER)], "ts": "running", "delay": 0}
LINK = {"role": "node", "state": "synced", "tone": "ok", "text": "Synced with DIT Cart (3 s ago)", "peer": "DIT Cart"}
DEV = {"host": "dit-cart", "dns": "dit-cart.tailnet-example.ts.net", "ipv4": "100.64.0.2", "ipv6": "fd7a:115c:a1e0::2", "online": True, "last_seen": NOW, "os": "macOS", "direct": True, "relay": None, "latency_ms": None}
RENAMES = []


def mock(pg):
    def jr(route, body, code=200):
        route.fulfill(status=code, content_type="application/json", body=json.dumps(body))

    def link(route):
        macs = STATE["macs"]; peer = macs[1] if len(macs) > 1 else None
        st = "single" if not peer else ("synced" if peer["state"] == "connected" else "not_syncing")
        txt = {"connected": "Synced with DIT Cart (3 s ago)", "paused": "The other Mac is on a different version (protocol/schema): sync is paused, both keep working", "away": "Not syncing: the other Mac is not reachable"}.get(peer["state"] if peer else "", "This Mac only")
        jr(route, dict(LINK, state=st, tone="ok" if st == "synced" else "bad", text=txt, peer=peer["name"] if peer else None))
    pg.route("**/api/repl/link", link); pg.route("**/api/node/link", link)
    pg.route("**/api/node/macs", lambda r: jr(r, {"macs": STATE["macs"]}))

    def mac(route):
        q = route.request.url.split("id=")[-1]
        m = next((x for x in STATE["macs"] if x["self"] or x["id"] == q), None) if q == "self" else next((x for x in STATE["macs"] if x["id"] == q), None)
        if q == "self": m = STATE["macs"][0]
        ts = STATE["ts"]
        d = {"mac": m, "tailscale": {"installed": ts != "missing", "state": ts, "message": {"missing": "Tailscale is not installed on this Mac. DIT+ only needs it to reach another Mac away from the same Wi-Fi.", "logged_out": "Tailscale is signed out on this Mac. Open Tailscale from the menu bar and sign in."}.get(ts, ""), "device": dict(DEV, direct=STATE.get("direct", True), relay=None if STATE.get("direct", True) else "fra") if ts == "running" else None},
             "dit": {"port": 2560, "version": m["version"], "sync_version": m["protocol"]},
             "sync": None if m["self"] else {"state": m.get("sync_state"), "last_sync": m.get("synced_at"), "rows_waiting": m.get("rows_waiting"), "files_waiting": 0}}
        if STATE["delay"]:
            time.sleep(STATE["delay"])
        jr(route, d)
    pg.route(lambda u: "/api/node/mac?" in u, mac)

    def name(route):
        b = json.loads(route.request.post_data or "{}"); RENAMES.append(b.get("name"))
        n = (b.get("name") or "").strip()
        STATE["macs"][0].update(name=n or ME["computer_name"], custom=bool(n), pending_for=["DIT Cart"] if n else [])
        jr(route, {"ok": True, "display_name": STATE["macs"][0]["name"], "computer_name": ME["computer_name"], "custom": bool(n)})
    pg.route("**/api/node/name", name)


def pixel(pg, expr):
    return pg.evaluate("""(e)=>{const el=eval(e);const c=document.createElement('canvas');c.width=c.height=1;const x=c.getContext('2d',{willReadFrequently:true});x.fillStyle='#000';x.fillRect(0,0,1,1);x.fillStyle=el;x.fillRect(0,0,1,1);return [...x.getImageData(0,0,1,1).data].slice(0,3)}""", expr)


def lum(c):
    f = lambda v: (v / 255 / 12.92) if v / 255 <= 0.03928 else (((v / 255 + 0.055) / 1.055) ** 2.4)
    return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2])


def ratio(a, b):
    la, lb = sorted([lum(a), lum(b)], reverse=True)
    return (la + 0.05) / (lb + 0.05)


def sh(pg, kind, name):
    if shots:
        os.makedirs(os.path.join(shots, kind), exist_ok=True)
        pg.screenshot(path=os.path.join(shots, kind, name))


def poll_wait(pg, ms=1500):
    pg.evaluate("window.__linkRefresh && window.__linkRefresh()"); pg.wait_for_timeout(ms)


BOX = """(sels)=>Object.fromEntries(sels.map(s=>{const e=document.querySelector(s);if(!e)return[s,null];const r=e.getBoundingClientRect();return[s,[r.x,r.y,r.width,r.height].map(v=>Math.round(v*10)/10)]}))"""
SHELL = [".app>.top", "#brand", "#stat", "#alerts-btn", "#theme", "#proj"]


def diff(a, b, tol=0.6):
    return [(k, a[k], b.get(k)) for k in a if a[k] and (b.get(k) is None or any(abs(p - q) > tol for p, q in zip(a[k], b[k])))]


# NO OVERLAP in the popup: every interactive box (the x, Rename, the Copy buttons, Close) is measured; no two may intersect,
# the Copy / Rename buttons share one box size and one column, the right edge of that column is the x's and the Close button's, Close sits centered in the footer, and its FOCUS RING
# (outline + offset, shown for keyboard focus) lies inside the dialog and inside the footer's bottom edge, and over no other button.
OVL = """() => { const d = document.querySelector('.dlg.mx'), D = d.getBoundingClientRect(); const bx = (e) => { const r = e.getBoundingClientRect(); return {x: r.x, y: r.y, r: r.right, b: r.bottom, w: r.width, h: r.height}; };
  const nm = (e) => e.dataset.mxCopy ? 'copy-' + e.dataset.mxCopy : e.dataset.mxClose ? 'close' : e.dataset.mxRename ? 'rename' : e.hasAttribute('data-dlg-x') ? 'x' : e.className;
  const act = [...d.querySelectorAll('button, input, select, a')].filter(e => e.offsetParent !== null).map(e => ({n: nm(e), ...bx(e)}));
  const ov = []; for (let i = 0; i < act.length; i++) for (let j = i + 1; j < act.length; j++) { const a = act[i], b = act[j]; if (a.x < b.r - .5 && b.x < a.r - .5 && a.y < b.b - .5 && b.y < a.b - .5) ov.push([a.n, b.n]); }
  const cl = d.querySelector('[data-mx-close]'), C = bx(cl), ft = bx(d.querySelector('.mx-foot')), cs = getComputedStyle(cl), ow = parseFloat(cs.outlineWidth) || 0, oo = parseFloat(cs.outlineOffset) || 0;
  const ring = {x: C.x - oo - ow, y: C.y - oo - ow, r: C.r + oo + ow, b: C.b + oo + ow};
  const side = act.filter(a => /^(copy|rename)/.test(a.n)), xb = act.find(a => a.n === 'x');
  return {ov, ring: ringTest(ring, D, ft, act), side: side.map(a => [a.n, Math.round(a.w * 10) / 10, Math.round(a.h * 10) / 10, Math.round(a.r * 10) / 10]), x: xb ? Math.round(xb.r * 10) / 10 : null, close: Math.round(C.r * 10) / 10,
    centered: Math.abs((C.y + C.h / 2) - (ft.y + 1 + (ft.h - 1) / 2)) < 1, outline: [ow, oo, cs.outlineStyle]};
  function ringTest(g, D, ft, act) { const bad = []; if (g.x < D.x + 1 || g.r > D.right - 1 || g.y < D.y + 1 || g.b > D.bottom - 1) bad.push('outside the dialog'); if (g.b > ft.b + .5) bad.push('below the footer'); if (g.y < ft.y) bad.push('above the footer line');
    act.filter(a => a.n !== 'close' && a.x < g.r && g.x < a.r && a.y < g.b && g.y < a.b).forEach(a => bad.push('over ' + a.n)); return bad; } }"""


def overlap_checks(pg, tag, kind):
    pg.keyboard.press("Shift+Tab"); pg.keyboard.press("Tab"); pg.wait_for_timeout(200)          # keyboard focus on Close: the ring is drawn
    r = pg.evaluate(OVL)
    ok("popup-no-overlap-%s-%s" % (kind, tag), not r["ov"], r["ov"])
    ok("popup-focus-ring-inside-%s-%s" % (kind, tag), r["outline"][2] == "solid" and not r["ring"], (r["outline"], r["ring"]))
    ok("popup-close-centered-in-footer-%s-%s" % (kind, tag), r["centered"])
    ok("popup-right-column-one-size-%s-%s" % (kind, tag), len(r["side"]) >= 2 and len({(s[1], s[2]) for s in r["side"]}) == 1 and len({s[3] for s in r["side"]}) == 1, r["side"])
    ok("popup-right-edge-aligned-%s-%s" % (kind, tag), r["x"] is not None and abs(r["x"] - r["close"]) < 0.6 and all(abs(s[3] - r["close"]) < 0.6 for s in r["side"]), (r["x"], r["close"], r["side"]))


os.environ.setdefault("DIT_CLASSIC_SCROLLBARS", "1")       # the ordinary 15 px scrollbar: a bar inside the popup would show here
rig = Rig(PORT)
browsers = 1
try:
    for theme, width in (("dark", 1440), ("light", 1440), ("dark", 390), ("light", 390)):
        tag = "%s-%d" % (theme, width)
        STATE.update(macs=[dict(ME), dict(PEER)], ts="running", delay=0, direct=True)
        pg = rig.page(width, 900, theme, mock=mock)
        pg.wait_for_selector("#stat button[data-mac]", timeout=15000)
        ic = lambda: pg.query_selector_all("#stat button[data-mac]")
        ok("icons-%s-two" % tag, len(ic()) == 2 and pg.evaluate("document.querySelector('#stat').dataset.count") == "2")
        cl = pg.evaluate("[...document.querySelectorAll('#stat button[data-mac]')].map(b=>b.className)")
        ok("self-first-neutral-%s" % tag, "self" in cl[0] and "ok" in cl[1], cl)
        shape = pg.evaluate("[...document.querySelectorAll('#stat button[data-mac]')].map(b=>b.querySelector('svg').innerHTML)")
        ok("shapes-differ-%s" % tag, len(set(shape)) == 2 and "7.5 8.2" in shape[1] and "fill-opacity" in shape[0], shape)
        lab = pg.evaluate("[...document.querySelectorAll('#stat button[data-mac]')].map(b=>b.getAttribute('aria-label'))")
        ok("aria-%s" % tag, "Edit Suite" in lab[0] and "This Mac" in lab[0] and "DIT Cart" in lab[1] and "Connected" in lab[1], lab)
        hdr = pixel(pg, "getComputedStyle(document.querySelector('.app>.top')).backgroundColor")
        for i, nm in enumerate(("self", "ok")):
            fg = pixel(pg, "getComputedStyle(document.querySelectorAll('#stat button[data-mac]')[%d]).color" % i)
            ok("contrast-%s-%s" % (nm, tag), ratio(fg, hdr) >= 3.0, round(ratio(fg, hdr), 2))
        base = pg.evaluate(BOX, SHELL)
        # hover: the tooltip names the Mac
        ic()[1].hover(); pg.wait_for_timeout(250)
        tv = pg.evaluate("(()=>{const t=document.getElementById('mac-tip');return t&&!t.hidden?t.innerText:''})()")
        ok("tooltip-hover-%s" % tag, "DIT Cart" in tv and "Connected" in tv and pg.evaluate("document.getElementById('mac-tip').getAttribute('role')") == "tooltip", tv)
        ok("tooltip-no-title-%s" % tag, pg.evaluate("![...document.querySelectorAll('#stat, #stat *')].some(e=>e.hasAttribute('title'))"))
        sh(pg, "icons", "hover-connected-%s.png" % tag)
        # the pointer travels onto the tip: it stays
        r = pg.evaluate("(()=>{const t=document.getElementById('mac-tip').getBoundingClientRect();return[t.x+t.width/2,t.y+t.height/2]})()")
        pg.mouse.move(r[0], r[1]); pg.wait_for_timeout(400)
        ok("tooltip-stays-%s" % tag, pg.evaluate("!document.getElementById('mac-tip').hidden"))
        pg.keyboard.press("Escape"); pg.wait_for_timeout(100)
        ok("tooltip-esc-%s" % tag, pg.evaluate("document.getElementById('mac-tip').hidden"))
        pg.mouse.move(5, 500); pg.wait_for_timeout(300)
        # keyboard focus shows the same text
        pg.evaluate("document.querySelectorAll('#stat button[data-mac]')[1].focus()"); pg.keyboard.press("Shift+Tab"); pg.keyboard.press("Tab"); pg.wait_for_timeout(200)
        ok("tooltip-focus-%s" % tag, "DIT Cart" in pg.evaluate("document.getElementById('mac-tip').innerText"), pg.evaluate("document.getElementById('mac-tip').innerText"))
        pg.evaluate("document.activeElement.blur()")
        # connected -> away: same boxes
        STATE["macs"][1].update(state="away", code="away", away_s=5, cause="Not reachable from this Mac", last_seen=NOW - 3600, sync_state="not_syncing"); poll_wait(pg)
        ok("blip-no-alert-%s" % tag, pg.evaluate("DITAlerts.virtual().length") == 0, pg.evaluate("JSON.stringify(DITAlerts.virtual())"))
        STATE["macs"][1].update(away_s=75); poll_wait(pg)
        ok("absence-alert-%s" % tag, pg.evaluate("DITAlerts.virtual().length") == 1 and "away" in pg.evaluate("DITAlerts.virtual()[0].text"), pg.evaluate("JSON.stringify(DITAlerts.virtual())"))
        cl = pg.evaluate("[...document.querySelectorAll('#stat button[data-mac]')].map(b=>b.className)")
        ok("away-red-%s" % tag, "bad" in cl[1], cl)
        fg = pixel(pg, "getComputedStyle(document.querySelectorAll('#stat button[data-mac]')[1]).color")
        ok("contrast-bad-%s" % tag, ratio(fg, hdr) >= 3.0, round(ratio(fg, hdr), 2))
        ok("away-no-move-%s" % tag, not diff(base, pg.evaluate(BOX, SHELL)), diff(base, pg.evaluate(BOX, SHELL)))
        ic()[1].hover(); pg.wait_for_timeout(250)
        tv = pg.evaluate("document.getElementById('mac-tip').innerText")
        ok("tooltip-away-lastseen-%s" % tag, "Not reachable from this Mac" in tv and "Last seen" in tv, tv)
        sh(pg, "icons", "hover-away-%s.png" % tag)
        pg.mouse.move(5, 500)
        STATE["macs"][1].update(state="paused", code="paused_version", away_s=0, cause="Different version, sync paused"); poll_wait(pg)
        ok("paused-text-%s" % tag, "Different version, sync paused" in pg.evaluate("document.querySelectorAll('#stat button[data-mac]')[1].getAttribute('aria-label')"))
        sh(pg, "icons", "away-%s.png" % tag)
        for cd, txt in (("clock", "Clocks differ"), ("held", "Some changes held")):
            STATE["macs"][1].update(state="paused", code=cd, cause=txt); poll_wait(pg)
            ok("code-%s-%s" % (cd, tag), txt in pg.evaluate("document.querySelectorAll('#stat button[data-mac]')[1].getAttribute('aria-label')"))
        STATE["macs"][1].update(state="connected", code="catching_up", cause=None, last_seen=NOW, sync_state="synced", note="Catching up"); poll_wait(pg)
        ok("back-resolves-alert-%s" % tag, pg.evaluate("DITAlerts.virtual().length") == 0)
        cl = pg.evaluate("[...document.querySelectorAll('#stat button[data-mac]')].map(b=>b.className)")
        ok("catching-up-green-%s" % tag, "ok" in cl[1] and "Catching up" in pg.evaluate("document.querySelectorAll('#stat button[data-mac]')[1].getAttribute('aria-label')"), cl)
        STATE["macs"][1].update(note=None, code="ok"); poll_wait(pg)
        sh(pg, "icons", "connected-%s.png" % tag)
        # three Macs: one more icon, the block does not move or resize
        STATE["macs"].append(dict(PEER, id="u-c", name="Laptop B", computer_name="Laptop B", url="http://100.64.0.3:2560")); poll_wait(pg)
        ok("three-icons-%s" % tag, len(ic()) == 3)
        ok("three-no-move-%s" % tag, not diff(base, pg.evaluate(BOX, SHELL)), diff(base, pg.evaluate(BOX, SHELL)))
        sh(pg, "icons", "three-%s.png" % tag)
        STATE["macs"].pop(); poll_wait(pg)
        # the popup
        pg.wait_for_function("!document.querySelector('.dlg.mx')"); ic()[1].click(); pg.wait_for_selector(".dlg.mx .mx-r", timeout=8000); pg.wait_for_timeout(400)
        ok("popup-open-%s" % tag, pg.evaluate("document.getElementById('mac-tip').hidden") and pg.evaluate("document.querySelector('.dlg.mx [role]')||true"))
        ok("popup-focus-%s" % tag, pg.evaluate("document.activeElement.dataset.mxClose==='1'"))
        txt = pg.inner_text(".dlg.mx")
        ok("popup-fits-no-scroll-%s" % tag, pg.evaluate("(()=>{const s=document.querySelector('.dlg.mx .mx-scroll');return s.scrollHeight<=s.clientHeight+1})()"), pg.evaluate("(()=>{const s=document.querySelector('.dlg.mx .mx-scroll');return [s.scrollHeight,s.clientHeight]})()"))
        order = ["SYNC", "CONNECTION", "TAILSCALE DEVICE", "DIT+"]
        pos = [txt.upper().find(h) for h in order]
        ok("popup-order-%s" % tag, pos == sorted(pos) and min(pos) >= 0, pos)
        ok("popup-words-%s" % tag, "Sync version" in txt and "changes" in txt.lower() and "PROTOCOL" not in txt.replace("Protocol", "") and "dit-cart.tailnet-example.ts.net" in txt and "100.64.0.2" in txt, txt[:400])
        ok("popup-round-trip-%s" % tag, "Round trip: 42 ms" in txt and "Not reported" not in txt, txt[:300])
        box0 = pg.evaluate("(()=>{const r=document.querySelector('.dlg.mx').getBoundingClientRect();return[r.width,r.height]})()")
        rows0 = pg.evaluate("[...document.querySelectorAll('.dlg.mx .mx-r')].map(r=>Math.round(r.getBoundingClientRect().top))")
        exp_h = min(560, 900 - 32); exp_w = min(640, pg.evaluate("document.documentElement.clientWidth") - 32)      # this script runs with the classic 15 px bar (line 122): the popup is the page's width minus 32, and the page is 15 px narrower than the window
        ok("popup-size-%s" % tag, abs(box0[0] - exp_w) < 0.6 and abs(box0[1] - exp_h) < 0.6, (box0, exp_w, exp_h))
        sh(pg, "popups", "popup-connected-%s.png" % tag)
        overlap_checks(pg, tag, "peer")
        # values update in place: change the peer, rows stay where they are
        STATE["macs"][1].update(rows_waiting=7); pg.wait_for_timeout(5600)
        rows1 = pg.evaluate("[...document.querySelectorAll('.dlg.mx .mx-r')].map(r=>Math.round(r.getBoundingClientRect().top))")
        ok("popup-no-jump-%s" % tag, rows0 == rows1 and "7 changes" in pg.inner_text(".dlg.mx"), (rows0, rows1))
        # copy buttons
        pg.context.grant_permissions(["clipboard-read", "clipboard-write"])
        pg.click('.dlg.mx [data-mx-copy="ip4"]'); pg.wait_for_timeout(200)
        ok("copy-ip-%s" % tag, pg.inner_text('.dlg.mx [data-mx-copy="ip4"]') == "Copied")
        # Esc closes, focus returns to the icon
        pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
        ok("popup-esc-focus-%s" % tag, not pg.query_selector(".dlg.mx") and pg.evaluate("document.activeElement.dataset.mac")=="u-b", pg.evaluate("document.activeElement.outerHTML.slice(0,80)"))
        # relay + away popup
        STATE.update(direct=False); STATE["macs"][1].update(state="away", code="away", rtt_ms=None, cause="Not reachable from this Mac", last_seen=NOW - 7200); poll_wait(pg)
        pg.wait_for_function("!document.querySelector('.dlg.mx')"); ic()[1].click(); pg.wait_for_selector(".dlg.mx .mx-r"); pg.wait_for_timeout(400)
        t2 = pg.inner_text(".dlg.mx")
        ok("popup-away-latency-dash-%s" % tag, "Round trip" not in t2 and pg.evaluate("(()=>{const r=[...document.querySelectorAll('.dlg.mx .mx-r')].find(x=>x.querySelector('dt').textContent==='Latency');return r.querySelector('.mx-v').textContent})()") == "—", t2[:300])
        ok("popup-away-%s" % tag, "Not reachable from this Mac" in t2 and "Through a relay (Frankfurt): slower" in t2, t2[:300])
        sh(pg, "popups", "popup-away-%s.png" % tag)
        pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
        # tailscale missing
        STATE.update(ts="missing", direct=True); pg.wait_for_function("!document.querySelector('.dlg.mx')"); ic()[1].click(); pg.wait_for_selector(".dlg.mx .mx-r"); pg.wait_for_timeout(400)
        t3 = pg.inner_text(".dlg.mx")
        ok("popup-ts-missing-%s" % tag, "not installed" in t3 and abs(pg.evaluate("document.querySelector('.dlg.mx').getBoundingClientRect().height") - box0[1]) < 0.6, t3[:300])
        sh(pg, "popups", "popup-tailscale-missing-%s.png" % tag)
        pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
        STATE.update(ts="running")
        # rename: this Mac, inline, Esc cancels the edit only
        pg.wait_for_function("!document.querySelector('.dlg.mx')"); ic()[0].click(); pg.wait_for_selector(".dlg.mx .mx-r"); pg.wait_for_timeout(300)
        rows_a = pg.evaluate("[...document.querySelectorAll('.dlg.mx .mx-r')].map(r=>Math.round(r.getBoundingClientRect().top))")
        overlap_checks(pg, tag, "self")
        pg.click(".dlg.mx [data-mx-rename]"); pg.wait_for_timeout(150)
        ok("rename-inline-%s" % tag, pg.evaluate("document.activeElement.className")=="mx-in" and not pg.query_selector(".dlg-bg ~ .dlg-bg"), pg.evaluate("document.activeElement.outerHTML.slice(0,80)"))
        ok("rename-maxlen-%s" % tag, pg.evaluate("document.activeElement.maxLength") == 32)
        pg.keyboard.press("Escape"); pg.wait_for_timeout(200)
        ok("rename-esc-cancels-only-%s" % tag, bool(pg.query_selector(".dlg.mx")) and not pg.query_selector(".mx-in"))
        pg.click(".dlg.mx [data-mx-rename]"); pg.keyboard.type("  Cart <b>One</b>  "); sh(pg, "popups", "popup-rename-%s.png" % tag)
        pg.keyboard.press("Enter"); pg.wait_for_timeout(700)
        ok("rename-saved-%s" % tag, RENAMES and RENAMES[-1].strip() == "Cart <b>One</b>", RENAMES)
        ok("rename-pending-%s" % tag, "Not synced to DIT Cart yet" in pg.inner_text(".dlg.mx"), pg.inner_text(".dlg.mx")[:200])
        rows_b = pg.evaluate("[...document.querySelectorAll('.dlg.mx .mx-r')].map(r=>Math.round(r.getBoundingClientRect().top))")
        ok("rename-no-jump-%s" % tag, rows_a == rows_b, (rows_a, rows_b))
        ok("rename-text-not-html-%s" % tag, pg.evaluate("!document.querySelector('.dlg.mx b')") and "Cart <b>One</b>" in pg.inner_text(".dlg.mx"))
        pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
        ok("rename-header-label-%s" % tag, "Cart <b>One</b>" in pg.evaluate("document.querySelectorAll('#stat button[data-mac]')[0].getAttribute('aria-label')"), pg.evaluate("document.querySelectorAll('#stat button[data-mac]')[0].getAttribute('aria-label')"))
        # empty resets
        pg.wait_for_function("!document.querySelector('.dlg.mx')"); ic()[0].click(); pg.wait_for_selector(".dlg.mx .mx-r"); pg.click(".dlg.mx [data-mx-rename]"); pg.fill(".mx-in", ""); pg.keyboard.press("Enter"); pg.wait_for_timeout(600)
        ok("rename-empty-resets-%s" % tag, RENAMES[-1] == "" and "Edit Suite" in pg.inner_text(".dlg.mx"), RENAMES)
        pg.keyboard.press("Escape"); pg.wait_for_timeout(200)
        # Settings: the name field
        pg.evaluate("show('setup')"); pg.wait_for_selector("#mx-set-name", timeout=8000)
        ok("settings-field-%s" % tag, pg.evaluate("document.getElementById('mx-set-name').maxLength") == 32)
        ok("no-native-dialog-%s" % tag, not pg.dialogs, pg.dialogs)
        errs = [e for e in pg.errs if "favicon" not in e]
        ok("no-console-error-%s" % tag, not errs, errs[:3])
        pg.context.close()
finally:
    rig.close()
fails = [k for k, v in T.items() if not v]
print("\n%d checks, %d failed" % (len(T), len(fails)))
sys.exit(1 if fails else 0)
