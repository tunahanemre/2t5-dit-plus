'use strict';
/* 2T5 SYNC+ window (spec 2026-11-09-dit-sync-plus-standalone-spec.md v2). One page, no project / card / offload screens. Contract: docs/SYNCPLUS-UI-spec.md; the service: docs/SYNCPLUS-API.md (feature/syncplus b5a5db4); the shell: docs/sync-plus-shell.md.
   Pieces: the session menu, the lanes (ui/lanes.js + ui/lanes-wire.js), adding files (shell dialogs; drops are HELD BY THE SHELL, the page only answers where they land), the batch progress, the export drawer, Remove SYNC+ data.
   EVERY route and body name of the service for this page is in the table SPW below; the lanes' own routes are in ui/lanes-wire.js. Uses $, $$, esc, api, toast, undoMsg (sp-shim.js), KIT (kit.js), DITFieldRow (fieldrow.js),
   DITLanes, DITWire. No native dialog anywhere (confirm / alert / prompt); names go in with textContent. */
(() => {
  const h = DITLanes.h, pl = DITLanes.pl;
  const sh = () => (typeof SPSHELL === 'function' ? SPSHELL() : null);
  const enc = encodeURIComponent;
  const P = { sid: null, sessions: [], lanes: null, bar: null, skipped: null, exp: null, batchTimer: null, lastTwin: 0, pendingAdd: null, focusTrack: null };
  const TARGETS = [
    { id: 'resolve', label: 'DaVinci Resolve', sub: '.xml or .fcpxml', go: 'Export to Resolve' },
    { id: 'premiere', label: 'Premiere Pro', sub: '.xml', go: 'Export to Premiere Pro' },
    { id: 'avid', label: 'Avid Media Composer', sub: '.ale + .aaf', go: 'Export to Avid' },
    { id: 'fcpx', label: 'Final Cut Pro', sub: '.fcpxml', go: 'Export to Final Cut Pro' },
    { id: 'edl', label: 'EDL', sub: '.edl', go: 'Export to EDL' }
  ];
  /* ---------- the wire for this page (docs/SYNCPLUS-API.md section 1) ---------- */
  const SPW = {
    sessions: () => api('/sessions'),
    newSession: (name) => api('/sessions', { name }),
    sessionDo: (id, what, body) => api('/sessions/' + enc(id) + '/' + what, body || {}),
    add: (paths, target, confirm) => api('/add', { session: P.sid, paths, target, confirm_drive_mirror: confirm ? true : undefined }),
    batch: (id) => api('/batch/' + enc(id)),
    refresh: () => api('/refresh', { session: P.sid }),
    preview: (q) => api('/export/preview?' + new URLSearchParams(Object.assign({ session: P.sid }, q)).toString()),
    exportStart: (b) => api('/export', Object.assign({ session: P.sid }, b)),
    exportGet: (id) => api('/export/' + enc(id)),
    exportCancel: (id) => api('/export/' + enc(id) + '/cancel', {}),
    settings: () => api('/settings')
  };
  const say = (t, k, u, link) => P.lanes && P.lanes.say(t, k, u, link);

  /* ---------- boot ---------- */
  async function boot() {
    let j;
    try { j = await SPW.sessions(); }
    catch (e) { if ((e.body && e.body.not_set_up) || e.status === 503) { notSetUp(); return; } fatal(e); return; }
    if (j && j.not_set_up) { notSetUp(); return; }
    P.sessions = j.sessions || []; P.sid = j.last || (P.sessions[0] && P.sessions[0].id) || null;
    if (P.sid == null) { const n = await SPW.newSession('Session 1'); P.sid = n.id; P.sessions = [{ id: n.id, name: n.name || 'Session 1', clips: 0 }]; }
    sessionButton(); const s = sh(); if (s && s.SetSession) s.SetSession(String(P.sid));
    syncTheme();
    P.wire = DITWire.sp(api, () => P.sid);
    P.lanes = DITLanes.create($('#sp-lanes'), {
      mode: 'sp', poll: 3000, undoKeys: !(s && s.TextFocus),                      /* with the shell's menu, Cmd-Z arrives as the sync:undo event (the shell knows when a text field has focus) */
      backend: { load: () => P.wire.load(), op: (b) => P.wire.op(b), undo: (dir) => P.wire.undo(dir) },
      thumb: (c) => c.thumb || null,
      play: (c) => api('/clip/' + enc(c.key) + '/play'),                       /* the drawer's read-only preview (docs 1.7) */
      addFiles, addFolder, onExport: openExport,
      menuExtra: [{ label: 'Refresh changed files', id: 'refresh', act: () => refreshFiles() }],
      onError: (e) => say(e.message || 'Could not read the session.', 'bad')
    });
    buildStatusRight();
    if (!s) $$('[data-act=addfiles],[data-act=addfolder]').forEach((b) => { b.disabled = true; b.title = 'Open SYNC+ as an app to add files.'; });
    wireShell(); wireDragOutline(); wireTextFocus();
  }
  /* the theme lives in the service database (the page's origin changes with the ephemeral port, so localStorage would not survive a launch) */
  async function syncTheme() {
    try { const st = await SPW.settings(); if (st && st.theme && window.DITTheme && DITTheme.get() !== st.theme) DITTheme.set(st.theme); } catch (e) { /* the local value stays */ }
    document.addEventListener('click', (e) => { const it = e.target.closest && e.target.closest('[data-theme-set]'); if (it) api('/settings', { theme: it.dataset.themeSet }).catch(() => {}); });
  }
  function fatal(e) { const m = $('#sp-lanes'); m.textContent = ''; m.append(h('div', { class: 'sp-fatal', role: 'alert' }, h('b', { text: 'SYNC+ could not start.' }), h('span', { text: ' ' + (e.message || '') }))); }
  function notSetUp() {
    $('#sp-lanes').hidden = true; const box = $('#sp-setup'); box.hidden = false; box.textContent = '';
    box.append(h('div', { class: 'sp-ns' }, h('span', { class: 'mk', role: 'img', 'aria-label': '2T5 Film logo' }),
      h('p', { text: '2T5 DIT+ is not set up on this Mac yet. Open 2T5 DIT+ once to set it up, then open SYNC+ again.' }),
      h('button', { type: 'button', class: 'btn pri big', id: 'sp-opendit', text: 'Open 2T5 DIT+' })));
    $('#sp-opendit').addEventListener('click', async () => { const s = sh(); if (s && s.OpenDitPlus) { try { const r = await s.OpenDitPlus(); if (r && r.ok === false) toast(r.error || '2T5 DIT+ is not installed on this Mac yet.', 5000); } catch (e) { toast(e.message || String(e), 5000); } } else toast('Open 2T5 DIT+ from your Applications folder.', 4000); });
    $('#sp-opendit').focus();
  }
  function buildStatusRight() {
    const r = P.lanes.statusRight(); r.textContent = '';
    P.bar = { bar: h('span', { class: 'sp-pbar', role: 'progressbar', 'aria-label': 'Progress', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': '0' }, h('i')), twin: h('span', { class: 'sp-ptxt' }), wrap: r };
    r.append(P.bar.bar, P.bar.twin); r.classList.add('idle');
  }
  function progress(on, pct, text, force) {
    const b = P.bar; if (!b) return;
    b.wrap.classList.toggle('idle', !on);
    b.bar.setAttribute('aria-valuenow', String(Math.round(pct || 0))); $('i', b.bar).style.width = Math.max(0, Math.min(100, pct || 0)) + '%';
    const now = Date.now(); if (force || now - P.lastTwin >= 2000) { b.twin.textContent = on ? text || '' : ''; P.lastTwin = now; }       /* the text twin changes at most every 2 s, outside the live region */
  }
  /* the shell must know when a text field has focus, so Cmd-Z undoes the text and not the session (spec 3) */
  function wireTextFocus() {
    const s = sh(); if (!s || !s.TextFocus) return; const isT = (e) => e && e.tagName && (e.tagName === 'INPUT' || e.tagName === 'TEXTAREA' || e.tagName === 'SELECT' || e.isContentEditable);
    document.addEventListener('focusin', (e) => { if (isT(e.target)) s.TextFocus(true); }); document.addEventListener('focusout', (e) => { if (isT(e.target)) s.TextFocus(false); });
  }

  /* ---------- the session menu ---------- */
  function sessionButton() {
    const cur = P.sessions.find((s) => s.id === P.sid) || { name: 'Session' };
    const b = $('#sp-session'); b.textContent = ''; b.append(h('span', { class: 'sn', text: cur.name }), h('span', { class: 'sc', text: ' ▾' }));
    b.setAttribute('aria-label', 'Session ' + cur.name + '. Change session');
  }
  async function reloadSessions() { const j = await SPW.sessions(); P.sessions = j.sessions || []; if (j.last != null) P.sid = j.last; sessionButton(); }
  function askName(title, value, ok) {
    return new Promise((res) => {
      const d = KIT.dialog({ title, html: DITFieldRow.html({ id: 'sp-nm', label: 'Name', value, attrs: 'maxlength="60"', keep: true, hint: '' }) + '<div class="dlg-foot"><button type="button" class="btn" data-x>Cancel</button><button type="button" class="btn pri" data-ok>' + ok + '</button></div>', onclose: () => res(null) });
      const inp = $('#sp-nm', d.el); inp.focus(); inp.select();
      const go = () => { const v = inp.value.trim(); if (!v) { $('#sp-nm-h', d.el).textContent = 'Type a name.'; return; } res(v); d.close(); };
      $('[data-ok]', d.el).addEventListener('click', go); $('[data-x]', d.el).addEventListener('click', () => d.close());
      inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); go(); } });
    });
  }
  async function switchTo(id) { P.sid = id; await SPW.sessionDo(id, 'open'); const s = sh(); if (s && s.SetSession) s.SetSession(String(id)); P.lanes.state().fp = ''; await P.lanes.load(); await reloadSessions(); P.sid = id; sessionButton(); }
  async function newSession() { const n = await askName('New session', 'Session ' + (P.sessions.length + 1), 'Create'); if (!n) return; const r = await SPW.newSession(n); await reloadSessions(); await switchTo(r.id); }
  function openSessionMenu() {
    const b = $('#sp-session'), recents = P.sessions.slice(0, 10);
    DITLanes.menu(b, [
      { label: 'New session', id: 'new', act: newSession },
      { label: 'Rename', id: 'rename', act: async () => { const cur = P.sessions.find((s) => s.id === P.sid); const n = await askName('Rename the session', cur ? cur.name : '', 'Rename'); if (!n) return; await SPW.sessionDo(P.sid, 'rename', { name: n }); await reloadSessions(); } },
      { label: 'Remove session', id: 'remove', act: async () => {
        const id = P.sid, cur = P.sessions.find((s) => s.id === id); const r = await SPW.sessionDo(id, 'remove'); await reloadSessions();
        if (P.sid === id || !P.sessions.find((s) => s.id === P.sid)) { if (P.sessions.length) await switchTo(P.sessions[0].id); else { const n = await SPW.newSession('Session 1'); await reloadSessions(); await switchTo(n.id); } }
        undoMsg((r && r.message) || 'Removed from SYNC+ only. Your files are not touched.', async () => { await SPW.sessionDo(id, 'restore'); await reloadSessions(); await switchTo(id); }, 'Session ' + (cur ? cur.name : '') + ' is back.');
      } },
      '-',
      ...recents.map((s) => ({ label: s.name + (s.clips != null ? ' (' + pl(s.clips, 'clip') + ')' : '') + (s.id === P.sid ? '  ✓' : ''), id: 'open-' + s.id, act: () => switchTo(s.id) }))
    ], { label: 'Sessions' });
  }

  /* ---------- Settings: Remove SYNC+ data (the shell stops the service and deletes the folder's contents) ---------- */
  function openSettings() {
    DITLanes.menu($('#sp-gear'), [{ label: 'About 2T5 Sync+', id: 'about', act: () => DITAbout.open({ app: 'sync-plus', back: $('#sp-gear') }) }, '-', { label: 'Remove SYNC+ data...', id: 'rmdata', act: () => {
      const d = KIT.dialog({ title: 'Remove SYNC+ data', html: '<p class="sp-p">This deletes all SYNC+ sessions, results and cached previews on this Mac. Your media files and your exports are never touched.</p><p class="sp-p" id="sp-rm-r" role="status"></p><div class="dlg-foot"><button type="button" class="btn" data-x>Cancel</button><button type="button" class="btn dng" data-ok>Remove SYNC+ data</button></div>' });
      $('[data-x]', d.el).addEventListener('click', () => d.close());
      $('[data-ok]', d.el).addEventListener('click', async (e) => {
        const s = sh(); if (!s || !s.RemoveData) { $('#sp-rm-r', d.el).textContent = 'Open SYNC+ as an app to remove its data.'; return; }
        e.target.disabled = true; let j; try { j = await s.RemoveData(); } catch (x) { $('#sp-rm-r', d.el).textContent = 'Could not remove: ' + (x.message || x); e.target.disabled = false; return; }
        const what = Array.isArray(j) ? j.join(', ') : (typeof j === 'string' && j ? j : 'all SYNC+ data');
        $('#sp-rm-r', d.el).textContent = 'Removed: ' + what + '.'; e.target.remove(); $('[data-x]', d.el).textContent = 'Close';
      });
    } }], { label: 'Settings' });
  }

  /* ---------- adding files (dialogs here; drops are placed by the shell) ---------- */
  async function addFiles(trackId) {
    const s = sh(); if (!s) return; let paths; try { paths = await s.PickFiles(trackId || ''); } catch (e) { say(e.message, 'bad'); return; }
    if (!paths || !paths.length) return; await addPaths(paths, trackId ? { track_id: trackId } : 'auto');
  }
  async function addFolder() {
    const s = sh(); if (!s) return; let p; try { p = await s.PickFolder(''); } catch (e) { say(e.message, 'bad'); return; }
    if (!p) return; await addPaths([p], 'auto');
  }
  async function addPaths(paths, target, confirm) {
    let r; try { r = await SPW.add(paths, target, confirm); } catch (e) { say(e.message, 'bad'); return; }
    P.pendingAdd = { paths, target }; startBatch(r);
  }
  async function refreshFiles() { try { const r = await SPW.refresh(); if (r && r.batch) pollBatch(r.batch); else say('No file has changed since it was added.', 'ok'); } catch (e) { say(e.message, 'bad'); } }
  function startBatch(r) {
    if (!r) return;
    if (r.error) { say(r.error, 'bad'); return; }
    if (r.needs_confirm) { askDrive(r); return; }
    const id = r.batch || r.id; if (id) pollBatch(id);
  }
  function pollBatch(id) {
    clearTimeout(P.batchTimer);
    const tick = async () => {
      let b; try { b = await SPW.batch(id); } catch (e) { progress(false); say(e.message, 'bad'); return; }
      if (!b.finished && b.state !== 'done' && b.state !== 'error') {
        const tot = b.of || 0, done = b.read || 0; progress(true, tot ? done * 100 / tot : 0, b.message || `Reading ${done} of ${tot} files`); P.batchTimer = setTimeout(tick, 400); return;
      }
      progress(false); finishBatch(b); await P.lanes.load();
    };
    tick();
  }
  function askDrive(r) {
    let ans = false;
    const hold = r.holdId, s = sh();                                         /* a dropped folder is HELD BY THE SHELL: the answer goes back through Shell.ConfirmDrop(holdId, read) */
    const d = KIT.dialog({ title: 'This folder is on Google Drive', html: '<p class="sp-p"></p><div class="dlg-foot"><button type="button" class="btn" data-x>Cancel</button><button type="button" class="btn pri" data-ok>Read anyway</button></div>', onclose: () => { if (!ans) { ans = true; if (hold && s && s.ConfirmDrop) s.ConfirmDrop(hold, false); say('Not read.', 'ok'); } } });
    $('.sp-p', d.el).textContent = r.message || 'This folder is on Google Drive. Reading it may download its files first. Read it anyway?';
    $('[data-ok]', d.el).addEventListener('click', async () => {
      ans = true; d.close();
      if (hold && s && s.ConfirmDrop) { try { startBatch(await s.ConfirmDrop(hold, true)); } catch (e) { say(e.message || String(e), 'bad'); } }
      else if (P.pendingAdd) await addPaths(P.pendingAdd.paths, P.pendingAdd.target, true);
      else say('Add the folder again with Add folder to read it.', 'bad');
    });
    $('[data-x]', d.el).addEventListener('click', () => d.close());
  }
  function finishBatch(b) {
    const sk = b.skipped_n != null ? b.skipped_n : (b.skipped || []).length, notes = (b.warnings || []).slice();
    P.skipped = { skipped: b.skipped || [], notes };
    let msg = b.message || (b.state === 'error' ? 'Adding the files did not finish.' : 'Done.');
    if (b.state === 'error') { say(msg, 'bad'); return; }
    const tag = sk ? `${sk} skipped` : '', i = tag ? msg.indexOf(tag) : -1;
    if (i >= 0) say(msg, 'ok', false, { label: tag, before: msg.slice(0, i), after: msg.slice(i + tag.length), fn: showSkipped });
    else if (notes.length) say(msg + ' ', 'ok', false, { label: notes.length > 1 ? 'Details' : 'Note', before: msg + ' ', after: '', fn: showSkipped });
    else say(msg, 'ok');
  }
  function showSkipped() {
    const k = P.skipped || { skipped: [], notes: [] };
    const d = KIT.dialog({ title: 'Skipped files and notes', wide: true, html: '<div class="sp-sk"></div><div class="dlg-foot"><button type="button" class="btn pri" data-x>Close</button></div>' });
    const box = $('.sp-sk', d.el);
    k.skipped.forEach((s) => box.append(h('div', { class: 'sk-r' }, h('b', { text: s.name || '' }), h('span', { text: s.reason || '' }))));
    k.notes.forEach((n) => box.append(h('div', { class: 'sk-r' }, h('span', { text: n }))));
    if (!k.skipped.length && !k.notes.length) box.append(h('p', { text: 'Nothing was skipped.' }));
    $('[data-x]', d.el).addEventListener('click', () => d.close());
  }

  /* ---------- the shell: drops, coordinates, menu, Undo keys, batches started by the shell ---------- */
  function onEvent(name, fn) {
    if (window.runtime && window.runtime.EventsOn) window.runtime.EventsOn(name, fn);
    addEventListener('sp-event', (e) => { if (e.detail && e.detail.name === name) fn(e.detail.data); });             /* the test double and a plain-page bus */
  }
  function wireShell() {
    onEvent('sync:drop', async (d) => {
      d = d || {};
      const tg = P.lanes.targetAt(d.x, d.y); let target = 'auto', rename = null;                                      /* read BEFORE the outline clears the ghost track */
      P.lanes.outline(false);
      if (d.folder && d.folder.name) {
        /* ONE folder dragged (the shell sends folder:{name, nVideo, nSound}): the ghost track makes a track named after the folder directly under the hovered track; a track's row adds the clips and renames it; elsewhere nothing */
        const p = P.lanes.folderPlan(tg, d.folder);
        if (p.kind === 'new') target = { track_id: 'new-' + p.afterKind, name: p.names[p.afterKind], names: p.names, devices: p.devices, after: p.after, after_track: p.after };       /* the shell forwards after_track to POST /api/sp/add; the service names the track after the folder */
        else if (p.kind === 'track') { target = { track_id: p.track }; rename = p; }
        else if (p.kind === 'auto') target = 'auto';
        else { target = 'none'; say('Drop the folder on a track, or on the new track row that opens under it.', 'bad'); }
      }
      else if (tg.track === 'new-video' || tg.track === 'new-sound') target = tg.track;
      else if (tg.track && tg.track !== 'ghost') {
        target = { track_id: tg.track }; const t = P.lanes.state().d.tracks.find((x) => x.id === tg.track);
        if (t && t.kind === 'sound' && d.nVideo > 0 && !(d.nSound > 0)) say(DITLanes.T.refuse, 'bad');
      }
      P.pendingAdd = null;                                                                                          /* a drop's paths live in the shell */
      const s = sh(); if (s && s.PlaceDrop) { try { const r = await s.PlaceDrop(d.dropId, target); if (r && r.refused) say(DITLanes.T.refuse, 'bad'); else if (r && (r.batch || r.needs_confirm || r.error)) startBatch(r); if (rename && !(r && (r.refused || r.error))) await P.lanes.renameTrack(rename.track, rename.name); } catch (e) { say(e.message || String(e), 'bad'); } }
    });
    onEvent('sync:dragover', (d) => { if (!d) { P.lanes.hint(null); P.lanes.folderDrag(null); return; } P.lanes.outline(true); P.lanes.folderDrag(d.folder || null); const tg = P.lanes.targetAt(d.x, d.y); P.lanes.hint(tg.track || null); });
    onEvent('sync:dragend', () => P.lanes.outline(false));
    onEvent('sync:dragleave', () => { P.lanes.hint(null); P.lanes.outline(false); });                              /* the native Finder drag left the window: the ghost row and the lane highlight go */
    onEvent('sync:added', (d) => { P.lanes.outline(false); if (d) startBatch(d); });
    onEvent('sync:confirm', (d) => { P.lanes.outline(false); if (d) askDrive(d); });
    onEvent('sync:error', (d) => { say((d && (d.error || d.message)) || 'Could not add the files.', 'bad'); });
    onEvent('sync:undo', () => P.lanes.doUndo('undo'));
    onEvent('sync:redo', () => P.lanes.doUndo('redo'));
    onEvent('sync:menu', (d) => {
      const id = d && (d.id || d);
      if (id === 'new-session') newSession(); else if (id === 'export') openExport();
      else if (id === 'about') DITAbout.open({ app: 'sync-plus' });                                                 /* the app menu's "About 2T5 Sync+" opens this card, not the plain macOS panel */
      else if (id === 'add-camera-track') P.lanes.addTrack('video'); else if (id === 'add-sound-track') P.lanes.addTrack('sound');
      else if (id === 'remove-track') { const a = document.activeElement, rv = a && a.dataset && a.dataset.rv; const tid = rv && rv.startsWith('h:') ? rv.slice(2) : P.focusTrack; if (tid) P.lanes.removeTrack(tid); else say('Select a track first.', 'bad'); }
    });
    document.addEventListener('focusin', (e) => { const rv = e.target && e.target.dataset && e.target.dataset.rv; if (rv && rv.startsWith('h:')) P.focusTrack = rv.slice(2); });
  }
  /* the baseline: while a file drag is over the window the whole lanes area shows ONE outline "Drop to sort automatically" (the drop still honors the position rule) */
  function wireDragOutline() {
    let n = 0; const isFiles = (e) => e.dataTransfer && [...(e.dataTransfer.types || [])].includes('Files');
    addEventListener('dragenter', (e) => { if (!isFiles(e)) return; n++; P.lanes.outline(true); });
    addEventListener('dragover', (e) => { if (!isFiles(e)) return; e.preventDefault(); });
    addEventListener('dragleave', (e) => { if (!isFiles(e)) return; n = Math.max(0, n - 1); if (!n) P.lanes.outline(false); });
    addEventListener('drop', (e) => { if (!isFiles(e)) return; e.preventDefault(); n = 0; P.lanes.outline(false); });
  }

  /* ---------- the export drawer ---------- */
  const box = (items, cur, attr, cls) => h('div', { class: 'ex-bx ' + (cls || ''), role: 'radiogroup' }, items.map((t) => h('button', { type: 'button', class: 'ex-b', role: 'radio', 'aria-checked': String(t.id === cur), tabindex: t.id === cur ? '0' : '-1', [attr]: t.id },
    h('span', { class: 'l', text: t.label }), t.sub ? h('span', { class: 's', text: t.sub }) : null)));
  function radioKeys(root) {
    root.addEventListener('keydown', (e) => { const g = e.target.closest('[role=radiogroup]'); if (!g || !['ArrowRight', 'ArrowLeft', 'ArrowDown', 'ArrowUp'].includes(e.key)) return; e.preventDefault(); const bs = $$('[role=radio]', g), i = bs.indexOf(document.activeElement), n = bs[(i + (e.key === 'ArrowRight' || e.key === 'ArrowDown' ? 1 : -1) + bs.length) % bs.length]; n.focus(); n.click(); });
  }
  async function openExport() {
    const st = P.lanes.state(), d0 = st.d; if (!d0) return;
    const X = { target: 'resolve', flavor: 'xmeml', scope: 'session', folder: '', omit: false, drift: true, perRate: false, unsyncedEnd: false, run: null, prev: null };
    try { const s = await SPW.settings(); X.folder = s.export_folder || ''; } catch (e) { /* the preview has a default */ }
    const dr = DITLanes.drawer({ title: 'Export', back: $('[data-act=export]'), focus: '[data-target]', onclose: () => { if (X.timer) clearTimeout(X.timer); P.exp = null; }, foot: true });
    P.exp = dr; const bd = dr.body, ft = dr.foot; dr.el.classList.add('sp-ex');
    const sec = (t, ...k) => h('section', { class: 'dwr-sec' }, h('h3', { text: t }), ...k);
    let ui = {};
    async function build() {
      const d = P.lanes.state().d, n = P.lanes.state().sel.size;
      let pv = { warnings: [], stale_names: 0, rates: [], folder: '', files: [], track_names: '' };
      try { pv = Object.assign(pv, await SPW.preview({ target: X.target, scope: X.scope, clips: X.scope === 'selected' ? [...P.lanes.state().sel].join(',') : '' })); } catch (e) { pv.warnings = [{ id: 'preview', text: 'Could not check the session: ' + e.message }]; }
      pv.mixed = (pv.rates || []).length > 1; X.prev = pv; if (!X.folder) X.folder = pv.folder || '';
      bd.textContent = '';
      const tl = (pv.files || []).filter((f) => /\.(xml|fcpxml|aaf|ale|edl)$/i.test(f));      /* the timeline file(s) only: one plain line says what is written (relinking is left to the editing software) */
      bd.append(...[                                                                    /* DOM append(null) writes the word "null": falsy sections are filtered out */
        sec('Send to', box(TARGETS, X.target, 'data-target', 'cols2')),
        X.target === 'resolve' ? sec('File type', box([{ id: 'xmeml', label: 'XML (.xml)' }, { id: 'fcpxml', label: 'FCPXML (.fcpxml)' }], X.flavor, 'data-flavor')) : null,
        sec('What', box([{ id: 'session', label: 'Whole session' }, { id: 'selected', label: n ? `Selected clips (${n})` : 'Selected clips' }], X.scope, 'data-scope'),
          h('p', { class: 'ex-link' }, 'Link to: ' + ((pv.link_to || d.media_mode) === 'dailies' ? 'Dailies' : 'RAW') + ' ', h('button', { type: 'button', class: 'ex-chg', 'data-chg': '', text: 'Change' }))),
        sec('Order', h('label', { class: 'ex-chk' }, h('input', { type: 'checkbox', 'data-xopt': 'unsyncedEnd', checked: X.unsyncedEnd }), h('span', { text: 'Move unsynced clips to the end of the timeline' }))),
        sec('Where', h('div', { class: 'ex-f' }), tl.length ? h('p', { class: 'ex-wr', 'data-writes': '', text: 'Writes: ' + tl.join(' + ') }) : null),
        sec('Sound', h('div', { class: 'ex-opts' },
          h('button', { type: 'button', class: 'ex-o', 'data-opt': 'drift', 'aria-pressed': String(X.drift), text: 'Correct drift (new sound copy beside the export)' }),
          h('button', { type: 'button', class: 'ex-o', 'data-opt': 'omit', 'aria-pressed': String(X.omit), text: 'Leave out camera sound' }),
          pv.mixed || pv.can_split_by_rate ? h('button', { type: 'button', class: 'ex-o', 'data-opt': 'perRate', 'aria-pressed': String(X.perRate), text: 'One sequence per frame rate' }) : null)),
        sec('Track names', h('ul', { class: 'ex-tn' }, d.tracks.slice().sort((a, b) => (a.kind === b.kind ? (a.pos || 0) - (b.pos || 0) : a.kind === 'video' ? -1 : 1)).map((t) => h('li', null, h('span', { class: 'nm', text: t.name }), h('span', { class: 'xm', text: 'in the XML' })))),
          h('p', { class: 'dwr-n', text: pv.track_names || 'Track names are in the file. Whether your editing software shows them on the track header is checked on first import.' }),
          pv.stale_names ? h('p', { class: 'dwr-n bad', text: `Names changed after this export: re-export (${pv.stale_names})` }) : null),
        sec('Before you export', h('ul', { class: 'ex-w', 'data-w': '' }, pv.warnings.length ? pv.warnings.map((w) => h('li', { text: w.text || String(w) })) : [h('li', { class: 'ok', text: 'Nothing to warn about.' })]))].filter(Boolean));
      $('.ex-f', bd).innerHTML = DITFieldRow.html({ id: 'ex-folder', label: 'Save to', value: X.folder, placeholder: pv.folder || '~/Movies/2T5 SYNC+/Exports', browse: { label: 'Change' }, keep: true, hint: '', mono: true });      // label and values are escaped by fieldrow.js
      ui = { folder: $('#ex-folder', bd), hint: $('#ex-folder-h', bd) };
      ['input', 'change'].forEach((ev) => { ui.folder.addEventListener(ev, () => { X.folder = ui.folder.value; ui.hint.textContent = ''; }); });
      radioKeys(bd); foot('idle');
    }
    function foot(mode) {
      ft.textContent = '';
      const t = TARGETS.find((x) => x.id === X.target);
      if (mode === 'idle') ft.append(h('button', { type: 'button', class: 'btn', 'data-x': '', text: 'Close' }), h('span', { class: 'ln-grow' }), h('button', { type: 'button', class: 'btn pri', 'data-go': '', text: t.go }));
      else if (mode === 'run') ft.append(h('span', { class: 'sp-pbar wide', role: 'progressbar', 'aria-label': 'Export progress', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': '0', 'data-xp': '' }, h('i')), h('span', { class: 'sp-ptxt', 'data-xt': '', text: 'Starting' }), h('span', { class: 'ln-grow' }), h('button', { type: 'button', class: 'btn', 'data-cancel': '', text: 'Cancel' }));
      else ft.append(h('button', { type: 'button', class: 'btn', 'data-x': '', text: 'Close' }), h('span', { class: 'ln-grow' }), h('button', { type: 'button', class: 'btn pri', 'data-again': '', text: 'Export again' }));
    }
    bd.addEventListener('click', async (e) => {
      const b = e.target.closest('button'); if (!b) return;
      if (b.dataset.target) { X.target = b.dataset.target; await build(); const nb = $('[data-target="' + X.target + '"]', bd); if (nb) nb.focus(); }
      else if (b.dataset.flavor) { X.flavor = b.dataset.flavor; $$('[data-flavor]', bd).forEach((x) => { const on = x === b; x.setAttribute('aria-checked', String(on)); x.tabIndex = on ? 0 : -1; }); }
      else if (b.dataset.scope) { X.scope = b.dataset.scope; await build(); const nb = $('[data-scope="' + X.scope + '"]', bd); if (nb) nb.focus(); }
      else if (b.dataset.opt) { const k = b.dataset.opt; X[k] = !X[k]; b.setAttribute('aria-pressed', String(X[k])); }
      else if (b.dataset.chg !== undefined) { dr.close(true); const m = $('[data-sw=media] button[aria-checked=true]') || $('[data-sw=media] button'); if (m) m.focus(); }
      else if (b.dataset.reveal) { const s = sh(); if (s && s.Reveal) s.Reveal(b.dataset.reveal); }
    });
    bd.addEventListener('change', (e) => { const c = e.target.closest && e.target.closest('[data-xopt]'); if (c) X[c.dataset.xopt] = !!c.checked; });
    ft.addEventListener('click', async (e) => {
      const b = e.target.closest('button'); if (!b) return;
      if (b.dataset.x !== undefined) dr.close();
      else if (b.dataset.again !== undefined) await build();
      else if (b.dataset.cancel !== undefined) { if (X.run) { b.disabled = true; try { await SPW.exportCancel(X.run); } catch (x) { /* the poll shows the state */ } } }
      else if (b.dataset.go !== undefined) await run();
    });
    async function run() {
      if (!X.folder.trim()) { ui.hint.textContent = 'Choose a folder first.'; ui.hint.classList.add('bad'); ui.folder.focus(); return; }
      const d = P.lanes.state().d, body = { target: X.target, scope: X.scope, clips: X.scope === 'selected' ? [...P.lanes.state().sel] : undefined, folder: X.folder.trim(), media: d.media_mode, multicam: d.multicam, track_attr: true,
        omit_camera_sound: X.omit, drift: X.drift ? 'correct' : 'off', one_per_rate: X.perRate, unsynced_to_end: X.unsyncedEnd, resolve_flavor: X.target === 'resolve' ? X.flavor : undefined };
      let r; try { r = await SPW.exportStart(body); } catch (e) { ui.hint.textContent = e.message || 'Could not export there.'; ui.hint.classList.add('bad'); ui.folder.focus(); return; }
      if (r.error) { ui.hint.textContent = r.error; ui.hint.classList.add('bad'); return; }
      X.run = r.export || r.id; foot('run'); poll();
    }
    function poll() {
      const tick = async () => {
        if (!P.exp) return; let j; try { j = await SPW.exportGet(X.run); } catch (e) { result({ state: 'error', error: e.message }); return; }
        if (j.state === 'running' || j.state === 'queued') {
          const p = $('[data-xp]', ft), t = $('[data-xt]', ft); if (p) { p.setAttribute('aria-valuenow', String(Math.round(j.pct || 0))); $('i', p).style.width = Math.max(0, Math.min(100, j.pct || 0)) + '%'; }
          const now = Date.now(); if (t && now - (X.twin || 0) >= 2000) { t.textContent = 'Writing ' + Math.round(j.pct || 0) + '%'; X.twin = now; }
          X.timer = setTimeout(tick, 500); return;
        }
        result(j);
      };
      X.twin = 0; tick();
    }
    function result(j) {
      bd.textContent = ''; foot('done');
      if (j.state === 'cancelled') { bd.append(sec('Result', h('p', { class: 'dwr-n', text: 'Export cancelled. Nothing was left half written.' }))); return; }
      if (j.state === 'error' || j.state === 'failed') { bd.append(sec('Result', h('p', { class: 'dwr-n bad', role: 'alert', text: 'The export did not finish: ' + (j.error || 'unknown error') }))); return; }
      bd.append(sec('Result', h('ul', { class: 'ex-files' }, (j.files || []).map((f) => h('li', null, h('span', { class: 'nm', text: f.name }), h('button', { type: 'button', class: 'btn', 'data-reveal': f.path || '', text: 'Show in Finder' })))),
        h('p', { class: 'dwr-n', text: j.recheck || 'Sound offsets re-checked to the frame: all match.' }),
        (j.drift || []).length ? h('div', { class: 'dwr-n' }, [h('p', { text: 'Drift: ' + j.drift.filter((d) => d.corrected).length + ' of ' + j.drift.length + ' clips corrected' }), ...j.drift.map((d) => h('p', { text: d.clip + ' · ' + d.ppm + ' ppm · ' + d.frames_over + ' fr over the take · corrected: ' + (d.corrected ? 'yes' : 'no' + (d.why ? ' (' + d.why + ')' : '')) }))]) : null,
        (j.warnings || []).map((m) => h('p', { class: 'dwr-n', text: m })),
        h('p', { class: 'dwr-n', text: j.relink_note || 'The project file points at your media where it is now. If you move the media, relink it in Resolve, Premiere or Avid.' })));
      const first = $('[data-reveal]', bd) || $('[data-x]', ft); if (first) first.focus();
    }
    await build();
  }

  /* ---------- go ---------- */
  document.addEventListener('DOMContentLoaded', () => {
    $('#sp-session').addEventListener('click', openSessionMenu);
    $('#sp-gear').addEventListener('click', openSettings);
    document.addEventListener('keydown', (e) => {
      const s = sh(); if (!P.lanes || (s && s.TextFocus)) return;                      /* with the app shell, its menu owns Cmd-E / Cmd-O and sends sync:menu */
      const mod = e.metaKey || e.ctrlKey;
      if (mod && e.key.toLowerCase() === 'e') { e.preventDefault(); openExport(); }
      else if (mod && e.key.toLowerCase() === 'o') { e.preventDefault(); e.shiftKey ? addFolder() : addFiles(null); }
    });
    boot();
  });
  window.SYNCPLUS = { state: () => P, openExport, wire: SPW };
})();
