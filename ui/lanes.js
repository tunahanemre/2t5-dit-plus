'use strict';
/* LANES (2T5 SYNC+ and the DIT+ Sync tab, spec 2026-11-09-dit-sync-plus-standalone-spec.md, v2). ONE component, two apps:
     DITLanes.create(host, cfg) -> handle.   cfg.mode 'sp' (SYNC+: private session, Remove track) | 'dit' (DIT+ project: Hide track, Undo covers this window session).
   cfg.backend = { load() -> payload, op(body) -> {ok, error?, ...}, undo(dir) -> {ok} (sp only) }. The wire shapes live in ONE place per app (sync-plus.js, sync-tab.js).
   Payload: { session:{id,name}, media_mode:'raw'|'dailies', dailies_count, multicam:'auto'|'off', time_base?, tracks:[{id,kind:'video'|'sound',name,pos}],
              clips:[{key,name,kind,track|null,t|null,t_own|null,dur,state,reason,hand,bound,group,pair,no_dailies,other_mac,offline,link,channels[],dailies_candidates[],is_dailies}],
              groups:[{gid,name}], undo:{can_undo,can_redo,label} }.
   Layout contract (house rule: nothing on the page may jump): a fixed scale per zoom step; Fit only on press; the origin is frozen when a session loads, the extent only grows to the right;
   a block being matched is PENDING and moves once, when its result is final; polling re-renders only when the payload changed and never while a drag, rename, menu or field is active; no auto-scroll.
   Names are put on the page with textContent only (spec 10, sec-8): this file builds the DOM with h(), never innerHTML for a name.
   Look A: radius 0, no one-sided stripes, complete boxes, solid cyan for the selected switch; tokens from app.css. Wording: spec 13, US spelling. */
const DITLanes = (() => {
  const LPAD = 8, HDR = 176, ROWH = { video: 56, sound: 44, new: 40, sec: 22 }, MINW = 44, ZOOM = [0.25, 0.5, 1, 2, 4, 8, 16, 32], Z0 = 4;
  const T = {
    newCam: 'Drop here for a new camera track', newSnd: 'Drop here for a new sound track', dropAuto: 'Drop to sort automatically',
    refuse: 'Sound tracks hold sound only. Drop picture on a camera track.', none: 'None', noTrack: 'No track', noMatch: 'No match',
    emptySp: 'Drop video and sound files or folders here. They are read where they are; nothing is copied.',
    emptyDit: 'No clips on tracks yet. Drag clips from the clip browser onto a track.',
    names: 'Track names can have 1 to 32 characters and cannot include / \\ : * ? " < > | % ; = [ ] , \' or .',
    undoWin: 'Undo covers this window session.'
  };
  const STATE = { matched: 'Matched', locked: 'Locked', drift: 'Check drift', candidates: 'Candidates', pending: 'Matching', notsynced: 'Not synced', nomatch: 'No match', offline: 'Offline' };
  const pl = (n, w) => n + ' ' + w + (n === 1 ? '' : 's');
  const hash = (g) => { let x = 0; for (const ch of String(g || '')) x = (x * 31 + ch.charCodeAt(0)) >>> 0; return x; };
  const pcOf = (g) => 'p' + (hash(g) % 8);
  const BAD_NAME = /[\/\\:*?"<>|%;=\[\],'.]/;
  const nameOk = (s) => s.length >= 1 && s.length <= 32 && !BAD_NAME.test(s);
  const ICON = {
    lock: '<svg viewBox="0 0 24 24" width="11" height="11" fill="currentColor" aria-hidden="true"><path d="M7 10V8a5 5 0 0110 0v2h1a1 1 0 011 1v9a1 1 0 01-1 1H6a1 1 0 01-1-1v-9a1 1 0 011-1zm2 0h6V8a3 3 0 00-6 0z"/></svg>',
    warn: '<svg viewBox="0 0 24 24" width="11" height="11" fill="currentColor" aria-hidden="true"><path d="M12 3l10 18H2zm-1 7v5h2v-5zm0 6v2h2v-2z"/></svg>',
    dots: '<svg viewBox="0 0 24 24" width="16" height="16" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="19" cy="12" r="1.8"/></svg>',
    cam: '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="6" width="13" height="12"/><path d="M16 10l5-3v10l-5-3"/></svg>',
    mic: '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="3" width="6" height="11"/><path d="M5 11a7 7 0 0014 0M12 18v3"/></svg>',
    chev: '<svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>'
  };

  /* ---------- tiny DOM builder: text only through textContent ---------- */
  function h(tag, a, ...kids) {
    const e = document.createElement(tag);
    if (a) for (const [n, v] of Object.entries(a)) {
      if (v == null || v === false) continue;
      if (n === 'class') e.className = v; else if (n === 'text') e.textContent = v; else if (n === 'style') e.style.cssText = v; else e.setAttribute(n, v === true ? '' : v);
    }
    kids.flat(Infinity).forEach((k) => { if (k == null || k === false) return; e.append(k.nodeType ? k : document.createTextNode(String(k))); });
    return e;
  }
  const ico = (svg, cls) => { const s = document.createElement('span'); s.className = 'ic ' + (cls || ''); s.innerHTML = svg; s.setAttribute('aria-hidden', 'true'); return s; };   /* static markup only, never a name */
  const $ = (s, r) => (r || document).querySelector(s), $$ = (s, r) => [...(r || document).querySelectorAll(s)];
  const isText = (el) => !!el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT' || el.isContentEditable);
  let uid = 0;

  /* ---------- the drawer (right side, ui/drawer.css family "dwr"), shared with the export drawer ---------- */
  function drawer(o) {
    const back = o.back || document.activeElement, id = 'dwt' + (++uid);
    const root = h('div', { class: 'dwr', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': id },
      h('div', { class: 'dw-scrim' }),
      h('div', { class: 'dw-panel' },
        h('div', { class: 'dw-head' }, h('h2', { id, text: o.title || '' }), h('button', { type: 'button', class: 'dw-x', 'aria-label': 'Close', text: '×' })),
        h('div', { class: 'dw-body' }), o.foot ? h('div', { class: 'dw-foot' }) : null));
    document.body.append(root); document.body.classList.add('dx-open');
    const body = $('.dw-body', root), foot = $('.dw-foot', root), me = { el: root, body, foot, id };
    const FOC = 'button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"]),a[href]';
    let gone = false;
    me.close = (silent) => {
      if (gone) return; gone = true; document.removeEventListener('keydown', key, true);
      root.classList.remove('on'); document.body.classList.remove('dx-open');
      setTimeout(() => root.remove(), matchMedia('(prefers-reduced-motion:reduce)').matches ? 0 : 280);
      if (o.onclose) o.onclose();
      if (silent !== true && back && back.focus && document.contains(back)) back.focus();
    };
    const key = (e) => {
      if (document.querySelector('.dlg-bg')) return;                        /* an in-page dialog above the drawer answers first */
      if (e.key === 'Escape') { if (e.target.closest && e.target.closest('.ln-menu')) return; e.stopPropagation(); e.preventDefault(); me.close(); return; }
      if (e.key === 'Tab') {
        const f = $$(FOC, root).filter((x) => x.offsetParent !== null); if (!f.length) return;
        if (e.shiftKey && (document.activeElement === f[0] || !root.contains(document.activeElement))) { e.preventDefault(); f[f.length - 1].focus(); }
        else if (!e.shiftKey && (document.activeElement === f[f.length - 1] || !root.contains(document.activeElement))) { e.preventDefault(); f[0].focus(); }
      }
    };
    document.addEventListener('keydown', key, true);
    $('.dw-scrim', root).addEventListener('click', () => me.close());
    $('.dw-x', root).addEventListener('click', () => me.close());
    requestAnimationFrame(() => { root.classList.add('on'); const f = $(o.focus || '.dw-x', root); if (f) f.focus(); });
    return me;
  }

  /* ---------- a menu under a button (role=menu; arrows, Enter, Esc returns focus) ---------- */
  function menu(anchor, items, o) {
    $$('.ln-menu').forEach((m) => m.remove());
    const m = h('div', { class: 'ln-menu', role: 'menu', 'aria-label': (o && o.label) || '' });
    items.forEach((it) => { if (it === '-') { m.append(h('div', { class: 'ln-msep', role: 'separator' })); return; }
      const b = h('button', { type: 'button', role: 'menuitem', class: 'ln-mi', text: it.label, disabled: it.disabled, tabindex: '-1', 'data-mi': it.id || '' }); b.addEventListener('click', () => { close(true); it.act && it.act(); }); m.append(b); });
    document.body.append(m);
    const r = anchor.getBoundingClientRect(); m.style.top = Math.min(innerHeight - m.offsetHeight - 6, r.bottom + 2) + 'px'; m.style.left = Math.max(6, Math.min(innerWidth - m.offsetWidth - 6, r.left)) + 'px';
    anchor.setAttribute('aria-expanded', 'true');
    const its = () => $$('.ln-mi:not([disabled])', m);
    const close = (acted) => { m.remove(); anchor.setAttribute('aria-expanded', 'false'); document.removeEventListener('keydown', key, true); document.removeEventListener('mousedown', off, true); if (o && o.onclose) o.onclose(); if (!acted && anchor.focus && document.contains(anchor)) anchor.focus(); };
    const key = (e) => {
      if (!m.isConnected) return;
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); return; }
      if (e.key === 'Tab') { close(); return; }
      if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) {
        e.preventDefault(); e.stopPropagation(); const a = its(), i = a.indexOf(document.activeElement);
        a[e.key === 'Home' ? 0 : e.key === 'End' ? a.length - 1 : (i + (e.key === 'ArrowDown' ? 1 : -1) + a.length) % a.length].focus();
      }
    };
    const off = (e) => { if (!m.contains(e.target) && e.target !== anchor && !anchor.contains(e.target)) close(true); };
    document.addEventListener('keydown', key, true); setTimeout(() => document.addEventListener('mousedown', off, true), 0);
    const f = its()[0]; if (f) f.focus();
    return close;
  }

  /* ---------- create ---------- */
  function create(host, cfg) {
    const sp = cfg.mode === 'sp', B = cfg.backend;
    const st = { d: null, key: null, sel: new Set(), rv: null, zi: Z0, scale: ZOOM[Z0], origin: 0, endS: 0, order: false, msg: '', msgKind: '', undoOne: false, hist: [], redo: [], busy: 0, next: null, fp: '', drawer: null, narrow: false,
      over: null, outline: false, timer: null, drag: null, lastCls: '' };
    const E = {};                                                          /* the static frame (built once) */
    const summary = () => (st.d ? pl(st.d.clips.length, 'clip') + ' on ' + pl(st.d.tracks.length, 'track') + (st.d.dailies_count > 0 ? '' : ' \u00b7 No dailies yet') : '');
    const say = (t, kind, undoable, link) => {
      st.msg = t || ''; st.msgKind = kind || ''; st.undoOne = !!undoable;
      E.status.textContent = link && link.before != null ? link.before : (st.msg || summary()); E.status.className = 'ln-st ' + (kind || ''); E.status.title = st.msg;
      if (link) { const lb = h('button', { type: 'button', class: 'ln-sl', text: link.label }); lb.addEventListener('click', link.fn); E.status.append(lb, link.after || ''); }
      E.ulink.style.visibility = undoable && canUndo() ? 'visible' : 'hidden';
      if (cfg.onSay) cfg.onSay(t, kind);
    };
    const canUndo = () => (sp ? !!(st.d && st.d.undo && st.d.undo.can_undo) : st.hist.length > 0);
    const canRedo = () => (sp ? !!(st.d && st.d.undo && st.d.undo.can_redo) : st.redo.length > 0);
    const tracks = () => (st.d ? st.d.tracks : []);
    const trk = (id) => tracks().find((t) => t.id === id);
    const clip = (k) => st.d && st.d.clips.find((c) => c.key === k);
    const linkText = (l) => [l.name, l.method, l.offset_frames != null ? (l.offset_frames >= 0 ? '+' : '') + l.offset_frames + ' fr' : ''].filter(Boolean).join(' · ');
    const kindTracks = (k) => tracks().filter((t) => t.kind === k).sort((a, b) => (a.pos || 0) - (b.pos || 0));
    const cname = (c) => c.name || c.key;
    const stateOf = (c) => (c.state === 'cand' ? 'candidates' : c.state) || 'matched';
    const timeOf = (c) => { const s = stateOf(c); return s === 'pending' ? (c.t_own != null ? c.t_own : null) : (c.t != null ? c.t : (c.t_own != null ? c.t_own : null)); };
    const fmtT = (s, base) => {
      s = Math.round(s + (base || 0)); const sign = s < 0 ? '-' : ''; s = Math.abs(s);
      const hh = Math.floor(s / 3600) % 24, mm = Math.floor(s / 60) % 60, ss = s % 60, p2 = (n) => String(n).padStart(2, '0');
      return base != null ? `${p2(hh)}:${p2(mm)}:${p2(ss)}` : `${sign}${Math.floor(s / 60)}:${p2(ss)}`;
    };

    /* ----- the frame ----- */
    function frame() {
      host.classList.add('ln-root'); host.classList.toggle('ln-sp', sp); host.textContent = '';
      const btn = (act, label, extra) => h('button', Object.assign({ type: 'button', class: 'btn ln-b', 'data-act': act }, extra || {}), label);
      const cell = (act, label, extra) => h('button', Object.assign({ type: 'button', class: 'ln-c', 'data-act': act }, extra || {}), label);
      const seg = (cls, label, ...cells) => h('div', { class: 'ln-seg ' + (cls || ''), role: 'group', 'aria-label': label || null }, ...cells);
      const sw = (id, label, items) => h('div', { class: 'ln-seg', 'data-seg': id }, h('span', { class: 'ln-gl', id: 'ln-gl-' + id, text: label }),
        h('div', { class: 'ln-sw', role: 'radiogroup', 'aria-labelledby': 'ln-gl-' + id, 'data-sw': id }, items.map(([v, t, ex]) => h('button', Object.assign({ type: 'button', class: 'ln-c', role: 'radio', 'aria-checked': 'false', tabindex: '-1', 'data-v': v }, ex || {}), t))));
      E.tb = h('div', { class: 'ln-tb', role: 'toolbar', 'aria-label': 'Sync tools' },
        sp ? seg('', 'Add', cell('addfiles', 'Add files'), cell('addfolder', 'Add folder')) : null,
        h('button', { type: 'button', class: 'btn ln-b', 'data-act': 'addtrack', 'aria-haspopup': 'menu', 'aria-expanded': 'false' }, 'Add track ', ico(ICON.chev)),
        seg('', 'History', cell('undo', 'Undo', { disabled: true }), cell('redo', 'Redo', { disabled: true })),
        sw('media', 'Media', [['dailies', 'Dailies', { class: 'ln-c ln-dly' }], ['raw', 'RAW']]),
        sw('mc', 'Multicam', [['auto', 'Auto'], ['off', 'Off']]),
        h('div', { class: 'ln-seg', 'data-seg': 'zoom' }, h('span', { class: 'ln-gl', text: 'Zoom' }), cell('zout', '\u2212', { 'aria-label': 'Zoom out' }), cell('fit', 'Fit', { 'aria-label': 'Fit to the session' }), cell('zin', '+', { 'aria-label': 'Zoom in' })),
        h('button', { type: 'button', class: 'btn ln-b', 'data-act': 'selmenu', 'aria-haspopup': 'menu', 'aria-expanded': 'false' }, 'More ', ico(ICON.chev)),
        h('span', { class: 'ln-grow' }), sp ? h('button', { type: 'button', class: 'btn pri ln-b', 'data-act': 'export', text: 'Export' }) : null);
      E.inner = h('div', { class: 'ln-inner', role: 'grid', 'aria-label': 'Tracks and clips' });
      E.scroll = h('div', { class: 'ln-scroll' }, E.inner);
      E.empty = h('div', { class: 'ln-empty', hidden: true }, h('p', { text: sp ? T.emptySp : T.emptyDit }),
        sp ? h('div', { class: 'ln-eb' }, btn('addfiles', 'Add files', { class: 'btn pri ln-b' }), btn('addfolder', 'Add folder')) : null);
      E.outline = h('div', { class: 'ln-outline' }, h('span', { text: T.dropAuto }));
      E.wrap = h('div', { class: 'ln-wrap' }, E.scroll, E.empty, E.outline);
      E.strips = h('div', { class: 'ln-strips' });
      E.status = h('span', { class: 'ln-st', role: 'status', 'aria-live': 'polite' });
      E.ulink = h('button', { type: 'button', class: 'ln-ulink', 'data-act': 'undo', text: 'Undo', style: 'visibility:hidden' });
      E.right = h('span', { class: 'ln-sr' });
      E.sbar = h('div', { class: 'ln-sbar' }, E.status, E.ulink, h('span', { class: 'ln-grow' }), sp ? null : h('span', { class: 'ln-uhint', text: T.undoWin }), E.right);
      host.append(E.tb, E.wrap, E.strips, E.sbar);
      E.sl = { notrack: stripEl('notrack', T.noTrack), nomatch: stripEl('nomatch', T.noMatch) };
      E.strips.append(E.sl.notrack.root, E.sl.nomatch.root);
    }
    function stripEl(id, label) {
      const cnt = h('span', { class: 'ln-cnt' }), list = h('div', { class: 'ln-sc', role: 'row', 'data-rvrow': id });
      return { id, cnt, list, root: h('section', { class: 'ln-strip', 'data-strip': id, 'aria-label': label }, h('div', { class: 'ln-sh' }, h('h3', { text: label }), cnt), list) };
    }

    /* ----- data in ----- */
    function reset(d) {
      st.sel.clear(); st.rv = null; st.hist = []; st.redo = []; st.scale = ZOOM[Z0]; st.zi = Z0; computeExtent(d, true);
    }
    function computeExtent(d, full) {
      const timed = d.clips.map((c) => ({ t: timeOf(c), c })).filter((x) => x.t != null);
      st.order = !timed.length;
      if (full || !st.fitted) {
        st.origin = timed.length ? Math.floor(Math.min(...timed.map((x) => x.t))) : 0;
        st.endS = timed.length ? Math.max(...timed.map((x) => x.t + (+x.c.dur || 0))) : 0; st.fitted = timed.length > 0;           /* the origin freezes with the FIRST clip that has a time: an empty session has nothing to keep still */
        if (timed.length && d.extent && isFinite(d.extent.start_s) && isFinite(d.extent.end_s)) { st.origin = Math.floor(Math.min(st.origin, d.extent.start_s)); st.endS = Math.max(st.endS, d.extent.end_s); }
      } else if (timed.length) st.endS = Math.max(st.endS, ...timed.map((x) => x.t + (+x.c.dur || 0)));          /* the extent only grows to the right: nothing already placed moves */
    }
    function apply(d) {
      if (!d) return;
      if (st.busy) { st.next = d; return; }
      const fp = JSON.stringify(d); if (fp === st.fp && st.d) return;
      const sid = d.session ? d.session.id : '';
      const first = !st.d || st.key !== sid;
      st.fp = fp; st.d = d;
      if (first) { st.key = sid; st.fitted = false; reset(d); } else { computeExtent(d, false); [...st.sel].forEach((k) => { if (!clip(k)) st.sel.delete(k); }); }
      paint(); toolbar(); if (!st.msg) say('');
      if (cfg.onData) cfg.onData(d);
      const w = (d.warnings || []).join(' ');                                  /* a server warning (e.g. cameras that could not be told apart) is said once when it appears */
      if (w && w !== st.lastWarn) say(w, 'warn'); st.lastWarn = w;
    }
    async function load() {
      let d; try { d = await B.load(); } catch (e) { if (cfg.onError) cfg.onError(e); return null; }
      apply(d); schedule(); return d;
    }
    function schedule() {
      clearTimeout(st.timer); if (!cfg.poll) return;
      const pend = st.d && st.d.clips.some((c) => stateOf(c) === 'pending');
      st.timer = setTimeout(() => { if (!host.isConnected) return; if (document.hidden || st.busy) { schedule(); return; } load(); }, pend ? Math.min(1500, cfg.poll) : cfg.poll);
    }

    /* ----- the toolbar (updated in place, never rebuilt, so nothing moves) ----- */
    function toolbar() {
      const d = st.d; if (!d) return;
      const setSw = (id, val, dis) => $$('[data-sw="' + id + '"] button', E.tb).forEach((b) => { const on = b.dataset.v === val; b.setAttribute('aria-checked', String(on)); b.tabIndex = on ? 0 : -1; if (dis && dis[b.dataset.v] != null) { b.disabled = !!dis[b.dataset.v]; } });
      const none = !(d.dailies_count > 0);
      setSw('media', none ? 'raw' : (d.media_mode === 'dailies' ? 'dailies' : 'raw'), { dailies: none });
      const dly = $('.ln-dly', E.tb); dly.title = none ? 'No dailies yet. SYNC+ plays and links the RAW files until dailies are dropped in or made in DIT+.' : 'Play and link dailies where a clip has them';
      setSw('mc', d.multicam === 'off' ? 'off' : 'auto');
      const u = $('[data-act=undo]', E.tb), r = $('[data-act=redo]', E.tb), lab = d.undo && d.undo.label;
      u.disabled = !canUndo(); r.disabled = !canRedo();
      u.title = canUndo() ? 'Undo' + (lab ? ': ' + lab : '') + (sp ? '' : '. ' + T.undoWin) : 'Nothing to undo';
      $('[data-act=zout]', E.tb).disabled = st.zi <= 0; $('[data-act=zin]', E.tb).disabled = st.zi >= ZOOM.length - 1;
      E.ulink.style.visibility = st.undoOne && canUndo() ? 'visible' : 'hidden';
    }

    /* ----- layout ----- */
    function laneBlocks(t) {
      const sc = st.scale, cs = st.d.clips.filter((c) => c.track === t.id && stateOf(c) !== 'nomatch');
      const items = []; let acc = LPAD, end = 0;
      cs.forEach((c) => {
        const tm = timeOf(c), w = Math.max(MINW, (+c.dur || 0) * sc);
        if (st.order) { items.push({ c, x: acc, w: Math.max(w, 90) }); acc += Math.max(w, 90) + 6; }
        else if (tm != null) { const x = (tm - st.origin) * sc + LPAD; items.push({ c, x: Math.max(LPAD, x), w, early: x < LPAD }); end = Math.max(end, Math.max(LPAD, x) + w); }
        else items.push({ c, x: null, w });
      });
      let tail = (st.order ? acc : end) + 8; items.forEach((it) => { if (it.x == null) { it.x = tail; tail += it.w + 6; } });
      items.sort((a, b) => a.x - b.x);
      const rows = [];                                                     /* greedy sub-rows, two at most */
      items.forEach((it) => { let r = rows.findIndex((e) => e <= it.x + 0.5); if (r < 0) r = rows.length < 2 ? rows.length : 1; rows[r] = it.x + it.w + 2; it.sub = r; });
      items.forEach((it) => { it.subs = Math.max(1, rows.length); });
      return { items, end: Math.max(end, tail - 8) };
    }
    const tip = (c) => [cname(c), STATE[stateOf(c)] + (c.reason ? ' (' + c.reason + ')' : ''), c.hand ? 'Placed by hand' : '', c.bound ? 'Bound to ' + ((trk(c.bound) || {}).name || '') : '', c.other_mac ? 'Placed on this Mac only' : ''].filter(Boolean).join('. ');

    function blockEl(c, it, hgt, compact) {
      const s = stateOf(c), style = it ? `left:${it.x}px;width:${it.w}px;top:${it.subs > 1 ? (it.sub ? Math.round(hgt / 2) + 2 : 3) : 0}px;height:${it.subs > 1 ? Math.round(hgt / 2) - 4 : hgt}px` : '';
      const bound = c.bound ? (trk(c.bound) || {}).name : '';
      const extras = [bound ? 'Bound to ' + bound : '', st.d.media_mode === 'dailies' && c.no_dailies ? 'RAW' : '', c.other_mac ? 'Placed on this Mac only' : '', c.not_confirmed ? 'Not confirmed' : '', c.scratch_only ? 'scratch only' : '', c.changed ? 'Changed since it was added' : ''].filter(Boolean);
      const state = h('span', { class: 'ln-bs', text: [STATE[s]].concat(extras).join(' \u00b7 ') });
      const lockTip = [s === 'locked' ? 'Locked' : '', c.hand ? 'Placed by hand' : ''].filter(Boolean).join(' \u00b7 ');
      const mk = (svg, cls, tip) => { const i = ico(svg, cls); i.setAttribute('title', tip); return i; };
      const b = h('div', { class: `blk s-${s} ${c.pair ? pcOf(c.pair) : ''}${st.sel.has(c.key) ? ' sel' : ''}${it && it.early ? ' early' : ''}${it && it.subs > 1 ? ' two' : ''}${compact ? ' cmp' : ''}`, role: 'gridcell', tabindex: '-1', 'data-key': c.key, 'data-group': c.group || null, 'data-rv': 'b:' + c.key,
        'aria-selected': String(st.sel.has(c.key)), 'aria-label': tip(c), title: tip(c), style },
        h('span', { class: 'ln-bn' }, h('span', { class: 'ln-bt', text: cname(c) }), lockTip ? mk(ICON.lock, 'ln-hl', lockTip) : null, s === 'drift' ? mk(ICON.warn, 'ln-hw', 'Check drift' + (c.reason ? ': ' + c.reason : '')) : null, c.pair ? h('i', { class: 'sw', 'aria-hidden': 'true' }) : null), state);
      return b;
    }

    function paint() {
      const d = st.d; if (!d) return;
      const sx = E.scroll.scrollLeft, sy = E.scroll.scrollTop, act = document.activeElement, actRv = act && host.contains(act) && act.dataset ? act.dataset.rv : null;
      st.narrow = host.clientWidth > 0 && host.clientWidth < 760; host.classList.toggle('ln-narrow', st.narrow);
      E.inner.textContent = ''; E.inner.setAttribute('role', st.narrow ? 'list' : 'grid');
      const cams = kindTracks('video'), snds = kindTracks('sound');
      const info = new Map(); let laneEnd = 0;
      [...cams, ...snds].forEach((t) => { const lb = laneBlocks(t); info.set(t.id, lb); laneEnd = Math.max(laneEnd, lb.end); });
      const viewW = Math.max(200, E.scroll.clientWidth - HDR);
      const W = Math.ceil(Math.max(viewW, laneEnd + 40, (st.endS - st.origin) * st.scale * 1.05 + LPAD));
      if (st.narrow) paintList(cams, snds, info); else paintWide(cams, snds, info, W);
      const hasAny = d.clips.length > 0; E.empty.hidden = hasAny;
      E.empty.classList.toggle('on', !hasAny);
      paintStrips();
      E.scroll.scrollLeft = sx; E.scroll.scrollTop = sy;
      /* roving tabindex: exactly one stop */
      const all = $$('[data-rv]', host); let cur = all.find((x) => x.dataset.rv === st.rv) || all.find((x) => x.dataset.rv === actRv) || all[0];
      all.forEach((x) => { x.tabIndex = x === cur ? 0 : -1; }); if (cur) st.rv = cur.dataset.rv;
      if (actRv && act && !document.contains(act)) { const again = all.find((x) => x.dataset.rv === actRv); if (again) again.focus({ preventScroll: true }); }
    }

    function headerEl(t, rowKey) {
      const ro = (sp ? 'Remove' : 'Hide') + ' track';
      const hd = h('div', { class: 'ln-h', role: 'rowheader', tabindex: '-1', 'data-rv': 'h:' + t.id, 'data-track': t.id, 'aria-label': (t.kind === 'video' ? 'Camera track ' : 'Sound track ') + t.name },
        ico(t.kind === 'video' ? ICON.cam : ICON.mic, 'ln-k'), h('span', { class: 'ln-tn', text: t.name, title: t.name }),
        h('button', { type: 'button', class: 'ln-hm', 'aria-haspopup': 'menu', 'aria-expanded': 'false', 'aria-label': 'Track options for ' + t.name, 'data-hm': t.id, tabindex: '-1' }, ico(ICON.dots)));
      hd.title = t.name + '. F2 renames, Delete removes the track.' + ' ' + ro;
      return hd;
    }
    function paintWide(cams, snds, info, W) {
      const base = st.d.time_base;
      const ruler = h('div', { class: 'ln-row ln-ruler', role: 'row' }, h('div', { class: 'ln-h ln-rh', role: 'columnheader' }, st.order ? 'Clip order' : 'Session time'), h('div', { class: 'ln-t', style: `width:${W}px`, role: 'presentation' }));
      if (!st.order) {
        const steps = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200], step = steps.find((s) => s * st.scale >= 96) || 7200, rt = $('.ln-t', ruler);
        for (let s = Math.ceil(st.origin / step) * step; (s - st.origin) * st.scale < W; s += step) rt.append(h('span', { class: 'tick', style: `left:${Math.round((s - st.origin) * st.scale) + LPAD}px`, text: fmtT(s, base) }));
      }
      E.inner.append(ruler);
      let top = ROWH.sec + 0; const geo = new Map(), rowsIn = [];
      const sec = (t) => h('div', { class: 'ln-sec', role: 'presentation', style: `height:${ROWH.sec}px` }, h('span', { text: t }));
      const lane = (t) => {
        const lb = info.get(t.id), hh = ROWH[t.kind];
        const r = h('div', { class: 'ln-row ln-lane k-' + t.kind, role: 'row', 'data-lane': t.id, 'data-rvrow': t.id, style: `height:${hh}px` }, headerEl(t), h('div', { class: 'ln-t', style: `width:${W}px`, role: 'presentation' }));
        const tt = $('.ln-t', r); lb.items.forEach((it) => tt.append(blockEl(it.c, it, hh - 6, false)));
        r.classList.toggle('over', st.over === t.id); return r;
      };
      const nrow = (k) => {
        const id = k === 'video' ? 'new-video' : 'new-sound';
        return h('div', { class: 'ln-row ln-new', role: 'row', 'data-new': id, 'data-rvrow': id, style: `height:${ROWH[k]}px` },
          h('div', { class: 'ln-h ln-nh', role: 'rowheader', tabindex: '-1', 'data-rv': 'n:' + id, 'aria-label': k === 'video' ? T.newCam : T.newSnd, title: k === 'video' ? T.newCam : T.newSnd }, h('span', { class: 'ln-tn', text: k === 'video' ? 'New camera track' : 'New sound track' })), h('div', { class: 'ln-t', style: `width:${W}px`, role: 'presentation' }));
      };
      E.inner.append(sec('CAMERAS')); top += 0;
      let y = ROWH.sec;
      cams.forEach((t) => { const r = lane(t); E.inner.append(r); geo.set(t.id, { y, h: ROWH.video }); y += ROWH.video; });
      const nc = nrow('video'); E.inner.append(nc); if (st.over === 'new-video') nc.classList.add('over'); y += ROWH.video;
      E.inner.append(sec('SOUND')); y += ROWH.sec;
      snds.forEach((t) => { const r = lane(t); E.inner.append(r); geo.set(t.id, { y, h: ROWH.sound }); y += ROWH.sound; });
      const ns = nrow('sound'); E.inner.append(ns); if (st.over === 'new-sound') ns.classList.add('over');
      /* multicam groups: a thin box around the members, an editable name */
      const gl = h('div', { class: 'ln-groups', style: `left:${HDR}px` }); const gro = new Map();
      cams.forEach((t) => { info.get(t.id).items.forEach((it) => { if (it.c.group) { const g = gro.get(it.c.group) || { x0: 1e9, x1: 0, y0: 1e9, y1: 0 }; const gg = geo.get(t.id); g.x0 = Math.min(g.x0, it.x); g.x1 = Math.max(g.x1, it.x + it.w); g.y0 = Math.min(g.y0, gg.y); g.y1 = Math.max(g.y1, gg.y + gg.h); gro.set(it.c.group, g); } }); });
      gro.forEach((g, gid) => {
        const meta = (st.d.groups || []).find((x) => x.gid === gid) || { gid, name: gid };
        /* a filled BAND, no border: 6 px clear of its blocks on every side, over the row lines (so no divider shows through) and under the blocks, never left of the lanes area (the layer clips it) */
        const bl = Math.max(0, g.x0 - 6);
        gl.append(h('div', { class: 'ln-grp', 'data-gid': gid, style: `left:${bl}px;top:${g.y0 - 3}px;width:${g.x1 + 6 - bl}px;height:${g.y1 - g.y0 + 6}px` }));
        /* the name is a small complete-box chip in the CAMERAS row, its left edge exactly the band's */
        gl.append(h('button', { type: 'button', class: 'ln-gn', 'data-gname': gid, 'data-gid': gid, title: 'Rename the group', text: meta.name || gid, tabindex: '-1', style: `left:${bl}px` }));
      });
      E.inner.append(gl);
      E.inner.style.minWidth = (HDR + W) + 'px'; groupHi();
    }
    function paintList(cams, snds, info) {
      E.inner.style.minWidth = '';
      const mk = (t) => {
        const lb = info.get(t.id), sec = h('div', { class: 'ln-lt', 'data-lane': t.id, 'data-rvrow': t.id, role: 'group', 'aria-label': t.name }, headerEl(t));
        lb.items.forEach((it) => {
          const c = it.c, mv = h('button', { type: 'button', class: 'btn ln-mv', 'data-move': c.key, 'aria-label': 'Move ' + cname(c) + ' to another track', text: 'Move to...' });
          sec.append(h('div', { class: 'ln-lr' }, blockEl(c, null, 44, true), mv));
        });
        return sec;
      };
      E.inner.append(h('div', { class: 'ln-sec', role: 'presentation' }, h('span', { text: 'CAMERAS' })));
      cams.forEach((t) => E.inner.append(mk(t)));
      E.inner.append(h('div', { class: 'ln-sec', role: 'presentation' }, h('span', { text: 'SOUND' })));
      snds.forEach((t) => E.inner.append(mk(t)));
    }
    function paintStrips() {
      const d = st.d, nt = d.clips.filter((c) => (c.track == null || !trk(c.track)) && stateOf(c) !== 'nomatch'), nm = d.clips.filter((c) => stateOf(c) === 'nomatch');
      [['notrack', nt], ['nomatch', nm]].forEach(([id, cs]) => {
        const s = E.sl[id]; s.list.textContent = ''; s.cnt.textContent = cs.length ? String(cs.length) : '';
        if (!cs.length) s.list.append(h('span', { class: 'ln-none', text: T.none }));
        cs.forEach((c) => { const b = blockEl(c, null, 34, true); b.classList.add('sb'); if (id === 'nomatch' && c.reason) b.append(h('span', { class: 'ln-br', text: c.reason })); s.list.append(b); });
      });
    }

    /* ----- selection, focus, roving ----- */
    /* the band of a group is slightly stronger while one of its blocks is hovered or selected (no border, no size change) */
    let hotGid = null;
    function groupHi() {
      const on = new Set([...st.sel].map((k) => (clip(k) || {}).group).filter(Boolean)); if (hotGid) on.add(hotGid);
      $$('.ln-grp, .ln-gn', host).forEach((e) => e.classList.toggle('hi', on.has(e.dataset.gid)));
    }
    host.addEventListener('pointerover', (e) => { const b = e.target.closest && e.target.closest('.blk'); const g = b && b.dataset.group || null; if (g !== hotGid) { hotGid = g; groupHi(); } });
    host.addEventListener('pointerleave', () => { if (hotGid) { hotGid = null; groupHi(); } });
    function setSel(keys, rvKey) {
      st.sel = new Set(keys); setTimeout(groupHi, 0);
      $$('.blk', host).forEach((b) => { const on = st.sel.has(b.dataset.key); b.classList.toggle('sel', on); b.setAttribute('aria-selected', String(on)); });
      if (cfg.onSelect) cfg.onSelect([...st.sel]);
    }
    function rvFocus(el, scroll) {
      if (!el) return; $$('[data-rv]', host).forEach((x) => { x.tabIndex = x === el ? 0 : -1; }); st.rv = el.dataset.rv; el.focus({ preventScroll: !scroll });
      if (scroll) el.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    }
    const byRv = (v) => $$('[data-rv]', host).find((x) => x.dataset.rv === v) || null;
    const rowsOf = () => $$('[data-rvrow]', host).map((r) => $$('[data-rv]', r)).filter((a) => a.length);
    function rvMove(e, el) {
      const rows = rowsOf(); let ri = rows.findIndex((r) => r.includes(el)); if (ri < 0) return false; const ci = rows[ri].indexOf(el);
      const k = e.key; let tgt = null;
      if (k === 'ArrowRight') tgt = rows[ri][ci + 1] || null;
      else if (k === 'ArrowLeft') tgt = rows[ri][ci - 1] || null;
      else if (k === 'Home') tgt = rows[ri][0];
      else if (k === 'End') tgt = rows[ri][rows[ri].length - 1];
      else if (k === 'ArrowDown' || k === 'ArrowUp') {
        const nr = rows[ri + (k === 'ArrowDown' ? 1 : -1)]; if (!nr) return true;
        const cx = el.getBoundingClientRect(); const mid = cx.left + cx.width / 2;
        tgt = el.dataset.rv[0] === 'h' || el.dataset.rv[0] === 'n' ? nr[0] : nr.reduce((a, b) => { const ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect(); return Math.abs(rb.left + rb.width / 2 - mid) < Math.abs(ra.left + ra.width / 2 - mid) ? b : a; });
        if (nr[0] && nr.length > 1 && (nr[0].dataset.rv[0] === 'h')) tgt = (el.dataset.rv[0] === 'h' || el.dataset.rv[0] === 'n') ? nr[0] : (nr.slice(1).length ? nr.slice(1).reduce((a, b) => { const ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect(); return Math.abs(rb.left + rb.width / 2 - mid) < Math.abs(ra.left + ra.width / 2 - mid) ? b : a; }) : nr[0]);
      } else return false;
      if (tgt) rvFocus(tgt, true); return true;
    }

    /* ----- actions ----- */
    async function act(body, o) {
      o = o || {};
      st.busy++;
      let r;
      try { r = await B.op(body); } catch (e) { st.busy--; say(e.message || 'Could not do that.', 'bad'); flush(); return null; }
      if (r && r.error) { st.busy--; say(r.error, 'bad'); flush(); return null; }
      /* DIT+: the answer carries the inverse and redo operations; the page keeps them for this window session (spec 5.4). SYNC+ keeps its Undo on the server (sp_log). */
      if (!sp && r && r.inverse && r.inverse.length) { st.hist.push({ inv: r.inverse, fwd: r.redo || [], label: o.label || '' }); if (st.hist.length > 50) st.hist.shift(); st.redo = []; }
      st.busy--; st.next = null;
      await load();
      const refused = r && r.refused && r.refused.length ? r.refused[0].reason : '';
      if (refused) say(refused, 'bad', !!(r && r.moved));
      else if (o.msg || (r && r.message)) say((r && r.message) || (typeof o.msg === 'function' ? o.msg(r) : o.msg), 'ok', true);       /* the server's own sentence wins (spec 13 wording is applied there) */
      return r || {};
    }
    function flush() { if (!st.busy && st.next) { const n = st.next; st.next = null; apply(n); } }
    async function doUndo(dir) {
      if (dir === 'undo' ? !canUndo() : !canRedo()) return;
      if (isText(document.activeElement)) return;
      st.busy++;
      try {
        if (sp) { const r = await B.undo(dir); if (r && r.error) { say(r.error, 'bad'); st.busy--; return; } }
        else { const from = dir === 'undo' ? st.hist : st.redo, to = dir === 'undo' ? st.redo : st.hist, x = from.pop(); const r = await B.replay(dir === 'undo' ? x.inv : x.fwd); if (r && r.error) { from.push(x); throw new Error(r.error); } to.push(x); }
      } catch (e) { st.busy--; say(e.message || 'Could not undo that.', 'bad'); return; }
      st.busy--; st.next = null; await load(); say(dir === 'undo' ? 'Undone.' : 'Redone.', 'ok', false); toolbar();
    }

    const NEXTNAME = (k) => { const ts = kindTracks(k), base = k === 'video' ? 'Camera ' : 'Sound '; let n = ts.length + 1; while (ts.some((t) => t.name === base + n)) n++; return base + n; };
    async function addTrack(kind) {
      const nm = NEXTNAME(kind);
      const r = await act({ op: 'add', kind, name: nm }, { msg: 'Added ' + nm + '.', inv: (res) => [{ op: 'hide', track: res.track }], label: 'Added ' + nm });
      if (r) { const tid = r.track && r.track.id ? r.track.id : r.track; const t = (st.d.tracks.find((x) => x.id === tid) || st.d.tracks.find((x) => x.name === nm)); if (t) { const el = byRv('h:' + t.id); if (el) rvFocus(el, true); } }
    }
    async function removeTrack(id) {
      const t = trk(id); if (!t) return;
      const n = st.d.clips.filter((c) => c.track === id).length, prev = st.d.clips.filter((c) => c.track === id).map((c) => c.key);
      const had = n ? ` Its ${pl(n, 'clip')} now ${n === 1 ? 'has' : 'have'} no track.` : ' It had no clips.';
      const msg = sp ? `Removed track ${t.name}.${had} Your files are not touched.` : `Hid track ${t.name}.${had}`;
      const hand = st.d.clips.filter((c) => c.track === id && c.hand).map((c) => c.key);
      await act({ op: sp ? 'remove' : 'hide', track: id }, { msg, label: (sp ? 'Removed track ' : 'Hid track ') + t.name, inv: [{ op: 'show', track: id }, ...(hand.length ? [{ op: 'assign', clips: hand, track: id }] : [])] });
      void prev;
    }
    async function renameTrack(id, name, input) {
      const t = trk(id); if (!t) return true; name = name.trim();
      if (name === t.name) return true;
      if (!nameOk(name)) { say(T.names, 'bad'); if (input) input.setAttribute('aria-invalid', 'true'); return false; }
      if (tracks().some((x) => x.id !== id && x.name.toLowerCase() === name.toLowerCase())) { say('Another track is already called ' + name + '.', 'bad'); if (input) input.setAttribute('aria-invalid', 'true'); return false; }
      await act({ op: 'rename', track: id, name }, { msg: `Renamed ${t.name} to ${name}.`, inv: [{ op: 'rename', track: id, name: t.name }], label: 'Renamed ' + t.name });
      return true;
    }
    function startRename(id) {
      const hd = byRv('h:' + id), t = trk(id); if (!hd || !t) return;
      const tn = $('.ln-tn', hd); const inp = h('input', { class: 'ln-ri', value: t.name, 'aria-label': 'Track name', maxlength: '32', spellcheck: 'false', autocomplete: 'off' });
      tn.replaceWith(inp); st.busy++; inp.focus(); inp.select(); let done = false;
      const end = (commit) => {
        if (done) return; done = true;
        const finish = () => { st.busy--; const f = st.next; st.next = null; if (f) apply(f); else paint(); const again = byRv('h:' + id); if (again) rvFocus(again, false); };
        if (!commit) { finish(); return; }
        renameTrack(id, inp.value, inp).then((ok) => { if (ok) finish(); else { done = false; inp.focus(); } });
      };
      inp.addEventListener('keydown', (e) => { e.stopPropagation(); if (e.key === 'Enter') { e.preventDefault(); end(true); } else if (e.key === 'Escape') { e.preventDefault(); end(false); } });
      inp.addEventListener('blur', () => { if (!done) end(inp.value.trim() !== t.name && nameOk(inp.value.trim())); });
    }

    /* The drop rules (spec 4, 5.2, 5.3): a track row INCLUDING its gaps is that track; a new track comes only from the dashed rows. items: [{key, kind, name}] */
    async function dropClips(items, target, from) {
      if (!items.length || !st.d) return;
      const vids = items.filter((i) => i.kind === 'video'), snds = items.filter((i) => i.kind === 'sound'), mixed = vids.length && snds.length;
      const clipsOf = (a) => a.map((i) => i.key);
      const nameOfs = (a) => (a.length === 1 ? a[0].name || a[0].key : pl(a.length, 'clip'));
      if (target === 'new-video' || target === 'new-sound') {
        const calls = [];
        if (vids.length) calls.push(['video', vids]); if (snds.length) calls.push(['sound', snds]);
        const said = [];
        for (const [kind, arr] of calls) {
          const nm = NEXTNAME(kind);
          const r = await act({ op: 'assign', clips: clipsOf(arr), track: kind === 'video' ? 'new-video' : 'new-sound', name: nm }, { inv: (res) => [{ op: 'release', clips: clipsOf(arr) }, { op: 'hide', track: res.track }], label: 'Moved ' + nameOfs(arr) });
          if (r) said.push(`Moved ${nameOfs(arr)} to ${nm}.`);
        }
        if (said.length) say(said.join(' '), 'ok', true); return;
      }
      const t = trk(target); if (!t) return;
      if (from && items.every((i) => (clip(i.key) || {}).track === t.id)) return;                       /* already on that track: nothing to do */
      if (t.kind === 'sound') {
        const bad = vids.length; let note = '';
        if (bad && !snds.length) { say(T.refuse, 'bad'); return; }
        if (bad) note = ' ' + T.refuse;
        const prev = snds.map((i) => ({ key: i.key, track: (clip(i.key) || {}).track || null }));
        const r = await act({ op: 'assign', clips: clipsOf(snds), track: t.id }, { inv: restore(prev), label: 'Moved ' + nameOfs(snds) });
        if (r) say(`Moved ${nameOfs(snds)} to ${t.name}.` + note, bad ? 'bad' : 'ok', true); return;
      }
      /* a camera track */
      const prevV = vids.map((i) => ({ key: i.key, track: (clip(i.key) || {}).track || null }));
      let did = '';
      if (vids.length) { const r = await act({ op: 'assign', clips: clipsOf(vids), track: t.id }, { inv: restore(prevV), label: 'Moved ' + nameOfs(vids) }); if (r) did = `Moved ${nameOfs(vids)} to ${t.name}.`; }
      if (snds.length && !mixed) {                                                                       /* a whole-sound drop is BOUND to the camera */
        const prevS = snds.map((i) => ({ key: i.key, bound: (clip(i.key) || {}).bound || null }));
        const r = await act({ op: 'bind', clips: clipsOf(snds), track: t.id }, { inv: [{ op: 'unbind', clips: clipsOf(snds) }, ...prevS.filter((p) => p.bound).map((p) => ({ op: 'bind', clips: [p.key], track: p.bound }))], label: 'Bound ' + nameOfs(snds) });
        if (r) did = `Sound bound to camera ${t.name}.`;
      }
      if (did) say(did, 'ok', true);
    }
    const restore = (prev) => { const by = new Map(); prev.forEach((p) => { const k = p.track || ''; (by.get(k) || by.set(k, []).get(k)).push(p.key); }); return [...by.entries()].map(([tr, ks]) => (tr ? { op: 'assign', clips: ks, track: tr } : { op: 'release', clips: ks })); };
    const asItems = (keys) => keys.map(clip).filter(Boolean).map((c) => ({ key: c.key, kind: c.kind, name: cname(c) }));

    /* where does a point land? track row (any part) > dashed row > auto */
    function targetAt(x, y) {
      if (!st.d || (!st.d.tracks.length && !st.d.clips.length)) return { auto: true };                 /* an empty session: everything is Auto */
      const el = document.elementFromPoint(x, y); if (!el || !E.wrap.contains(el)) return { auto: true };
      const l = el.closest('[data-lane]'); if (l) return { track: l.dataset.lane };
      const n = el.closest('[data-new]'); if (n) return { track: n.dataset.new };
      const insideLanes = el.closest('.ln-inner'); if (insideLanes) { const last = E.inner.lastElementChild; void last; }
      /* below the last row = a new track of the dropped kind (spec 4) */
      const rows = $$('.ln-row[data-new]', E.inner), ln = rows[rows.length - 1]; if (ln && y > ln.getBoundingClientRect().bottom && E.scroll.getBoundingClientRect().bottom > y) return { track: ln.dataset.new };
      return { auto: true };
    }
    function hint(id) { if (st.over === id) return; st.over = id; $$('.ln-row', E.inner).forEach((r) => r.classList.toggle('over', !!id && (r.dataset.lane === id || r.dataset.new === id))); $$('.ln-lt', E.inner).forEach((r) => r.classList.toggle('over', !!id && r.dataset.lane === id)); }
    function outline(on) { st.outline = !!on; E.wrap.classList.toggle('dropping', !!on); if (!on) hint(null); }

    /* ----- the clip drawer ----- */
    function openClip(key, back) {
      const c = clip(key); if (!c) return;
      if (st.drawer) st.drawer.close(true);
      if (!st.sel.has(key)) setSel([key]);
      const dr = drawer({ title: cname(c), back: back || document.activeElement, onclose: () => { st.drawer = null; } });
      st.drawer = dr; const bd = dr.body;
      const sect = (t, ...k) => h('section', { class: 'dwr-sec' }, h('h3', { text: t }), ...k);
      const s = stateOf(c), t = trk(c.track);
      const th = cfg.thumb ? cfg.thumb(c) : null;
      const ratios = (window.DITPlayer && DITPlayer.ratios) ? DITPlayer.ratios : [];
      const pvMsg = h('p', { class: 'dwr-n', 'data-pvmsg': '' });
      const pv = h('div', { class: 'ln-pv' }, th ? h('img', { alt: '', src: th, loading: 'lazy' }) : h('div', { class: 'ln-pvn', text: 'No preview' }), h('div', { class: 'ln-fl', 'data-fl': '', hidden: true }));
      if (cfg.play) cfg.play(c).then((j) => {                                  /* GET /clip/<key>/play: read-only, nothing is transcoded or written */
        if (!j || !dr.el.isConnected) return; const old = pv.firstElementChild; let el = null;
        if (j.playable && j.url) { el = h(c.kind === 'sound' ? 'audio' : 'video', { class: 'ln-pvm', controls: '', preload: 'metadata', src: j.url, poster: c.kind === 'sound' ? null : (j.poster || null), 'aria-label': 'Preview of ' + cname(c) }); }
        else if (j.poster) el = h('img', { alt: 'A still frame of ' + cname(c), src: j.poster });
        if (el) old.replaceWith(el); pvMsg.textContent = j.message || (j.fallback ? 'No dailies for this clip: showing RAW.' : '');
      }).catch(() => {});
      const sel = ratios.length ? h('select', { class: 'ln-rt', 'aria-label': 'Frame line', 'data-rt': '' }, h('option', { value: '', text: 'No frame line' }), ratios.map(([n]) => h('option', { value: n, text: n }))) : null;
      if (sel) sel.addEventListener('change', () => { const r = ratios.find((x) => x[0] === sel.value), fl = $('.ln-fl', pv); fl.className = 'ln-fl ' + (r ? r[2] : ''); fl.style.aspectRatio = r ? String(r[1]) : ''; fl.hidden = !r; });
      bd.append(sect('Preview', pv, pvMsg, sel ? h('div', { class: 'ln-pvc' }, h('label', { text: 'Frame line' }), sel) : null,
        h('p', { class: 'dwr-n', text: (st.d.media_mode === 'dailies' && !c.no_dailies ? 'Dailies' : 'RAW') + (c.no_dailies && st.d.media_mode === 'dailies' ? ': no dailies for this clip, playing RAW.' : '') })));
      const facts = h('dl', { class: 'dwr-kv' }); const kv = (k, v) => { if (v == null || v === '') return; facts.append(h('dt', { text: k }), h('dd', { text: v })); };
      kv('State', STATE[s] + (c.reason ? ' (' + c.reason + ')' : '')); kv('Track', t ? t.name : T.noTrack); kv('Kind', c.kind === 'video' ? 'Picture' : 'Sound'); kv('Duration', c.dur ? fmtT(c.dur, null) : ''); kv('Timecode', c.tc);
      bd.append(sect('Checks', facts, c.other_mac ? h('p', { class: 'dwr-n', text: 'Placed on this Mac only' }) : null));
      const hold = h('div', { class: 'dwr-act' });
      if (c.hand) hold.append(h('button', { type: 'button', class: 'btn', 'data-rel': c.key, text: 'Release to automatic' }));
      if (c.bound) hold.append(h('button', { type: 'button', class: 'btn', 'data-unbind': c.key, text: 'Unbind' }));
      if (c.is_dailies) hold.append(h('button', { type: 'button', class: 'btn', 'data-picture': c.key, text: 'Treat as picture' }));
      if (sp && c.kind === 'video' && st.d.clips.some((x) => x.kind === 'video' && x.key !== c.key)) hold.append(h('button', { type: 'button', class: 'btn', 'data-dly': c.key, text: 'Treat as dailies of...' }));
      if (c.group) hold.append(h('button', { type: 'button', class: 'btn', 'data-split': c.key, text: 'Split out of group' }), h('button', { type: 'button', class: 'btn', 'data-grel': c.group, text: 'Release to automatic' }));
      if (hold.children.length) bd.append(sect('Placement', c.hand ? h('p', { class: 'dwr-n' }, ico(ICON.lock), 'Placed by hand') : null, c.bound ? h('p', { class: 'dwr-n', text: 'Bound to ' + ((trk(c.bound) || {}).name || '') }) : null, hold));
      if (c.kind === 'video' && c.link) {
        const nu = h('div', { class: 'dwr-act' }, h('button', { type: 'button', class: 'btn', 'data-nudge': '-1', 'aria-label': 'Nudge the sound one frame earlier', text: '−1 fr' }), h('button', { type: 'button', class: 'btn', 'data-nudge': '1', 'aria-label': 'Nudge the sound one frame later', text: '+1 fr' }));
        bd.append(sect('Sound link', h('p', { class: 'dwr-n', 'data-linkline': '', text: linkText(c.link) }), nu));
      }
      if ((c.channels || []).length) {
        /* Channel names: one field per channel, a scope choice (complete-box segmented), "On in exports", Reset, an in-page message with its own Undo. The refs come from the server (name_refs); "This recorder" is not offered when it is null. */
        const refs = c.name_refs || {}, scopes = [['file', 'This file']].concat(refs.roll ? [['roll', 'This roll']] : [], refs.recorder ? [['recorder', 'This recorder']] : []);
        const WHERE = { file: 'in this file', roll: 'in every file of this roll', recorder: 'on every file of this recorder' };
        let scope = 'file';
        const seg = h('div', { class: 'ln-seg ln-chseg', role: 'radiogroup', 'aria-label': 'Rename applies to' }, scopes.map(([v, t]) => h('button', { type: 'button', class: 'ln-c', role: 'radio', 'aria-checked': String(v === scope), tabindex: v === scope ? '0' : '-1', 'data-scope': v, text: t })));
        const rowsEl = h('div', { class: 'ln-ch', 'data-chrows': '' }), chMsg = h('p', { class: 'dwr-n ln-chmsg', role: 'status', 'aria-live': 'polite' });
        const paintCh = () => {
          const cur = clip(c.key) || c; rowsEl.textContent = '';
          (cur.channels || []).forEach((ch, i) => {
            const n = ch.ch != null ? ch.ch : i + 1, id = 'chn-' + i;
            rowsEl.append(h('div', { class: 'fr keep ln-fr', 'data-fr': '' }, h('label', { class: 'fr-l', for: id, text: 'Channel ' + n }),
              h('div', { class: 'fr-c' }, h('input', { id, 'data-chn': i, value: ch.name || '', maxlength: '32', spellcheck: 'false', autocomplete: 'off' }),
                h('button', { type: 'button', class: 'btn ln-on', 'data-chon': i, 'aria-pressed': String(ch.on !== false), text: 'On in exports' }),
                h('button', { type: 'button', class: 'btn', 'data-chreset': i, 'aria-label': 'Reset the name of channel ' + n, text: 'Reset' })),
              h('div', { class: 'fr-h', id: id + '-h' })));
          });
        };
        paintCh();
        seg.addEventListener('click', (e) => { const b = e.target.closest('[data-scope]'); if (!b) return; scope = b.dataset.scope; $$('[data-scope]', seg).forEach((x) => { const on = x === b; x.setAttribute('aria-checked', String(on)); x.tabIndex = on ? 0 : -1; }); });
        seg.addEventListener('keydown', (e) => { if (!['ArrowRight', 'ArrowLeft'].includes(e.key)) return; e.preventDefault(); const bs = $$('[data-scope]', seg), i = bs.indexOf(document.activeElement); const n = bs[(i + (e.key === 'ArrowRight' ? 1 : -1) + bs.length) % bs.length]; n.focus(); n.click(); });
        const chNum = (idx) => { const cur = clip(c.key) || c, ch = cur.channels[idx]; return ch.ch != null ? ch.ch : idx + 1; };
        const saveCh = async (body, idx, msgText) => {
          const cur = clip(c.key) || c, was = (cur.channels[idx] || {}).name || '', n = chNum(idx);
          const r = await act(Object.assign({ op: 'channel', clip: c.key, ch: n, scope }, body), {});
          if (!r) return false; paintCh();
          const prev = r.previous && typeof r.previous === 'object' ? (r.previous.name || '') : (typeof r.previous === 'string' ? r.previous : was), tail = (r.overridden_by || r.mixer_wrote) ? ' Some files keep the name the mixer wrote.' : '';
          const text = (r.message || msgText) + tail;
          say(text, 'ok'); chMsg.textContent = text + ' ';                          /* the drawer is modal: the message AND its Undo live inside it */
          if (body.name !== undefined) { const ub = h('button', { type: 'button', class: 'ln-sl', text: 'Undo' }); ub.addEventListener('click', async () => { const u = await act({ op: 'channel', clip: c.key, ch: n, scope, name: prev }, {}); if (u) { paintCh(); const t2 = 'Channel ' + n + ' is back to ' + (prev || 'its default name') + '.'; say(t2, 'ok'); chMsg.textContent = t2; } }); chMsg.append(ub); }
          return true;
        };
        bd.append(sect('Channel names', h('p', { class: 'dwr-n ln-chn', text: 'Used as track names in your export' }), h('div', { class: 'ln-ap' }, h('span', { class: 'ln-gl', text: 'Applies to' }), seg), rowsEl, chMsg));
        bd.addEventListener('click', (e) => {
          const on = e.target.closest('[data-chon]'), rs = e.target.closest('[data-chreset]');
          if (on) { const i = +on.dataset.chon, v = on.getAttribute('aria-pressed') !== 'true'; on.setAttribute('aria-pressed', String(v)); saveCh({ on: v }, i, 'Channel ' + chNum(i) + (v ? ' is on in exports.' : ' is off in exports.')); }
          else if (rs) { const i = +rs.dataset.chreset; saveCh({ name: '' }, i, 'Channel ' + chNum(i) + ' is back to its default name.'); }
        });
        bd.addEventListener('change', (e) => {
          const inp = e.target.closest('[data-chn]'); if (!inp) return; const v = inp.value.trim(), idx = +inp.dataset.chn, hint = $('#' + inp.id + '-h', bd);
          if (v && !nameOk(v)) { inp.setAttribute('aria-invalid', 'true'); if (hint) hint.textContent = T.names; say(T.names, 'bad'); return; }
          inp.removeAttribute('aria-invalid'); if (hint) hint.textContent = '';
          saveCh({ name: v }, idx, v ? 'Channel ' + chNum(idx) + ' is called ' + v + ' ' + WHERE[scope] + '.' : 'Channel ' + chNum(idx) + ' is back to its default name.');
        });
      }
      bd.addEventListener('click', async (e) => {
        const b = e.target.closest('button'); if (!b) return;
        if (b.dataset.rel) { await act({ op: 'release', clips: [b.dataset.rel] }, { msg: 'Released to automatic.', inv: [{ op: 'assign', clips: [b.dataset.rel], track: c.track }], label: 'Released' }); dr.close(true); }
        else if (b.dataset.unbind) { await act({ op: 'unbind', clips: [b.dataset.unbind] }, { msg: 'Unbound.', inv: [{ op: 'bind', clips: [b.dataset.unbind], track: c.bound }], label: 'Unbound' }); dr.close(true); }
        else if (b.dataset.picture) { await act({ op: 'dailies', clip: c.key, as: 'picture' }, { msg: 'Treated as picture.' }); dr.close(true); }
        else if (b.dataset.dly) { const opts = st.d.clips.filter((x) => x.kind === 'video' && x.key !== c.key); menu(b, opts.map((o) => ({ label: o.name || o.key, act: async () => { await act({ op: 'dailies', clip: c.key, as: 'dailies', of: o.key }, { msg: 'Treated as dailies of ' + (o.name || o.key) + '.' }); dr.close(true); } })), { label: 'Dailies of' }); }
        else if (b.dataset.split) { await act({ op: 'split', clip: c.key }, { msg: cname(c) + ' is out of the group.' }); dr.close(true); }
        else if (b.dataset.grel) { await act({ op: 'group-release', group: b.dataset.grel }, { msg: 'The group is automatic again.' }); dr.close(true); }
        else if (b.dataset.nudge) { const n = +b.dataset.nudge; const r = await act({ op: 'nudge', clip: c.key, frames: n }, { msg: 'Offset set by hand: locked against the automatic matching' }); if (r) { const nc = clip(c.key), p = $('[data-linkline]', bd); if (nc && nc.link && p) p.textContent = linkText(nc.link); } }       /* the line follows the nudge (same text slot, one line: nothing around it moves) */
      });
      return dr;
    }

    /* ----- menus ----- */
    function moveMenu(anchor, keys) {
      const items = asItems(keys); if (!items.length) return;
      const tr = tracks().slice().sort((a, b) => (a.kind === b.kind ? (a.pos || 0) - (b.pos || 0) : a.kind === 'video' ? -1 : 1));
      menu(anchor, tr.map((t) => ({ label: t.name + (t.kind === 'sound' ? ' (sound)' : ''), id: t.id, act: () => dropClips(items, t.id, true).then(() => { const k = items[0].key; const el = $('[data-key="' + (window.CSS && CSS.escape ? CSS.escape(k) : k) + '"]', host); if (el) rvFocus(el, true); }) })), { label: 'Move to' });
    }
    function selMenu(anchor) {
      const ks = [...st.sel]; const sc = ks.map(clip).filter(Boolean); const one = sc.length === 1 ? sc[0] : null;
      menu(anchor, [
        { label: 'Details', id: 'details', disabled: !one, act: () => one && openClip(one.key, anchor) },
        { label: 'Move to...', id: 'move', disabled: !ks.length, act: () => setTimeout(() => moveMenu(anchor, ks), 0) },
        '-',
        { label: 'Group selected clips', id: 'group', disabled: sc.filter((c) => c.kind === 'video').length < 2, act: () => act({ op: 'group', clips: sc.filter((c) => c.kind === 'video').map((c) => c.key) }, { msg: 'Grouped ' + pl(sc.filter((c) => c.kind === 'video').length, 'clip') + '.' }) },
        { label: 'Split out of group', id: 'split', disabled: !sc.some((c) => c.group), act: () => act({ op: 'split', clip: (sc.find((c) => c.group) || {}).key }, { msg: 'Out of the group.' }) },
        { label: 'Release to automatic', id: 'release', disabled: !sc.some((c) => c.hand), act: () => { const hh = sc.filter((c) => c.hand); return act({ op: 'release', clips: hh.map((c) => c.key) }, { msg: 'Released to automatic.', inv: restore(hh.map((c) => ({ key: c.key, track: c.track }))), label: 'Released' }); } },
        '-',
        { label: 'Sort clips without a track', id: 'sort', act: () => act({ op: 'sort' }, { msg: 'Sorted the clips without a track.' }) },
        ...(cfg.menuExtra || [])
      ], { label: 'More' });
    }
    function trackMenu(anchor, id) {
      const t = trk(id); if (!t) return;
      menu(anchor, [
        { label: 'Rename', id: 'rename', act: () => setTimeout(() => startRename(id), 0) },
        sp ? { label: 'Add files to this track...', id: 'addto', act: () => cfg.addFiles && cfg.addFiles(id) } : null,
        { label: 'Remove track', id: 'remove', act: () => removeTrack(id) }
      ].filter(Boolean), { label: 'Track options for ' + t.name });
    }
    function shortcuts() {
      const rows = [['Arrow keys', 'Move between tracks and clips'], ['Click', 'Select a clip (Shift or Cmd adds)'], ['Enter or double-click', 'Open the details'], ['M', 'Move the selected clips to a track'], ['F2', 'Rename the focused track'],
        ['Delete', 'Remove the focused track (never Backspace)'], ['Cmd-Z, Shift-Cmd-Z', 'Undo, Redo'], ['?', 'This list'], ['Esc', 'Close a menu or the details']];
      if (typeof KIT !== 'undefined') { const d = KIT.dialog({ title: 'Keyboard shortcuts', html: '<dl class="ln-sk"></dl><div class="dlg-foot"><button type="button" class="btn pri" data-sk-x>Close</button></div>' }); const dl = $('.ln-sk', d.el); rows.forEach(([k, v]) => dl.append(h('dt', { text: k }), h('dd', { text: v }))); $('[data-sk-x]', d.el).addEventListener('click', d.close); }
    }

    /* ----- events ----- */
    host.addEventListener('click', (e) => {
      const b = e.target.closest('[data-act]');
      if (b && E.tb.contains(b) || (b && E.sbar.contains(b)) || (b && E.empty.contains(b))) {
        const a = b.dataset.act;
        if (a === 'undo') doUndo('undo'); else if (a === 'redo') doUndo('redo');
        else if (a === 'zin' || a === 'zout') { st.zi = Math.max(0, Math.min(ZOOM.length - 1, st.zi + (a === 'zin' ? 1 : -1))); st.scale = ZOOM[st.zi]; paint(); toolbar(); }
        else if (a === 'fit') { computeExtent(st.d, true); const vw = Math.max(200, E.scroll.clientWidth - HDR - 24), span = Math.max(1, st.endS - st.origin); st.scale = Math.max(0.05, Math.min(64, vw / span)); st.zi = ZOOM.findIndex((z) => z >= st.scale); if (st.zi < 0) st.zi = ZOOM.length - 1; paint(); toolbar(); E.scroll.scrollLeft = 0; }
        else if (a === 'addtrack') menu(b, [{ label: 'Add camera track', act: () => addTrack('video') }, { label: 'Add sound track', act: () => addTrack('sound') }], { label: 'Add track' });
        else if (a === 'selmenu') selMenu(b);
        else if (a === 'addfiles') cfg.addFiles && cfg.addFiles(null); else if (a === 'addfolder') cfg.addFolder && cfg.addFolder(); else if (a === 'export') cfg.onExport && cfg.onExport();
        return;
      }
      const sw = e.target.closest('[data-sw] button');
      if (sw && !sw.disabled) { const id = sw.closest('[data-sw]').dataset.sw, v = sw.dataset.v; if (id === 'media') setMedia(v); else setMc(v); return; }
      const hm = e.target.closest('[data-hm]'); if (hm) { trackMenu(hm, hm.dataset.hm); return; }
      const mv = e.target.closest('[data-move]'); if (mv) { moveMenu(mv, [mv.dataset.move]); return; }
      const gn = e.target.closest('[data-gname]'); if (gn) { startGroupRename(gn); return; }
      const nh = e.target.closest('[data-rv^="n:"]'); if (nh) { addTrack(nh.dataset.rv === 'n:new-video' ? 'video' : 'sound'); return; }
      const bl = e.target.closest('.blk');
      if (bl && !st.drag) {
        const k = bl.dataset.key;
        if (e.metaKey || e.ctrlKey || e.shiftKey) { const s = new Set(st.sel); s.has(k) ? s.delete(k) : s.add(k); setSel([...s]); } else setSel([k]);
        rvFocus(bl, false); toolbar(); return;
      }
      const hd = e.target.closest('.ln-h[data-rv]'); if (hd) rvFocus(hd, false);
    });
    host.addEventListener('dblclick', (e) => { const bl = e.target.closest('.blk'); if (bl) openClip(bl.dataset.key, bl); });
    host.addEventListener('focusin', (e) => { const x = e.target.closest && e.target.closest('[data-rv]'); if (x && x.dataset.rv !== st.rv) { $$('[data-rv]', host).forEach((y) => { y.tabIndex = y === x ? 0 : -1; }); st.rv = x.dataset.rv; } });
    host.addEventListener('keydown', (e) => {
      const el = e.target; if (isText(el)) return;
      if (el.closest && el.closest('[data-sw]')) { if (['ArrowRight', 'ArrowLeft', 'ArrowDown', 'ArrowUp'].includes(e.key)) { e.preventDefault(); const bs = $$('button:not([disabled])', el.closest('[data-sw]')), i = bs.indexOf(el); const n = bs[(i + (e.key === 'ArrowRight' || e.key === 'ArrowDown' ? 1 : -1) + bs.length) % bs.length]; n.focus(); n.click(); } return; }
      const rv = el.closest && el.closest('[data-rv]');
      if (e.key === '?' && !e.metaKey && !e.ctrlKey) { e.preventDefault(); shortcuts(); return; }
      if (!rv) return;
      const kind = rv.dataset.rv[0], id = rv.dataset.rv.slice(2);
      if (['ArrowRight', 'ArrowLeft', 'ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) { e.preventDefault(); rvMove(e, rv); return; }
      if (e.key === 'Enter') { e.preventDefault(); if (kind === 'b') { openClip(id, rv); } else if (kind === 'n') addTrack(id === 'new-video' ? 'video' : 'sound'); else if (kind === 'h') { const hm = $('[data-hm]', rv); if (hm) trackMenu(hm, id); } return; }
      if (e.key === ' ' && kind === 'b') { e.preventDefault(); const s = new Set(st.sel); s.has(id) ? s.delete(id) : s.add(id); setSel([...s]); toolbar(); return; }
      if ((e.key === 'm' || e.key === 'M') && kind === 'b' && !e.metaKey && !e.ctrlKey) { e.preventDefault(); const ks = st.sel.has(id) ? [...st.sel] : [id]; if (!st.sel.has(id)) setSel([id]); moveMenu(rv, ks); return; }
      if (e.key === 'F2' && kind === 'h') { e.preventDefault(); startRename(id); return; }
      if (e.key === 'Delete' && kind === 'h') { e.preventDefault(); removeTrack(id); return; }
      if ((e.key === 'a' || e.key === 'A') && (e.metaKey || e.ctrlKey) && kind === 'b') { e.preventDefault(); setSel(st.d.clips.map((c) => c.key)); toolbar(); }
    });
    function startGroupRename(btn) {
      const gid = btn.dataset.gname, inp = h('input', { class: 'ln-gi', value: btn.textContent, 'aria-label': 'Group name', maxlength: '32', spellcheck: 'false', style: btn.getAttribute('style') }); btn.replaceWith(inp); st.busy++; inp.focus(); inp.select(); let done = false;
      const end = async (commit) => { if (done) return; done = true; const v = inp.value.trim(); st.busy--; if (commit && v && nameOk(v)) await act({ op: 'group-rename', group: gid, name: v }, { msg: 'Group name saved.' }); else { st.next = null; paint(); } };
      inp.addEventListener('keydown', (e) => { e.stopPropagation(); if (e.key === 'Enter') { e.preventDefault(); end(true); } else if (e.key === 'Escape') { e.preventDefault(); end(false); } });
      inp.addEventListener('blur', () => end(false));
    }
    async function setMedia(v) { if (st.d.media_mode === v) return; const r = await act({ op: 'media', value: v }, {}); if (r) { const n = st.d.clips.filter((c) => c.no_dailies).length; say(v === 'dailies' && n ? `${pl(n, 'clip')} ${n === 1 ? 'has' : 'have'} no dailies: playing RAW.` : v === 'raw' ? 'Playing RAW.' : 'Playing dailies.', 'ok'); } }
    async function setMc(v) { if (st.d.multicam === v) return; await act({ op: 'multicam', value: v }, { msg: v === 'off' ? 'Multicam is off.' : 'Multicam is automatic.' }); }

    /* pointer drag between tracks (blocks and the selection) */
    host.addEventListener('pointerdown', (e) => {
      const bl = e.target.closest('.blk'); if (!bl || e.button !== 0 || isText(e.target) || e.target.closest('button')) return;
      st.drag = { key: bl.dataset.key, x: e.clientX, y: e.clientY, on: false, ghost: null };
      const move = (ev) => {
        const dg = st.drag; if (!dg) return;
        if (!dg.on) { if (Math.hypot(ev.clientX - dg.x, ev.clientY - dg.y) < 5) return; dg.on = true; st.busy++; if (!st.sel.has(dg.key)) setSel([dg.key]);
          dg.ghost = h('div', { class: 'ln-ghost', text: st.sel.size > 1 ? pl(st.sel.size, 'clip') : cname(clip(dg.key) || { key: dg.key }) }); document.body.append(dg.ghost); document.body.classList.add('ln-dragging'); }
        dg.ghost.style.left = (ev.clientX + 12) + 'px'; dg.ghost.style.top = (ev.clientY + 8) + 'px';
        dg.ghost.style.display = 'none'; const tg = targetAt(ev.clientX, ev.clientY); dg.ghost.style.display = ''; dg.t = tg; hint(tg.track || null);
      };
      const up = async (ev) => {
        document.removeEventListener('pointermove', move, true); document.removeEventListener('pointerup', up, true); document.removeEventListener('keydown', esc, true);
        const dg = st.drag; if (!dg) return; if (dg.ghost) dg.ghost.remove(); document.body.classList.remove('ln-dragging'); hint(null);
        if (dg.on) { st.busy--; const tg = dg.t; const keys = [...st.sel]; setTimeout(() => { st.drag = null; }, 0); if (tg && tg.track) await dropClips(asItems(keys), tg.track, true); else flush(); } else st.drag = null;
      };
      const esc = (ev) => { if (ev.key === 'Escape' && st.drag && st.drag.on) { ev.stopPropagation(); st.drag.t = null; up(ev); } };
      document.addEventListener('pointermove', move, true); document.addEventListener('pointerup', up, true); document.addEventListener('keydown', esc, true);
    });
    /* HTML5 drag from the clip browser (clip keys only, never paths) */
    host.addEventListener('dragover', (e) => { if (!api.dragItems(e)) return; e.preventDefault(); e.dataTransfer.dropEffect = 'move'; const tg = targetAt(e.clientX, e.clientY); hint(tg.track || null); });
    host.addEventListener('dragleave', (e) => { if (!host.contains(e.relatedTarget)) hint(null); });
    host.addEventListener('drop', (e) => { const it = api.dragItems(e); if (!it) return; e.preventDefault(); const tg = targetAt(e.clientX, e.clientY); hint(null); if (tg.track) dropClips(it, tg.track, false); });
    new ResizeObserver(() => { const n = host.clientWidth > 0 && host.clientWidth < 760; if (st.d && n !== st.narrow && !st.busy) paint(); }).observe(host);

    const api = {
      el: host, state: () => st, load, apply, say, setSel, openClip, dropClips, targetAt, hint, outline, drawer, menu, doUndo, removeTrack, addTrack, renameTrack, startRename, paint, toolbar,
      dragItems: (e) => { const dt = e.dataTransfer; if (!dt || ![...(dt.types || [])].includes('application/x-dit-clips')) return null; if (DITLanes.dragged) return DITLanes.dragged; try { return JSON.parse(dt.getData('application/x-dit-clips')); } catch (x) { return null; } },
      statusRight: () => E.right, T, destroy: () => { clearTimeout(st.timer); host.textContent = ''; }, E
    };
    /* Cmd-Z / Shift-Cmd-Z: the session Undo; a focused text field (a rename, a path) keeps the key for its own text (spec 3) */
    const kz = (e) => {
      if (cfg.undoKeys === false || !host.isConnected || !(e.metaKey || e.ctrlKey) || e.altKey || e.key.toLowerCase() !== 'z') return;
      if (isText(document.activeElement) || document.querySelector('.dlg-bg')) return;
      e.preventDefault(); doUndo(e.shiftKey ? 'redo' : 'undo');
    };
    document.addEventListener('keydown', kz);
    const baseDestroy = api.destroy; api.destroy = () => { document.removeEventListener('keydown', kz); baseDestroy(); };
    frame(); toolbar(); say('');
    if (cfg.initial) apply(cfg.initial); else load();
    return api;
  }
  return { create, drawer, menu, h, T, STATE, pl, nameOk, ZOOM, dragged: null };
})();
