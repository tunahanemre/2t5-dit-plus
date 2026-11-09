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
          h('span', { class: 'cb-m' }, h('span', { class: 'cb-nm', text: r.name }), h('span', { class: 'cb-sub', text: [r.camera, r.dur_s ? clock(r.dur_s) : '', r.state_text].filter(Boolean).join(' · ') })),
          h('span', { class: 'cb-tk', text: tn || 'No track', title: tn ? 'On ' + tn : 'No track' }),
          h('button', { type: 'button', class: 'cb-add', 'data-add': r.key, tabindex: '-1', 'aria-label': 'Add ' + r.name + ' to a track', text: 'Add to track...' }));
        E.list.append(row);
      });
      if (keep) { const again = [...E.list.children].find((x) => x.dataset.key === keep); if (again) again.focus({ preventScroll: true }); }
    }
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
  return { create };
})();
