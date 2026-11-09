"""Headless UI check of the occasional "visit our website or support the work" message (ui/nudge.js, a CENTERED in-page dialog). ONE Playwright Chromium, temp profile, closed at the end.
Not collected by pytest. Run: DIT_NO_GUI_OPEN=1 DIT_NO_MACOS_NOTIFY=1 python3 tests/ui_nudge.py [shots-dir]    (DIT_VENV_PY = the python with numpy that runs the server and the seed)
Covers: timing rules on a mocked clock (once per EVERY_DAYS, first after 3 days of use, Not now = 30 days), never while a job / the player / a layer / first run / no focus / read-only / typing,
waiting for the next quiet moment, the Settings toggle, centered fixed size with no layout shift, the dialog a11y (role, modal, focus on Not now, trap, Esc, focus returns), no native dialog,
links through the app shell (mocked: nothing opens), Donate only when sponsors_live, look A (radius 0, no left accent), dark + light at 1440 and 390 (screenshots)."""
import datetime, json, os, re, subprocess, sys, tempfile, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for
PORT = int(os.environ.get("DIT_TEST_PORT", 2871))
SB = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server"
HERE = os.path.dirname(os.path.abspath(__file__))
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uinudge-", dir=SANDBOX)
py = os.environ.get("DIT_VENV_PY", SB + "/av-venv/bin/python")
base_env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1")
subprocess.run([py, os.path.join(HERE, "ui_avsync_seed.py"), root], check=True, env=base_env)
vols = tempfile.mkdtemp(prefix="uinudgevols-")
env = dict(base_env, DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(root, "none.env"))
srv = subprocess.Popen([py, os.path.join(HERE, "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
DAY = 86400000
T0 = 1790000000000                                   # a fixed "now" (ms): the clock of every page is pinned to T0 + an offset
out, fails = {"ok": False, "browser_instances": 1}, []


def clk(at):                                           # the pinned page clock: T0 + at ms (Playwright reads a bare int as seconds, so hand it a datetime)
    return datetime.datetime.fromtimestamp((T0 + at) / 1000.0, tz=datetime.timezone.utc)


def call(method, path, body=None, expect=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    try:
        return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())
    except urllib.error.HTTPError as e:
        if expect == e.code:
            return {"http": e.code}
        raise


def ck(name, cond, info=""):
    out[name] = bool(cond)
    if not cond:
        fails.append("%s %s" % (name, info))


def srv_state():
    return call("GET", "/state")["settings"]


def set_nudge(days=None, shown=0, snooze=0, on=True, live=False):
    call("POST", "/settings", {"nudge_on": on, "sponsors_live": live, "nudge_state": {"days": days if days is not None else ["2026-01-01", "2026-01-02", "2026-01-03"], "shown": shown, "snooze": snooze}})


try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    pid = call("GET", "/projects")["projects"][0]["id"]; call("POST", "/project/active", {"id": pid})
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        errs, natives = [], []
        MOCK = {"queue": None}

        def fresh(w=1440, h=900, theme="dark", manual=True, runtime=True):
            ctx = b.new_context(viewport={"width": w, "height": h})
            ctx.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1');localStorage.setItem('dit-theme','%s')}catch(e){}" % theme)
            if manual:
                ctx.add_init_script("window.__ditNudgeManual=true")
            if runtime:                                                   # the native shell's opener, mocked: nothing is opened anywhere
                ctx.add_init_script("window.__opened=[];window.runtime={BrowserOpenURL:function(u){window.__opened.push(u)}}")
            ctx.add_init_script("window.__native=[];['alert','confirm','prompt'].forEach(function(k){window[k]=function(){window.__native.push(k);return true}})")
            pg = ctx.new_page()
            pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(e)[:200]))
            pg.on("dialog", lambda d: (natives.append(d.message), d.dismiss()))
            pg.route("**/api/queue*", lambda r: r.fulfill(json=MOCK["queue"]) if MOCK["queue"] is not None else r.continue_())
            return ctx, pg

        def goto(pg, at=0):
            pg.clock.set_fixed_time(clk(at))
            pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab", timeout=20000); pg.wait_for_timeout(500)
            pg.clock.set_fixed_time(clk(at))

        def later(pg, at):                                               # move the pinned clock (also ends the "someone just touched the page" quiet window)
            pg.clock.set_fixed_time(clk(at))

        def chk(pg):
            return pg.evaluate("DITNudge.check()")

        def dlg_count(pg):
            return pg.locator(".dlg.nd").count()

        def close_open(pg):
            if dlg_count(pg):
                pg.keyboard.press("Escape"); pg.wait_for_timeout(150)

        # ================= timing, mocked clock =================
        ctx, pg = fresh(); set_nudge(days=[]); goto(pg, 0)
        cfg = pg.evaluate("DITNudge.CFG")
        ck("every_14_days_snooze_30_first_3", cfg["EVERY_DAYS"] == 14 and cfg["SNOOZE_DAYS"] == 30 and cfg["FIRST_AFTER_DAYS_USED"] == 3, cfg)
        ck("default_setting_on", srv_state()["nudge_on"] is True)
        # first showing only after 3 different days of use; the same day twice counts once
        r1 = chk(pg); r1b = chk(pg); ck("day1_not_yet", r1 == "few-days" and r1b == "few-days", (r1, r1b))
        ck("same_day_counts_once", len(srv_state()["nudge_state"]["days"]) == 1, srv_state()["nudge_state"])
        goto(pg, 1 * DAY); r2 = chk(pg); ck("day2_not_yet", r2 == "few-days" and len(srv_state()["nudge_state"]["days"]) == 2, (r2, srv_state()["nudge_state"]))
        goto(pg, 2 * DAY); later(pg, 2 * DAY + 10000); r3 = chk(pg)
        ck("day3_shows", r3 == "shown" and dlg_count(pg) == 1, r3)
        ck("shown_remembered_before_it_showed", srv_state()["nudge_state"]["shown"] == T0 + 2 * DAY + 10000, srv_state()["nudge_state"])
        close_open(pg); ctx.close()

        # at most once every 14 days
        EV = 14
        for off, want in ((13 * DAY + 5000, "too-soon"), (EV * DAY - 20000, "too-soon"), (EV * DAY + 5000, "shown")):
            set_nudge(shown=T0); ctx, pg = fresh(); goto(pg, off); later(pg, off + 10000); r = chk(pg)
            ck("every14_at_%d_s" % ((off) // 1000), r == want and dlg_count(pg) == (1 if want == "shown" else 0), r); ctx.close()
        # Not now (the button) = 30 days
        set_nudge(); ctx, pg = fresh(); goto(pg, 0); later(pg, 10000); r = chk(pg); ck("due_and_shown", r == "shown", r)
        if not dlg_count(pg):
            raise AssertionError("no box after check: %r reason=%r due=%r html=%r errs=%r" % (r, pg.evaluate("DITNudge.reason()"), pg.evaluate("DITNudge.due()"), pg.evaluate("(document.querySelector('.dlg-bg')||{outerHTML:''}).outerHTML.slice(0,400)"), errs[:3]))
        pg.click('.dlg.nd [data-nd="no"]'); pg.wait_for_timeout(300)
        s = srv_state()["nudge_state"]
        ck("not_now_closes", dlg_count(pg) == 0)
        ck("not_now_snoozes_30_days", s["snooze"] == T0 + 10000 + 0 + 30 * DAY or abs(s["snooze"] - (T0 + 10000 + 30 * DAY)) < 5000, s)
        ctx.close()
        for off, want in ((29 * DAY, "snoozed"), (30 * DAY - 20000, "snoozed"), (30 * DAY + 20000, "shown")):
            set_nudge(shown=T0 - 20 * DAY, snooze=T0 + 10000 + 30 * DAY); ctx, pg = fresh(); goto(pg, off); later(pg, off + 10000); r = chk(pg)
            ck("snooze_at_%.1f_days" % (off / DAY), r == want, r); ctx.close()
        # Esc and the outside click are "Not now" too
        for how in ("esc", "outside"):
            set_nudge(); ctx, pg = fresh(); goto(pg, 0); later(pg, 10000); chk(pg)
            if how == "esc":
                pg.keyboard.press("Escape")
            else:
                pg.mouse.click(5, 5)
            pg.wait_for_timeout(300); s = srv_state()["nudge_state"]
            ck("%s_is_not_now" % how, dlg_count(pg) == 0 and s["snooze"] > T0 + 25 * DAY, s); ctx.close()

        # ================= the Settings toggle =================
        set_nudge(); ctx, pg = fresh(); goto(pg, 0)
        pg.evaluate("show('system')"); pg.wait_for_selector('[data-set="nudge_on"]', timeout=10000)
        lab = pg.locator('label.chk:has([data-set="nudge_on"])').inner_text().strip()
        ck("toggle_label", lab == "Show occasional website and support message", lab)
        ck("toggle_default_on", pg.locator('[data-set="nudge_on"]').is_checked())
        pg.locator('[data-set="nudge_on"]').uncheck(); pg.wait_for_timeout(600)
        ck("toggle_off_saved", srv_state()["nudge_on"] is False)
        pg.evaluate("poll()"); later(pg, 20000); r = chk(pg); ck("toggle_off_never_shows", r == "off" and dlg_count(pg) == 0, r)
        pg.locator('[data-set="nudge_on"]').check(); pg.wait_for_timeout(600); pg.evaluate("poll()"); pg.wait_for_timeout(300)
        pg.evaluate("show('offload')"); pg.wait_for_timeout(400); later(pg, 40000); r = chk(pg); ck("toggle_on_again_shows", r == "shown", r); close_open(pg)
        ctx.close()
        # a bad value is refused by the server
        call("POST", "/settings", {"nudge_on": "yes"}, expect=400); ck("server_refuses_non_bool", srv_state()["nudge_on"] is True)

        # ================= never while busy, then it waits for the quiet moment =================
        set_nudge(); ctx, pg = fresh(); goto(pg, 0); later(pg, 20000)

        def blocked(name, js_on, js_off, want):
            pg.evaluate(js_on); r = pg.evaluate("DITNudge.check()")
            ck("blocked_" + name, r == want and dlg_count(pg) == 0 and srv_state()["nudge_state"]["shown"] == 0, r)
            pg.evaluate(js_off); pg.wait_for_timeout(450)

        base_cards = "window.__c0=S.st.cards;window.__r0=S.st.recent_jobs;"
        restore = "S.st.cards=window.__c0;S.st.recent_jobs=window.__r0;"
        blocked("offload_card_running", base_cards + "S.st.cards=[{key:'t',state:'running'}]", restore, "busy-offload")
        blocked("copy_waiting_copy", base_cards + "S.st.cards=[{key:'t',state:'waiting_copy'}]", restore, "busy-offload")
        blocked("verify_job", base_cards + "S.st.recent_jobs=[{job_id:9,state:'running'}]", restore, "busy-offload")
        MOCK["queue"] = {"jobs": [{"id": 1, "state": "running", "kind": "dailies"}], "offload_running": False}
        blocked("dailies_running", "0", "0", "busy-queue")
        MOCK["queue"] = {"jobs": [{"id": 2, "state": "queued", "kind": "player"}], "offload_running": False}
        blocked("proxy_queued", "0", "0", "busy-queue")
        MOCK["queue"] = {"jobs": [], "offload_running": True}
        blocked("queue_offload_running", "0", "0", "busy-queue")
        MOCK["queue"] = {"jobs": [{"id": 3, "state": "done"}], "offload_running": False}
        ck("finished_jobs_do_not_block", pg.evaluate("DITNudge.reason()") is None)
        MOCK["queue"] = None
        blocked("format_running", "document.body.insertAdjacentHTML('beforeend','<i id=fmt data-dit-busy></i>')", "document.getElementById('fmt').remove()", "busy-format")
        blocked("player_open", "document.documentElement.classList.add('pl-open')", "document.documentElement.classList.remove('pl-open')", "player")
        blocked("drawer_open", "window.__d=KIT.drawer({title:'x',html:'<p>x</p>'})", "window.__d.close()", "layer")
        blocked("dialog_open", "window.__g=KIT.dialog({title:'x',html:'<p>x</p>'})", "window.__g.close()", "layer")
        blocked("first_run", "window.__v=S.view;S.view='ready'", "S.view=window.__v", "first-run")
        blocked("window_not_focused", "window.__hf=document.hasFocus;document.hasFocus=function(){return false};0", "document.hasFocus=window.__hf;0", "unfocused")
        blocked("read_only_phone", "S.ro=true", "S.ro=false", "read-only")
        blocked("typing", "window.__i=document.createElement('input');document.body.appendChild(window.__i);window.__i.focus()", "window.__i.remove()", "typing")
        pg.wait_for_timeout(200)
        # a click just now keeps it quiet for a few seconds, then it may come
        pg.click("#tabs .tab >> nth=0"); r = pg.evaluate("DITNudge.check()"); ck("blocked_recent_input", r == "input" and dlg_count(pg) == 0, r)
        later(pg, 20000 + 5000)
        # nothing in the way any more: the very next check shows it ("waits for the next quiet moment")
        r = chk(pg); ck("shows_at_the_next_quiet_moment", r == "shown", r); close_open(pg)
        ctx.close()
        # the automatic path: no manual flag, the page's own timer shows it within a few seconds
        set_nudge(); ctx, pg = fresh(manual=False)
        pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); pg.wait_for_selector(".dlg.nd", timeout=30000)
        ck("shows_by_itself_on_the_page_timer", dlg_count(pg) == 1); close_open(pg); ctx.close()

        # ================= the box: centered, fixed size, no layout shift, a11y =================
        AUDIT = """()=>{const d=document.querySelector('.dlg.nd'),bad=[],left=[];const rad=(cs)=>['borderTopLeftRadius','borderTopRightRadius','borderBottomLeftRadius','borderBottomRightRadius'].some(k=>parseFloat(cs[k])>0);
          [d,...d.querySelectorAll('*')].forEach(e=>{const cs=getComputedStyle(e);if(rad(cs))bad.push(e.tagName+'.'+e.className);const lw=parseFloat(cs.borderLeftWidth),rw=parseFloat(cs.borderRightWidth);
          if(cs.borderLeftStyle!=='none'&&lw>=2&&lw>rw)left.push(e.tagName+'.'+e.className);if(/inset\\s+-?[1-9]\\d*px\\s+0(px)?\\s+0/.test(cs.boxShadow))left.push('inset '+e.className);
          ['::before','::after'].forEach(q=>{const c2=getComputedStyle(e,q);if(c2.content&&c2.content!=='none'&&rad(c2))bad.push(e.tagName+q)})});return {bad,left}}"""
        sizes, FOOT = {}, {}
        for w, h in ((1440, 900), (390, 844)):
            for theme in ("dark", "light"):
                for live in (False, True):
                    set_nudge(live=live); ctx, pg = fresh(w, h, theme); goto(pg, 0); later(pg, 10000)
                    pg.evaluate("window.scrollTo(0,0)")
                    geo = "()=>{const r=(s)=>{const e=document.querySelector(s);if(!e)return null;const b=e.getBoundingClientRect();return [Math.round(b.x),Math.round(b.y),Math.round(b.width),Math.round(b.height)]};return {top:r('.top'),main:r('#main'),tabs:r('#tabs'),sh:document.documentElement.scrollHeight,sw:document.documentElement.scrollWidth,sy:window.scrollY,bw:document.body.getBoundingClientRect().width}}"
                    pg.locator("#theme").focus()
                    before = pg.evaluate(geo); r = chk(pg); pg.wait_for_timeout(250); after = pg.evaluate(geo)
                    tag = "%d-%s-%s" % (w, theme, "donate" if live else "site")
                    ck("shown_" + tag, r == "shown", r)
                    ck("no_layout_shift_" + tag, before == after, (before, after))
                    box = pg.evaluate("(()=>{const b=document.querySelector('.dlg.nd').getBoundingClientRect();return [b.x,b.y,b.width,b.height]})()")
                    ck("centered_" + tag, abs(box[0] + box[2] / 2 - w / 2) <= 2 and abs(box[1] + box[3] / 2 - h / 2) <= 2, box)
                    ck("fits_" + tag, box[0] >= 0 and box[0] + box[2] <= w and box[1] >= 0 and box[1] + box[3] <= h and after["sw"] <= w, box)
                    sizes.setdefault(w, set()).add((round(box[2]), round(box[3])))
                    ck("scrim_dims_the_page_" + tag, pg.evaluate("getComputedStyle(document.querySelector('.dlg-bg.nd')).backgroundColor") not in ("rgba(0, 0, 0, 0)", "transparent"))
                    # ---- the redesign: size, padding, logo (loads and is visible), headline, button row, no shadow / glow
                    dz = pg.evaluate("""(()=>{const d=document.querySelector('.dlg.nd'),cs=getComputedStyle(d),bd=getComputedStyle(d.querySelector('.dlg-body')),mk=d.querySelector('[data-nd-logo]'),mr=mk.getBoundingClientRect(),h=d.querySelector('.nd-h'),
                      bt=[...d.querySelectorAll('.nd-foot .btn')],f=d.querySelector('.nd-foot').getBoundingClientRect(),pri=getComputedStyle(d.querySelector('.nd-foot .pri'));
                      return {w:d.getBoundingClientRect().width,pad:[bd.paddingLeft,bd.paddingRight],shadow:cs.boxShadow,prishadow:pri.boxShadow,mk:[mr.width,mr.height],mask:getComputedStyle(mk).webkitMaskImage||getComputedStyle(mk).maskImage,mkrect:[mr.x,mr.y,mr.width,mr.height],
                      hsize:parseFloat(getComputedStyle(h).fontSize),hid:h.id,bt:bt.map(x=>{const r=x.getBoundingClientRect();return [Math.round(r.width),Math.round(r.height),Math.round(r.y)]}),foot:[Math.round(f.width),Math.round(f.height)],pribg:pri.backgroundColor,
                      name:d.querySelector('.nd-name').textContent,hascloseX:!!d.querySelector('[data-dlg-x]'),hdr:getComputedStyle(d.querySelector('header')).display}})()""")
                    ck("heights_44_or_more_" + tag, all(x[1] >= 44 for x in dz["bt"]), dz["bt"])
                    ck("no_shadow_or_glow_" + tag, dz["shadow"] == "none" and dz["prishadow"] == "none", (dz["shadow"], dz["prishadow"]))
                    ck("logo_64_to_80_tall_" + tag, 64 <= dz["mk"][1] <= 80, dz["mk"])
                    ck("headline_large_" + tag, dz["hsize"] >= 24 and dz["name"] == "2T5 DIT+" and dz["hascloseX"], dz)
                    ck("primary_is_solid_accent_" + tag, dz["pribg"] != "rgba(0, 0, 0, 0)", dz["pribg"])
                    rows = {x[2] for x in dz["bt"]}
                    if w == 1440:
                        ck("shared_popup_width_640_" + tag, abs(dz["w"] - 640) < 0.6, dz["w"])      # the nudge uses the ONE popup size of the app (was 580); ck("padding_32_" + tag, dz["pad"] == ["32px", "32px"], dz["pad"])
                        ck("one_row_equal_boxes_" + tag, len(rows) == 1 and len({x[0] for x in dz["bt"]}) == 1, dz["bt"])
                    else:
                        ck("phone_equal_rows_" + tag, all(x[0] >= 120 for x in dz["bt"]) and dz["bt"][0][0] == dz["foot"][0], dz["bt"])
                    FOOT.setdefault(w, set()).add(tuple(dz["foot"]))
                    # the logo: its image loads (200, an image, decodes with a size) and is really painted (pixels differ from the surface), in both themes
                    img = pg.evaluate("""(async()=>{const m=getComputedStyle(document.querySelector('[data-nd-logo]')).webkitMaskImage.match(/url\\("?([^")]+)"?\\)/);if(!m)return null;const u=m[1];const r=await fetch(u);
                      const im=new Image();im.src=u;try{await im.decode()}catch(e){};return {u,status:r.status,type:r.headers.get('content-type'),nw:im.naturalWidth,nh:im.naturalHeight}})()""")
                    ck("logo_image_loads_" + tag, img and img["status"] == 200 and (img["type"] or "").startswith("image/") and img["nw"] > 100 and img["nh"] > 100 and "2t5-mark" in img["u"], img)
                    from PIL import Image as PI
                    import io
                    mr = dz["mkrect"]
                    png = pg.screenshot(clip={"x": mr[0], "y": mr[1], "width": mr[2], "height": mr[3]})
                    im = PI.open(io.BytesIO(png)).convert("RGB"); bgp = im.getpixel((1, 1)); px = im.load()
                    ink = sum(1 for xx in range(im.width) for yy in range(im.height) if sum(abs(px[xx, yy][c] - bgp[c]) for c in range(3)) > 200)
                    ck("logo_is_visible_" + tag, ink > 0.08 * im.width * im.height, (ink, im.size))
                    if shots:
                        pg.screenshot(path=os.path.join(shots, "nudge-%s.png" % tag))
                    a = pg.evaluate(AUDIT)
                    ck("look_a_radius0_" + tag, not a["bad"], a["bad"]); ck("look_a_no_left_accent_" + tag, not a["left"], a["left"])
                    if w == 1440 and theme == "dark" and not live:
                        e = pg.evaluate("(()=>{const d=document.querySelector('.dlg.nd');return {role:d.getAttribute('role'),modal:d.getAttribute('aria-modal'),lab:document.getElementById(d.getAttribute('aria-labelledby')).textContent,desc:document.getElementById(d.getAttribute('aria-describedby')).textContent,active:document.activeElement.textContent,txt:d.querySelector('.nd-p').textContent,btns:[...d.querySelectorAll('.nd-foot .btn')].map(x=>x.textContent.trim()),tag:document.activeElement.tagName}})()")
                        ck("role_dialog_modal", e["role"] == "dialog" and e["modal"] == "true", e)
                        ck("text_exact", e["txt"] == "2T5 DIT+ is free for you. If it helps your shoots, visit our website or support the work." and e["desc"] == e["txt"] and e["lab"] == "Made by 2T5", e)
                        ck("buttons_site_only_until_sponsors_live", e["btns"] == ["Visit 2t5.co", "Not now"], e)
                        ck("focus_on_not_now", e["active"].strip() == "Not now" and e["tag"] == "BUTTON", e)
                        # focus trap: Tab and Shift+Tab never leave the box; Esc = Not now and focus goes back to where it was
                        inside = []
                        for _ in range(5):
                            pg.keyboard.press("Tab"); inside.append(pg.evaluate("!!document.activeElement.closest('.dlg.nd')"))
                        for _ in range(3):
                            pg.keyboard.press("Shift+Tab"); inside.append(pg.evaluate("!!document.activeElement.closest('.dlg.nd')"))
                        ck("focus_trap", all(inside), inside)
                        pg.keyboard.press("Escape"); pg.wait_for_timeout(250)
                        ck("esc_closes_and_focus_returns", dlg_count(pg) == 0 and pg.evaluate("document.activeElement.id") == "theme")
                    close_open(pg); ctx.close()
        ck("footer_fixed_size_with_and_without_donate", all(len(v) == 1 for v in FOOT.values()), FOOT)
        ck("same_size_with_and_without_donate", all(len(v) == 1 for v in sizes.values()), sizes)

        # ================= the links: through the app shell, mocked =================
        for kind, want_url, live in (("visit", "https://2t5.co", False), ("donate", "https://github.com/sponsors/tunahanemre", True)):
            set_nudge(live=live); ctx, pg = fresh(); goto(pg, 0); later(pg, 10000); chk(pg)
            n_pages = len(ctx.pages)
            pg.click('.dlg.nd [data-nd="%s"]' % kind); pg.wait_for_timeout(300)
            op = pg.evaluate("window.__opened")
            ck("link_%s_through_shell" % kind, [u.rstrip("/") for u in op] == [want_url], op)
            ck("link_%s_nothing_opened_and_box_closed" % kind, len(ctx.pages) == n_pages and dlg_count(pg) == 0)
            ck("link_%s_no_native_alert_confirm_prompt" % kind, pg.evaluate("window.__native") == [])
            ck("link_%s_is_not_a_snooze" % kind, srv_state()["nudge_state"]["snooze"] == 0, srv_state()["nudge_state"])
            ctx.close()
        # one place for the links
        nj = open(os.path.join(HERE, "..", "ui", "nudge.js")).read(); bj = open(os.path.join(HERE, "..", "ui", "brand.js")).read()
        ck("nudge_reads_brand_links", "DITBrand" in nj and "const SITE = 'https://2t5.co'" in bj and "github.com/sponsors/tunahanemre" in bj)
        ck("no_url_literal_in_nudge_js_logic", len(re.findall(r"https?://[a-z]", re.sub(r"\|\|\s*'https://2t5\.co'", "", nj))) == 0)

        # ================= global =================
        ck("no_native_dialog", not natives, natives)
        ck("no_console_errors", not errs, errs[:5])
        b.close()
    out["ok"] = not fails
finally:
    srv.terminate()
    try:
        srv.wait(10)
    except Exception:
        srv.kill()
print(json.dumps({k: v for k, v in out.items() if v is not True}, indent=1) if fails else "ALL %d CHECKS PASS (browser instances: 1)" % (len(out) - 2))
if fails:
    print("FAILED:"); [print(" -", f) for f in fails]
sys.exit(1 if fails else 0)
