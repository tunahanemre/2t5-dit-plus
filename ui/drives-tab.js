'use strict';
/* The Drives tab (UI round 2, branch feature/ui2-drives). Replaces More -> Disks and the "Drives" part of Setup:
     Find a file on any indexed drive (archived indexes can be included) · Drives (index cards: Browse · History · Re-index · Remove) · Archived indexes · Backup drives · Remembered choices (drives.js, with Forget).
   Uses $, $$, esc, fb, S, api, act, toast, undoMsg, show, VIEWS, TABOF (app.js) and DITDrives (drives.js). Nothing here writes to a drive: every action is on the index (the saved lists).
   API (feature/ui2-api builds it; until it lands every new route is feature-detected, so an older server still works):
     GET  /api/index/drives                          index cards (kind_label, attached, days_away, last {finished, added, removed, changed}, files, capacity, running, removed ...)
     POST /api/index/<drive>/reindex {mode:'refresh'|'new_project', project}     (older server: POST /api/index/reindex {drive}, refresh only)
     GET  /api/index/<drive>/archives                [{id, label, project, from, to, files, bytes}]
     GET  /api/index/browse?drive=&path=[&archive=]  /  GET /api/index/search?q=[&drive=][&archive=][&include_archives=1]
          file rows may carry: codec, duration (s), width/height or resolution, fps, icon (video|audio|image|doc|file), where_now (text), thumb_url or job_id+rel (a file DIT+ already offloaded), archive (label) / archived
   Look A: radius 0 (true circles only: the plugged-in LED), no left stripe. No native dialog: the Re-index popover, the file drawer and the Undo are all in the page. */
(() => {
  const LS = 'dit-dx';
  const DX = { show: 'live', kind: '', away: '', sel: new Set(), inc: true, cards: [], known: null, arch: {}, proj: null, dr: null, sr: 0, pop: null, sig: '' };
  try { const v = JSON.parse(localStorage.getItem(LS) || '{}'); if (v.inc === false) DX.inc = false; } catch (e) { /* storage blocked: defaults */ }
  const keep = () => { try { localStorage.setItem(LS, JSON.stringify({ inc: DX.inc })); } catch (e) { /* storage blocked */ } };
  const N = (n) => Number(n || 0).toLocaleString('en-US');
  const KINDS = [['card', 'Camera card'], ['backup drive', 'Backup drive'], ['ignored', 'Ignored'], ['unknown', 'Unknown']];
  const mc = (n) => { n = String(n); if (n.length <= 16) return `<span class="mc-a">${esc(n)}</span>`; return `<span class="mc-a">${esc(n.slice(0, -10))}</span><span class="mc-b">${esc(n.slice(-10))}</span>`; };      /* one line, cut in the MIDDLE: the start and the extension stay */
  const debounce = (f, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => f(...a), ms); }; };

  /* ---------- plain dates and plain words ---------- */
  const pd = (t) => { if (t == null || t === '') return null; const d = typeof t === 'number' ? new Date(t < 1e12 ? t * 1000 : t) : new Date(String(t).replace(' ', 'T')); return isNaN(d) ? null : d; };
  const TM = { hour: 'numeric', minute: '2-digit' }, DT = { month: 'short', day: 'numeric', year: 'numeric' };
  function when(t, withTime) {
    const d = pd(t); if (!d) return t ? String(t) : '';
    const sod = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime(), diff = Math.round((sod(new Date()) - sod(d)) / 864e5), tm = d.toLocaleTimeString('en-US', TM);
    return diff === 0 ? 'today, ' + tm : diff === 1 ? 'yesterday, ' + tm : d.toLocaleDateString('en-US', DT) + (withTime ? ', ' + tm : '');
  }
  function span(a, b) {
    const x = pd(a), y = pd(b); if (!x && !y) return ''; if (!x || !y) return when(x ? a : b);
    const f = (d, yr) => d.toLocaleDateString('en-US', yr ? DT : { month: 'short', day: 'numeric' });
    if (x.toDateString() === y.toDateString()) return f(y, 1);
    return f(x, x.getFullYear() !== y.getFullYear()) + ' to ' + f(y, 1);
  }
  const files = (n) => N(n) + (n === 1 ? ' file' : ' files');
  function changes(l) {                                           /* "(+136130 / -0 / ~0)" in words */
    if (!l) return '';
    const p = [];
    if (l.added | 0) p.push(files(l.added) + ' added'); if (l.removed | 0) p.push(N(l.removed) + ' removed'); if (l.changed | 0) p.push(N(l.changed) + ' changed');
    if (l.moved | 0) p.push(N(l.moved) + ' moved'); if (l.renamed | 0) p.push(N(l.renamed) + ' renamed');
    return p.length ? p.join(', ') : 'no changes';
  }
  const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);
  const days = (n) => n === 1 ? '1 day' : N(n) + ' days';

  /* ---------- file icons and media facts (borrowed from Assets: ui/browse.js SYM / KINDX / hms, redrawn square for Look A) ---------- */
  const EXT = { video: 'mov mp4 mxf avi mkv braw r3d mts m4v mpg mpeg webm', audio: 'wav mp3 aac aif aiff flac m4a ogg bwf', image: 'jpg jpeg png tif tiff exr dpx heic gif webp cr2 cr3 arw nef bmp psd dng', doc: 'pdf doc docx txt md rtf xls xlsx csv xml json ale edl mhl' };
  const KOF = {}; Object.entries(EXT).forEach(([k, v]) => v.split(' ').forEach((x) => { KOF[x] = k; }));
  const PG = '<path d="M5 3h10l4 4v14H5z"/><path d="M15 3v4h4"/>';
  const GL = { folder: '<path d="M3 6h6l2 2h10v11H3z"/>', video: PG + '<path d="M9.5 11v6l5-3z"/>', audio: PG + '<path d="M9 17v-3M12 17v-6M15 17v-4"/>', image: PG + '<path d="M7 19l3-4 2 2 2-3 3 5z"/>', doc: PG + '<path d="M8 12h8M8 15h8M8 18h5"/>', file: PG };
  const IK = { video: 'video', raw: 'video', audio: 'audio', image: 'image', doc: 'doc', document: 'doc', project: 'doc', folder: 'folder', archive: 'file', other: 'file' };      /* the server's type classes -> our glyphs */
  const iconKind = (x) => { const k = x.icon && (x.icon.kind || x.icon); return typeof k === 'string' && IK[k] ? IK[k] : ''; };
  const kindKey = (x) => (x.is_dir || x.folder) ? 'folder' : iconKind(x) || KOF[String(x.name || '').split('.').pop().toLowerCase()] || 'file';
  const KIND_WORD = { folder: 'Folder', video: 'Video', audio: 'Sound', image: 'Picture', doc: 'Document', file: 'File' };
  const ico = (k) => `<svg class="dx-ic ${k}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true">${GL[k] || GL.file}</svg>`;
  const dur = (s) => { if (s == null || s === '') return ''; s = Math.round(+s); const h = (s / 3600) | 0, m = ((s % 3600) / 60) | 0, x = s % 60, p = (v) => String(v).padStart(2, '0'); return h ? `${h}:${p(m)}:${p(x)}` : `${m}:${p(x)}`; };
  /* a row's media facts: x.facts = {codec, duration, width, height, resolution, res_label, fps, audio, timecode} (only for files DIT+ offloaded, or after a probe); a flat row is read the same way */
  const F = (x) => x.facts || (x.codec || x.duration != null || x.width ? x : {});
  const res = (x) => { const f = F(x); const r = f.resolution || (f.width && f.height ? f.width + 'x' + f.height : ''); return r ? String(r).replace('x', '×') : ''; };
  const fps = (x) => F(x).fps ? (+F(x).fps).toFixed(2).replace(/\.?0+$/, '') + ' fps' : '';
  const audio = (x) => { const a = F(x).audio; return !a ? '' : typeof a === 'string' ? a : [a.codec, a.channels ? a.channels + ' ch' : '', a.sample_rate ? (a.sample_rate / 1000) + ' kHz' : ''].filter(Boolean).join(' · '); };
  const facts = (x) => { const f = F(x); return [f.codec, f.duration != null && f.duration !== '' ? dur(f.duration) : '', res(x)].filter(Boolean); };
  const thumbOf = (x) => (typeof x.thumb === 'string' && x.thumb) || x.thumb_url || '';
  const typeImg = (x) => x.icon && x.icon.url ? x.icon.url : '';                          /* the macOS icon of the file type, when the server can ask for it */
  const picOf = (x, k) => { const t = thumbOf(x), u = typeImg(x); return t ? `<img class="dx-th" alt="" loading="lazy" src="${esc(t)}">` : u && k !== 'folder' ? `<img class="dx-ti" alt="" loading="lazy" src="${esc(u)}">` : ico(k); };

  /* ---------- data ---------- */
  async function get(path) { const r = await fetch('/api' + path); if (!r.ok) { const j = await r.json().catch(() => ({})); const e = new Error(j.error || r.statusText); e.status = r.status; throw e; } return r.json(); }
  async function post(path, body) {
    const r = await fetch('/api' + path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });
    const j = await r.json().catch(() => ({}));
    try { if (window.DITInstant && DITInstant.cache) for (const k of [...DITInstant.cache.keys()]) if (/^\/(index\/|drives\/known)/.test(k)) DITInstant.cache.delete(k); } catch (e) {}      /* this POST goes round api(): forget the remembered drive lists (instant.js) so the next draw (Removed after Undo) never shows the old ones */
    if (r.status === 403) { S.ro = true; const b = $('#rob'); if (b) b.hidden = false; }
    if (!r.ok) { const e = new Error(j.error || r.statusText); e.status = r.status; throw e; }
    return j;
  }
  const knownOf = (d) => (DX.known || []).find((k) => k.drive_key === d.key || k.drive_key === d.uuid || k.drive_key === d.serial);
  function kindOf(d) {                                         /* a remembered backup drive reads "backup drive", never "unknown" */
    const k = d.kind_label || d.kind || '', kn = knownOf(d);
    if ((!k || k === 'unknown') && ((d.role || (kn && kn.role)) === 'target')) return 'backup drive';
    return k || 'unknown';
  }
  const projOf = (d) => d.project || (S.st && S.st.project && S.st.project.name) || '';
  const arcs = (key) => DX.arch[key] || [];

  async function loadCards() {
    const qs = new URLSearchParams({ show: DX.show }); if (DX.kind) qs.set('kind', DX.kind); if (/^\d+$/.test(DX.away)) qs.set('away_days', DX.away);
    const j = await get('/index/drives?' + qs);
    DX.cards = j.drives || [];
    const shown = new Set(DX.cards.map((d) => d.key)); DX.sel = new Set([...DX.sel].filter((k) => shown.has(k)));
    paintCards();
  }
  async function loadArchives() {
    let live = DX.cards; if (DX.show !== 'live' || DX.kind || DX.away) { try { live = (await get('/index/drives?show=live')).drives || []; } catch (e) { live = DX.cards; } }      /* the Archived indexes section does not depend on the filters above it */
    DX.live = live;
    if (DX.archOff) { DX.arch = {}; DX.archOk = false; paintArchives(); paintCards(); return; }
    const one = async (d) => { try { const a = await get('/index/' + encodeURIComponent(d.key) + '/archives'); return [d.key, Array.isArray(a) ? a : a.archives || []]; } catch (e) { if (e.status === 404 || e.status === 405) DX.archOff = true; return [d.key, null]; } };
    const rows = live.length ? [await one(live[0])] : [];                    /* ask one drive first: an older server has no such route, and then it is asked once, not once per drive */
    if (!DX.archOff) rows.push(...await Promise.all(live.slice(1).map(one)));
    DX.arch = {}; rows.forEach(([k, a]) => { if (a) DX.arch[k] = a; });
    DX.archOk = rows.some(([, a]) => a); paintArchives(); paintCards();
  }
  async function loadAll() {
    await loadCards();
    await Promise.all([
      (async () => { try { DX.known = null; if (window.DITDrives && DITDrives.mountKnown) { await DITDrives.mountKnown(); DX.known = DITDrives.known(); } } catch (e) { /* older server */ } paintBackup(); paintCards(); })(),
      loadArchives(), loadProject(), loadPeer(),
    ]);
    if (window.DITFormat) DITFormat.refreshDu();                      /* FORMAT: not awaited (the first answer probes the disks and takes seconds) */
  }
  async function loadProject() { try { const p = S.st && S.st.project; DX.proj = p ? await get('/project/' + p.id) : null; } catch (e) { DX.proj = null; } paintBackup(); }

  /* The role of the drive, changeable right on its card (the full-width .dx-one slot of the button grid): Card / Backup / Ignore / Off limits, plugged in or not, any time.
     The row comes from DITDrives (GET /api/drives/all, matched by volume UUID); a card with no remembered row shows the same buttons disabled, so every card keeps one height. */
  const RLAB = [['card', 'Card'], ['target', 'Backup'], ['ignore', 'Ignore'], ['off_limits', 'Off limits']];
  const R2API = { backup: 'target', card: 'card', ignore: 'ignore', off_limits: 'off_limits' };
  function roleGroup(d) {
    if (!(window.DITDrives && DITDrives.rowFor)) return '';                              /* an older drives.js: no role buttons */
    const rr = DITDrives.rowFor(d), cur = rr ? R2API[rr.role] : '', can = !!rr && rr.can_change_role !== false && !S.ro;
    return `<div class="dx-one dx-role" role="group" aria-label="Role of ${esc(d.name)}"><span class="dx-rl" aria-hidden="true">Role</span>${RLAB.map(([r, w]) => {
      const off = !can || (r === 'card' && rr && rr.card_allowed === false);
      return `<button type="button" class="btn${cur === r ? ' pri' : ''}" data-dx="role" data-key="${esc(d.key)}" data-dkey="${esc(rr ? rr.key : '')}" data-role="${r}" data-cur="${esc(cur)}" data-name="${esc(d.name)}" aria-pressed="${cur === r}" ${off ? 'disabled' : ''}${!rr ? ' title="Not remembered yet: plug it in once to give it a role"' : (r === 'card' && rr.card_allowed === false ? ` title="${esc(rr.card_blocked_why || 'This drive can never be a camera card.')}"` : '')}>${w}</button>`;
    }).join('')}</div>`;
  }
  /* Mount a connected-but-not-mounted drive at the moment HE chooses it: Backup role chosen on its tile, Browse / the file browser opened on it, or its Mount button.
     Never on connect, never for Off limits / Ignore / card drives (the server refuses those too). Says what it does; a failure says why. */
  const mounting = new Set();
  async function mountOnSelect(key) {
    const d = (DX.cards || []).find((x) => x.key === key); if (!d || d.attached || S.ro || mounting.has(key)) return;
    const rr = window.DITDrives && DITDrives.rowFor ? DITDrives.rowFor(d) : null;
    if (!rr || rr.state !== 'unmounted' || !rr.mountable || rr.role !== 'backup') return;
    mounting.add(key); toast('Mounting ' + d.name + '…', 4000);
    try { const r = await post('/drive/mount', { key: rr.key }); toast((r && r.text) || (d.name + ' is mounted.')); }
    catch (er) { toast(er.message, 7000); }
    mounting.delete(key);
    for (const ms of [900, 2200, 5000]) setTimeout(() => { syncRole().catch(() => {}); }, ms);
  }
  async function setCardRole(b) {
    const key = b.dataset.dkey, role = b.dataset.role, nm = b.dataset.name;
    const go = async (flag) => {
      const revert = (window.DITDrives && DITDrives.optimisticRole) ? DITDrives.optimisticRole(key, role) : null;      /* paints the clicked button at once, in both role UIs; the card stays where it is */
      try { await api('/drives/' + encodeURIComponent(key) + '/choose', flag ? { role, [flag]: true } : { role }); }
      catch (er) { if (revert) revert(); throw er; }                                        /* a refusal puts the old paint back, the caller shows the reason */
      await syncRole();
      if (role === 'target') mountOnSelect(b.dataset.key);                              /* Backup chosen on a connected-but-not-mounted drive: mount it */
    };
    if (b.dataset.cur === 'off_limits') {                                                /* leaving Off limits: ONE plain warning with the button for his second step */
      return askMsg(nm + ' is set to Off limits so the app never reads it. Changing this lets the app read it.', 'Change it anyway', () => go(role === 'target' ? 'confirm_leave_off_limits' : ''), 'Saved: ' + role);
    }
    try { await go(''); toast('Saved'); }
    catch (er) { if (er.confirm) askMsg(er.message, er.confirmLabel || 'Do it anyway', () => go(er.confirm), 'Saved'); else toast(er.message, 6000); }      /* the message shows once; a refusal he can overrule has its button */
  }

  /* After a saved role: re-read the remembered list and the cards WITHOUT blanking either (the old loadAll cleared the list first, so the card re-rendered with no row and lost its buttons). */
  async function syncRole() {
    try { if (window.DITDrives && DITDrives.refreshKnown) { await DITDrives.refreshKnown(); DX.known = DITDrives.known(); } } catch (e) { /* keep what is painted */ }
    try { await loadCards(); } catch (e) { paintCards(); }
    paintBackup();
  }
  function applyOptimistic(dkey, apiRole) {
    const bs = $$(`#dx-grid button[data-dx="role"][data-dkey="${CSS.escape(dkey)}"]`); if (!bs.length) return null;
    const prev = bs.map((b) => [b.classList.contains('pri'), b.getAttribute('aria-pressed'), b.dataset.cur || '']);
    bs.forEach((b) => { const on = b.dataset.role === apiRole; b.classList.toggle('pri', on); b.setAttribute('aria-pressed', String(on)); b.dataset.cur = apiRole; });
    DX.sig = '';                                                                          /* the next paint compares against real markup, not this paint */
    return () => { $$(`#dx-grid button[data-dx="role"][data-dkey="${CSS.escape(dkey)}"]`).forEach((b, i) => { const p = prev[i]; if (!p) return; b.classList.toggle('pri', p[0]); b.setAttribute('aria-pressed', p[1]); b.dataset.cur = p[2]; }); };
  }

  /* ---------- the drive cards ---------- */
  function cardHtml(d) {
    const key = esc(d.key), rm = !S.ro && !d.removed, kind = kindOf(d), l = d.last, nA = arcs(d.key).length;
    /* 2026-11-11: the role is shown ONCE, by the Role control; the old role tag repeated it, so it is screen-reader-only now (the kind is still said to assistive tech). */
    const chip = d.removed ? '<span class="chip">removed</span>' : `<span class="dx-kind sr">${esc(kind)}</span>`;
    const rr = window.DITDrives && DITDrives.rowFor ? DITDrives.rowFor(d) : null;
    const unm = !d.attached && !!rr && rr.state === 'unmounted';                      /* connected, not mounted: the disk is there, macOS has not mounted the volume */
    const mnt = unm && rr.mountable && !S.ro ? `<button type="button" class="btn dx-mnt" data-dx="mount" data-key="${key}" data-dkey="${esc(rr.key)}" data-name="${esc(d.name)}" title="Mount ${esc(d.name)} so DIT+ can use it (macOS mounts it; nothing on the drive is changed)">Mount</button>` : '';
    const st2 = `<span class="dx-pl"><i class="dot"${d.attached ? ' data-on="1"' : unm ? ' data-mid="1"' : ''} aria-hidden="true"></i>${d.attached ? 'Plugged in' : unm ? 'Connected, not mounted' : 'Not plugged in' + (d.days_away ? ' · ' + days(d.days_away) : '')}</span>${mnt}`;
    const whyRe = S.ro ? 'This page is read-only from here' : d.running ? 'Indexing is already running on this drive' : unm ? 'Mount the drive to re-index it' : !d.attached ? 'Plug the drive in to re-index it' : '';
    const last = d.removed ? `Removed ${esc(when(d.removed_at, 1))}. Nothing on the drive was touched.` : l ? `Last indexed ${esc(when(l.finished, 1))}. ${esc(cap(changes(l)))}.` : 'Not indexed yet.';
    const meta = [files(d.files) + ' in the list', d.capacity ? fb(d.capacity) + ' drive' : '', nA ? nA + (nA === 1 ? ' archive' : ' archives') : ''].filter(Boolean).join(' · ');
    const act = d.removed ? (S.ro ? '' : `<button type="button" class="btn pri dx-one" data-dx="restore" data-key="${key}">Restore</button>`)
      : `${roleGroup(d)}<button type="button" class="btn" data-dx="browse" data-key="${key}">Browse</button><button type="button" class="btn" data-dx="history" data-key="${key}">History</button><button type="button" class="btn" data-dx="reindex" data-key="${key}" aria-haspopup="dialog" aria-expanded="false" ${d.attached && !S.ro && !d.running ? '' : 'disabled'} ${whyRe ? `title="${esc(whyRe)}"` : ''}>${d.last ? 'Re-index' : 'Index'}</button><button type="button" class="btn dng" data-dx="remove" data-key="${key}" ${S.ro ? 'disabled title="This page is read-only from here"' : `title="Remove ${esc(d.name)} from the index (nothing on the drive is touched)"`} aria-label="Remove ${esc(d.name)} from the index">Remove</button>`;
    const pl = d.removed ? '<span class="dx-pl">Not in the index</span>' : st2;
    return `<article class="dc dr dx-card" data-key="${key}"><div class="dm"><h3><span class="dx-nm" title="${esc(d.name)}">${esc(d.name)}</span>${window.DITFormat ? DITFormat.menuBtn(d) : ''}${rm ? `<label class="ixl dx-tick"><input type="checkbox" class="dxc" data-key="${key}" aria-label="Select ${esc(d.name)}"${DX.sel.has(d.key) ? ' checked' : ''}></label>` : ''}<span class="dr-chips">${chip}</span></h3></div>
      <div class="ds"><div class="dx-st">${pl}</div><div class="dx-fa">${esc(meta)}</div><div class="dx-la">${last}</div>
      <span class="dx-run${d.running ? ' on' : ''}" ${d.running ? `role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-label="Indexing ${esc(d.name)}"` : 'aria-hidden="true"'}><i></i></span></div>
      <div class="foot dx-act">${act}</div></article>`;
  }
  function paintCards() {
    const g = $('#dx-grid'); if (!g) return;
    const html = DX.cards.map(cardHtml).join('') || `<div class="muted dx-empty">${DX.show === 'removed' ? 'Nothing removed.' : DX.kind || DX.away ? 'No drive or card matches these filters.' : 'Drives and cards appear here when plugged in.'}</div>`;
    const sig = html + '|' + S.ro;
    if (sig !== DX.sig) {
      const a = document.activeElement, fk = a && g.contains(a) ? [a.dataset.dx, a.dataset.key, a.className] : null;
      g.innerHTML = html; DX.sig = sig;
      if (fk) { const n = fk[0] ? $(`[data-dx="${fk[0]}"][data-key="${CSS.escape(fk[1] || '')}"]`, g) : $(`.dxc[data-key="${CSS.escape(fk[1] || '')}"]`, g); if (n) n.focus({ preventScroll: true }); }
      if (DX.pop) place();
    }
    syncSel();
    clearTimeout(DX.pt); if (DX.cards.some((d) => d.running) && $('#dx-grid')) DX.pt = setTimeout(() => { if ($('#dx-grid')) loadCards().catch(() => {}); }, 2500);
  }
  function syncSel() {
    const bar = $('#dx-sel'); if (!bar) return; const n = DX.sel.size;
    $('#dx-seln').textContent = n + ' selected'; if (n) bar.setAttribute('data-on', '1'); else bar.removeAttribute('data-on');
    $$('button', bar).forEach((x) => { x.disabled = !n || (S.ro && x.dataset.dx === 'rmsel'); });
  }
  async function remove(keys) {
    if (!keys.length) return;
    let r; try { r = await post('/index/forget', { drives: keys }); } catch (e) { return toast(e.message, 6000); }
    DX.sel.clear();
    const n = r.removed.length, why = r.refused.length ? ' Not removed: ' + r.refused.map((x) => x.name + ' (' + x.reason + ')').join('; ') + '.' : '';
    if (n) undoMsg((n === 1 ? r.removed[0].name : n + ' drives and cards') + ' removed from the index. Nothing on the drive was touched.' + why, async () => { await post('/index/restore', { drives: r.removed.map((x) => x.key) }); await loadAll(); }, 'Restored', 15000);
    else toast(why.trim(), 6000);
    await loadAll();
  }

  /* ---------- the Re-index popover ---------- */
  function popHtml(d) {
    const pj = projOf(d);
    return `<h3 id="dx-pop-h">Re-index ${esc(d.name)}</h3>
      <div class="dx-steps">
        <div class="dx-step" data-step="1">
          <div class="dx-opt"><button type="button" class="btn dx-ob" data-dx="pop-refresh">Refresh index</button><p>Same project. Reads the drive again and updates its file list. History keeps what changed.</p></div>
          <div class="dx-opt"><button type="button" class="btn dx-ob" data-dx="pop-new">New project</button><p>The drive starts a new project. Today's list is kept as an archive of ${esc(pj || 'the current project')}, still browsable and searchable, then a fresh list starts.</p></div>
        </div>
        <div class="dx-step" data-step="2" inert aria-hidden="true">
          <label class="dx-pl2" for="dx-pop-p">Today's list is an archive of project</label>
          <input id="dx-pop-p" type="text" value="${esc(pj)}" autocomplete="off" spellcheck="false">
          <p class="muted small dx-pe" id="dx-pop-e" role="alert"></p>
          <div class="dx-pop-b2"><button type="button" class="btn pri" data-dx="pop-go">Start new project</button><button type="button" class="btn" data-dx="pop-back">Back</button></div>
        </div>
      </div>
      <div class="dx-pop-f"><span>Both only read the drive. Nothing on it is changed.</span><button type="button" class="btn" data-dx="pop-cancel">Cancel</button></div>`;
  }
  function openPop(btn) {
    const d = DX.cards.find((x) => x.key === btn.dataset.key); if (!d) return;
    if (DX.pop && DX.pop.key === d.key) return closePop(true);
    closePop(false);
    if (!d.last) return reindex(d, 'refresh');                   /* never indexed: nothing to archive, so no choice to make */
    const el = document.createElement('div'); el.id = 'dx-pop'; el.className = 'dx-pop'; el.setAttribute('role', 'dialog'); el.setAttribute('aria-labelledby', 'dx-pop-h'); el.setAttribute('aria-modal', 'true');
    el.innerHTML = popHtml(d); document.body.appendChild(el);
    const sc = document.createElement('div'); sc.className = 'dx-scrim'; sc.id = 'dx-pop-sc'; document.body.appendChild(sc);
    DX.pop = { key: d.key, el, sc, opener: btn, step: 1 }; btn.setAttribute('aria-expanded', 'true'); place();
    requestAnimationFrame(() => { el.classList.add('on'); sc.classList.add('on'); const f = $('[data-dx="pop-refresh"]', el); if (f) f.focus({ preventScroll: true }); });
  }
  function place() {
    const p = DX.pop; if (!p) return;
    const btn = $(`[data-dx="reindex"][data-key="${CSS.escape(p.key)}"]`); if (btn) p.opener = btn;
    /* the popup is centered at the shared size by CSS; only the opener reference is refreshed */
  }
  function closePop(focus) {
    const p = DX.pop; if (!p) return; DX.pop = null;
    p.el.remove(); p.sc.remove(); if (p.opener) { p.opener.setAttribute('aria-expanded', 'false'); if (focus && document.contains(p.opener)) p.opener.focus({ preventScroll: true }); }
  }
  function step(n) {
    const p = DX.pop; if (!p) return; p.step = n;
    $$('.dx-step', p.el).forEach((s) => { const on = +s.dataset.step === n; s.inert = !on; s.setAttribute('aria-hidden', String(!on)); });
    const f = n === 2 ? $('#dx-pop-p', p.el) : $('[data-dx="pop-new"]', p.el); if (f) f.focus({ preventScroll: true });
  }
  async function reindex(d, mode, project) {
    try {
      try { await post('/index/' + encodeURIComponent(d.key) + '/reindex', { mode, project }); }
      catch (e) { if (e.status !== 404 && e.status !== 405) throw e; if (mode !== 'refresh') throw new Error('Starting a new project needs the updated server.'); await post('/index/reindex', { drive: d.key }); }
      toast(mode === 'new_project' ? `${d.name}: today's list is kept as an archive of ${project}. A fresh list is being made.` : d.name + ' is being indexed again.', 5000);
    } catch (e) { toast(e.message, 6000); }
    await loadAll();
  }

  /* ---------- the drive drawer (ui/drawer.css family): Files · History · Archives. Two levels in Files: the list, then one file's detail with "← Files" ---------- */
  const OPEN = { 'dx-dr': 0, 'dx-sd': 0 };
  function mkDrawer(id, closeAct, inner) {
    let r = document.getElementById(id); if (r) return r;
    r = document.createElement('div'); r.id = id; r.className = 'dwr'; r.hidden = true;
    r.innerHTML = `<div class="dw-scrim" data-dx="${closeAct}"></div><aside class="dw-panel" role="dialog" aria-modal="true" aria-labelledby="${id}-h">${inner}</aside>`;
    document.body.appendChild(r); return r;
  }
  function showDrawer(r) { r.hidden = false; document.body.classList.add('dx-open'); requestAnimationFrame(() => r.classList.add('on')); }
  function hideDrawer(r) { r.classList.remove('on'); setTimeout(() => { if (!r.classList.contains('on')) { r.hidden = true; if (!$('.dwr.on')) document.body.classList.remove('dx-open'); } }, 280); }
  function drawer() {
    return mkDrawer('dx-dr', 'dclose', `<header class="dw-head"><h2 id="dx-dr-h"></h2><button type="button" class="dw-x" data-dx="dclose" aria-label="Close">&times;</button></header>
      <div class="dw-tabs"><div class="subnav dw-tabrow" role="tablist" aria-label="Drive"><button type="button" role="tab" data-dx="dtab" data-tab="files">Files</button><button type="button" role="tab" data-dx="dtab" data-tab="history">History</button><button type="button" role="tab" data-dx="dtab" data-tab="archives">Archives</button></div></div>
      <div class="dw-body" id="dx-body">
        <section class="dx-pane" data-pane="files"><div id="dx-l1"><div class="dx-ban" id="dx-ban" role="status"></div><div class="dx-ff"><input id="dx-ff" type="search" placeholder="Find in this list" aria-label="Find in this list" autocomplete="off"></div><div class="dx-cr" id="dx-cr"></div><div class="dx-list" id="dx-list"></div></div><div id="dx-det" class="dx-l2" aria-live="polite" hidden></div></section>
        <section class="dx-pane" data-pane="history" hidden><div class="dx-list dx-hist" id="dx-hist"></div></section>
        <section class="dx-pane" data-pane="archives" hidden><div class="dx-list dx-arl" id="dx-arl"></div></section>
      </div>`);
  }
  function openDrawer(key, tab, opener, arch, path) {
    closePop(false); closeSel(false);
    const d = DX.cards.find((x) => x.key === key); if (!d) return;
    const was = DX.dr; DX.dr = { key, tab: tab || 'files', path: path || '', arch: arch || null, sel: null, lvl: 1, scroll: 0, q: '', items: null, opener: (was && was.opener) || opener || document.activeElement, seq: 0 };
    const r = drawer(); $('#dx-dr-h').textContent = d.name; $('#dx-ff').value = ''; showDrawer(r);
    paintDrawer(); const t = $(`[data-tab="${DX.dr.tab}"]`, r); if (t) t.focus({ preventScroll: true });
  }
  function closeDrawer() {
    const r = $('#dx-dr'); if (!r || r.hidden || !DX.dr) return; const o = DX.dr.opener; DX.dr = null; hideDrawer(r);
    if (o && document.contains(o)) o.focus({ preventScroll: true });
  }
  function level(l2) {                                             /* Files has two levels in ONE scroll area; the list's scroll position is kept */
    const D = DX.dr; if (!D) return; const body = $('#dx-body'), two = !!l2 && D.sel != null;
    if (two && D.lvl !== 2) D.scroll = body.scrollTop;
    D.lvl = two ? 2 : 1; $('#dx-l1').hidden = two; $('#dx-det').hidden = !two;
    if (two) { paintDetail(); body.scrollTop = 0; const b = $('[data-dx="back"]'); if (b) b.focus({ preventScroll: true }); }
    else { body.scrollTop = D.scroll || 0; const p = D.sel != null && $(`#dx-list [data-i="${D.sel}"]`); if (p) p.focus({ preventScroll: true }); }
  }
  function paintDrawer() {
    const D = DX.dr; if (!D) return; const r = drawer();
    $$('[data-dx="dtab"]', r).forEach((b) => { const on = b.dataset.tab === D.tab; b.setAttribute('aria-selected', String(on)); b.tabIndex = on ? 0 : -1; if (b.dataset.tab === 'archives') b.textContent = 'Archives' + (arcs(D.key).length ? ' (' + arcs(D.key).length + ')' : ''); });
    $$('.dx-pane', r).forEach((p) => { p.hidden = p.dataset.pane !== D.tab; });
    $('#dx-body').scrollTop = 0; D.lvl = 1; D.scroll = 0; $('#dx-l1').hidden = false; $('#dx-det').hidden = true;
    if (D.tab === 'files') loadFiles(); else if (D.tab === 'history') loadHistory(); else paintArl();
  }

  /* ---------- the selection drawer: Remove... ---------- */
  function sdrawer() {
    return mkDrawer('dx-sd', 'sclose', `<header class="dw-head"><h2 id="dx-sd-h"></h2><button type="button" class="dw-x" data-dx="sclose" aria-label="Close">&times;</button></header>
      <div class="dw-body"><p class="dx-sx">Removes these drives' saved lists from DIT+. Nothing on the drives is changed.</p><div id="dx-sl"></div></div>
      <footer class="dw-foot"><button type="button" class="btn pri" data-dx="rmgo"></button><button type="button" class="btn" data-dx="sclose">Cancel</button></footer>`);
  }
  function openSel(opener) {
    const rows = [...DX.sel].map((k) => DX.cards.find((c) => c.key === k)).filter(Boolean); if (!rows.length) return;
    closePop(false); closeDrawer(); const r = sdrawer(), n = rows.length;
    DX.sd = { keys: rows.map((c) => c.key), opener };
    $('#dx-sd-h').textContent = 'Remove ' + n + (n === 1 ? ' drive' : ' drives');
    $('[data-dx="rmgo"]', r).textContent = 'Remove ' + n + (n === 1 ? ' drive' : ' drives');
    $('#dx-sl').innerHTML = rows.map((c) => `<div class="dx-slr"><b class="dx-nmc" title="${esc(c.name)}">${mc(c.name)}</b><span class="chip dx-kind">${esc(kindOf(c))}</span><span class="dx-sz">${files(c.files)}</span></div>`).join('');
    showDrawer(r); const g = $('[data-dx="rmgo"]', r); if (g) g.focus({ preventScroll: true });
  }
  function closeSel(focus) {
    const r = $('#dx-sd'); if (!r || r.hidden || !DX.sd) return; const o = DX.sd.opener; DX.sd = null; hideDrawer(r);
    if (focus && o && document.contains(o)) o.focus({ preventScroll: true });
  }
  const dayOnly = (t) => { const d = pd(t); return d ? d.toLocaleDateString('en-US', DT) : ''; };
  function banner() {                                                              /* compact chips, left on the 24 px edge; equal space above and below */
    const D = DX.dr, d = DX.cards.find((x) => x.key === D.key) || {}, a = D.arch && arcs(D.key).find((x) => String(x.id) === String(D.arch));
    if (a) return `<span class="dx-bchip" title="Read only: this list is kept, it is no longer on the drive."><b>Archive</b> · ${esc(a.project || a.label)} · as it was on ${esc(dayOnly(a.to))}</span><button type="button" class="btn" data-dx="live" data-key="${esc(D.key)}">Back to the current list</button>`;
    return `<span class="dx-bchip"><b>Current list</b> · ${d.last ? 'indexed ' + esc(when(d.last.finished, 1)) : 'not indexed yet'}${d.attached ? '' : ' · drive not plugged in'}</span>`;
  }
  async function loadFiles() {
    const D = DX.dr; if (!D) return; const my = ++D.seq, ban = $('#dx-ban'), list = $('#dx-list'), q = $('#dx-ff').value.trim();
    ban.innerHTML = banner();
    try {
      let rows;
      if (q) {
        const p = new URLSearchParams({ q, drive: D.key }); if (D.arch) p.set('archive', D.arch);
        const j = await get('/index/search?' + p); rows = (j.results || []).filter((x) => !x.drive_key || x.drive_key === D.key).map((x) => ({ name: String(x.path || '').split('/').pop(), path: x.path, size: x.size, mtime: x.mtime, __f: 1, ...x }));
        D.items = rows; D.folders = []; $('#dx-cr').innerHTML = `<b>${N(rows.length)}</b> ${rows.length === 1 ? 'match' : 'matches'} for “${esc(q)}”`;
      } else {
        const p = new URLSearchParams({ drive: D.key, path: D.path }); if (D.arch) p.set('archive', D.arch);
        const j = await get('/index/browse?' + p);
        D.folders = j.folders || []; D.items = (j.files || []).map((x) => ({ ...x, path: (D.path ? D.path + '/' : '') + x.name, __f: 1 }));
        const parts = D.path ? D.path.split('/') : [];
        $('#dx-cr').innerHTML = `<button type="button" class="dx-cb" data-dx="enter" data-path="">${esc((DX.cards.find((x) => x.key === D.key) || {}).name || 'Drive')}</button>` + parts.map((s, i) => `<span aria-hidden="true">/</span><button type="button" class="dx-cb" data-dx="enter" data-path="${esc(parts.slice(0, i + 1).join('/'))}">${esc(s)}</button>`).join('');
      }
      if (my !== D.seq) return;
      const dirs = (D.folders || []).map((f) => `<button type="button" class="dx-row dir" data-dx="enter" data-path="${esc((D.path ? D.path + '/' : '') + f.name)}">${ico('folder')}<span class="dx-rn"><b class="dx-nmc" title="${esc(f.name)}">${mc(f.name)}</b><small>${files(f.files)} · ${fb(f.bytes)}</small></span><span class="dx-sz"></span></button>`).join('');
      const fl = D.items.map((x, i) => { const k = kindKey(x), f = facts(x); return `<button type="button" class="dx-row${D.sel === i ? ' sel' : ''}" data-dx="pick" data-i="${i}" aria-pressed="${D.sel === i}">${picOf(x, k)}<span class="dx-rn"><b class="dx-nmc" title="${esc(x.name)}">${mc(x.name)}</b><small>${esc(q ? x.path : f.length ? f.join(' · ') : KIND_WORD[k])}</small></span><span class="dx-sz">${x.size != null ? fb(x.size) : ''}</span></button>`; }).join('');
      list.innerHTML = dirs + fl || `<p class="muted dx-none">${q ? 'Nothing matches in this list.' : 'This folder is empty.'}</p>`;
      paintDetail();
    } catch (e) { if (my === D.seq) list.innerHTML = `<p class="note bad dx-none">The list did not load. <span class="muted">${esc(e.message)}</span></p>`; }
  }
  function whereNow(x, d, a) {                                                    /* the server's where_now = {state, text, locations}; a plain string or nothing falls back to our own words */
    const w = x.where_now, t = w && (typeof w === 'string' ? w : w.text);
    const s = t ? String(t).replace(/\.?\s*$/, '.') : (a || x.archived) ? `Only in the archived list${a && a.project ? ' of ' + a.project : ''}. Not on ${d.name} any more.` : `On ${d.name}, ${d.attached ? 'plugged in' : 'not plugged in'}.`;
    return s;
  }
  async function probe() {                                                         /* reads ONE file on a plugged-in drive, read only (the server refuses protected drives) */
    const D = DX.dr, x = D && D.sel != null && D.items ? D.items[D.sel] : null; if (!x) return;
    x.probing = true; paintDetail();
    try {
      const p = new URLSearchParams({ drive: D.key, path: x.path, probe: '1' }); if (D.arch) p.set('archive', D.arch);
      const r = await get('/index/file?' + p); x.facts = r.facts || x.facts; x.probeErr = r.probe && r.probe.error ? r.probe.error : '';
    } catch (e) { x.probeErr = e.message; }
    x.probing = false; x.probed = true; if (DX.dr === D) paintDetail();
  }
  function paintDetail() {
    const D = DX.dr, h = $('#dx-det'); if (!D || !h) return;
    const x = D.sel != null && D.items ? D.items[D.sel] : null;
    if (!x) { h.innerHTML = ''; return; }
    const d = DX.cards.find((c) => c.key === D.key) || {}, a = D.arch && arcs(D.key).find((c) => String(c.id) === String(D.arch)), k = kindKey(x);
    const f = F(x), lab = f.res_label && res(x) ? res(x) + ' (' + f.res_label + ')' : res(x);
    const kv = [['Kind', KIND_WORD[k]], ['Size', x.size != null ? fb(x.size) : ''], ['Changed', x.mtime ? when(x.mtime, 1) : ''], ['Codec', f.codec], ['Length', f.duration != null && f.duration !== '' ? dur(f.duration) : ''], ['Picture size', lab], ['Frame rate', fps(x)], ['Sound', audio(x)], ['Timecode', f.timecode]].filter((r) => r[1]);
    const can = d.attached && !x.archived && !f.codec && f.duration == null && ['video', 'audio', 'image'].includes(k) && !x.probed;
    const note = x.probeErr ? `Could not read it: ${x.probeErr}` : !kv.some((r) => r[0] === 'Codec') && ['video', 'audio', 'image'].includes(k) && !can ? (d.attached ? 'No details for this file.' : 'No details are saved for this file. Plug the drive in to read them.') : '';
    const t = thumbOf(x), big = t ? `<img alt="" src="${esc(t)}">` : ico(k);
    h.innerHTML = `<div class="dx-bk2"><button type="button" class="btn" data-dx="back">&larr; Files</button></div><div class="dx-l2in"><div class="dx-big">${big}</div><h3 class="dx-title">${esc(x.name)}</h3>
      <dl class="dx-kv">${kv.map((r) => `<dt>${esc(r[0])}</dt><dd>${esc(r[1])}</dd>`).join('')}</dl>
      ${can ? `<p class="dx-pb"><button type="button" class="btn" data-dx="probe" ${x.probing ? 'disabled' : ''}>${x.probing ? 'Reading…' : 'Read details from the drive'}</button><span class="muted small">Reads this one file. Nothing is changed.</span></p>` : note ? `<p class="muted small dx-pb">${esc(note)}</p>` : ''}
      <div class="dx-wn"><b>Where is it now</b><p>${esc(whereNow(x, d, a))}</p>${x.archived && x.note ? `<p class="muted small">${esc(x.note)}.</p>` : ''}</div></div>`;
  }
  async function loadHistory() {
    const D = DX.dr, h = $('#dx-hist'); if (!D) return; h.innerHTML = '<p class="muted dx-none">Loading…</p>';
    try {
      const j = await get('/index/snapshots?drive=' + encodeURIComponent(D.key)); if (!DX.dr || DX.dr.tab !== 'history') return;
      h.innerHTML = (j.snapshots || []).map((s) => `<div class="dx-hr"><b>${esc(when(s.finished, 1))}</b><span class="chip${s.complete ? ' ok' : ' warn'}">${s.complete ? 'Finished' : 'Stopped early'}</span><span class="muted">${files(s.files)} · ${esc(cap(changes(s)))}${s.complete ? '' : '. The earlier list was kept'}.</span></div>`).join('') || '<p class="muted dx-none">No history yet. It starts with the first index.</p>';
    } catch (e) { h.innerHTML = `<p class="note bad dx-none">History did not load. <span class="muted">${esc(e.message)}</span></p>`; }
  }
  function paintArl() {
    const D = DX.dr, h = $('#dx-arl'); if (!D) return; const a = arcs(D.key);
    h.innerHTML = a.map((x) => `<div class="dx-ar"><div><b>${esc(x.project || x.label)}</b><span class="muted small">As it was ${esc(span(x.from, x.to))} · ${files(x.files)}${x.bytes ? ' · ' + fb(x.bytes) : ''}</span></div><button type="button" class="btn" data-dx="arch-open" data-key="${esc(D.key)}" data-id="${esc(x.id)}">Browse</button></div>`).join('') || '<p class="muted dx-none">No archived indexes yet. When you choose <b>New project</b> in Re-index, today\'s list is kept here.</p>';
  }

  /* ---------- the other sections ---------- */
  function paintArchives() {
    const h = $('#dx-arch'); if (!h) return;
    const rows = (DX.live || DX.cards).flatMap((d) => arcs(d.key).map((a) => ({ d, a })));
    h.innerHTML = rows.length ? rows.map(({ d, a }) => `<div class="dx-ar"><div><b>${esc(d.name)}</b> <span class="muted">${esc(a.project || a.label)}</span><span class="muted small">As it was ${esc(span(a.from, a.to))} · ${files(a.files)}${a.bytes ? ' · ' + fb(a.bytes) : ''}. Read only.</span></div><button type="button" class="btn" data-dx="arch-open" data-key="${esc(d.key)}" data-id="${esc(a.id)}">Browse</button></div>`).join('')
      : `<p class="muted">${DX.archOk ? 'No archived indexes yet. When a drive starts a new project, its old list is kept here, still browsable and searchable.' : 'Archived indexes appear here once the server supports them.'}</p>`;
  }
  function paintBackup() {
    const h = $('#dx-bk'); if (!h) return;
    const byName = new Map();
    (DX.known || []).filter((k) => k.role === 'target').forEach((k) => byName.set(k.name, { name: k.name, meta: [k.size != null ? fb(k.size) : '', k.fs || ''].filter(Boolean).join(' · '), attached: !!k.attached, unm: k.state === 'unmounted', copies: [] }));
    const att = new Map(((S.st && S.st.cards) || []).filter((c) => c.type === 'drive').map((c) => [c.name, c.attached]));
    ((DX.proj && DX.proj.drives) || []).forEach((p) => { const e = byName.get(p.name) || { name: p.name, meta: '', attached: !!att.get(p.name), copies: [] }; e.copies.push('Copy ' + p.role); byName.set(p.name, e); });
    const pj = S.st && S.st.project ? S.st.project.name : '';
    h.innerHTML = byName.size ? [...byName.values()].map((e) => `<div class="dx-bk"><b>${esc(e.name)}</b><span class="muted small">${esc(e.meta)}</span><span class="dx-pl"><i class="dot"${e.attached ? ' data-on="1"' : ''} aria-hidden="true"></i>${e.attached ? 'Plugged in' : e.unm ? 'Connected, not mounted' : 'Not plugged in'}</span>${e.copies.map((c) => `<span class="chip ok">${esc(c)}${pj ? ' for ' + esc(pj) : ''}</span>`).join('')}</div>`).join('') + '<p class="muted small dx-note">Offloads are copied onto these. Pick Copy A or Copy B for a project in Setup.</p>'
      : '<p class="muted">No backup drive yet. Plug a drive in and choose “Use as a backup drive” when it asks.</p>';
    h.insertAdjacentHTML('beforeend', '<div id="fm-du">' + (window.DITFormat ? DITFormat.duHtml() : '') + '</div>');      /* FORMAT: the Disk Utility row (a new drive macOS cannot write to) */
  }
  async function loadPeer() {
    const h = $('#dx-peer'); if (!h) return;
    if (!(S.st && S.st.dual)) { h.innerHTML = ''; return; }
    let px; try { px = await get('/index/peer-drives'); } catch (e) { px = { drives: [] }; }
    h.innerHTML = px.drives.length ? `<h2 class="sec">On the other Mac</h2><div class="panel dx-peer"><p class="muted small">The other Mac's lists, pulled over the link: names, sizes and dates only.</p>${px.drives.map((d) => `<div class="dx-bk"><b>${esc(d.name)}</b><span class="chip">${esc(d.kind || '')}</span><span class="muted small">${files(d.files || 0)} · last indexed ${esc(d.snap_finished ? when(d.snap_finished, 1) : 'never')}</span><span class="dx-pl"><i class="dot"${d.attached ? ' data-on="1"' : ''} aria-hidden="true"></i>${d.attached ? 'Plugged in there' : 'Not plugged in there'}</span></div>`).join('')}</div>` : '';
  }

  /* ---------- find a file ---------- */
  async function find() {
    const q = $('#dx-q').value.trim(), h = $('#dx-sr'), my = ++DX.sr;
    if (!q) { h.hidden = true; h.innerHTML = ''; return; }
    h.hidden = false;
    try {
      const p = new URLSearchParams({ q }); if (DX.inc) p.set('include_archives', '1');
      const [r, pr] = await Promise.all([get('/index/search?' + p), S.st && S.st.dual ? get('/index/peer-search?q=' + encodeURIComponent(q)).catch(() => ({ results: [] })) : { results: [] }]);
      if (my !== DX.sr) return;
      const row = (x, peer) => {
        const arch = x.archived === true || x.archive_id != null, k = kindKey({ name: String(x.path || '').split('/').pop(), icon: x.icon }), f = facts(x), nm = String(x.path || '').split('/').pop(), dir = String(x.path || '').split('/').slice(0, -1).join('/');
        const att = x.attached !== undefined ? x.attached : (DX.cards.find((c) => c.key === x.drive_key) || {}).attached;
        const tags = [peer ? esc(peer) : '', (att === false || att === 0) && !arch ? 'not plugged in' : '', arch ? (x.note || 'archived, no longer on the drive') : ''].filter(Boolean).map((t) => `<span class="chip${/archived/.test(t) ? ' warn' : ''}">${t}</span>`).join('');
        const can = !peer && x.drive_key;
        return `<${can ? 'button type="button" data-dx="found" data-key="' + esc(x.drive_key) + '" data-path="' + esc(dir) + '" data-name="' + esc(nm) + '" data-arch="' + esc(x.archive_id != null ? x.archive_id : '') + '"' : 'div'} class="dx-res">${picOf(x, k)}<span class="dx-rn"><b class="dx-nmc" title="${esc(nm)}">${mc(nm)}</b><small>${esc(x.drive)} / ${esc(dir)}${f.length ? ' · ' + esc(f.join(' · ')) : ''}</small></span><span class="dx-tg">${tags}<span class="dx-sz">${x.size != null ? fb(x.size) : ''}</span></span></${can ? 'button' : 'div'}>`;
      };
      const rows = r.results.map((x) => row(x)).concat(pr.results.map((x) => row(x, x.peer || 'other Mac')));
      h.innerHTML = rows.join('') || '<p class="muted">Nothing found in the saved lists' + (DX.inc ? '' : ' (archived indexes are skipped)') + '.</p>';
    } catch (e) { if (my === DX.sr) h.innerHTML = `<p class="note bad">The search did not run. <span class="muted">${esc(e.message)}</span></p>`; }
  }

  /* ---------- the page ---------- */
  async function viewDrives() {
    DX.sig = ''; DX.arch = {}; DX.known = null; if (window.DITDrives && DITDrives.beginVisit) DITDrives.beginVisit(); DX.dr && closeDrawer();
    const opt = (v, l, cur) => `<option value="${esc(v)}"${cur === v ? ' selected' : ''}>${esc(l)}</option>`;
    $('#main').innerHTML = `<div class="dx" id="dx-root">
      <h2 class="sec">Find a file</h2>
      <div class="dx-fd"><input id="dx-q" type="search" placeholder="Search every indexed drive and card" aria-label="Search every indexed drive and card" autocomplete="off"><label class="chk"><input type="checkbox" id="dx-inc"${DX.inc ? ' checked' : ''}> Include archived indexes</label><button type="button" class="btn" data-dx="browse-all">Browse all drives and cards</button><div id="dx-sr" class="dx-sr" aria-live="polite" hidden></div></div>
      <p class="muted small dx-hint">Searches the saved lists. The drives do not need to be plugged in.</p>
            <h2 class="sec">Drives</h2>
      <div class="row ixbar"><label class="f">Show<select id="dx-show">${opt('live', 'Active', DX.show)}${opt('removed', 'Removed', DX.show)}${opt('all', 'All', DX.show)}</select></label><label class="f">Kind<select id="dx-kind"><option value="">All kinds</option>${KINDS.map(([v, l]) => opt(v, l, DX.kind)).join('')}</select></label><label class="f">Not plugged in for more than<input id="dx-away" type="number" min="0" max="3650" placeholder="days" value="${esc(DX.away)}" size="5"></label>${S.ro ? '' : '<button type="button" class="btn" data-dx="selall">Select all shown</button><span class="dx-sel" id="dx-sel"><b id="dx-seln">0 selected</b><button type="button" class="btn dng" data-dx="rmsel" disabled>Remove…</button><button type="button" class="btn" data-dx="selclear" disabled>Clear</button></span>'}</div>
      <div class="grid dx-grid" id="dx-grid"><span class="skel"></span></div>
      <h2 class="sec">Archived indexes</h2><div class="panel dx-slot" id="dx-arch"><span class="skel"></span></div>
      <h2 class="sec">Backup drives</h2><div class="panel dx-slot" id="dx-bk"><span class="skel"></span></div>
      <h2 class="sec">Remembered choices</h2><div class="panel dx-slot2" id="dv-panel"><span class="skel"></span></div>
      <div id="dx-peer"></div></div>`;
    await loadAll();
  }
  VIEWS.drives = viewDrives; VIEWS.disks = viewDrives;           /* Disks was renamed: old links (alerts, history) still land here */

  /* ---------- events ---------- */
  document.addEventListener('input', (e) => { if (e.target.id === 'dx-q') debounce(find, 250)(); if (e.target.id === 'dx-ff') debounce(() => { if (DX.dr) { DX.dr.sel = null; loadFiles(); } }, 250)(); });
  document.addEventListener('change', (e) => {
    const t = e.target; if (!t.id && !(t.classList && t.classList.contains('dxc'))) return;
    if (t.classList.contains('dxc')) { t.checked ? DX.sel.add(t.dataset.key) : DX.sel.delete(t.dataset.key); return syncSel(); }
    const back = () => { const had = document.activeElement === t; return loadCards().then(() => { if (had) { const n = document.getElementById(t.id); if (n) n.focus({ preventScroll: true }); } }); };
    if (t.id === 'dx-show') { DX.show = t.value; DX.sel.clear(); return back(); }
    if (t.id === 'dx-kind') { DX.kind = t.value; return back(); }
    if (t.id === 'dx-away') { DX.away = t.value.trim(); return back(); }
    if (t.id === 'dx-inc') { DX.inc = t.checked; keep(); return find(); }
  });
  document.addEventListener('click', async (e) => {
    const b = e.target.closest && e.target.closest('[data-dx]'); if (!b || b.disabled) return;
    const a = b.dataset.dx, key = b.dataset.key, d = DX.cards.find((x) => x.key === key);
    switch (a) {
      case 'selall': $$('.dxc').forEach((c) => { DX.sel.add(c.dataset.key); c.checked = true; }); return syncSel();
      case 'rmsel': return openSel(b);
      case 'selclear': DX.sel.clear(); $$('.dxc').forEach((c) => { c.checked = false; }); return syncSel();
      case 'rmgo': { const k = DX.sd && DX.sd.keys; closeSel(false); return k && remove(k); }
      case 'sclose': return closeSel(true);
      case 'back': return level(false);
      case 'remove': return remove([key]);
      case 'role': if (b.getAttribute('aria-pressed') === 'true' || !b.dataset.dkey) return; return setCardRole(b);
      case 'mount': {                                                                   /* his click only: diskutil mount, audit-logged on the server */
        b.disabled = true;
        try { const r = await post('/drive/mount', { key: b.dataset.dkey }); toast((r && r.text) || (b.dataset.name + ' is mounted.')); }
        catch (er) { toast(er.message, 6000); b.disabled = false; return; }
        for (const ms of [900, 2200, 5000]) setTimeout(() => { syncRole().catch(() => {}); }, ms);
        return;
      }
      case 'restore': try { await post('/index/restore', { drives: [key] }); toast('Restored'); } catch (er) { toast(er.message, 5000); } return loadAll();
      case 'browse': mountOnSelect(key); if (window.DITBrowser) return DITBrowser.open({ t: 'drive', key, opener: b }); return openDrawer(key, 'files', b);          /* the file browser (ui/browser.js); the drawer stays for History and as the fallback */
      case 'history': return openDrawer(key, 'history', b);
      case 'reindex': return openPop(b);
      case 'pop-cancel': return closePop(true);
      case 'pop-refresh': { const k = DX.pop && DX.pop.key; closePop(false); const c = DX.cards.find((x) => x.key === k); return c && reindex(c, 'refresh'); }
      case 'pop-new': return step(2);
      case 'pop-back': return step(1);
      case 'pop-go': {
        const p = DX.pop; if (!p) return; const v = $('#dx-pop-p', p.el).value.trim();
        if (!v) { $('#dx-pop-e', p.el).textContent = 'Type the project this list belongs to.'; $('#dx-pop-p', p.el).focus(); return; }
        const c = DX.cards.find((x) => x.key === p.key); closePop(false); return c && reindex(c, 'new_project', v);
      }
      case 'dclose': return closeDrawer();
      case 'dtab': if (DX.dr) { DX.dr.tab = b.dataset.tab; paintDrawer(); } return;
      case 'enter': if (DX.dr) { DX.dr.path = b.dataset.path; DX.dr.sel = null; $('#dx-ff').value = ''; loadFiles(); } return;
      case 'pick': if (DX.dr) { DX.dr.sel = +b.dataset.i; level(true); } return;
      case 'probe': return probe();
      case 'browse-all': return window.DITBrowser && DITBrowser.open({ t: 'all', opener: b });
      case 'arch-open': if (window.DITBrowser) { if (DX.dr) closeDrawer(); return DITBrowser.open({ t: 'archive', key, id: b.dataset.id, opener: b }); } return openDrawer(key, 'files', DX.dr ? null : b, b.dataset.id);
      case 'live': if (DX.dr) { DX.dr.arch = null; DX.dr.path = ''; DX.dr.sel = null; loadFiles(); } return;
      case 'found': { const sr = $('#dx-sr'); if (sr) sr.hidden = true; } if (window.DITBrowser) return DITBrowser.open({ t: b.dataset.arch ? 'archive' : 'drive', key, id: b.dataset.arch || '', path: b.dataset.path, select: b.dataset.name || '', opener: b }); return openDrawer(key, 'files', b, b.dataset.arch || null, b.dataset.path);
    }
  });
  document.addEventListener('keydown', (e) => {
    if (document.querySelector('.dlg-bg')) return;      /* a KIT dialog is on top: it owns Esc and Tab */
    if (e.key === 'Escape') {
      const sr = $('#dx-sr'); if (sr && !sr.hidden && !DX.pop && !DX.dr) { e.preventDefault(); e.stopPropagation(); sr.hidden = true; const q = $('#dx-q'); if (q) q.focus({ preventScroll: true }); return; }
      if (DX.pop) { e.preventDefault(); e.stopPropagation(); closePop(true); return; }
      if (DX.sd) { e.preventDefault(); e.stopPropagation(); closeSel(true); return; }
      if (DX.dr) { e.preventDefault(); e.stopPropagation(); closeDrawer(); return; }
    }
    if (e.key === 'Tab' && (DX.dr || DX.sd) && !DX.pop) {
      const r = $('.dwr.on'); const f = r ? $$('button:not([disabled]),input,[tabindex="0"]', r).filter((x) => x.offsetParent !== null) : []; if (f.length) {
        const i = f.indexOf(document.activeElement);
        if (e.shiftKey && i <= 0) { e.preventDefault(); f[f.length - 1].focus(); } else if (!e.shiftKey && (i === f.length - 1 || i < 0)) { e.preventDefault(); f[0].focus(); } }
    }
    if (e.key === 'Tab' && DX.pop) {
      const f = $$('button:not([disabled]),input', DX.pop.el).filter((x) => !x.closest('[inert]')); if (!f.length) return;
      const i = f.indexOf(document.activeElement);
      if (e.shiftKey && i <= 0) { e.preventDefault(); f[f.length - 1].focus(); } else if (!e.shiftKey && (i === f.length - 1 || i < 0)) { e.preventDefault(); f[0].focus(); }
    }
    if (e.key === 'Enter' && DX.pop && DX.pop.step === 2 && e.target.id === 'dx-pop-p') { e.preventDefault(); $('[data-dx="pop-go"]', DX.pop.el).click(); }
  }, true);
  document.addEventListener('mousedown', (e) => { const sr = $('#dx-sr'); if (sr && !sr.hidden && !e.target.closest('.dx-fd')) sr.hidden = true; });
  document.addEventListener('focusin', (e) => { if (e.target.id === 'dx-q' && e.target.value.trim()) find(); });
  document.addEventListener('mousedown', (e) => { if (DX.pop && !e.target.closest('#dx-pop,[data-dx="reindex"]')) closePop(false); });
  addEventListener('resize', () => { if (DX.pop) place(); });
  addEventListener('scroll', () => { if (DX.pop) place(); }, true);
  window.DITDrivesTab = { mountOnSelect, reload: loadAll, syncRole, applyOptimistic, state: DX, kindOf, paint: paintCards, util: { when, span, files, mc, ico, kindKey, KIND_WORD, KOF, F, res, fps, audio, dur, facts, thumbOf, typeImg, picOf, pd, N, cap, days, kindOf } };      /* the file browser (ui/browser.js) reuses these */
})();
