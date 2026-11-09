'use strict';
/* Clips, UI round 2 (the maintainer's own visual notes, 2026-11-08/09). Loaded after slate.js and sync.js; slate.js calls into DITClips2 where marked "CLIPS2".
   1. The short grid card: thumbnail (select box, flag and 5 stars ON the picture) / name on ONE line, middle-cut / ONE sound-status line / Play, Details, Edit as solid-accent boxes
      that share the card width. Every part has a fixed height, so every card is the same height.
   2. Sound cards, both options for him to pick: A = a sound card is a card like a video card (waveform in the picture box); B = the sound card sits under its linked video's
      card, folded to a name line and its tracks, unfolds to exactly a video card's size (no waveform). Switch: Sound cards A / B and Folded / Open in the toolbar (per viewer).
   3. Selection: a slim bar laid over the toolbar row (same box, no height change) and a RIGHT drawer that slides over the grid for the set-fields form and the actions.
   4. Details / Edit of a grid card open the clip drawer (a card never stretches its neighbours).
   5. Collections: a list beside the clips (one per report, smart ones that fill themselves, one click for "a collection per scene / camera / day / card").
      API (contract, feature/ui2-api): GET /api/collections, GET /api/collections/<id>/clips, POST /api/collections {name, filter}, POST /api/collections/per {by},
      POST /api/collections/<id>/delete and /restore. Smart filter keys sent: scene, take, camera, day, card, rating, label, synced. A server without the route hides the panel.
   6. The real NLE app icons (GET /api/nle/icons -> {resolve, premiere, avid, fcp}: PNG url or null) on the export tiles; a null keeps the glyph.
   In-page messages and Undo only - no native dialog. Uses $, $$, esc, api, fb, KIT, S, toast, camLetter, DITSlate, DITSync. */
(() => {
  const ls = (k, d) => { try { const v = localStorage.getItem(k); return v == null ? d : v; } catch (e) { return d; } };
  const lsSet = (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* private window */ } };
  const C = { fold: ls('dit-sndfold', '1') !== '0', ov: new Map(), cols: null, colOK: null, colOn: ls('dit-colp', '') === '' ? matchMedia('(min-width:1100px)').matches : ls('dit-colp', '') === '1', col: null, sd: null };
  const SL = () => window.DITSlate, LL = () => SL().L;
  const key = (c) => c.job_id + '|' + c.rel;
  const base = (n) => String(n || '').split('/').pop();
  const nameOf = (c) => c.name || base(c.rel);
  const val = (c, f) => SL().val(c, f);
  const clock = (s) => { s = Math.max(0, Math.round(+s || 0)); const h = Math.floor(s / 3600); return (h ? h + ':' + String(Math.floor(s % 3600 / 60)).padStart(2, '0') : Math.floor(s / 60)) + ':' + String(s % 60).padStart(2, '0'); };
  const pcl = (g) => 'p' + ((() => { let h = 0; for (const ch of String(g || '')) h = (h * 31 + ch.charCodeAt(0)) >>> 0; return h; })() % 8);   // same hash as sync.js pc()

  const FLAG = '<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true"><path d="M6 21V4h11l-2 4.5 2 4.5H8" stroke="currentColor" stroke-width="2" stroke-linejoin="miter" stroke-linecap="square"/></svg>';
  const STAR = '<svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true"><path d="M12 2.8l2.8 6.1 6.6.7-4.9 4.5 1.4 6.5L12 17.2 6.1 20.6l1.4-6.5-4.9-4.5 6.6-.7z" stroke="currentColor" stroke-width="1.8" stroke-linejoin="miter"/></svg>';
  const CHEV = '<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><path d="M5 9l7 7 7-7" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="square"/></svg>';

  /* ---------- the name: ONE line, cut in the MIDDLE (start kept, then the last characters with the extension), the full name on hover and for a screen reader ---------- */
  function nameHtml(n) {
    const m = /\.[^.]{1,6}$/.exec(n), t = Math.min(n.length, (m ? m[0].length : 0) + 5);
    if (n.length <= t + 4) return `<span class="cc-n1">${esc(n)}</span>`;
    return `<span class="cc-n1">${esc(n.slice(0, n.length - t))}</span><span class="cc-n2">${esc(n.slice(n.length - t))}</span>`;
  }
  const nameBtn = (c) => `<button type="button" class="nmb cc-nb" data-drawer title="${esc(nameOf(c))}" aria-label="${esc(nameOf(c))}: open the details"><span class="cc-nt" aria-hidden="true">${nameHtml(nameOf(c))}</span></button>`;

  /* ---------- the ONE sound-status line ---------- */
  const linkOf = (c) => c.link && c.link.links && c.link.links[0];
  const pctn = (x) => (x == null ? '' : ' ' + Math.round(+x * 100) + '%');
  function sstat(c) {
    const lk = c.link || {}, l = linkOf(c), n = ((lk.links || []).length) - 1;
    if (l) {
      const drift = (lk.links || []).some((x) => x.drift_flag);
      return { id: drift ? 'drift' : 'ok', pc: pcl(l.group), text: `${drift ? 'Check drift' : 'Synced'} · ${base(l.other.name)}${pctn(l.confidence)}${n > 0 ? ' +' + n : ''}`, title: drift ? 'A sound file drifts by more than one frame against this clip.' : '' };
    }
    if (c.kind === 'sound') return lk.state === 'candidates' ? { id: 'cand', text: 'Possible video match' } : { id: 'none', text: 'Not linked to a video' };
    if (lk.state === 'candidates') return { id: 'cand', text: 'Possible sound match' };
    if (lk.state === 'pending') return { id: 'pend', text: 'Matching sound...' };
    return c.has_audio ? { id: 'cam', text: 'Camera audio only' } : { id: 'none', text: 'No sound' };     // has_audio: sent by the library payload when the camera file carries audio
  }
  function copiesHtml(c) {
    const e = Object.entries(c.copies || {}); if (!e.length) return '';
    return `<span class="cc-ab" aria-label="Copies">${e.slice(0, 3).map(([r, s], i) => `<b class="${s === 'verified' ? 'ok' : 'wr'}" title="${esc(r)} ${esc(s)}">${'ABC'[i]}</b>`).join('')}</span>`;
  }
  const statusLine = (c) => { const s = sstat(c); return `<div class="cc-st" data-cst><i class="cc-led ${s.id}${s.pc ? ' sw ' + s.pc : ''}" aria-hidden="true"></i><span class="cc-stt" title="${esc(s.title || s.text)}">${esc(s.text)}</span>${copiesHtml(c)}</div>`; };

  /* ---------- the picture box: select, flag (top right) and stars + length (bottom strip) sit ON the picture ---------- */
  function ctl(c, withSel) {
    const k = key(c), ro = S.ro ? ' disabled' : '', rate = val(c, 'rating'), fl = val(c, 'flag'), dur = c.kind === 'sound' ? (c.sound && c.sound.duration) : c.duration;
    return `${withSel ? `<span class="cc-sel"><input type="checkbox" data-sel aria-label="Select ${esc(nameOf(c))}" ${LL().sel.has(k) ? 'checked' : ''}></span>` : ''}
      <button type="button" class="cc-flag" data-flag aria-pressed="${fl ? 'true' : 'false'}" aria-label="Flag" title="${fl ? 'Flagged' : 'Flag'}"${ro}>${FLAG}</button>
      <div class="cc-strip"><span class="cc-stars" role="group" aria-label="Rating">${[1, 2, 3, 4, 5].map((n) => `<button type="button" data-rate="${n}" aria-pressed="${n <= rate}" aria-label="${n} star${n > 1 ? 's' : ''}"${ro}>${STAR}</button>`).join('')}</span>${dur ? `<span class="cc-dur">${clock(dur)}</span>` : ''}</div>`;
  }
  /* an unlinked sound shows its OWN scene / shot / take: typed values first, else what the recorder wrote into the file (iXML scene, take) */
  function ownScene(c) {
    const ix = (c.sound && c.sound.ixml) || {}, u = (f, k) => (val(c, f) !== '' ? val(c, f) : (ix[k] || '')), p = [['Scene', u('scene', 'scene')], ['Shot', u('shot', 'shot')], ['Take', u('take', 'take')]].filter((x) => x[1]).map((x) => x[0] + ' ' + x[1]).join(' · ');
    return `<span class="cc-scn" data-scn>${esc(p || 'No scene')}</span>`;
  }
  function thumb(c, withSel) {
    if (c.kind === 'sound') return `<div class="cc-th cc-wv">${window.DITSync ? DITSync.wave(c) : ''}${ctl(c, withSel)}${linkOf(c) ? '' : ownScene(c)}<div class="cl-play"></div></div>`;
    return `<div class="cc-th">${c.thumb ? `<img class="th" alt="" loading="lazy" src="/api/thumb/${c.job_id}/${encodeURIComponent(c.rel)}">` : '<span class="th"></span>'}${ctl(c, withSel)}</div>`;
  }
  const btnRow = (c) => `<div class="cc-btn"><button type="button" class="cbtn" ${c.kind === 'sound' ? 'data-play="mix" title="Play the sound"' : 'data-play-clip title="Play this clip (Space)"'}>Play</button><button type="button" class="cbtn" data-drawer>Details</button><button type="button" class="cbtn" data-cedit>Edit</button></div>`;

  /* ---------- a grid card (video, and sound in option A) ---------- */
  function card(c, i) {
    const k = key(c), snd = c.kind === 'sound', cl = camLetter(c.camera), l0 = linkOf(c);
    return `<article class="clr cc ${snd ? 'snd' : 'vid'}${cl && !snd ? ' cam-' + cl : ''}${l0 && snd ? ' ' + pcl(l0.group) : ''}${LL().sel.has(k) ? ' sel' : ''}${snd && c.link && c.link.links && c.link.links.some((x) => /^camera-wav/.test(x.method || '')) ? ' camwav' : ''}" data-k="${esc(k)}" data-i="${i}" data-kind="${esc(c.kind || 'video')}" data-cc>
      ${thumb(c, true)}<div class="cc-nm">${nameBtn(c)}</div>${statusLine(c)}${btnRow(c)}</article>`;
  }

  /* ---------- option B: the sound card under its video, folded or open ---------- */
  const isOpen = (k) => (C.ov.has(k) ? C.ov.get(k) : !C.fold);
  function facts(c) {
    const s = c.sound || {}, rec = s.recorder && ((s.recorder.make || '') + ' ' + (s.recorder.model || '')).trim();
    const l0 = linkOf(c), vc = l0 && SL().find(l0.other.job_id + '|' + l0.other.rel), sx = vc ? [['Scene', 'scene'], ['Shot', 'shot'], ['Take', 'take']].map(([l, f]) => (val(vc, f) !== '' ? l + ' ' + val(vc, f) : '')).filter(Boolean).join(' · ') : '';   // scene / shot / take come from the linked video
    return `<div class="cc-th cs-facts"><div class="cs-f1">${esc([s.rate && (s.rate / 1000) + ' kHz', s.bits && s.bits + ' bit', s.channels && s.channels + ' ch'].filter(Boolean).join(' · '))}</div>
      <div class="cs-f3" title="From the linked video">${esc(sx || 'Scene, shot, take: not set on the video')}</div><div class="cs-f2">${esc([c.tc && 'TC ' + c.tc, rec].filter(Boolean).join(' · '))}</div>${window.DITSync ? DITSync.tracks(c) : ''}${ctl(c, false)}<div class="cl-play"></div></div>`;
  }
  const trackLine = (c) => esc(((c.sound && c.sound.track_names) || []).join(' · ') || 'Sound');
  function sndB(c, i) {
    const k = key(c), o = isOpen(k), l0 = linkOf(c);
    const pct = l0 && l0.confidence != null ? Math.round(l0.confidence * 100) + '%' : '';
    return `<article class="clr cc cs snd${o ? ' open' : ''}${l0 ? ' ' + pcl(l0.group) : ''}${LL().sel.has(k) ? ' sel' : ''}" data-k="${esc(k)}" data-i="${i}" data-kind="sound" data-cc data-cs>
      <div class="cs-w"><div class="cs-in">${facts(c)}</div></div>
      <div class="cc-nm cs-nm"><span class="cs-ck"><input type="checkbox" data-sel aria-label="Select ${esc(nameOf(c))}" ${LL().sel.has(k) ? 'checked' : ''}></span>${l0 ? '<i class="sw" aria-hidden="true"></i>' : ''}${nameBtn(c)}${pct ? `<b class="cs-pct" title="Match confidence">${pct}</b>` : ''}
        <button type="button" class="cs-tg" data-cstog aria-expanded="${o}" aria-label="${o ? 'Fold' : 'Unfold'} the sound card ${esc(nameOf(c))}" title="${o ? 'Fold' : 'Unfold'}">${CHEV}</button></div>
      <div class="cs-w inv"><div class="cs-in"><div class="cs-trk" title="${trackLine(c)}">${trackLine(c)}</div></div></div>
      <div class="cs-w"><div class="cs-in">${statusLine(c)}</div></div>
      <div class="cs-w"><div class="cs-in">${btnRow(c)}</div></div></article>`;
  }
  /* the grid body: option A = one card after another (slate.js arranges a sound right after its first video); option B = a stack per video with its sound cards under it */
  function body(view) {

    const U = LL().under, out = []; let cur = null;
    view.forEach((c, i) => {
      if (c.kind !== 'sound') { cur = { v: c, i, s: [] }; out.push(cur); } else if (U.has(key(c)) && cur) cur.s.push({ c, i }); else out.push({ solo: c, i });
    });
    return out.map((x) => (x.solo ? card(x.solo, x.i) : `<div class="cc-stack">${card(x.v, x.i)}${x.s.map((s) => sndB(s.c, s.i)).join('')}</div>`)).join('');
  }

  /* a saved edit: patch the card in place (never a rebuild: focus stays on the button that was pressed) */
  function patch(row, c) {
    const fl = $('[data-flag]', row); if (fl) { fl.setAttribute('aria-pressed', !!val(c, 'flag')); fl.title = val(c, 'flag') ? 'Flagged' : 'Flag'; }
    $$('[data-rate]', row).forEach((b) => b.setAttribute('aria-pressed', +b.dataset.rate <= val(c, 'rating')));
    const st = $('[data-cst]', row); if (st) st.outerHTML = statusLine(c);
  }

  /* ---------- the toolbar extras ---------- */
  function barHtml() {
    return {
      col: `<button type="button" class="btn" id="lcol" aria-pressed="${C.colOn}" hidden>Collections</button>`,
      snd: `<span class="lsnd" id="lsnd" role="group" aria-label="Sound cards (grid)"><span class="lsnd-l">Sound cards</span><span class="subnav" id="lsndfo" role="group" aria-label="Sound cards under video"><button type="button" data-fold="1" aria-pressed="${C.fold}">Folded</button><button type="button" data-fold="0" aria-pressed="${!C.fold}">Open</button></span></span>`,
      sel: `<div class="selbar" id="selbar" role="region" aria-label="Selection" hidden><button type="button" class="selcount" id="selcount" data-seldrw aria-controls="seldrw" aria-expanded="false">0 selected</button><button type="button" class="btn" data-seldrw>Set fields...</button><button type="button" class="btn" data-bproxy>Make proxies...</button><button type="button" class="btn" data-bexport>Export...</button><button type="button" class="btn ghost" data-bnone>Clear</button></div>`
    };
  }
  /* the view option rows follow the grid switch; B's folded/open follows B */
  function syncBar() {
    const L = LL(), g = $('#lsnd'); if (g) { g.classList.toggle('off', !L.grid); $$('#lsnd button').forEach((b) => { b.disabled = !L.grid; }); $$('#lsndfo button').forEach((b) => { b.disabled = !L.grid; }); }
    const al = $('#colp .col-it[data-col=""] small'); if (al) al.textContent = String(L.total || L.clips.length);
    $$('#lsndfo [data-fold]').forEach((b) => b.setAttribute('aria-pressed', String((b.dataset.fold === '1') === C.fold)));
  }

  /* ---------- selection bar + right drawer ---------- */
  const NAMESX = { scene: 'Scene', shot: 'Shot', take: 'Take', episode: 'Episode', caption: 'Caption', comment: 'Comment' };
  const LABELS = ['Red', 'Orange', 'Yellow', 'Green', 'Blue', 'Purple', 'Pink', 'Grey'];
  const SHOWN = (x) => (x === 'Grey' ? 'Gray' : x);
  function formHtml() {
    return `<p class="muted small sd-lead">Only the boxes you fill in are changed. Everything else on these clips stays as it is.</p>
      <div class="sd-grid">${[['scene', 'Scene'], ['shot', 'Shot'], ['take', 'Take'], ['episode', 'Episode']].map(([f, l]) => `<label class="f">${l}<input data-b="${f}" maxlength="60" autocomplete="off"></label>`).join('')}
        <label class="f">Flag<select data-b="flag"><option value="">Keep</option><option value="1">Flagged</option><option value="0">Not flagged</option></select></label>
        <label class="f">Label<select data-b="label"><option value="">Keep</option><option value="__none">No label</option>${LABELS.map((x) => `<option value="${x}">${SHOWN(x)}</option>`).join('')}</select></label>
        <label class="f">Rating<select data-b="rating"><option value="">Keep</option>${[0, 1, 2, 3, 4, 5].map((x) => `<option value="${x}">${x ? x + ' star' + (x > 1 ? 's' : '') : 'No rating'}</option>`).join('')}</select></label></div>
      <label class="f sd-w">Caption<input data-b="caption" maxlength="2000"></label><label class="f sd-w">Comment<input data-b="comment" maxlength="2000"></label>
      <details class="sd-empty"><summary class="small muted">Empty fields instead</summary><div class="sd-chk">${['scene', 'shot', 'take', 'episode', 'caption', 'comment'].map((f) => `<label class="chk"><input type="checkbox" data-bclear="${f}"> ${NAMESX[f]}</label>`).join('')}</div></details>`;
  }
  let sdOpener = null;
  function openSd(opener) {
    if (C.sd || !LL().sel.size) return;
    sdOpener = opener || document.activeElement;
    const el = document.createElement('aside'); el.className = 'sd'; el.id = 'seldrw'; el.setAttribute('role', 'dialog'); el.setAttribute('aria-modal', 'false'); el.setAttribute('aria-labelledby', 'sd-t');
    el.innerHTML = `<header><h2 id="sd-t" tabindex="-1">0 selected</h2><button type="button" class="btn ghost" data-sdx aria-label="Close the selection panel">&times;</button></header>
      <div class="sd-body">${formHtml()}</div>
      <footer><div class="sd-slot"><div id="bmsg" class="note sd-msg" hidden role="status"></div></div><div class="sd-act"><button type="button" class="btn pri" data-bapply>Apply</button><button type="button" class="btn" data-bproxy>Make proxies...</button><button type="button" class="btn" data-bexport>Export these...</button><button type="button" class="btn ghost" data-bnone>Clear selection</button></div></footer>`;
    document.body.appendChild(el); C.sd = el; syncSd();
    el.addEventListener('click', (e) => {
      const b = e.target.closest && e.target.closest('button'); if (!b) return;
      if (b.dataset.sdx !== undefined) { closeSd(); return; }
      if (b.dataset.bapply !== undefined) { SL().bulkApply(); return; }
      if (b.dataset.bnone !== undefined) { LL().sel = new Set(); SL().paintList(); return; }
      if (b.dataset.bexport !== undefined) { const L = LL(); if (window.DITExport) window.DITExport.open({ clips: [...L.sel].map(SL().find).filter(Boolean), shown: L.clips }); }
    });
    requestAnimationFrame(() => { el.classList.add('on'); });
    const sc = $('#selcount'); if (sc) sc.setAttribute('aria-expanded', 'true');
    const f = $('input', el); if (f) f.focus({ preventScroll: true });
  }
  function closeSd(silent) {
    const el = C.sd; if (!el) return; C.sd = null; el.classList.remove('on');
    const sc = $('#selcount'); if (sc) sc.setAttribute('aria-expanded', 'false');
    const fin = () => el.remove(); if (matchMedia('(prefers-reduced-motion:reduce)').matches || silent) fin(); else setTimeout(fin, 270);
    if (!silent && sdOpener && sdOpener.focus && document.contains(sdOpener) && !sdOpener.closest('[hidden]')) sdOpener.focus({ preventScroll: true }); else if (!silent) { const sc2 = $('#lall'); if (sc2) sc2.focus({ preventScroll: true }); }
  }
  function syncSd() {
    const el = C.sd; if (!el) return; const n = LL().sel.size; if (!n) { closeSd(true); return; }
    $('#sd-t', el).textContent = `${n} selected`; $('[data-bapply]', el).textContent = `Apply to ${n} clip${n > 1 ? 's' : ''}`;
  }
  /* called by slate.js paintBulk() after every selection change */
  function syncSel() {
    const n = LL().sel.size, bar = $('#selbar'); if (!bar) return;
    bar.hidden = !n; $('#selcount', bar).textContent = `${n} selected`;
    const covers = matchMedia('(min-width:761px)').matches;                          // on a desktop the bar covers the toolbar row; on a phone it floats above the bottom bar
    $$('.lib-bar > :not(#selbar)').forEach((x) => { if (n && covers) x.setAttribute('inert', ''); else x.removeAttribute('inert'); });      // the toolbar behind the bar cannot be reached by keyboard while the bar covers it
    syncSd();
  }
  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape' || !C.sd || e.defaultPrevented) return;
    if (KIT.layers.length) return;                                                   // an open dialog / clip drawer answers Esc first
    e.preventDefault(); closeSd();
  });

  /* ---------- Details / Edit drawer: the fields at the top of the clip drawer, saved at once ---------- */
  function drawerFields(c) {
    const ro = S.ro ? 'disabled' : '', lab = val(c, 'label'), TXT = [['scene', 'Scene'], ['shot', 'Shot'], ['take', 'Take'], ['episode', 'Episode']];
    return `<section class="drw-sec dk-fields" id="dk-fields" tabindex="-1" aria-label="Edit fields"><h3>Fields</h3><div class="cl-f">${TXT.map(([f, l]) => `<label class="f">${l}<input class="s" data-f="${f}" value="${esc(val(c, f))}" ${ro} maxlength="60" autocomplete="off"></label>`).join('')}
      <label class="f">Label<select data-f="label" ${ro}><option value="">No label</option>${LABELS.map((x) => `<option value="${x}" ${x === lab ? 'selected' : ''}>${SHOWN(x)}</option>`).join('')}</select></label>
      <label class="f fl">Caption<input data-f="caption" value="${esc(val(c, 'caption'))}" ${ro} maxlength="2000"></label><label class="f fl">Comment<input data-f="comment" value="${esc(val(c, 'comment'))}" ${ro} maxlength="2000"></label></div></section>`;
  }

  /* ---------- collections ---------- */
  const KIND_TXT = { report: 'Report', smart: 'Smart', manual: 'Manual' };
  async function loadCols() {
    try {
      const r = await fetch('/api/collections'); if (!r.ok) throw new Error(String(r.status));
      const j = await r.json(); C.cols = Array.isArray(j) ? j : (j.collections || []); C.colOK = true;
    } catch (e) { C.cols = []; C.colOK = false; }
    paintCols();
  }
  function paintCols() {
    const p = $('#colp'), tg = $('#lcol'), w = $('#libwrap'); if (!p) return;
    if (tg) tg.hidden = !C.colOK;
    if (w) w.classList.toggle('col-on', !!(C.colOK && C.colOn));
    if (tg) tg.setAttribute('aria-pressed', String(!!(C.colOK && C.colOn)));
    if (!C.colOK) { p.innerHTML = ''; return; }
    const L = LL(), grp = (kind, title) => {
      const rows = C.cols.filter((x) => (kind === 'smart' ? x.kind !== 'report' : x.kind === 'report'));
      if (!rows.length) return '';
      return `<h4>${title}</h4><ul class="col-list">${rows.map((x) => `<li><button type="button" class="col-it" data-col="${esc(x.id)}" aria-pressed="${C.col === x.id}" title="${esc(x.name)}"><span class="col-nm">${esc(x.name)}</span><small>${x.count == null ? '' : x.count}</small></button><button type="button" class="col-x" data-coldel="${esc(x.id)}" aria-label="Delete the collection ${esc(x.name)}" title="Delete (Undo is offered)"${S.ro ? ' disabled' : ''}>&times;</button></li>`).join('')}</ul>`;
    };
    p.innerHTML = `<header><h3>Collections</h3><button type="button" class="btn ghost col-close" data-colhide aria-label="Hide the collections">&times;</button></header>
      <div class="col-act"><button type="button" class="btn" data-colnew${S.ro ? ' disabled' : ''}>New smart...</button><button type="button" class="btn" data-colper${S.ro ? ' disabled' : ''}>One per...</button></div>
      <div class="col-scroll"><ul class="col-list"><li><button type="button" class="col-it" data-col="" aria-pressed="${C.col == null}"><span class="col-nm">All clips</span><small>${L.total || L.clips.length}</small></button><span class="col-x"></span></li></ul>
      ${grp('report', 'Reports')}${grp('smart', 'Smart')}${C.cols.length ? '' : '<p class="muted small col-empty">No collections yet. Every report makes one by itself.</p>'}</div>`;
  }
  async function collectionClips(Lx) {
    const j = await api('/collections/' + encodeURIComponent(C.col) + '/clips?q=' + encodeURIComponent(Lx.q || '') + '&limit=' + Lx.limit);   // the server's own library search decides, the collection keeps its members
    const clips = Array.isArray(j) ? j : (j.clips || []);
    return { clips, total: j.total == null ? clips.length : j.total };
  }
  const colById = (id) => (C.cols || []).find((x) => String(x.id) === String(id));
  function paintColBar() {
    const el = $('#colbar'); if (!el) return; const L = LL(), x = C.col != null ? colById(C.col) : null;
    el.className = 'colbar' + (x ? ' on' : '');
    el.innerHTML = x ? `<span class="cb-k">${KIND_TXT[x.kind] || 'Collection'}</span><b class="cb-n" title="${esc(x.name)}">${esc(x.name)}</b><span class="cb-c muted">${L.clips.length} clip${L.clips.length === 1 ? '' : 's'}</span><span class="grow"></span><button type="button" class="btn" data-colplay>Play</button><button type="button" class="btn" data-colexp>Export...</button><button type="button" class="btn ghost" data-col="">Show all clips</button>`
      : `<span class="cb-k">All clips</span><span class="cb-c muted">${L.total || L.clips.length} clip${(L.total || L.clips.length) === 1 ? '' : 's'}</span>`;
  }
  async function pick(id) {
    C.col = id === '' || id == null ? null : id; const L = LL(); L.sel = new Set();
    try { await SL().reload(); } catch (e) { KIT.say($('#lmsg'), e.message, 'bad'); }
    paintCols(); paintColBar();
    if (matchMedia('(max-width:1099px)').matches && C.colOn) { C.colOn = false; paintCols(); }
  }
  async function refreshCols(selectId) {
    await loadCols(); if (selectId != null && colById(selectId)) await pick(selectId); else paintColBar();
  }
  async function delCol(id) {
    const x = colById(id); if (!x) return;
    try { await api('/collections/' + encodeURIComponent(id) + '/delete', {}); } catch (e) { toast('Not deleted: ' + e.message, 5000); return; }
    if (String(C.col) === String(id)) { C.col = null; await SL().reload(); }
    await loadCols(); paintColBar();
    KIT.undo(`Collection "${x.name}" deleted. The clips are untouched.`, async () => { await api('/collections/' + encodeURIComponent(id) + '/restore', {}); await loadCols(); paintColBar(); });
  }
  function opts(vals, cur) { return `<option value="">Any</option>${vals.map((v) => `<option value="${esc(v)}" ${String(v) === String(cur) ? 'selected' : ''}>${esc(v)}</option>`).join('')}`; }
  function newDialog() {
    const clips = LL().clips, uniq = (f) => [...new Set(clips.map(f).filter((v) => v != null && v !== ''))].sort();
    const dlg = KIT.dialog({ title: 'New smart collection', html: `<p class="muted small">It fills itself: every clip that fits all the boxes you fill in, now and later. Nothing on a drive is touched.</p>
      <div id="cn-msg" class="note" hidden role="status"></div>
      <label class="f">Name<input id="cn-name" maxlength="80" autocomplete="off" placeholder="Scene 12A, 4 stars and up"></label>
      <div class="sd-grid"><label class="f">Scene<input data-cf="scene" maxlength="40" autocomplete="off"></label><label class="f">Take<input data-cf="take" maxlength="40" autocomplete="off"></label>
        <label class="f">Camera<select data-cf="camera">${opts(uniq((c) => camLetter(c.camera) || c.camera))}</select></label>
        <label class="f">Shooting day<select data-cf="day">${opts(uniq((c) => c.day))}</select></label>
        <label class="f">Card<select data-cf="card">${opts(uniq((c) => c.card))}</select></label>
        <label class="f">Rating, at least<select data-cf="rating"><option value="">Any</option>${[1, 2, 3, 4, 5].map((n) => `<option value="${n}">${n} star${n > 1 ? 's' : ''}</option>`).join('')}</select></label>
        <label class="f">Label<select data-cf="label"><option value="">Any</option>${LABELS.map((x) => `<option value="${x}">${SHOWN(x)}</option>`).join('')}</select></label>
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
    const BY = [['scene', 'Scene', 'one for every scene number'], ['camera', 'Camera', 'one for every camera'], ['day', 'Shooting day', 'one for every day'], ['card', 'Card', 'one for every card']];
    const dlg = KIT.dialog({ title: 'One collection per...', html: `<p class="muted small">Makes a smart collection for every value it finds. They keep filling themselves. You can delete any of them later.</p><div id="cp-msg" class="note" hidden role="status"></div>
      <div class="cp-list" role="radiogroup" aria-label="One collection per">${BY.map(([v, l, t], i) => `<label class="cp-it"><input type="radio" name="cp" value="${v}" ${i === 0 ? 'checked' : ''}><span><b>${l}</b><small>${t}</small></span></label>`).join('')}</div>
      <div class="dlg-foot"><span class="why"></span><button type="button" class="btn" data-dlg-x2>Cancel</button><button type="button" class="btn pri" id="cp-go">Make them</button></div>` });
    dlg.el.addEventListener('click', async (e) => {
      const b = e.target.closest('button'); if (!b) return;
      if (b.dataset.dlgX2 !== undefined) { dlg.close(); return; }
      if (b.id !== 'cp-go') return;
      const by = ($('input[name="cp"]:checked', dlg.el) || {}).value, before = new Set((C.cols || []).map((x) => String(x.id))); b.disabled = true;
      try {
        const r = await api('/collections/per', { by }); dlg.close(); await loadCols(); paintColBar();      // {created: [collection...], skipped: n}
        const ids = new Set(((r && r.created) || []).map((x) => String(x.id))), made = C.cols.filter((x) => (ids.size ? ids.has(String(x.id)) : !before.has(String(x.id))));
        if (!made.length) toast(`Nothing new: every ${by === 'day' ? 'shooting day' : by} has its collection already.`, 3500);
        else KIT.undo(`Made ${made.length} collection${made.length > 1 ? 's' : ''}, one per ${by === 'day' ? 'shooting day' : by}.`, async () => { for (const x of made) await api('/collections/' + encodeURIComponent(x.id) + '/delete', {}); await loadCols(); paintColBar(); });
      } catch (er) { b.disabled = false; KIT.say($('#cp-msg', dlg.el), 'Not made: ' + er.message, 'bad'); }
    });
  }

  /* ---------- NLE icons ---------- */
  const NLE_KEY = { fcpx: 'fcp', fcp: 'fcp', premiere: 'premiere', resolve: 'resolve', avid: 'avid' };
  const NLE = { icons: null, p: null };
  NLE.load = () => (NLE.p = NLE.p || fetch('/api/nle/icons').then((r) => (r.ok ? r.json() : null)).then((j) => { NLE.icons = j && typeof j === 'object' ? j : {}; decorate(); return NLE.icons; }).catch(() => { NLE.icons = {}; return NLE.icons; }));
  NLE.url = (k) => (NLE.icons && NLE.icons[NLE_KEY[k]]) || null;
  NLE.mark = (k, glyph) => { const u = NLE.url(k); return u ? `<img class="nle-ic" alt="" src="${esc(u)}" width="46" height="46">` : glyph; };
  function decorate() {
    const b = $('#nle-open'); if (!b || b.querySelector('.nle-bic') || !NLE.icons) return;
    const us = ['resolve', 'premiere', 'avid', 'fcp'].map((k) => NLE.icons[k]).filter(Boolean); if (!us.length) return;
    b.insertAdjacentHTML('afterbegin', `<span class="nle-bic" aria-hidden="true">${us.map((u) => `<img alt="" src="${esc(u)}" width="18" height="18">`).join('')}</span>`);
  }
  new MutationObserver(() => { if (NLE.icons && $('#nle-open') && !$('#nle-open .nle-bic')) decorate(); }).observe(document.documentElement, { childList: true, subtree: true });

  /* ---------- wiring (called by slate.js viewLibrary once the page is built) ---------- */
  function wire(main) {
    if (main.__c2) main.removeEventListener('click', main.__c2, true);                       // the page is built again on every visit: exactly one listener, never two that cancel each other
    main.addEventListener('click', main.__c2 = (e) => {
      const t = e.target, row = t.closest && t.closest('.clr[data-cc]');
      const b = t.closest && t.closest('button');
      if (b && b.dataset.seldrw !== undefined) { C.sd ? closeSd() : openSd(b); return; }
      if (b && b.id === 'lcol') { C.colOn = !C.colOn; lsSet('dit-colp', C.colOn ? '1' : '0'); paintCols(); return; }
      if (b && b.dataset.colhide !== undefined) { C.colOn = false; lsSet('dit-colp', '0'); paintCols(); const t2 = $('#lcol'); if (t2) t2.focus(); return; }
      if (b && b.dataset.col !== undefined && b.closest('#colp, #colbar')) { pick(b.dataset.col); return; }
      if (b && b.dataset.coldel !== undefined) { delCol(b.dataset.coldel); return; }
      if (b && b.dataset.colnew !== undefined) { newDialog(); return; }
      if (b && b.dataset.colper !== undefined) { perDialog(); return; }
      if (b && b.dataset.colplay !== undefined) { const c = LL().clips.find((x) => x.kind !== 'sound'); if (c && window.DITPlayer) DITPlayer.open(c); else toast('No video clip in this collection.', 2500); return; }
      if (b && b.dataset.colexp !== undefined) { const L = LL(); if (window.DITExport) window.DITExport.open({ clips: L.clips.filter((x) => x.kind !== 'sound'), shown: L.clips }); return; }
      if (b && b.dataset.fold !== undefined) { C.fold = b.dataset.fold === '1'; C.ov = new Map(); lsSet('dit-sndfold', C.fold ? '1' : '0'); syncBar(); $$('.cs', main).forEach((r) => setOpen(r, !C.fold)); return; }
      if (!row) return;
      if (b && b.dataset.cstog !== undefined) { const o = !isOpen(row.dataset.k); C.ov.set(row.dataset.k, o); setOpen(row, o); return; }
      if (b && b.dataset.cedit !== undefined) { e.stopPropagation(); const c = SL().find(row.dataset.k); if (c) SL().drawer(c, { edit: true }); return; }
      if (!b && !t.closest('input,select,textarea,label,a')) e.stopPropagation();                  // a click on the card body does nothing: the card never opens an editor in the grid
    }, true);
  }
  function setOpen(row, o) {
    row.classList.toggle('open', o); const t = $('[data-cstog]', row);
    if (t) { t.setAttribute('aria-expanded', String(o)); const nm = nameOf(SL().find(row.dataset.k) || { rel: '' }); t.setAttribute('aria-label', `${o ? 'Fold' : 'Unfold'} the sound card ${nm}`); t.title = o ? 'Fold' : 'Unfold'; }
  }
  /* A: "Details" and "Edit" are the same drawer; Edit lands on the fields */
  /* ---------- link an unlinked sound to a video by hand (existing av-sync routes: POST /sync/pair = a locked pair, /sync/unpair = Undo) ---------- */
  const tcSec = (t) => { const m = /(\d+):(\d+):(\d+)[:;](\d+)/.exec(String(t || '')); return m ? +m[1] * 3600 + +m[2] * 60 + +m[3] : null; };
  function linkSection(c) {
    if (c.kind !== 'sound' || linkOf(c)) return '';
    return `<section class="drw-sec dk-link" id="dk-link" aria-label="Link to a video"><h3>Not linked to a video</h3><div class="lk-head"><button type="button" class="btn pri" data-lkopen${S.ro ? ' disabled' : ''}>Link to a video...</button><span class="small muted">Same shooting day first, then the closest timecode.</span></div>
      <input class="lk-q" id="lk-q" type="search" placeholder="Search the project's clips" aria-label="Search the project's clips" autocomplete="off"><div class="lk-list" id="lk-list" role="listbox" aria-label="Video clips of the project"><p class="lk-empty muted small">Press "Link to a video..." to list the clips.</p></div></section>`;
  }
  function lkRows(c, vids, q) {
    const t0 = tcSec(c.tc || (c.sound && c.sound.tc_label)), toks = String(q || '').toLowerCase().split(/\s+/).filter(Boolean);
    return vids.filter((v) => v.kind === 'video' && (c.project_id == null || v.project_id === c.project_id) && (!toks.length || toks.every((t) => JSON.stringify([v.name, v.rel, v.camera, v.card, v.user, v.day]).toLowerCase().includes(t))))
      .map((v) => { const t1 = tcSec(v.tc); return { v, same: c.day != null && v.day === c.day ? 0 : 1, dt: t0 != null && t1 != null ? Math.abs(t1 - t0) : 1e9 }; }).sort((a, b) => a.same - b.same || a.dt - b.dt || (nameOf(a.v) < nameOf(b.v) ? -1 : 1));
  }
  const dtTxt = (s) => (s >= 1e9 ? '' : s < 60 ? s + ' s apart' : s < 3600 ? Math.round(s / 60) + ' min apart' : Math.round(s / 360) / 10 + ' h apart');
  function afterDrawer(d, c, o) {
    let vids = null;
    const paint = () => { const lst = $('#lk-list', d.el); if (!lst || !vids) return; const rows = lkRows(c, vids, ($('#lk-q', d.el) || {}).value);
      lst.innerHTML = rows.length ? rows.slice(0, 200).map(({ v, same, dt }) => `<button type="button" class="lk-it" role="option" data-lkv="${esc(key(v))}" title="Link ${esc(nameOf(c))} to ${esc(nameOf(v))}"><span class="lk-n">${esc(nameOf(v))}</span><small>${esc([v.day != null ? 'Day ' + v.day + (same ? '' : '') : '', v.camera, v.tc, dtTxt(dt)].filter(Boolean).join(' · '))}</small></button>`).join('') : '<p class="lk-empty muted small">No video clip fits.</p>'; };
    d.el.addEventListener('click', async (e) => {
      const b = e.target.closest && e.target.closest('button'); if (!b) return;
      if (b.dataset.lkopen !== undefined) { try { const j = await api('/library?q=&limit=20000'); vids = j.clips || []; paint(); const q = $('#lk-q', d.el); if (q) q.focus({ preventScroll: true }); } catch (er) { const l = $('#lk-list', d.el); if (l) l.innerHTML = `<p class="lk-empty muted small">The clips could not be listed: ${esc(er.message)}</p>`; } return; }
      if (b.dataset.lkv) {
        const v = vids && vids.find((x) => key(x) === b.dataset.lkv); if (!v) return; const body = { vjob: v.job_id, vrel: v.rel, ajob: c.job_id, arel: c.rel };
        b.disabled = true;
        try {
          await api('/sync/pair', body); d.close(); await SL().reload();
          KIT.undo(`${nameOf(c)} linked to ${nameOf(v)} (locked).`, async () => { await api('/sync/unpair', body); await SL().reload(); });
          const row = $(`.clr[data-k="${CSS.escape(key(c))}"]`); if (row) row.scrollIntoView({ block: 'center' });
        } catch (er) { b.disabled = false; toast('Not linked: ' + er.message, 5000); }
      }
    });
    d.el.addEventListener('input', (e) => { if (e.target.id === 'lk-q') paint(); });
    d.el.addEventListener('change', (e) => { const t = e.target, f = t.dataset && t.dataset.f; const cc = SL().find(SL().L.dk); if (cc && f) SL().edit(cc, f, t.value.trim ? t.value.trim() : t.value); });
    if (o && o.edit) { const sec = $('#dk-fields', d.el), i = sec && $('input', sec); if (sec) { sec.scrollIntoView({ block: 'start' }); if (i) i.focus({ preventScroll: true }); } }
  }

  const reset = () => { C.col = null; C.ov = new Map(); closeSd(true); };
  const redraw = (c, i, row) => (row.hasAttribute('data-cs') ? sndB(c, i) : card(c, i));
  window.DITClips2 = { linkSection, reset, redraw, card, body, patch, bar: barHtml, syncBar, syncSel, wire, loadCols, paintCols, paintColBar, collectionClips, active: () => C.col, drawerFields, afterDrawer, closeSd, state: C, nle: NLE, nameHtml, sstat };
  window.DITNle = NLE;
  try { matchMedia('(max-width:1099px)').addEventListener('change', (e) => { if (e.matches && C.colOn) { C.colOn = false; paintCols(); } }); } catch (e) { /* no matchMedia events: the panel is closed on the next pick */ }      // docked panel open on a wide window, window made narrow: it would stay as a fixed overlay over the clip list and the bottom bar
  NLE.load();
})();
