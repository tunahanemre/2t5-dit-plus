'use strict';
/* 2T5 DIT+ Player: the window Finder opens for RAW files. Contract: docs/standalone-player.md of feature/finder-open (the page-side notes are in docs/standalone-player-ui.md). It is a page of its own:
   the playlist (left drawer), the player (player.js, unchanged except small SOLO hooks), the Export panel (the dailies / proxies dialog of proxies.js with a hook for Range and Output), the sound
   finder and the Player settings. No project, card or offload screen, no link into the main DIT+ window. The page never sends a path to a media route: only the shell (Finder events, drops,
   the file / folder dialogs of window.go.main.Shell) names files. Keys: all of the in-app player's, plus Cmd+E export, Cmd+P playlist, Cmd+, settings.
   Classic script: uses solo-shim.js (api maps the main app's calls onto the Player routes), KIT, DITPlayer, DITProxies, DITPower, DITTheme. */
(() => {
  const ls = (k, d) => { try { const v = localStorage.getItem(k); return v == null ? d : JSON.parse(v); } catch (e) { return d; } };
  const lsSet = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} };
  const pad = (n) => String(Math.floor(n)).padStart(2, '0');
  const dur = (s) => { s = Math.max(0, Math.round(+s || 0)); return `${Math.floor(s / 60)}:${pad(s % 60)}`; };
  const shell = () => (window.go && window.go.main && window.go.main.Shell) || null;           /* the Go shell's bound object: native dialogs, Finder reveal */
  const ICON_SND = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M11 5L6 9H3v6h3l5 4zM15.5 8.5a5 5 0 010 7M18.5 5.5a9 9 0 010 13"/></svg>';
  const T = { items: [], cur: null, sel: new Set(), last: null, q: '', sort: ls('dit-solo-sort', 'added'), auto: ls('dit-solo-auto', true), open: ls('dit-solo-pl', true), focus: 0, settings: {}, drag: null, snd: {}, srvCur: null, sig: '', lastOk: false, sound: null };
  const byId = (id) => T.items.find((x) => x.id === id);
  const base = (it) => '/standalone/' + encodeURIComponent(it.id);
  const asClip = (it) => ({ standalone: true, base: base(it), clip_id: it.id, name: it.name, rel: it.name, camera: it.camera, codec: it.codec, res: it.res, fps: it.fps, duration: it.duration, tc: it.tc, kind: 'video' });
  const norm = (x) => ({ id: x.id, name: x.name, path: x.dir ? x.dir + '/' + x.name : x.name, dir: x.dir || '', duration: x.duration_s != null ? x.duration_s : x.duration, fps: x.fps, codec: x.codec, tc: x.tc_start || x.tc, camera: x.camera, family: x.family,
    res: x.width ? x.width + 'x' + x.height : x.res, status: x.status || 'ok', needs: x.needs, thumb: x.thumb || `/api/standalone/${x.id}/thumb?w=160`, mtime: x.added || x.mtime || 0, files: x.files });

  /* ------------------------------------------------------------ the list: filter, sort */
  const tcN = (s) => { const m = /(\d+)[:;](\d+)[:;](\d+)[:;](\d+)/.exec(s || ''); return m ? ((+m[1] * 60 + +m[2]) * 60 + +m[3]) * 100 + +m[4] : 0; };
  function view() {
    let a = T.items.slice(); const q = T.q.trim().toLowerCase();
    if (q) a = a.filter((x) => [x.name, x.camera, x.codec, x.tc, x.dir, x.family].join(' ').toLowerCase().includes(q));
    if (T.sort === 'name') a.sort((x, y) => x.name.localeCompare(y.name, undefined, { numeric: true }));
    else if (T.sort === 'tc') a.sort((x, y) => tcN(x.tc) - tcN(y.tc));
    else if (T.sort === 'date') a.sort((x, y) => (y.mtime || 0) - (x.mtime || 0));
    return a;
  }
  function rowHtml(x) {
    const sel = T.sel.has(x.id), snd = T.snd[x.id] || 0, nd = x.status === 'needs_decoder', bad = x.status === 'unsupported' || x.status === 'missing';
    return `<div class="sl-row${x.id === T.cur ? ' cur' : ''}" role="option" id="slr-${esc(x.id)}" tabindex="-1" data-id="${esc(x.id)}" aria-selected="${sel}" draggable="${T.sort === 'added'}">
      <input type="checkbox" class="sl-ck" data-ck aria-label="Select ${esc(x.name)}" ${sel ? 'checked' : ''}>
      ${x.status === "ok" ? `<img class="sl-th" alt="" loading="lazy" src="${esc(x.thumb)}">` : `<span class="sl-th none" role="img" aria-label="No preview"></span>`}
      <div class="sl-m"><b title="${esc(x.path || x.name)}">${esc(x.name)}</b><span>${esc(dur(x.duration))}${[x.fps && x.fps + " fps", x.codec].filter(Boolean).length ? " &middot; " + `<span class="chip">${esc([x.fps && x.fps + " fps", x.codec].filter(Boolean).join(" "))}</span>` : ""}</span><span>TC in ${esc(x.tc || '--:--:--:--')}${nd ? ' &middot; needs a decoder' : bad ? ' &middot; ' + esc(x.status) : ''}</span></div>
      <span class="sl-snd${snd ? '' : ' none'}" title="${snd ? 'Sound linked to this clip (' + snd + ')' : 'No recorder sound found'}" role="img" aria-label="${snd ? 'Linked sound' : 'No linked sound'}">${ICON_SND}</span>
      <button type="button" class="sl-x" data-rm aria-label="Remove ${esc(x.name)} from the list" title="Remove from the list">&times;</button></div>`;
  }
  function paintList() {
    const d = $('#sl-drawer'); if (!d) return; const v = view(), ns = T.sel.size;
    const keep = $('#sl-q') && document.activeElement === $('#sl-q');
    d.innerHTML = `<div class="sl-dh"><div class="row"><input id="sl-q" class="sl-q" type="search" placeholder="Search the list" aria-label="Search the list" value="${esc(T.q)}" autocomplete="off">
        <select id="sl-sort" aria-label="Sort by"><option value="added" ${T.sort === 'added' ? 'selected' : ''}>My order</option><option value="name" ${T.sort === 'name' ? 'selected' : ''}>Name</option><option value="tc" ${T.sort === 'tc' ? 'selected' : ''}>Timecode</option><option value="date" ${T.sort === 'date' ? 'selected' : ''}>Date</option></select></div>
      <div class="row"><label class="chk"><input type="checkbox" id="sl-auto" ${T.auto ? 'checked' : ''}> Play the next clip when one ends</label>${shell() && shell().PickFiles ? ' <button type="button" class="btn" id="sl-add">Add files...</button>' : ''}</div></div>
      <div class="sl-list" role="listbox" aria-label="Clips" aria-multiselectable="true" tabindex="0" id="sl-lb" ${v.length ? `aria-activedescendant="slr-${esc((v[Math.min(T.focus, v.length - 1)] || {}).id)}"` : ''}>${v.length ? v.map(rowHtml).join('') : `<div class="sl-empty">${T.items.length ? 'No clip matches the search.' : 'Nothing in the list yet. Open files from Finder or drop them here.'}${!T.items.length && T.lastOk ? '<br><button type="button" class="btn" id="sl-restore">Open the last session again</button>' : ''}</div>`}</div>
      <div class="sl-df"><span class="small muted">${T.items.length} clip${T.items.length === 1 ? '' : 's'}${ns ? ' &middot; ' + ns + ' selected' : ''}</span>
        <span><button type="button" class="btn" id="sl-all">${ns ? 'Select none' : 'Select all'}</button> <button type="button" class="btn pri" id="sl-exsel" ${ns ? '' : 'disabled'}>Export selected${ns ? ' (' + ns + ')' : ''}</button></span></div>`;
    if (keep) { const q = $('#sl-q'); q.focus(); q.setSelectionRange(q.value.length, q.value.length); }
    markFocus(); lazySound();
  }
  function markFocus() { const v = view(), id = (v[Math.min(T.focus, v.length - 1)] || {}).id; $$('.sl-row').forEach((r) => r.classList.toggle('focus', r.dataset.id === id)); const lb = $('#sl-lb'); if (lb && id) lb.setAttribute('aria-activedescendant', 'slr-' + id); const r = id && $(`.sl-row[data-id="${CSS.escape(id)}"]`); if (r) r.scrollIntoView({ block: 'nearest' }); }
  function setOpen(on, remember = true) {
    T.open = on; if (remember) lsSet('dit-solo-pl', on); const d = $('#sl-drawer'); d.classList.toggle('on', on); $('#sl-pl').setAttribute('aria-pressed', String(on));
    const wide = innerWidth > 760; document.documentElement.style.setProperty('--pw', on && wide ? '340px' : '0px');
    if (on) paintList();
  }
  /* the sound indicator of each row: ask the service which sound it found beside the clip (once per clip, a few at a time) */
  let sndBusy = false;
  async function lazySound() {
    if (sndBusy) return; const todo = T.items.filter((x) => T.snd[x.id] == null && x.status !== 'missing').slice(0, 6); if (!todo.length) return; sndBusy = true;
    for (const x of todo) { try { const j = await api(`/standalone/${x.id}/sound`); T.snd[x.id] = (j.attached || []).length || 0; } catch (e) { T.snd[x.id] = 0; } }
    sndBusy = false; if (T.open) { const keepF = document.activeElement && document.activeElement.id; $$('.sl-row').forEach((r) => { const s = r.querySelector('.sl-snd'); const n = T.snd[r.dataset.id] || 0; if (s) { s.classList.toggle('none', !n); s.title = n ? 'Sound linked to this clip (' + n + ')' : 'No recorder sound found'; } }); }
    if (T.items.some((x) => T.snd[x.id] == null)) setTimeout(lazySound, 200);
  }

  document.addEventListener('error', (e) => { const i = e.target; if (i && i.tagName === 'IMG' && i.classList.contains('sl-th')) { const s = document.createElement('span'); s.className = 'sl-th none'; s.setAttribute('role', 'img'); s.setAttribute('aria-label', 'No preview'); i.replaceWith(s); } }, true);   /* a thumbnail that cannot be made (no decoder yet): the mark instead (no inline handler: CSP) */
  /* ------------------------------------------------------------ playing */
  function play(id, quiet) {
    const it = byId(id); if (!it) return; T.cur = id; T.srvCur = id; SOLO.cur = id; const v = view(); T.focus = Math.max(0, v.findIndex((x) => x.id === id));
    document.title = it.name; $('#sl-name').textContent = it.name; const h = $('#sl-hello'); if (h) h.hidden = true;
    DITPlayer.open(asClip(it)); paintList(); watchState(); T.sound = null; setTimeout(() => syncSound(id), 400);
    if (!quiet) api('/standalone/playlist', { order: T.items.map((x) => x.id), current: id }).catch(() => {});
  }
  function step(d) { const v = view(); if (!v.length) return; const i = v.findIndex((x) => x.id === T.cur); const n = v[(i + d + v.length) % v.length]; if (n && n.id !== T.cur) play(n.id); }
  document.addEventListener('ended', (e) => { if (T.auto && e.target && e.target.tagName === 'VIDEO') { const v = view(), i = v.findIndex((x) => x.id === T.cur); if (i >= 0 && i < v.length - 1) play(v[i + 1].id); } }, true);

  /* the playlist lives in the service (player-playlist.json): the page mirrors it; a change from the shell (Finder, drop) arrives as an event or on the 3 s check */
  function merge(j) {
    const srv = (j.items || []).map(norm), ids = srv.map((x) => x.id).join(), had = new Set(T.items.map((x) => x.id)); T.lastOk = !!j.last_session_available;
    const keep = T.items.filter((x) => srv.some((s) => s.id === x.id)).map((x) => Object.assign(x, srv.find((s) => s.id === x.id))), fresh = srv.filter((s) => !had.has(s.id));
    const changed = fresh.length || keep.length !== T.items.length; T.items = keep.concat(fresh);
    if (changed || !T.sig) paintList(); T.sig = ids;
    const cur = j.current && byId(j.current) ? j.current : null;
    if (!T.cur) { if (T.items.length) play(cur || T.items[0].id, true); } else if (cur && cur !== T.srvCur && cur !== T.cur) play(cur, true);      /* the shell opened a file and made it current */
    T.srvCur = cur || T.srvCur;
    if (!T.items.length && T.cur) { T.cur = null; DITPlayer.close(true); $('#sl-hello').hidden = false; document.title = '2T5 DIT+ Player'; $('#sl-name').textContent = ''; paintList(); }
  }
  async function pollSession() { if (document.hidden) return; try { merge(await api('/standalone/playlist')); } catch (e) {} }
  function remove(ids) {
    ids.forEach((id) => { const i = T.items.findIndex((x) => x.id === id); if (i >= 0) T.items.splice(i, 1); T.sel.delete(id); });
    api('/standalone/playlist/remove', { ids }).catch(() => {});
    if (ids.includes(T.cur)) { const n = T.items[0]; T.cur = null; if (n) play(n.id); else { DITPlayer.close(true); $('#sl-hello').hidden = false; document.title = '2T5 DIT+ Player'; $('#sl-name').textContent = ''; paintList(); } } else paintList();
  }
  /* files from the file dialog, or (browser, no shell) a path handed over: a folder adds every playable clip in it */
  async function openPaths(paths) {
    try { const r = await api('/standalone/open', { paths, play: true }); await pollSession(); if (r.skipped && r.skipped.length) toast(`${r.skipped.length} file${r.skipped.length > 1 ? 's' : ''} cannot be played: ${r.skipped[0].reason || ''}`, 4500); }
    catch (e) { toast(e.message, 4500); }
  }

  /* ------------------------------------------------------------ list events */
  document.addEventListener('click', async (e) => {
    const t = e.target; if (!t.closest) return;
    if (t.closest('#sl-pl')) return setOpen(!T.open);
    if (t.closest('#sl-ex')) return openExport(false);
    if (t.closest('#sl-gear')) return openSettings();
    if (t.closest('#sl-exsel')) return openExport(true);
    if (t.closest('#sl-add')) { try { const p = await shell().PickFiles(); if (p && p.length) openPaths(p); } catch (x) { toast(x.message || String(x), 3500); } return; }
    if (t.closest('#sl-restore')) { try { await api('/standalone/playlist/restore', {}); pollSession(); } catch (x) { toast(x.message, 3500); } return; }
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
  const saveOrder = () => api('/standalone/playlist', { order: T.items.map((x) => x.id), current: T.cur }).catch(() => {});
  /* drag to reorder (My order) */
  document.addEventListener('dragstart', (e) => { const r = e.target.closest && e.target.closest('.sl-row'); if (!r || T.sort !== 'added') return; T.drag = r.dataset.id; e.dataTransfer.effectAllowed = 'move'; try { e.dataTransfer.setData('text/x-sl', r.dataset.id); } catch (x) {} });
  document.addEventListener('dragover', (e) => { const r = e.target.closest && e.target.closest('.sl-row'); if (T.drag && r) { e.preventDefault(); $$('.sl-row.over').forEach((x) => x.classList.remove('over')); r.classList.add('over'); } });
  document.addEventListener('drop', (e) => { const r = e.target.closest && e.target.closest('.sl-row'); if (T.drag && r) { e.preventDefault(); e.stopPropagation(); const from = T.items.findIndex((x) => x.id === T.drag), to = T.items.findIndex((x) => x.id === r.dataset.id); if (from >= 0 && to >= 0 && from !== to) { const [m] = T.items.splice(from, 1); T.items.splice(to, 0, m); saveOrder(); } T.drag = null; paintList(); } }, true);
  document.addEventListener('dragend', () => { T.drag = null; $$('.sl-row.over').forEach((x) => x.classList.remove('over')); });
  /* keys inside the list (the player's own keys are off while the list has focus: data-own-keys) */
  document.addEventListener('keydown', (e) => {
    const lb = e.target.closest && e.target.closest('#sl-lb'); if (!lb) return; const v = view(); if (!v.length) return;
    const k = e.key, cur = v[Math.min(T.focus, v.length - 1)];
    if ((k === 'ArrowDown' || k === 'ArrowUp') && e.altKey && T.sort === 'added') { e.preventDefault(); const i = T.items.findIndex((x) => x.id === cur.id), j = i + (k === 'ArrowDown' ? 1 : -1); if (j >= 0 && j < T.items.length) { const [m] = T.items.splice(i, 1); T.items.splice(j, 0, m); T.focus = Math.max(0, Math.min(v.length - 1, T.focus + (k === 'ArrowDown' ? 1 : -1))); saveOrder(); paintList(); lb.focus(); } return; }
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
    if (!(e.metaKey || e.ctrlKey) || e.altKey) return;
    const k = e.key.toLowerCase();
    if (k === 'e') { e.preventDefault(); e.stopPropagation(); openExport(false); } else if (k === 'p') { e.preventDefault(); e.stopPropagation(); setOpen(!T.open); } else if (k === ',') { e.preventDefault(); e.stopPropagation(); openSettings(); }
    else if (k === 'arrowdown' || k === ']') { e.preventDefault(); step(1); } else if (k === 'arrowup' || k === '[') { e.preventDefault(); step(-1); }
  }, true);

  /* ------------------------------------------------------------ sound without a project: what the service found beside the clip, a file from the dialog, a dropped WAV */
  async function syncSound(id) {
    if (id !== T.cur) return; let j; try { j = await api(`/standalone/${id}/sound`); } catch (e) { return; }
    if (id !== T.cur) return; T.sound = j; T.snd[id] = (j.attached || []).length; const s = DITPlayer.solo(); const have = new Set(((s && s.audio) || []).map((a) => a.src));
    (j.attached || []).forEach((a) => { if (a.src && !have.has(a.src)) DITPlayer.addAudio(a); });
    soundBlock(); const row = $(`.sl-row[data-id="${CSS.escape(id)}"] .sl-snd`); if (row) row.classList.toggle('none', !T.snd[id]);
  }
  function soundBlock() {
    const host = $('#pl-tracks'); if (!host || !T.sound) return; const old = $('.sl-sf', host); if (old) old.remove(); const j = T.sound, cand = j.candidates || [], att = (j.attached || []).filter((a) => a.method === 'manual');
    host.insertAdjacentHTML('beforeend', `<div class="sl-sf" data-own-keys><h4>Sound nearby</h4>
      ${cand.length ? cand.map((c) => `<div class="st-set"><span class="grow"><b class="mono">${esc(c.name)}</b><br><span class="small muted">${esc(c.method || '')}${c.confidence != null ? ' &middot; ' + Math.round(c.confidence * 100) + '%' : ''} ${esc(c.why || '')}</span></span><button type="button" class="btn" data-sfa="${esc(c.aid)}">Attach</button></div>`).join('') : `<div class="small muted">${(j.searched || []).length ? 'No other sound file found beside the clip.' : 'Looking beside the clip is off in Player settings.'}</div>`}
      ${att.map((a) => `<div class="st-set"><span class="grow"><b class="mono">${esc(a.label)}</b><br><span class="small muted">Attached by hand: nudge the sound against the picture</span></span><label class="f">ms<input type="number" step="1" value="${Math.round((a.offset_samples || 0) / (a.sample_rate || 48000) * 1000)}" data-sfo="${esc(a.aid || a.label)}" data-sr="${a.sample_rate || 48000}" size="6" aria-label="Offset in milliseconds"></label><button type="button" class="btn" data-sfd="${esc(a.aid || a.label)}">Detach</button></div>`).join('')}
      <div class="row">${shell() && shell().PickSounds ? '<button type="button" class="btn" data-sfp>Add a sound file...</button>' : ''}<span class="small muted">${shell() ? 'or drop a WAV on the window' : 'Drop a WAV on the window'}</span></div></div>`);
  }
  new MutationObserver(() => { const h = $('#pl-tracks'); if (h && T.sound && !$('.sl-sf', h)) soundBlock(); }).observe(document.body, { childList: true, subtree: true });
  document.addEventListener('click', async (e) => {
    const b = e.target.closest && e.target.closest('[data-sfa],[data-sfd],[data-sfp]'); if (!b || !T.cur) return; const id = T.cur;
    try {
      if (b.dataset.sfa) await api(`/standalone/${id}/sound`, { aid: b.dataset.sfa });
      else if (b.dataset.sfd) await api(`/standalone/${id}/sound/detach`, { aid: b.dataset.sfd });
      else if (b.dataset.sfp) { const p = await shell().PickSounds(); for (const f of (p || [])) await api(`/standalone/${id}/sound`, { path: f }); }
      play(id, true);
    } catch (x) { toast(x.message, 4000); }
  });
  document.addEventListener('change', async (e) => {
    const i = e.target.dataset && e.target.dataset.sfo; if (!i || !T.cur) return; const sr = +e.target.dataset.sr || 48000;
    try { await api(`/standalone/${T.cur}/sound/offset`, { aid: i, offset_samples: Math.round((+e.target.value || 0) / 1000 * sr) }); play(T.cur, true); } catch (x) { toast(x.message, 4000); }
  });
  /* in a plain browser (no shell) a dropped WAV is decoded here, lined up by its BWF timecode; in the app the shell attaches it through the service and tells the page (standalone:sound) */
  const AUD = /\.(wav|wave|bwf|aif|aiff|mp3|m4a|flac)$/i;
  function bwfStart(buf) {
    const dv = new DataView(buf); let o = 12, sr = 48000, ref = null; if (dv.getUint32(0) !== 0x52494646) return { sr, ref };
    while (o + 8 <= dv.byteLength) { const id = dv.getUint32(o), sz = dv.getUint32(o + 4, true); if (id === 0x666d7420) sr = dv.getUint32(o + 12, true); else if (id === 0x62657874 && sz >= 346) ref = dv.getUint32(o + 8 + 338, true) + dv.getUint32(o + 8 + 342, true) * 4294967296; if (id === 0x64617461) break; o += 8 + sz + (sz & 1); }
    return { sr, ref };
  }
  async function dropAudio(f) {
    const s = DITPlayer.solo(); if (!s) { toast('Open a clip first, then drop the sound on it', 3500); return; }
    const buf = await f.arrayBuffer(), { sr, ref } = bwfStart(buf), tcSec = (s.tc0 || 0) / (s.fps || 25), off = ref != null ? Math.round(tcSec * sr - ref) : 0;
    DITPlayer.addAudio({ label: f.name, src: 'dropped:' + f.name, ab: buf.slice(0), sample_rate: sr, offset_samples: off, channels: 2, method: ref != null ? 'timecode (BWF)' : 'dropped, starts with the picture' });
    toast(ref != null ? `${f.name}: lined up by its timecode` : `${f.name}: starts with the picture (no timecode in the file)`, 3500);
  }
  let dc = 0; const dz = () => $('#sl-drop');
  addEventListener('dragenter', () => { if (T.drag) return; dc++; dz().classList.add('on'); });
  addEventListener('dragleave', () => { dc = Math.max(0, dc - 1); if (!dc) dz().classList.remove('on'); });
  addEventListener('dragover', (e) => { if (!T.drag) e.preventDefault(); });
  addEventListener('drop', (e) => {
    if (T.drag) return; e.preventDefault(); dc = 0; dz().classList.remove('on'); if (shell()) return;        /* the shell gets the paths itself and attaches / opens them */
    const files = [...(e.dataTransfer.files || [])], paths = [];
    files.forEach((f) => { if (AUD.test(f.name)) dropAudio(f); else if (f.path) paths.push(f.path); });
    if (paths.length) openPaths(paths); else if (files.some((f) => !AUD.test(f.name))) toast('Open video files from Finder, or drag them onto the app', 4000);
  });
  if (window.runtime && window.runtime.EventsOn) { window.runtime.EventsOn('standalone:about', () => { if (typeof DITAbout !== 'undefined') DITAbout.open({ app: 'player-plus' }); }); window.runtime.EventsOn('standalone:playlist', () => pollSession()); window.runtime.EventsOn('standalone:sound', (d) => { if (d && (d.id === T.cur || !d.id)) syncSound(T.cur); }); }

  /* ------------------------------------------------------------ a missing decoder: the first-run item, inline */
  const gateHtml = (g) => `<span class="rdy-need" data-rdy-need>Needs <b>${esc(g.name || g.dep)}</b>: ${g.can_install ? `<button type="button" class="btn" data-solo-install="${esc(g.dep)}">Install</button>` : (g.how && g.how.url ? `<a class="btn" target="_blank" rel="noopener noreferrer" href="${esc(g.how.url)}" data-brand-link>${esc(g.how.label || 'Get it')}</a>` : (g.how && g.how.command ? `<code>${esc(g.how.command)}</code>` : '<span class="muted">see Player settings</span>'))}</span>`;
  function watchState() {
    const st = $('#pl-state'); if (!st || st._w) return; st._w = true;
    new MutationObserver(() => {
      const s = DITPlayer.solo(), n = s && s.info && s.info.needs; const has = $('[data-rdy-need]', st);
      if (st.dataset.state === 'needs_decoder' && n && !has) st.querySelector('.grow').insertAdjacentHTML('beforeend', ' ' + gateHtml(n));
    }).observe(st, { childList: true, attributes: true, attributeFilter: ['data-state'] });
  }
  document.addEventListener('click', async (e) => {
    const b = e.target.closest && e.target.closest('[data-solo-install]'); if (!b) return; b.disabled = true; b.textContent = 'Installing...';
    try { await api('/setup/deps/' + encodeURIComponent(b.dataset.soloInstall) + '/install', {}); for (let i = 0; i < 120; i++) { await new Promise((r) => setTimeout(r, 1500)); const g = await api('/setup/deps'); const it = (g.items || []).find((x) => x.id === b.dataset.soloInstall); if (it && it.status === 'ok') { toast(it.name + ' is installed', 2500); if (T.cur) play(T.cur, true); if ($('.dlg.px-settings')) { $('.dlg.px-settings').closest('.dlg-bg').remove(); openSettings(); } return; } } toast('Still installing: check Player settings', 4000); }
    catch (x) { b.disabled = false; b.textContent = 'Install'; toast(x.message, 4500); }
  });

  /* ------------------------------------------------------------ Export: the dailies / proxies dialog, plus Range and Output */
  const SX = Object.assign({ out: '', name: '', range: 'whole' }, ls('dit-solo-ex', {}));
  const EXTRA = [
    { id: 'prores422', name: 'ProRes 422', hint: 'ProRes 422 at full size, camera sound, no LUT, no burn-in.', codec: 'prores_422', res: { mode: 'full' }, audio: 'camera', lut: { on: false }, tc_track: { mode: 'source' }, tc_burn: { mode: 'off' }, watermark: { on: false, items: [] } },
    { id: 'prores_hq', name: 'ProRes HQ', hint: 'ProRes 422 HQ at full size, camera sound, no LUT, no burn-in.', codec: 'prores_hq', res: { mode: 'full' }, audio: 'camera', lut: { on: false }, tc_track: { mode: 'source' }, tc_burn: { mode: 'off' }, watermark: { on: false, items: [] } },
    { id: 'h265', name: 'H.265', hint: 'H.265, 1920 wide, camera sound, no LUT, no burn-in.', codec: 'h265', res: { mode: 'width', value: 1920 }, audio: 'camera', lut: { on: false }, tc_track: { mode: 'source' }, tc_burn: { mode: 'off' }, watermark: { on: false, items: [] } },
  ];
  const rangeHtml = (batch) => { const s = DITPlayer.solo() || {}, has = s.inF != null || s.outF != null; return `<fieldset class="sx-g"><legend>Range</legend><div class="seg" role="radiogroup" aria-label="Range">
      <label><input type="radio" name="sx-r" data-sx="range" value="whole" ${SX.range !== 'marks' || batch || !has ? 'checked' : ''}><span>Whole clip${batch ? 's' : ''}</span></label>
      <label><input type="radio" name="sx-r" data-sx="range" value="marks" ${SX.range === 'marks' && has && !batch ? 'checked' : ''} ${has && !batch ? '' : 'disabled'}><span>In to out</span></label></div>
      <div class="small muted">${batch ? 'A batch always exports the whole clips.' : has ? `The marks in the player: in frame ${s.inF == null ? 'start' : s.inF}, out frame ${s.outF == null ? 'end' : s.outF}.` : 'Set an in and an out in the player (I and ]) to export only that part.'}</div></fieldset>`; };
  const outHtml = (batch) => `<fieldset class="sx-g"><legend>Output</legend><div class="row"><label class="f grow">Folder<input type="text" data-sx="out" value="${esc(SX.out)}" autocomplete="off" spellcheck="false" aria-label="Output folder"></label><button type="button" class="btn" data-sxbrowse>Choose...</button></div>
      <div class="sx-br" data-sx-br hidden></div>
      ${batch ? '' : `<div class="row"><label class="f grow">File name<input type="text" data-sx="name" value="${esc(SX.name)}" placeholder="Same name as the source" autocomplete="off" spellcheck="false" aria-label="File name"></label></div>`}
      <div class="small muted">${batch ? 'Every file keeps its source name.' : 'Leave the name empty to keep the source name.'} The extension follows the codec. Never the clip's own folder or a camera card; a name that exists gets -2, -3.</div></fieldset>`;
  const AU = { camera: 'camera', synced: 'recorder', both: 'both', none: 'none' };
  const HOOK = (batch) => ({
    label: batch ? 'Export selected' : 'Export',
    url: () => (batch ? '/standalone/export' : `/standalone/${encodeURIComponent(T.cur)}/export`),
    html: () => rangeHtml(batch) + outHtml(batch),
    init: (o, D) => {
      const s = DITPlayer.solo() || {}; o.audio = { camera: 'camera', recorder: 'synced', both: 'both' }[s.src] || o.audio;
      if (s.lut) { const l = (D.luts || []).find((x) => x.name === s.lut); if (l) { o.lut.on = true; o.lut.mode = 'file'; o.lut.file = l.id; } }
    },
    body: (o, T0, pr) => {
      const s = DITPlayer.solo() || {}, marks = SX.range === 'marks' && !batch && (s.inF != null || s.outF != null); pr = Object.assign({}, pr, { audio: AU[pr.audio] || pr.audio });
      api('/standalone/presets/last', { id: o.id }).catch(() => {});
      const b = { preset: pr, out_dir: SX.out || T.settings.export_dir || '~/Movies/2T5 DIT+', audio: pr.audio };
      if (batch) b.ids = [...T.sel]; else if (SX.name) b.name = SX.name;
      if (marks) { b.in_frame = s.inF == null ? 0 : s.inF; b.out_frame = s.outF == null ? s.n - 1 : s.outF; }
      return b;
    },
    reveal: async (job) => { try { if (job && job.id != null) await api(`/standalone/exports/${encodeURIComponent(job.id)}/reveal`, {}); else if (shell() && shell().Reveal) await shell().Reveal(SX.out); } catch (e) { toast(e.message, 4000); } },
  });
  async function openExport(batch) {
    if (batch && !T.sel.size) return toast('Select clips in the playlist first', 2500);
    const its = batch ? [...T.sel].map(byId).filter(Boolean) : [byId(T.cur)].filter(Boolean); if (!its.length) return toast('Open a clip first', 2500);
    if (!SX.out) SX.out = T.settings.export_dir || '~/Movies/2T5 DIT+';
    let last = ''; try { const p = await api('/proxy-presets'); last = p.last_used || p.default || ''; if (last) lsSet('dit-px-last', last); } catch (e) {}
    DITProxies.open({ clips: its.map(asClip), title: batch ? `Export ${its.length} clips` : `Export ${its[0].name}`, hook: HOOK(batch), presets: EXTRA, defaultPreset: last || T.settings.default_preset });
  }
  document.addEventListener('input', (e) => { const k = e.target.dataset && e.target.dataset.sx; if (!k) return; SX[k] = e.target.value; lsSet('dit-solo-ex', SX); });
  document.addEventListener('change', (e) => { const k = e.target.dataset && e.target.dataset.sx; if (k === 'range') { SX.range = e.target.value; lsSet('dit-solo-ex', SX); } });
  async function pickFolder(cur) {         /* the shell's own folder dialog; in a plain browser the page falls back to its small in-page picker */
    if (shell() && shell().PickFolder) { try { return await shell().PickFolder(cur || ''); } catch (e) { toast(e.message || String(e), 3500); return ''; } }
    return null;
  }
  async function browse(path) {
    const box = $('[data-sx-br]'); if (!box) return; box.hidden = false;
    try {
      const j = await api('/standalone/folders?path=' + encodeURIComponent(path || SX.out));
      box.innerHTML = `<div class="sx-p">${esc(j.path)}</div>${j.parent ? `<button type="button" class="d" data-sxgo="${esc(j.parent)}">&larr; Up</button>` : ''}${(j.dirs || []).map((d) => `<button type="button" class="d" data-sxgo="${esc(j.path.replace(/\/$/, '') + '/' + d)}">${esc(d)}</button>`).join('') || '<div class="sx-p">No folders here</div>'}<div class="sx-use"><button type="button" class="btn pri" data-sxuse="${esc(j.path)}">Use this folder</button></div>`;
    } catch (e) { box.innerHTML = `<div class="sx-p">${esc(e.message)}</div>`; }
  }
  function useFolder(p, inSettings) {
    if (!p) return; const i = $('[data-sx="out"]'); if (i && !inSettings) { SX.out = p; lsSet('dit-solo-ex', SX); i.value = p; }
    const st = $('[data-st="export_dir"]'); if (st && inSettings) { st.value = p; saveSetting('export_dir', p); } const box = $('[data-sx-br]'); if (box) box.hidden = true;
  }
  document.addEventListener('click', async (e) => {
    const t = e.target.closest && e.target.closest('[data-sxbrowse],[data-sxgo],[data-sxuse]'); if (!t) return; const inSettings = !!t.closest('.px-settings');
    if (t.matches('[data-sxbrowse]')) { const cur = inSettings ? T.settings.export_dir : SX.out, p = await pickFolder(cur); if (p !== null) return useFolder(p, inSettings); const box = $('[data-sx-br]'); if (box && !box.hidden) { box.hidden = true; return; } return browse(cur); }
    if (t.dataset.sxgo) return browse(t.dataset.sxgo);
    if (t.dataset.sxuse) return useFolder(t.dataset.sxuse, inSettings);
  });

  /* ------------------------------------------------------------ Player settings (Cmd+,) */
  async function saveSetting(k, v) { T.settings[k] = v; try { await api('/standalone/settings', { [k]: v }); } catch (e) { toast(e.message, 3500); } }
  const SETDEF = { export_dir: '~/Movies/2T5 DIT+', default_preset: 'dailies', lut_library_dir: '', default_lut: 'auto', zebra: { hi_pct: 95, lo_pct: 5 }, false_color: { scale: 'ire', clip_pct: 100 }, overlays: [], sibling_sound: true, power_saver: { on: false, auto: true, floor_pct: 30 }, theme: 'system', open_raw_by_default: false };
  async function loadSettings() {
    try { T.settings = Object.assign({}, SETDEF, await api('/standalone/settings')); } catch (e) { T.settings = Object.assign({}, SETDEF); }
    S.st.settings = Object.assign(S.st.settings, T.settings, { power_saver: !!(T.settings.power_saver && T.settings.power_saver.on), power_saver_auto: !(T.settings.power_saver && T.settings.power_saver.auto === false) });
    if (T.settings.theme && window.DITTheme && DITTheme.get() !== T.settings.theme && !ls('dit-solo-theme-local', false)) DITTheme.set(T.settings.theme);
    const v = ls('dit-pl-view', {}); const hi = T.settings.zebra && T.settings.zebra.hi_pct; if (hi && Math.abs((v.z1 || .95) * 100 - hi) > .5) { v.z1 = hi / 100; lsSet('dit-pl-view', v); }       /* the player reads its zebra level from here */
    return T.settings;
  }
  const vw = () => Object.assign({ z1: .95, z2: false, pcol: 'red', psens: 1 }, ls('dit-pl-view', {}));
  async function openSettings() {
    await loadSettings(); const s = T.settings, v = vw(); let luts = [], dec = null, fo = null; const ov = (ls('dit-pl-ov', {})['0'] || { sets: [] });
    try { const j = await api('/luts'); luts = (Array.isArray(j) ? j : j.luts || []).filter((x) => x && x.name && x.dim !== 1); } catch (e) {}
    try { dec = await api('/standalone/decoders'); } catch (e) {} try { fo = await api('/standalone/finder-open'); } catch (e) {}
    const gates = dec && dec.gates ? (dec.gates.gates || dec.gates) : {}, gl = Object.entries(gates).filter(([k]) => ['r3d', 'arri', 'braw', 'video_tools'].includes(k));
    const presets = [['edit', 'Edit proxy (ProRes Proxy)'], ['avid', 'Avid (DNxHR)'], ['dailies', 'Review daily (H.264)']].concat(EXTRA.map((x) => [x.id, x.name])), pw = s.power_saver || {}, theme = (window.DITTheme && DITTheme.get()) || 'dark', fc = s.false_color || {}, zb = s.zebra || {};
    const nm = { r3d: 'RED (REDCODE)', arri: 'ARRIRAW', braw: 'Blackmagic RAW', video_tools: 'Video tools (ffmpeg)' };
    const dlg = KIT.dialog({ title: 'Player settings', wide: true, html: `<div class="st-g"><fieldset><legend>Export</legend>
        <div class="row"><label class="f">Default folder<input type="text" data-st="export_dir" value="${esc(s.export_dir)}" size="34" autocomplete="off" aria-label="Default export folder"></label><button type="button" class="btn" data-sxbrowse>Choose...</button></div><div class="sx-br" data-sx-br hidden></div>
        <div class="row"><label class="f">Default preset<select data-st="default_preset">${presets.map(([id, n]) => `<option value="${id}" ${s.default_preset === id ? 'selected' : ''}>${esc(n)}</option>`).join('')}</select></label></div></fieldset>
      <fieldset><legend>LUTs</legend><div class="row"><label class="f">LUT library folder<input type="text" data-st="lut_library_dir" value="${esc(s.lut_library_dir)}" size="34" placeholder="the app's own LUT folder" autocomplete="off"></label>${shell() && shell().PickLutFolder ? '<button type="button" class="btn" data-stlut>Choose...</button>' : ''}
        <label class="f">Default LUT<select data-st="default_lut"><option value="auto" ${s.default_lut === 'auto' ? 'selected' : ''}>Pick by camera</option><option value="none" ${s.default_lut === 'none' ? 'selected' : ''}>No LUT</option>${luts.map((l) => `<option value="${esc(l.id || l.name)}" ${s.default_lut === (l.id || l.name) ? 'selected' : ''}>${esc(l.name)}</option>`).join('')}</select></label></div><div class="small muted">The folder is only read. Every .cube in it joins the LUT list.</div></fieldset>
      <fieldset><legend>Exposure tools</legend><div class="row"><label class="f">Zebra high %<input type="number" min="50" max="100" data-stz="hi_pct" value="${zb.hi_pct == null ? 95 : zb.hi_pct}"></label><label class="f">Zebra low %<input type="number" min="0" max="50" data-stz="lo_pct" value="${zb.lo_pct == null ? 5 : zb.lo_pct}"></label><label class="chk"><input type="checkbox" data-pv="z2" ${v.z2 ? 'checked' : ''}> Skin zebra (52 to 56%)</label>
        <label class="f">Peaking color<select data-pv="pcol">${['red', 'green', 'white'].map((c) => `<option ${v.pcol === c ? 'selected' : ''}>${c}</option>`).join('')}</select></label><label class="f">Peaking sensitivity (%)<input type="number" min="0" max="100" step="1" data-pv="psv" value="${v.psv != null ? v.psv : [0, 60, 100][v.psens == null ? 1 : v.psens]}"></label></div>
        <div class="row"><label class="f">False color scale<select data-stf="scale">${[['ire', 'IRE (Blackmagic style)'], ['arri', 'ARRI'], ['red', 'RED']].map(([k, l]) => `<option value="${k}" ${fc.scale === k ? 'selected' : ''}>${l}</option>`).join('')}</select></label><label class="f">Clip at %<input type="number" min="80" max="110" data-stf="clip_pct" value="${fc.clip_pct == null ? 100 : fc.clip_pct}"></label></div>
        <div class="small muted">False color measures the original log signal: purple below -3 stops, blue -3 to -2, green at 18% gray, pink +0.5 to +1.25, yellow near clip, red at clip.</div></fieldset>
      <fieldset><legend>Overlay sets</legend>${(ov.sets || []).length ? (ov.sets || []).map((o, i) => `<div class="st-set"><b class="grow">${esc(o.name)}</b><button type="button" class="btn dng" data-st-ovdel="${i}">Remove</button></div>`).join('') : '<div class="small muted">None saved yet. Save one in the player under Overlays.</div>'}</fieldset>
      <fieldset><legend>Sound</legend><label class="chk"><input type="checkbox" data-st="sibling_sound" ${s.sibling_sound !== false ? 'checked' : ''}> Look for sound files beside the clip (same name, matching timecode, GoPro WAVs)</label></fieldset>
      <fieldset><legend>Power</legend><label class="chk"><input type="checkbox" id="st-ps" ${pw.on ? 'checked' : ''}> Power saver mode</label> <label class="chk"><input type="checkbox" id="st-psa" ${pw.auto !== false ? 'checked' : ''}> Switch on by itself on battery</label></fieldset>
      <fieldset><legend>Appearance</legend><div class="seg" role="radiogroup" aria-label="Theme">${[['dark', 'Dark'], ['light', 'Light'], ['system', 'System']].map(([k, l]) => `<label><input type="radio" name="st-th" data-st-theme="${k}" ${theme === k ? 'checked' : ''}><span>${l}</span></label>`).join('')}</div></fieldset>
      <fieldset><legend>Finder</legend><label class="chk"><input type="checkbox" id="st-fo" ${fo && fo.enabled ? 'checked' : ''} ${fo && fo.player_installed === false ? 'disabled' : ''}> Open RAW files with 2T5 DIT+ Player by default</label><div class="small muted" id="st-fo-n">Off by default. When it is off, double-clicking a RAW file opens whatever your Mac opened before. .mov, .mp4 and .mxf stay under Open With.${fo && fo.player_installed === false ? ' The Player app is not installed in Applications.' : ''}${fo && !fo.enabled && fo.note ? ' ' + esc(fo.note) : ''}</div></fieldset>
      <fieldset><legend>Decoders</legend>${gl.length ? gl.map(([k, g]) => `<div class="st-dec"><b>${esc(nm[k] || k)}</b><span class="chip ${g ? 'warn' : 'ok'}">${g ? 'Missing' : 'Ready'}</span>${g ? gateHtml(g) : ''}</div>`).join('') : '<div class="small muted">No decoder information from this Mac.</div>'}</fieldset>
      <div class="small muted">Power saver and Make proxies are shared with 2T5 DIT+ on this Mac. Shortcuts: <kbd class="k">&#8984;E</kbd> export <kbd class="k">&#8984;P</kbd> playlist <kbd class="k">&#8984;,</kbd> settings.</div></div>` });
    dlg.el.classList.add('px-settings'); const el = dlg.el;
    { const g = el.querySelector('.st-g'); if (g && typeof DITAbout !== 'undefined') { const f = document.createElement('fieldset'), lg = document.createElement('legend'), b = document.createElement('button'); lg.textContent = 'About'; b.type = 'button'; b.className = 'btn'; b.textContent = 'About 2T5 Player+'; b.addEventListener('click', () => DITAbout.open({ app: 'player-plus', back: b })); f.append(lg, b); g.append(f); } }      /* */
    el.addEventListener('change', async (e) => {
      const t = e.target;
      if (t.dataset.st) saveSetting(t.dataset.st, t.type === 'checkbox' ? t.checked : t.value);
      else if (t.dataset.stz) { const z = Object.assign({}, T.settings.zebra || {}, { [t.dataset.stz]: +t.value }); saveSetting('zebra', z); if (t.dataset.stz === 'hi_pct') { const n = vw(); n.z1 = Math.min(100, Math.max(50, +t.value)) / 100; lsSet('dit-pl-view', n); } toast('Applies to the next clip you open', 1800); }
      else if (t.dataset.stf) saveSetting('false_color', Object.assign({}, T.settings.false_color || {}, { [t.dataset.stf]: t.dataset.stf === 'clip_pct' ? +t.value : t.value }));
      else if (t.dataset.pv) { const n = vw(); n[t.dataset.pv] = t.dataset.pv === 'z2' ? t.checked : t.dataset.pv === 'psv' ? Math.min(100, Math.max(0, +t.value || 0)) : t.value; if (t.dataset.pv === 'psv') n.psens = n.psv < 30 ? 0 : n.psv < 80 ? 1 : 2; lsSet('dit-pl-view', n); toast('Applies to the next clip you open', 1800); }
      else if (t.dataset.stTheme) { lsSet('dit-solo-theme-local', false); DITTheme.set(t.dataset.stTheme); saveSetting('theme', t.dataset.stTheme); }
      else if (t.id === 'st-ps') { DITPower.setPower({ on: t.checked }); } else if (t.id === 'st-psa') { DITPower.setPower({ auto: t.checked }); }
      else if (t.id === 'st-fo') { try { const r = await api('/standalone/finder-open', { enabled: t.checked }); t.checked = !!r.enabled; const nn = $('#st-fo-n'); if (nn) { if (nn.dataset.orig === undefined) nn.dataset.orig = nn.textContent; nn.textContent = nn.dataset.orig + (!r.enabled && r.note ? ' ' + r.note : ''); }
        toast(r.enabled ? 'RAW files now open with the Player' : r.note ? 'Some RAW files still open in the Player. ' + r.note : 'RAW files open as before', r.note && !r.enabled ? 8000 : 3000); } catch (x) { t.checked = !t.checked; $('#st-fo-n').textContent = x.message; } }
    });
    el.addEventListener('click', async (e) => {
      const b = e.target.closest('[data-st-ovdel],[data-stlut]'); if (!b) return;
      if (b.dataset.stlut !== undefined) { const p = await shell().PickLutFolder(); if (p) { $('[data-st="lut_library_dir"]').value = p; saveSetting('lut_library_dir', p); } return; }
      const all = ls('dit-pl-ov', {}), o = all['0'] || { sets: [] }; o.sets.splice(+b.dataset.stOvdel, 1); o.idx = -1; all['0'] = o; lsSet('dit-pl-ov', all); saveSetting('overlays', o.sets.map((x) => x.name)); el.closest('.dlg-bg').remove(); openSettings();
    });
  }

  /* ------------------------------------------------------------ start */
  async function start() {
    await loadSettings(); setOpen(T.open, false); addEventListener('resize', () => setOpen(T.open, false));
    await pollSession(); const want = new URLSearchParams(location.search).get('id'); if (want && byId(want) && want !== T.cur) play(want);
    setInterval(pollSession, 3000);
    if (typeof DITQueue !== "undefined") { DITQueue.state.known = true; DITQueue.load(true); }      /* the export queue and Power saver are the service's: api() maps /queue and /power onto /standalone/exports and /standalone/settings */
    if (typeof DITPower !== "undefined") { DITPower.read(); DITPower.paint(); }
  }
  window.DITSolo = { add: (it) => { T.items.push(norm(it)); paintList(); }, openPaths, play, remove, openExport, openSettings, state: T, setOpen, syncSound };
  start();
})();
