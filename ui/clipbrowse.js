'use strict';
/* CLIP BROWSER for the DIT+ Sync tab (spec 9.2): the project's offloaded video and sound clips, the Clips tab's filters (kind, Day, Camera, Card, Scene, Take, Rating, Label, Flag, Synced, search) and its collections list.
   DITClipBrowse.create(host, cfg) -> handle. PER-INSTANCE STATE (cd-13): selection, filters, open collection and the focused row live in this closure, never in a shared object, so the Sync tab's browser never changes the Clips tab's (or another browser's).
   Data: GET /api/sync/browse?project_id=&kind=&day=&camera=&card=&scene=&take=&rating=&label=&flag=&synced=&q=&collection=&limit= -> {total, rows:[{key,job_id,rel,name,kind,camera,card,day,scene,take,rating,label,flag,dur_s,tc,synced,state_text,track,thumb}]}
   (docs/SYNCPLUS-API.md section 2); the collections list is the Clips tab's own route GET /api/collections (hidden when the server answers 404). Drag carries clip KEYS, never paths ('application/x-dit-clips').
   Keyboard: the list is a listbox with a roving tabindex; Space selects, Enter or the row's "Add to track..." button opens a menu of tracks (the keyboard way to do what a drag does).
   cfg: { api(path), projectId(), trackName(id), tracks(), onPlace(items, trackId), open: bool }.  Look A: radius 0, no left stripe accents. Names with textContent only. */
const DITClipBrowse = (() => {
  const h = DITLanes.h;
  const FKEYS = ['day', 'camera', 'card', 'scene', 'take', 'rating', 'label', 'flag', 'synced'];
  const LAB = { day: 'Day', camera: 'Camera', card: 'Card', scene: 'Scene', take: 'Take', rating: 'Rating', label: 'Label', flag: 'Flag', synced: 'Synced' };
  const lsGet = (k, d) => { try { const v = localStorage.getItem(k); return v == null ? d : v; } catch (e) { return d; } };
  const lsSet = (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* private window */ } };
  const clock = (s) => { s = Math.max(0, Math.round(+s || 0)); return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'); };

  function create(host, cfg) {
    const st = { open: cfg.open != null ? cfg.open : lsGet('dit-cb-open', '1') !== '0', kind: 'all', f: {}, q: '', col: '', cols: [], colOK: true, rows: [], total: 0, sel: new Set(), rv: null, opts: {}, seq: 0, last: null };
    const E = {};
    let seq = 0;
    function frame() {
      host.classList.add('cb'); host.textContent = '';
      E.toggle = h('button', { type: 'button', class: 'cb-tg', 'aria-expanded': String(st.open), 'aria-controls': 'cb-body-' + (++seq), 'aria-label': 'Clip browser' },
        h('span', { class: 'cb-tgt', text: 'Clips' }), h('span', { class: 'cb-chev', 'aria-hidden': 'true', text: '▸' }));
      E.kind = h('div', { class: 'subnav cb-kind', role: 'radiogroup', 'aria-label': 'Kind' }, [['all', 'All'], ['video', 'Video'], ['sound', 'Sound']].map(([v, t]) => h('button', { type: 'button', role: 'radio', 'aria-checked': String(v === st.kind), tabindex: v === st.kind ? '0' : '-1', 'data-kind': v, text: t })));
      E.q = h('input', { type: 'search', class: 'cb-q', placeholder: 'Search clips', 'aria-label': 'Search clips', autocomplete: 'off', spellcheck: 'false' });
      E.col = h('select', { class: 'cb-col', 'aria-label': 'Collection', 'data-f': 'collection' });
      E.grid = h('div', { class: 'cb-fg' }, FKEYS.map((k) => h('label', { class: 'cb-f' }, h('span', { text: LAB[k] }), h('select', { 'data-f': k, 'aria-label': LAB[k] }, h('option', { value: '', text: 'Any' })))));
      E.count = h('div', { class: 'cb-n', role: 'status', 'aria-live': 'polite' });
      E.list = h('div', { class: 'cb-list', role: 'listbox', 'aria-multiselectable': 'true', 'aria-label': 'Clips' });
      E.body = h('div', { class: 'cb-body', id: E.toggle.getAttribute('aria-controls') }, E.kind, E.q, E.col, E.grid, E.count, E.list);
      host.append(E.toggle, E.body); sync();
    }
    function sync() { host.classList.toggle('cb-closed', !st.open); E.toggle.setAttribute('aria-expanded', String(st.open)); E.body.hidden = !st.open; }
    async function loadCols() {
      try { const j = await fetch('/api/collections'); if (!j.ok) throw new Error(String(j.status)); const d = await j.json(); st.cols = Array.isArray(d) ? d : (d.collections || []); st.colOK = true; }
      catch (e) { st.cols = []; st.colOK = false; }
      E.col.hidden = !st.colOK; E.col.textContent = ''; E.col.append(h('option', { value: '', text: 'All clips' }), ...st.cols.map((c) => h('option', { value: c.id, text: c.name + (c.count != null ? ' (' + c.count + ')' : '') })));
      E.col.value = st.col;
    }
    function fillOpts(rows) {
      FKEYS.forEach((k) => {
        if (k === 'rating') { st.opts[k] = ['1', '2', '3', '4', '5']; return; }
        if (k === 'flag') { st.opts[k] = ['flagged']; return; }
        if (k === 'synced') { st.opts[k] = ['synced', 'not_synced', 'candidates']; return; }
        const set = new Set(st.opts[k] || []); rows.forEach((r) => { if (r[k] != null && r[k] !== '') set.add(String(r[k])); }); st.opts[k] = [...set].sort();
      });
      $$('select[data-f]', E.grid).forEach((s) => {
        const k = s.dataset.f, cur = st.f[k] || '', TXT = { synced: { synced: 'Synced', not_synced: 'Not synced', candidates: 'Candidates' }, rating: null, flag: { flagged: 'Flagged' } }[k];
        s.textContent = ''; s.append(h('option', { value: '', text: 'Any' }), ...(st.opts[k] || []).map((v) => h('option', { value: v, text: TXT ? (TXT[v] || v) : k === 'rating' ? v + ' stars and up' : v })));
        s.value = cur;
      });
    }
    const $$ = (s, r) => [...(r || document).querySelectorAll(s)];
    async function load() {
      const my = ++st.seq, q = new URLSearchParams({ project_id: cfg.projectId(), limit: '300' });
      if (st.kind !== 'all') q.set('kind', st.kind); FKEYS.forEach((k) => { if (st.f[k]) q.set(k, st.f[k]); }); if (st.q) q.set('q', st.q); if (st.col) q.set('collection', st.col);
      let j; try { j = await cfg.api('/sync/browse?' + q.toString()); } catch (e) { E.count.textContent = 'Could not read the clips: ' + (e.message || ''); return; }
      if (my !== st.seq) return;
      st.rows = j.rows || []; st.total = j.total != null ? j.total : st.rows.length;
      if (!st.last) st.last = true; if (!Object.keys(st.f).some((k) => st.f[k]) && !st.q && !st.col && st.kind === 'all') fillOpts(st.rows); else if (!Object.keys(st.opts).length) fillOpts(st.rows);
      [...st.sel].forEach((k) => { if (!st.rows.some((r) => r.key === k)) st.sel.delete(k); });
      paint();
    }
    /* a thumbnail the server has not made (the row still names a URL) falls back to the text mark, never a broken-image icon */
    function thumbEl(r) {
      const mark = () => h('span', { class: 'cb-th cb-nt', 'aria-hidden': 'true', text: r.kind === 'sound' ? 'WAV' : 'VID' });
      if (!r.thumb) return mark();
      const im = h('img', { class: 'cb-th', alt: '', src: r.thumb, loading: 'lazy', draggable: 'false' });
      im.addEventListener('error', () => { if (im.isConnected) im.replaceWith(mark()); });
      return im;
    }
    function paint() {
      const act = document.activeElement, keep = act && E.list.contains(act) ? act.dataset.key : null;
      E.count.textContent = st.rows.length ? `${st.rows.length}${st.total > st.rows.length ? ' of ' + st.total : ''} clip${st.total === 1 ? '' : 's'}` : 'No clips match.';
      E.list.textContent = '';
      st.rows.forEach((r, i) => {
        const tn = r.track ? cfg.trackName(r.track) : '';
        const row = h('div', { class: 'cb-row' + (st.sel.has(r.key) ? ' sel' : ''), role: 'option', 'aria-selected': String(st.sel.has(r.key)), tabindex: (st.rv ? st.rv === r.key : i === 0) ? '0' : '-1', draggable: 'true', 'data-key': r.key, 'aria-label': r.name + (tn ? ', on ' + tn : ', no track') },
          thumbEl(r),
          h('span', { class: 'cb-m' },
            h('span', { class: 'cb-l1' }, h('span', { class: 'cb-nm', title: r.name }, h('span', { class: 'cb-n1', text: r.name.length > 16 ? r.name.slice(0, -8) : r.name }), r.name.length > 16 ? h('span', { class: 'cb-n2', text: r.name.slice(-8) }) : null)),      /* ONE line; only a name that is long (more than 16 characters) is cut in the MIDDLE, the last 8 stay; a short name has the whole width */
            h('span', { class: 'cb-sub' }, h('span', { class: 'cb-tk', text: tn || 'No track', title: tn ? 'On ' + tn : 'No track' }), [r.dur_s ? clock(r.dur_s) : '', r.state_text].filter(Boolean).length ? ' \u00b7 ' + [r.dur_s ? clock(r.dur_s) : '', r.state_text].filter(Boolean).join(' \u00b7 ') : '')),
          h('button', { type: 'button', class: 'cb-add', 'data-add': r.key, tabindex: '-1', 'aria-label': 'Add ' + r.name + ' to a track', title: 'Add to track...', text: '+ Track' }));
        E.list.append(row);
      });
      fit();
      if (keep) { const again = [...E.list.children].find((x) => x.dataset.key === keep); if (again) again.focus({ preventScroll: true }); }
    }
    /* the list is its own scroll area whose height is a WHOLE number of rows (+ its two borders): at rest no row is cut by the panel edge, and rows snap when it scrolls */
    const ROW = 56;
    function fit() {
      if (!st.open || !E.list.isConnected) return; const bh = E.body.clientHeight; if (!bh) return;
      const top = E.list.getBoundingClientRect().top - E.body.getBoundingClientRect().top, avail = bh - top - 16, n = Math.max(2, Math.floor((avail - 2) / ROW));
      E.list.style.flex = 'none'; E.list.style.height = (n * ROW + 2) + 'px';
    }
    if (window.ResizeObserver) new ResizeObserver(() => fit()).observe(host);
    const items = (k) => { const keys = st.sel.has(k) ? [...st.sel] : [k]; return keys.map((x) => st.rows.find((r) => r.key === x)).filter(Boolean).map((r) => ({ key: r.key, kind: r.kind, name: r.name })); };
    function place(btn, k) {
      const its = items(k), tr = cfg.tracks(); if (!its.length || !tr.length) return;
      DITLanes.menu(btn, tr.map((t) => ({ label: t.name + (t.kind === 'sound' ? ' (sound)' : ''), act: () => cfg.onPlace(its, t.id) })), { label: 'Add to track' });
    }
    function rvFocus(el) { $$('.cb-row', E.list).forEach((x) => { x.tabIndex = x === el ? 0 : -1; }); st.rv = el.dataset.key; el.focus(); el.scrollIntoView({ block: 'nearest' }); }
    host.addEventListener('click', (e) => {
      if (e.target.closest('.cb-tg')) { st.open = !st.open; lsSet('dit-cb-open', st.open ? '1' : '0'); sync(); if (st.open && !st.rows.length) { loadCols(); load(); } return; }
      const kb = e.target.closest('[data-kind]'); if (kb) { st.kind = kb.dataset.kind; $$('[data-kind]', E.kind).forEach((b) => { const on = b === kb; b.setAttribute('aria-checked', String(on)); b.tabIndex = on ? 0 : -1; }); load(); return; }
      const ad = e.target.closest('[data-add]'); if (ad) { place(ad, ad.dataset.add); return; }
      const row = e.target.closest('.cb-row'); if (row) {
        const k = row.dataset.key;
        if (e.metaKey || e.ctrlKey || e.shiftKey) { st.sel.has(k) ? st.sel.delete(k) : st.sel.add(k); } else st.sel = new Set([k]);
        $$('.cb-row', E.list).forEach((x) => { const on = st.sel.has(x.dataset.key); x.classList.toggle('sel', on); x.setAttribute('aria-selected', String(on)); });
        rvFocus(row);
      }
    });
    host.addEventListener('change', (e) => { const s = e.target.closest('select[data-f]'); if (!s) return; if (s.dataset.f === 'collection') st.col = s.value; else st.f[s.dataset.f] = s.value; load(); });
    let qt; host.addEventListener('input', (e) => { if (e.target !== E.q) return; clearTimeout(qt); qt = setTimeout(() => { st.q = E.q.value.trim(); load(); }, 250); });
    host.addEventListener('keydown', (e) => {
      const row = e.target.closest && e.target.closest('.cb-row'); if (e.target.closest('[role=radiogroup]') && ['ArrowRight', 'ArrowLeft'].includes(e.key)) { e.preventDefault(); const bs = $$('button', E.kind), i = bs.indexOf(document.activeElement); const n = bs[(i + (e.key === 'ArrowRight' ? 1 : -1) + bs.length) % bs.length]; n.focus(); n.click(); return; }
      if (!row || e.target.matches('input,select')) return;
      const rows = $$('.cb-row', E.list), i = rows.indexOf(row);
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); const n = rows[i + (e.key === 'ArrowDown' ? 1 : -1)]; if (n) rvFocus(n); }
      else if (e.key === 'Home') { e.preventDefault(); rvFocus(rows[0]); } else if (e.key === 'End') { e.preventDefault(); rvFocus(rows[rows.length - 1]); }
      else if (e.key === ' ') { e.preventDefault(); const k = row.dataset.key; st.sel.has(k) ? st.sel.delete(k) : st.sel.add(k); row.classList.toggle('sel', st.sel.has(k)); row.setAttribute('aria-selected', String(st.sel.has(k))); }
      else if (e.key === 'Enter') { e.preventDefault(); place($('.cb-add', row), row.dataset.key); }
    });
    /* drag: clip keys only */
    host.addEventListener('dragstart', (e) => {
      const row = e.target.closest && e.target.closest('.cb-row'); if (!row) return;
      const its = items(row.dataset.key); DITLanes.dragged = its; e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('application/x-dit-clips', JSON.stringify(its)); e.dataTransfer.setData('text/plain', its.map((x) => x.name).join(', '));
    });
    host.addEventListener('dragend', () => { DITLanes.dragged = null; });
    frame();
    if (st.open) { loadCols(); load(); }
    return { el: host, state: () => st, load, refresh: load, setTrackNames: paint, destroy: () => { host.textContent = ''; }, sel: () => [...st.sel] };
  }

  /* ---------- COLLECTIONS: the list beside the clips (Reports, Smart, All clips), the bar, New smart..., One per..., delete with Undo. Moved here from ui/clips2.js (2026-11-09): ONE clip-browser module;
     the Clips tab and any other page make their own instance, each with its own state (cols, open, current collection). cfg: {L() -> the clip list state, reload() -> reloads the list, labels, shown, initialOn}.
     Routes: GET /api/collections, /api/collections/<id>/clips, POST /api/collections, /per, /<id>/hide, /<id>/restore. A server without the route hides the panel. Uses $, $$, esc, api, toast, KIT, S, camLetter. ---------- */
  function collections(cfg) {
    const st = { cols: null, colOK: null, colOn: !!cfg.initialOn, col: null };
  /* ---------- collections ---------- */
  const KIND_TXT = { report: 'Report', smart: 'Smart', manual: 'Manual' };
  async function loadCols() {
    try {
      const r = await fetch('/api/collections'); if (!r.ok) throw new Error(String(r.status));
      const j = await r.json(); st.cols = Array.isArray(j) ? j : (j.collections || []); st.colOK = true;
    } catch (e) { st.cols = []; st.colOK = false; }
    paintCols();
  }
  /* THE COLLECTIONS DRAWER: the app's own .dwr family (ui/drawer.css, same side and width as the Drives drawer), tabs in the shared .subnav
     (All / Reports / Smart). It lives on <body>, so the clip grid always has the full width; the "Collections" button in the Clips toolbar (#lcol) opens and closes it. The panel keeps id="colp". */
  function drawerHost() {
    let r = document.getElementById('dx-col'); if (r) return r;
    r = document.createElement('div'); r.id = 'dx-col'; r.className = 'dwr'; r.hidden = true;
    r.innerHTML = '<div class="dw-scrim" data-colhide></div><aside class="dw-panel" id="colp" role="dialog" aria-modal="true" aria-labelledby="colp-h" aria-label="Collections"></aside>';
    document.body.appendChild(r);
    try { const m = document.getElementById('main'); if (m) { const mo = new MutationObserver(() => { if (!document.getElementById('libwrap')) { dropDrawer(); mo.disconnect(); } }); mo.observe(m, { childList: true }); } } catch (e) { /* no observer: the drawer is closed by the next paint */ }
    r.addEventListener('click', (e) => {
      const b = e.target.closest('[data-colhide],[data-col],[data-coldel],[data-colnew],[data-colper],[data-ctab]'); if (!b) return;
      if (b.dataset.colhide !== undefined) { setOn(false); const t = $('#lcol'); if (t) t.focus(); return; }
      if (b.dataset.ctab !== undefined) { st.ctab = b.dataset.ctab; paintCols(); const t = $('#colp [data-ctab][aria-selected="true"]'); if (t) t.focus(); return; }
      if (b.dataset.coldel !== undefined) { delCol(b.dataset.coldel); return; }
      if (b.dataset.colnew !== undefined) { newDialog(); return; }
      if (b.dataset.colper !== undefined) { perDialog(); return; }
      if (b.dataset.col !== undefined) { pick(b.dataset.col); }
    });
    return r;
  }
  function setOn(v) { st.colOn = !!v; paintCols(); }
  let hideT = 0;
  function syncDrawer() {
    const r = document.getElementById('dx-col'); if (!r) return;
    const on = !!(st.colOK && st.colOn); clearTimeout(hideT);
    if (on) { if (r.hidden) { r.hidden = false; document.body.classList.add('dx-open'); requestAnimationFrame(() => { r.classList.add('on'); const f = $('#colp [data-ctab][aria-selected="true"]'); if (f && !r.contains(document.activeElement)) f.focus(); }); } else r.classList.add('on'); }
    else if (!r.hidden) { r.classList.remove('on'); hideT = setTimeout(() => { if (!r.classList.contains('on')) { r.hidden = true; if (!$('.dwr.on')) document.body.classList.remove('dx-open'); } }, 280); }
  }
  function dropDrawer() { const r = document.getElementById('dx-col'); if (r) { r.remove(); if (!$('.dwr.on')) document.body.classList.remove('dx-open'); } st.colOn = false; }
  document.addEventListener('keydown', (e) => {
    const r = document.getElementById('dx-col'); if (!r || r.hidden || !r.classList.contains('on') || document.querySelector('.dlg-bg')) return;
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); setOn(false); const t = $('#lcol'); if (t) t.focus(); return; }
    if (e.key === 'Tab') {
      const f = $$('button:not([disabled]),input', r).filter((x) => x.offsetParent !== null); if (!f.length) return;
      const i = f.indexOf(document.activeElement);
      if (e.shiftKey && i <= 0) { e.preventDefault(); f[f.length - 1].focus(); } else if (!e.shiftKey && (i === f.length - 1 || i < 0)) { e.preventDefault(); f[0].focus(); }
    }
  }, true);
  function paintCols() {
    const tg = $('#lcol'), w = $('#libwrap');
    if (!w) { dropDrawer(); return; }                                               // the page was left: the drawer goes with it
    if (tg) { tg.hidden = !st.colOK; tg.setAttribute('aria-pressed', String(!!(st.colOK && st.colOn))); tg.setAttribute('aria-expanded', String(!!(st.colOK && st.colOn))); tg.setAttribute('aria-controls', 'colp'); }
    if (!st.colOK) { dropDrawer(); return; }
    const p = $('#colp') || (drawerHost(), $('#colp')); if (!p) return;
    const keep = p.querySelector('.dw-body'), top = keep ? keep.scrollTop : 0, fk = document.activeElement && p.contains(document.activeElement) ? (document.activeElement.dataset.col != null ? '[data-col="' + document.activeElement.dataset.col + '"]' : null) : null;
    const L = cfg.L(), tab = st.ctab || 'all', grp = (kind, title) => {
      if (tab !== 'all' && tab !== kind) return '';
      const rows = st.cols.filter((x) => (kind === 'smart' ? x.kind !== 'report' : x.kind === 'report'));
      if (!rows.length) return '';
      return `<h4>${title}</h4><ul class="col-list">${rows.map((x) => `<li><button type="button" class="col-it" data-col="${esc(x.id)}" aria-pressed="${st.col != null && String(st.col) === String(x.id)}" title="${esc(x.name)}"><span class="col-nm">${esc(x.name)}</span><small>${x.count == null ? '' : x.count}</small></button><button type="button" class="col-x" data-coldel="${esc(x.id)}" aria-label="Delete the collection ${esc(x.name)}" title="Delete (Undo is offered)"${S.ro ? ' disabled' : ''}>&times;</button></li>`).join('')}</ul>`;
    };
    const TABS = [['all', 'All'], ['report', 'Reports'], ['smart', 'Smart']], ro = S.ro ? ' disabled' : '';
    p.innerHTML = `<header class="dw-head"><h2 id="colp-h">Collections</h2><button type="button" class="dw-x" data-colhide aria-label="Close">&times;</button></header>
      <div class="dw-tabs"><div class="subnav dw-tabrow" role="tablist" aria-label="Collections">${TABS.map(([k, l]) => `<button type="button" role="tab" data-ctab="${k}" aria-selected="${tab === k}">${l}</button>`).join('')}</div></div>
      <div class="dw-body col-body">
        <div class="col-act"><button type="button" class="btn" data-colnew${ro}>New smart collection</button><button type="button" class="btn" data-colper${ro}>One collection per...</button></div>
        <ul class="col-list"><li><button type="button" class="col-it" data-col="" aria-pressed="${st.col == null}"><span class="col-nm">All clips</span><small>${L.total || L.clips.length}</small></button><span class="col-x"></span></li></ul>
        ${grp('report', 'Reports')}${grp('smart', 'Smart')}${st.cols.length ? '' : '<p class="muted col-empty">No collections yet. Every report makes one by itself.</p>'}
      </div>`;
    const nb = p.querySelector('.dw-body'); if (nb) nb.scrollTop = top;
    if (fk) { const f = p.querySelector(fk); if (f) f.focus(); }
    syncDrawer();
  }
  async function collectionClips(Lx) {
    const j = await api('/collections/' + encodeURIComponent(st.col) + '/clips?q=' + encodeURIComponent(Lx.q || '') + '&limit=' + Lx.limit);   // the server's own library search decides, the collection keeps its members
    const clips = Array.isArray(j) ? j : (j.clips || []);
    return { clips, total: j.total == null ? clips.length : j.total };
  }
  const colById = (id) => (st.cols || []).find((x) => String(x.id) === String(id));
  function paintColBar() {
    const el = $('#colbar'); if (!el) return; const L = cfg.L(), x = st.col != null ? colById(st.col) : null;
    el.className = 'colbar' + (x ? ' on' : '');
    el.innerHTML = x ? `<span class="cb-k">${KIND_TXT[x.kind] || 'Collection'}</span><b class="cb-n" title="${esc(x.name)}">${esc(x.name)}</b><span class="cb-c muted">${L.clips.length} clip${L.clips.length === 1 ? '' : 's'}</span><span class="grow"></span><button type="button" class="btn" data-colplay>Play</button><button type="button" class="btn" data-colexp>Export...</button><button type="button" class="btn ghost" data-col="">Show all clips</button>`
      : `<span class="cb-k">All clips</span><span class="cb-c muted">${L.total || L.clips.length} clip${(L.total || L.clips.length) === 1 ? '' : 's'}</span>`;
  }
  async function pick(id) {
    st.col = id === '' || id == null ? null : id; const L = cfg.L(); L.sel = new Set();
    try { await cfg.reload(); } catch (e) { KIT.say($('#lmsg'), e.message, 'bad'); }
    paintCols(); paintColBar();
  }
  async function refreshCols(selectId) {
    await loadCols(); if (selectId != null && colById(selectId)) await pick(selectId); else paintColBar();
  }
  async function delCol(id) {
    const x = colById(id); if (!x) return;
    try { await api('/collections/' + encodeURIComponent(id) + '/hide', {}); } catch (e) { toast('Not deleted: ' + e.message, 5000); return; }
    if (String(st.col) === String(id)) { st.col = null; await cfg.reload(); }
    await loadCols(); paintColBar();
    KIT.undo(`Collection "${x.name}" deleted. The clips are untouched.`, async () => { await api('/collections/' + encodeURIComponent(id) + '/restore', {}); await loadCols(); paintColBar(); });
  }
  function opts(vals, cur) { return `<option value="">Any</option>${vals.map((v) => `<option value="${esc(v)}" ${String(v) === String(cur) ? 'selected' : ''}>${esc(v)}</option>`).join('')}`; }
  function newDialog() {
    const clips = cfg.L().clips, uniq = (f) => [...new Set(clips.map(f).filter((v) => v != null && v !== ''))].sort();
    const dlg = KIT.dialog({ title: 'New smart collection', html: `<p class="muted small">It fills itself: every clip that fits all the boxes you fill in, now and later. Nothing on a drive is touched.</p>
      <div id="cn-msg" class="note" hidden role="status"></div>
      <label class="f">Name<input id="cn-name" maxlength="80" autocomplete="off" placeholder="Scene 12A, 4 stars and up"></label>
      <div class="sd-grid"><label class="f">Scene<input data-cf="scene" maxlength="40" autocomplete="off"></label><label class="f">Take<input data-cf="take" maxlength="40" autocomplete="off"></label>
        <label class="f">Camera<select data-cf="camera">${opts(uniq((c) => camLetter(c.camera) || c.camera))}</select></label>
        <label class="f">Shooting day<select data-cf="day">${opts(uniq((c) => c.day))}</select></label>
        <label class="f">Card<select data-cf="card">${opts(uniq((c) => c.card))}</select></label>
        <label class="f">Rating, at least<select data-cf="rating"><option value="">Any</option>${[1, 2, 3, 4, 5].map((n) => `<option value="${n}">${n} star${n > 1 ? 's' : ''}</option>`).join('')}</select></label>
        <label class="f">Label<select data-cf="label"><option value="">Any</option>${cfg.labels.map((x) => `<option value="${x}">${cfg.shown(x)}</option>`).join('')}</select></label>
        <label class="f">Sound<select data-cf="synced"><option value="">Any</option><option value="1">Synced</option><option value="0">Not synced</option></select></label></div>
      <div class="dlg-foot"><span class="why"></span><button type="button" class="btn" data-dlg-x2>Cancel</button><button type="button" class="btn pri" id="cn-go">Make collection</button></div>` });
    dlg.el.addEventListener('click', async (e) => {
      const b = e.target.closest('button'); if (!b) return;
      if (b.dataset.dlgX2 !== undefined) { dlg.close(); return; }
      if (b.id !== 'cn-go') return;
      const f = {}; $$('[data-cf]', dlg.el).forEach((x) => { const v = x.value.trim(); if (v === '') return; const k = x.dataset.cf; f[k] = k === 'rating' ? +v : k === 'synced' ? v === '1' : v; });
      const msg = $('#cn-msg', dlg.el);
      if (!Object.keys(f).length) return KIT.say(msg, 'Fill in at least one box first.', 'bad');
      const nm = $('#cn-name', dlg.el).value.trim() || Object.entries(f).map(([k, v]) => (k === 'synced' ? (v ? 'Synced' : 'Not synced') : k === 'rating' ? v + '+ stars' : k + ' ' + v)).join(', ');
      b.disabled = true;
      try { const r = await api('/collections', { name: nm, filter: f }); dlg.close(); await refreshCols(r && (r.id != null ? r.id : r.collection && r.collection.id)); toast(`Collection "${nm}" made.`, 3000); } catch (er) { b.disabled = false; KIT.say(msg, 'Not made: ' + er.message, 'bad'); }
    });
  }
  function perDialog() {
    const BY = [['scene', 'Scene', 'one for every scene number'], ['camera', 'Camera', 'one for every camera'], ['day', 'Shooting day', 'one for every day'], ['card', 'Card', 'one for every card'], ['object', 'Object', 'one for every object found in the clips (car, person, door ...)']];
    const dlg = KIT.dialog({ title: 'One collection per...', html: `<p class="muted small">Makes a smart collection for every value it finds. They keep filling themselves. You can delete any of them later.</p><div id="cp-msg" class="note" hidden role="status"></div>
      <div class="cp-list" role="radiogroup" aria-label="One collection per">${BY.map(([v, l, t], i) => `<label class="cp-it"><input type="radio" name="cp" value="${v}" ${i === 0 ? 'checked' : ''}><span><b>${l}</b><small>${t}</small></span></label>`).join('')}</div>
      <div class="dlg-foot"><span class="why"></span><button type="button" class="btn" data-dlg-x2>Cancel</button><button type="button" class="btn pri" id="cp-go">Make them</button></div>` });
    dlg.el.addEventListener('click', async (e) => {
      const b = e.target.closest('button'); if (!b) return;
      if (b.dataset.dlgX2 !== undefined) { dlg.close(); return; }
      if (b.id !== 'cp-go') return;
      const by = ($('input[name="cp"]:checked', dlg.el) || {}).value, before = new Set((st.cols || []).map((x) => String(x.id))); b.disabled = true;
      try {
        const r = await api('/collections/per', { by }); dlg.close(); await loadCols(); paintColBar();      // {created: [collection...], skipped: n}
        const ids = new Set(((r && r.created) || []).map((x) => String(x.id))), made = st.cols.filter((x) => (ids.size ? ids.has(String(x.id)) : !before.has(String(x.id))));
        if (!made.length) toast(`Nothing new: every ${by === 'day' ? 'shooting day' : by} has its collection already.`, 3500);
        else KIT.undo(`Made ${made.length} collection${made.length > 1 ? 's' : ''}, one per ${by === 'day' ? 'shooting day' : by}.`, async () => { for (const x of made) await api('/collections/' + encodeURIComponent(x.id) + '/hide', {}); await loadCols(); paintColBar(); });
      } catch (er) { b.disabled = false; KIT.say($('#cp-msg', dlg.el), 'Not made: ' + er.message, 'bad'); }
    });
  }
    return { st, loadCols, paintCols, paintColBar, collectionClips, pick, refreshCols, delCol, colById, newDialog, perDialog };
  }
  return { create, collections };
})();
