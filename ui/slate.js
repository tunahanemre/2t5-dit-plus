'use strict';
/* Clips (Library), rounds 5 and 6: one calm row per clip (thumbnail, name, camera, timecode, codec, verify chips, the slate values that are set, Flag and Rating),
   click a row to open its editor (scene, shot, take, episode, label, caption, comment), plus a bulk set for the clips ticked and a grid view. Every edit is saved at once (POST /api/clip/fields, bulk: /api/clip/fields/bulk), the newest edit of a field wins on the server,
   and each row says which Mac last changed what. In-page messages and Undo only - no native dialog. Uses $, $$, esc, api, fb, KIT, VIEWS. */
(() => {
  const LABELS = ['Red', 'Orange', 'Yellow', 'Green', 'Blue', 'Purple', 'Pink', 'Grey'];
  const TXT = [['scene', 'Scene', 's'], ['shot', 'Shot', 's'], ['take', 'Take', 's'], ['episode', 'Episode', 's']];
  const NAMES = { scene: 'Scene', shot: 'Shot', take: 'Take', episode: 'Episode', flag: 'Flag', label: 'Label', rating: 'Rating', caption: 'Caption', comment: 'Comment' };
  const L = { clips: [], sel: new Set(), open: new Set(), last: -1, who: {}, me: 0, group: false, q: '', grid: false };
  const key = (c) => c.job_id + '|' + c.rel;
  const val = (c, f) => { const e = (c.user || {})[f]; return e && e.v != null ? e.v : (f === 'rating' ? 0 : f === 'flag' ? false : ''); };

  /* "changed on <Mac>": the fields grouped by the Mac that last wrote them, newest group first */
  function byLine(c) {
    const g = {};
    Object.entries(c.user || {}).forEach(([f, e]) => { if (!e || !e.ts) return; const k = (e.src === 'slate' ? 's' : 'm') + (e.by == null ? 0 : e.by); const x = g[k] = g[k] || { f: [], ts: '' }; x.f.push(NAMES[f] || f); if (e.ts > x.ts) x.ts = e.ts; });
    const parts = Object.entries(g).sort((a, b) => (a[1].ts < b[1].ts ? 1 : -1)).slice(0, 2);
    if (!parts.length) return '';
    return parts.map(([k, x]) => `${esc(x.f.join(', '))} ${k[0] === 's' ? 'read from the slate' : 'changed'} on <b>${esc(macName(+k.slice(1)))}</b> · ${esc(KIT.ago(x.ts))}`).join(' &nbsp;|&nbsp; ');
  }
  const macName = (slot) => { if (!L.group) return 'this Mac'; const n = L.who[slot]; return slot === L.me ? (n ? n + ' (this Mac)' : 'this Mac') : (n || 'Mac ' + slot); };

  const cname = (c) => c.name || String(c.rel || '').split('/').pop();
  /* the slate values that are set, as read-only chips on the closed row */
  function chipsHtml(c) {
    const out = [];
    [['scene', 'Scene'], ['shot', 'Shot'], ['take', 'Take'], ['episode', 'Episode']].forEach(([f, l]) => {
      const v = val(c, f); if (v === '') return;
      const e = (c.user || {})[f] || {}, fs = e.src === 'slate';           // a value read from the clapperboard says so; typing over it removes the mark
      out.push(`<span class="chip val${fs ? ' fs' : ''}"${fs ? ` title="From the slate (${Math.round((e.conf || 0) * 100)}% sure). Click Edit to correct it."` : ''}>${l} ${esc(v)}${fs ? ' <small>from slate</small>' : ''}</span>`);
    });
    const lab = val(c, 'label'); if (lab) out.push(`<span class="chip val"><i class="dot c-${esc(lab)}"></i>${esc(lab)}</span>`);
    const cap = val(c, 'caption'); if (cap) out.push(`<span class="chip val" title="${esc(cap)}">${esc(cap.length > 40 ? cap.slice(0, 40) + '...' : cap)}</span>`);
    if (val(c, 'comment')) out.push('<span class="chip val">Comment</span>');
    return out.join('');
  }
  function editorHtml(c) {
    const ro = S.ro ? 'disabled' : '', lab = val(c, 'label');
    return `<div class="cl-ed"><div class="cl-f">${TXT.map(([f, l]) => `<label class="f">${l}<input class="s" data-f="${f}" value="${esc(val(c, f))}" ${ro} maxlength="60" autocomplete="off"></label>`).join('')}
        <label class="f">Label<select data-f="label" ${ro}><option value="">No label</option>${LABELS.map((x) => `<option ${x === lab ? 'selected' : ''}>${x}</option>`).join('')}</select></label>
        <label class="f fl">Caption<input data-f="caption" value="${esc(val(c, 'caption'))}" ${ro} maxlength="2000"></label>
        <label class="f fl">Comment<input data-f="comment" value="${esc(val(c, 'comment'))}" ${ro} maxlength="2000"></label></div>
      <div class="cl-by" data-by aria-live="polite">${byLine(c)}</div>${slateHtml(c)}</div>`;
  }
  /* the frame a slate was read from, and the other things read from it (roll, camera, date ...) */
  function slateHtml(c) {
    const s = c.slate; if (!s) return '';
    const more = Object.entries(s.fields || {}).filter(([f]) => !['scene', 'shot', 'take'].includes(f)).map(([f, v]) => `${esc(f)} ${esc(v)}`).join(' · ');
    const at = s.t == null ? '' : ` at ${Math.floor(s.t / 60)}:${String(Math.floor(s.t % 60)).padStart(2, '0')} (${s.region === 'tail' ? 'end of clip' + (s.upside_down ? ', upside down' : '') : 'start of clip'})`;
    return `<div class="cl-slate">${s.thumb ? `<img alt="Slate frame" loading="lazy" src="/api/thumb/${c.job_id}/${encodeURIComponent(c.rel)}?kind=slate">` : ''}
      <div class="small muted">Slate read${at}${s.conf != null ? `, ${Math.round(s.conf * 100)}% sure` : ''}.${more ? `<br>Also on the slate: ${more}` : ''}</div></div>`;
  }
  function rowHtml(c, i) {
    const k = key(c), ro = S.ro ? 'disabled' : '', rate = val(c, 'rating'), isOpen = L.open.has(k);
    const tech = [c.codec, c.res, c.fps && c.fps + ' fps' + (c.fps_flag ? ' (not 25)' : ''), c.tc].filter(Boolean).join(' · ');
    const cps = Object.entries(c.copies || {}).map(([r, s]) => `<span class="chip ${s === 'verified' ? 'ok' : 'warn'}">${esc(r)} ${esc(s)}</span>`).join('');
    return `<article class="clr ${L.sel.has(k) ? 'sel' : ''} ${isOpen ? 'open' : ''}" data-k="${esc(k)}" data-i="${i}">
      <div class="sel0"><input type="checkbox" data-sel aria-label="Select ${esc(cname(c))}" ${L.sel.has(k) ? 'checked' : ''}></div>
      ${c.thumb ? `<img class="th" alt="" loading="lazy" src="/api/thumb/${c.job_id}/${encodeURIComponent(c.rel)}">` : '<span class="th"></span>'}
      <div class="cl-id"><b>${esc(cname(c))}</b>${c.parts > 1 ? ` <span class="chip">${c.parts} parts</span>` : ''}
        <div class="small muted">${esc([c.camera, c.card].filter(Boolean).join(' · '))}</div><div class="small muted">${esc(tech)}</div><div class="chips">${cps}<span data-chips style="display:contents">${chipsHtml(c)}</span></div></div>
      <div class="cl-act"><button type="button" class="flagb" data-flag aria-pressed="${val(c, 'flag') ? 'true' : 'false'}" ${ro}>${val(c, 'flag') ? 'Flagged' : 'Flag'}</button>
        <span class="stars" role="group" aria-label="Rating">${[1, 2, 3, 4, 5].map((n) => `<button type="button" data-rate="${n}" aria-pressed="${n <= rate}" aria-label="${n} star${n > 1 ? 's' : ''}" ${ro}>&#9733;</button>`).join('')}</span>
        <button type="button" class="btn ghost" data-open aria-expanded="${isOpen}">${isOpen ? 'Close' : 'Edit'}</button></div>
      ${isOpen ? editorHtml(c) : ''}</article>`;
  }

  const find = (k) => L.clips.find((c) => key(c) === k);
  const rowOf = (c) => $(`.clr[data-k="${CSS.escape(key(c))}"]`);
  function redraw(c) { const row = rowOf(c); if (row) row.outerHTML = rowHtml(c, +row.dataset.i); }
  function patchRow(c) {
    const row = rowOf(c); if (!row) return;
    const by = $('[data-by]', row); if (by) by.innerHTML = byLine(c);
    $('[data-chips]', row).innerHTML = chipsHtml(c);
    const fl = $('[data-flag]', row); fl.setAttribute('aria-pressed', !!val(c, 'flag')); fl.textContent = val(c, 'flag') ? 'Flagged' : 'Flag';
    $$('[data-rate]', row).forEach((b) => b.setAttribute('aria-pressed', +b.dataset.rate <= val(c, 'rating')));
  }
  /* "Label set to Green on A001_C042" */
  function say(c, field, v) {
    const n = cname(c), s = String(v == null ? '' : v);
    if (field === 'flag') return (v ? 'Flagged ' : 'Unflagged ') + n;
    if (field === 'rating') return v ? `Rating set to ${v} star${v > 1 ? 's' : ''} on ${n}` : `Rating cleared on ${n}`;
    if (s === '') return `${NAMES[field]} cleared on ${n}`;
    return `${NAMES[field]} set to ${s.length > 30 ? s.slice(0, 30) + '...' : s} on ${n}`;
  }
  /* one inline edit: save, update the row, offer Undo */
  async function edit(c, field, value) {
    const before = val(c, field), msg = $('#lmsg');
    if (String(before) === String(value)) return;
    try {
      const r = await api('/clip/fields', { job_id: c.job_id, rel: c.rel, fields: { [field]: value } });
      c.user = r.user; patchRow(c); KIT.say(msg, '');
      KIT.undo(say(c, field, value) + '.', async () => { const r2 = await api('/clip/fields', { job_id: c.job_id, rel: c.rel, fields: { [field]: before } }); c.user = r2.user; if (S.view === 'library') redraw(c); });
    } catch (e) { KIT.say(msg, `${NAMES[field]} not saved on ${cname(c)}: ${e.message}`, 'bad'); redraw(c); }
  }

  /* ---------- bulk ---------- */
  function bulkHtml() {
    const n = L.sel.size; if (!n) return '';
    return `<section class="bulk" aria-label="Set fields on the selected clips"><h3>${n} clip${n > 1 ? 's' : ''} selected: set fields</h3>
      <div class="muted small">Only the boxes you fill in are changed. Everything else on these clips stays as it is.</div>
      <div class="row">${TXT.map(([f, l]) => `<label class="f">${l}<input data-b="${f}" maxlength="60" autocomplete="off"></label>`).join('')}
        <label class="f">Flag<select data-b="flag"><option value="">Keep</option><option value="1">Flagged</option><option value="0">Not flagged</option></select></label>
        <label class="f">Label<select data-b="label"><option value="">Keep</option><option value="__none">No label</option>${LABELS.map((x) => `<option>${x}</option>`).join('')}</select></label>
        <label class="f">Rating<select data-b="rating"><option value="">Keep</option>${[0, 1, 2, 3, 4, 5].map((x) => `<option value="${x}">${x ? x + ' star' + (x > 1 ? 's' : '') : 'No rating'}</option>`).join('')}</select></label></div>
      <div class="row"><label class="f">Caption<input class="w" data-b="caption" maxlength="2000"></label><label class="f">Comment<input class="w" data-b="comment" maxlength="2000"></label></div>
      <details><summary class="small muted">Empty fields instead</summary><div class="row">${['scene', 'shot', 'take', 'episode', 'caption', 'comment'].map((f) => `<label class="chk"><input type="checkbox" data-bclear="${f}"> ${NAMES[f]}</label>`).join('')}</div></details>
      <div class="row"><button class="btn pri" data-bapply>Apply to ${n} clip${n > 1 ? 's' : ''}</button><button class="btn" data-bexport>Export these...</button><button class="btn ghost" data-bnone>Clear selection</button><span id="bmsg" class="note" hidden></span></div></section>`;
  }
  async function bulkApply() {
    const f = {};
    $$('[data-b]').forEach((x) => { const v = x.value.trim ? x.value.trim() : x.value; if (v === '') return; const k = x.dataset.b; f[k] = k === 'flag' ? v === '1' : k === 'label' ? (v === '__none' ? '' : v) : k === 'rating' ? +v : v; });
    $$('[data-bclear]').forEach((x) => { if (x.checked) f[x.dataset.bclear] = ''; });
    const msg = $('#bmsg');
    if (!Object.keys(f).length) return KIT.say(msg, 'Fill in at least one box first.', 'bad');
    const chosen = [...L.sel].map(find).filter(Boolean);
    const prev = chosen.map((c) => ({ c, old: Object.fromEntries(Object.keys(f).map((k) => [k, val(c, k)])) }));
    try {
      const r = await api('/clip/fields/bulk', { clips: chosen.map((c) => ({ job_id: c.job_id, rel: c.rel })), fields: f });
      chosen.forEach((c, i) => { c.user = r.users[i]; patchRow(c); });
      KIT.say(msg, `Set ${Object.keys(f).map((k) => NAMES[k].toLowerCase()).join(', ')} on ${r.n} clip${r.n > 1 ? 's' : ''}.`, 'ok');
      KIT.undo(`${Object.keys(f).map((k) => NAMES[k]).join(', ')} set on ${r.n} clip${r.n > 1 ? 's' : ''}.`, async () => {
        for (const p of prev) { const r2 = await api('/clip/fields', { job_id: p.c.job_id, rel: p.c.rel, fields: p.old }); p.c.user = r2.user; patchRow(p.c); }
      });
    } catch (e) { KIT.say(msg, 'Nothing was changed: ' + e.message, 'bad'); }
  }

  /* ---------- view ---------- */
  function paintList() {
    const host = $('#lib'); if (!host) return;
    host.classList.toggle('lib-grid', L.grid);
    host.innerHTML = L.clips.length ? `<div class="lbody">${L.clips.map(rowHtml).join('')}</div>`
      : `<div class="panel list-empty">${L.q ? `No clips match &ldquo;${esc(L.q)}&rdquo;. <button class="btn" data-lclear>Clear search</button>` : 'No clips yet. They appear here after the first offload.'}</div>`;
    paintBulk();
  }
  function paintBulk() {
    const keep = {}; $$('[data-b]').forEach((x) => { keep[x.dataset.b] = x.value; });
    $('#bulk').innerHTML = bulkHtml();
    $$('[data-b]').forEach((x) => { if (keep[x.dataset.b] != null) x.value = keep[x.dataset.b]; });
    const n = L.sel.size; $('#lcount').textContent = `${L.clips.length} clip${L.clips.length === 1 ? '' : 's'}${n ? ' · ' + n + ' selected' : ''}`;
    $('#lall').textContent = n && n === L.clips.length ? 'Select none' : 'Select all';
    const ex = $('#lexport'); if (ex) ex.textContent = n ? `Export ${n}...` : 'Export...';
    const g = $('#lgrid'); if (g) { g.textContent = L.grid ? 'List' : 'Grid'; g.setAttribute('aria-pressed', String(L.grid)); }
  }
  async function load() {
    const j = await api('/library?q=' + encodeURIComponent(L.q));
    L.clips = j.clips; L.sel = new Set([...L.sel].filter((k) => L.clips.some((c) => key(c) === k))); L.last = -1; paintList();
  }
  async function viewLibrary() {
    L.q = ''; L.sel = new Set(); L.open = new Set();
    try { L.grid = localStorage.getItem('dit-libgrid') === '1'; } catch (e) { L.grid = false; }
    try { const g = await api('/group'); L.group = g.mode === 'group'; L.me = g.this_slot || 0; L.who = Object.fromEntries((g.members || []).map((m) => [m.slot, m.name])); } catch (e) { L.group = false; }
    $('#main').innerHTML = `<div class="lib-bar"><input id="lq" type="search" aria-label="Search clips" placeholder="Search clips: name, camera, scene, caption, codec, checksum" autocomplete="off"><span class="muted small" id="lcount" aria-live="polite"></span>
      <button class="btn" id="lgrid" aria-pressed="false">Grid</button><button class="btn" id="lall">Select all</button><button class="btn pri" id="lexport">Export...</button></div>
      <div id="lmsg" class="note" hidden></div><div id="bulk"></div><div id="lib"><span class="skel"></span><span class="skel"></span></div>`;
    $('#lq').addEventListener('input', debounce(() => { L.q = $('#lq').value; load().catch((e) => KIT.say($('#lmsg'), e.message, 'bad')); }, 250));
    const main = $('#main');
    main.onchange = (e) => {
      const t = e.target, row = t.closest && t.closest('.clr'); if (!row) return;
      if (t.dataset.sel !== undefined) {
        const k = row.dataset.k, i = +row.dataset.i, on = t.checked;
        on ? L.sel.add(k) : L.sel.delete(k); L.last = i; row.classList.toggle('sel', on); paintBulk(); return;
      }
      const c = find(row.dataset.k), f = t.dataset.f; if (c && f) edit(c, f, t.value.trim ? t.value.trim() : t.value);
    };
    main.onclick = (e) => {
      const t = e.target;
      if (t.matches && t.matches('[data-sel]') && e.shiftKey && L.last >= 0) {                 // shift-click selects the range since the last tick
        const row = t.closest('.clr'), i = +row.dataset.i, [a, b] = [Math.min(i, L.last), Math.max(i, L.last)];
        L.clips.slice(a, b + 1).forEach((c) => L.sel.add(key(c))); $$('.clr').forEach((r) => { const on = L.sel.has(r.dataset.k); r.classList.toggle('sel', on); $('[data-sel]', r).checked = on; }); L.last = i; paintBulk(); return;
      }
      const b = t.closest && t.closest('button');
      const row = t.closest && t.closest('.clr'), c = row && find(row.dataset.k);
      if (!b) {                                                                                  // a click on the row itself opens or closes its editor
        if (row && c && !t.closest('input,select,textarea,label,a,.cl-ed')) { L.open.has(row.dataset.k) ? L.open.delete(row.dataset.k) : L.open.add(row.dataset.k); redraw(c); }
        return;
      }
      if (b.dataset.open !== undefined && c) { L.open.has(row.dataset.k) ? L.open.delete(row.dataset.k) : L.open.add(row.dataset.k); redraw(c); const nb = rowOf(c) && $('[data-open]', rowOf(c)); if (nb) nb.focus(); return; }
      if (b.dataset.flag !== undefined && c) return edit(c, 'flag', !val(c, 'flag'));
      if (b.dataset.rate && c) { const n = +b.dataset.rate; return edit(c, 'rating', val(c, 'rating') === n ? 0 : n); }
      if (b.id === 'lall') { L.sel = L.sel.size === L.clips.length ? new Set() : new Set(L.clips.map(key)); paintList(); return; }
      if (b.id === 'lgrid') { L.grid = !L.grid; try { localStorage.setItem('dit-libgrid', L.grid ? '1' : '0'); } catch (x) {} paintList(); return; }
      if (b.dataset.lclear !== undefined) { $('#lq').value = ''; L.q = ''; load(); return; }
      if (b.dataset.bnone !== undefined) { L.sel = new Set(); paintList(); return; }
      if (b.dataset.bapply !== undefined) return bulkApply();
      if (b.id === 'lexport' || b.dataset.bexport !== undefined) { if (window.DITExport) window.DITExport.open({ clips: [...L.sel].map(find).filter(Boolean), shown: L.clips }); }
    };
    await load();
  }
  window.DITSlate = { key, L };
  if (typeof VIEWS !== 'undefined') VIEWS.library = viewLibrary;
})();
