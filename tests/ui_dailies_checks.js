/* Layout checks for "Make proxies / dailies", independent of the container (dialog, drawer or the Dailies page).
   Loaded into the page by tests/ui_dailies_layout.py; every function takes cfg = {host, preview} (CSS selectors):
     host    = the element that holds the whole settings UI (the dialog, the drawer panel, or the page section)
     preview = the Before | After band
   Each returns {ok, ...details}. Nothing here changes the page except scrolling the one scroller. */
window.DLC = (() => {
  const $ = (s, r) => (r || document).querySelector(s), $$ = (s, r) => [...(r || document).querySelectorAll(s)];
  const vis = (e) => { const r = e.getBoundingClientRect(); const cs = getComputedStyle(e); return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none'; };
  const CONTROLS = 'input:not([type=hidden]):not([type=radio]):not([type=checkbox]),select,textarea,.px-cb,.seg,input[type=checkbox],input[type=radio]';

  /* every element in the host (and its ancestors up to <body>) that really scrolls vertically */
  function scrollers(cfg) {
    const host = $(cfg.host), out = [];
    const test = (e) => { const cs = getComputedStyle(e); return /(auto|scroll)/.test(cs.overflowY) && e.scrollHeight > e.clientHeight + 1; };
    for (let e = host; e && e !== document.documentElement; e = e.parentElement) if (test(e)) out.push(e);
    $$('*', host).forEach((e) => { if (test(e) && !out.includes(e)) out.push(e); });
    return out;
  }
  /* the ONE scroller: cfg.page = the document itself (then NO element may scroll); otherwise the single scrolling element of a dialog / drawer */
  function scr(cfg) {
    if (cfg.page) { const hdr = (document.querySelector('.app>.top') || { offsetHeight: 0 }).offsetHeight, tb = document.querySelector('.app>.tabs'), bot = tb && getComputedStyle(tb).position === 'fixed' && tb.getBoundingClientRect().top > innerHeight / 2 ? tb.getBoundingClientRect().top : innerHeight; return { R: { top: hdr, bottom: bot, left: 0, right: innerWidth }, max: Math.max(0, document.documentElement.scrollHeight - innerHeight), set: (y) => window.scrollTo({ top: y, behavior: 'instant' }), y: () => window.scrollY }; }
    const sc = scrollers(cfg)[0] || $(cfg.host); return { R: sc.getBoundingClientRect(), max: Math.max(0, sc.scrollHeight - sc.clientHeight), set: (y) => { sc.scrollTop = y; }, y: () => sc.scrollTop };
  }
  function oneScroller(cfg) {
    const s = scrollers(cfg), want = cfg.page ? 0 : 1, bodyEl = document.scrollingElement;
    const pageScrolls = bodyEl.scrollHeight > bodyEl.clientHeight + 1;
    return { ok: s.length === want && (cfg.page ? pageScrolls : !pageScrolls), count: s.length, pageScrolls, which: s.map((e) => e.className || e.tagName) };
  }

  /* walk the scroller top to bottom in steps; at each stop every control whose centre lies inside the scroller's visible box must be the element hit at its centre */
  function noOverlap(cfg) {
    const host = $(cfg.host), X = scr(cfg), bad = [], R = X.R, pvEl = cfg.sticky && $(cfg.preview, host);
    const stops = 8, max = X.max; let checked = 0;
    for (let k = 0; k <= stops; k++) {
      X.set(Math.round(max * k / stops));
      $$(CONTROLS, host).filter(vis).forEach((e) => {
        let t = e; if (e.matches('input[type=radio],input[type=checkbox]')) t = e.closest('label') || e;     /* the visually hidden native input: test its label */
        const r = t.getBoundingClientRect(), cx = r.left + r.width / 2, cy = r.top + r.height / 2;
        if (cy < Math.max(R.top, pvEl ? pvEl.getBoundingClientRect().bottom : 0) + 1 || cy > R.bottom - 1 || cx < R.left || cx > R.right) return;                     /* scrolled out of the visible box: nothing to cover */
        if (cy < 0 || cy > innerHeight || cx < 0 || cx > innerWidth) return;
        checked++; const hit = document.elementFromPoint(cx, cy);
        if (!hit || !(t === hit || t.contains(hit) || hit.contains(t) && hit !== host && !hit.matches('.dlg-body,.dw-body,.dlg,.dw-panel,.px-set,#px-root,[class*=scroll]'))) bad.push({ at: Math.round(X.y()), el: (t.dataset && Object.keys(t.dataset)[0]) || t.className || t.tagName, hit: hit && (hit.id || hit.className || hit.tagName) });
      });
    }
    X.set(0);
    return { ok: !bad.length && checked > 10, checked, bad: bad.slice(0, 8) };
  }
  /* the preview band must have its own box that no control box intersects at any scroll position (also catches a sticky band that sits over them) */
  function previewClear(cfg) {
    const host = $(cfg.host), X = scr(cfg), pv = $(cfg.preview, host); if (!pv) return { ok: false, why: 'no preview' };
    const max = X.max, bad = [];
    for (let k = 0; k <= 8; k++) {
      X.set(Math.round(max * k / 8)); const P = pv.getBoundingClientRect();
      $$(CONTROLS, host).filter(vis).forEach((e) => { if (pv.contains(e)) return; const r = e.getBoundingClientRect(); const ix = Math.min(P.right, r.right) - Math.max(P.left, r.left), iy = Math.min(P.bottom, r.bottom) - Math.max(P.top, r.top); if (ix > 1 && iy > 1) bad.push({ at: Math.round(X.y()), el: e.className || e.tagName }); });
    }
    X.set(0); return { ok: !bad.length, bad: bad.slice(0, 6) };
  }

  /* every .f field group (label text + control) in a visual row must share the label's top and the control's top and height */
  function baselines(cfg) {
    const host = $(cfg.host), groups = $$('label.f,div.f,.px-fld', host).filter(vis).map((g) => {
      const tn = [...g.childNodes].find((n) => n.nodeType === 3 && n.textContent.trim()) || (g.querySelector('span,small,b,legend') || {}).firstChild; let lt = null;
      if (tn) { const rg = document.createRange(); rg.selectNodeContents(tn); lt = rg.getBoundingClientRect().top; }
      const c = g.querySelector('.px-ctl,input:not([type=hidden]),select,.px-cb,.seg,button'); const gr = g.getBoundingClientRect(), cr = c && c.getBoundingClientRect();
      return { g, lt, ct: cr && cr.top, ch: cr && cr.height, top: gr.top, bottom: gr.bottom, name: (g.textContent || '').trim().slice(0, 18) };
    }).filter((x) => x.lt != null && x.ct != null), bad = [];
    for (let i = 0; i < groups.length; i++) for (let j = i + 1; j < groups.length; j++) {
      const a = groups[i], b = groups[j], ov = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
      if (ov < Math.min(a.bottom - a.top, b.bottom - b.top) * .5) continue;                 /* not in the same row */
      if (Math.abs(a.lt - b.lt) > 1.5 || Math.abs(a.ct - b.ct) > 1.5 || Math.abs(a.ch - b.ch) > 1.5) bad.push([a.name, b.name, +(a.lt - b.lt).toFixed(1), +(a.ct - b.ct).toFixed(1), +(a.ch - b.ch).toFixed(1)]);
    }
    return { ok: !bad.length && groups.length > 6, groups: groups.length, bad: bad.slice(0, 8) };
  }

  /* NO JUMPS: boxes of every settings control and of the preview band, taken before and after a state change */
  function boxes(cfg) {
    const host = $(cfg.host), X = scr(cfg), o = {}; X.set(0); let n = 0;
    $$(CONTROLS + ',' + cfg.preview, host).filter(vis).forEach((e) => { const r = e.getBoundingClientRect(); o[(e.dataset && (e.dataset.pxo || e.dataset.pxit || e.dataset.pxlm)) || e.id || ('n' + n)] = [r.left, r.top + X.y(), r.width, r.height].map((v) => Math.round(v)); n++; });
    const h = host.getBoundingClientRect(); o.__host = [h.left, h.top, h.width, h.height].map((v) => Math.round(v)); return o;
  }
  function diff(a, b) { const bad = []; Object.keys(a).forEach((k) => { if (!b[k] || a[k].some((v, i) => Math.abs(v - b[k][i]) > 1)) bad.push([k, a[k], b[k]]); }); return { ok: !bad.length, bad: bad.slice(0, 8) }; }

  function hSide(cfg) { const host = $(cfg.host); return { ok: document.documentElement.scrollWidth <= innerWidth + 1 && host.scrollWidth <= host.clientWidth + 1, sw: document.documentElement.scrollWidth, iw: innerWidth }; }
  /* STICKY preview band on top: every control, when it is scrolled to or focused, ends up fully BELOW the band and is the element hit at its centre */
  function reachable(cfg) {
    const host = $(cfg.host), X = scr(cfg), pv = $(cfg.preview, host), bad = []; let n = 0;
    $$(CONTROLS, host).filter(vis).forEach((e, i) => {
      const t = e.matches('input[type=radio],input[type=checkbox]') ? (e.closest('label') || e) : e;
      if (document.activeElement) document.activeElement.blur(); X.set(i % 2 ? 0 : X.max);                                  /* arrive from the top, then from the bottom */
      try { (e.matches('.seg') ? (e.querySelector('input:checked') || e.querySelector('input')) : e).focus(); } catch (x) { return; }
      const r = t.getBoundingClientRect(), pb = pv.getBoundingClientRect().bottom, hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2); n++;
      if (r.top < pb - 0.5 || !hit || !(t === hit || t.contains(hit) || hit.contains(t) && !hit.matches('.pxp-set,.panel,.pxp-sec,.pxp-g,.px-ir,.px-items,#px-set,#px-page,main'))) bad.push({ el: (e.dataset && Object.keys(e.dataset)[0]) || e.className || e.tagName, name: e.tagName + ':' + (e.name || '') + ':' + (e.value || '') + ':' + e.disabled + ':' + e.type, top: Math.round(r.top), pvBottom: Math.round(pb), hit: hit && (hit.id || (typeof hit.className === 'string' ? hit.className : hit.tagName)) });
    });
    X.set(0); return { ok: !bad.length && n > 20, checked: n, bad: bad.slice(0, 8) };
  }
  /* the band spans the page's content width (the target box and the page column), sits above every control at scroll 0, and is sticky under the header + banner band */
  function band(cfg) {
    const host = $(cfg.host), pv = $(cfg.preview, host), band = pv.closest('.pxp-pvs') || pv, X = scr(cfg); X.set(0);
    const w = band.getBoundingClientRect().width, hw = host.getBoundingClientRect().width, tg = $('.pxp-tgt', host), tw = tg ? tg.getBoundingClientRect().width : hw;
    const first = Math.min(...$$(CONTROLS, host).filter(vis).map((e) => e.getBoundingClientRect().top)), above = band.getBoundingClientRect().bottom <= first + 0.5;
    const hdr = (document.querySelector('.app>.top') || { offsetHeight: 0 }).offsetHeight, bars = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--bars-h')) || 0;
    /* the one large preview is NOT sticky any more (a 16:9 picture the page's full width is too tall to pin): it must scroll away with the page */
    X.set(Math.min(900, X.max)); const top = band.getBoundingClientRect().top; X.set(0);
    return { ok: Math.abs(w - hw) <= 1 && Math.abs(w - tw) <= 1 && above && getComputedStyle(band).position !== 'sticky' && (X.max < 400 || top < hdr + bars - 1), w, hw, tw, above, stuckTop: top, want: hdr + bars };
  }
  return { scrollers, oneScroller, noOverlap, previewClear, reachable, band, baselines, boxes, diff, hSide };
})();
