'use strict';
/* THE FILE BROWSER (feature/browser). One browser for every indexed drive and card (plugged in or not), every archived list and every copied card.
   Borrowed from the Assets app (its browse.js, nothing there was changed; see docs/BORROWED.md): the Finder-style layout (sidebar of places, toolbar, path bar, status bar), virtualised rows with
   inline disclosure triangles, history Back / Forward, scope of a search (this folder / this drive / everything), the filter bar (kind, extension, size, date), sort menu, column menu, type-to-select, multi-select,
   the preview pane (Quick Look / Get Info), the right-click menu, favourites. Added here (Assets has the List only): a Grid with thumbnails, and offline reading from the saved lists.
   WHAT IT IS: a wide RIGHT-SIDE DRAWER over the page (the ui/drawer.css family 'dwr', exactly as Assets opens Browse as a large right-side overlay over its Disks tab). Reason: the Drives tab stays where it is
   behind it, Esc / the scrim close it, focus returns to the button that opened it, and the page never moves.
   Reads only: /api/index/drives · /api/index/<drive>/archives · /api/index/browse · /api/index/find · /api/index/file · /api/browser/cards · /api/browser/card/<id>/files (docs/BROWSER-API.md). No drive is read from here.
   Look A: radius 0 (the plugged-in LED is the only circle), no one-sided stripe, dark + light from the app tokens, no native dialog, US spelling. */
(() => {
  const u = window.DITDrivesTab && DITDrivesTab.util;
  if (!u) return;                                                         /* drives-tab.js is needed for the shared helpers */
  const { when, files, ico, kindKey, KIND_WORD, F, res, fps, audio, dur, thumbOf, N, pd, mc } = u;
  const LS = 'dit-bw';
  const ST = (() => { try { return JSON.parse(localStorage.getItem(LS) || '{}') || {}; } catch (e) { return {}; } })();
  const keep = () => { try { localStorage.setItem(LS, JSON.stringify({ view: B.view, pv: B.pv, cols: [...B.cols], sort: B.sort, order: B.order, ftop: B.ftop, hid: B.hid, inc: B.inc, favs: B.favs })); } catch (e) { /* storage blocked */ } };
  const narrow = () => matchMedia('(max-width:899px)').matches;
  const ROWH = () => (narrow() ? 52 : 30), HEADH = 32;
  const TW = 148, TH = 142, GAP = 8, PAD = 12, PAGE = 300;
  const COLS = [
    { k: 'name', l: 'Name', s: 'name', lock: 1 }, { k: 'drive', l: 'Drive', s: 'drive', w: 110, flat: 1 }, { k: 'dir', l: 'Folder', s: 'path', w: 160, flat: 1 },
    { k: 'mtime', l: 'Date modified', s: 'mtime', w: 160, on: 1 }, { k: 'size', l: 'Size', s: 'size', w: 80, on: 1, num: 1 }, { k: 'kind', l: 'Kind', s: 'kind', w: 110, on: 1 },
    { k: 'codec', l: 'Codec', w: 130 }, { k: 'dur', l: 'Length', w: 80, num: 1 }, { k: 'res', l: 'Picture size', w: 110 }, { k: 'fps', l: 'Frame rate', w: 90, num: 1 }, { k: 'where', l: 'Where it is now', w: 220 },
  ];
  const KINDS = [['video', 'Video'], ['audio', 'Sound'], ['image', 'Pictures'], ['doc', 'Documents'], ['other', 'Other']];
  const KG = { video: 'video', audio: 'audio', image: 'image', doc: 'doc' };
  const emptyFlt = () => ({ kind: '', ext: '', smin: '', smax: '', from: '', to: '' });
  const B = {
    open: false, root: null, opener: null, drives: [], cards: [], arch: {}, cardData: {}, src: { t: 'all' }, path: '', hist: [], hi: -1, nodes: {}, expanded: new Set(), rows: [], sel: new Set(), cur: null, anchor: null,
    view: ST.view === 'grid' ? 'grid' : 'list', pv: ST.pv !== false, cols: new Set(ST.cols || COLS.filter((c) => c.on).map((c) => c.k)), sort: ST.sort || 'name', order: ST.order === 'desc' ? 'desc' : 'asc',
    ftop: ST.ftop !== false, hid: !!ST.hid, inc: ST.inc !== false, favs: Array.isArray(ST.favs) ? ST.favs : [], q: '', scope: 'folder', flt: emptyFlt(), results: null, fac: null, total: 0, busy: false, seq: 0, nav: 0,
    typed: { s: '', t: 0 }, menu: null, fp: false, pvOpen: false, side: false, probing: null, err: '',
    pol: {}, polRo: false, edit: null, bar: null,                          /* pol: what the server says per drive about creating a folder · edit: the inline name field · bar: the message / confirm line */
  };
  const flt = () => B.flt, filtersActive = () => !!(B.flt.kind || B.flt.ext || B.flt.smin || B.flt.smax || B.flt.from || B.flt.to);
  const flatMode = () => !!(B.q.trim() || filtersActive());

  /* ---------- data ---------- */
  async function get(path) { const r = await fetch('/api' + path); if (!r.ok) { const j = await r.json().catch(() => ({})); const e = new Error(j.error || r.statusText); e.status = r.status; throw e; } return r.json(); }
  const qs = (o) => { const p = new URLSearchParams(); Object.entries(o).forEach(([k, v]) => { if (v !== '' && v != null && v !== false) p.set(k, v === true ? '1' : v); }); return p.toString(); };
  const SID = (s) => (s.t === 'drive' ? 'd:' + s.key : s.t === 'archive' ? 'a:' + s.id : s.t === 'card' ? 'c:' + s.id : 'all');
  const driveOf = (key) => B.drives.find((d) => d.key === key) || null;
  const archOf = (s) => (B.arch[s.key] || []).find((a) => String(a.id) === String(s.id)) || null;
  const cardOf = (id) => B.cards.find((c) => String(c.job_id) === String(id)) || null;
  function srcName(s) {
    if (s.t === 'drive') return (driveOf(s.key) || {}).name || 'Drive';
    if (s.t === 'archive') { const a = archOf(s); return ((driveOf(s.key) || {}).name || 'Drive') + ' · ' + (a ? a.project || a.label : 'archive'); }
    if (s.t === 'card') return (cardOf(s.id) || {}).name || 'Copied card';
    return 'All drives and cards';
  }
  const srcOfRow = (r) => (r.job_id != null && r.drive_key == null ? { t: 'card', id: String(r.job_id) } : r.archived ? { t: 'archive', key: r.drive_key, id: String(r.archive_id) } : { t: 'drive', key: r.drive_key });
  const ekey = (e) => SID(e.src) + '|' + e.path;
  const extOf = (n) => (String(n).includes('.') ? String(n).split('.').pop().toLowerCase() : '');
  const kindGroup = (name) => KG[u.KOF[extOf(name)]] || 'other';
  const hiddenName = (n) => String(n).startsWith('.');

  async function loadLists() {
    const [d, c] = await Promise.all([get('/index/drives?show=live').catch(() => ({ drives: [] })), get('/browser/cards').catch(() => ({ cards: [] }))]);
    B.drives = d.drives || []; B.cards = c.cards || []; B.notCopied = c.not_copied || [];
    await Promise.all(B.drives.map(async (x) => { try { const a = await get('/index/' + encodeURIComponent(x.key) + '/archives'); B.arch[x.key] = Array.isArray(a) ? a : a.archives || []; } catch (e) { B.arch[x.key] = []; } }));
  }
  async function loadPolicy() {                                           /* the server decides which drive may take a folder; it re-checks every rule again on the write itself */
    try { const j = await get('/fs/mkdir-policy'); B.pol = j.drives || {}; B.polRo = !!j.read_only; } catch (e) { /* keeps the last answer; the write is still checked by the server */ }
    if (B.open) paintToolbar();
  }
  async function loadCard(id) {
    if (B.cardData[id]) return B.cardData[id];
    const j = await get('/browser/card/' + encodeURIComponent(id) + '/files');
    const rows = (j.files || []).map((f) => ({ ...f, is_dir: false, src: { t: 'card', id: String(id) } }));
    return (B.cardData[id] = { card: j.card, rows, capped: j.capped });
  }
  function level(rows, path, src) {                                       /* one folder level out of a flat list of paths */
    const pre = path ? path + '/' : '', dirs = new Map(), fl = [];
    rows.forEach((r) => {
      if (!r.path.startsWith(pre)) return;
      const rest = r.path.slice(pre.length), i = rest.indexOf('/');
      if (i < 0) fl.push(r); else { const n = rest.slice(0, i), d = dirs.get(n) || { is_dir: true, name: n, path: pre + n, files: 0, bytes: 0, src }; d.files++; d.bytes += r.size || 0; dirs.set(n, d); }
    });
    return [...dirs.values(), ...fl];
  }
  async function fetchNode(s, path) {
    if (s.t === 'all') {
      return { entries: [...B.drives.map((d) => ({ is_dir: true, root: { t: 'drive', key: d.key }, name: d.name, path: 'd:' + d.key, files: d.files, bytes: 0, src: s, attached: d.attached, kindLabel: u.kindOf(d), last: d.last })),
        ...B.cards.map((c) => ({ is_dir: true, root: { t: 'card', id: String(c.job_id) }, name: c.name, path: 'c:' + c.job_id, files: c.total_files, bytes: c.total_bytes, src: s, attached: false, kindLabel: 'copied card', day: c.day_n, date: c.day_date, project: c.project }))] };
    }
    if (s.t === 'card') { const cd = await loadCard(s.id); return { entries: level(cd.rows, path, s), truncated: false }; }
    const j = await get('/index/browse?' + qs({ drive: s.key, path, archive: s.t === 'archive' ? s.id : '' }));
    const pre = path ? path + '/' : '';
    const d = driveOf(s.key);
    const entries = [...(j.folders || []).map((f) => ({ is_dir: true, name: f.name, path: pre + f.name, files: f.files, bytes: f.bytes, mtime: f.mtime, user_created: !!f.user_created, src: s })), ...(j.files || []).map((x) => ({ ...x, is_dir: false, path: x.path || pre + x.name, src: s }))];
    return { entries, truncated: (j.folders || []).length >= 500 || (j.files || []).length >= 500, archive: j.archive || null, attached: d ? !!d.attached : null };
  }
  async function loadNode(s, path) {
    const k = SID(s) + '|' + path;
    let n = B.nodes[k];
    if (n && (n.entries || n.busy)) return n;
    n = B.nodes[k] = { entries: null, busy: true };
    try { Object.assign(n, await fetchNode(s, path), { err: '' }); } catch (e) { n.err = e.message || 'The list did not load'; n.entries = []; }
    n.busy = false;
    return n;
  }

  /* ---------- sorting, rows ---------- */
  function cmpFn() {
    const sg = B.order === 'desc' ? -1 : 1, key = B.sort;
    const val = (e) => {
      switch (key) {
        case 'name': return e.name.toLowerCase();
        case 'mtime': return e.mtime || 0;
        case 'size': return e.is_dir ? (e.bytes || 0) : (e.size || 0);
        case 'kind': return e.is_dir ? '' : kindGroup(e.name) + extOf(e.name);
        case 'path': return (e.path || '').toLowerCase();
        case 'drive': return (e.drive || '').toLowerCase();
        default: return e.name.toLowerCase();
      }
    };
    return (a, b) => {
      if (B.ftop && !!a.is_dir !== !!b.is_dir) return a.is_dir ? -1 : 1;
      const x = val(a), y = val(b), r = typeof x === 'number' && typeof y === 'number' ? x - y : String(x).localeCompare(String(y), undefined, { numeric: true, sensitivity: 'base' });
      return r * sg || a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: 'base' });
    };
  }
  const visibleEntries = (s, path) => { const n = B.nodes[SID(s) + '|' + path]; if (!n || !n.entries) return null; return n.entries.filter((e) => B.hid || !hiddenName(e.name)).sort(cmpFn()); };
  function buildRows() {
    const rows = [];
    if (flatMode()) {
      if (B.results) { rows.push(...B.results.map((e) => ({ e, depth: 0 }))); if (B.results.length < B.total) rows.push({ more: 'res', depth: 0 }); }
      if (B.busy) rows.push({ loading: true, depth: 0 });
      else if (B.results && !B.results.length) rows.push({ empty: B.err ? B.err : 'Nothing matches.', depth: 0 });
      return (B.rows = rows);
    }
    const walk = (s, p, depth) => {
      const list = visibleEntries(s, p), n = B.nodes[SID(s) + '|' + p];
      if (!list) { rows.push({ loading: true, depth }); return; }
      const mkRow = B.edit && B.edit.mode === 'new' && depth === 0 && s === B.src && p === B.path;
      if (mkRow) rows.push({ edit: B.edit, depth });                       /* the new folder's name field sits first in the list */
      list.forEach((e) => { rows.push({ e, depth }); if (e.is_dir && !e.root && B.view === 'list' && B.expanded.has(ekey(e))) walk(s, e.path, depth + 1); });
      if (n.err) rows.push({ err: n.err, depth }); else if (!list.length && !mkRow) rows.push({ empty: p ? 'This folder is empty.' : 'Nothing here.', depth }); else if (n.truncated) rows.push({ note: 'Showing the first 500 folders and 500 files. Search or filter to reach the rest.', depth });
    };
    walk(B.src, B.path, 0);
    return (B.rows = rows);
  }
  const entryIdx = () => { const out = []; B.rows.forEach((r, i) => { if (r.e) out.push(i); }); return out; };
  const nodeOf = (s, p) => B.nodes[SID(s) + '|' + p];
  function findEntry(k) { const r = B.rows.find((x) => x.e && ekey(x.e) === k); return r ? r.e : null; }

  /* ---------- search and filters (flat mode) ---------- */
  function params(more) {
    const s = B.src, sc = s.t === 'all' ? 'all' : B.scope;
    const p = { q: B.q.trim(), kind: B.flt.kind, ext: B.flt.ext, min_size: B.flt.smin ? Math.round(+B.flt.smin * 1e6) : '', max_size: B.flt.smax ? Math.round(+B.flt.smax * 1e6) : '', from: B.flt.from, to: B.flt.to,
      sort: B.sort, order: B.order, limit: PAGE, offset: more ? B.results.length : 0 };
    if (sc !== 'all') { if (s.t === 'archive') p.archive = s.id; else p.drive = s.key; if (sc === 'folder') p.path = B.path; } else if (B.inc) p.include_archives = true;
    return p;
  }
  function localFind(s, more) {                                           /* a copied card is searched in the page: its list is already here */
    const cd = B.cardData[s.id]; if (!cd) return { total: 0, rows: [], fac: { kind: [], ext: [] } };
    const f = B.flt, q = B.q.trim().toLowerCase().split(/\s+/).filter(Boolean), pre = B.scope === 'folder' && B.path ? B.path + '/' : '';
    const sm = f.smin ? +f.smin * 1e6 : null, sx = f.smax ? +f.smax * 1e6 : null, t0 = f.from ? new Date(f.from + 'T00:00:00').getTime() / 1000 : null, t1 = f.to ? new Date(f.to + 'T23:59:59').getTime() / 1000 : null;
    let rows = cd.rows.filter((r) => r.path.startsWith(pre) && (B.hid || !hiddenName(r.name)) && q.every((t) => r.path.toLowerCase().includes(t)) && (sm == null || r.size >= sm) && (sx == null || r.size <= sx) && (t0 == null || (r.mtime || 0) >= t0) && (t1 == null || (r.mtime || 0) <= t1));
    const bk = {}, be = {};
    rows.forEach((r) => { const k = kindGroup(r.name), e = extOf(r.name); if (!f.ext || e === f.ext) bk[k] = (bk[k] || 0) + 1; if ((!f.kind || k === f.kind) && e) be[e] = (be[e] || 0) + 1; });
    if (f.kind) rows = rows.filter((r) => kindGroup(r.name) === f.kind);
    if (f.ext) rows = rows.filter((r) => extOf(r.name) === f.ext);
    rows = rows.map((r) => ({ ...r, drive: srcName(s), dir: r.path.split('/').slice(0, -1).join('/') })).sort(cmpFn());
    return { total: rows.length, rows: rows.slice(0, more ? B.results.length + PAGE : PAGE), fac: { kind: Object.entries(bk).map(([value, count]) => ({ value, count })), ext: Object.entries(be).map(([value, count]) => ({ value, count })).sort((a, b) => b.count - a.count).slice(0, 16) } };
  }
  async function loadResults(more) {
    const my = ++B.seq;
    if (!more) { B.results = null; B.err = ''; }
    B.busy = true; paintRows(); paintCrumbs(); paintStatus();
    try {
      if (B.src.t === 'card' && B.scope !== 'all') { await loadCard(B.src.id); const r = localFind(B.src, more); if (my !== B.seq) return; B.results = r.rows; B.total = r.total; B.fac = r.fac; }
      else {
        const r = await get('/index/find?' + qs(params(more)));
        if (my !== B.seq) return;
        const rows = r.rows.map((x) => ({ ...x, is_dir: false, src: srcOfRow(x), dir: String(x.path).split('/').slice(0, -1).join('/') }));
        B.results = more ? B.results.concat(rows) : rows; B.total = r.total; B.fac = r.facets; B.capped = r.capped;
      }
    } catch (e) { if (my !== B.seq) return; B.results = []; B.total = 0; B.err = e.message || 'The search did not run'; }
    B.busy = false;
    paintAll(true);
  }
  async function needFacets() {                                           /* the filter panel shows what choosing a chip would give, also before anything is filtered */
    if (B.fac) return;
    try {
      if (B.src.t === 'card' && B.scope !== 'all') { await loadCard(B.src.id); B.fac = localFind(B.src, false).fac; }
      else B.fac = (await get('/index/find?' + qs({ ...params(false), limit: 1 }))).facets;
    } catch (e) { B.fac = { kind: [], ext: [] }; }
    paintFilter();
  }
  const changed = () => { clearSel(); B.fac = null; if (flatMode()) loadResults(false); else { B.results = null; B.seq++; B.busy = false; paintAll(); } if (B.fp) needFacets(); };

  /* ---------- navigation ---------- */
  function clearSel() { B.sel = new Set(); B.cur = null; B.anchor = null; B.pvOpen = false; }
  async function go(s, path, push, opt) {
    const my = ++B.nav;
    if (B.edit && B.edit.busy) { /* a write is in flight: it finishes on its own */ } else { B.edit = null; }
    B.bar = null;
    if (s.t === 'drive') loadPolicy();                                    /* plugged in or not can change between two folders */
    B.src = s; B.path = path || ''; B.q = ''; B.flt = emptyFlt(); B.results = null; B.fac = null; B.busy = false; B.err = ''; B.scope = s.t === 'all' ? 'all' : 'folder'; B.seq++; clearSel(); B.fp = false;
    if (push !== false) { B.hist = B.hist.slice(0, B.hi + 1); B.hist.push({ s, p: B.path }); B.hi = B.hist.length - 1; }
    paintAll();
    await loadNode(s, B.path);
    if (my !== B.nav) return;
    paintAll();
    if (opt && opt.select) { const e = B.rows.map((r) => r.e).find((x) => x && x.name === opt.select); if (e) { selectOnly(e); ensureVisible(B.rows.findIndex((r) => r.e === e)); } }
  }
  const histGo = (i) => { if (i < 0 || i >= B.hist.length) return; B.hi = i; const h = B.hist[i]; go(h.s, h.p, false); };
  const parentOf = () => (B.path ? B.path.split('/').slice(0, -1).join('/') : null);
  function up() { if (B.src.t === 'all') return; const p = parentOf(); if (p != null) go(B.src, p, true); else go({ t: 'all' }, '', true); }
  async function enter(e) {
    if (!e) return;
    if (e.root) return go(e.root, '', true);
    if (e.is_dir) return go(e.src, e.path, true);
    showPv(true);
  }
  async function toFile(e) {                                              /* from a search hit: open its folder with the file selected */
    const dir = e.path.split('/').slice(0, -1).join('/');
    await go(e.src, dir, true, { select: e.name });
  }
  async function expandRow(e, on) {
    const k = ekey(e);
    if (on) { B.expanded.add(k); paintAll(true); await loadNode(e.src, e.path); } else B.expanded.delete(k);
    paintAll(true);
  }

  /* ---------- selection ---------- */
  function selectOnly(e) { const k = ekey(e); B.sel = new Set([k]); B.cur = k; B.anchor = k; afterSel(); }
  function afterSel() { paintSel(); paintStatus(); paintPv(); paintToolbar(); }
  function paintSel() {                                                   /* the rows in view are NOT rebuilt on a click: a double click needs the same element under the pointer both times */
    const lb = $b('#bw-lb'), sc = $b('#bw-ls'); if (!lb) return;
    lb.querySelectorAll('[data-i]').forEach((n) => { const r = B.rows[+n.dataset.i], k = r && r.e && ekey(r.e), on = !!k && B.sel.has(k); n.classList.toggle('sel', on); n.classList.toggle('cur', !!k && B.cur === k); n.setAttribute('aria-selected', String(on)); });
    const ci = B.cur ? B.rows.findIndex((r) => r.e && ekey(r.e) === B.cur) : -1;
    if (ci >= 0) sc.setAttribute('aria-activedescendant', 'bw-r' + ci); else sc.removeAttribute('aria-activedescendant');
  }
  function rowClick(e, ev) {
    const k = ekey(e);
    if (ev.metaKey || ev.ctrlKey) { const s = new Set(B.sel); if (s.has(k)) s.delete(k); else s.add(k); B.sel = s; B.cur = k; B.anchor = k; return afterSel(); }
    if (ev.shiftKey && B.anchor) { const ks = B.rows.filter((r) => r.e).map((r) => ekey(r.e)), a = ks.indexOf(B.anchor), b = ks.indexOf(k); if (a >= 0 && b >= 0) { B.sel = new Set(ks.slice(Math.min(a, b), Math.max(a, b) + 1)); B.cur = k; return afterSel(); } }
    selectOnly(e);
  }
  const selected = () => [...B.sel].map(findEntry).filter(Boolean);
  const curEntry = () => (B.cur ? findEntry(B.cur) : null);

  /* ---------- icons and cells ---------- */
  const SYM_LED = (on) => `<i class="dot"${on ? ' data-on="1"' : ''} aria-hidden="true"></i>`;
  function pic(e, big) {
    const k = e.is_dir ? 'folder' : kindKey(e), t = thumbOf(e);
    if (big) return t ? `<img class="bw-big" alt="" src="${esc(t)}">` : ico(k).replace('class="dx-ic', 'class="bw-bigic dx-ic');
    return t ? `<img class="dx-th" alt="" loading="lazy" src="${esc(t)}">` : e.icon && e.icon.url && !e.is_dir ? `<img class="dx-ti" alt="" loading="lazy" src="${esc(e.icon.url)}">` : ico(k);
  }
  const kindWord = (e) => (e.is_dir ? (e.root ? (e.kindLabel || 'drive') : 'Folder') : ((KIND_WORD[kindKey(e)] || 'File') + (extOf(e.name) ? ' · ' + extOf(e.name) : '')));
  const sizeOf = (e) => (e.is_dir ? (e.bytes ? fb(e.bytes) : '') : (e.size != null ? fb(e.size) : ''));
  function cell(c, e) {
    const f = F(e);
    switch (c.k) {
      case 'mtime': return e.mtime ? when(e.mtime, 1) : '';
      case 'size': return sizeOf(e);
      case 'kind': return e.is_dir ? (e.root ? (e.kindLabel || 'drive') : files(e.files || 0)) : kindWord(e);
      case 'codec': return f.codec || '';
      case 'dur': return f.duration != null && f.duration !== '' ? dur(f.duration) : '';
      case 'res': return res(e);
      case 'fps': return fps(e).replace(' fps', '');
      case 'drive': return e.drive || srcName(e.src);
      case 'dir': return e.dir != null ? '/' + e.dir : '';
      case 'where': return e.where_now && e.where_now.text ? e.where_now.text : '';
      default: return '';
    }
  }
  const visCols = () => {
    if (narrow()) return COLS.filter((c) => c.lock);
    let cs = COLS.filter((c) => c.lock || (c.flat ? flatMode() : B.cols.has(c.k)));
    const w = (B.root && B.root.querySelector('#bw-ls') ? B.root.querySelector('#bw-ls').clientWidth : 0) || 9999, tot = (a) => a.reduce((s, c) => s + effW(c), 0);
    while (!crCustom() && cs.length > 2 && tot(cs) > w - 2) {             /* what does not fit is left out, lowest priority first: the list never scrolls sideways (unless the person set widths: then it scrolls) */
      const drop = cs.filter((c) => !c.lock).sort((a, b) => PRI.indexOf(b.k) - PRI.indexOf(a.k))[0];
      cs = cs.filter((c) => c !== drop);
    }
    return cs;
  };
  const PRI = ['size', 'dir', 'drive', 'mtime', 'kind', 'codec', 'res', 'dur', 'fps', 'where'];
  /* widths the person set (colresize.js keeps them per user per Mac); none set = the defaults above */
  const crSaved = () => (window.DITColResize && window.DITColResize.saved('browser')) || null;
  const crCustom = () => { const s = crSaved(); return !!(s && Object.keys(s).length); };
  const crW = (c) => { const s = crSaved(); return s && s[c.k] > 0 ? s[c.k] : 0; };
  const effW = (c) => crW(c) || (c.lock ? 240 : c.w);
  const colW = (c) => (crW(c) ? crW(c) + 'px' : c.lock ? 'minmax(240px,1fr)' : c.w + 'px');

  /* ---------- painting ---------- */
  const $b = (s) => B.root.querySelector(s);
  function paintAll(keepScroll) {
    paintTitle(); paintSide(); paintToolbar(); paintCrumbs(); paintFilter(); paintRows(keepScroll); paintStatus(); paintPv(); paintBar();
    if (B.open && !B.root.contains(document.activeElement)) focusList();      /* a repainted button must not drop the focus out of the dialog */
  }
  function paintTitle() { const t = $b('#bw-h'); if (t) t.textContent = B.src.t === 'all' ? 'Browse' : srcName(B.src) + (B.path ? ' / ' + B.path.split('/').pop() : ''); }
  function sideItem(s, label, sub, on, extra, depth) {
    return `<button type="button" class="bw-si${on ? ' on' : ''}" data-bw="src" data-s="${esc(JSON.stringify(s))}" style="--d:${depth || 0}"${on ? ' aria-current="true"' : ''}>${extra || ''}<span class="bw-sn"><b>${esc(label)}</b><small>${esc(sub || '')}</small></span></button>`;
  }
  function paintSide() {
    const el = $b('#bw-side'); if (!el) return;
    const cur = SID(B.src), h = [];
    h.push(sideItem({ t: 'all' }, 'All drives and cards', B.drives.length + ' lists · ' + B.cards.length + ' copied cards', cur === 'all' && !B.path, '<svg class="dx-ic folder" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path d="M3 6h6l2 2h10v11H3z"/></svg>'));
    if (B.favs.length) {
      h.push('<h3 class="bw-sh">Pinned folders</h3>');
      B.favs.forEach((f, i) => h.push(`<span class="bw-fv"><button type="button" class="bw-si" data-bw="fav" data-i="${i}" title="${esc(srcNameOf(f.s) + ' / ' + f.p)}">${ico('folder')}<span class="bw-sn"><b>${esc(f.p.split('/').pop())}</b><small>${esc(srcNameOf(f.s))}</small></span></button><button type="button" class="bw-x" data-bw="unfav" data-i="${i}" aria-label="Unpin ${esc(f.p.split('/').pop())}">&times;</button></span>`));
    }
    h.push('<h3 class="bw-sh">Drives and cards</h3>');
    if (!B.drives.length) h.push('<p class="bw-sm">No drive or card is indexed yet.</p>');
    B.drives.forEach((d) => {
      const s = { t: 'drive', key: d.key }, on = cur === SID(s) && SID(B.src) !== 'all';
      h.push(sideItem(s, d.name, (d.attached ? 'Plugged in' : 'Not plugged in') + ' · ' + files(d.files), on, `<span class="bw-led">${SYM_LED(d.attached)}</span>`));
      (B.arch[d.key] || []).forEach((a) => { const as = { t: 'archive', key: d.key, id: String(a.id) }; h.push(sideItem(as, a.project || a.label, 'Archived list · ' + files(a.files), cur === SID(as), '<span class="bw-led"></span>', 1)); });
    });
    h.push('<h3 class="bw-sh">Copied cards</h3>');
    if (!B.cards.length) h.push('<p class="bw-sm">No card has been copied yet.</p>');
    B.cards.forEach((c) => { const s = { t: 'card', id: String(c.job_id) }; h.push(sideItem(s, c.name, [c.project, c.day_n ? 'Day ' + c.day_n : '', files(c.total_files)].filter(Boolean).join(' · '), cur === SID(s), ico('video').replace('class="dx-ic', 'class="dx-ic'))); });
    if ((B.notCopied || []).length) {                                                /* a card that is NOT copied (waiting for a backup drive, not started, copying, failed) shows its true state here, never under "Copied cards" */
      h.push('<h3 class="bw-sh" data-bw-notcopied>Not copied yet</h3>');
      B.notCopied.forEach((c) => h.push(`<div class="bw-si" style="--d:0" data-bw-nc="${esc(String(c.job_id))}"><span class="bw-sn"><b>${esc(c.name)}</b><small>${esc([c.project, c.status].filter(Boolean).join(' · '))}</small></span></div>`));
    }
    const ae = document.activeElement, fk = ae && el.contains(ae) ? ae.dataset.s || ae.dataset.i : null;
    el.innerHTML = h.join('');
    if (fk != null) { const n = [...el.querySelectorAll('button')].find((b) => (b.dataset.s || b.dataset.i) === fk); if (n) n.focus({ preventScroll: true }); }
  }
  const srcNameOf = (s) => srcName(s);
  function paintToolbar() {
    const r = B.root;
    r.querySelector('[data-bw="back"]').disabled = B.hi <= 0;
    r.querySelector('[data-bw="fwd"]').disabled = B.hi >= B.hist.length - 1;
    r.querySelector('[data-bw="up"]').disabled = B.src.t === 'all';
    r.querySelectorAll('[data-bw="view"]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.v === B.view)));
    r.querySelectorAll('[data-bw="scope"]').forEach((b) => { b.setAttribute('aria-pressed', String((B.src.t === 'all' ? 'all' : B.scope) === b.dataset.s)); b.disabled = B.src.t === 'all' && b.dataset.s !== 'all'; });
    const fb_ = r.querySelector('[data-bw="filter"]'); fb_.setAttribute('aria-pressed', String(B.fp)); fb_.setAttribute('aria-expanded', String(B.fp)); fb_.textContent = filtersActive() ? 'Filter ·' : 'Filter';
    r.querySelector('[data-bw="info"]').setAttribute('aria-pressed', String(B.pv));
    const mk = r.querySelector('[data-bw="mk"]'), why = mkWhy(), mw = r.querySelector('#bw-mkwhy');
    mk.disabled = !!why; mk.title = why || 'New folder (Shift+Cmd+N)'; mw.hidden = !why; mw.textContent = why;
    const q = r.querySelector('#bw-q'); if (document.activeElement !== q && q.value !== B.q) q.value = B.q;
    const star = r.querySelector('[data-bw="pin"]'); const cd = curEntry(); star.disabled = !(cd && cd.is_dir && !cd.root) && !(B.path); star.setAttribute('aria-pressed', String(isFav(...pinTarget())));
  }
  const pinTarget = () => { const cd = curEntry(); return cd && cd.is_dir && !cd.root ? [cd.src, cd.path] : [B.src, B.path]; };
  const isFav = (s, p) => !!p && B.favs.some((f) => SID(f.s) === SID(s) && f.p === p);
  function paintCrumbs() {
    const el = $b('#bw-cr'); if (!el) return;
    let h = '';
    if (flatMode()) {
      const bits = [];
      if (B.q.trim()) bits.push(`“${esc(B.q.trim())}”`);
      if (B.flt.kind) bits.push(`<button type="button" class="bw-ch" data-bw="unflt" data-k="kind" aria-label="Remove filter ${esc(kindLbl(B.flt.kind))}">${esc(kindLbl(B.flt.kind))} &times;</button>`);
      if (B.flt.ext) bits.push(`<button type="button" class="bw-ch" data-bw="unflt" data-k="ext" aria-label="Remove filter .${esc(B.flt.ext)}">.${esc(B.flt.ext)} &times;</button>`);
      if (B.flt.smin || B.flt.smax) bits.push(`<button type="button" class="bw-ch" data-bw="unflt" data-k="size" aria-label="Remove size filter">Size ${esc(B.flt.smin || '0')} to ${esc(B.flt.smax || 'any')} MB &times;</button>`);
      if (B.flt.from || B.flt.to) bits.push(`<button type="button" class="bw-ch" data-bw="unflt" data-k="date" aria-label="Remove date filter">${esc(B.flt.from || 'any')} to ${esc(B.flt.to || 'any')} &times;</button>`);
      const scope = B.src.t === 'all' || B.scope === 'all' ? 'all drives' : B.scope === 'drive' ? srcName(B.src) : srcName(B.src) + (B.path ? ' / ' + B.path : '');
      h = `<span class="bw-cn">${B.busy && !B.results ? 'Searching' : '<b>' + N(B.total) + '</b> ' + (B.total === 1 ? 'file' : 'files')} in ${esc(scope)}</span>${bits.join('')}<button type="button" class="bw-ch bw-clr" data-bw="clearflt">Show the folder again</button>`;
    } else if (B.src.t === 'all') h = '<span class="bw-cn">Every indexed drive and every copied card. Pick one, or search above to look in all of them.</span>';
    else {
      const parts = B.path ? B.path.split('/') : [];
      h = `<button type="button" class="bw-cb" data-bw="crumb" data-p="">${esc(srcName(B.src))}</button>` + parts.map((s, i) => `<span class="bw-cs" aria-hidden="true">/</span><button type="button" class="bw-cb" data-bw="crumb" data-p="${esc(parts.slice(0, i + 1).join('/'))}"${i === parts.length - 1 ? ' aria-current="true"' : ''}>${esc(s)}</button>`).join('');
    }
    el.innerHTML = h;
    const nt = $b('#bw-note');
    const d = B.src.t === 'all' ? null : driveOf(B.src.key), a = B.src.t === 'archive' ? archOf(B.src) : null;
    let t = '';
    if (B.src.t === 'card') t = 'Copied card · read from the saved copy record, the card is not needed';
    else if (a) t = 'Archived list · read only' + (a.to ? ' · as it was ' + (pd(a.to) ? pd(a.to).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' }) : '') : '');
    else if (d) t = d.attached ? 'Plugged in' : 'Not plugged in · saved list' + (d.last ? ' from ' + when(d.last.finished, 1) : '');
    nt.innerHTML = d ? SYM_LED(d.attached && !a) + esc(t) : esc(t);
    nt.hidden = !t;
  }
  const kindLbl = (k) => (KINDS.find((x) => x[0] === k) || [k, k])[1];
  function paintStatus() {
    const el = $b('#bw-st'); if (!el) return;
    const ents = B.rows.filter((r) => r.e).length, sel = selected();
    let t;
    if (B.busy && !B.results && flatMode()) t = 'Searching';
    else if (sel.length) t = `${N(sel.length)} of ${N(ents)} selected · ${fb(sel.reduce((a, e) => a + (e.is_dir ? (e.bytes || 0) : (e.size || 0)), 0))}`;
    else t = `${N(ents)} ${ents === 1 ? 'item' : 'items'}` + (flatMode() && B.total > ents ? ' of ' + N(B.total) : '') + (B.capped ? ' · the list was cut at 400,000 files' : '');
    el.textContent = t;
  }
  /* ---- the list and the grid (virtual: only the rows in view exist) ---- */
  function paintRows(keepScroll) {
    const sc = $b('#bw-ls'); if (!sc) return;
    buildRows();
    const grid = B.view === 'grid', lb = $b('#bw-lb'), lh = $b('#bw-lh');
    sc.classList.toggle('grid', grid); lh.hidden = grid;
    const cs = visCols();
    if (!grid) {
      const tpl = cs.map(colW).join(' '), minw = cs.reduce((a, c) => a + effW(c), 0);
      sc.style.setProperty('--cols', tpl); lb.style.minWidth = lh.style.minWidth = minw + 'px';
      const sig = cs.map((c) => c.k).join() + B.sort + B.order;
      if (lh.dataset.sig !== sig) {
        lh.dataset.sig = sig;
        lh.innerHTML = cs.map((c) => { const s = c.s && (!flatMode() || ['name', 'mtime', 'size', 'kind', 'drive', 'path'].includes(c.s)), on = s && B.sort === c.s; return s ? `<button type="button" class="bw-ch2${c.num ? ' num' : ''}" data-bw="sort" data-s="${c.s}" role="columnheader" aria-sort="${on ? (B.order === 'asc' ? 'ascending' : 'descending') : 'none'}">${esc(c.l)}${on ? `<em aria-hidden="true">${B.order === 'asc' ? '↑' : '↓'}</em>` : ''}</button>` : `<div class="bw-ch2${c.num ? ' num' : ''}" role="columnheader">${esc(c.l)}</div>`; }).join('');
      }
      if (window.DITColResize) window.DITColResize.grid(lh, { id: 'browser', cols: cs.map((c) => ({ k: c.k, l: c.l, min: c.lock ? 120 : 48 })), change: () => { if (B.open) paintRows(true); } });
      lb.style.height = B.rows.length * ROWH() + 'px';
    } else {
      const w = sc.clientWidth - 2 * PAD, cols = Math.max(1, Math.floor((w + GAP) / (TW + GAP)));
      B.gtw = Math.floor((w - GAP * (cols - 1)) / cols);                  /* the tiles share the width: no empty strip on the right */
      B.gcols = cols; lb.style.minWidth = ''; lb.style.height = Math.ceil(B.rows.length / cols) * (TH + GAP) + PAD + 'px';
    }
    const st = sc.scrollTop, vh = sc.clientHeight;
    let html = '';
    if (!grid) {
      const rh = ROWH(), a = Math.max(0, Math.floor(st / rh) - 6), z = Math.min(B.rows.length, Math.ceil((st + vh) / rh) + 6);
      for (let i = a; i < z; i++) html += rowHtml(B.rows[i], i, cs, rh);
    } else {
      const cols = B.gcols, ch = TH + GAP, a = Math.max(0, Math.floor(st / ch) - 1) * cols, z = Math.min(B.rows.length, (Math.ceil((st + vh) / ch) + 1) * cols);
      for (let i = a; i < z; i++) html += tileHtml(B.rows[i], i, cols);
    }
    const oe = lb.querySelector('.bw-ed'), hadFocus = !!oe && document.activeElement === oe, ss = hadFocus ? [oe.selectionStart, oe.selectionEnd] : null;
    lb.innerHTML = html;
    if (hadFocus) { const ne = lb.querySelector('.bw-ed'); if (ne) { ne.focus({ preventScroll: true }); try { ne.setSelectionRange(ss[0], ss[1]); } catch (x) { /* not selectable */ } } }   /* a scroll repaint must not take the typing away */
    sc.setAttribute('role', grid ? 'listbox' : 'treegrid'); sc.setAttribute('aria-multiselectable', 'true'); lb.setAttribute('aria-rowcount', B.rows.length);
    const cr = B.cur && B.rows.findIndex((r) => r.e && ekey(r.e) === B.cur); if (cr >= 0) sc.setAttribute('aria-activedescendant', 'bw-r' + cr); else sc.removeAttribute('aria-activedescendant');
  }
  const starHtml = (e) => (e.is_dir && !e.root && e.path ? `<button type="button" class="bw-st${isFav(e.src, e.path) ? ' on' : ''}" data-bw="star" tabindex="-1" aria-label="${isFav(e.src, e.path) ? 'Unpin' : 'Pin'} ${esc(e.name)}" aria-pressed="${isFav(e.src, e.path)}">★</button>` : '');
  function rowHtml(r, i, cs, rh) {
    const top = `style="top:${i * rh}px;height:${rh}px"`, pad = (d) => 36 + d * 18;
    if (r.loading) return `<div class="bw-r bw-l" role="row" ${top}><div class="bw-c" style="padding-left:${pad(r.depth)}px"><span class="bw-spin" aria-hidden="true"></span>Loading…</div></div>`;
    if (r.err) return `<div class="bw-r bw-l" role="row" ${top}><div class="bw-c bad" style="padding-left:${pad(r.depth)}px">${esc(r.err)} <button type="button" class="bw-ch" data-bw="retry">Try again</button></div></div>`;
    if (r.empty) return `<div class="bw-r bw-l" role="row" ${top}><div class="bw-c" style="padding-left:${pad(r.depth)}px">${esc(r.empty)}</div></div>`;
    if (r.note) return `<div class="bw-r bw-l" role="row" ${top}><div class="bw-c" style="padding-left:${pad(r.depth)}px">${esc(r.note)}</div></div>`;
    if (r.more) return `<div class="bw-r bw-l" role="row" ${top}><div class="bw-c" style="padding-left:${pad(r.depth)}px"><button type="button" class="bw-ch" data-bw="more">Show more (${N(B.results.length)} of ${N(B.total)})</button></div></div>`;
    if (r.edit) return `<div class="bw-r sel cur" id="bw-r${i}" role="row" ${top} data-i="${i}" aria-selected="true">${cs.map((c) => (c.k === 'name' ? `<div class="bw-c bw-n" role="gridcell" style="padding-left:${8 + r.depth * 18}px"><span class="bw-dc"></span>${ico('folder')}${edInput()}</div>` : '<div class="bw-c" role="gridcell"></div>')).join('')}</div>`;
    const e = r.e, k = ekey(e), sel = B.sel.has(k), open = e.is_dir && !e.root && B.expanded.has(k), f = F(e);
    const renaming = !!(B.edit && B.edit.mode === 'rename' && B.edit.key === k);
    const sub = narrow() ? `<small>${esc([kindWord(e), e.is_dir ? '' : sizeOf(e), e.mtime ? when(e.mtime) : '', e.is_dir ? files(e.files || 0) : ''].filter(Boolean).join(' · '))}</small>` : '';
    const cells = cs.map((c) => {
      if (c.k === 'name') return `<div class="bw-c bw-n" role="gridcell" style="padding-left:${8 + r.depth * 18}px">${e.is_dir && !e.root && !flatMode() ? `<span class="bw-dc${open ? ' open' : ''}" data-bw="tw" aria-hidden="true"><svg viewBox="0 0 10 10" width="9" height="9"><path d="M2.4 1.1v7.8L8.2 5z" fill="currentColor"/></svg></span>` : '<span class="bw-dc"></span>'}${e.root && e.attached != null ? `<span class="bw-led">${SYM_LED(e.attached)}</span>` : ''}${pic(e)}${renaming ? edInput() : `<span class="bw-nm" title="${esc(e.name)}">${narrow() ? `<b>${esc(e.name)}</b>${sub}` : mc(e.name)}</span>`}${e.pending ? '' : starHtml(e)}</div>`;
      return `<div class="bw-c${c.num ? ' num' : ''}" role="gridcell"${c.k === 'where' || c.k === 'dir' ? ` title="${esc(cell(c, e))}"` : ''}>${esc(cell(c, e))}</div>`;
    }).join('');
    return `<div class="bw-r${sel ? ' sel' : ''}${B.cur === k ? ' cur' : ''}${i % 2 ? ' alt' : ''}" id="bw-r${i}" role="row" ${top} data-i="${i}" aria-selected="${sel}"${e.is_dir && !e.root && !flatMode() ? ` aria-expanded="${open}"` : ''} aria-level="${r.depth + 1}">${cells}</div>`;
  }
  const edInput = () => `<input class="bw-ed" id="bw-ed" type="text" value="${esc(B.edit.val)}" aria-label="${B.edit.mode === 'new' ? 'Name of the new folder' : 'New name of the folder'}" autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false" maxlength="255">`;
  function tileHtml(r, i, cols) {
    const ch = TH + GAP, rr = Math.floor(i / cols), cc = i % cols, pos = `style="top:${PAD + rr * ch}px;left:${PAD + cc * ((B.gtw || TW) + GAP)}px;width:${B.gtw || TW}px;height:${TH}px"`;
    if (r.edit) return `<div class="bw-t sel cur" id="bw-r${i}" role="option" ${pos} data-i="${i}" aria-selected="true"><div class="bw-tp">${pic({ is_dir: true, name: '' }, true)}</div>${edInput()}<small>New folder</small></div>`;
    if (r.e && B.edit && B.edit.mode === 'rename' && B.edit.key === ekey(r.e)) return `<div class="bw-t sel cur" id="bw-r${i}" role="option" ${pos} data-i="${i}" aria-selected="true"><div class="bw-tp">${pic(r.e, true)}</div>${edInput()}<small>${esc(files(r.e.files || 0))}</small></div>`;
    if (!r.e) { const t = r.loading ? 'Loading…' : r.err || r.empty || r.note || (r.more ? '' : ''); return r.more ? `<div class="bw-t bw-l" ${pos}><button type="button" class="bw-ch" data-bw="more">Show more</button></div>` : `<div class="bw-t bw-l" ${pos}><span>${esc(t)}</span></div>`; }
    const e = r.e, k = ekey(e), sel = B.sel.has(k), f = F(e), line = e.is_dir ? (e.root ? (e.kindLabel || 'drive') : files(e.files || 0)) : [f.codec, f.duration != null && f.duration !== '' ? dur(f.duration) : '', sizeOf(e)].filter(Boolean).join(' · ');
    return `<div class="bw-t${sel ? ' sel' : ''}${B.cur === k ? ' cur' : ''}" id="bw-r${i}" role="option" ${pos} data-i="${i}" aria-selected="${sel}"><div class="bw-tp">${e.root && e.attached != null ? `<span class="bw-led">${SYM_LED(e.attached)}</span>` : ''}${pic(e, true)}</div><b class="bw-tn" title="${esc(e.name)}">${mc(e.name)}</b><small>${esc(line)}</small></div>`;
  }
  function ensureVisible(i) {
    const sc = $b('#bw-ls'); if (!sc || i < 0) return;
    if (B.view === 'grid') { const ch = TH + GAP, top = PAD + Math.floor(i / (B.gcols || 1)) * ch; if (top < sc.scrollTop) sc.scrollTop = top - PAD; else if (top + TH > sc.scrollTop + sc.clientHeight) sc.scrollTop = top + TH - sc.clientHeight + PAD; }
    else { const rh = ROWH(), top = i * rh, vh = sc.clientHeight - HEADH - rh; if (top < sc.scrollTop) sc.scrollTop = top; else if (top > sc.scrollTop + vh) sc.scrollTop = top - vh; }
    paintRows();
  }

  /* ---------- the preview pane (Quick Look / Get Info) ---------- */
  function showPv(on) { B.pvOpen = on; if (on) B.pv = true; $b('.bw-main').classList.toggle('pv-open', B.pvOpen); paintToolbar(); paintPv(); keep(); }
  function kvRows(e) {
    const f = F(e), k = kindKey(e), lab = f.res_label && res(e) ? res(e) + ' (' + f.res_label + ')' : res(e);
    return [['Kind', kindWord(e)], ['Size', e.size != null ? fb(e.size) : ''], ['Changed', e.mtime ? when(e.mtime, 1) : ''], ['Codec', f.codec], ['Length', f.duration != null && f.duration !== '' ? dur(f.duration) : ''], ['Picture size', lab], ['Frame rate', fps(e)], ['Sound', audio(e)], ['Timecode', f.timecode],
      ['Copies', (e.copies || []).length ? e.copies.map((c) => 'Copy ' + c.role + ' ' + c.state).join(', ') : ''], ['Folder', e.path.split('/').slice(0, -1).join('/') ? '/' + e.path.split('/').slice(0, -1).join('/') : '']].filter((r) => r[1]);
  }
  function whereText(e) {
    const w = e.where_now, t = w && (typeof w === 'string' ? w : w.text);
    if (t) return String(t).replace(/\.?\s*$/, '.');
    if (e.src.t === 'card') return 'Copied from the card ' + srcName(e.src) + '. Copy record: ' + ((e.copies || []).map((c) => c.role + ' ' + c.state).join(', ') || 'none') + '.';
    return 'On ' + srcName(e.src) + '.';
  }
  function paintPv() {
    const el = $b('#bw-pv'); if (!el) return;
    const sel = selected(), e = curEntry();
    let h;
    if (!e) h = '<div class="bw-pe"><p class="bw-sm">Select a file or a folder to see its details here.</p><p class="bw-sm">Press Space to show or hide this pane.</p></div>';
    else if (sel.length > 1) h = `<div class="bw-pi"><div class="bw-pb"><button type="button" class="btn bw-pbk" data-bw="pvx">&larr; Files</button></div><h3 class="bw-pt">${N(sel.length)} items selected</h3><dl class="dx-kv"><dt>Size</dt><dd>${fb(sel.reduce((a, x) => a + (x.is_dir ? (x.bytes || 0) : (x.size || 0)), 0))}</dd></dl></div>`;
    else if (e.is_dir) h = `<div class="bw-pi"><div class="bw-pb"><button type="button" class="btn bw-pbk" data-bw="pvx">&larr; Files</button></div><div class="bw-pic">${pic(e, true)}</div><h3 class="bw-pt">${esc(e.name)}</h3><dl class="dx-kv"><dt>Kind</dt><dd>${esc(kindWord(e))}</dd><dt>Contains</dt><dd>${esc(files(e.files || 0))}</dd>${e.bytes ? `<dt>Size</dt><dd>${fb(e.bytes)}</dd>` : ''}${e.project ? `<dt>Project</dt><dd>${esc(e.project)}</dd>` : ''}</dl><p class="bw-pa"><button type="button" class="btn" data-bw="openfolder">Open</button></p></div>`;
    else {
      const f = F(e), k = kindKey(e), d = e.src.t === 'card' ? null : driveOf(e.src.key), can = d && d.attached && e.src.t !== 'archive' && !f.codec && f.duration == null && ['video', 'audio', 'image'].includes(k) && !e.probed;
      const note = e.probeErr ? 'Could not read it: ' + e.probeErr : !kvRows(e).some((r) => r[0] === 'Codec') && ['video', 'audio', 'image'].includes(k) && !can ? (e.src.t === 'card' ? 'No technical details were saved for this file.' : d && d.attached ? 'No details for this file.' : 'No details are saved for this file. Plug the drive in to read them.') : '';
      h = `<div class="bw-pi"><div class="bw-pb"><button type="button" class="btn bw-pbk" data-bw="pvx">&larr; Files</button></div><div class="bw-pic">${pic(e, true)}</div><h3 class="bw-pt">${esc(e.name)}</h3><dl class="dx-kv">${kvRows(e).map((r) => `<dt>${esc(r[0])}</dt><dd>${esc(r[1])}</dd>`).join('')}</dl>${can ? `<p class="dx-pb"><button type="button" class="btn" data-bw="probe"${B.probing === ekey(e) ? ' disabled' : ''}>${B.probing === ekey(e) ? 'Reading…' : 'Read details from the drive'}</button><span class="muted small">Reads this one file. Nothing is changed.</span></p>` : note ? `<p class="muted small dx-pb">${esc(note)}</p>` : ''}<div class="dx-wn"><b>Where is it now</b><p>${esc(whereText(e))}</p>${e.archived && e.note ? `<p class="muted small">${esc(e.note)}.</p>` : ''}</div>${flatMode() ? '<p class="bw-pa"><button type="button" class="btn" data-bw="reveal">Show in its folder</button></p>' : ''}</div>`;
    }
    if (el.dataset.sig !== h) { el.dataset.sig = h; el.innerHTML = h; }
    $b('.bw-main').classList.toggle('pv-on', B.pv);
  }
  async function probe() {
    const e = curEntry(); if (!e || e.src.t === 'card') return;
    B.probing = ekey(e); paintPv();
    try { const r = await get('/index/file?' + qs({ drive: e.src.key, path: e.path, probe: true, archive: e.src.t === 'archive' ? e.src.id : '' })); e.facts = r.facts || e.facts; e.probeErr = r.probe && r.probe.error ? r.probe.error : ''; } catch (er) { e.probeErr = er.message; }
    e.probed = true; B.probing = null; paintPv(); paintRows();
  }

  /* ---------- the filter panel ---------- */
  function paintFilter() {
    const el = $b('#bw-fp'); if (!el) return;
    el.hidden = !B.fp;
    if (!B.fp) return;
    const fc = B.fac || { kind: [], ext: [] }, chip = (g, v, l, n, on) => `<button type="button" class="bw-fc" data-bw="fchip" data-g="${g}" data-v="${esc(v)}" aria-pressed="${on}">${esc(l)}${n != null ? ` <b>${N(n)}</b>` : ''}</button>`;
    const kinds = [chip('kind', '', 'All', null, !B.flt.kind), ...KINDS.map(([k, l]) => { const n = (fc.kind.find((x) => x.value === k) || {}).count; return n || B.flt.kind === k ? chip('kind', k, l, n || 0, B.flt.kind === k) : ''; })].join('');
    const exts = fc.ext.slice(0, 10).map((x) => chip('ext', x.value, '.' + x.value, x.count, B.flt.ext === x.value)).join('') || '<span class="bw-sm">None yet</span>';
    const keepFocus = el.contains(document.activeElement) && /INPUT|SELECT/.test(document.activeElement.tagName) ? document.activeElement.id : '';
    if (!el.dataset.built) {
      el.dataset.built = '1';
      el.innerHTML = `<div class="bw-fg"><span class="bw-gl" id="bw-gk">Kind</span><div class="bw-fr" id="bw-fk" role="group" aria-labelledby="bw-gk"></div></div><div class="bw-fg"><span class="bw-gl" id="bw-ge">Extension</span><div class="bw-fr" id="bw-fe" role="group" aria-labelledby="bw-ge"></div></div>
        <div class="bw-fg"><span class="bw-gl">Size (MB)</span><div class="bw-fr"><input id="bw-smin" type="number" min="0" placeholder="from" aria-label="Smallest size in MB"><span aria-hidden="true">to</span><input id="bw-smax" type="number" min="0" placeholder="to" aria-label="Largest size in MB"></div></div>
        <div class="bw-fg"><span class="bw-gl">Changed</span><div class="bw-fr"><input id="bw-dfrom" type="date" aria-label="Changed from"><span aria-hidden="true">to</span><input id="bw-dto" type="date" aria-label="Changed to"></div></div>
        <div class="bw-fg bw-ff"><label class="chk"><input type="checkbox" id="bw-inc"> Include archived lists when searching every drive</label><span class="grow"></span><button type="button" class="btn" data-bw="clearflt">Clear filters</button><button type="button" class="btn pri" data-bw="fdone">Done</button></div>`;
    }
    $b('#bw-fk').innerHTML = kinds; $b('#bw-fe').innerHTML = exts;
    const sync = (id, v) => { const n = $b('#' + id); if (n && document.activeElement !== n && n.value !== v) n.value = v; };
    sync('bw-smin', B.flt.smin); sync('bw-smax', B.flt.smax); sync('bw-dfrom', B.flt.from); sync('bw-dto', B.flt.to);
    $b('#bw-inc').checked = B.inc; $b('#bw-inc').disabled = B.src.t !== 'all' && B.scope !== 'all';
    if (keepFocus) { const n = $b('#' + keepFocus); if (n) n.focus({ preventScroll: true }); }
  }

  /* ---------- menus ---------- */
  function openMenu(anchor, items, at) {
    closeMenu(false);
    const m = document.createElement('div'); m.className = 'bw-menu'; m.setAttribute('role', 'menu'); m.id = 'bw-menu';
    m.innerHTML = items.map((it, i) => (it.sep ? '<div class="bw-sep" role="separator"></div>' : it.head ? `<div class="bw-mh">${esc(it.head)}</div>` : `<button type="button" role="${it.check != null ? 'menuitemcheckbox' : 'menuitem'}" class="bw-mi" data-mi="${i}"${it.check != null ? ` aria-checked="${!!it.check}"` : ''}${it.off ? ' disabled' : ''}><span class="bw-ck" aria-hidden="true">${it.check ? '✓' : ''}</span>${esc(it.label)}</button>`)).join('');
    B.root.querySelector('.dw-panel').appendChild(m);
    const pr = B.root.querySelector('.dw-panel').getBoundingClientRect(), r = anchor ? anchor.getBoundingClientRect() : { left: at.x, bottom: at.y };
    m.style.left = Math.max(6, Math.min((anchor ? r.left : at.x) - pr.left, pr.width - m.offsetWidth - 6)) + 'px';
    m.style.top = Math.max(6, Math.min(r.bottom - pr.top + 2, pr.height - m.offsetHeight - 6)) + 'px';
    B.menu = { items, anchor };
    if (anchor) anchor.setAttribute('aria-expanded', 'true');
    const f = m.querySelector('.bw-mi:not([disabled])'); if (f) f.focus({ preventScroll: true });
  }
  function closeMenu(focus) {
    const m = $b('#bw-menu'); if (!m) return; m.remove();
    const a = B.menu && B.menu.anchor; B.menu = null;
    if (a) a.setAttribute('aria-expanded', 'false');
    if (focus !== false) { if (a && a.isConnected) a.focus({ preventScroll: true }); else focusList(); }
  }
  const focusList = () => { const l = $b('#bw-ls'); if (l) l.focus({ preventScroll: true }); };
  const SORTS = [['name', 'Name'], ['kind', 'Kind'], ['mtime', 'Date modified'], ['size', 'Size']];
  function menuSort() {
    return [{ head: 'Sort by' }, ...SORTS.map(([k, l]) => ({ label: l, check: B.sort === k, act: () => { B.sort = k; resort(); } })), { sep: 1 },
      { label: 'Ascending', check: B.order === 'asc', act: () => { B.order = 'asc'; resort(); } }, { label: 'Descending', check: B.order === 'desc', act: () => { B.order = 'desc'; resort(); } }, { sep: 1 },
      { label: 'Keep folders on top', check: B.ftop, act: () => { B.ftop = !B.ftop; resort(); } }];
  }
  function menuView() {
    return [{ head: 'Show columns' }, ...COLS.filter((c) => !c.lock && !c.flat).map((c) => ({ label: c.l, check: B.cols.has(c.k), act: () => { if (B.cols.has(c.k)) B.cols.delete(c.k); else B.cols.add(c.k); B.root.querySelector('#bw-lh').dataset.sig = ''; paintRows(); keep(); } })), { sep: 1 },
      { label: 'Show hidden files', check: B.hid, act: () => { B.hid = !B.hid; keep(); changed(); } }, { sep: 1 }, { label: 'Save this list as a CSV file', act: () => csv() }];
  }
  function resort() { keep(); if (flatMode()) loadResults(false); else paintAll(true); }
  function csv() {
    const rows = B.rows.filter((r) => r.e).map((r) => r.e), q = (v) => '"' + String(v == null ? '' : v).replace(/"/g, '""') + '"';
    const lines = [['Name', 'Folder', 'Drive or card', 'Kind', 'Size (bytes)', 'Changed', 'Codec', 'Length (s)', 'Picture size', 'Frame rate'].map(q).join(',')];
    rows.forEach((e) => { const f = F(e); lines.push([e.name, e.path.split('/').slice(0, -1).join('/'), e.drive || srcName(e.src), kindWord(e), e.is_dir ? e.bytes : e.size, e.mtime ? new Date(e.mtime * 1000).toISOString() : '', f.codec, f.duration, res(e), f.fps].map(q).join(',')); });
    const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([lines.join('\n') + '\n'], { type: 'text/csv' })); a.download = 'dit-file-list.csv'; document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 4000);
    toast('Saved ' + N(rows.length) + ' rows as a CSV file');
  }
  function rowMenu(e, x, y) {
    const sel = selected(), items = [];
    if (e.is_dir) items.push({ label: 'Open', act: () => enter(e) }, { label: isFav(e.src, e.path) ? 'Unpin folder' : 'Pin folder', off: !!e.root, act: () => toggleFav(e) });
    else items.push({ label: 'Show details', act: () => showPv(true) }, ...(flatMode() ? [{ label: 'Show in its folder', act: () => toFile(e) }] : []));
    if (e.is_dir && e.user_created) items.push({ label: 'Rename', off: !!mkWhy() || !!e.pending, act: () => startRename(e) });
    items.push(...mkItems());
    items.push({ sep: 1 }, { label: 'Copy name', act: () => copy(e.name, 'Name copied') }, { label: 'Copy path', act: () => copy(srcName(e.src) + ' / ' + e.path, 'Path copied') });
    if (sel.length > 1) items.push({ sep: 1 }, { label: N(sel.length) + ' selected', off: true });
    openMenu(null, items.map((it) => it), { x, y });
  }
  function mkItems() { const why = mkWhy(); return [{ sep: 1 }, { label: 'New folder', off: !!why, act: () => startNew() }, ...(why ? [{ label: why, off: true }] : [])]; }
  async function copy(t, msg) {
    try { await navigator.clipboard.writeText(t); } catch (e) { const a = document.createElement('textarea'); a.value = t; a.setAttribute('readonly', ''); a.style.cssText = 'position:fixed;opacity:0'; document.body.appendChild(a); a.select(); try { document.execCommand('copy'); } catch (x) { /* nothing to do */ } a.remove(); }
    toast(msg);
  }
  function toggleFav(e) {
    const s = e ? e.src : B.src, p = e ? e.path : B.path; if (!p) return;
    const i = B.favs.findIndex((f) => SID(f.s) === SID(s) && f.p === p);
    if (i >= 0) B.favs.splice(i, 1); else B.favs.push({ s, p });
    keep(); paintSide(); paintRows(); paintToolbar();
  }

  /* ---------- New folder and Rename (the only writes in the browser) ----------
     The server decides and re-checks everything (POST /api/fs/mkdir and /api/fs/rename: card, Off-limits, boot disk, remote view, names, duplicates, Ignore confirm).
     The page only mirrors that answer so the button says why it is off BEFORE anyone presses it. The name field is in the list (no native dialog, no modal); the folder shows at once. */
  const edEl = () => $b('#bw-ed');
  const focusEd = () => { const x = edEl(); if (x) { x.focus({ preventScroll: true }); x.select(); } };
  function mkWhy() {
    if (B.src.t !== 'drive') return B.src.t === 'archive' ? 'An archived list is read only' : B.src.t === 'card' ? 'A copied card is read only' : 'Open a drive to create a folder';
    if (flatMode()) return 'Show the folder again to create a folder here';
    const p = B.pol[B.src.key];
    if (!p) return B.polRo ? 'This view cannot create folders' : 'Plug the drive in to create folders';
    return p.ok ? '' : (p.why || 'Folders cannot be created on this drive');
  }
  function paintBar() {
    const el = $b('#bw-bar'); if (!el) return;
    const b = B.bar;
    el.hidden = !b; el.classList.toggle('bad', !!(b && b.bad));
    if (!b) { el.innerHTML = ''; return; }
    el.innerHTML = `<span class="bw-bm">${esc(b.msg)}</span>${b.label ? `<button type="button" class="bw-ch pri" data-bw="baract">${esc(b.label)}</button>` : ''}<button type="button" class="bw-ch" data-bw="barx">${b.label ? 'Cancel' : 'OK'}</button>`;
  }
  const setBar = (b) => { B.bar = b; paintBar(); };
  function cancelEdit(refocus) { B.edit = null; setBar(null); paintRows(true); paintStatus(); if (refocus !== false) focusList(); }
  async function startNew() {
    if (!B.open) return;
    if (B.edit) return focusEd();
    const why = mkWhy();
    if (why) return setBar({ msg: why, bad: true });
    const s = B.src, p = B.path;
    await loadNode(s, p);
    if (s !== B.src || p !== B.path || B.edit) return;
    const names = new Set(((nodeOf(s, p) || {}).entries || []).map((e) => e.name.toLowerCase()));
    let nm = 'New folder', i = 2; while (names.has(nm.toLowerCase())) nm = 'New folder (' + i++ + ')';
    B.edit = { mode: 'new', val: nm, src: s, path: p, confirm: false, busy: false };
    clearSel(); setBar(null); $b('#bw-ls').scrollTop = 0; paintAll(true); paintToolbar(); focusEd();
  }
  function startRename(e) {
    if (!e || !e.is_dir || e.root || !e.user_created || e.pending || e.src.t !== 'drive' || mkWhy() || B.edit) return;
    B.edit = { mode: 'rename', key: ekey(e), val: e.name, src: e.src, path: e.path, name: e.name, confirm: false, busy: false };
    setBar(null); paintRows(true); focusEd();
  }
  async function post(path, body) {
    try { const r = await fetch('/api' + path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }); return { ok: r.ok, status: r.status, j: await r.json().catch(() => ({})) }; }
    catch (e) { return { ok: false, status: 0, j: { error: 'The server did not answer. Nothing was changed.' } }; }
  }
  async function commit(confirmIgnore) {
    const ed = B.edit; if (!ed || ed.busy) return;
    const val = ed.val, isNew = ed.mode === 'new';
    if (!isNew && val === ed.name) return cancelEdit();
    if (confirmIgnore) ed.confirm = true;
    const s = ed.src, n = nodeOf(s, isNew ? ed.path : ed.path.split('/').slice(0, -1).join('/')), pre = isNew ? (ed.path ? ed.path + '/' : '') : '';
    let opt = null;
    if (isNew && n && n.entries) { opt = { is_dir: true, name: val, path: pre + val, files: 0, bytes: 0, mtime: Math.floor(Date.now() / 1000), user_created: true, pending: true, src: s }; n.entries.push(opt); }
    ed.busy = true;
    if (opt) { B.edit = null; setBar(null); selectOnly(opt); paintAll(true); ensureVisible(B.rows.findIndex((r) => r.e === opt)); }
    const r = await post(isNew ? '/fs/mkdir' : '/fs/rename', { drive: s.key, path: ed.path, name: val, confirm_ignore: !!ed.confirm });
    if (r.ok && r.j && r.j.folder) {
      const f = r.j.folder, oldKey = opt ? ekey(opt) : ed.key, oldPath = isNew ? null : ed.path;
      const tgt = opt || (n && n.entries.find((x) => ekey(x) === ed.key));
      if (tgt) { Object.assign(tgt, { name: f.name, path: f.path, mtime: f.mtime, user_created: true }); delete tgt.pending; }
      if (oldPath) delete B.nodes[SID(s) + '|' + oldPath];
      B.edit = null; setBar(null);
      if (tgt && (B.sel.has(oldKey) || !isNew)) selectOnly(tgt);
      paintAll(true); if (tgt) ensureVisible(B.rows.findIndex((x) => x.e === tgt));
      toast((isNew ? 'Created “' : 'Renamed to “') + f.name + '”');
      return;
    }
    const j = r.j || {};
    if (opt && n) { n.entries = n.entries.filter((x) => x !== opt); B.sel.delete(ekey(opt)); B.cur = null; }
    ed.busy = false; B.edit = ed;
    if (j.unplugged) { B.pol[s.key] = { ok: false, confirm: null, why: j.error }; B.edit = null; setBar({ msg: j.error, bad: true }); paintAll(true); return; }
    if (r.status === 403 || r.status === 404) { B.edit = null; setBar({ msg: j.error || 'The folder was not created', bad: true }); if (r.status === 403) loadPolicy(); paintAll(true); return; }
    if (j.confirm === 'confirm_ignore') setBar({ msg: j.error, label: j.confirm_label || 'Create anyway', apply: () => commit(true) });
    else if (j.exists && j.suggestion) setBar({ msg: j.error, bad: true, label: 'Use “' + j.suggestion + '”', apply: () => { B.edit.val = j.suggestion; commit(); } });
    else if (j.illegal && j.fix) setBar({ msg: j.error, bad: true, label: 'Use “' + j.fix + '”', apply: () => { B.edit.val = j.fix; commit(); } });
    else setBar({ msg: j.error || 'The folder was not created', bad: true });
    paintAll(true); focusEd();
  }

  /* ---------- open / close ---------- */
  function build() {
    const r = document.createElement('div'); r.id = 'bw'; r.className = 'dwr bwr'; r.hidden = true;
    r.innerHTML = `<div class="dw-scrim" data-bw="close"></div><aside class="dw-panel bw-panel" role="dialog" aria-modal="true" aria-labelledby="bw-h">
      <header class="dw-head"><h2 id="bw-h">Browse</h2><button type="button" class="dw-x" data-bw="close" aria-label="Close the browser">&times;</button></header>
      <div class="bw-tools">
        <div class="bw-t1"><button type="button" class="btn bw-ib bw-places" data-bw="places" aria-label="Show drives and cards" aria-expanded="false">Places</button><button type="button" class="btn bw-ib" data-bw="back" aria-label="Back" title="Back (Cmd+[)">&larr;</button><button type="button" class="btn bw-ib" data-bw="fwd" aria-label="Forward" title="Forward (Cmd+])">&rarr;</button><button type="button" class="btn bw-ib" data-bw="up" aria-label="Up one folder" title="Up one folder (Cmd+Up)">&uarr;</button>
          <div class="subnav bw-views" role="group" aria-label="View"><button type="button" data-bw="view" data-v="list" aria-pressed="true">List</button><button type="button" data-bw="view" data-v="grid" aria-pressed="false">Grid</button></div>
          <button type="button" class="btn" data-bw="sortmenu" aria-haspopup="menu" aria-expanded="false">Sort</button><button type="button" class="btn" data-bw="viewmenu" aria-haspopup="menu" aria-expanded="false">View</button>
          <button type="button" class="btn" data-bw="filter" aria-pressed="false" aria-expanded="false" aria-controls="bw-fp">Filter</button><button type="button" class="btn" data-bw="pin" aria-pressed="false" title="Pin this folder (Ctrl+Cmd+T)">Pin</button><button type="button" class="btn" data-bw="info" aria-pressed="true" title="Show or hide the details pane (Space)">Details</button><button type="button" class="btn" data-bw="mk" title="New folder (Shift+Cmd+N)">New folder</button><span class="bw-mkwhy" id="bw-mkwhy" role="status" hidden></span></div>
        <div class="bw-t2"><input id="bw-q" type="search" placeholder="Search names and folders" aria-label="Search" autocomplete="off" spellcheck="false">
          <div class="subnav bw-scopes" role="group" aria-label="Where to search"><button type="button" data-bw="scope" data-s="folder" aria-pressed="true">This folder</button><button type="button" data-bw="scope" data-s="drive" aria-pressed="false">This drive</button><button type="button" data-bw="scope" data-s="all" aria-pressed="false">Everything</button></div></div>

      </div>
      <div class="bw-pathrow"><div class="bw-cr" id="bw-cr" aria-label="Path"></div><span class="bw-note" id="bw-note" hidden></span></div>
      <div class="bw-fpw"><div class="bw-bar" id="bw-bar" role="alert" hidden></div><div class="bw-fp" id="bw-fp" role="region" aria-label="Filters" hidden></div></div>
      <div class="bw-main pv-on"><nav class="bw-side" id="bw-side" aria-label="Drives and cards"></nav><div class="bw-scr" data-bw="places"></div>
        <div class="bw-body"><div class="bw-ls" id="bw-ls" tabindex="0" aria-label="Files"><div class="bw-lh" id="bw-lh" role="row"></div><div class="bw-lb" id="bw-lb"></div></div></div>
        <aside class="bw-pv" id="bw-pv" aria-label="Details" aria-live="polite"></aside></div>
      <footer class="bw-foot"><span id="bw-st" role="status"></span><span class="grow"></span><span class="bw-hint">Arrow keys move · Space details · Enter opens · type to jump · / searches</span></footer></aside>`;
    document.body.appendChild(r);
    B.root = r;
    let t;
    r.addEventListener('input', (ev) => {
      const id = ev.target.id;
      if (id === 'bw-ed') { if (B.edit) B.edit.val = ev.target.value; if (B.bar && B.bar.bad) setBar(null); return; }
      if (id === 'bw-q') { B.q = ev.target.value; clearTimeout(t); t = setTimeout(() => { clearSel(); if (!B.q.trim() && !filtersActive()) { B.results = null; B.seq++; B.busy = false; paintAll(); } else loadResults(false); if (B.fp) { B.fac = null; needFacets(); } }, 220); return; }
      const m = { 'bw-smin': 'smin', 'bw-smax': 'smax', 'bw-dfrom': 'from', 'bw-dto': 'to' }[id];
      if (m) { B.flt[m] = ev.target.value; clearTimeout(t); t = setTimeout(changed, 350); }
    });
    r.addEventListener('change', (ev) => { if (ev.target.id === 'bw-inc') { B.inc = ev.target.checked; keep(); changed(); } });
    r.addEventListener('click', onClick);
    r.addEventListener('dblclick', (ev) => { const row = ev.target.closest('[data-i]'); if (!row || ev.target.closest('button')) return; const e = B.rows[+row.dataset.i].e; if (e) { if (flatMode() && !e.is_dir) toFile(e); else enter(e); } });
    r.addEventListener('contextmenu', (ev) => {
      const row = ev.target.closest('[data-i]');
      if (ev.target.closest('.bw-ed')) return;                              /* the name field keeps the system menu (paste) */
      if (!row) { if (ev.target.closest('#bw-ls') && B.src.t !== 'all' && !ev.target.closest('.bw-lh')) { ev.preventDefault(); openMenu(null, mkItems().slice(1), { x: ev.clientX, y: ev.clientY }); } return; }
      const x = B.rows[+row.dataset.i]; if (!x || !x.e) return; ev.preventDefault(); if (!B.sel.has(ekey(x.e))) selectOnly(x.e); rowMenu(x.e, ev.clientX, ev.clientY); });
    r.querySelector('#bw-ls').addEventListener('scroll', () => paintRows());
    r.addEventListener('keydown', onKey, true);
    document.addEventListener('mousedown', (ev) => { if (B.open && B.menu && !ev.target.closest('#bw-menu')) closeMenu(false); });
    if (window.ResizeObserver) new ResizeObserver(() => { if (B.open) paintRows(); }).observe(r.querySelector('#bw-ls'));
    addEventListener('resize', () => { if (B.open) { paintAll(true); } });
  }
  function onClick(ev) {
    const b = ev.target.closest('[data-bw]'), row = ev.target.closest('[data-i]');
    if (b && b.disabled) return;
    const a = b && b.dataset.bw;
    if (B.edit && !B.edit.busy && !ev.target.closest('.bw-ed,#bw-bar') && a !== 'mk') cancelEdit(false);   /* a click anywhere else drops an unfinished name field */
    if (b) {
      switch (a) {
        case 'mk': return startNew();
        case 'baract': { const b0 = B.bar; return b0 && b0.apply && b0.apply(); }
        case 'barx': { const had = !!B.edit; setBar(null); if (had) focusEd(); return; }
        case 'close': return close();
        case 'back': return histGo(B.hi - 1);
        case 'fwd': return histGo(B.hi + 1);
        case 'up': return up();
        case 'view': B.view = b.dataset.v; keep(); paintAll(true); return;
        case 'sortmenu': return openMenu(b, menuSort());
        case 'viewmenu': return openMenu(b, menuView());
        case 'filter': B.fp = !B.fp; paintToolbar(); paintFilter(); if (B.fp) { needFacets(); const c = $b('#bw-fp .bw-fc'); if (c) c.focus({ preventScroll: true }); } return;
        case 'fdone': B.fp = false; paintToolbar(); paintFilter(); $b('[data-bw="filter"]').focus({ preventScroll: true }); return;
        case 'pin': { const [s, p] = pinTarget(); toggleFav({ src: s, path: p }); return; }
        case 'info': B.pv = !B.pv; if (!B.pv) B.pvOpen = false; $b('.bw-main').classList.toggle('pv-open', B.pvOpen); keep(); paintToolbar(); paintPv(); return;
        case 'pvx': return showPv(false);
        case 'scope': B.scope = b.dataset.s; paintToolbar(); B.fac = null; if (flatMode()) loadResults(false); else paintCrumbs(); return;
        case 'src': { const s = JSON.parse(b.dataset.s); $b('.bw-main').classList.remove('side-open'); $b('[data-bw="places"]').setAttribute('aria-expanded', 'false'); return go(s, '', true); }
        case 'fav': { const f = B.favs[+b.dataset.i]; return f && go(f.s, f.p, true); }
        case 'unfav': B.favs.splice(+b.dataset.i, 1); keep(); paintSide(); paintRows(); paintToolbar(); return;
        case 'places': { const m = $b('.bw-main'), on = !m.classList.contains('side-open'); m.classList.toggle('side-open', on); const pb = $b('.bw-places'); pb.setAttribute('aria-expanded', String(on)); return; }
        case 'crumb': return go(B.src, b.dataset.p, true);
        case 'sort': { const k = b.dataset.s; if (B.sort === k) B.order = B.order === 'asc' ? 'desc' : 'asc'; else { B.sort = k; B.order = 'asc'; } return resort(); }
        case 'fchip': { const g = b.dataset.g, v = b.dataset.v; B.flt[g] = B.flt[g] === v ? '' : v; if (g === 'kind') B.flt.ext = ''; return changed(); }
        case 'unflt': { const k = b.dataset.k; if (k === 'size') { B.flt.smin = B.flt.smax = ''; } else if (k === 'date') { B.flt.from = B.flt.to = ''; } else B.flt[k] = ''; return changed(); }
        case 'clearflt': B.flt = emptyFlt(); B.q = ''; $b('#bw-q').value = ''; return changed();
        case 'more': return loadResults(true);
        case 'retry': delete B.nodes[SID(B.src) + '|' + B.path]; return go(B.src, B.path, false);
        case 'probe': return probe();
        case 'openfolder': return enter(curEntry());
        case 'reveal': { const e = curEntry(); return e && toFile(e); }
        case 'tw': { const e = B.rows[+row.dataset.i].e; return expandRow(e, !B.expanded.has(ekey(e))); }
        case 'star': { const e = B.rows[+row.dataset.i].e; return toggleFav(e); }
        default: break;
      }
    }
    const mi = ev.target.closest('.bw-mi');
    if (mi) { const it = B.menu.items[+mi.dataset.mi]; closeMenu(false); if (it && it.act) it.act(); focusList(); return; }
    if (row && B.rows[+row.dataset.i] && B.rows[+row.dataset.i].e) {
      const e = B.rows[+row.dataset.i].e;
      rowClick(e, ev); focusList();
      if (narrow() && !ev.shiftKey && !ev.metaKey && !ev.ctrlKey) { if (e.is_dir) enter(e); else showPv(true); }
    }
  }

  /* ---------- keyboard ---------- */
  function onKey(ev) {
    if (!B.open) return;
    const typing = ev.target.matches && ev.target.matches('input,textarea,select'), mod = ev.metaKey || ev.ctrlKey;
    if (ev.key === 'Escape') {
      ev.preventDefault(); ev.stopPropagation();
      if (B.menu) return closeMenu();
      if (B.edit && !B.edit.busy) return cancelEdit();                      /* Esc drops the name field and keeps the drawer open */
      if (B.bar) return setBar(null);
      if (B.fp) { B.fp = false; paintToolbar(); paintFilter(); return $b('[data-bw="filter"]').focus({ preventScroll: true }); }
      if (B.q) { B.q = ''; $b('#bw-q').value = ''; changed(); return focusList(); }
      if (ev.target && ev.target.id === 'bw-q') return focusList();           /* Esc in an empty search box goes back to the list; it does not close the drawer */
      if (B.root.querySelector('.bw-main').classList.contains('side-open')) { $b('.bw-main').classList.remove('side-open'); return; }
      if (B.pvOpen) return showPv(false);
      return close();
    }
    if (ev.key === 'Tab') {                                               /* the drawer keeps the focus inside */
      const f = [...B.root.querySelectorAll('button:not([disabled]),input:not([disabled]),[tabindex="0"]')].filter((x) => x.offsetParent !== null && x.tabIndex >= 0);
      if (f.length) { const i = f.indexOf(document.activeElement); if (ev.shiftKey && i <= 0) { ev.preventDefault(); f[f.length - 1].focus(); } else if (!ev.shiftKey && (i === f.length - 1 || i < 0)) { ev.preventDefault(); f[0].focus(); } }
      return;
    }
    if (ev.target && ev.target.id === 'bw-ed') { if (ev.key === 'Enter' && !ev.isComposing) { ev.preventDefault(); commit(); } return; }   /* the name field owns its keys (Tab still moves on) */
    if (mod && ev.shiftKey && ev.key.toLowerCase() === 'n') { ev.preventDefault(); return startNew(); }
    if (B.menu) { const its = [...B.root.querySelectorAll('.bw-mi:not([disabled])')], i = its.indexOf(document.activeElement); if (ev.key === 'ArrowDown') { ev.preventDefault(); (its[i + 1] || its[0]).focus(); } else if (ev.key === 'ArrowUp') { ev.preventDefault(); (its[i - 1] || its[its.length - 1]).focus(); } return; }
    if (mod && ev.key.toLowerCase() === 'f') { ev.preventDefault(); const q = $b('#bw-q'); q.focus(); q.select(); return; }
    if (mod && ev.key === '[') { ev.preventDefault(); return histGo(B.hi - 1); }
    if (mod && ev.key === ']') { ev.preventDefault(); return histGo(B.hi + 1); }
    if (mod && ev.key === 'ArrowUp') { ev.preventDefault(); return up(); }
    if (ev.metaKey && ev.ctrlKey && ev.code === 'KeyT') { ev.preventDefault(); const e = curEntry(); return toggleFav(e && e.is_dir ? e : null); }
    if (typing) { if (ev.target.id === 'bw-q' && ev.key === 'ArrowDown') { ev.preventDefault(); focusList(); } if (ev.target.id === 'bw-q' && ev.key === 'Enter') { clearTimeout(0); B.q = ev.target.value; if (B.q.trim() || filtersActive()) loadResults(false); } return; }
    if (ev.key === '/' && !mod) { ev.preventDefault(); $b('#bw-q').focus(); return; }
    if (ev.key === 'ContextMenu' || (ev.shiftKey && ev.key === 'F10')) { const e = curEntry(); if (e) { ev.preventDefault(); const r = $b('#bw-r' + B.rows.findIndex((x) => x.e === e)); const b = (r || $b('#bw-ls')).getBoundingClientRect(); rowMenu(e, b.left + 40, b.top + 24); } return; }
    if (!ev.target.closest || !ev.target.closest('#bw-ls')) return;
    if (ev.key === ' ') { ev.preventDefault(); if (narrow()) { if (B.cur) showPv(!B.pvOpen); } else { B.pv = !B.pv; keep(); paintToolbar(); paintPv(); paintRows(); } return; }
    if (mod && ev.key.toLowerCase() === 'a') { ev.preventDefault(); const ks = B.rows.filter((r) => r.e).map((r) => ekey(r.e)); B.sel = new Set(ks); B.cur = B.cur || ks[0] || null; B.anchor = B.anchor || ks[0] || null; return afterSel(); }
    const ix = entryIdx(); if (!ix.length) return;
    const pos = B.cur ? ix.findIndex((i) => ekey(B.rows[i].e) === B.cur) : -1, grid = B.view === 'grid', cols = grid ? B.gcols || 1 : 1;
    const vis = Math.max(1, grid ? Math.floor($b('#bw-ls').clientHeight / (TH + GAP)) * cols : Math.floor(($b('#bw-ls').clientHeight - HEADH) / ROWH()));
    const to = (n, ext) => {
      n = Math.max(0, Math.min(ix.length - 1, n)); const e = B.rows[ix[n]].e, k = ekey(e);
      if (ext && B.anchor) { const a = ix.findIndex((i) => ekey(B.rows[i].e) === B.anchor), lo = Math.min(a < 0 ? n : a, n), hi = Math.max(a < 0 ? n : a, n); B.sel = new Set(ix.slice(lo, hi + 1).map((i) => ekey(B.rows[i].e))); B.cur = k; afterSel(); } else selectOnly(e);
      ensureVisible(ix[n]);
    };
    const k = ev.key;
    if (k === 'ArrowDown') { ev.preventDefault(); to(pos < 0 ? 0 : pos + cols, ev.shiftKey); }
    else if (k === 'ArrowUp') { ev.preventDefault(); to(pos < 0 ? ix.length - 1 : pos - cols, ev.shiftKey); }
    else if (k === 'Home') { ev.preventDefault(); to(0, ev.shiftKey); }
    else if (k === 'End') { ev.preventDefault(); to(ix.length - 1, ev.shiftKey); }
    else if (k === 'PageDown') { ev.preventDefault(); to(pos < 0 ? vis : pos + vis, ev.shiftKey); }
    else if (k === 'PageUp') { ev.preventDefault(); to(pos < 0 ? 0 : pos - vis, ev.shiftKey); }
    else if (k === 'F2') { ev.preventDefault(); startRename(curEntry()); }
    else if (k === 'Enter' && !ev.altKey && (() => { const e = curEntry(); return e && e.is_dir && e.user_created && !e.pending && !e.files && !flatMode() && !mkWhy(); })()) { ev.preventDefault(); startRename(curEntry()); }   /* an empty folder you made yourself: Enter renames it (double click still opens it) */
    else if (k === 'Enter') { ev.preventDefault(); const e = curEntry(); if (e && flatMode() && !e.is_dir && ev.altKey) toFile(e); else enter(e); }
    else if (grid && k === 'ArrowRight') { ev.preventDefault(); to(pos < 0 ? 0 : pos + 1, ev.shiftKey); }
    else if (grid && k === 'ArrowLeft') { ev.preventDefault(); to(pos < 0 ? 0 : pos - 1, ev.shiftKey); }
    else if (k === 'ArrowRight' && !flatMode()) { const e = curEntry(); if (e && e.is_dir && !e.root) { ev.preventDefault(); if (!B.expanded.has(ekey(e))) expandRow(e, true); else to(pos + 1, false); } }
    else if (k === 'ArrowLeft' && !flatMode()) {
      const e = curEntry(); if (!e) return; ev.preventDefault();
      if (e.is_dir && B.expanded.has(ekey(e))) expandRow(e, false);
      else { const d = B.rows[ix[pos]].depth; for (let i = ix[pos] - 1; i >= 0; i--) if (B.rows[i].e && B.rows[i].depth < d) { selectOnly(B.rows[i].e); ensureVisible(i); break; } }
    } else if (k === 'Backspace' && mod) { ev.preventDefault(); up(); }
    else if (k.length === 1 && !mod && !ev.altKey && /\S/.test(k)) {        /* type to select */
      const now = Date.now(); B.typed.s = now - B.typed.t > 900 ? k.toLowerCase() : B.typed.s + k.toLowerCase(); B.typed.t = now;
      const order = ix.slice(pos + 1).concat(ix.slice(0, pos + 1)), hit = order.find((i) => B.rows[i].e.name.toLowerCase().startsWith(B.typed.s));
      if (hit != null) { ev.preventDefault(); selectOnly(B.rows[hit].e); ensureVisible(hit); }
    }
  }

  /* ---------- open / close ---------- */
  let loadedOnce = 0;
  async function open(o) {
    o = o || {};
    if (window.DITFreshDrives) DITFreshDrives();                                  /* the file browser opened: look at the disks again (rate limited) */
    if (o.t === 'drive' && o.key && window.DITDrivesTab && DITDrivesTab.mountOnSelect) DITDrivesTab.mountOnSelect(o.key);      /* choosing a connected-but-not-mounted drive in the file browser mounts it (his selection); the saved list opens at once */
    if (!B.root) build();
    B.opener = o.opener || document.activeElement;
    const r = B.root;
    if (!B.open) { r.hidden = false; document.body.classList.add('dx-open'); requestAnimationFrame(() => r.classList.add('on')); B.open = true; }
    r.querySelector('.bw-main').classList.toggle('pv-on', B.pv);
    B.nodes = {}; B.cardData = {}; B.expanded = new Set(); B.hist = []; B.hi = -1;
    paintAll();
    $b('#bw-ls').focus({ preventScroll: true });
    try { await loadLists(); } catch (e) { /* the lists stay empty */ }
    loadedOnce++;
    const s = o.t === 'archive' ? { t: 'archive', key: o.key, id: String(o.id) } : o.t === 'card' ? { t: 'card', id: String(o.id) } : o.t === 'drive' ? { t: 'drive', key: o.key } : { t: 'all' };
    await go(s, o.path || '', true, { select: o.select });
    focusList();
  }
  function close() {
    if (!B.open) return;
    B.open = false; closeMenu(false);
    const r = B.root; r.classList.remove('on');
    setTimeout(() => { if (!B.open) { r.hidden = true; if (!document.querySelector('.dwr.on')) document.body.classList.remove('dx-open'); } }, 280);
    const o = B.opener; if (o && document.contains(o)) o.focus({ preventScroll: true });
  }
  window.DITBrowser = { open, close, state: B };
})();
