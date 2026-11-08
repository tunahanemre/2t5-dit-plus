'use strict';
/* Clips (Library), rounds 5 and 6: one calm row per clip (thumbnail, name, camera, timecode, codec, verify chips, the slate values that are set, Flag and Rating),
   click a row to open its editor (scene, shot, take, episode, label, caption, comment), plus a bulk set for the clips ticked and a grid view. Every edit is saved at once (POST /api/clip/fields, bulk: /api/clip/fields/bulk), the newest edit of a field wins on the server,
   and each row says which Mac last changed what. In-page messages and Undo only - no native dialog. Uses $, $$, esc, api, fb, KIT, VIEWS. */
(() => {
  const LABELS = ['Red', 'Orange', 'Yellow', 'Green', 'Blue', 'Purple', 'Pink', 'Grey'];
  const TXT = [['scene', 'Scene', 's'], ['shot', 'Shot', 's'], ['take', 'Take', 's'], ['episode', 'Episode', 's']];
  const NAMES = { scene: 'Scene', shot: 'Shot', take: 'Take', episode: 'Episode', flag: 'Flag', label: 'Label', rating: 'Rating', caption: 'Caption', comment: 'Comment' };
  const L = { clips: [], view: [], sel: new Set(), open: new Set(), last: -1, who: {}, me: 0, group: false, q: '', grid: false, kind: 'all', under: new Set(), dk: null, dkh: null };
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
    if (window.DITSync) out.push(DITSync.qc(c));                          // sound QC chips and flags (sync.js)
    return out.join('');
  }
  /* the frame a slate was read from, as a small chip on the row: click it to correct the values */
  function slateChip(c) {
    const s = c.slate; if (!s || !s.thumb) return '';
    const v = ['scene', 'shot', 'take'].map((f) => { const e = (c.user || {})[f]; return e && e.v ? f[0].toUpperCase() + f.slice(1) + ' ' + e.v : ''; }).filter(Boolean).join(' ');
    const unread = !v && s.unread;           // a slate was seen, nothing was sure enough to write: say so, never a guess
    return `<button type="button" class="slate${unread ? ' unread' : ''}" data-slate title="${unread ? "A clapperboard was found but could not be read with enough certainty. Click to type scene / shot / take from the frame." : 'Read from the clapperboard. Click to correct it.'}"><img alt="" loading="lazy" src="/api/thumb/${c.job_id}/${encodeURIComponent(c.rel)}?kind=slate"><span>${unread ? `<span class="sv">Slate found, couldn't read</span>` : `<span class="sv">${esc(v || 'Slate')}</span> <span class="sf">from slate</span>`}</span></button>`;
  }
  function editorHtml(c) {
    const ro = S.ro ? 'disabled' : '', lab = val(c, 'label');
    return `<div class="cl-ed"><div class="cl-f">${TXT.map(([f, l]) => `<label class="f">${l}<input class="s" data-f="${f}" value="${esc(val(c, f))}" ${ro} maxlength="60" autocomplete="off"></label>`).join('')}
        <label class="f">Label<select data-f="label" ${ro}><option value="">No label</option>${LABELS.map((x) => `<option ${x === lab ? 'selected' : ''}>${x}</option>`).join('')}</select></label>
        <label class="f fl">Caption<input data-f="caption" value="${esc(val(c, 'caption'))}" ${ro} maxlength="2000"></label>
        <label class="f fl">Comment<input data-f="comment" value="${esc(val(c, 'comment'))}" ${ro} maxlength="2000"></label></div>
      <div class="cl-by" data-by aria-live="polite">${byLine(c)}</div>${slateHtml(c)}${window.DITSync ? DITSync.detail(c) : ''}</div>`;
  }
  /* the frame a slate was read from, and the other things read from it (roll, camera, date ...) */
  function slateHtml(c) {
    const s = c.slate; if (!s) return '';
    const more = Object.entries(s.fields || {}).filter(([f]) => !['scene', 'shot', 'take'].includes(f)).map(([f, v]) => `${esc(f)} ${esc(v)}`).join(' · ');
    const at = s.t == null ? '' : ` at ${Math.floor(s.t / 60)}:${String(Math.floor(s.t % 60)).padStart(2, '0')} (${s.region === 'tail' ? 'end of clip' + (s.upside_down ? ', upside down' : '') : 'start of clip'})`;
    return `<div class="cl-slate">${s.thumb ? `<img alt="Slate frame" loading="lazy" src="/api/thumb/${c.job_id}/${encodeURIComponent(c.rel)}?kind=slate">` : ''}
      <div class="small muted">${s.unread && !Object.keys(s.fields || {}).length ? `Slate found${at}, but not read with enough certainty, so nothing was filled in. Type scene / shot / take from this frame.` : `Slate read${at}${s.conf != null ? `, ${Math.round(s.conf * 100)}% sure` : ''}.`}${more ? `<br>Also on the slate: ${more}` : ''}</div></div>`;
  }
  function rowHtml(c, i) {
    const k = key(c), ro = S.ro ? 'disabled' : '', rate = val(c, 'rating'), isOpen = L.open.has(k);
    const tech = c.kind === 'sound' && c.sound ? [c.sound.rate && c.sound.rate + ' Hz', c.sound.bits && c.sound.bits + ' bit', c.sound.channels && c.sound.channels + ' ch', c.tc && 'TC ' + c.tc].filter(Boolean).join(' · ')
      : [c.codec, c.res, c.fps && c.fps + ' fps' + (c.fps_flag ? ' (not 25)' : ''), c.tc].filter(Boolean).join(' · ');
    const cps = Object.entries(c.copies || {}).map(([r, s]) => `<span class="chip ${s === 'verified' ? 'ok' : 'warn'}">${esc(r)} ${esc(s)}</span>`).join('');
    const snd = c.kind === 'sound', cl = camLetter(c.camera), l0 = c.link && c.link.links && c.link.links[0], D = window.DITSync;
    const who = snd ? [c.sound && c.sound.recorder && ((c.sound.recorder.make || '') + ' ' + (c.sound.recorder.model || '')).trim(), c.card].filter(Boolean) : [c.camera, c.card].filter(Boolean);
    const swatch = snd ? (l0 && D ? `<i class="sw ${D.pc(l0.group)}" title="Pair colour"></i>` : '') : (cl ? `<i class="sw cam-${cl}" title="Camera ${cl}"></i>` : '');
    const thumb = snd && D ? D.wave(c) : c.thumb ? `<img class="th" alt="" loading="lazy" src="/api/thumb/${c.job_id}/${encodeURIComponent(c.rel)}">` : '<span class="th"></span>';
    return `<article class="clr ${snd ? 'snd' : 'vid'}${cl ? ' cam-' + cl : ''}${L.sel.has(k) ? ' sel' : ''}${isOpen ? ' open' : ''}${snd && L.under.has(k) ? ' under' : ''}${snd && c.link && c.link.links && c.link.links.some((x) => /^camera-wav/.test(x.method || '')) ? ' camwav' : ''}" data-k="${esc(k)}" data-i="${i}" data-kind="${esc(c.kind || 'video')}">
      <div class="sel0"><input type="checkbox" data-sel aria-label="Select ${esc(cname(c))}" ${L.sel.has(k) ? 'checked' : ''}></div>
      ${thumb}
      <div class="cl-id"><div class="nm"><button type="button" class="nmb" data-drawer title="Open the details of this ${snd ? 'sound file' : 'clip'}"><b>${esc(cname(c))}</b></button>${c.parts > 1 ? ` <span class="chip">${c.parts} ${c.take === 'chapters' ? 'chapters' : 'parts'}</span>` : ''}${D ? D.pill(c) : ''}</div>
        <div class="small muted meta">${swatch}${esc(who.join(' · '))}</div><div class="small muted">${esc(tech)}</div>${snd && D ? D.tracks(c) : ''}${snd ? '<div class="cl-play"></div>' : ''}
        ${snd ? '' : slateChip(c)}${D ? D.linkLine(c) : ''}<div class="chips">${cps}<span data-chips style="display:contents">${chipsHtml(c)}</span></div></div>
      <div class="cl-act"><button type="button" class="flagb" data-flag aria-pressed="${val(c, 'flag') ? 'true' : 'false'}" ${ro}>${val(c, 'flag') ? 'Flagged' : 'Flag'}</button>
        <span class="stars" role="group" aria-label="Rating">${[1, 2, 3, 4, 5].map((n) => `<button type="button" data-rate="${n}" aria-pressed="${n <= rate}" aria-label="${n} star${n > 1 ? 's' : ''}" ${ro}>&#9733;</button>`).join('')}</span>
        ${snd ? '' : '<button type="button" class="btn ghost" data-play-clip title="Play this clip (Space)">Play</button>'}<button type="button" class="btn ghost" data-drawer>Details</button><button type="button" class="btn ghost" data-open aria-expanded="${isOpen}">${isOpen ? 'Close' : 'Edit'}</button></div>
      ${isOpen ? editorHtml(c) : ''}</article>`;
  }
  /* video and sound as equals: each sound file sits right under the first video it is linked to, unpaired sound at the end */
  function arrange(clips) {
    const kk = new Map(clips.map((c) => [key(c), c])), placed = new Set(), out = []; L.under = new Set();
    clips.forEach((c) => {
      if (c.kind === 'sound') return;
      out.push(c);
      ((c.link && c.link.links) || []).forEach((l) => { const sk = l.other.job_id + '|' + l.other.rel, s = kk.get(sk); if (s && !placed.has(sk)) { placed.add(sk); L.under.add(sk); out.push(s); } });
    });
    clips.forEach((c) => { if (c.kind === 'sound' && !placed.has(key(c))) out.push(c); });
    return out;
  }
  const visible = () => { L.under = new Set(); return L.kind === 'sound' ? L.clips.filter((c) => c.kind === 'sound') : L.kind === 'video' ? L.clips.filter((c) => c.kind !== 'sound') : arrange(L.clips); };
  const KINDS = [['all', 'All'], ['video', 'Video'], ['sound', 'Sound'], ['match', 'Match']];
  const kindEmpty = () => (L.q ? `No clips match &ldquo;${esc(L.q)}&rdquo;. <button class="btn" data-lclear>Clear search</button>`
    : L.kind === 'sound' ? 'No sound files yet. Plug in the recorder card: it is offloaded like any other card and matched to the video by itself.' : L.kind === 'video' ? 'No video clips yet. They appear here after the first offload.' : 'No clips yet. They appear here after the first offload.');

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
      c.user = r.user; patchRow(c); KIT.say(msg, ''); if (window.DITPlayer) DITPlayer.refresh(c);
      KIT.undo(say(c, field, value) + '.', async () => { const r2 = await api('/clip/fields', { job_id: c.job_id, rel: c.rel, fields: { [field]: before } }); c.user = r2.user; if (S.view === 'library') redraw(c); if (window.DITPlayer) DITPlayer.refresh(c); });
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
      <div class="row"><button class="btn pri" data-bapply>Apply to ${n} clip${n > 1 ? 's' : ''}</button><button class="btn" data-bproxy>Make proxies...</button><button class="btn" data-bexport>Export these...</button><button class="btn ghost" data-bnone>Clear selection</button><span id="bmsg" class="note" hidden></span></div></section>`;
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
    $$('#lkind [data-kind]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.kind === L.kind)));
    if (L.kind === 'match' && window.DITMatch) { host.classList.remove('lib-grid'); L.view = []; DITMatch.paint(host, L.clips, { reload: load, open: openDrawer, find }); paintBulk(); return; }
    L.view = visible();
    host.classList.toggle('lib-grid', L.grid);
    host.innerHTML = L.view.length ? `<div class="lbody">${L.view.map(rowHtml).join('')}</div>` : `<div class="panel list-empty">${kindEmpty()}</div>`;
    paintBulk();
  }
  function paintBulk() {
    const keep = {}; $$('[data-b]').forEach((x) => { keep[x.dataset.b] = x.value; });
    $('#bulk').innerHTML = bulkHtml();
    $$('[data-b]').forEach((x) => { if (keep[x.dataset.b] != null) x.value = keep[x.dataset.b]; });
    const total = L.kind === 'match' ? L.clips.length : L.view.length, n = L.sel.size; $('#lcount').textContent = `${total} ${L.kind === 'sound' ? 'sound file' : 'clip'}${total === 1 ? '' : 's'}${n ? ' · ' + n + ' selected' : ''}`;
    $('#lall').textContent = n && n === L.clips.length ? 'Select none' : 'Select all';
    const ex = $('#lexport'); if (ex) ex.textContent = n ? `Export ${n}...` : 'Export...';
    const g = $('#lgrid'); if (g) { g.textContent = L.grid ? 'List' : 'Grid'; g.setAttribute('aria-pressed', String(L.grid)); }
  }
  async function load() {
    const j = await api('/library?q=' + encodeURIComponent(L.q));
    L.clips = j.clips; L.sel = new Set([...L.sel].filter((k) => L.clips.some((c) => key(c) === k))); L.last = -1; paintList();
    if (L.dkh && L.dk) { const c = find(L.dk); if (c) { const sc = L.dkh.el.querySelector('.drw-body').scrollTop; L.dkh.set(DITSync.drawerBody(c)); L.dkh.el.querySelector('.drw-body').scrollTop = sc; } }
  }
  /* the clip drawer: poster, slate frame, linked sound with nudge, checks, details. Esc / scrim / Close; focus returns to what opened it. */
  function openDrawer(c) {
    if (!window.DITSync) return;
    L.dk = key(c);
    const d = KIT.drawer({ title: cname(c), sub: esc([c.kind === 'sound' ? 'Sound file' : 'Video clip', c.camera, c.card].filter(Boolean).join(' · ')), html: DITSync.drawerBody(c),
      foot: `<button type="button" class="btn" data-drw-edit>Edit fields</button><button type="button" class="btn pri" data-drw-x>Close</button>`, onclose: () => { L.dk = null; L.dkh = null; } });
    L.dkh = d;
    d.el.addEventListener('click', (e) => {
      const cc = find(L.dk); if (!cc) return;
      const b = e.target.closest && e.target.closest('button'); if (!b) return;
      if (b.dataset.drwEdit !== undefined) { d.close(); L.open.add(L.dk); redraw(cc); const r = rowOf(cc); if (r) r.scrollIntoView({ block: 'center' }); return; }
      DITSync.click(e, cc, load, d.el);
    });
  }
  /* a link pill / coverage segment / candidate: scroll to the other clip and flash it in the pair colour */
  function jump(k, pcl) {
    if (L.kind !== 'all') { L.kind = 'all'; paintList(); }
    const c = find(k); if (!c) return; let r = rowOf(c);
    if (!r && L.q) { L.q = ''; const q = $('#lq'); if (q) q.value = ''; load().then(() => jump(k, pcl)); return; }
    if (!r) return;
    r.scrollIntoView({ block: 'center', behavior: matchMedia('(prefers-reduced-motion:reduce)').matches ? 'auto' : 'smooth' });
    r.classList.remove('p0', 'p1', 'p2', 'p3', 'p4', 'p5', 'p6', 'p7'); if (pcl) r.classList.add(pcl);
    r.classList.add('flash'); setTimeout(() => r.classList.remove('flash'), 1700);
    const nb = $('[data-drawer]', r); if (nb) nb.focus({ preventScroll: true });
  }
  async function viewLibrary() {
    L.q = ''; L.sel = new Set(); L.open = new Set();
    try { L.kind = localStorage.getItem('dit-libkind') || 'all'; if (!KINDS.some((x) => x[0] === L.kind)) L.kind = 'all'; } catch (e) { L.kind = 'all'; }
    try { L.grid = localStorage.getItem('dit-libgrid') === '1'; } catch (e) { L.grid = false; }
    try { const g = await api('/group'); L.group = g.mode === 'group'; L.me = g.this_slot || 0; L.who = Object.fromEntries((g.members || []).map((m) => [m.slot, m.name])); } catch (e) { L.group = false; }
    $('#main').innerHTML = `<div class="lib-bar"><input id="lq" type="search" aria-label="Search clips" placeholder="Search clips: name, camera, scene, caption, codec, checksum. Filters: kind:sound qc:clipping scene:12 take:3 circled:yes wild:yes state:unmatched" autocomplete="off"><span class="muted small" id="lcount" aria-live="polite"></span>
      <span class="subnav" id="lkind" role="group" aria-label="Show">${KINDS.map(([v, l]) => `<button type="button" data-kind="${v}" aria-pressed="${v === L.kind}">${l}</button>`).join('')}</span>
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
        L.view.slice(a, b + 1).forEach((c) => L.sel.add(key(c))); $$('.clr').forEach((r) => { const on = L.sel.has(r.dataset.k); r.classList.toggle('sel', on); $('[data-sel]', r).checked = on; }); L.last = i; paintBulk(); return;
      }
      const b = t.closest && t.closest('button');
      const row = t.closest && t.closest('.clr'), c = row && find(row.dataset.k);
      if (b && b.dataset.kind) { L.kind = b.dataset.kind; try { localStorage.setItem('dit-libkind', L.kind); } catch (x) {} paintList(); return; }
      if (b && c && b.dataset.drawer !== undefined) { openDrawer(c); return; }
      if (b && c && b.dataset.slate !== undefined) { L.open.add(row.dataset.k); redraw(c); const f = rowOf(c) && $('[data-f="scene"]', rowOf(c)); if (f) f.focus(); return; }
      if (b && c && window.DITSync && DITSync.click(e, c, load, row)) return;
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
  window.DITSlate = { key, L, jump, drawer: openDrawer, find, reload: () => load(), edit, val, cname };
  if (typeof VIEWS !== 'undefined') VIEWS.library = viewLibrary;
})();
