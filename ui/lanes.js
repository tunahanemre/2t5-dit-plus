'use strict';
/* LANES (2T5 SYNC+ and the DIT+ Sync tab, spec 2026-11-09-dit-sync-plus-standalone-spec.md, v2). ONE component, two apps:
     DITLanes.create(host, cfg) -> handle.   cfg.mode 'sp' (SYNC+: private session, Remove track) | 'dit' (DIT+ project: Hide track, Undo covers this window session).
   cfg.backend = { load() -> payload, op(body) -> {ok, error?, ...}, undo(dir) -> {ok} (sp only) }. The wire shapes live in ONE place per app (sync-plus.js, sync-tab.js).
   Payload: { session:{id,name}, media_mode:'raw'|'dailies', dailies_count, multicam:'auto'|'off', time_base?, tracks:[{id,kind:'video'|'sound',name,pos}],
              clips:[{key,name,kind,track|null,t|null,t_own|null,dur,state,reason,hand,bound,group,pair,no_dailies,other_mac,offline,link,channels[],dailies_candidates[],is_dailies}],
              groups:[{gid,name}], undo:{can_undo,can_redo,label} }.
   Layout contract (house rule: nothing on the page may jump): a fixed scale per zoom step; Fit only on press; the origin is frozen when a session loads, the extent only grows to the right;
   a block being matched is PENDING and moves once, when its result is final; polling re-renders only when the payload changed and never while a drag, rename, menu or field is active; no auto-scroll.
   VISUAL SYNC ("sync and move clips in their tracks visually like PluralEyes"): every clip is drawn on a track. A clip whose track is null (or gone) sits on the FIRST track of its kind; there are no No track / No match strips.
   A clip that cannot be synced (state nomatch / notsynced) stays on its track as a solid RED box (the danger token); its tooltip and the inspector say why. When a new payload changes where clips are drawn, the clips SLIDE there (FLIP: measure,
   invert, play; Web Animations on transform only; ~520 ms ease-out; all at once as one wave). Nothing slides while a drag, rename, menu or field is active (the payload is queued and applied after), with prefers-reduced-motion, in the phone list,
   for a kind whose "Let Sync reorder clips" is off, or when the payload carries no change of place. Optional per-clip fields prev_track / prev_t (where the clip was before the last sync) are used when the old payload does not have the clip.
   Sync options menu (per kind, video = camera tracks, sound = sound tracks): "Let Sync reorder clips" (default on). Payload: options:{video:{reorder},sound:{reorder}}; op {op:'sync-option', kind, option:'reorder', value}.
   ("Move unsynced clips to the end of the timeline" is an EXPORT option, in the export drawer, not here.)
   FOLDER DRAG: folderDrag({name, video, sound}) opens a dashed ghost track "Add a new track: <folder>" directly under the hovered track (same kind, it moves with the drag). Dropping ON the ghost makes a track named after the folder at that spot;
   dropping on a track's row (header or timeline, which lights up) adds the clips and renames the track; anywhere else does nothing. A track is also added with the + in the CAMERAS / SOUND headers.
   Names are put on the page with textContent only (spec 10, sec-8): this file builds the DOM with h(), never innerHTML for a name.
   Look A: radius 0, no one-sided stripes, complete boxes, solid cyan for the selected switch; tokens from app.css. Wording: spec 13, US spelling. */
const DITLanes = (() => {
  const LPAD = 8, HDR = 176, ROWH = { video: 56, sound: 44, new: 40, sec: 22 }, MINW = 44, ZOOM = [0.25, 0.5, 1, 2, 4, 8, 16, 32], Z0 = 4;
  /* TIMELINE (fix/sync-zoom-window-token, Resolve's Edit page as the model): a continuous scale in px per second from Fit (the whole session) down to frame level (PXF px per frame), track heights (S / M / L presets, drag a lane's
     bottom edge), single-frame ruler ticks with HH:MM:SS:FF, a frame-snapped playhead, filmstrip bars for picture and a waveform per channel for sound. Heights are kept per Mac and per user (DITLayout 'lanes', browser cache). */
  const HPRE = { s: { video: 40, sound: 32 }, m: { video: 56, sound: 44 }, l: { video: 96, sound: 124 } }, HMIN = 28, HMAX = 260, PXF = 80, FPS0 = 25, TICKM = 400, DECM = 300;
  const LSKEY = 'dit-lanes-h';
  const lsLoad = () => {
    try {
      const v = (typeof DITLayout !== 'undefined' && DITLayout.get) ? DITLayout.get('lanes') : null;
      if (v && typeof v === 'object' && Object.keys(v).length) return v;
      return JSON.parse(localStorage.getItem(LSKEY) || '{}') || {};
    } catch (e) { return {}; }
  };
  const lsSave = (v) => {
    try { localStorage.setItem(LSKEY, JSON.stringify(v)); } catch (e) { /* private mode */ }
    try { if (typeof DITLayout !== 'undefined' && DITLayout.set) DITLayout.set('lanes', v); } catch (e) { /* older server: the browser cache keeps it */ }
  };
  const T = {
    newCam: 'Drop here for a new camera track', newSnd: 'Drop here for a new sound track', dropAuto: 'Drop to sort automatically',
    refuse: 'Sound tracks hold sound only. Drop picture on a camera track.', none: 'None', noTrack: 'No track', noMatch: 'No match',
    emptySp: 'Drop video and sound files or folders here.',
    notYet: 'Not synced yet',
    emptyDit: 'No clips on tracks yet. Drag clips from the clip browser onto a track.',
    names: 'Track names can have 1 to 32 characters and cannot include / \\ : * ? " < > | % ; = [ ] , \' or .',
    undoWin: 'Undo covers this window session.'
  };
  const STATE = { matched: 'Matched', locked: 'Locked', drift: 'Check drift', candidates: 'Candidates', pending: 'Matching', notsynced: 'Not synced', nomatch: 'No match', offline: 'Media Offline' };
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
    plus: '<svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="square" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>',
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
  const defaultOpts = () => ({ video: { reorder: true }, sound: { reorder: true } });
  const SLIDE_MS = 520, WAVE_MS = 14, WAVE_MAX = 240, EASE = 'cubic-bezier(.22,1,.36,1)', GHOST_MS = 200, MAXFLY = 150;
  const reduced = () => { try { return matchMedia('(prefers-reduced-motion:reduce)').matches; } catch (e) { return true; } };
  const SYNC_OPS = ['sync', 'sort', 'media', 'multicam'];                              /* operations whose result is a Sync: their moves slide */
  const RED = { nomatch: 1, notsynced: 1 };                                    /* states that stay on their track as a solid red box */
  const cleanName = (s) => String(s || '').replace(/[\/\\:*?"<>|%;=\[\],'.]/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 32).trim();
  const cssq = (s) => (window.CSS && CSS.escape ? CSS.escape(s) : String(s).replace(/["\\]/g, '\\$&'));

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
      if (it.heading) { m.append(h('div', { class: 'ln-mh', role: 'presentation', text: it.heading })); return; }
      const chk = 'checked' in it;                                                                          /* a check item: role menuitemcheckbox, the mark is drawn by CSS (the label stays plain text) */
      const b = h('button', { type: 'button', role: chk ? 'menuitemcheckbox' : 'menuitem', 'aria-checked': chk ? String(!!it.checked) : null, class: 'ln-mi' + (chk ? ' ln-mc' : ''), text: it.label, disabled: it.disabled, tabindex: '-1', 'data-mi': it.id || '' }); b.addEventListener('click', () => { close(true); it.act && it.act(); }); m.append(b); });
    document.body.append(m);
    const r = anchor.getBoundingClientRect(); m.style.top = (r.bottom + 2 + m.offsetHeight > innerHeight - 6 ? Math.max(6, r.top - m.offsetHeight - 2) : r.bottom + 2) + 'px';   /* near the bottom (the SYNC band) the menu opens upward, never over the button */ m.style.left = Math.max(6, Math.min(innerWidth - m.offsetWidth - 6, r.left)) + 'px';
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
      over: null, outline: false, timer: null, drag: null, lastCls: '', hp: 'm', hm: {}, ph: null, gen: 0,
      seq: 0, applied: 0, opts: defaultOpts(), sliding: false, noMove: false, htmlDrag: false, fd: null, ghostAt: null, idleT: null };
    { const sv = lsLoad(); if (sv.hp && HPRE[sv.hp]) st.hp = sv.hp; if (sv.hm && typeof sv.hm === 'object') for (const [k, v] of Object.entries(sv.hm)) if (+v >= HMIN && +v <= HMAX) st.hm[k] = +v; }
    const saveH = () => lsSave({ hp: st.hp, hm: st.hm });
    const rowH = (t) => Math.max(HMIN, Math.min(HMAX, st.hm[t.id] || HPRE[st.hp][t.kind]));
    const fps = () => { const c = st.d && st.d.clips.find((x) => x.kind === 'video' && +x.fps > 0); return c ? +c.fps : (+cfg.fps > 0 ? +cfg.fps : FPS0); };
    const E = {};                                                          /* the static frame (built once) */
    const summary = () => (st.d ? pl(st.d.clips.length, 'clip') + ' on ' + pl(st.d.tracks.length, 'track') + (st.d.dailies_count > 0 ? '' : ' \u00b7 No dailies yet') + (st.d.clips.some((c) => !effTrack(c)) ? ' \u00b7 ' + pl(st.d.clips.filter((c) => !effTrack(c)).length, 'clip') + ' need a track' : '') : '');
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
    /* three colors: a clip that cannot be synced is GREY until a Sync run has tried it (attempted === false, SYNC+ only; DIT+ always sends attempted), then RED; a synced clip is GREEN */
    const cannot = (c) => !!(RED[stateOf(c)] || c.unsynced);                      /* the service's "unsynced" flag, or a state that cannot be synced */
    const isRed = (c) => cannot(c) && c.attempted !== false;
    const isGrey = (c) => cannot(c) && c.attempted === false;
    const isGreen = (c) => cfg.mode === 'sp' && !cannot(c) && (stateOf(c) === 'matched' || stateOf(c) === 'locked' || stateOf(c) === 'drift');
    const stText = (c) => (isGrey(c) ? T.notYet : STATE[stateOf(c)]);
    /* the track a clip is DRAWN on: its own, or (no track, or a track that is gone) the first track of its kind. No strips. */
    const effTrack = (c, d) => { d = d || st.d; if (!d) return null; if (c.track && d.tracks.some((t) => t.id === c.track)) return c.track; const f = d.tracks.filter((t) => t.kind === c.kind).sort((a, b) => (a.pos || 0) - (b.pos || 0))[0]; return f ? f.id : null; };
    const optOf = (kind) => st.opts[kind === 'sound' ? 'sound' : 'video'];
    const timeOf = (c) => { const s = stateOf(c); return s === 'pending' ? (c.t_own != null ? c.t_own : null) : (c.t != null ? c.t : (c.t_own != null ? c.t_own : null)); };
    const fmtT = (s, base) => {
      s = Math.round(s + (base || 0)); const sign = s < 0 ? '-' : ''; s = Math.abs(s);
      const hh = Math.floor(s / 3600) % 24, mm = Math.floor(s / 60) % 60, ss = s % 60, p2 = (n) => String(n).padStart(2, '0');
      return base != null ? `${p2(hh)}:${p2(mm)}:${p2(ss)}` : `${sign}${Math.floor(s / 60)}:${p2(ss)}`;
    };
    const fmtTC = (s, base) => {                                           /* HH:MM:SS:FF at the project fps (25 by default), frame-accurate */
      const f = Math.max(1, Math.round(fps())), p2 = (n) => String(n).padStart(2, '0'); let n = Math.round((s + (base || 0)) * f); const sign = n < 0 ? '-' : ''; n = Math.abs(n);
      const ff = n % f, ss = Math.floor(n / f);
      return `${sign}${p2(Math.floor(ss / 3600) % 24)}:${p2(Math.floor(ss / 60) % 60)}:${p2(ss % 60)}:${p2(ff)}`;
    };
    const snapF = (t) => Math.round(t * fps()) / fps();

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
        sp ? null : sw('mc', 'Multicam', [['auto', 'Auto'], ['off', 'Off']]),
        sp ? null : seg('', 'Sync', cell('sync', 'Sync', { title: 'Sync the clips now' }), cell('syncopt', ico(ICON.chev), { 'aria-label': 'Sync options', title: 'Sync options: let Sync reorder clips, per camera and sound tracks', 'aria-haspopup': 'menu', 'aria-expanded': 'false' })),
        h('div', { class: 'ln-seg', 'data-seg': 'zoom' }, h('span', { class: 'ln-gl', text: 'Zoom' }), cell('zout', '\u2212', { 'aria-label': 'Zoom out', title: 'Zoom out (Cmd-minus, Cmd-scroll, pinch)' }), cell('fit', 'Fit', { 'aria-label': 'Fit the whole session', 'aria-pressed': 'false', title: 'Fit the whole session (Shift-Z, Cmd-0)' }), cell('zin', '+', { 'aria-label': 'Zoom in', title: 'Zoom in (Cmd-plus, Cmd-scroll, pinch)' })),        h('button', { type: 'button', class: 'btn ln-b', 'data-act': 'selmenu', 'aria-haspopup': 'menu', 'aria-expanded': 'false' }, 'More ', ico(ICON.chev)),
        h('span', { class: 'ln-grow' }), sp ? h('button', { type: 'button', class: 'btn pri ln-b', 'data-act': 'export', text: 'Export' }) : null);
      E.inner = h('div', { class: 'ln-inner', role: 'grid', 'aria-label': 'Tracks and clips' });
      E.scroll = h('div', { class: 'ln-scroll' }, E.inner);
      E.empty = h('div', { class: 'ln-empty', hidden: true }, h('p', { text: sp ? T.emptySp : T.emptyDit }),
        sp ? h('div', { class: 'ln-eb' }, btn('addfiles', 'Add files', { class: 'btn pri ln-b' }), btn('addfolder', 'Add folder')) : null);
      E.outline = h('div', { class: 'ln-outline' }, h('span', { text: T.dropAuto }));
      E.dhint = h('div', { class: 'ln-dhint', role: 'status', 'aria-live': 'polite', hidden: true });
      E.note = h('div', { class: 'ln-note', role: 'status', hidden: true }, h('span', { class: 'ln-nt', 'data-note': '' }), h('button', { type: 'button', class: 'ln-nx', 'data-notex': '', 'aria-label': 'Dismiss', title: 'Dismiss', text: '×' }));
      E.wrap = h('div', { class: 'ln-wrap' }, E.scroll, E.empty, E.outline, E.dhint, E.note);
      E.status = h('span', { class: 'ln-st', role: 'status', 'aria-live': 'polite' });
      E.ulink = h('button', { type: 'button', class: 'ln-ulink', 'data-act': 'undo', text: 'Undo', style: 'visibility:hidden' });
      E.right = h('span', { class: 'ln-sr' });
      E.sbar = h('div', { class: 'ln-sbar' }, E.status, E.ulink, h('span', { class: 'ln-grow' }), sp ? null : h('span', { class: 'ln-uhint', text: T.undoWin }), E.right);
      /* SYNC+: SYNC is THE action: one big filled button, centered in its own band under the lanes (the lanes end above it, so no clip is ever covered); the options caret is attached to it. DIT+ keeps the small toolbar copy. */
      E.syncbar = sp ? h('div', { class: 'ln-syncbar' }, h('div', { class: 'ln-sync-g', role: 'group', 'aria-label': 'Sync' },
        h('button', { type: 'button', class: 'ln-sync', 'data-act': 'sync', title: 'Sync the clips now' }, 'SYNC'),
        h('button', { type: 'button', class: 'ln-syncopt', 'data-act': 'syncopt', 'aria-label': 'Sync options', title: 'Sync options: let Sync reorder clips, per camera and sound tracks', 'aria-haspopup': 'menu', 'aria-expanded': 'false' }, ico(ICON.chev)))) : null;
      host.append(...[E.tb, E.wrap, E.syncbar, E.sbar].filter(Boolean));
    }

    /* ----- data in ----- */
    function reset(d) {
      st.sel.clear(); st.rv = null; st.hist = []; st.redo = []; st.scale = ZOOM[Z0]; st.zi = Z0; st.opts = defaultOpts(); st.fd = null; st.ghostAt = null; E.ghost = null; st.noteSeen = ''; if (E.note) E.note.hidden = true; computeExtent(d, true);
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
    function readOpts(d) {                                                     /* the payload's Sync options win over the local copy */
      if (d && d.options && typeof d.options === 'object') ['video', 'sound'].forEach((k) => { const o = d.options[k]; if (!o || typeof o !== 'object') return; if (typeof o.reorder === 'boolean') st.opts[k].reorder = o.reorder; });
    }
    const interacting = () => !!(st.busy || st.drag || st.fd || st.htmlDrag || $('.ln-menu') || isText(document.activeElement));
    const canAnimate = () => !reduced() && !st.narrow && !document.hidden && !!st.d && E.scroll.clientWidth > 0;
    /* does a new payload change where any clip is DRAWN (track, time, or the red-to-end rule), or add clips? (only then is there anything to slide) */
    function placeChanged(old, d) {
      const om = new Map(old.clips.map((c) => [c.key, c]));
      for (const c of d.clips) {
        const o = om.get(c.key);
        if (!o) { if (c.prev_track != null || c.prev_t != null || om.size) return true; continue; }
        if (effTrack(o, old) !== effTrack(c, d)) return true;
        const a = timeOf(o), b = timeOf(c); if ((a == null) !== (b == null) || (a != null && Math.abs(a - b) > 1e-6)) return true;
      }
      return d.tracks.some((t) => !old.tracks.some((x) => x.id === t.id));
    }
    /* the overlap note: per track, the clips that start before an earlier clip ends. Shown once per overlap pattern (a new Sync that leaves new overlaps shows it again), dismissible, never moves anything. */
    function overlaps() {
      const out = []; if (!st.d || st.order) return out; const eps = 1 / Math.max(1, fps());
      tracks().forEach((t) => {
        const cs = st.d.clips.filter((c) => effTrack(c) === t.id && timeOf(c) != null).map((c) => ({ k: c.key, s: timeOf(c), e: timeOf(c) + (+c.dur || 0) })).sort((a, b) => a.s - b.s);
        let end = -1e12; const ks = []; cs.forEach((x) => { if (x.s < end - eps) ks.push(x.k); end = Math.max(end, x.e); });
        if (ks.length) out.push({ t, n: ks.length, ks });
      });
      return out;
    }
    function noteUpdate() {
      const ov = overlaps(), sig = ov.map((o) => o.t.id + ':' + o.ks.join(',')).join('|');
      if (!ov.length) { st.noteSeen = ''; E.note.hidden = true; return; }
      const n = ov.reduce((a, o) => a + o.n, 0), kinds = new Set(ov.map((o) => o.t.kind)), where = ov.length === 1 ? ov[0].t.name : pl(ov.length, 'track');
      $('[data-note]', E.note).textContent = `${pl(n, 'clip')} overlap${n === 1 ? 's' : ''} on ${where}. Add a track or turn off reorder${kinds.size === 1 ? ' for ' + (kinds.has('video') ? 'camera' : 'sound') + ' tracks' : ' in Sync options'}.`;      /* the text always carries the CURRENT track name (a rename repaints it); only a NEW overlap pattern shows it again after a dismissal */
      if (sig === st.noteSeen) return;
      st.noteSeen = sig;
      E.note.hidden = false;
    }
    function commit(d, fp, first) {
      const sid = d.session ? d.session.id : '';
      st.fp = fp; st.d = d;
      if (first) { st.key = sid; st.fitted = false; reset(d); } else { computeExtent(d, false); [...st.sel].forEach((k) => { if (!clip(k)) st.sel.delete(k); }); }
      readOpts(d);
      paint(); toolbar(); noteUpdate(); if (!st.msg) say('');
      if (cfg.onData) cfg.onData(d);
      const w = (d.warnings || []).join(' ');                                  /* a server warning (e.g. cameras that could not be told apart) is said once when it appears */
      if (w && w !== st.lastWarn) say(w, 'warn'); st.lastWarn = w;
    }
    function apply(d) {
      if (!d) return;
      if (st.busy || st.sliding) { st.next = d; return; }
      const fp = JSON.stringify(d); if (fp === st.fp && st.d) return;
      const sid = d.session ? d.session.id : '';
      const first = !st.d || st.key !== sid;
      if (!first && canAnimate() && placeChanged(st.d, d)) {
        if (interacting()) { st.next = d; watchIdle(); return; }              /* never under a drag, rename, menu or field: queued, applied when it ends */
        transition(st.d, d, fp); return;
      }
      commit(d, fp, first);
    }
    function watchIdle() {
      if (st.idleT) return;
      st.idleT = setInterval(() => { if (!host.isConnected) { clearInterval(st.idleT); st.idleT = null; return; } if (interacting() || st.sliding) return; clearInterval(st.idleT); st.idleT = null; flush(); }, 200);
    }

    /* ----- the slide (FLIP): measure where every block is, draw the new layout, then play each moved block from its old spot to its new one (transform only, so it runs on the GPU) ----- */
    function measure() {
      const m = new Map(); if (st.narrow || !E.inner) return m;
      $$('.blk[data-bx]', E.inner).forEach((b) => { const r = b.getBoundingClientRect(); m.set(b.dataset.key, { x: r.left, y: r.top, w: r.width, h: r.height }); });
      return m;
    }
    const settle = () => { st.sliding = false; flush(); };
    function playSlide(rec, o) {
      if (!rec || st.narrow || reduced() || !E.scroll.clientWidth) { settle(); return; }
      const sr = E.scroll.getBoundingClientRect(), hit = (x, y, w, hh) => x < sr.right && x + w > sr.left + HDR && y < sr.bottom && y + hh > sr.top;
      const fly = [], land = [];
      $$('.blk[data-bx]', E.inner).forEach((b) => {
        const k = b.dataset.key, c = clip(k); if (!c) return;
        const r = b.getBoundingClientRect(), f = rec.get(k), gate = o.ignoreReorder || optOf(c.kind).reorder !== false;
        if (f) {
          if (!o.moves || !gate) return;
          const dx = f.x - r.left, dy = f.y - r.top; if (Math.abs(dx) < 1.5 && Math.abs(dy) < 1.5) return;
          if (!hit(f.x, f.y, f.w, f.h) && !hit(r.left, r.top, r.width, r.height)) return;
          fly.push({ b, dx, dy, x: r.left });
        } else if (o.old && !o.old.clips.some((x) => x.key === k)) {
          const tn = effTrack(c), lane = b.closest('[data-lane]'), pl0 = c.prev_track && c.prev_track !== tn ? $('[data-lane="' + cssq(c.prev_track) + '"]', E.inner) : null, tm = timeOf(c);
          const dx = c.prev_t != null && tm != null ? (c.prev_t - tm) * st.scale : 0, dy = pl0 && lane ? pl0.getBoundingClientRect().top - lane.getBoundingClientRect().top : 0;
          if ((c.prev_t != null || c.prev_track != null) && gate && o.moves && (Math.abs(dx) >= 1.5 || Math.abs(dy) >= 1.5)) fly.push({ b, dx, dy, x: r.left });
          else if (o.landing) land.push(b);
        }
      });
      const run = [];
      fly.sort((a, b) => a.x - b.x).slice(0, MAXFLY).forEach((f, i) => {            /* one wave: nearest-left first, a small stagger, all moving together */
        f.b.classList.add('fly');
        const a = f.b.animate([{ transform: 'translate(' + f.dx + 'px,' + f.dy + 'px)' }, { transform: 'translate(0px,0px)' }], { duration: SLIDE_MS, delay: Math.min(i * WAVE_MS, WAVE_MAX), easing: EASE, fill: 'backwards' });
        run.push(a.finished.then(() => f.b.classList.remove('fly'), () => f.b.classList.remove('fly')));
      });
      if (land.length <= 60) land.forEach((b, i) => run.push(b.animate([{ opacity: 0, transform: 'translateY(-8px)' }, { opacity: 1, transform: 'translateY(0px)' }], { duration: 260, delay: Math.min(i * WAVE_MS, WAVE_MAX), easing: EASE, fill: 'backwards' }).finished.catch(() => {})));
      if (!run.length) { settle(); return; }
      st.sliding = true; let done = false; const end = () => { if (done) return; done = true; settle(); };
      Promise.all(run).then(end, end); setTimeout(end, 1500);
    }
    /* a payload that adds a track: phase 1 draws the new track(s) opening (height) with the clips still where they were, phase 2 moves the clips */
    function transition(old, d, fp) {
      const fresh = d.tracks.filter((t) => !old.tracks.some((x) => x.id === t.id)).map((t) => t.id), mv = !st.noMove;
      const go = () => { const rec = measure(); st.sliding = false; commit(d, fp, false); playSlide(rec, { moves: mv, landing: true, old }); };
      if (!fresh.length) { go(); return; }
      st.sliding = true; st.d = Object.assign({}, d, { clips: old.clips }); st.fp = ''; paint();
      fresh.forEach((id) => { const row = $('[data-lane="' + cssq(id) + '"]', E.inner); if (row) row.animate([{ height: '0px', opacity: 0, overflow: 'hidden' }, { height: row.style.height, opacity: 1, overflow: 'hidden' }], { duration: GHOST_MS, easing: EASE }); });
      setTimeout(() => { if (!host.isConnected) return; if (interacting()) { st.sliding = false; commit(d, fp, false); settle(); return; } go(); }, GHOST_MS + 30);
    }
    /* Sync options (per kind). "Let Sync reorder clips" is stored by the backend per session and kind; until the op exists the toggle is kept here (the wire answers a stub). */
    async function setOpt(kind, option, value) {
      const prev = st.opts[kind][option]; st.opts[kind][option] = value;
      let r = null; try { r = await B.op({ op: 'sync-option', kind, option, value }); } catch (e) { r = { error: e.message || 'Could not save that.' }; }
      if (r && r.error) { st.opts[kind][option] = prev; say(r.error, 'bad'); return; }
      say((kind === 'video' ? 'Camera tracks: ' : 'Sound tracks: ') + (value ? 'Sync can reorder clips.' : 'Sync keeps clips where they are.'), 'ok');
      load();
    }
    /* the Sync button: the service evaluates and settles the layout, answers { moves:[{key, from_track, to_track, from_start_s, to_start_s, ...}], message }; the new payload is drawn and the clips slide (act() loads it, SYNC_OPS slide) */
    async function syncNow() {
      const b = $('[data-act=sync]', host), lab = b ? b.textContent : ''; st.syncing = true;
      if (b) { b.disabled = true; b.classList.add('busy'); b.setAttribute('aria-busy', 'true'); if (sp) b.textContent = 'SYNCING…'; }
      try { await act({ op: 'sync' }, {}); } finally { st.syncing = false; if (b) { b.classList.remove('busy'); b.removeAttribute('aria-busy'); b.textContent = lab; } toolbar(); }
    }
    function optMenu(anchor) {
      const it = (kind) => ({ label: 'Let Sync reorder clips', id: 'reorder-' + kind, checked: optOf(kind).reorder !== false, act: () => setOpt(kind, 'reorder', optOf(kind).reorder === false) });
      menu(anchor, [{ heading: 'Camera tracks' }, it('video'), '-', { heading: 'Sound tracks' }, it('sound')], { label: 'Sync options' });
    }
    async function load() {
      const my = ++st.seq;                                                    /* every request is numbered: an OLDER answer (a poll that started before an Undo, an add, a drop) that arrives after a newer one was applied is dropped, it must not bring a removed track back */
      let d; try { d = await B.load(); } catch (e) { if (cfg.onError) cfg.onError(e); return null; }
      if (my < st.applied) { schedule(); return st.d; }
      st.applied = my; apply(d); schedule(); return d;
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
      const sb = $('[data-act=sync]', host), so = $('[data-act=syncopt]', host);
      if (sb && sp && !st.syncing) { const nothing = !(d.clips && d.clips.length); sb.disabled = nothing; sb.title = nothing ? 'Nothing to sync yet: add video and sound files' : 'Sync the clips now'; }   /* SYNC+: disabled while there is nothing to sync, busy while a Sync runs */
      if (so && sp) so.disabled = !!st.syncing || !(d.clips && d.clips.length);
      const none = !(d.dailies_count > 0);
      setSw('media', none ? 'raw' : (d.media_mode === 'dailies' ? 'dailies' : 'raw'), { dailies: none });
      const dly = $('.ln-dly', E.tb); dly.title = none ? 'No dailies yet. SYNC+ plays and links the RAW files until dailies are dropped in or made in DIT+.' : 'Play and link dailies where a clip has them';
      if (!sp) setSw('mc', d.multicam === 'off' ? 'off' : 'auto');
      const u = $('[data-act=undo]', E.tb), r = $('[data-act=redo]', E.tb), lab = d.undo && d.undo.label;
      u.disabled = !canUndo(); r.disabled = !canRedo();
      u.title = canUndo() ? 'Undo' + (lab ? ': ' + lab : '') + (sp ? '' : '. ' + T.undoWin) : 'Nothing to undo';
      zoomUi();
      E.ulink.style.visibility = st.undoOne && canUndo() ? 'visible' : 'hidden';
    }

    /* ----- zoom: a continuous scale (px per second) between Fit (the whole session) and frame level (PXF px per frame) ----- */
    const viewW = () => Math.max(200, E.scroll.clientWidth - HDR - 24);
    const fitScale = () => Math.max(0.02, viewW() / Math.max(1, st.endS - st.origin));
    const maxScale = () => Math.max(fitScale(), fps() * PXF);
    const clampScale = (s) => Math.min(maxScale(), Math.max(fitScale(), s));
    const isFit = () => !!st.d && st.scale <= fitScale() * 1.006;               /* the whole session is in view (at the fit scale, or a short session at the old 4 px/s start that already fits with room to spare) */
    function zoomUi() {
      const f = $('[data-act=fit]', E.tb), zo = $('[data-act=zout]', E.tb), zi = $('[data-act=zin]', E.tb); if (!f) return;
      const fit = isFit(); f.setAttribute('aria-pressed', String(fit)); f.classList.toggle('lit', fit);
      zo.disabled = !st.d || st.narrow || st.scale <= fitScale() * 1.006; zi.disabled = !st.d || st.narrow || st.scale >= maxScale() * 0.994; f.disabled = !!st.narrow;      /* the phone layout is a list of tracks: there is no time axis to zoom */
    }
    /* zoom around a pointer x (client px): the time under it stays under it. The origin and every block move by the SAME scale, so the playhead and the selection stay aligned. */
    function setScale(ns, clientX) {
      if (!st.d || st.narrow) return false;
      ns = clampScale(ns); if (Math.abs(ns - st.scale) < st.scale * 1e-4) { zoomUi(); return false; }
      const r = E.scroll.getBoundingClientRect(), ax = Math.max(r.left + HDR, Math.min(r.right, clientX == null ? r.left + HDR + (r.width - HDR) / 2 : clientX)), sl = E.scroll.scrollLeft;
      const aT = (sl + ax - r.left - HDR - LPAD) / st.scale + st.origin;
      st.scale = ns; st.gen++; paint(sl);
      E.scroll.scrollLeft = Math.max(0, HDR + LPAD + (aT - st.origin) * ns - (ax - r.left));
      zoomUi(); tickRefresh(true); decorate(); return true;
    }
    let zRaf = 0, zT = 0, zX = 0;
    const zoomTo = (ns, x) => { zT = ns; zX = x; if (!zRaf) zRaf = requestAnimationFrame(() => { zRaf = 0; setScale(zT, zX); }); };
    function fitNow() {
      if (!st.d) return; computeExtent(st.d, true); st.scale = fitScale(); st.gen++; paint(0); E.scroll.scrollLeft = 0; zoomUi(); tickRefresh(true); decorate();
    }

    /* ----- layout ----- */
    function laneBlocks(t) {
      const sc = st.scale, cs = st.d.clips.filter((c) => effTrack(c) === t.id);
      const items = []; let acc = LPAD, end = 0;
      cs.forEach((c) => {
        const tm = timeOf(c), w = Math.max(MINW, (+c.dur || 0) * sc);
        if (st.order) { items.push({ c, x: acc, w: Math.max(w, 90) }); acc += Math.max(w, 90) + 6; }
        else if (tm != null) { const x = (tm - st.origin) * sc + LPAD; items.push({ c, x: Math.max(LPAD, x), w, early: x < LPAD, sh: x < LPAD ? (LPAD - x) / sc : 0 }); end = Math.max(end, Math.max(LPAD, x) + w); }
        else items.push({ c, x: null, w });
      });
      let tail = (st.order ? acc : end) + 8; items.forEach((it) => { if (it.x == null) { it.x = tail; tail += it.w + 6; } });
      items.sort((a, b) => a.x - b.x);
      /* ONE row per track ("One row + a warning"): clips that overlap cover each other, the later one on top (DOM order), a thin outline keeps the edges readable; the note after a Sync says so */
      let runEnd = -1e9; items.forEach((it) => { it.ov = it.x < runEnd - 1; runEnd = Math.max(runEnd, it.x + it.w); });
      return { items, end: Math.max(end, tail - 8) };
    }
    const tip = (c) => [cname(c), stText(c) + (c.reason ? ' (' + c.reason + ')' : ''), c.hand ? 'Placed by hand' : '', c.bound ? 'Bound to ' + ((trk(c.bound) || {}).name || '') : '', c.other_mac ? 'Placed on this Mac only' : ''].filter(Boolean).join('. ');

    function blockEl(c, it, hgt, compact) {
      const s = stateOf(c), style = it ? `left:${it.x}px;width:${it.w}px;top:0px;height:${hgt}px` : '';
      const bound = c.bound ? (trk(c.bound) || {}).name : '';
      const extras = [bound ? 'Bound to ' + bound : '', st.d.media_mode === 'dailies' && c.no_dailies ? 'RAW' : '', c.other_mac ? 'Placed on this Mac only' : '', c.not_confirmed ? 'Not confirmed' : '', c.scratch_only ? 'scratch only' : '', c.changed ? 'Changed since it was added' : ''].filter(Boolean);
      const state = h('span', { class: 'ln-bs', text: [stText(c)].concat(extras).join(' \u00b7 ') });
      const lockTip = [s === 'locked' ? 'Locked' : '', c.hand ? 'Placed by hand' : ''].filter(Boolean).join(' \u00b7 ');
      const mk = (svg, cls, tip) => { const i = ico(svg, cls); i.setAttribute('title', tip); return i; };
      const b = h('div', { class: `blk s-${s} ${c.pair ? pcOf(c.pair) : ''}${st.sel.has(c.key) ? ' sel' : ''}${it && it.early ? ' early' : ''}${it && it.ov ? ' ov' : ''}${isRed(c) ? ' red' : isGrey(c) ? ' grey' : isGreen(c) ? ' green' : ''}${compact ? ' cmp' : ''}`, role: 'gridcell', tabindex: '-1', 'data-key': c.key, 'data-group': c.group || null, 'data-rv': 'b:' + c.key,
        'aria-selected': String(st.sel.has(c.key)), 'aria-label': tip(c), title: tip(c), style, 'data-bx': it && !compact ? String(it.x) : null, 'data-bw': it && !compact ? String(it.w) : null, 'data-sh': it && it.sh ? String(it.sh) : null },
        h('span', { class: 'ln-bn' }, h('span', { class: 'ln-bt', text: cname(c) }), lockTip ? mk(ICON.lock, 'ln-hl', lockTip) : null, s === 'drift' ? mk(ICON.warn, 'ln-hw', 'Check drift' + (c.reason ? ': ' + c.reason : '')) : null, c.pair ? h('i', { class: 'sw', 'aria-hidden': 'true' }) : null), state);
      return b;
    }

    function paint(scrollX) {
      const d = st.d; if (!d) return;
      const sx = scrollX != null ? scrollX : E.scroll.scrollLeft, sy = E.scroll.scrollTop, act = document.activeElement, actRv = act && host.contains(act) && act.dataset ? act.dataset.rv : null;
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
      E.scroll.scrollLeft = sx; E.scroll.scrollTop = sy;
      if (!st.narrow) { tickRefresh(true); decorate(); } zoomUi();
      /* roving tabindex: exactly one stop */
      const all = $$('[data-rv]', host); let cur = all.find((x) => x.dataset.rv === st.rv) || all.find((x) => x.dataset.rv === actRv) || all[0];
      all.forEach((x) => { x.tabIndex = x === cur ? 0 : -1; }); if (cur) st.rv = cur.dataset.rv;
      if (actRv && act && !document.contains(act)) { const again = all.find((x) => x.dataset.rv === actRv); if (again) again.focus({ preventScroll: true }); }
    }

    /* a section header: "CAMERAS +" / "SOUND +". The + is the way to add an empty track (a compact icon button, not a fake row). */
    function secEl(label, kind) {
      const nm = kind === 'video' ? 'Add camera track' : 'Add sound track';
      return h('div', { class: 'ln-sec', role: 'presentation', 'data-sec': kind, style: `height:${ROWH.sec}px` },
        h('span', { class: 'ln-sect' }, h('span', { text: label }), h('button', { type: 'button', class: 'ln-add', 'data-addtrack': kind, 'aria-label': nm, title: nm }, ico(ICON.plus))));
    }
    const ghostDevices = (t) => (t.kind === 'video' && st.fd && st.fd.devices && st.fd.devices.length > 1 ? st.fd.devices : []);
    const ghostH = (t) => ROWH.new * Math.max(1, ghostDevices(t).length);
    /* the ghost track of a FOLDER drag: a dashed, semi-transparent row UNDER the hovered track, same kind, "Add a new track: <folder>". Only a drop on it makes a track. */
    function ghostRow(t, W) {
      const lt = E.inner.querySelector('.ln-lane .ln-t'), w = W || (lt ? parseInt(lt.style.width, 10) : 0) || 0;
      const row = (label, attr) => h('div', { class: 'ln-row ln-gtrk k-' + t.kind, role: 'presentation', 'data-ghost': attr ? t.kind : null, style: `height:${ROWH.new}px` },
        h('div', { class: 'ln-h ln-gh', role: 'presentation' }, ico(ICON.plus), h('span', { class: 'ln-tn', text: 'New track' })),
        h('div', { class: 'ln-t', style: `width:${w}px`, role: 'presentation' }, h('span', { class: 'ln-gt', text: label })));
      const dv = st.fd ? ghostDevices(t) : [];
      if (dv.length > 1) return h('div', { class: 'ln-gwrap', 'data-ghost': t.kind, role: 'presentation' }, dv.map((d) => row('Add a new track: ' + st.fd.name + ' ' + d, false)));      /* a folder with several cameras: one ghost row per camera */
      return row('Add a new track: ' + (st.fd ? st.fd.name : ''), true);
    }
    function headerEl(t, rowKey) {
      const ro = (sp ? 'Remove' : 'Hide') + ' track';
      const hd = h('div', { class: 'ln-h', role: 'rowheader', tabindex: '-1', 'data-rv': 'h:' + t.id, 'data-track': t.id, 'aria-label': (t.kind === 'video' ? 'Camera track ' : 'Sound track ') + t.name },
        ico(t.kind === 'video' ? ICON.cam : ICON.mic, 'ln-k'), h('span', { class: 'ln-tn', text: t.name, title: t.name }),
        h('button', { type: 'button', class: 'ln-hm', 'aria-haspopup': 'menu', 'aria-expanded': 'false', 'aria-label': 'Track options for ' + t.name, 'data-hm': t.id, tabindex: '-1' }, ico(ICON.dots)));
      hd.title = t.name + '. Double-click the name or press F2 to rename, Delete removes the track.' + ' ' + ro;
      return hd;
    }
    function paintWide(cams, snds, info, W) {
      const base = st.d.time_base;
      const ruler = h('div', { class: 'ln-row ln-ruler', role: 'row' }, h('div', { class: 'ln-h ln-rh', role: 'columnheader' }, st.order ? 'Clip order' : 'Session time'), h('div', { class: 'ln-t', style: `width:${W}px`, role: 'presentation' }));
      if (!st.order) {
        const rt = $('.ln-t', ruler); rt.setAttribute('data-ruler', '');
        rt.append(h('div', { class: 'ln-phf', hidden: st.ph == null, style: st.ph == null ? '' : `left:${Math.round((st.ph - st.origin) * st.scale) + LPAD}px`, text: st.ph == null ? '' : fmtTC(st.ph, base) }));
      }
      E.inner.append(ruler); tkR = null;
      const geo = new Map(); E.ghost = null;
      const sec = (t, kind) => secEl(t, kind);
      const lane = (t) => {
        const lb = info.get(t.id), hh = rowH(t);
        const r = h('div', { class: 'ln-row ln-lane k-' + t.kind, role: 'row', 'data-lane': t.id, 'data-rvrow': t.id, style: `height:${hh}px` }, headerEl(t), h('div', { class: 'ln-t', style: `width:${W}px`, role: 'presentation' }),
          h('div', { class: 'ln-rz', 'data-rz': t.id, role: 'separator', 'aria-orientation': 'horizontal', 'aria-label': 'Track height: ' + t.name, title: 'Drag to change this track’s height. Double-click for the preset.' }));
        const tt = $('.ln-t', r); lb.items.forEach((it) => tt.append(blockEl(it.c, it, hh - 6, false)));
        r.classList.toggle('over', st.over === t.id); return r;
      };
      let y = ROWH.sec;
      const put = (t) => {
        const r = lane(t); E.inner.append(r); geo.set(t.id, { y, h: rowH(t) }); y += rowH(t);
        if (st.fd && st.ghostAt === t.id && st.fd[t.kind]) { E.ghost = ghostRow(t, W); E.inner.append(E.ghost); y += ghostH(t); }      /* the ghost track under the hovered track (a folder drag only) */
      };
      E.inner.append(sec('CAMERAS', 'video')); cams.forEach(put);
      E.inner.append(sec('SOUND', 'sound')); y += ROWH.sec; snds.forEach(put);
      if (!sp) {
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
      }
      if (!st.order) E.inner.append(h('div', { class: 'ln-ph', hidden: st.ph == null, 'aria-hidden': 'true', style: st.ph == null ? '' : `left:${HDR + Math.round((st.ph - st.origin) * st.scale) + LPAD}px` }));
      E.inner.style.minWidth = (HDR + W) + 'px'; groupHi();
    }
    /* the ruler: only the ticks near the viewport exist (a deep zoom of a long session would otherwise be hundreds of thousands of elements); they are made again when the view leaves the made range.
       Labels every step (frames HH:MM:SS:FF below one second, HH:MM:SS above), small ticks between, a tick on every frame once a frame is 5 px wide. */
    let tkR = null;
    function tickRefresh(force) {
      const rt = E.inner && E.inner.querySelector('.ln-ruler .ln-t[data-ruler]'); if (!rt || st.order || st.narrow || !st.d) return;
      const sl = E.scroll.scrollLeft, vw = Math.max(0, E.scroll.clientWidth - HDR), a = Math.max(0, sl - TICKM), b = sl + vw + TICKM;
      if (!force && tkR && tkR.rt === rt && tkR.scale === st.scale && sl - TICKM * 0.5 >= tkR.a && sl + vw + TICKM * 0.5 <= tkR.b) return;
      tkR = { rt, a, b, scale: st.scale };
      $$('.tick,.mt', rt).forEach((e) => e.remove());
      const f = Math.max(1, Math.round(fps())), fr = 1 / f, sc = st.scale, base = st.d.time_base;
      const steps = [fr, 2 * fr, 5 * fr, 10 * fr, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200];
      const step = steps.find((s) => s * sc >= (s < 1 ? 78 : 96)) || 7200;
      const minor = step < 1 ? (step > fr * 1.001 && fr * sc >= 5 ? fr : 0) : (step * sc / 5 >= 10 ? step / 5 : 0);
      const tOf = (x) => (x - LPAD) / sc + st.origin, k0 = Math.floor(tOf(a) / (minor || step)) - 1, k1 = Math.ceil(tOf(b) / (minor || step)) + 1, unit = minor || step, per = minor ? Math.round(step / minor) : 1;
      const frag = document.createDocumentFragment();
      for (let k = k0; k <= k1; k++) {
        const t = Math.round(k * unit * f * 1000) / (f * 1000), x = Math.round((t - st.origin) * sc) + LPAD; if (x < 0) continue;
        if (!minor || k % per === 0) frag.append(h('span', { class: 'tick', style: `left:${x}px`, text: step < 1 ? fmtTC(t, base) : fmtT(t, base) }));
        else frag.append(h('i', { class: 'mt', style: `left:${x}px` }));
      }
      rt.append(frag);
    }
    /* the playhead: set on the ruler, snapped to a frame; the line and its timecode flag move without a repaint */
    function setPlayhead(t, quiet) {
      if (!st.d || st.order) return; t = snapF(Math.max(st.origin, t)); if (st.ph === t) return; st.ph = t;
      const ln = $('.ln-ph', E.inner), fl = $('.ln-phf', E.inner), x = Math.round((t - st.origin) * st.scale) + LPAD;
      if (ln) { ln.hidden = false; ln.style.left = (HDR + x) + 'px'; } if (fl) { fl.hidden = false; fl.style.left = x + 'px'; fl.textContent = fmtTC(t, st.d.time_base); }
      void quiet;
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
      E.inner.append(secEl('CAMERAS', 'video'));
      cams.forEach((t) => E.inner.append(mk(t)));
      E.inner.append(secEl('SOUND', 'sound'));
      snds.forEach((t) => E.inner.append(mk(t)));
    }

    /* ----- the pictures in the bars (Resolve's Filmstrip / waveform track view) -----
       Picture: the cached filmstrip of the clip (GET film?n=60: frames with their time); tile i shows the frame at the tile's left edge, so a bar too narrow for two tiles shows the first frame, a wide one a strip.
       Sound: min / max per bin per channel from GET peaks?t0&t1&n; the whole-file overview answers at once at any zoom, the exact window for the visible part follows (sharper at every zoom).
       Both are drawn for the visible part of a bar only (plus a margin) and made again when the view leaves it, so a bar millions of pixels wide costs the same as a small one. The name stays on top. */
    const FM = new Map(), PK = new Map();
    const getJ = (url) => { let p = FM.get(url); if (!p) { p = fetch(url, { headers: { Accept: 'application/json' } }).then((r) => (r.ok ? r.json() : null)).catch(() => null); FM.set(url, p); } return p; };
    function filmOf(c) {
      if (!c.film) return null; const k = c.film + '?n=60', e = st.film && st.film[k];
      if (e && (e.state === 'ready' || e.fail >= 4)) return e;
      if (!st.film) st.film = {}; const cur = st.film[k] || (st.film[k] = { state: 'new', fail: 0, frames: [] });
      if (cur.busy) return cur; cur.busy = true;
      fetch(k, { headers: { Accept: 'application/json' } }).then((r) => (r.ok ? r.json() : null)).catch(() => null).then((j) => {
        cur.busy = false;
        if (j && j.state === 'ready') { cur.state = 'ready'; cur.frames = j.frames || []; st.gen++; redecor(); }
        else { cur.fail += 1; cur.state = j ? j.state : 'new'; if (cur.fail < 4 && host.isConnected) setTimeout(() => { cur.busy = false; if (host.isConnected) decorate(); }, 3000); }
      });
      return cur;
    }
    const nearestFrame = (fr, t) => { let b = fr[0], bd = Infinity; for (const f of fr) { const d = Math.abs(f.t - t); if (d < bd) { bd = d; b = f; } } return b; };
    function ensureLayer(b) { let l = b.firstElementChild; if (!l || !l.classList.contains('ln-dec')) { l = h('div', { class: 'ln-dec', 'aria-hidden': 'true' }); b.prepend(l); b.classList.add('dec'); } return l; }
    function filmDecor(b, c, a, z, hh) {
      const l = ensureLayer(b), fm = filmOf(c), fr = fm && fm.state === 'ready' && fm.frames.length ? fm.frames : null, tw = Math.max(40, Math.round(hh * 16 / 9)), bw = +b.dataset.bw, sh = +b.dataset.sh || 0, sc = st.scale;
      const i0 = Math.max(0, Math.floor(a / tw)), i1 = Math.min(Math.ceil(bw / tw) - 1, Math.ceil(z / tw));
      const sig = [tw, fr ? 'f' : 'p', sc].join('|');
      if (l.dataset.k === sig && +l.dataset.ra <= i0 && +l.dataset.rz >= i1) return; l.dataset.k = sig; l.dataset.ra = i0; l.dataset.rz = i1;
      l.textContent = '';
      const frag = document.createDocumentFragment();
      for (let i = i0; i <= i1; i++) {
        const url = fr ? nearestFrame(fr, i * tw / sc + sh).url : c.thumb; if (!url) continue;
        frag.append(h('i', { class: 'ln-ft', style: `left:${i * tw}px;width:${Math.min(tw, bw - i * tw)}px;background-image:url("${url}")` }));
      }
      l.append(frag);
    }
    const q4 = (x) => Math.round(x * 1000) / 1000;
    function peaksOf(c, t0, t1, n) {                       /* -> {data|null, wait}: the exact window when it is here, else the overview; the exact one is asked for after a short pause */
      const url = c.peaks; if (!url) return null;
      const ov = PK.get(url + '|all'); if (!ov) { PK.set(url + '|all', { state: 'wait' }); fetch(url + '?n=1200', { headers: { Accept: 'application/json' } }).then((r) => (r.ok ? r.json() : null)).catch(() => null).then((j) => { PK.set(url + '|all', j ? { state: 'ok', d: j } : { state: 'fail' }); st.gen++; redecor(); }); }
      const wk = url + '|' + q4(t0) + '|' + q4(t1) + '|' + n, ex = PK.get(wk);
      if (!ex && ov && ov.state === 'ok') { PK.set(wk, { state: 'wait' }); if (PK.size > 80) PK.delete(PK.keys().next().value); setTimeout(() => { if (!host.isConnected) return; fetch(url + '?t0=' + q4(t0) + '&t1=' + q4(t1) + '&n=' + n, { headers: { Accept: 'application/json' } }).then((r) => (r.ok ? r.json() : null)).catch(() => null).then((j) => { PK.set(wk, j ? { state: 'ok', d: j } : { state: 'fail' }); redecor(); }); }, 90); }
      return { ov: ov && ov.state === 'ok' ? ov.d : null, fail: ov && ov.state === 'fail', ex: ex && ex.state === 'ok' ? ex.d : null };
    }
    function drawWave(cv, p, t0, sc, w, hh, gain, col) {   /* t0 = clip time at the canvas's left edge */
      const dpr = Math.min(2, window.devicePixelRatio || 1); cv.width = Math.max(1, Math.round(w * dpr)); cv.height = Math.max(1, Math.round(hh * dpr)); const g = cv.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, w, hh);
      const src = p.ex || p.ov; if (!src) return; const nch = src.channels.length, band = hh / nch, bins = src.n, bt = (src.t1 - src.t0) / bins;
      for (let ci = 0; ci < nch; ci++) {
        const mid = band * ci + band / 2, amp = band / 2 - 1, ch = src.channels[ci];
        g.fillStyle = col.line; g.fillRect(0, Math.round(mid), w, 1);
        const cols = new Array(w);
        for (let x = 0; x < w; x++) {
          const ta = t0 + x / sc, tb = t0 + (x + 1) / sc, i0 = Math.max(0, Math.floor((ta - src.t0) / bt)), i1 = Math.min(bins - 1, Math.max(i0, Math.floor((tb - src.t0) / bt)));
          if (ta > src.t1 || tb < src.t0) continue;
          let lo = 0, hi = 0; for (let i = i0; i <= i1; i++) { if (ch.min[i] < lo) lo = ch.min[i]; if (ch.max[i] > hi) hi = ch.max[i]; }
          cols[x] = [lo, hi];
        }
        const pks = cols.filter(Boolean).map((c) => Math.max(c[1], -c[0]) * gain).sort((a, b) => a - b), med = pks.length ? pks[pks.length >> 1] : 0;
        for (let x = 0; x < w; x++) {
          const c = cols[x]; if (!c) continue;
          const pk = Math.max(c[1], -c[0]) * gain, y1 = mid - Math.min(1, c[1] * gain) * amp, y2 = mid - Math.max(-1, c[0] * gain) * amp;
          g.fillStyle = pk >= 0.85 && pk >= med * 1.5 ? col.hot : col.wave; g.fillRect(x, y1, 1, Math.max(1, y2 - y1));        /* a SPIKE (a clap, a slate: well above the steady level) is drawn in the warning color, the thing the eye looks for when syncing; steady loud material (noise, a tone, a limited mix) is not "all spikes" */
        }
        if (ci) { g.fillStyle = col.line; g.fillRect(0, band * ci, w, 1); }
      }
    }
    function waveDecor(b, c, a, z, hh) {
      const l = ensureLayer(b), bw = +b.dataset.bw, sh = +b.dataset.sh || 0, sc = st.scale, w = Math.max(1, Math.round(z - a)), t0 = a / sc + sh, t1 = z / sc + sh, n = Math.min(4000, Math.max(50, w));
      const p = peaksOf(c, Math.floor(t0 * 20) / 20, Math.ceil(t1 * 20) / 20, n);
      if (!p || p.fail || (!p.ov && !p.ex)) {                                          /* no peaks for this clip: the waveform picture the clips list shows, stretched over the bar */
        const key = 'img|' + (c.thumb || ''); if (l.dataset.k !== key) { l.dataset.k = key; l.textContent = ''; if (c.thumb) l.append(h('i', { class: 'ln-wi', style: `background-image:url("${c.thumb}")` })); }
        return;
      }
      const stamp = [hh, sc, p.ex ? 'x' : 'o', st.gen].join('|'); if (l.dataset.k === stamp && +l.dataset.ra <= a && +l.dataset.rz >= z) return; l.dataset.k = stamp; l.dataset.ra = a; l.dataset.rz = z;
      let cv = $('canvas', l); if (!cv) { l.textContent = ''; cv = h('canvas', { class: 'ln-wc' }); l.append(cv); }
      cv.style.left = Math.round(a) + 'px'; cv.style.width = w + 'px'; cv.style.height = hh + 'px';
      const cs = getComputedStyle(host), ov = p.ov || p.ex, peak = Math.max(0.05, ...ov.channels.map((ch) => Math.max(...ch.max, -Math.min(...ch.min)))), gain = Math.min(8, 0.92 / peak);
      drawWave(cv, p, t0, sc, w, hh, gain, { wave: cs.getPropertyValue('--ok').trim() || '#3DDC97', hot: cs.getPropertyValue('--warn').trim() || '#FFCF4A', line: 'rgba(127,127,127,.35)' });
      void bw;
    }
    let dRaf = 0;
    const redecor = () => { $$('.ln-dec', E.inner).forEach((l) => { delete l.dataset.k; }); decorate(); };
    function decorate() {
      if (st.narrow || !st.d || !E.scroll.clientWidth) return;
      const sl = E.scroll.scrollLeft, vw = E.scroll.clientWidth - HDR, v0 = sl - DECM, v1 = sl + vw + DECM;
      $$('.blk[data-bx]', E.inner).forEach((b) => {
        const bx = +b.dataset.bx, bw = +b.dataset.bw; if (bx + bw < v0 || bx > v1) return;
        const c = clip(b.dataset.key); if (!c || isRed(c) || isGrey(c)) return;                  /* a red (unsynced) clip stays a plain solid box: no picture over it */ const hh = Math.max(8, b.clientHeight - 2), a = Math.floor(Math.max(0, v0 - bx)), z = Math.ceil(Math.min(bw, v1 - bx));
        if (c.kind === 'video') filmDecor(b, c, a, z, hh); else if (c.kind === 'sound') waveDecor(b, c, a, z, hh);
      });
    }
    const onScroll = () => { if (dRaf) return; dRaf = requestAnimationFrame(() => { dRaf = 0; tickRefresh(false); decorate(); }); };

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
      let entry = null;
      if (!sp && r && r.inverse && r.inverse.length) {
        if (o.joinTo && st.hist.includes(o.joinTo)) { o.joinTo.inv = [...r.inverse, ...o.joinTo.inv]; o.joinTo.fwd = [...o.joinTo.fwd, ...(r.redo || [])]; entry = o.joinTo; }    /* one gesture (a folder dropped: the new track, the clips, the name) = ONE undo step: the later undo first */
        else { entry = { inv: r.inverse, fwd: r.redo || [], label: o.label || '' }; st.hist.push(entry); if (st.hist.length > 50) st.hist.shift(); }
        st.redo = [];
      }
      if (r && typeof r === 'object') Object.defineProperty(r, '_entry', { value: entry || o.joinTo || null, enumerable: false, configurable: true });
      st.busy--; st.next = null;
      st.noMove = !SYNC_OPS.includes(body.op);                                  /* a hand move is not slid (the drag was the motion); a Sync-driven change is */
      await load(); st.noMove = false;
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
      st.busy--; st.next = null; st.noMove = true; await load(); st.noMove = false; say(dir === 'undo' ? 'Undone.' : 'Redone.', 'ok', false); toolbar();
    }

    const NEXTNAME = (k) => { const ts = kindTracks(k), base = k === 'video' ? 'Camera ' : 'Sound '; let n = ts.length + 1; while (ts.some((t) => t.name === base + n)) n++; return base + n; };
    async function addTrack(kind) {
      const nm = NEXTNAME(kind);
      const r = await act({ op: 'add', kind, name: nm }, { msg: 'Added ' + nm + '.', inv: (res) => [{ op: 'hide', track: res.track }], label: 'Added ' + nm });
      if (r) { const tid = r.track && r.track.id ? r.track.id : r.track; const t = (st.d.tracks.find((x) => x.id === tid) || st.d.tracks.find((x) => x.name === nm)); if (t) { const el = byRv('h:' + t.id); if (el) rvFocus(el, true); } }
    }
    async function removeTrack(id) {
      const t = trk(id); if (!t) return;
      const n = st.d.clips.filter((c) => effTrack(c) === id).length, prev = st.d.clips.filter((c) => c.track === id).map((c) => c.key), rest = kindTracks(t.kind).filter((x) => x.id !== id);
      const had = n ? (rest.length ? ` Its ${pl(n, 'clip')} moved to ${rest[0].name}.` : ` Its ${pl(n, 'clip')} now ${n === 1 ? 'has' : 'have'} no track.`) : ' It had no clips.';
      const msg = sp ? `Removed track ${t.name}.${had} Your files are not touched.` : `Hid track ${t.name}.${had}`;
      const hand = st.d.clips.filter((c) => c.track === id && c.hand).map((c) => c.key);
      await act({ op: sp ? 'remove' : 'hide', track: id }, { msg, label: (sp ? 'Removed track ' : 'Hid track ') + t.name, inv: [{ op: 'show', track: id }, ...(hand.length ? [{ op: 'assign', clips: hand, track: id }] : [])] });
      void prev;
    }
    async function renameTrack(id, name, input, joinTo) {
      const t = trk(id); if (!t) return true; name = name.trim();
      if (name === t.name) return true;
      if (!nameOk(name)) { say(T.names, 'bad'); if (input) input.setAttribute('aria-invalid', 'true'); return false; }
      if (tracks().some((x) => x.id !== id && x.name.toLowerCase() === name.toLowerCase())) { say('Another track is already called ' + name + '.', 'bad'); if (input) input.setAttribute('aria-invalid', 'true'); return false; }
      await act({ op: 'rename', track: id, name }, { msg: `Renamed ${t.name} to ${name}.`, inv: [{ op: 'rename', track: id, name: t.name }], label: 'Renamed ' + t.name, joinTo: joinTo || undefined });
      return true;
    }
    function startRename(id) {
      const hd = byRv('h:' + id), t = trk(id); if (!hd || !t) return;
      const tn = $('.ln-tn', hd); const inp = h('input', { class: 'ln-ri', value: t.name, 'aria-label': 'Track name', maxlength: '32', spellcheck: 'false', autocomplete: 'off' });
      tn.replaceWith(inp); st.busy++; inp.focus(); inp.select(); let done = false;
      const end = (commit) => {
        if (done) return; done = true;
        const finish = () => { inp.blur(); st.busy--; const f = st.next; st.next = null; if (f) apply(f); else paint(); const again = byRv('h:' + id); if (again) rvFocus(again, false); };
        if (!commit) { finish(); return; }
        renameTrack(id, inp.value, inp).then((ok) => { if (ok) finish(); else { done = false; inp.focus(); } });
      };
      inp.addEventListener('keydown', (e) => { e.stopPropagation(); if (e.key === 'Enter') { e.preventDefault(); end(true); } else if (e.key === 'Escape') { e.preventDefault(); end(false); } });
      inp.addEventListener('blur', () => { if (!done) end(inp.value.trim() !== t.name && nameOk(inp.value.trim())); });
    }

    /* The drop rules (spec 4, 5.2, 5.3): a track row INCLUDING its gaps is that track; a new track comes only from the dashed rows. items: [{key, kind, name}] */
    async function dropClips(items, target, from, o) {                      /* o (a folder dropped on the ghost track): { names:{video,sound}, after: <track id>, afterKind } */
      o = o || {};
      if (!items.length || !st.d) return;
      const vids = items.filter((i) => i.kind === 'video'), snds = items.filter((i) => i.kind === 'sound'), mixed = vids.length && snds.length;
      const clipsOf = (a) => a.map((i) => i.key);
      const nameOfs = (a) => (a.length === 1 ? a[0].name || a[0].key : pl(a.length, 'clip'));
      if (target === 'new-video' || target === 'new-sound') {
        const calls = [];
        if (vids.length) calls.push(['video', vids]); if (snds.length) calls.push(['sound', snds]);
        const said = [];
        for (const [kind, arr] of calls) {
          const nm = (o.names && o.names[kind]) || NEXTNAME(kind);
          if (o.names) {                                                                    /* a folder dropped on the ghost track: the track is made named after the folder, directly under the hovered track (op add + after_track), then the clips go onto it */
            const r0 = await act({ op: 'add', kind, name: nm, after: o.afterKind === kind ? o.after : undefined, takeDefault: clipsOf(arr) }, { inv: (res) => [{ op: 'hide', track: res.track }], label: 'Added ' + nm });
            if (!r0) continue; const tid = r0.track && r0.track.id ? r0.track.id : r0.track; if (!tid) continue;
            const r1 = await act(Object.assign({ op: 'assign', clips: clipsOf(arr), track: tid }, o.soft ? { soft: true } : {}), { inv: [{ op: 'release', clips: clipsOf(arr) }], label: 'Moved ' + nameOfs(arr), joinTo: r0._entry });
            if (r1) said.push(`Moved ${nameOfs(arr)} to ${nm}.`); continue;
          }
          const r = await act(Object.assign({ op: 'assign', clips: clipsOf(arr), track: kind === 'video' ? 'new-video' : 'new-sound', name: nm }, o.after && o.afterKind === kind ? { after: o.after } : {}, o.soft ? { soft: true } : {}), { inv: (res) => [{ op: 'release', clips: clipsOf(arr) }, { op: 'hide', track: res.track }], label: 'Moved ' + nameOfs(arr) });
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
        const r = await act(Object.assign({ op: 'assign', clips: clipsOf(snds), track: t.id }, o.soft ? { soft: true } : {}), { inv: restore(prev), label: 'Moved ' + nameOfs(snds) });
        if (r) say(`Moved ${nameOfs(snds)} to ${t.name}.` + note, bad ? 'bad' : 'ok', true); return;
      }
      /* a camera track */
      const prevV = vids.map((i) => ({ key: i.key, track: (clip(i.key) || {}).track || null }));
      let did = '';
      if (vids.length) { const r = await act(Object.assign({ op: 'assign', clips: clipsOf(vids), track: t.id }, o.soft ? { soft: true } : {}), { inv: restore(prevV), label: 'Moved ' + nameOfs(vids) }); if (r) did = `Moved ${nameOfs(vids)} to ${t.name}.`; }
      if (snds.length && !mixed) {                                                                       /* a whole-sound drop is BOUND to the camera */
        const prevS = snds.map((i) => ({ key: i.key, bound: (clip(i.key) || {}).bound || null }));
        const r = await act(Object.assign({ op: 'bind', clips: clipsOf(snds), track: t.id }, o.soft ? { soft: true } : {}), { inv: [{ op: 'unbind', clips: clipsOf(snds) }, ...prevS.filter((p) => p.bound).map((p) => ({ op: 'bind', clips: [p.key], track: p.bound }))], label: 'Bound ' + nameOfs(snds) });
        if (r) did = `Sound bound to camera ${t.name}.`;
      }
      if (did) say(did, 'ok', true);
    }
    const restore = (prev) => { const by = new Map(); prev.forEach((p) => { const k = p.track || ''; (by.get(k) || by.set(k, []).get(k)).push(p.key); }); return [...by.entries()].map(([tr, ks]) => (tr ? { op: 'assign', clips: ks, track: tr } : { op: 'release', clips: ks })); };
    const asItems = (keys) => keys.map(clip).filter(Boolean).map((c) => ({ key: c.key, kind: c.kind, name: cname(c) }));

    /* where does a point land? track row (any part) > dashed row > auto */
    function targetAt(x, y) {
      if (!st.d || !st.d.clips.length) return { auto: true };                 /* an empty session (the empty-state card covers the lanes): everything is Auto; a dropped folder makes its own track(s), named after it */
      const el = document.elementFromPoint(x, y); if (!el || !E.wrap.contains(el)) return { auto: true };
      const g = el.closest('[data-ghost]'); if (g) return { track: 'ghost', ghost: g.dataset.ghost, after: st.ghostAt };
      const l = el.closest('[data-lane]'); if (l) return { track: l.dataset.lane };                /* the whole row of a track: header AND timeline */
      return st.fd ? { none: true } : { auto: true };                                              /* a folder dropped anywhere else does nothing */
    }
    /* hover: a track's whole row (header AND timeline) lights up; during a FOLDER drag the ghost track opens under it (and moves when the drag moves to another track) */
    function hint(id) {
      if (st.fd && id && id !== 'ghost') { const t = trk(id); if (t) setGhost(id); }
      if (st.over === id) { dragHint(); return; }
      st.over = id; $$('.ln-row', E.inner).forEach((r) => r.classList.toggle('over', !!id && (r.dataset.lane === id || (id === 'ghost' && r === E.ghost)))); if (E.ghost) E.ghost.classList.toggle('over', id === 'ghost'); $$('.ln-lt', E.inner).forEach((r) => r.classList.toggle('over', !!id && r.dataset.lane === id)); dragHint();
    }
    function outline(on) { st.outline = !!on; E.wrap.classList.toggle('dropping', !!on); if (!on) { hint(null); if (!st.htmlDrag) folderDrag(null); } dragHint(); }
    /* the hint chip over the lanes during a drag: plain add for files, add-and-rename for a folder on a track, the new-track words on the ghost */
    function dragHint() {
      let tx = '';
      if (st.fd || st.outline || st.htmlDrag) {
        const lane = st.over && st.over !== 'ghost' ? trk(st.over) : null;
        if (st.over === 'ghost') tx = 'Drop to add as a new track';
        else if (lane && st.fd) tx = 'Add to this track and rename it to ' + (cleanName(st.fd.name) || st.fd.name);
        else if (lane) tx = 'Add to this track';
        else if (st.fd) tx = 'Hover a track, then drop on it or on the new track';
      }
      E.dhint.textContent = tx; E.dhint.hidden = !tx;
      E.wrap.classList.toggle('fd', !!st.fd);
    }
    /* ----- folder drag: the ghost track ----- */
    function slideRow(el, into) {
      if (!el) return; if (reduced() || !el.animate) { if (!into) el.remove(); return; }
      const hh = el.offsetHeight || ROWH.new, multi = el.classList.contains('ln-gwrap'), op = multi ? 1 : 0.6;
      const keys = into ? [{ height: '0px', opacity: 0, overflow: 'hidden' }, { height: hh + 'px', opacity: op, overflow: 'hidden' }] : [{ height: hh + 'px', opacity: op, overflow: 'hidden' }, { height: '0px', opacity: 0, overflow: 'hidden' }];
      const a = el.animate(keys, { duration: GHOST_MS, easing: EASE, fill: into ? 'none' : 'forwards' });
      if (!into) a.finished.then(() => el.remove(), () => el.remove());
    }
    function setGhost(id) {
      const t = id ? trk(id) : null, same = st.ghostAt === id && E.ghost && E.ghost.isConnected;
      if (same) return;
      const old = E.ghost; E.ghost = null; st.ghostAt = null;
      if (old && old.isConnected) { old.removeAttribute('data-ghost'); old.classList.add('out'); slideRow(old, false); }
      if (!t || !st.fd || !st.fd[t.kind]) return;
      const lane = $('[data-lane="' + cssq(id) + '"]', E.inner); if (!lane) return;
      $$('[data-ghost]', E.inner).forEach((e) => e.remove());                         /* never two ghost sets */
      st.ghostAt = id; E.ghost = ghostRow(t); lane.after(E.ghost); slideRow(E.ghost, true);
    }
    /* f: { name, video?: bool, sound?: bool } or { name, nVideo, nSound } (the shell's counts); null ends the drag */
    function folderDrag(f) {
      if (!f || !f.name) { if (st.fd) { st.fd = null; setGhost(null); st.over = null; $$('.ln-row.over,.ln-lt.over', E.inner).forEach((r) => r.classList.remove('over')); } dragHint(); return; }
      const v = f.video != null ? !!f.video : !(f.nVideo === 0), s = f.sound != null ? !!f.sound : !(f.nSound === 0);
      const dv = (Array.isArray(f.devices) ? f.devices : []).map((d) => cleanName(typeof d === 'string' ? d : d && d.name)).filter(Boolean);       /* the cameras found in the folder (the native hook sends devices:[...]) */
      if (st.fd && st.fd.name === String(f.name) && st.fd.video === v && st.fd.sound === s && st.fd.devices.join('|') === dv.join('|')) return;
      st.fd = { name: String(f.name), video: v, sound: s, devices: dv }; dragHint();
      if (st.ghostAt) { const at = st.ghostAt; if (E.ghost) E.ghost.remove(); E.ghost = null; st.ghostAt = null; setGhost(at); }      /* a new payload at the same spot (2 cameras -> 1, or back): the ghost set is rebuilt from it, a stale row cannot stay */
    }
    /* what a folder drop means. tg = targetAt(): the ghost -> a new track named after the folder, directly under the hovered track; a track -> add and rename it; anything else -> nothing.
       Returns { kind:'new'|'track'|'none', names:{video,sound}, after, afterKind, track, name } (the host turns it into its own call). */
    function folderPlan(tg, f) {
      const nm = cleanName(f && f.name), v = f.video != null ? !!f.video : !(f.nVideo === 0), s = f.sound != null ? !!f.sound : !(f.nSound === 0);
      const uniq = (b) => { let n = b || 'Folder', i = 2; const all = tracks().map((t) => t.name.toLowerCase()); while (all.includes(n.toLowerCase())) n = (b + ' ' + i++).slice(-32); return n; };
      if (tg && tg.ghost) {
        const names = { video: uniq(nm), sound: uniq(v && s ? (nm + ' Audio').slice(0, 32) : nm) }, fdv = (Array.isArray(f.devices) ? f.devices : []).map((d) => cleanName(typeof d === 'string' ? d : d && d.name)).filter(Boolean), dv = tg.ghost === 'video' && fdv.length > 1 ? fdv : null;
        return { kind: 'new', names, devices: dv, after: tg.after, afterKind: tg.ghost, name: nm };            /* devices: one new camera track per camera found in the folder, in order, under the hovered track */
      }
      if (tg && tg.track && trk(tg.track)) return { kind: 'track', track: tg.track, name: nm };
      if (tg && tg.auto) return { kind: 'auto' };                                   /* nothing under the pointer to land on (an empty session): the service makes a track per folder, named after it (the PluralEyes way) */
      return { kind: 'none' };
    }
    async function dropFolder(items, f, tg) {
      const p = folderPlan(tg, f); if (p.kind === 'none') return;
      const kinds = items.map((i) => i.kind);
      if (p.kind === 'new') { await dropClips(items, 'new-' + (kinds.includes(p.afterKind) ? p.afterKind : kinds[0]), false, Object.assign({}, p, { soft: true })); return; }       /* soft: a FOLDER drop binds the track to its device, it is not a hand placement (no lock), same as the Sync+ add; a single-clip drag still locks */
      const before = st.hist.length ? st.hist[st.hist.length - 1] : null;
      await dropClips(items, p.track, false, { soft: true });
      const mine = st.hist.length && st.hist[st.hist.length - 1] !== before ? st.hist[st.hist.length - 1] : null;      /* the assign this drop just made, when it made one */
      if (p.name && items.some((i) => i.kind === trk(p.track).kind)) await renameTrack(p.track, p.name, null, mine);        /* folders only: the track takes the folder's name, in place, in the SAME undo step */
    }

    /* ----- the clip drawer ----- */
    function openClip(key, back) {
      const c = clip(key); if (!c) return;
      if (st.drawer) st.drawer.close(true);
      if (!st.sel.has(key)) setSel([key]);
      const dr = drawer({ title: cname(c), back: back || document.activeElement, onclose: () => { st.drawer = null; } });
      st.drawer = dr; const bd = dr.body;
      const sect = (t, ...k) => h('section', { class: 'dwr-sec' }, h('h3', { text: t }), ...k);
      const s = stateOf(c), t = trk(effTrack(c));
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
      kv('State', stText(c) + (c.reason ? ' (' + c.reason + ')' : '')); kv('Track', t ? t.name : T.noTrack); kv('Kind', c.kind === 'video' ? 'Picture' : 'Sound'); kv('Duration', c.dur ? fmtT(c.dur, null) : ''); kv('Timecode', c.tc);
      bd.append(sect('Checks', facts, c.other_mac ? h('p', { class: 'dwr-n', text: 'Placed on this Mac only' }) : null));
      const hold = h('div', { class: 'dwr-act' });
      if (c.hand) hold.append(h('button', { type: 'button', class: 'btn', 'data-rel': c.key, text: 'Release to automatic' }));
      if (c.bound) hold.append(h('button', { type: 'button', class: 'btn', 'data-unbind': c.key, text: 'Unbind' }));
      if (c.is_dailies) hold.append(h('button', { type: 'button', class: 'btn', 'data-picture': c.key, text: 'Treat as picture' }));
      if (sp && c.kind === 'video' && st.d.clips.some((x) => x.kind === 'video' && x.key !== c.key)) hold.append(h('button', { type: 'button', class: 'btn', 'data-dly': c.key, text: 'Treat as dailies of...' }));
      if (!sp && c.group) hold.append(h('button', { type: 'button', class: 'btn', 'data-split': c.key, text: 'Split out of group' }), h('button', { type: 'button', class: 'btn', 'data-grel': c.group, text: 'Release to automatic' }));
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
        ...(!sp ? [
          { label: 'Group selected clips', id: 'group', disabled: sc.filter((c) => c.kind === 'video').length < 2, act: () => act({ op: 'group', clips: sc.filter((c) => c.kind === 'video').map((c) => c.key) }, { msg: 'Grouped ' + pl(sc.filter((c) => c.kind === 'video').length, 'clip') + '.' }) },
          { label: 'Split out of group', id: 'split', disabled: !sc.some((c) => c.group), act: () => act({ op: 'split', clip: (sc.find((c) => c.group) || {}).key }, { msg: 'Out of the group.' }) },
        ] : []),
        { label: 'Release to automatic', id: 'release', disabled: !sc.some((c) => c.hand), act: () => { const hh = sc.filter((c) => c.hand); return act({ op: 'release', clips: hh.map((c) => c.key) }, { msg: 'Released to automatic.', inv: restore(hh.map((c) => ({ key: c.key, track: c.track }))), label: 'Released' }); } },
        '-',
        { label: 'Sort clips without a track', id: 'sort', act: () => act({ op: 'sort' }, { msg: 'Sorted the clips without a track.' }) },
        '-',
        ...[['s', 'Small tracks'], ['m', 'Medium tracks'], ['l', 'Large tracks']].map(([k, t]) => ({ label: (st.hp === k && !Object.keys(st.hm).length ? '✓ ' : '') + t, id: 'height-' + k, act: () => { st.hp = k; st.hm = {}; saveH(); st.gen++; paint(); toolbar(); say(t + '.', 'ok'); } })),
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
      if (b && E.tb.contains(b) || (b && E.sbar.contains(b)) || (b && E.empty.contains(b)) || (b && E.syncbar && E.syncbar.contains(b))) {
        const a = b.dataset.act;
        if (a === 'undo') doUndo('undo'); else if (a === 'redo') doUndo('redo');
        else if (a === 'zin' || a === 'zout') { if (zRaf) { cancelAnimationFrame(zRaf); zRaf = 0; } setScale(st.scale * (a === 'zin' ? 2 : 0.5)); toolbar(); }
        else if (a === 'fit') { fitNow(); toolbar(); }
        else if (a === 'addtrack') menu(b, [{ label: 'Add camera track', act: () => addTrack('video') }, { label: 'Add sound track', act: () => addTrack('sound') }], { label: 'Add track' });
        else if (a === 'selmenu') selMenu(b);
        else if (a === 'syncopt') optMenu(b);
        else if (a === 'sync') syncNow();
        else if (a === 'addfiles') cfg.addFiles && cfg.addFiles(null); else if (a === 'addfolder') cfg.addFolder && cfg.addFolder(); else if (a === 'export') cfg.onExport && cfg.onExport();
        return;
      }
      const sw = e.target.closest('[data-sw] button');
      if (sw && !sw.disabled) { const id = sw.closest('[data-sw]').dataset.sw, v = sw.dataset.v; if (id === 'media') setMedia(v); else setMc(v); return; }
      const hm = e.target.closest('[data-hm]'); if (hm) { trackMenu(hm, hm.dataset.hm); return; }
      const mv = e.target.closest('[data-move]'); if (mv) { moveMenu(mv, [mv.dataset.move]); return; }
      const gn = e.target.closest('[data-gname]'); if (gn) { startGroupRename(gn); return; }
      if (e.target.closest('[data-notex]')) { E.note.hidden = true; return; }
      const ad = e.target.closest('[data-addtrack]'); if (ad) { addTrack(ad.dataset.addtrack === 'video' ? 'video' : 'sound'); return; }
      const bl = e.target.closest('.blk');
      if (bl && !st.drag) {
        const k = bl.dataset.key;
        if (e.metaKey || e.ctrlKey || e.shiftKey) { const s = new Set(st.sel); s.has(k) ? s.delete(k) : s.add(k); setSel([...s]); } else setSel([k]);
        rvFocus(bl, false); toolbar(); return;
      }
      const hd = e.target.closest('.ln-h[data-rv]'); if (hd) rvFocus(hd, false);
    });
    host.addEventListener('dblclick', (e) => { const bl = e.target.closest('.blk'); if (bl) openClip(bl.dataset.key, bl); });
    /* double-click a track's name: an inline field (Enter or blur saves, Escape cancels; the existing rename op, text only) */
    host.addEventListener('dblclick', (e) => { const tn = e.target.closest && e.target.closest('.ln-h .ln-tn'), hd = tn && tn.closest('[data-track]'); if (hd) { e.preventDefault(); startRename(hd.dataset.track); } });
    host.addEventListener('focusin', (e) => { const x = e.target.closest && e.target.closest('[data-rv]'); if (x && x.dataset.rv !== st.rv) { $$('[data-rv]', host).forEach((y) => { y.tabIndex = y === x ? 0 : -1; }); st.rv = x.dataset.rv; } });
    host.addEventListener('keydown', (e) => {
      const el = e.target; if (isText(el)) return;
      if (el.closest && el.closest('[data-sw]')) { if (['ArrowRight', 'ArrowLeft', 'ArrowDown', 'ArrowUp'].includes(e.key)) { e.preventDefault(); const bs = $$('button:not([disabled])', el.closest('[data-sw]')), i = bs.indexOf(el); const n = bs[(i + (e.key === 'ArrowRight' || e.key === 'ArrowDown' ? 1 : -1) + bs.length) % bs.length]; n.focus(); n.click(); } return; }
      const rv = el.closest && el.closest('[data-rv]');
      if (e.key === '?' && !e.metaKey && !e.ctrlKey) { e.preventDefault(); shortcuts(); return; }
      if (!rv) return;
      const kind = rv.dataset.rv[0], id = rv.dataset.rv.slice(2);
      if (['ArrowRight', 'ArrowLeft', 'ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) { e.preventDefault(); rvMove(e, rv); return; }
      if (e.key === 'Enter') { e.preventDefault(); if (kind === 'b') { openClip(id, rv); } else if (kind === 'h') { const hm = $('[data-hm]', rv); if (hm) trackMenu(hm, id); } return; }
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
    /* a drag from the clip browser may carry a folder: DITLanes.dragged.folder = the folder's name (the items are its clips) */
    const folderOf = (it) => (it && it.folder ? { name: it.folder, video: it.some((i) => i.kind === 'video'), sound: it.some((i) => i.kind === 'sound') } : null);
    const dragEnd = () => { st.htmlDrag = false; folderDrag(null); hint(null); dragHint(); flush(); };
    host.addEventListener('dragover', (e) => {
      const it = api.dragItems(e); if (!it) return; e.preventDefault(); e.dataTransfer.dropEffect = 'move';
      st.htmlDrag = true; folderDrag(folderOf(it)); const tg = targetAt(e.clientX, e.clientY); hint(tg.track || null);
    });
    host.addEventListener('dragleave', (e) => { if (!host.contains(e.relatedTarget)) dragEnd(); });
    host.addEventListener('drop', (e) => {
      const it = api.dragItems(e); if (!it) return; e.preventDefault(); const tg = targetAt(e.clientX, e.clientY), f = folderOf(it); dragEnd();
      if (f) { dropFolder(it, f, tg); return; }                                                     /* a folder: the ghost makes a track, a track row adds + renames, elsewhere nothing */
      if (tg.track && tg.track !== 'ghost') dropClips(it, tg.track, false);
    });
    new ResizeObserver(() => { const n = host.clientWidth > 0 && host.clientWidth < 760; if (st.d && n !== st.narrow && !st.busy) paint(); else if (st.d) { zoomUi(); tickRefresh(false); decorate(); } }).observe(host);

    /* zoom with the pointer: Cmd-scroll (or Ctrl-scroll, which is how a trackpad pinch arrives in Chrome) zooms around the cursor's time; a plain scroll and Shift-scroll keep scrolling (the browser's own).
       Safari / the native window send a pinch as gesture events: the same zoom. Coalesced to one repaint per frame. */
    const bindZoom = () => {
      E.scroll.addEventListener('wheel', (e) => {
        if (!(e.ctrlKey || e.metaKey) || st.narrow || !st.d) return;
        e.preventDefault();
        const dy = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaMode === 2 ? e.deltaY * 400 : e.deltaY, k = e.metaKey ? 0.004 : 0.011;
        zoomTo((zRaf ? zT : st.scale) * Math.exp(-dy * k), e.clientX);
      }, { passive: false });
      let g0 = 0; const gx = () => (E.scroll.getBoundingClientRect().left + HDR + (E.scroll.clientWidth - HDR) / 2);
      E.scroll.addEventListener('gesturestart', (e) => { e.preventDefault(); g0 = st.scale; });
      E.scroll.addEventListener('gesturechange', (e) => { e.preventDefault(); if (g0) zoomTo(g0 * e.scale, e.clientX || gx()); });
      E.scroll.addEventListener('gestureend', (e) => { e.preventDefault(); g0 = 0; });
      E.scroll.addEventListener('scroll', onScroll, { passive: true });
    };
    /* the playhead: press on the ruler and drag; frame-snapped; its timecode flag rides on it */
    host.addEventListener('pointerdown', (e) => {
      const rt = e.target.closest && e.target.closest('.ln-ruler .ln-t[data-ruler]'); if (!rt || e.button !== 0 || !st.d) return;
      e.preventDefault(); const at = (x) => setPlayhead((x - rt.getBoundingClientRect().left - LPAD) / st.scale + st.origin);
      at(e.clientX); const mv = (ev) => at(ev.clientX), up = () => { document.removeEventListener('pointermove', mv, true); document.removeEventListener('pointerup', up, true); };
      document.addEventListener('pointermove', mv, true); document.addEventListener('pointerup', up, true);
    });
    /* track height: drag a lane's bottom edge (live), double-click for the preset */
    host.addEventListener('pointerdown', (e) => {
      const rz = e.target.closest && e.target.closest('[data-rz]'); if (!rz || e.button !== 0) return; e.preventDefault(); e.stopPropagation();
      const id = rz.dataset.rz, t = trk(id); if (!t) return; const y0 = e.clientY, h0 = rowH(t); let raf = 0, ny = y0; document.body.classList.add('ln-rzing');
      const mv = (ev) => { ny = ev.clientY; if (!raf) raf = requestAnimationFrame(() => { raf = 0; st.hm[id] = Math.max(HMIN, Math.min(HMAX, Math.round(h0 + ny - y0))); st.gen++; paint(); }); };
      const up = () => { document.removeEventListener('pointermove', mv, true); document.removeEventListener('pointerup', up, true); document.body.classList.remove('ln-rzing'); if (raf) { cancelAnimationFrame(raf); raf = 0; st.hm[id] = Math.max(HMIN, Math.min(HMAX, Math.round(h0 + ny - y0))); st.gen++; paint(); } saveH(); toolbar(); };
      document.addEventListener('pointermove', mv, true); document.addEventListener('pointerup', up, true);
    }, true);
    host.addEventListener('dblclick', (e) => { const rz = e.target.closest && e.target.closest('[data-rz]'); if (!rz) return; delete st.hm[rz.dataset.rz]; saveH(); st.gen++; paint(); });
    /* keys: Cmd-plus / Cmd-minus / Cmd-0 and Shift-Z (Resolve's fit); free in this app. Not while typing, in a dialog, or with the Player open. */
    const kzoom = (e) => {
      if (!host.isConnected || host.offsetParent === null || !st.d || st.narrow || isText(document.activeElement) || document.querySelector('.dlg-bg') || document.documentElement.classList.contains('pl-open')) return;
      const mod = e.metaKey || e.ctrlKey; if (e.altKey) return;
      if (mod && (e.key === '=' || e.key === '+')) { e.preventDefault(); setScale(st.scale * 2); toolbar(); }
      else if (mod && (e.key === '-' || e.key === '_')) { e.preventDefault(); setScale(st.scale / 2); toolbar(); }
      else if (mod && e.key === '0') { e.preventDefault(); fitNow(); toolbar(); }
      else if (!mod && e.shiftKey && e.key === 'Z') { e.preventDefault(); fitNow(); toolbar(); }
    };
    document.addEventListener('keydown', kzoom);

    const api = {
      el: host, state: () => st, load, apply, say, setSel, openClip, dropClips, targetAt, hint, outline, drawer, menu, doUndo, removeTrack, addTrack, renameTrack, startRename, paint, toolbar,
      folderDrag, folderPlan, dropFolder, setOpt, effTrack, optOf, sliding: () => st.sliding,
      dragItems: (e) => { const dt = e.dataTransfer; if (!dt || ![...(dt.types || [])].includes('application/x-dit-clips')) return null; if (DITLanes.dragged) return DITLanes.dragged; try { return JSON.parse(dt.getData('application/x-dit-clips')); } catch (x) { return null; } },
      zoomTo: (s, x) => setScale(s, x), fit: fitNow, fitScale, setPlayhead, fmtTC, statusRight: () => E.right, T, destroy: () => { clearTimeout(st.timer); host.textContent = ''; }, E
    };
    /* Cmd-Z / Shift-Cmd-Z: the session Undo; a focused text field (a rename, a path) keeps the key for its own text (spec 3) */
    const kz = (e) => {
      if (cfg.undoKeys === false || !host.isConnected || !(e.metaKey || e.ctrlKey) || e.altKey || e.key.toLowerCase() !== 'z') return;
      if (isText(document.activeElement) || document.querySelector('.dlg-bg')) return;
      e.preventDefault(); doUndo(e.shiftKey ? 'redo' : 'undo');
    };
    document.addEventListener('keydown', kz);
    document.addEventListener('dragend', dragEnd);
    const baseDestroy = api.destroy; api.destroy = () => { document.removeEventListener('dragend', dragEnd); clearInterval(st.idleT); document.removeEventListener('keydown', kz); document.removeEventListener('keydown', kzoom); baseDestroy(); };
    frame(); bindZoom(); toolbar(); say('');
    if (cfg.initial) apply(cfg.initial); else load();
    return api;
  }
  return { create, drawer, menu, h, T, STATE, pl, nameOk, ZOOM, dragged: null };
})();
