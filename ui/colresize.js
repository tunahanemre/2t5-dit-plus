'use strict';
/* COLUMN RESIZE ("add an option to resize column widths in list view areas, i saw many wide columns unnecessarily, so user sets it, and it stays as it").
   ONE helper for every list that has a header row: each <table> whose first row is all <th> (found by itself, no per-table wiring) and the file browser's list header (DITColResize.grid).
   - Drag the right edge of a header cell, or focus its handle (role=separator, aria-valuenow) and press Left / Right (Shift = 32 px). A column never gets narrower than its longest word
     (so the no-word-break rule still holds) and never narrower than 44 px. Neighbours do not move: the table is as wide as its columns and scrolls sideways (own wrapper) when that is wider than the space.
   - Widths are kept per user per Mac: DITLayout kind 'cols' (layoutstore.js: setting ui_layout, never replicated, + browser cache). Key = where the table is + a hash of its header texts, so a different column set never inherits widths.
   - Reset: DITColResize.resetAll() (Settings > Layout) and the right-click menu on a header ("Reset column widths", that table only).
   - Never touched: a table without a header row, a table shown as cards on a phone (display is not 'table'), a table with data-cr-off.
   API: DITColResize.{ applyAll, resetAll, resetTable(table), isCustom(), grid(host, spec), sync(host), saved(id), key(table) }. */
(() => {
  const KIND = 'cols', MINW = 44, MAXW = 1600, STEP = 8, BIG = 32, KEEP = 80;
  const store = {
    all() { try { return (window.DITLayout && window.DITLayout.get(KIND)) || {}; } catch (e) { return {}; } },
    put(a) { try { if (window.DITLayout) window.DITLayout.set(KIND, a); } catch (e) {} },
  };
  const mem = {};                                                  /* widths of a drag in progress (grid lists), before they are saved */
  const num = (n) => Math.round(n);
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  const hash = (s) => { let h = 5381; for (let i = 0; i < s.length; i++) h = ((h << 5) + h + s.charCodeAt(i)) | 0; return (h >>> 0).toString(36); };

  /* ---------- where a table is, and which column set it has ---------- */
  const view = () => { try { return document.body.dataset.view || (typeof S !== 'undefined' && S.view) || location.pathname.replace(/\W+/g, '') || 'x'; } catch (e) { return 'x'; } };
  const head = (t) => { const r = t.rows && t.rows[0]; if (!r || r.cells.length < 2) return null; for (const c of r.cells) if (c.tagName !== 'TH' || c.colSpan > 1) return null; return r; };
  const label = (th) => { const s = th.textContent.replace(/\s+/g, ' ').trim(); return s; };
  const tableKey = (t) => {
    const r = head(t); if (!r) return '';
    const sec = t.closest('[data-sec]'), cls = (t.className || '').split(/\s+/).filter((c) => c && !/^cr-/.test(c)).join('.');
    const where = t.dataset.cr || view() + '/' + (sec ? String(sec.dataset.sec).replace(/\d+/g, '#') : '') + '/' + cls;
    return where + '|' + r.cells.length + '.' + hash([...r.cells].map(label).join('␟'));
  };
  const savedFor = (t) => { const k = tableKey(t), e = k && store.all()[k]; return e && Array.isArray(e.w) ? e.w : null; };

  /* ---------- the handle ---------- */
  function mkHandle() { const h = document.createElement('span'); h.className = 'cr-h'; h.setAttribute('role', 'separator'); h.setAttribute('aria-orientation', 'vertical'); h.tabIndex = 0; return h; }
  function describe(h, name, val, min) {
    h.setAttribute('aria-label', 'Resize column ' + (name || 'without a name') + '. Left and Right arrow keys change the width.');
    h.setAttribute('aria-valuemin', String(min)); h.setAttribute('aria-valuemax', String(MAXW)); h.setAttribute('aria-valuenow', String(val));
  }

  /* ---------- TABLES ---------- */
  const cells = (t) => { const r = head(t); return r ? [...r.cells] : []; };
  function measureMin(t) {                                         /* each column's min-content width: the longest word (headers never wrap) */
    const st = t._cr || {}, cg = st.cg, par = cg && cg.parentNode, keep = [t.style.tableLayout, t.style.width, t.style.minWidth, t.style.maxWidth];
    if (par) cg.remove();
    t.style.tableLayout = 'auto'; t.style.width = '1px'; t.style.minWidth = '0'; t.style.maxWidth = 'none';
    const m = cells(t).map((th) => Math.max(MINW, Math.ceil(th.getBoundingClientRect().width)));
    [t.style.tableLayout, t.style.width, t.style.minWidth, t.style.maxWidth] = keep;
    if (par) t.insertBefore(cg, t.firstChild);
    return m;
  }
  function wrap(t) {
    const p = t.parentElement; if (!p || p.classList.contains('cr-wrap')) return;
    const ov = getComputedStyle(p).overflowX; if (ov === 'auto' || ov === 'scroll') return;
    const w = document.createElement('div'); w.className = 'cr-wrap'; w.tabIndex = 0; w.setAttribute('role', 'region'); w.setAttribute('aria-label', 'Table, scrolls sideways');
    p.insertBefore(w, t); w.appendChild(t); (t._cr = t._cr || {}).wrap = w;
  }
  function paint(t) {
    const st = t._cr; let cg = st.cg;
    if (!cg || !cg.parentNode) { cg = st.cg = document.createElement('colgroup'); cg.className = 'cr-cg'; t.insertBefore(cg, t.firstChild); }
    while (cg.children.length < st.w.length) cg.appendChild(document.createElement('col'));
    while (cg.children.length > st.w.length) cg.lastChild.remove();
    st.w.forEach((w, i) => { cg.children[i].style.width = w + 'px'; });
    t.style.tableLayout = 'fixed'; t.style.minWidth = '0'; t.style.maxWidth = 'none'; t.style.width = st.w.reduce((a, b) => a + b, 0) + 'px';
    cells(t).forEach((th, i) => { const h = th.querySelector(':scope > .cr-h'); if (h) describe(h, label(th), st.w[i], st.min[i]); });
  }
  function engage(t, widths) {                                     /* freeze to widths (or to what is on screen now) */
    const ths = cells(t), cur = widths || ths.map((th) => th.getBoundingClientRect().width);
    const st = t._cr = t._cr || {}; st.min = measureMin(t);
    st.w = ths.map((_, i) => clamp(num(cur[i] || st.min[i]), st.min[i], MAXW)); st.on = true;
    wrap(t); paint(t);
  }
  function disengage(t) {
    const st = t._cr; if (!st || !st.on) return;
    if (st.cg) st.cg.remove(); st.cg = null;
    t.style.tableLayout = ''; t.style.width = ''; t.style.minWidth = ''; t.style.maxWidth = '';
    const w = st.wrap; if (w && w.parentNode && w.firstElementChild === t && w.children.length === 1) w.replaceWith(t); st.wrap = null; st.on = false;
    cells(t).forEach((th) => { const h = th.querySelector(':scope > .cr-h'); if (h) describe(h, label(th), num(th.getBoundingClientRect().width), MINW); });
  }
  function handles(t) {
    cells(t).forEach((th) => { th.classList.add('cr-th'); if (!th.querySelector(':scope > .cr-h')) { const h = mkHandle(); th.appendChild(h); describe(h, label(th), num(th.getBoundingClientRect().width), MINW); } });
  }
  function apply(t) {
    if (!head(t) || t.hasAttribute('data-cr-off') || t.closest('.cr-skip')) { if (t._cr && t._cr.on) disengage(t); return; }
    if (getComputedStyle(t).display !== 'table') { if (t._cr && t._cr.on) disengage(t); return; }     /* a phone shows the rows as cards */
    if (!t.offsetWidth) return;                                    /* inside a closed <details>: nothing to measure yet; it is applied when the section opens */
    handles(t);
    const sv = savedFor(t), n = head(t).cells.length;
    if (sv && sv.length === n) {
      const st = t._cr, same = st && st.on && st.cg && st.cg.parentNode && st.w && st.w.join() === sv.map(num).join();
      if (!same) engage(t, sv);
    } else if (t._cr && t._cr.on) disengage(t);
  }
  function save(t) {
    const k = tableKey(t); if (!k || !t._cr || !t._cr.w) return;
    const a = store.all(); delete a[k]; a[k] = { w: t._cr.w.slice() };
    const ks = Object.keys(a); if (ks.length > KEEP) ks.slice(0, ks.length - KEEP).forEach((x) => delete a[x]);
    store.put(a);
  }
  const tableAd = (t) => ({
    begin() { if (!t._cr || !t._cr.on) engage(t, null); else { const m = measureMin(t); t._cr.min = m; } },
    width: (i) => t._cr.w[i], min: (i) => t._cr.min[i],
    set(i, w) { t._cr.w[i] = w; paint(t); },
    commit() { save(t); },
    reset() { resetTable(t); },
  });

  /* ---------- GRID LISTS (the file browser header): the owner decides the widths, this paints the handles ---------- */
  function grid(host, spec) {
    host._crSpec = spec; host.classList.add('cr-gh');
    const have = [...host.querySelectorAll(':scope > .cr-h')];
    if (have.length !== spec.cols.length || have.some((h, i) => h.dataset.k !== spec.cols[i].k)) {
      have.forEach((h) => h.remove());
      spec.cols.forEach((c) => { const h = mkHandle(); h.classList.add('cr-hg'); h.dataset.k = c.k; host.appendChild(h); });
    }
    sync(host);
  }
  function sync(host) {
    const spec = host._crSpec; if (!spec) return;
    const kids = [...host.children].filter((c) => !c.classList.contains('cr-h'));
    host.querySelectorAll(':scope > .cr-h').forEach((h, i) => {
      const c = kids[i], cs = spec.cols[i]; if (!c || !cs) { h.hidden = true; return; }
      h.hidden = false; h.style.left = (c.offsetLeft + c.offsetWidth - 5) + 'px';
      describe(h, cs.l, num(c.offsetWidth), cs.min || MINW);
    });
  }
  const gridAd = (host, h) => {
    const spec = host._crSpec, k = h.dataset.k, c = spec.cols.find((x) => x.k === k), kids = [...host.children].filter((x) => !x.classList.contains('cr-h')), at = spec.cols.indexOf(c);
    return {
      begin() { const o = {}; spec.cols.forEach((x, i) => { o[x.k] = num(kids[i].offsetWidth); }); mem[spec.id] = Object.assign({}, saved(spec.id) || {}, o); },
      width: () => mem[spec.id][k], min: () => c.min || MINW,
      set(_i, w) { mem[spec.id][k] = w; if (spec.change) spec.change(); sync(host); },
      commit() { const a = store.all(); delete a[spec.id]; a[spec.id] = { m: Object.assign({}, mem[spec.id]) }; store.put(a); delete mem[spec.id]; },
      reset() { clearId(spec.id); if (spec.change) spec.change(); sync(host); },
      at,
    };
  };
  function saved(id) { if (mem[id]) return mem[id]; const e = store.all()[id]; return e && e.m && typeof e.m === 'object' ? e.m : null; }
  function clearId(id) { const a = store.all(); if (id in a) { delete a[id]; store.put(a); } delete mem[id]; }

  /* ---------- pointer + keyboard (one delegated handler for every handle) ---------- */
  let drag = null;
  const owner = (h) => {
    if (h.classList.contains('cr-hg')) { const host = h.parentElement; return host && host._crSpec ? { ad: gridAd(host, h), i: 0 } : null; }
    const th = h.parentElement, t = th && th.closest('table'); if (!t) return null;
    return { ad: tableAd(t), i: th.cellIndex, t };
  };
  document.addEventListener('pointerdown', (e) => {
    const h = e.target.closest && e.target.closest('.cr-h'); if (!h || e.button !== 0) return;
    const o = owner(h); if (!o) return;
    e.preventDefault(); e.stopPropagation();
    o.ad.begin(); const i = o.ad.at != null ? o.ad.at : o.i;
    drag = { h, o, i, x: e.clientX, w0: o.ad.width(i), id: e.pointerId };
    try { h.setPointerCapture(e.pointerId); } catch (x) {}
    h.classList.add('cr-on'); document.documentElement.classList.add('cr-drag');
  }, true);
  document.addEventListener('pointermove', (e) => {
    if (!drag || e.pointerId !== drag.id) return;
    const w = clamp(num(drag.w0 + e.clientX - drag.x), drag.o.ad.min(drag.i), MAXW); drag.o.ad.set(drag.i, w);
  });
  const stop = (e) => {
    if (!drag || (e && e.pointerId !== drag.id)) return;
    const d = drag; drag = null; d.h.classList.remove('cr-on'); document.documentElement.classList.remove('cr-drag');
    try { d.h.releasePointerCapture(d.id); } catch (x) {}
    d.o.ad.commit(); document.dispatchEvent(new CustomEvent('dit-cols', { detail: { by: 'drag' } }));
  };
  document.addEventListener('pointerup', stop); document.addEventListener('pointercancel', stop);
  document.addEventListener('click', (e) => { if (e.target.closest && e.target.closest('.cr-h')) { e.stopPropagation(); e.preventDefault(); } }, true);   /* the handle sits in a header: a click on it is never a sort */
  document.addEventListener('keydown', (e) => {
    const h = e.target.closest && e.target.closest('.cr-h'); if (!h) return;
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight' && e.key !== 'Home') return;
    const o = owner(h); if (!o) return; e.preventDefault(); e.stopPropagation();
    o.ad.begin(); const i = o.ad.at != null ? o.ad.at : o.i, d = e.key === 'Home' ? -MAXW : (e.key === 'ArrowRight' ? 1 : -1) * (e.shiftKey ? BIG : STEP);
    o.ad.set(i, clamp(num(o.ad.width(i) + d), o.ad.min(i), MAXW)); o.ad.commit();
    document.dispatchEvent(new CustomEvent('dit-cols', { detail: { by: 'key' } }));
    if (h.isConnected) h.focus({ preventScroll: true });
  }, true);

  /* ---------- the right-click menu: Reset column widths (this list) ---------- */
  let menu = null, menuOwner = null;
  function closeMenu(refocus) { if (!menu) return; menu.remove(); menu = null; if (refocus && menuOwner && menuOwner.isConnected) menuOwner.focus({ preventScroll: true }); menuOwner = null; }
  document.addEventListener('contextmenu', (e) => {
    const c = e.target.closest && e.target.closest('th.cr-th, .cr-gh'); if (!c) return;
    if (c.classList.contains('cr-gh') && !c._crSpec) return;
    const t = c.tagName === 'TH' ? c.closest('table') : null, host = t ? null : c;
    if (t && !head(t)) return;
    e.preventDefault(); closeMenu(false); menuOwner = c.querySelector('.cr-h') || c;
    menu = document.createElement('div'); menu.className = 'cr-menu'; menu.setAttribute('role', 'menu'); menu.setAttribute('aria-label', 'Column widths');
    const b = document.createElement('button'); b.type = 'button'; b.setAttribute('role', 'menuitem'); b.textContent = 'Reset column widths';
    b.addEventListener('click', () => { closeMenu(false); if (t) resetTable(t); else { clearId(host._crSpec.id); if (host._crSpec.change) host._crSpec.change(); sync(host); } document.dispatchEvent(new CustomEvent('dit-cols', { detail: { by: 'menu' } })); });
    menu.appendChild(b); document.body.appendChild(menu);
    const r = menu.getBoundingClientRect(), kb = e.clientX === 0 && e.clientY === 0, cr = c.getBoundingClientRect(), x = kb ? cr.left : e.clientX, y = kb ? cr.bottom : e.clientY;
    menu.style.left = Math.max(4, Math.min(x, innerWidth - r.width - 4)) + 'px'; menu.style.top = Math.max(4, Math.min(y, innerHeight - r.height - 4)) + 'px'; b.focus();
  });
  document.addEventListener('keydown', (e) => { if (menu && e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeMenu(true); } else if (menu && e.key === 'Tab') closeMenu(true); }, true);
  document.addEventListener('mousedown', (e) => { if (menu && !e.target.closest('.cr-menu')) closeMenu(false); });
  addEventListener('resize', () => closeMenu(false)); addEventListener('blur', () => closeMenu(false));

  /* ---------- resets ---------- */
  function resetTable(t) { const k = tableKey(t), a = store.all(); if (k in a) { delete a[k]; store.put(a); } disengage(t); }
  const isCustom = () => Object.keys(store.all()).length > 0;
  function resetAll() {
    const was = isCustom(); store.put({}); Object.keys(mem).forEach((k) => delete mem[k]);
    applyAll(); document.querySelectorAll('.cr-gh').forEach((h) => { if (h._crSpec && h._crSpec.change) h._crSpec.change(); sync(h); });
    document.dispatchEvent(new CustomEvent('dit-cols', { detail: { by: 'reset' } })); return was;
  }

  /* ---------- follow the page: tables come and go, rows are replaced, the person or the saved widths change ---------- */
  const dirty = new Set(); let raf = 0, obs = null;
  const queue = (t) => { dirty.add(t); if (!raf) raf = requestAnimationFrame(flush); };
  function flush() {
    raf = 0; const list = [...dirty]; dirty.clear();
    list.forEach((t) => { if (t.isConnected) { try { apply(t); } catch (e) {} } });
    if (obs) obs.takeRecords();                                    /* what this pass changed itself is not news */
  }
  function applyAll() { document.querySelectorAll('table').forEach((t) => { try { apply(t); } catch (e) {} }); if (obs) obs.takeRecords(); }
  function watch() {
    obs = new MutationObserver((recs) => {
      for (const r of recs) {
        const tg = r.target.nodeType === 1 ? r.target : r.target.parentElement;
        if (tg && tg.closest && tg.closest('.cr-menu')) continue;
        const own = tg && tg.closest && tg.closest('table'); if (own && !(r.addedNodes.length === 1 && r.addedNodes[0].classList && r.addedNodes[0].classList.contains('cr-h'))) queue(own);
        r.addedNodes.forEach((n) => { if (n.nodeType !== 1) return; if (n.tagName === 'TABLE') queue(n); else if (n.querySelectorAll) n.querySelectorAll('table').forEach(queue); });
      }
    });
    obs.observe(document.body, { childList: true, subtree: true });
    applyAll();
    let last = JSON.stringify(store.all());
    setInterval(() => { if (document.hidden || drag) return; const s = JSON.stringify(store.all()); if (s !== last) { last = s; applyAll(); } }, 800);
    let rt = 0; addEventListener('resize', () => { clearTimeout(rt); rt = setTimeout(() => { applyAll(); document.querySelectorAll('.cr-gh').forEach(sync); }, 120); });
    document.addEventListener('dit-view', () => queue_all());
    document.addEventListener('toggle', () => queue_all(), true);
  }
  const queue_all = () => document.querySelectorAll('table').forEach(queue);
  window.DITColResize = { applyAll, resetAll, resetTable, isCustom, grid, sync, saved, key: tableKey, MIN: MINW };
  if (document.body) watch(); else document.addEventListener('DOMContentLoaded', watch);
})();
