"""Shared rig for tests/ui_syncplus.py, tests/ui_sync_tab.py and tests/shots_syncplus.py (not collected by pytest).
ONE real DIT+ server serves the static ui/ files (private temp data; ports 2820-2829 only, never 2560 or 2561); ONE headless Playwright Chromium (temp profile) opens one context per scenario and is closed by close().
The SYNC+ service and the Go shell are page-level mocks (tests/spmock.py). DIT_NO_GUI_OPEN=1 and DIT_NO_MACOS_NOTIFY=1: nothing opens on a screen. Sandbox only."""
import json, os, subprocess, sys, tempfile, time, urllib.request
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
SB = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server"
TMP = __import__("tempfile").gettempdir() + "/dit-sandbox/_tmp/dit-server"
WT = os.path.dirname(HERE)
PY = os.environ.get("DIT_VENV_PY", SB + "/av-venv/bin/python")
from spmock import Service, SHELL_JS

INIT_COMMON = """
window.__dialogs = []; window.__opened = [];
window.alert = (m) => { window.__dialogs.push(['alert', String(m)]); }; window.confirm = (m) => { window.__dialogs.push(['confirm', String(m)]); return false; }; window.prompt = (m) => { window.__dialogs.push(['prompt', String(m)]); return null; };
window.open = (u) => { window.__opened.push(String(u)); return null; };
try { sessionStorage.setItem('dit-ready-seen', '1'); localStorage.setItem('dit-theme', '%s'); } catch (e) {}
"""


class Env:
    def __init__(self, port=None):
        self.port = int(port or os.environ.get("SP_PORT", 2820))
        assert 2820 <= self.port <= 2829, "sandbox ports are 2820-2829"
        os.makedirs(TMP, exist_ok=True)
        self.root = tempfile.mkdtemp(prefix="sp-ui-", dir=TMP)
        self.vols = tempfile.mkdtemp(prefix="spvols-", dir=TMP)
        env = dict(os.environ, HOME=self.root, DIT_RESERVE_GB="0", DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1", DIT_STATE_DIR=os.path.join(self.root, "state"), DIT_DATA=os.path.join(self.root, "data"),
                   DIT_VOLUMES=self.vols, DIT_PORT=str(self.port), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(self.root, "none.env"), DIT_ROLE="primary")
        os.makedirs(env["DIT_STATE_DIR"], exist_ok=True)
        self.srv = subprocess.Popen([PY, os.path.join(WT, "server.py")], env=env, stdout=open(os.path.join(self.root, "srv.log"), "w"), stderr=subprocess.STDOUT)
        t0 = time.time()
        while time.time() - t0 < 90:
            if self.srv.poll() is not None: raise RuntimeError("server exited: see %s/srv.log" % self.root)
            try:
                if json.loads(urllib.request.urlopen("http://127.0.0.1:%d/api/health" % self.port, timeout=3).read().decode()).get("ok"): break
            except Exception:
                time.sleep(0.4)
        else:
            raise RuntimeError("server did not start")
        self.pw = self.browser = None
        self.browsers = 0
        self.pages = []

    def ctx(self, w=1440, h=900, theme="dark", reduced=True):
        from playwright.sync_api import sync_playwright
        if self.pw is None:
            self.pw = sync_playwright().start(); self.browser = self.pw.chromium.launch(headless=True); self.browsers += 1
        return self.browser.new_context(viewport={"width": w, "height": h}, color_scheme=theme, reduced_motion="reduce" if reduced else "no-preference")

    def sp(self, svc=None, w=1440, h=900, theme="dark", shell=True, reduced=True, wait=True):
        """A SYNC+ page on the mock service. Returns the page (pg.svc, pg.errs, pg.ctx)."""
        svc = svc or Service()
        ctx = self.ctx(w, h, theme, reduced); pg = ctx.new_page(); pg.svc = svc; pg.errs = []; pg.ctx = ctx
        pg.on("console", lambda m: m.type == "error" and pg.errs.append(m.text)); pg.on("pageerror", lambda e: pg.errs.append("pageerror: " + str(e)))
        pg.on("dialog", lambda d: (pg.errs.append("NATIVE DIALOG " + d.message), d.dismiss()))
        pg.add_init_script(INIT_COMMON % theme + (SHELL_JS if shell else ""))
        pg.route("**/api/sp/**", svc.handler)
        pg.goto("http://127.0.0.1:%d/sync-plus.html" % self.port)
        if wait: pg.wait_for_selector(".ln-tb", timeout=20000); pg.wait_for_timeout(500)
        self.pages.append(pg)
        return pg

    def close(self):
        try:
            for p in self.pages:
                try: p.ctx.close()
                except Exception: pass
            if self.browser: self.browser.close()
            if self.pw: self.pw.stop()
        finally:
            self.srv.terminate()
            try: self.srv.wait(10)
            except Exception: self.srv.kill()


BOXES = """(sels) => Object.fromEntries(sels.map(s => { const e = document.querySelector(s); if (!e) return [s, null]; const r = e.getBoundingClientRect(); return [s, [Math.round(r.x*10)/10, Math.round(r.y*10)/10, Math.round(r.width*10)/10, Math.round(r.height*10)/10]]; }))"""
ALLBOXES = """(sel) => [...document.querySelectorAll(sel)].map(e => { const r = e.getBoundingClientRect(); return [e.getAttribute('data-key')||e.getAttribute('data-rv')||e.className, Math.round(r.x*10)/10, Math.round(r.y*10)/10, Math.round(r.width*10)/10, Math.round(r.height*10)/10]; })"""


# Box / alignment audit. Returns a list of failures; [] = clean.
# no glow (only the inset selection ring, and the floating layers' own shadow) · complete 4-sided borders · equal heights per row · aligned left edges per column · no overlap between a group outline and a block border · no list row cut at the bottom.
BOX_AUDIT = """(opts) => {
  const bad = [], R = (e) => e.getBoundingClientRect(), $$ = (s, r) => [...(r || document).querySelectorAll(s)];
  const near = (a, b, t) => Math.abs(a - b) <= (t == null ? 0.6 : t);
  const root = document.querySelector(opts.root); if (!root) return [['no root', opts.root]];
  // 1. no glow / box-shadow: an inset ring (selection) is fine; a drop shadow only on floating layers
  for (const e of [root, ...$$('*', root)]) { const s = getComputedStyle(e);
    if (s.boxShadow !== 'none' && !/inset/.test(s.boxShadow) && !e.closest('.ln-menu,.dwr,.dlg')) bad.push(['glow', e.tagName, String(e.className).slice(0, 40), s.boxShadow.slice(0, 40)]);
    if (s.filter !== 'none' && /drop-shadow/.test(s.filter)) bad.push(['glow-filter', e.tagName, String(e.className).slice(0, 40)]); }
  // 2. complete borders: every box has all four sides, one width, one color
  const BOXES = opts.boxes.join(',');
  for (const e of $$(BOXES, document)) { if (!e.offsetParent && e !== root) continue; const s = getComputedStyle(e), w = ['Top', 'Right', 'Bottom', 'Left'].map((x) => parseFloat(s['border' + x + 'Width'])), c = ['Top', 'Right', 'Bottom', 'Left'].map((x) => s['border' + x + 'Color']);
    if (!(w.every((x) => x > 0 && x === w[0]) && c.every((x) => x === c[0]) && ['Top', 'Right', 'Bottom', 'Left'].every((x) => s['border' + x + 'Style'] !== 'none'))) bad.push(['incomplete-border', e.tagName, String(e.className).slice(0, 40), w.join('/')]); }
  // 3. equal heights per row: every toolbar control one height, one top; rows of one kind one height
  const tb = $$(opts.toolbar + ' > .ln-seg, ' + opts.toolbar + ' > .btn', document);
  if (tb.length) { const h0 = R(tb[0]).height, t0 = R(tb[0]).top; tb.forEach((e) => { if (!near(R(e).height, h0) || !near(R(e).top, t0)) bad.push(['toolbar-height-or-baseline', String(e.className).slice(0, 30), R(e).height, R(e).top]); }); }
  const kinds = {}; $$('.ln-lane, .ln-new', root).forEach((e) => { const k = e.className.includes('k-video') || e.dataset.new === 'new-video' ? 'v' : 's'; (kinds[k] = kinds[k] || []).push(R(e).height); });
  Object.entries(kinds).forEach(([k, a]) => { if (!a.every((x) => near(x, a[0]))) bad.push(['row-heights', k, a.join(',')]); });
  const blk = $$('.ln-lane .blk', root).filter((b) => !b.classList.contains('two')); if (blk.length) { const per = {}; blk.forEach((b) => { const k = b.closest('.ln-lane').className.includes('k-video') ? 'v' : 's'; (per[k] = per[k] || []).push(R(b).height); }); Object.entries(per).forEach(([k, a]) => { if (!a.every((x) => near(x, a[0]))) bad.push(['block-heights', k, a.join(',')]); }); }
  // 4. left edges aligned per column: name and status line of a block start on one edge; track headers one edge; strips one edge
  $$('.ln-lane .blk, .ln-sc .blk', root).forEach((b) => { const n = b.querySelector('.ln-bt'), s = b.querySelector('.ln-bs'); if (n && s && s.offsetParent && !near(R(n).left, R(s).left)) bad.push(['block-text-left', b.dataset.key, R(n).left, R(s).left]); });
  const hs = $$('.ln-lane .ln-h .ln-tn, .ln-new .ln-nh .ln-tn', root); if (hs.length && !hs.every((e) => near(R(e).left, R(hs[0]).left))) bad.push(['track-header-left', hs.map((e) => R(e).left).join(',')]);
  const two = $$(opts.toolbar + ' > *', document).filter((e) => e.classList.contains('ln-seg') || e.classList.contains('btn')); two.forEach((e) => { if (R(e).height < 30 || R(e).height > 34) bad.push(['toolbar-height', R(e).height]); });
  // 5. a group is a filled BAND (no border): >= 6 px clear of every block it holds, never left of the lanes area, its name chip starts exactly at the band's left edge and sits above it
  $$('.ln-grp', root).forEach((g) => { const gr = R(g), area = R(g.parentElement), cs = getComputedStyle(g);
    if (['Top', 'Right', 'Bottom', 'Left'].some((x) => parseFloat(cs['border' + x + 'Width']) !== 0)) bad.push(['band-has-border']);
    if (gr.left < area.left - 0.6) bad.push(['band-left-of-lanes-area', gr.left, area.left]);
    $$('.blk', root).forEach((b) => { const br = R(b); if (!(br.left < gr.right && br.right > gr.left && br.top < gr.bottom && br.bottom > gr.top)) return;
      const gaps = [br.left - gr.left, gr.right - br.right, br.top - gr.top, gr.bottom - br.bottom]; if (gaps.some((x) => x < 6 - 0.6)) bad.push(['band-block-gap-under-6', b.dataset.key, gaps.map((x) => Math.round(x * 10) / 10).join('/')]); });
    const tag = [...$$('.ln-gn', root)].find((t) => t.dataset.gid === g.dataset.gid); if (tag) { const tr = R(tag); if (!near(tr.left, gr.left)) bad.push(['chip-left-not-band-left', tr.left, gr.left]); if (!(tr.bottom <= gr.top + 0.6)) bad.push(['chip-not-above-band', tr.bottom, gr.top]); } });
  // 6. clip browser: fixed rows, one thumb box, one button box and column, whole rows at the bottom of the list, filter columns aligned
  const L = document.querySelector(opts.list || '.cb-list');
  if (L) { const rows = $$('.cb-row', L); if (rows.length) {
      if (!rows.every((r) => near(R(r).height, 56))) bad.push(['cb-row-height', rows.map((r) => R(r).height).join(',')]);
      const ths = rows.map((r) => R(r.querySelector('.cb-th'))); if (!ths.every((t) => near(t.width, ths[0].width) && near(t.height, ths[0].height) && near(t.left, ths[0].left))) bad.push(['cb-thumb-box', ths.map((t) => t.width + 'x' + t.height).join(',')]);
      const ads = rows.map((r) => R(r.querySelector('.cb-add'))); if (!ads.every((t) => near(t.right, ads[0].right) && near(t.width, ads[0].width) && near(t.height, ads[0].height))) bad.push(['cb-add-box', ads.map((t) => t.right + '/' + t.width).join(',')]);
      const nms = rows.map((r) => r.querySelector('.cb-nm')); if (!nms.every((n) => R(n).height <= 18)) bad.push(['cb-name-two-lines']);
      L.scrollTop = 0; const lr = R(L); rows.forEach((r) => { const rr = R(r); if (rr.top < lr.bottom - 1 && rr.bottom > lr.bottom - 1 + 0.6) bad.push(['cb-row-cut-at-list-bottom', r.dataset.key, rr.bottom, lr.bottom]); });
      L.scrollTop = L.scrollHeight; const last = rows[rows.length - 1]; if (R(last).bottom > R(L).bottom + 0.6) bad.push(['cb-last-row-hidden', R(last).bottom, R(L).bottom]); L.scrollTop = 0; }
    const sels = $$('.cb-fg select', L.closest('.cb') || document); if (sels.length > 2) { const l1 = R(sels[0]).left, l2 = R(sels[1]).left; sels.forEach((s, i) => { if (!near(R(s).left, i % 2 ? l2 : l1)) bad.push(['cb-filter-column', i, R(s).left]); if (!near(R(s).width, R(sels[0]).width)) bad.push(['cb-filter-width', i, R(s).width]); });
      const labs = $$('.cb-fg .cb-f span', L.closest('.cb')); labs.forEach((s, i) => { if (!near(R(s).left, i % 2 ? l2 : l1)) bad.push(['cb-label-column', i]); }); }
    const cb = L.closest('.cb'), ln = document.querySelector(opts.root); if (cb && ln && opts.align) { if (!near(R(cb).top, R(ln.closest(opts.align)).top)) bad.push(['panel-top', R(cb).top, R(ln.closest(opts.align)).top]);
      const bodyPad = R(cb.querySelector('.cb-body')).left + parseFloat(getComputedStyle(cb.querySelector('.cb-body')).paddingLeft) - R(cb).left, tbf = R(ln.querySelector('.ln-tb > *')).left - R(ln.closest(opts.align)).left;
      if (!near(bodyPad, 17, 1.2) || !near(tbf, 17, 1.2)) bad.push(['panel-inner-edge', bodyPad, tbf]); } }
  return bad.slice(0, 25); }"""


def box_audit(pg, **o):
    opts = dict(root=".ln-root", toolbar=".ln-tb", boxes=[".ln-root .ln-seg", ".ln-tb > .btn", ".blk", ".ln-gn", ".cb-add", ".cb-th", ".cb-q", ".cb select", ".cb-list", ".cb"], list=".cb-list")
    opts.update(o)
    return pg.evaluate(BOX_AUDIT, opts)


def boxes(pg, sels): return pg.evaluate(BOXES, sels)


def same(a, b, tol=0.6):
    bad = []
    for k in a:
        x, y = a[k], b.get(k)
        if x is None and y is None: continue
        if x is None or y is None or any(abs(p - q) > tol for p, q in zip(x, y)): bad.append((k, x, y))
    return bad


def same_list(a, b, tol=0.6):
    da = {r[0]: r[1:] for r in a}; db = {r[0]: r[1:] for r in b}
    return [(k, da[k], db.get(k)) for k in da if k in db and any(abs(p - q) > tol for p, q in zip(da[k], db[k]))] + [("missing", k) for k in da if k not in db]


class Checks:
    def __init__(self):
        self.R = {}

    def ok(self, name, cond, info=""):
        self.R[name] = bool(cond)
        print(("PASS " if cond else "FAIL ") + name, "" if cond else str(info)[:400])

    def summary(self):
        n = len(self.R); f = [k for k, v in self.R.items() if not v]
        print("\n%d checks, %d failed" % (n, len(f)))
        for k in f: print("  FAILED:", k)
        return 0 if not f else 1


def band_pixels(pg, root=".ln-root"):
    """Pixel check: inside each group band's padding (left and right of its blocks, between the rows) every pixel is the band's tint: no row divider shows through. Returns failures."""
    import io
    from PIL import Image
    bad = []
    info = pg.evaluate("""(root) => [...document.querySelectorAll(root + ' .ln-grp')].map(g => { const gr = g.getBoundingClientRect(); const bl = [...document.querySelectorAll(root + ' .ln-lane .blk')].filter(b => { const r = b.getBoundingClientRect(); return r.left < gr.right && r.right > gr.left && r.top < gr.bottom && r.bottom > gr.top; }).map(b => b.getBoundingClientRect());
      return {gr: [gr.left, gr.top, gr.right, gr.bottom], left: Math.min(...bl.map(r => r.left)), right: Math.max(...bl.map(r => r.right))}; })""", root)
    for i, g in enumerate(info):
        l, t, r, b = g["gr"]
        for name, (x0, x1) in (("left", (l + 1, g["left"] - 1)), ("right", (g["right"] + 1, r - 1))):
            if x1 - x0 < 2: continue
            png = pg.screenshot(clip={"x": x0, "y": t + 1, "width": x1 - x0, "height": b - t - 2})
            im = Image.open(io.BytesIO(png)).convert("RGB"); cols = {im.getpixel((x, y)) for x in range(im.width) for y in range(im.height)}
            base = im.getpixel((0, 0))
            if any(max(abs(p[k] - base[k]) for k in range(3)) > 2 for p in cols): bad.append(("divider-pixel-inside-band-padding", i, name, len(cols), sorted(cols)[:3]))
    return bad
