'use strict';
/* 2T5 DIT+ Player: the window Finder opens for RAW files (contract: docs/standalone-player-ui.md). It is a page of its own: the playlist (left drawer), the player (player.js, unchanged
   except small SOLO hooks), the Export panel (the dailies / proxies dialog of proxies.js with a hook for Range and Output) and the Player settings. No project, card or offload screen, no link
   into the main DIT+ window. Keys: all of the in-app player's, plus Cmd+E export, Cmd+P playlist, Cmd+, settings. Classic script: uses solo-shim.js, KIT, DITPlayer, DITProxies, DITPower, DITTheme. */
(() => {
  const ls = (k, d) => { try { const v = localStorage.getItem(k); return v == null ? d : JSON.parse(v); } catch (e) { return d; } };
  const lsSet = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} };
  const pad = (n) => String(Math.floor(n)).padStart(2, '0');
  const dur = (s) => { s = Math.max(0, Math.round(+s || 0)); return `${Math.floor(s / 60)}:${pad(s % 60)}`; };
  const ICON_SND = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M11 5L6 9H3v6h3l5 4zM15.5 8.5a5 5 0 010 7M18.5 5.5a9 9 0 010 13"/></svg>';
  const T = { items: [], cur: null, sel: new Set(), last: null, q: '', sort: ls('dit-solo-sort', 'added'), auto: ls('dit-solo-auto', true), open: ls('dit-solo-pl', true), focus: 0, settings: {}, drag: null };
  const byId = (id) => T.items.find((x) => x.id === id);
  const base = (it) => '/standalone/' + encodeURIComponent(it.id);
  const asClip = (it) => ({ standalone: true, base: base(it), clip_id: it.id, name: it.name, rel: it.name, camera: it.camera, codec: it.codec, res: it.res, fps: it.fps, duration: it.duration, tc: it.tc, kind: 'video' });

  /* ------------------------------------------------------------ the list: filter, sort */
  const tcN = (s) => { const m = /(\d+)[:;](\d+)[:;](\d+)[:;](\d+)/.exec(s || ''); return m ? ((+m[1] * 60 + +m[2]) * 60 + +m[3]) * 100 + +m[4] : 0; };
  function view() {
    let a = T.items.slice(); const q = T.q.trim().toLowerCase();
    if (q) a = a.filter((x) => [x.name, x.camera, x.codec, x.tc, x.dir].join(' ').toLowerCase().includes(q));
    if (T.sort === 'name') a.sort((x, y) => x.name.localeCompare(y.name, undefined, { numeric: true }));
    else if (T.sort === 'tc') a.sort((x, y) => tcN(x.tc) - tcN(y.tc));
    else if (T.sort === 'date') a.sort((x, y) => (y.mtime || 0) - (x.mtime || 0));
    return a;
  }
  function rowHtml(x) {
    const sel = T.sel.has(x.id), snd = +x.sound_count || (x.sound ? 1 : 0);
    return `<div class="sl-row${x.id === T.cur ? ' cur' : ''}" role="option" id="slr-${esc(x.id)}" tabindex="-1" data-id="${esc(x.id)}" aria-selected="${sel}" draggable="${T.sort === 'added'}">
      <input type="checkbox" class="sl-ck" data-ck aria-label="Select ${esc(x.name)}" ${sel ? 'checked' : ''}>
      <img class="sl-th" alt="" loading="lazy" src="/api${base(x)}/frame?f=0&w=160">
      <div class="sl-m"><b title="${esc(x.path || x.name)}">${esc(x.name)}</b><span>${esc(dur(x.duration))} &middot; <span class="chip">${esc([x.fps && x.fps + ' fps', x.codec].filter(Boolean).join(' '))}</span></span><span>TC in ${esc(x.tc || '--:--:--:--')}</span></div>
      <span class="sl-snd${snd ? '' : ' none'}" title="${snd ? 'Sound found for this clip (' + snd + ')' : 'No recorder sound found'}" role="img" aria-label="${snd ? 'Linked sound' : 'No linked sound'}">${ICON_SND}</span>
      <button type="button" class="sl-x" data-rm aria-label="Remove ${esc(x.name)} from the list" title="Remove from the list">&times;</button></div>`;
  }
  function paintList() {
    const d = $('#sl-drawer'); if (!d) return; const v = view(), ns = T.sel.size;
    const keep = $('#sl-q') && document.activeElement === $('#sl-q');
    d.innerHTML = `<div class="sl-dh"><div class="row"><input id="sl-q" class="sl-q" type="search" placeholder="Search the list" aria-label="Search the list" value="${esc(T.q)}" autocomplete="off">
        <select id="sl-sort" aria-label="Sort by"><option value="added" ${T.sort === 'added' ? 'selected' : ''}>My order</option><option value="name" ${T.sort === 'name' ? 'selected' : ''}>Name</option><option value="tc" ${T.sort === 'tc' ? 'selected' : ''}>Timecode</option><option value="date" ${T.sort === 'date' ? 'selected' : ''}>Date</option></select></div>
      <div class="row"><label class="chk"><input type="checkbox" id="sl-auto" ${T.auto ? 'checked' : ''}> Play the next clip when one ends</label></div></div>
      <div class="sl-list" role="listbox" aria-label="Clips" aria-multiselectable="true" tabindex="0" id="sl-lb" ${v.length ? `aria-activedescendant="slr-${esc((v[Math.min(T.focus, v.length - 1)] || {}).id)}"` : ''}>${v.length ? v.map(rowHtml).join('') : `<div class="sl-empty">${T.items.length ? 'No clip matches the search.' : 'Nothing in the list yet. Open files from Finder or drop them here.'}</div>`}</div>
      <div class="sl-df"><span class="small muted">${T.items.length} clip${T.items.length === 1 ? '' : 's'}${ns ? ' &middot; ' + ns + ' selected' : ''}</span>
        <span><button type="button" class="btn" id="sl-all">${ns ? 'Select none' : 'Select all'}</button> <button type="button" class="btn pri" id="sl-exsel" ${ns ? '' : 'disabled'}>Export selected${ns ? ' (' + ns + ')' : ''}</button></span></div>`;
    if (keep) { const q = $('#sl-q'); q.focus(); q.setSelectionRange(q.value.length, q.value.length); }
    const f = $('.sl-row.focus', d); if (f) f.scrollIntoView({ block: 'nearest' });
    markFocus();
  }
  function markFocus() { const v = view(), id = (v[Math.min(T.focus, v.length - 1)] || {}).id; $$('.sl-row').forEach((r) => r.classList.toggle('focus', r.dataset.id === id)); const lb = $('#sl-lb'); if (lb && id) lb.setAttribute('aria-activedescendant', 'slr-' + id); const r = id && $(`.sl-row[data-id="${CSS.escape(id)}"]`); if (r) r.scrollIntoView({ block: 'nearest' }); }
  function setOpen(on, remember = true) {
    T.open = on; if (remember) lsSet('dit-solo-pl', on); const d = $('#sl-drawer'); d.classList.toggle('on', on); $('#sl-pl').setAttribute('aria-pressed', String(on));
    const wide = innerWidth > 760; document.documentElement.style.setProperty('--pw', on && wide ? '320px' : '0px');
    if (on) paintList();
  }

  /* ------------------------------------------------------------ playing */
  function play(id) {
    const it = byId(id); if (!it) return; T.cur = id; const v = view(); T.focus = Math.max(0, v.findIndex((x) => x.id === id));
    document.title = it.name; $('#sl-name').textContent = it.name; const h = $('#sl-hello'); if (h) h.hidden = true;
    DITPlayer.open(asClip(it)); paintList(); watchState(); history.replaceState(null, '', '?id=' + encodeURIComponent(id));
  }
  function step(d) { const v = view(); if (!v.length) return; const i = v.findIndex((x) => x.id === T.cur); const n = v[(i + d + v.length) % v.length]; if (n && n.id !== T.cur) play(n.id); }
  document.addEventListener('ended', (e) => { if (T.auto && e.target && e.target.tagName === 'VIDEO') { const v = view(), i = v.findIndex((x) => x.id === T.cur); if (i >= 0 && i < v.length - 1) play(v[i + 1].id); } }, true);

  function add(items, select) {
    let first = null;
    (items || []).forEach((x) => { if (!x || !x.id) return; const o = byId(x.id); if (o) Object.assign(o, x); else { T.items.push(x); if (!first) first = x.id; } });
    paintList(); if (!T.cur && (first || T.items.length)) play(select || first || T.items[0].id); else if (select) play(select);
  }
  function remove(ids) {
    ids.forEach((id) => { const i = T.items.findIndex((x) => x.id === id); if (i >= 0) T.items.splice(i, 1); T.sel.delete(id); });
    api('/standalone/forget', { ids }).catch(() => {});
    if (ids.includes(T.cur)) { const n = T.items[0]; T.cur = null; if (n) play(n.id); else { DITPlayer.close(true); $('#sl-hello').hidden = false; document.title = '2T5 DIT+ Player'; $('#sl-name').textContent = ''; paintList(); } } else paintList();
  }
  /* files from the Finder, a drop of files or a folder: the app shell hands over their paths; a folder adds every playable clip in it */
  async function openPaths(paths) {
    try { const r = await api('/standalone/open', { paths }); add(r.items || [], (r.items || [])[0] && r.items[0].id); if (r.skipped) toast(`${r.skipped} file${r.skipped > 1 ? 's' : ''} cannot be played`, 3500); }
    catch (e) { toast(e.message, 4500); }
  }
  async function pollSession() {
    if (document.hidden) return; try { const r = await api('/standalone/session'); const fresh = (r.items || []).filter((x) => !byId(x.id)); if (fresh.length || !T.items.length) add(r.items || [], (!T.cur && r.current) || (fresh.length ? fresh[fresh.length - 1].id : null)); } catch (e) {}
  }

  /* ------------------------------------------------------------ list events */
  document.addEventListener('click', (e) => {
    const t = e.target; if (!t.closest) return;
    if (t.closest('#sl-pl')) return setOpen(!T.open);
    if (t.closest('#sl-ex')) return openExport(false);
    if (t.closest('#sl-gear')) return openSettings();
    if (t.closest('#sl-exsel')) return openExport(true);
    if (t.closest('#sl-all')) { if (T.sel.size) T.sel.clear(); else view().forEach((x) => T.sel.add(x.id)); return paintList(); }
    const row = t.closest('.sl-row'); if (!row) return; const id = row.dataset.id;
    if (t.closest('[data-rm]')) return remove([id]);
    if (t.closest('[data-ck]')) { if (e.shiftKey && T.last) { const v = view().map((x) => x.id), a = v.indexOf(T.last), b = v.indexOf(id); v.slice(Math.min(a, b), Math.max(a, b) + 1).forEach((k) => T.sel.add(k)); } else if (t.checked) T.sel.add(id); else T.sel.delete(id); T.last = id; return paintList(); }
    if (e.metaKey || e.ctrlKey) { T.sel.has(id) ? T.sel.delete(id) : T.sel.add(id); T.last = id; return paintList(); }
    if (e.shiftKey && T.last) { const v = view().map((x) => x.id), a = v.indexOf(T.last), b = v.indexOf(id); v.slice(Math.min(a, b), Math.max(a, b) + 1).forEach((k) => T.sel.add(k)); return paintList(); }
    T.last = id; play(id);
  });
  document.addEventListener('input', (e) => { if (e.target.id === 'sl-q') { T.q = e.target.value; const keep = e.target.selectionStart; paintList(); const q = $('#sl-q'); q.focus(); q.setSelectionRange(keep, keep); } });
  document.addEventListener('change', (e) => { if (e.target.id === 'sl-sort') { T.sort = e.target.value; lsSet('dit-solo-sort', T.sort); paintList(); } if (e.target.id === 'sl-auto') { T.auto = e.target.checked; lsSet('dit-solo-auto', T.auto); } });
  /* drag to reorder (My order) */
  document.addEventListener('dragstart', (e) => { const r = e.target.closest && e.target.closest('.sl-row'); if (!r || T.sort !== 'added') return; T.drag = r.dataset.id; e.dataTransfer.effectAllowed = 'move'; try { e.dataTransfer.setData('text/x-sl', r.dataset.id); } catch (x) {} });
  document.addEventListener('dragover', (e) => { const r = e.target.closest && e.target.closest('.sl-row'); if (T.drag && r) { e.preventDefault(); $$('.sl-row.over').forEach((x) => x.classList.remove('over')); r.classList.add('over'); } });
  document.addEventListener('drop', (e) => { const r = e.target.closest && e.target.closest('.sl-row'); if (T.drag && r) { e.preventDefault(); e.stopPropagation(); const from = T.items.findIndex((x) => x.id === T.drag), to = T.items.findIndex((x) => x.id === r.dataset.id); if (from >= 0 && to >= 0 && from !== to) { const [m] = T.items.splice(from, 1); T.items.splice(to, 0, m); } T.drag = null; paintList(); } }, true);
  document.addEventListener('dragend', () => { T.drag = null; $$('.sl-row.over').forEach((x) => x.classList.remove('over')); });
  /* keys inside the list (the player's own keys are off while the list has focus: data-own-keys) */
  document.addEventListener('keydown', (e) => {
    const lb = e.target.closest && e.target.closest('#sl-lb'); if (!lb) return; const v = view(); if (!v.length) return;
    const k = e.key, cur = v[Math.min(T.focus, v.length - 1)];
    if ((k === 'ArrowDown' || k === 'ArrowUp') && e.altKey && T.sort === 'added') { e.preventDefault(); const i = T.items.findIndex((x) => x.id === cur.id), j = i + (k === 'ArrowDown' ? 1 : -1); if (j >= 0 && j < T.items.length) { const [m] = T.items.splice(i, 1); T.items.splice(j, 0, m); T.focus = Math.max(0, Math.min(v.length - 1, T.focus + (k === 'ArrowDown' ? 1 : -1))); paintList(); lb.focus(); } return; }
    if (k === 'ArrowDown') { e.preventDefault(); T.focus = Math.min(v.length - 1, T.focus + 1); if (e.shiftKey) T.sel.add(v[T.focus].id); markFocus(); if (e.shiftKey) paintList(); }
    else if (k === 'ArrowUp') { e.preventDefault(); T.focus = Math.max(0, T.focus - 1); if (e.shiftKey) T.sel.add(v[T.focus].id); markFocus(); if (e.shiftKey) paintList(); }
    else if (k === 'Enter') { e.preventDefault(); play(cur.id); }
    else if (k === ' ') { e.preventDefault(); T.sel.has(cur.id) ? T.sel.delete(cur.id) : T.sel.add(cur.id); paintList(); $('#sl-lb').focus(); }
    else if (k === 'Delete' || k === 'Backspace') { e.preventDefault(); remove(T.sel.size ? [...T.sel] : [cur.id]); }
    else if (k === 'a' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); v.forEach((x) => T.sel.add(x.id)); paintList(); $('#sl-lb').focus(); }
    else if (k === 'Escape') { e.preventDefault(); e.stopPropagation(); document.activeElement.blur(); const p = $('.plyr.solo [data-pl="play"]'); if (p) p.focus(); }
  });
  /* the window's own shortcuts (capture, so they win over the player's) */
  document.addEventListener('keydown', (e) => {
    if (!(e.metaKey || e.ctrlKey) || e.altKey) { if (e.key === 'PageDown' && !e.target.closest('input,select,textarea')) { /* next clip */ } return; }
    const k = e.key.toLowerCase();
    if (k === 'e') { e.preventDefault(); e.stopPropagation(); openExport(false); } else if (k === 'p') { e.preventDefault(); e.stopPropagation(); setOpen(!T.open); } else if (k === ',') { e.preventDefault(); e.stopPropagation(); openSettings(); }
    else if (k === 'arrowdown' || k === ']') { e.preventDefault(); step(1); } else if (k === 'arrowup' || k === '[') { e.preventDefault(); step(-1); }
  }, true);

  /* ------------------------------------------------------------ drops: a WAV joins the sound; files and folders go to the playlist */
  const AUD = /\.(wav|wave|bwf|aif|aiff|mp3|m4a|flac)$/i;
  function bwfStart(buf) {                 /* {sr, timeRef} from a Broadcast WAV: the sample position of the file's first sample since midnight */
    const dv = new DataView(buf); let o = 12, sr = 48000, ref = null; if (dv.getUint32(0) !== 0x52494646) return { sr, ref };
    while (o + 8 <= dv.byteLength) { const id = dv.getUint32(o), sz = dv.getUint32(o + 4, true); if (id === 0x666d7420) sr = dv.getUint32(o + 12, true); else if (id === 0x62657874 && sz >= 346) ref = dv.getUint32(o + 8 + 338, true) + dv.getUint32(o + 8 + 342, true) * 4294967296; if (id === 0x64617461) break; o += 8 + sz + (sz & 1); }
    return { sr, ref };
  }
  async function dropAudio(f) {
    const s = DITPlayer.solo(); if (!s) { toast('Open a clip first, then drop the sound on it', 3500); return; }
    const buf = await f.arrayBuffer(), { sr, ref } = bwfStart(buf), tcSec = (s.tc0 || 0) / (s.fps || 25);
    const off = ref != null ? Math.round(tcSec * sr - ref) : 0;
    DITPlayer.addAudio({ label: f.name, src: 'dropped:' + f.name, ab: buf.slice(0), sample_rate: sr, offset_samples: off, channels: 2, method: ref != null ? 'timecode (BWF)' : 'dropped, starts with the picture' });
    toast(ref != null ? `${f.name}: lined up by its timecode` : `${f.name}: starts with the picture (no timecode in the file)`, 3500);
  }
  let dc = 0; const dz = () => $('#sl-drop');
  addEventListener('dragenter', (e) => { if (T.drag) return; dc++; dz().classList.add('on'); });
  addEventListener('dragleave', () => { dc = Math.max(0, dc - 1); if (!dc) dz().classList.remove('on'); });
  addEventListener('dragover', (e) => { if (!T.drag) e.preventDefault(); });
  addEventListener('drop', (e) => {
    if (T.drag) return; e.preventDefault(); dc = 0; dz().classList.remove('on'); const files = [...(e.dataTransfer.files || [])], paths = [];
    files.forEach((f) => { if (AUD.test(f.name)) dropAudio(f); else if (f.path) paths.push(f.path); });
    if (paths.length) openPaths(paths); else if (files.some((f) => !AUD.test(f.name))) toast('Open video files from Finder, or drag them onto the app', 4000);
  });
  /* the native shell (Wails) reports dropped paths itself */
  if (window.runtime && window.runtime.OnFileDrop) window.runtime.OnFileDrop((x, y, paths) => openPaths(paths), false);

  /* ------------------------------------------------------------ a missing decoder: the first-run item, inline */
  const gateHtml = (g) => `<span class="rdy-need" data-rdy-need>Needs <b>${esc(g.name || g.dep)}</b>: ${g.can_install ? `<button type="button" class="btn" data-solo-install="${esc(g.dep)}">Install</button>` : (g.how && g.how.url ? `<a class="btn" target="_blank" rel="noopener noreferrer" href="${esc(g.how.url)}" data-brand-link>${esc(g.how.label || 'Get it')}</a>` : '<span class="muted">see Player settings</span>')}</span>`;
  function watchState() {
    const st = $('#pl-state'); if (!st || st._w) return; st._w = true;
    new MutationObserver(() => {
      const s = DITPlayer.solo(), n = s && s.info && s.info.needs; const has = $('[data-rdy-need]', st);
      if (st.dataset.state === 'needs_decoder' && n && !has) st.querySelector('.grow').insertAdjacentHTML('beforeend', ' ' + gateHtml(n));
    }).observe(st, { childList: true, attributes: true, attributeFilter: ['data-state'] });
  }
  document.addEventListener('click', async (e) => {
    const b = e.target.closest && e.target.closest('[data-solo-install]'); if (!b) return; b.disabled = true; b.textContent = 'Installing...';
    try { await api('/setup/deps/' + encodeURIComponent(b.dataset.soloInstall) + '/install', {}); for (let i = 0; i < 90; i++) { await new Promise((r) => setTimeout(r, 1500)); const g = await api('/setup/deps'); const it = (g.items || []).find((x) => x.id === b.dataset.soloInstall); if (it && it.status === 'ok') { toast(it.name + ' is installed', 2500); if (T.cur) play(T.cur); if ($('.dlg.px-settings')) openSettings(); return; } } toast('Still installing: check Player settings', 4000); }
    catch (x) { b.disabled = false; b.textContent = 'Install'; toast(x.message, 4500); }
  });

  /* ------------------------------------------------------------ Export: the dailies / proxies dialog, plus Range and Output */
  const SX = Object.assign({ out: '~/Movies/2T5 DIT+', name: '', range: 'whole' }, ls('dit-solo-ex', {}));
  const EXTRA = [
    { id: 'prores422', name: 'ProRes 422', hint: 'ProRes 422 at full size, camera sound, no LUT, no burn-in.', codec: 'prores_422', res: { mode: 'full' }, audio: 'camera', lut: { on: false }, tc_track: { mode: 'source' }, tc_burn: { mode: 'off' }, watermark: { on: false, items: [] } },
    { id: 'prores_hq', name: 'ProRes HQ', hint: 'ProRes 422 HQ at full size, camera sound, no LUT, no burn-in.', codec: 'prores_hq', res: { mode: 'full' }, audio: 'camera', lut: { on: false }, tc_track: { mode: 'source' }, tc_burn: { mode: 'off' }, watermark: { on: false, items: [] } },
    { id: 'h265', name: 'H.265', hint: 'H.265, 1920 wide, camera sound, no LUT, no burn-in.', codec: 'h265', res: { mode: 'width', value: 1920 }, audio: 'camera', lut: { on: false }, tc_track: { mode: 'source' }, tc_burn: { mode: 'off' }, watermark: { on: false, items: [] } },
  ];
  const rangeHtml = (batch) => { const s = DITPlayer.solo() || {}, has = s.inF != null || s.outF != null; const tc = (f) => f == null ? 'start' : f; return `<fieldset class="sx-g"><legend>Range</legend><div class="seg" role="radiogroup" aria-label="Range">
      <label><input type="radio" name="sx-r" data-sx="range" value="whole" ${SX.range !== 'marks' || batch || !has ? 'checked' : ''}><span>Whole clip${batch ? 's' : ''}</span></label>
      <label><input type="radio" name="sx-r" data-sx="range" value="marks" ${SX.range === 'marks' && has && !batch ? 'checked' : ''} ${has && !batch ? '' : 'disabled'}><span>In to out</span></label></div>
      <div class="small muted">${batch ? 'A batch always exports the whole clips.' : has ? `The marks in the player: in frame ${s.inF == null ? 'start' : s.inF}, out frame ${s.outF == null ? 'end' : s.outF}.` : 'Set an in and an out in the player (I and ]) to export only that part.'}</div></fieldset>`; };
  const outHtml = (batch) => `<fieldset class="sx-g"><legend>Output</legend><div class="row"><label class="f grow">Folder<input type="text" data-sx="out" value="${esc(SX.out)}" autocomplete="off" spellcheck="false" aria-label="Output folder"></label><button type="button" class="btn" data-sxbrowse>Choose...</button></div>
      <div class="sx-br" data-sx-br hidden></div>
      ${batch ? '' : `<div class="row"><label class="f grow">File name<input type="text" data-sx="name" value="${esc(SX.name)}" placeholder="Same name as the source" autocomplete="off" spellcheck="false" aria-label="File name"></label></div>`}
      <div class="small muted">${batch ? 'Every file keeps its source name.' : 'Leave the name empty to keep the source name.'} The extension follows the codec.</div></fieldset>`;
  const HOOK = (batch) => ({
    url: '/standalone/export', label: batch ? 'Export selected' : 'Export',
    html: () => rangeHtml(batch) + outHtml(batch),
    init: (o, D) => {
      const s = DITPlayer.solo() || {}; o.audio = { camera: 'camera', recorder: 'synced', both: 'both' }[s.src] || o.audio;
      if (s.lut) { const l = (D.luts || []).find((x) => x.name === s.lut); if (l) { o.lut.on = true; o.lut.mode = 'file'; o.lut.file = l.id; } }
    },
    body: () => {
      const s = DITPlayer.solo() || {}, marks = SX.range === 'marks' && !batch && (s.inF != null || s.outF != null);
      return { clip_ids: (batch ? [...T.sel] : [T.cur]), range: marks ? { mode: 'marks', in_frame: s.inF == null ? 0 : s.inF, out_frame: s.outF == null ? s.n - 1 : s.outF } : { mode: 'whole' }, out_dir: SX.out, name: batch ? '' : SX.name, dest: { mode: 'folder', path: SX.out } };
    },
    reveal: async (job) => { try { await api('/standalone/reveal', { job_id: job && job.id, path: SX.out }); } catch (e) { toast(e.message, 4000); } },
  });
  function openExport(batch) {
    if (batch && !T.sel.size) return toast('Select clips in the playlist first', 2500);
    const its = batch ? [...T.sel].map(byId).filter(Boolean) : [byId(T.cur)].filter(Boolean); if (!its.length) return toast('Open a clip first', 2500);
    DITProxies.open({ clips: its.map(asClip), title: batch ? `Export ${its.length} clips` : `Export ${its[0].name}`, hook: HOOK(batch), presets: EXTRA, defaultPreset: T.settings.player_export_preset });
  }
  document.addEventListener('input', (e) => { const k = e.target.dataset && e.target.dataset.sx; if (!k) return; SX[k] = e.target.value; lsSet('dit-solo-ex', SX); });
  document.addEventListener('change', (e) => { const k = e.target.dataset && e.target.dataset.sx; if (k === 'range') { SX.range = e.target.value; lsSet('dit-solo-ex', SX); } });
  async function browse(path) {
    const box = $('[data-sx-br]'); if (!box) return; box.hidden = false;
    try {
      const j = await api('/standalone/folders?path=' + encodeURIComponent(path || SX.out));
      box.innerHTML = `<div class="sx-p">${esc(j.path)}</div>${j.parent ? `<button type="button" class="d" data-sxgo="${esc(j.parent)}">&larr; Up</button>` : ''}${(j.dirs || []).map((d) => `<button type="button" class="d" data-sxgo="${esc(j.path.replace(/\/$/, '') + '/' + d)}">${esc(d)}</button>`).join('') || '<div class="sx-p">No folders here</div>'}<div class="sx-use"><button type="button" class="btn" data-sxmk="${esc(j.path)}">New folder</button><button type="button" class="btn pri" data-sxuse="${esc(j.path)}">Use this folder</button></div>`;
    } catch (e) { box.innerHTML = `<div class="sx-p">${esc(e.message)}</div>`; }
  }
  document.addEventListener('click', async (e) => {
    const t = e.target.closest && e.target.closest('[data-sxbrowse],[data-sxgo],[data-sxuse],[data-sxmk]'); if (!t) return;
    if (t.matches('[data-sxbrowse]')) { const box = $('[data-sx-br]'); if (box && !box.hidden) { box.hidden = true; return; } return browse(SX.out); }
    if (t.dataset.sxgo) return browse(t.dataset.sxgo);
    if (t.dataset.sxuse) { SX.out = t.dataset.sxuse; lsSet('dit-solo-ex', SX); const i = $('[data-sx="out"]') || $('[data-st="out"]'); if (i) i.value = SX.out; $('[data-sx-br]').hidden = true; if (i && i.dataset.st) { saveSetting('player_export_dir', SX.out); } return; }
    if (t.dataset.sxmk) { const nm = (await askName()) || ''; if (!nm) return; try { const r = await api('/standalone/mkdir', { path: t.dataset.sxmk, name: nm }); browse(r.path); } catch (x) { toast(x.message, 4000); } }
  });
  /* no window.prompt: a small field in the folder list */
  function askName() { return new Promise((res) => { const box = $('[data-sx-br] .sx-use'); box.innerHTML = '<input id="sx-nf" placeholder="Folder name" size="18" maxlength="80" autocomplete="off"> <button type="button" class="btn pri" id="sx-nfo">Create</button>'; const i = $('#sx-nf'); i.focus(); const done = (v) => res(v); $('#sx-nfo').onclick = () => done(i.value.trim()); i.onkeydown = (ev) => { if (ev.key === 'Enter') done(i.value.trim()); }; }); }

  /* ------------------------------------------------------------ Player settings (Cmd+,) */
  async function saveSetting(k, v) { T.settings[k] = v; S.st.settings[k] = v; try { await api('/settings', { [k]: v }); } catch (e) { toast(e.message, 3500); } }
  const SETDEF = { player_export_dir: '~/Movies/2T5 DIT+', player_export_preset: 'dailies', player_find_sound: true, player_default_for_raw: false, lut_library_dir: '', player_default_lut: '' };
  async function loadSettings() { try { const j = await api('/state'); T.settings = Object.assign({}, SETDEF, j.settings || {}); S.st = Object.assign(S.st, j, { settings: T.settings }); if (T.settings.player_export_dir) SX.out = ls('dit-solo-ex', {}).out || T.settings.player_export_dir; } catch (e) { T.settings = Object.assign({}, SETDEF); } return T.settings; }
  const vw = () => Object.assign({ z1: .95, z2: false, pcol: 'red', psens: 1 }, ls('dit-pl-view', {}));
  async function openSettings() {
    await loadSettings(); const s = T.settings, v = vw(); let luts = [], deps = [], ov = ls('dit-pl-ov', {})['0'] || { sets: [] };
    try { const j = await api('/luts'); luts = (Array.isArray(j) ? j : j.luts || []).filter((x) => x && x.name && x.dim !== 1); } catch (e) {}
    try { deps = ((await api('/setup/deps')).items || []).filter((i) => /^(r3d|redline|red_|arri|art_cmd|braw|ffmpeg|video_tools)/.test(i.id)); } catch (e) {}
    const presets = [['edit', 'Edit proxy (ProRes Proxy)'], ['avid', 'Avid (DNxHR)'], ['dailies', 'Review daily (H.264)']].concat(EXTRA.map((x) => [x.id, x.name]));
    const pw = DITPower, theme = (window.DITTheme && DITTheme.get()) || 'dark';
    const dlg = KIT.dialog({ title: 'Player settings', wide: true, html: `<div class="st-g"><fieldset><legend>Export</legend>
        <div class="row"><label class="f">Default folder<input type="text" data-st="out" value="${esc(s.player_export_dir)}" size="34" autocomplete="off" aria-label="Default export folder"></label><button type="button" class="btn" data-sxbrowse>Choose...</button></div><div class="sx-br" data-sx-br hidden></div>
        <div class="row"><label class="f">Default preset<select data-st="player_export_preset">${presets.map(([id, n]) => `<option value="${id}" ${s.player_export_preset === id ? 'selected' : ''}>${esc(n)}</option>`).join('')}</select></label></div></fieldset>
      <fieldset><legend>LUTs</legend><div class="row"><label class="f">LUT library folder<input type="text" data-st="lut_library_dir" value="${esc(s.lut_library_dir)}" size="34" placeholder="the app's own LUT folder" autocomplete="off"></label>
        <label class="f">Default LUT<select data-st="player_default_lut"><option value="">Pick by camera</option>${luts.map((l) => `<option ${s.player_default_lut === l.name ? 'selected' : ''}>${esc(l.name)}</option>`).join('')}</select></label></div></fieldset>
      <fieldset><legend>Exposure tools</legend><div class="row"><label class="f">Zebra level %<input type="number" min="50" max="100" data-pv="z1" value="${Math.round(v.z1 * 100)}"></label><label class="chk"><input type="checkbox" data-pv="z2" ${v.z2 ? 'checked' : ''}> Skin zebra (52 to 56%)</label>
        <label class="f">Peaking colour<select data-pv="pcol">${['red', 'green', 'white'].map((c) => `<option ${v.pcol === c ? 'selected' : ''}>${c}</option>`).join('')}</select></label><label class="f">Peaking sensitivity<select data-pv="psens">${['Low', 'Medium', 'High'].map((c, i) => `<option value="${i}" ${v.psens === i ? 'selected' : ''}>${c}</option>`).join('')}</select></label></div>
        <div class="small muted">False colour follows the Blackmagic scheme and always measures the original log signal: purple below -3 stops, blue -3 to -2, green at 18% grey, pink +0.5 to +1.25, yellow near clip, red at clip. Its bands are fixed.</div></fieldset>
      <fieldset><legend>Overlay sets</legend>${(ov.sets || []).length ? (ov.sets || []).map((o, i) => `<div class="st-set"><b class="grow">${esc(o.name)}</b><button type="button" class="btn" data-st-ovdel="${i}">Remove</button></div>`).join('') : '<div class="small muted">None saved yet. Save one in the player under Overlays.</div>'}</fieldset>
      <fieldset><legend>Sound</legend><label class="chk"><input type="checkbox" data-st="player_find_sound" ${s.player_find_sound !== false ? 'checked' : ''}> Look for sound files beside the clip (same name, matching timecode, GoPro WAVs)</label></fieldset>
      <fieldset><legend>Power</legend><label class="chk"><input type="checkbox" id="st-ps" ${pw.manual() ? 'checked' : ''}> Power saver mode</label> <label class="chk"><input type="checkbox" id="st-psa" ${pw.auto() ? 'checked' : ''}> Switch on by itself on battery</label></fieldset>
      <fieldset><legend>Appearance</legend><div class="seg" role="radiogroup" aria-label="Theme">${[['dark', 'Dark'], ['light', 'Light'], ['system', 'System']].map(([k, l]) => `<label><input type="radio" name="st-th" data-st-theme="${k}" ${theme === k ? 'checked' : ''}><span>${l}</span></label>`).join('')}</div></fieldset>
      <fieldset><legend>Finder</legend><label class="chk"><input type="checkbox" data-st="player_default_for_raw" ${s.player_default_for_raw ? 'checked' : ''}> Open RAW files with 2T5 DIT+ Player by default</label><div class="small muted">Off by default. When it is off, double-clicking a RAW file opens whatever your Mac opened before.</div></fieldset>
      <fieldset><legend>Decoders</legend>${deps.length ? deps.map((d) => `<div class="st-dec"><b>${esc(d.name)}</b><span class="chip ${d.status === 'ok' ? 'ok' : 'warn'}">${d.status === 'ok' ? 'Ready' : d.status === 'outdated' ? 'Needs an update' : 'Missing'}</span>${d.status === 'ok' ? '' : gateHtml({ dep: d.id, name: d.name, can_install: d.can_install, how: d.how })}</div>`).join('') : '<div class="small muted">No decoder information from this Mac.</div>'}</fieldset>
      <div class="small muted">Settings with the same names are shared with 2T5 DIT+ on this Mac. Shortcuts: <kbd class="k">&#8984;E</kbd> export <kbd class="k">&#8984;P</kbd> playlist <kbd class="k">&#8984;,</kbd> settings.</div></div>` });
    dlg.el.classList.add('px-settings'); const el = dlg.el;
    el.addEventListener('change', (e) => {
      const t = e.target;
      if (t.dataset.st) saveSetting(t.dataset.st, t.type === 'checkbox' ? t.checked : t.value);
      else if (t.dataset.pv) { const n = vw(); n[t.dataset.pv] = t.dataset.pv === 'z1' ? Math.min(100, Math.max(50, +t.value)) / 100 : t.dataset.pv === 'z2' ? t.checked : t.dataset.pv === 'psens' ? +t.value : t.value; lsSet('dit-pl-view', n); toast('Applies to the next clip you open', 1800); }
      else if (t.dataset.stTheme) DITTheme.set(t.dataset.stTheme);
      else if (t.id === 'st-ps') pw.setPower({ on: t.checked }); else if (t.id === 'st-psa') pw.setPower({ auto: t.checked });
    });
    el.addEventListener('click', (e) => { const b = e.target.closest('[data-st-ovdel]'); if (!b) return; const all = ls('dit-pl-ov', {}), o = all['0'] || { sets: [] }; o.sets.splice(+b.dataset.stOvdel, 1); o.idx = -1; all['0'] = o; lsSet('dit-pl-ov', all); dlg.close(); openSettings(); });
  }

  /* ------------------------------------------------------------ start */
  async function start() {
    await loadSettings(); setOpen(T.open, false); addEventListener('resize', () => setOpen(T.open, false));
    const want = new URLSearchParams(location.search).get('id'); await pollSession(); if (want && byId(want)) play(want);
    setInterval(pollSession, 3000); if (window.DITPower) DITPower.paint();
  }
  window.DITSolo = { add, openPaths, play, remove, openExport, openSettings, state: T, setOpen };
  start();
})();
