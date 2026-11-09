'use strict';
/* 2T5 SYNC+ window (spec 2026-11-09-dit-sync-plus-standalone-spec.md v2). One page, no project / card / offload screens. Contract: docs/SYNCPLUS-UI.md.
   Pieces: the session menu, the lanes (ui/lanes.js), adding files (shell dialogs and drops, held by the shell), the batch progress, the export drawer, Settings > Remove SYNC+ data.
   EVERY wire shape of the SYNC+ service lives in the table SPW below (route + body names): when the service's docs/SYNCPLUS-API.md differs, change it there, nowhere else.
   Uses $, $$, esc, api, toast, undoMsg (sp-shim.js), KIT (kit.js), DITFieldRow (fieldrow.js), DITLanes (lanes.js). No native dialog anywhere (confirm / alert / prompt); names go in with textContent. */
(() => {
  const h = DITLanes.h, pl = DITLanes.pl;
  const sh = () => (typeof SPSHELL === 'function' ? SPSHELL() : null);
  const enc = encodeURIComponent;
  const P = { sid: null, sessions: [], lanes: null, bar: null, skipped: null, exp: null, batchTimer: null, lastTwin: 0 };
  const TARGETS = [
    { id: 'resolve', label: 'DaVinci Resolve', sub: '.xml or .fcpxml', go: 'Export to Resolve' },
    { id: 'premiere', label: 'Premiere Pro', sub: '.xml', go: 'Export to Premiere Pro' },
    { id: 'avid', label: 'Avid Media Composer', sub: '.ale + .aaf', go: 'Export to Avid' },
    { id: 'fcp', label: 'Final Cut Pro', sub: '.fcpxml', go: 'Export to Final Cut Pro' },
    { id: 'edl', label: 'EDL', sub: '.edl', go: 'Export to EDL' }
  ];
  /* ---------- the wire (one table) ---------- */
  const SPW = {
    sessions: () => api('/sessions'),
    newSession: (name) => api('/sessions', { name }),
    sessionDo: (id, what, body) => api('/sessions/' + enc(id) + '/' + what, body || {}),
    lanes: () => api('/lanes?session=' + enc(P.sid)),
    track: (b) => api('/track', Object.assign({ session: P.sid }, b)),
    undo: (dir) => api('/undo', { session: P.sid, dir }),
    add: (paths, target) => api('/add', { session: P.sid, paths, target }),
    batch: (id) => api('/batch/' + enc(id)),
    batchAnswer: (id, read) => api('/batch/' + enc(id) + '/answer', { read }),
    preview: (q) => api('/export/preview?' + new URLSearchParams(Object.assign({ session: P.sid }, q)).toString()),
    exportStart: (b) => api('/export', Object.assign({ session: P.sid }, b)),
    exportGet: (id) => api('/export/' + enc(id)),
    exportCancel: (id) => api('/export/' + enc(id) + '/cancel', {}),
    settings: () => api('/settings'),
    setSettings: (b) => api('/settings', b),
    removeData: () => api('/data/remove', {})
  };
  const say = (t, k, u, link) => P.lanes && P.lanes.say(t, k, u, link);

  /* ---------- boot ---------- */
  async function boot() {
    let j;
    try { j = await SPW.sessions(); }
    catch (e) { if ((e.body && e.body.not_set_up) || e.status === 503) { notSetUp(); return; } fatal(e); return; }
    if (j && j.not_set_up) { notSetUp(); return; }
    P.sessions = j.sessions || []; P.sid = j.current || (P.sessions[0] && P.sessions[0].id) || null;
    if (!P.sid) { const n = await SPW.newSession('Session 1'); P.sid = n.id; P.sessions = [{ id: n.id, name: n.name || 'Session 1', clips: 0 }]; }
    sessionButton();
    const s = sh();
    P.lanes = DITLanes.create($('#sp-lanes'), {
      mode: 'sp', poll: 3000,
      backend: { load: () => SPW.lanes(), op: (b) => SPW.track(b), undo: (dir) => SPW.undo(dir) },
      thumb: (c) => '/api/sp/clip/' + enc(c.key) + '/thumb',
      addFiles: addFiles, addFolder: addFolder, onExport: openExport,
      menuExtra: [{ label: 'Refresh changed files', id: 'refresh', act: () => refreshFiles() }],
      onError: (e) => say(e.message || 'Could not read the session.', 'bad')
    });
    buildStatusRight();
    if (!s) { $$('[data-act=addfiles],[data-act=addfolder]').forEach((b) => { b.disabled = true; b.title = 'Open SYNC+ as an app to add files.'; }); }
    wireShell(); wireDragOutline();
  }
  function fatal(e) { const m = $('#sp-lanes'); m.textContent = ''; m.append(h('div', { class: 'sp-fatal', role: 'alert' }, h('b', { text: 'SYNC+ could not start.' }), h('span', { text: ' ' + (e.message || '') }))); }
  function notSetUp() {
    $('#sp-lanes').hidden = true; const box = $('#sp-setup'); box.hidden = false; box.textContent = '';
    box.append(h('div', { class: 'sp-ns' }, h('span', { class: 'mk', role: 'img', 'aria-label': '2T5 Film logo' }),
      h('p', { text: '2T5 DIT+ is not set up on this Mac yet. Open 2T5 DIT+ once to set it up, then open SYNC+ again.' }),
      h('button', { type: 'button', class: 'btn pri big', id: 'sp-opendit', text: 'Open 2T5 DIT+' })));
    $('#sp-opendit').addEventListener('click', () => { const s = sh(); if (s && s.OpenDitPlus) s.OpenDitPlus(); else toast('Open 2T5 DIT+ from your Applications folder.', 4000); });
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

  /* ---------- the session menu ---------- */
  function sessionButton() {
    const cur = P.sessions.find((s) => s.id === P.sid) || { name: 'Session' };
    const b = $('#sp-session'); b.textContent = ''; b.append(h('span', { class: 'sn', text: cur.name }), h('span', { class: 'sc', text: ' ▾' }));
    b.setAttribute('aria-label', 'Session ' + cur.name + '. Change session');
  }
  async function reloadSessions() { const j = await SPW.sessions(); P.sessions = j.sessions || []; P.sid = j.current || P.sid; sessionButton(); }
  function askName(title, value, ok) {
    return new Promise((res) => {
      const d = KIT.dialog({ title, html: DITFieldRow.html({ id: 'sp-nm', label: 'Name', value, attrs: 'maxlength="60"', keep: true, hint: '' }) + '<div class="dlg-foot"><button type="button" class="btn" data-x>Cancel</button><button type="button" class="btn pri" data-ok>' + ok + '</button></div>', onclose: () => res(null) });
      const inp = $('#sp-nm', d.el); inp.focus(); inp.select();
      const go = () => { const v = inp.value.trim(); if (!v) { $('#sp-nm-h', d.el).textContent = 'Type a name.'; return; } res(v); d.close(); };
      $('[data-ok]', d.el).addEventListener('click', go); $('[data-x]', d.el).addEventListener('click', () => d.close());
      inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); go(); } });
    });
  }
  async function switchTo(id) { P.sid = id; await SPW.sessionDo(id, 'open'); P.lanes.state().fp = ''; await P.lanes.load(); await reloadSessions(); }
  function openSessionMenu() {
    const b = $('#sp-session'), recents = P.sessions.slice(0, 10);
    DITLanes.menu(b, [
      { label: 'New session', id: 'new', act: async () => { const n = await askName('New session', 'Session ' + (P.sessions.length + 1), 'Create'); if (!n) return; const r = await SPW.newSession(n); await reloadSessions(); await switchTo(r.id); } },
      { label: 'Rename', id: 'rename', act: async () => { const cur = P.sessions.find((s) => s.id === P.sid); const n = await askName('Rename the session', cur ? cur.name : '', 'Rename'); if (!n) return; await SPW.sessionDo(P.sid, 'rename', { name: n }); await reloadSessions(); } },
      { label: 'Remove session', id: 'remove', act: async () => {
        const id = P.sid, cur = P.sessions.find((s) => s.id === id); await SPW.sessionDo(id, 'remove'); await reloadSessions();
        if (P.sid === id || !P.sessions.find((s) => s.id === P.sid)) { if (P.sessions.length) await switchTo(P.sessions[0].id); else { const r = await SPW.newSession('Session 1'); await reloadSessions(); await switchTo(r.id); } }
        undoMsg('Removed from SYNC+ only. Your files are not touched.', async () => { await SPW.sessionDo(id, 'restore'); await reloadSessions(); await switchTo(id); }, 'Session ' + (cur ? cur.name : '') + ' is back.');
      } },
      '-',
      ...recents.map((s) => ({ label: s.name + (s.clips != null ? ' (' + pl(s.clips, 'clip') + ')' : '') + (s.id === P.sid ? '  ✓' : ''), id: 'open-' + s.id, act: () => switchTo(s.id) }))
    ], { label: 'Sessions' });
  }

  /* ---------- Settings ---------- */
  function openSettings() {
    DITLanes.menu($('#sp-gear'), [{ label: 'Remove SYNC+ data...', id: 'rmdata', act: () => {
      const d = KIT.dialog({ title: 'Remove SYNC+ data', html: '<p class="sp-p">This deletes all SYNC+ sessions, results and cached previews on this Mac. Your media files and your exports are never touched.</p><p class="sp-p" id="sp-rm-r" role="status"></p><div class="dlg-foot"><button type="button" class="btn" data-x>Cancel</button><button type="button" class="btn pri" data-ok>Remove SYNC+ data</button></div>' });
      $('[data-x]', d.el).addEventListener('click', () => d.close());
      $('[data-ok]', d.el).addEventListener('click', async (e) => {
        e.target.disabled = true; let j; try { j = await SPW.removeData(); } catch (x) { $('#sp-rm-r', d.el).textContent = 'Could not remove: ' + x.message; e.target.disabled = false; return; }
        $('#sp-rm-r', d.el).textContent = 'Removed: ' + ((j.removed || []).join(', ') || 'all SYNC+ data') + '.'; e.target.remove(); $('[data-x]', d.el).textContent = 'Close';
      });
    } }], { label: 'Settings' });
  }

  /* ---------- adding files ---------- */
  async function addFiles(trackId) {
    const s = sh(); if (!s) return; let paths; try { paths = await s.PickFiles(trackId || ''); } catch (e) { say(e.message, 'bad'); return; }
    if (!paths || !paths.length) return; startBatch(await SPW.add(paths, trackId ? { track_id: trackId } : 'auto'));
  }
  async function addFolder() {
    const s = sh(); if (!s) return; let p; try { p = await s.PickFolder(''); } catch (e) { say(e.message, 'bad'); return; }
    if (!p) return; startBatch(await SPW.add([p], 'auto'));
  }
  async function refreshFiles() { try { const r = await SPW.track({ op: 'refresh' }); await P.lanes.load(); say(r && r.changed ? `Re-read ${pl(r.changed, 'changed file')}.` : 'No file has changed since it was added.', 'ok'); } catch (e) { say(e.message, 'bad'); } }
  function startBatch(r) {
    if (!r) return; if (r.refused) { say(r.refused === true ? DITLanes.T.refuse : r.refused, 'bad'); return; }
    if (r.error) { say(r.error, 'bad'); return; }
    if (!r.batch) return; pollBatch(r.batch);
  }
  function pollBatch(id) {
    clearTimeout(P.batchTimer);
    const tick = async () => {
      let b; try { b = await SPW.batch(id); } catch (e) { progress(false); say(e.message, 'bad'); return; }
      if (b.ask === 'drive_mirror') { progress(true, 0, 'Waiting for your answer', true); askDrive(id); return; }
      if (b.state === 'running' || b.state === 'queued') {
        const tot = b.total || 0, done = b.done || 0; progress(true, tot ? done * 100 / tot : 0, `Reading ${done} of ${tot} files`); P.batchTimer = setTimeout(tick, 400); return;
      }
      progress(false); finishBatch(b); await P.lanes.load();
    };
    tick();
  }
  function askDrive(id) {
    const d = KIT.dialog({ title: 'This folder is on Google Drive', html: '<p class="sp-p">This folder is on Google Drive. Reading it may download its files first. Read it anyway?</p><div class="dlg-foot"><button type="button" class="btn" data-x>Cancel</button><button type="button" class="btn pri" data-ok>Read anyway</button></div>', onclose: () => { if (!ans) { ans = true; SPW.batchAnswer(id, false).then(() => pollBatch(id)); } } });
    let ans = false;
    $('[data-ok]', d.el).addEventListener('click', () => { ans = true; SPW.batchAnswer(id, true).then(() => pollBatch(id)); d.close(); });
    $('[data-x]', d.el).addEventListener('click', () => d.close());
  }
  function finishBatch(b) {
    const v = b.added_video || 0, s = b.added_sound || 0, sk = (b.skipped || []).length, notes = [];
    const parts = [v && `${v} video`, s && `${s} sound`].filter(Boolean);
    let msg = parts.length ? `Added ${parts.join(' and ')} ${v + s === 1 ? 'file' : 'files'}.` : 'No files were added.';
    if (b.dailies_matched) msg += b.dailies_matched === 1 ? ' Matched 1 file as dailies of an existing clip.' : ` Matched ${b.dailies_matched} files as dailies of existing clips.`;
    if (b.merged_cameras) notes.push(`${b.merged_cameras} clips could not be told apart by camera and are on one track. Drop each camera's files on its own track.`);
    (b.dailies_rejected || []).forEach((x) => notes.push(x));
    (b.notes || []).forEach((x) => notes.push(x));
    P.skipped = { skipped: b.skipped || [], notes };
    if (notes.length && !sk) msg += ' ' + notes[0];
    say(msg + (sk ? ' ' : ''), 'ok', false, sk ? { label: `${sk} skipped`, after: '.', fn: showSkipped } : (notes.length > 1 ? { label: 'Details', after: '', fn: showSkipped } : null));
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

  /* ---------- the shell: drops, coordinates, batches opened from Finder ---------- */
  function onEvent(name, fn) {
    if (window.runtime && window.runtime.EventsOn) window.runtime.EventsOn(name, fn);
    addEventListener('sp-event', (e) => { if (e.detail && e.detail.name === name) fn(e.detail.data); });             /* the test double and a plain-page bus */
  }
  function wireShell() {
    onEvent('sync:drop', async (d) => {
      d = d || {}; P.lanes.outline(false);
      const tg = P.lanes.targetAt(d.x, d.y); let target = 'auto';
      if (tg.track === 'new-video' || tg.track === 'new-sound') target = tg.track;
      else if (tg.track) {
        target = { track_id: tg.track }; const t = P.lanes.state().d.tracks.find((x) => x.id === tg.track);
        if (t && t.kind === 'sound' && d.nVideo > 0 && !(d.nSound > 0)) { say(DITLanes.T.refuse, 'bad'); }
      }
      const s = sh(); if (!s || !s.PlaceDrop) return;
      let r; try { r = await s.PlaceDrop(d.dropId, target); } catch (e) { say(e.message, 'bad'); return; }
      if (r && r.refused) say(DITLanes.T.refuse, 'bad'); else if (r && r.batch) startBatch(r);
    });
    onEvent('sync:dragover', (d) => { if (!d) { P.lanes.hint(null); return; } P.lanes.outline(true); const tg = P.lanes.targetAt(d.x, d.y); P.lanes.hint(tg.track || null); });
    onEvent('sync:dragend', () => P.lanes.outline(false));
    onEvent('sync:batch', (d) => { if (d && d.batch) pollBatch(d.batch); });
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
    const X = { target: 'resolve', flavor: 'xml', scope: 'session', folder: '', from: '', to: '', omit: false, drift: true, perRate: false, run: null, prev: null };
    try { const s = await SPW.settings(); X.folder = s.export_folder || ''; } catch (e) { /* the preview has a default */ }
    const dr = DITLanes.drawer({ title: 'Export', back: $('[data-act=export]'), focus: '[data-target]', onclose: () => { if (X.timer) clearTimeout(X.timer); P.exp = null; }, foot: true });
    P.exp = dr; const bd = dr.body, ft = dr.foot; dr.el.classList.add('sp-ex');
    const sec = (t, ...k) => h('section', { class: 'dwr-sec' }, h('h3', { text: t }), ...k);
    let ui = {};
    async function build() {
      const d = P.lanes.state().d, n = P.lanes.state().sel.size;
      let pv = { warnings: [], names_stale: 0, mixed_rates: false, default_folder: '' };
      try { pv = Object.assign(pv, await SPW.preview({ target: X.target, scope: X.scope, media: d.media_mode, keys: X.scope === 'selected' ? [...P.lanes.state().sel].join(',') : '' })); } catch (e) { pv.warnings = [{ id: 'preview', text: 'Could not check the session: ' + e.message }]; }
      X.prev = pv; if (!X.folder) X.folder = pv.default_folder || '';
      bd.textContent = '';
      bd.append(
        sec('Send to', box(TARGETS, X.target, 'data-target', 'cols2')),
        X.target === 'resolve' ? sec('File type', box([{ id: 'xml', label: 'XML (.xml)' }, { id: 'fcpxml', label: 'FCPXML (.fcpxml)' }], X.flavor, 'data-flavor')) : null,
        sec('What', box([{ id: 'session', label: 'Whole session' }, { id: 'selected', label: n ? `Selected clips (${n})` : 'Selected clips' }], X.scope, 'data-scope'),
          h('p', { class: 'ex-link' }, 'Link to: ' + (d.media_mode === 'dailies' ? 'Dailies' : 'RAW') + ' ', h('button', { type: 'button', class: 'ex-chg', 'data-chg': '', text: 'Change' }))),
        sec('Where', h('div', { class: 'ex-f' }), h('div', { class: 'ex-f2' })),
        sec('Sound', h('div', { class: 'ex-opts' },
          h('button', { type: 'button', class: 'ex-o', 'data-opt': 'drift', 'aria-pressed': String(X.drift), text: 'Cut drift into pieces' }),
          h('button', { type: 'button', class: 'ex-o', 'data-opt': 'omit', 'aria-pressed': String(X.omit), text: 'Leave out camera sound' }),
          pv.mixed_rates ? h('button', { type: 'button', class: 'ex-o', 'data-opt': 'perRate', 'aria-pressed': String(X.perRate), text: 'One sequence per frame rate' }) : null)),
        sec('Track names', h('ul', { class: 'ex-tn' }, d.tracks.slice().sort((a, b) => (a.kind === b.kind ? (a.pos || 0) - (b.pos || 0) : a.kind === 'video' ? -1 : 1)).map((t) => h('li', null, h('span', { class: 'nm', text: t.name }), h('span', { class: 'xm', text: 'in the XML' })))),
          h('p', { class: 'dwr-n', text: 'Track names are in the file. Whether your editing software shows them on the track header is checked on first import.' }),
          pv.names_stale ? h('p', { class: 'dwr-n bad', text: `Names changed after this export: re-export (${pv.names_stale})` }) : null),
        sec('Before you export', h('ul', { class: 'ex-w', 'data-w': '' }, pv.warnings.length ? pv.warnings.map((w) => h('li', { text: w.text || String(w) })) : [h('li', { class: 'ok', text: 'Nothing to warn about.' })])));
      $('.ex-f', bd).innerHTML = DITFieldRow.html({ id: 'ex-folder', label: 'Folder', value: X.folder, placeholder: pv.default_folder || '~/Movies/2T5 SYNC+/Exports', browse: { label: 'Browse…' }, keep: true, hint: '', mono: true });
      $('.ex-f2', bd).innerHTML = DITFieldRow.html({ id: 'ex-from', label: 'Path prefix: replace', value: X.from, placeholder: '/Volumes/STUDIO-SYS-04', keep: true, mono: true, hint: '' }) + DITFieldRow.html({ id: 'ex-to', label: 'with', value: X.to, placeholder: '/Volumes/Shared', keep: true, mono: true, hint: '' });
      ui = { folder: $('#ex-folder', bd), from: $('#ex-from', bd), to: $('#ex-to', bd), hint: $('#ex-folder-h', bd) };
      ['input', 'change'].forEach((ev) => { ui.folder.addEventListener(ev, () => { X.folder = ui.folder.value; ui.hint.textContent = ''; }); ui.from.addEventListener(ev, () => { X.from = ui.from.value; }); ui.to.addEventListener(ev, () => { X.to = ui.to.value; }); });
      radioKeys(bd); foot('idle');
    }
    function foot(mode, extra) {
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
    ft.addEventListener('click', async (e) => {
      const b = e.target.closest('button'); if (!b) return;
      if (b.dataset.x !== undefined) dr.close();
      else if (b.dataset.again !== undefined) await build();
      else if (b.dataset.cancel !== undefined) { if (X.run) { b.disabled = true; try { await SPW.exportCancel(X.run); } catch (x) { /* the poll shows the state */ } } }
      else if (b.dataset.go !== undefined) await run();
    });
    async function run() {
      if (!X.folder.trim()) { ui.hint.textContent = 'Choose a folder first.'; ui.hint.classList.add('bad'); ui.folder.focus(); return; }
      const d = P.lanes.state().d, body = { target: X.target, flavor: X.flavor, scope: X.scope, clips: X.scope === 'selected' ? [...P.lanes.state().sel] : [], folder: X.folder.trim(), media: d.media_mode, prefix: X.from.trim() ? { from: X.from.trim(), to: X.to.trim() } : null,
        omit_camera_sound: X.omit, drift: X.drift ? 'segments' : 'off', per_rate: X.perRate, track_attr: true };
      let r; try { r = await SPW.exportStart(body); } catch (e) { ui.hint.textContent = guardText(e); ui.hint.classList.add('bad'); ui.folder.focus(); return; }
      if (r.error) { ui.hint.textContent = guardText({ message: r.error, body: r }); ui.hint.classList.add('bad'); return; }
      X.run = r.id; foot('run'); poll();
    }
    const guardText = (e) => { const c = e.body && e.body.code; if (c === 'folder_is_source' || /media folder/i.test(e.message || '')) return 'Choose a folder that is not one of your media folders.'; return e.message || 'Could not export there.'; };
    function poll() {
      const tick = async () => {
        if (!P.exp) return; let j; try { j = await SPW.exportGet(X.run); } catch (e) { result({ state: 'failed', error: e.message }); return; }
        if (j.state === 'running' || j.state === 'queued') {
          const p = $('[data-xp]', ft), t = $('[data-xt]', ft); if (p) { p.setAttribute('aria-valuenow', String(Math.round(j.pct || 0))); $('i', p).style.width = Math.max(0, Math.min(100, j.pct || 0)) + '%'; }
          const now = Date.now(); if (t && now - (X.twin || 0) >= 2000) { t.textContent = (j.step || 'Writing') + ' ' + Math.round(j.pct || 0) + '%'; X.twin = now; }
          X.timer = setTimeout(tick, 500); return;
        }
        result(j);
      };
      X.twin = 0; tick();
    }
    function result(j) {
      bd.textContent = ''; foot('done');
      if (j.state === 'cancelled') { bd.append(sec('Result', h('p', { class: 'dwr-n', text: 'Export cancelled. Nothing was left half written.' }))); return; }
      if (j.state === 'failed') { bd.append(sec('Result', h('p', { class: 'dwr-n bad', role: 'alert', text: 'The export did not finish: ' + (j.error || 'unknown error') }))); return; }
      const ofs = j.offsets || {};
      bd.append(sec('Result', h('ul', { class: 'ex-files' }, (j.files || []).map((f) => h('li', null, h('span', { class: 'nm', text: f.name }), h('button', { type: 'button', class: 'btn', 'data-reveal': f.path || '', text: 'Show in Finder' })))),
        h('p', { class: 'dwr-n', text: ofs.ok === false ? 'Sound offsets re-checked to the frame. These differ: ' + (ofs.bad || []).join(', ') : 'Sound offsets re-checked to the frame: all match.' }),
        (j.messages || []).map((m) => h('p', { class: 'dwr-n', text: m })),
        h('p', { class: 'dwr-n', text: 'The project file points at your media where it is now. If you move the media, relink it in Resolve, Premiere or Avid.' })));
      const first = $('[data-reveal]', bd) || $('[data-x]', ft); if (first) first.focus();
    }
    await build();
  }

  /* ---------- go ---------- */
  document.addEventListener('DOMContentLoaded', () => {
    $('#sp-session').addEventListener('click', openSessionMenu);
    $('#sp-gear').addEventListener('click', openSettings);
    document.addEventListener('keydown', (e) => {
      if (!P.lanes) return;
      const mod = e.metaKey || e.ctrlKey;
      if (mod && e.key.toLowerCase() === 'e') { e.preventDefault(); openExport(); }
      else if (mod && e.key.toLowerCase() === 'o') { e.preventDefault(); e.shiftKey ? addFolder() : addFiles(null); }
    });
    boot();
  });
  const isFieldFocused = () => { const a = document.activeElement; return !!a && (a.tagName === 'INPUT' || a.tagName === 'TEXTAREA' || a.tagName === 'SELECT' || a.isContentEditable); };
  window.SYNCPLUS = { state: () => P, openExport, wire: SPW };
})();
