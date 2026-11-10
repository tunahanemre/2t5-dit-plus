'use strict';
/* FORMAT A BACKUP DRIVE: the Drives-tab drawer (branch feature/format-ui; the Format spec v2, sections 2, 4, 5, 6.3, 9).
   Flow: Review -> Choose -> Confirm -> countdown -> Formatting -> Done | Failed. Cancel from the countdown returns to Confirm with a reason and a FRESH token.
   Uses $, $$, esc, fb, S, toast (app.js) and DITDrivesTab (drives-tab.js). No native dialog anywhere. Look A (radius 0, no left stripe), no jumps (fixed footer, one reserved message slot).
   API: docs/FORMAT-API.md of branch feature/format (every call returns the SESSION object; norm() below turns it into what this page draws; every field is optional, a missing one hides its block):
     GET  /api/drive/format/eligible?refresh=1    -> {drives:[{drive, mount, name, format:'show'|'disabled', reason, quarantine_note}], disk_utility:[{disk, size, text}]}   (which cards get "Format...")
     POST /api/drive/format/review {drive}        -> session {session, state:'indexing'}      GET .../review?session=  (polled)  -> state ready | refused, with review, choices, ticks, refusals, token
     POST .../arm {session, token, name, fs, project, who, typed, ticks:[id]} -> {armed_id, go_after_ms, expires_ms}      POST .../run {session, armed_id}      POST .../cancel {session, reason} -> session with a FRESH token
     GET  .../status?session=  (running: polled; armed: the link heartbeat)       GET .../status (no session) -> the active one after a reload       POST /api/project/delivery {kind:'set', project_id, state, where_kind, ref, who, on_date}
   The whole feature is gated on 'drive_format_enabled' being a key of S.st.settings (the server sends it): an older server shows nothing and calls nothing. */
(() => {
  /* ---------- every sentence of the spec (section 9), in one table ---------- */
  const T = {
    warn: 'This erases everything on the drive. It cannot be undone.',
    list: 'The list of what is on this drive is saved first, as a read-only file list you can still browse and search. This saves names and sizes only. It does not save the files.',
    usedFor: 'This drive was used for:',
    usedForCard: 'This card was used for:',
    warnCard: 'This erases everything on the card. It cannot be undone.',
    reading: (n) => `Reading the drive for a fresh list… ${Number(n || 0).toLocaleString('en-US')} files so far (nothing is changed)`,
    canceled: 'Canceled. Nothing was erased.',
    canceledHidden: 'Canceled because the page was hidden. Nothing was erased.',
    canceledLink: 'Canceled because the connection dropped. Nothing was erased.',
    announce: (n) => `Formatting starts in ${n} seconds. Press Cancel to stop.`,
    running: (nm) => `Formatting ${nm}… This usually takes under a minute. Do not unplug the drive. Closing this does not stop the format.`,
    typeHint: 'Type the current name exactly, including capital letters.',
    nameBad: 'Use letters, numbers, - and _, up to 11 characters.',
    nameTaken: 'That name is already used by another drive.',
    nameProt: 'That name belongs to a protected drive.',
    duRow: 'A new drive macOS cannot write to. Initialize it in Disk Utility, then come back.',
    notSecure: 'This is not a secure erase.',
    changed: 'The drive changed while you were reviewing. Start again.',
    stale: 'Something changed while you were looking. Review again.',
    early: 'Countdown not finished.',
    archiveFailed: 'The file list could not be saved and checked, so nothing was erased. Try again.',
    fail: {
      not_started: 'Formatting did not start. Nothing was erased.',
      partway: 'Formatting stopped partway. The drive may be empty or unreadable. Do not use it as a backup until it is formatted again.',
      unknown: 'DIT+ lost track of the format. Check the drive before you use it.',
    },
  };
  /* refusal texts that never change; the ones with a name, a count or a list come from the server (or the template below) */
  const REF = {
    card_kind: 'This looks like a camera card. DIT+ never formats a card. Format it in the camera.',
    card_layout: 'This drive has camera folders on it (DCIM). DIT+ never formats a camera card. Format it in the camera.',
    card_remembered: 'This drive was used as a camera card before. DIT+ never formats a card.',
    card_media: 'This is memory-card media. DIT+ never formats a card. Format it in the camera.',
    card_sized: 'This drive is as small as a memory card, so DIT+ will not format it. Use Disk Utility if it is a backup drive.',
    kind_ignore: 'You marked this drive Ignore. Change it to Backup drive first.',
    protected_name: 'This is one of your system drives. DIT+ never formats it.', protected_uuid: 'This is one of your system drives. DIT+ never formats it.',
    sentinel: 'This is one of your system drives. DIT+ never formats it.', drive_copy: 'This is one of your system drives. DIT+ never formats it.',
    sibling_protected: 'This disk also holds a system volume. DIT+ never formats it.',
    boot_internal: 'This is an internal disk. DIT+ never formats it.',
    not_external: 'DIT+ only formats external drives.',
    image_mode: 'This is a disk image, not a drive.',
    partition_model: 'This disk has more than one partition, or free space DIT+ cannot account for. Format it in Disk Utility.',
    no_partition_map: T_DU(),
    not_mounted: 'The drive is not mounted, or it is read-only or locked. Mount it, then try again.',
    in_use_job: 'A copy is using this drive. Wait for it to finish.',
    in_use_index: 'The drive is being read for its file list. Wait for it to finish.',
    peer_using: 'The other Mac is using this drive. Eject it there first.',
    index_fresh: 'DIT+ could not read the whole drive, so it cannot show what is on it. Try again.',
    lists_missing: 'Format is off on this Mac: the list of protected drives is not loaded. Ask the person who maintains DIT+.',
    setting_off: 'Format is turned off in Settings.',
    fenced: 'This Mac is fenced. Format on the active Mac.',
    format_busy: 'Another format is in progress.',
    changed: 'The drive changed while you were reviewing. Start again.',
    archive_failed: 'The file list could not be saved and checked, so nothing was erased. Try again.',
    not_eligible: 'This drive is not a backup drive, so DIT+ will not format it.',
  };
  function T_DU() { return 'A new drive macOS cannot write to. Initialize it in Disk Utility, then come back.'; }
  const refText = (r) => {
    const c = String(r.code || ''), a = r.args || {};
    if (REF[c] && !(r.text && /^card_/.test(c))) return REF[c];      /* a card refusal's text comes from the server: it carries the next step */
    if (c === 'in_use_app') return r.text || (a.app ? `${a.app} is using this drive. Close it, then try again.` : 'Something is using this drive. Close apps that use it.');
    if (c === 'project_open') return r.text || `This drive holds copies for ${a.project || 'a project'}, which is not marked Delivered or Archived. Mark it, or finish the project, first.`;
    if (c === 'keep_two') return r.text || `${a.n != null ? a.n : 'Some'} clips would have fewer than 2 copies. Copy them to another drive first, or mark the project Delivered/Archived.`;
    if (c.indexOf('check_failed') === 0) return r.text || `DIT+ could not check ${a.what || c.split(':')[1] || 'the drive'}, so it will not format this drive. Try again, or use Disk Utility.`;
    return r.text || 'DIT+ will not format this drive.';
  };
  const FS = [
    { id: 'JHFS+', label: 'HFS+ Journaled', note: 'Mac OS Extended (Journaled). Mac only. Recommended: your standard for backup drives.', def: true },
    { id: 'APFS', label: 'APFS', note: 'APFS. Mac only. Needs a GUID drive. Not recommended for a spinning hard disk.' },
    { id: 'ExFAT', label: 'exFAT', note: 'exFAT. Mac and Windows. No journal: a pulled cable can damage it.' },
  ];
  const WHERE = [['lto', 'LTO tape ID'], ['cloud', 'Cloud location'], ['post_house', 'Post-house receipt'], ['other', 'Other']];
  const NAME_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,10}$/;
  const protRe = () => { const s = F.rv && F.rv.choices && F.rv.choices.name_protected_re; try { return s ? new RegExp(s, "i") : null; } catch (e) { return null; } };      /* the protected-name pattern comes from the server (the launch file), never from this file */
  const nfc = (s) => String(s == null ? '' : s).normalize('NFC').trim();
  const warnT = () => (F.rv && F.rv.isCard) ? T.warnCard : T.warn;      /* a camera card (the switch in Setup -> Drives) says "card"; the box does not change size */
  const N = (n) => Number(n || 0).toLocaleString('en-US');
  const sz = (n) => fb(n).replace(/(\.\d*?)0+ /, '$1 ').replace(/\.\s/, ' ');      /* fb() of app.js, without useless zeros ("214 GB", "2 TB", "1.5 TB") */
  const FSNAME = { 'JHFS+': 'HFS+ Journaled', APFS: 'APFS', ExFAT: 'exFAT' };

  const F = { open: false, key: '', card: null, opener: null, view: 'review', session: '', token: '', rv: null, fs: '', name: '', project: '', who: '', typed: '', ticks: {}, cd: null, reason: '', timers: {}, busy: false, showAll: {}, dl: null, result: null, du: [], el: [], elSig: '', seq: 0, resumed: false };
  const on = () => !!(typeof S !== 'undefined' && S.st && S.st.settings && 'drive_format_enabled' in S.st.settings);      /* S is a top-level const of app.js: never window.S */
  const enabled = () => on() && S.st.settings.drive_format_enabled !== false;

  /* ---------- plain fetch (api() would turn a 403 into the page-wide read-only banner) ---------- */
  async function call(method, path, body, keepalive) {
    try {
      const r = await fetch('/api' + path, { method, headers: body === undefined ? {} : { 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body), keepalive: !!keepalive });
      const j = await r.json().catch(() => ({}));
      return { ok: r.ok, status: r.status, j };
    } catch (e) { return { ok: false, status: 0, j: {}, net: true }; }
  }

  /* ---------- the card menu ---------- */
  /* the server's allowlist answers which cards get a Format item at all (GET /drive/format/eligible): cards, system, protected, ignored and unclassified drives are simply not in it */
  const elOf = (d) => F.el.find((e) => e.drive === d.key || (d.mount && e.mount === d.mount) || (d.uuid && e.drive === d.uuid) || (d.serial && e.drive === d.serial));
  function whyOff(d) {
    if (S.ro) return 'This view is read only.';
    if (!enabled()) return REF.setting_off;
    const e = elOf(d); if (!e) return 'Plug the drive in to format it.';
    if (e.format === 'disabled') return e.reason || 'DIT+ cannot format this drive right now.';
    return '';
  }
  function menuBtn(d) {
    if (!on() || d.removed || !elOf(d)) return '';
    return `<button type="button" class="fm-more" data-fm="menu" data-key="${esc(d.key)}" aria-label="More for ${esc(d.name)}" aria-haspopup="menu" aria-expanded="false">…</button>`;
  }
  let menu = null;
  function openMenu(btn) {
    closeMenu(false);
    const d = (window.DITDrivesTab && DITDrivesTab.state.cards || []).find((x) => x.key === btn.dataset.key); if (!d) return;
    const e0 = elOf(d) || {}, why = whyOff(d) || e0.quarantine_note || '', el = document.createElement('div'); el.className = 'fm-menu'; el.id = 'fm-menu'; el.setAttribute('role', 'menu'); el.setAttribute('aria-label', 'More for ' + d.name);
    el.innerHTML = `<button type="button" role="menuitem" class="fm-mi" data-fm="format"${whyOff(d) ? ' aria-disabled="true"' : ''}${why ? ' aria-describedby="fm-why"' : ''}>Format…</button>${why ? `<p class="fm-why" id="fm-why">${esc(why)}</p>` : ''}`;
    document.body.appendChild(el); btn.setAttribute('aria-expanded', 'true'); menu = { el, btn, key: d.key };
    placeMenu(); $('.fm-mi', el).focus({ preventScroll: true });
  }
  function placeMenu() {                                             /* follows its button when the page scrolls; closes when the button leaves the window */
    if (!menu) return; const el = menu.el, r = menu.btn.getBoundingClientRect(), w = Math.min(280, innerWidth - 16), h = el.offsetHeight;
    if (!document.contains(menu.btn) || r.bottom < 0 || r.top > innerHeight) return closeMenu(false);
    el.style.left = Math.max(8, Math.min(innerWidth - w - 8, r.right - w)) + 'px';
    let t = r.bottom + 4; if (t + h > innerHeight - 8) t = Math.max(8, r.top - h - 4); el.style.top = t + 'px';
  }
  function closeMenu(focus) {
    if (!menu) return; const m = menu; menu = null; m.el.remove();
    const b = document.contains(m.btn) ? m.btn : $(`.fm-more[data-key="${CSS.escape(m.key)}"]`);
    if (b) { b.setAttribute('aria-expanded', 'false'); if (focus) b.focus({ preventScroll: true }); }
  }

  /* ---------- the drawer shell ---------- */
  function shell() {
    let r = $('#fm-dr'); if (r) return r;
    r = document.createElement('div'); r.id = 'fm-dr'; r.className = 'dwr'; r.hidden = true;
    r.innerHTML = `<div class="dw-scrim" data-fm="scrim"></div><aside class="dw-panel fm-panel" role="dialog" aria-modal="true" aria-labelledby="fm-h">
      <header class="dw-head"><h2 id="fm-h"></h2><button type="button" class="dw-x" data-fm="x" aria-label="Close">&times;</button></header>
      <div class="fm-steps"><ol aria-label="Steps"><li data-s="1"><b>1</b> Review</li><li data-s="2"><b>2</b> Choose</li><li data-s="3"><b>3</b> Confirm</li></ol></div>
      <div class="dw-body fm-body" id="fm-body"></div>
      <div class="fm-msgs" id="fm-msgs"><p class="fm-hint" id="fm-hint"></p><p class="fm-err" id="fm-err" role="alert"></p></div>
      <footer class="dw-foot fm-foot"><div class="fm-l" id="fm-l"><button type="button" class="btn" data-fm="back">Back</button><button type="button" class="btn" data-fm="cancel">Cancel</button></div><button type="button" class="btn pri fm-main" data-fm="main" id="fm-main"></button></footer>
      <div class="fm-sr" id="fm-say" role="status" aria-live="polite"></div></aside>`;
    document.body.appendChild(r); return r;
  }
  const hint = (t) => { $('#fm-hint').textContent = t || ''; };
  const err = (t) => { $('#fm-err').textContent = t || ''; $('#fm-msgs').classList.toggle('err', !!t); };
  const setStep = (n) => $$('.fm-steps li').forEach((li) => { const s = +li.dataset.s; if (s === n) li.setAttribute('aria-current', 'step'); else li.removeAttribute('aria-current'); li.classList.toggle('done', n === 0 || s < n); });
  function focusHeading() { const h = $('#fm-body h3'); if (h) h.focus({ preventScroll: true }); }

  /* ---------- open / close ---------- */
  function start(key, opener) {
    const d = (DITDrivesTab.state.cards || []).find((x) => x.key === key); if (!d || whyOff(d)) return;
    closeMenu(false);
    Object.assign(F, { open: true, key, card: d, opener: opener || F.opener, session: '', token: '', rv: null, fs: '', name: '', project: '', who: F.who || '', typed: '', ticks: {}, cd: null, reason: '', busy: false, showAll: {}, result: null, view: 'review' });
    const r = shell(); $('#fm-h').textContent = 'Format ' + d.name; r.hidden = false; document.body.classList.add('dx-open'); requestAnimationFrame(() => r.classList.add('on'));
    review(true);
  }
  function close(focus = true) {
    if (!F.open) return; stopTimers(); F.open = false; F.cd = null;
    const r = $('#fm-dr'); r.classList.remove('on'); setTimeout(() => { if (!F.open) { r.hidden = true; if (!$('.dwr.on')) document.body.classList.remove('dx-open'); } }, 280);
    const o = F.opener, b = o && document.contains(o) ? o : $(`.fm-more[data-key="${CSS.escape(F.key)}"]`);
    if (focus && b) b.focus({ preventScroll: true });
    if (window.DITDrivesTab) DITDrivesTab.reload();
  }
  function stopTimers() { Object.values(F.timers).forEach((t) => { clearInterval(t); clearTimeout(t); }); F.timers = {}; }
  async function leave() {                                           /* Cancel / Esc / x outside the countdown: end the session on the server, then close */
    const s = F.session, indexing = F.view === 'review' && F.rv && F.rv.state === 'indexing';
    if (s) call('POST', '/drive/format/cancel', { session: s });
    if (indexing) toast(T.canceled, 4000);
    close(true);
  }

  /* ---------- 1. review ---------- */
  /* the server's session object (docs/FORMAT-API.md) -> what this page draws */
  function norm(s) {
    const rv = s.review || {}, h = rv.header || {}, od = rv.on_drive, ch = s.choices || {};
    return {
      state: s.state === 'checking' ? 'indexing' : s.state, counter: s.counter || {}, session: s.session, token: s.token, message: s.message,
      drive: { name: h.name != null ? h.name : s.drive, capacity: h.capacity, fs: h.format, bus: h.bus, scheme: h.scheme, serial: h.serial, mount: h.mounted_at || s.mount },
      verdict: rv.verdict, contents: od ? { files: od.files, bytes: od.bytes, folders: od.top_folders || [], updated: 'just now' } : null,
      offloads: rv.offloads || [], projects: rv.projects || [], other: rv.other_copies || [], unknown: rv.unknown, ending: rv.ending || [],
      ticks: s.ticks || [], refusals: s.refusals || [], isCard: !!rv.card, projectGuess: ch.project_guess || '',
      choices: ch.formats ? { name_protected_re: ch.name_protected_re, suggestion: ch.suggested_name, current: ch.current_name, pattern: ch.name_pattern, formats: ch.formats.map((f) => ({ id: f.id, label: f.label, note: f.help, disabled: f.enabled === false, why: f.why_disabled, warning: f.warning, def: !!f.default })) } : null,
    };
  }
  async function review() {
    const my = ++F.seq; F.view = 'review'; F.rv = { state: 'indexing', counter: { files: 0 } }; F.dl = null; err(''); paint();
    const r = await call('POST', '/drive/format/review', { drive: F.key });
    if (my !== F.seq) return;
    if (!r.ok) return gotRv({ state: 'refused', refusals: [{ code: 'check_failed', text: r.j.error || (r.net ? 'DIT+ could not be reached. Nothing was erased.' : '') }] });
    F.session = r.j.session || ''; const s0 = norm(r.j); if (s0.state !== 'indexing') return gotRv(s0);
    F.rv.counter = s0.counter; paintReviewBody();
    const tick = async () => {
      const g = await call('GET', '/drive/format/review?session=' + encodeURIComponent(F.session));
      if (my !== F.seq || !F.open) return;
      if (!g.ok) { clearInterval(F.timers.rv); return gotRv({ state: 'refused', refusals: [{ code: 'check_failed', text: g.j.error || '' }] }); }
      const n = norm(g.j);
      if (n.state === 'indexing') { F.rv.counter = n.counter || F.rv.counter; const c = $('#fm-cnt'); if (c) c.textContent = T.reading(F.rv.counter.files); return; }
      clearInterval(F.timers.rv); gotRv(n);
    };
    clearInterval(F.timers.rv); F.timers.rv = setInterval(tick, 700); tick();
  }
  function gotRv(j) {
    clearInterval(F.timers.rv); F.rv = j; if (j.token) F.token = j.token; if (j.session) F.session = j.session;
    if (j.state === 'canceled') { toast(T.canceled, 4000); return close(true); }
    const c = j.choices || {};
    F.fs = F.fs || (((c.formats || []).find((x) => x.def && !x.disabled) || {}).id) || 'JHFS+';
    if (!F.name) F.name = c.suggestion || '';
    if (!F.project) F.project = (j.isCard && j.projectGuess) || ((j.projects || [])[0] || {}).project || (S.st && S.st.project && S.st.project.name) || '';
    paint();
  }
  const okToChoose = () => F.rv && F.rv.state === 'ready' && !(F.rv.refusals || []).length;

  function list(items, key, row, cap = 8) {
    const all = !!F.showAll[key], max = all ? 50 : cap, shown = items.slice(0, max);
    return `<ul class="fm-list">${shown.map(row).join('')}</ul>` + (items.length > cap ? `<button type="button" class="btn fm-more-btn" data-fm="all" data-k="${key}" aria-expanded="${all}">${all ? 'Show fewer' : 'Show all (' + N(items.length) + ')'}</button>` + (all && items.length > 50 ? `<p class="muted small">…and ${N(items.length - 50)} more.</p>` : '') : '');
  }
  const cap = (s) => String(s || '').charAt(0).toUpperCase() + String(s || '').slice(1);
  const delivBtn = (p) => p.project_id != null && !p.delivery ? `<button type="button" class="btn" data-fm="deliver" data-pid="${esc(p.project_id)}" data-pname="${esc(p.project)}">Mark as Delivered / Archived</button>` : '';
  function jobsHtml(rv) {
    const offs = rv.offloads || [], projs = rv.projects || []; let out = '';
    if (offs.length || projs.length) {
      out += '<h4>Offloads and projects</h4>';
      out += projs.map((p) => `<div class="fm-job"><b>${esc(p.project || '')}</b><p>${N(p.jobs)} ${p.jobs === 1 ? 'offload' : 'offloads'} on this drive</p>${p.delivery ? `<p>${esc(p.delivery)}</p>` : ''}${delivBtn(p)}</div>`).join('');
      if (offs.length) out += list(offs, 'offs', (j) => `<li><span>${[j.project, j.day, j.camera, j.card_label, j.role ? 'Copy ' + j.role : ''].filter(Boolean).map(esc).join(' · ')}</span><span class="fm-sz">${[j.files != null ? N(j.files) + ' files' : '', j.bytes != null ? sz(j.bytes) : '', j.finished || ''].filter(Boolean).map(esc).join(' · ')}</span></li>`);
    }
    const oc = rv.other || [];
    if (oc.length) out += '<h4>Other copies</h4>' + list(oc, 'other', (c) => `<li><span>${esc(c.text || (c.plugged_in ? `Copy on ${c.drive}. Plugged in. Checked just now.` : `Copy on ${c.drive}. Not plugged in. It does not count.`))}</span></li>`);
    return out;
  }
  function refHtml(rv) {
    const rs = (rv.refusals || []).slice().sort((a, b) => (a.clears_by_waiting ? 1 : 0) - (b.clears_by_waiting ? 1 : 0));
    if (!rs.length) return '';
    const open = (rv.projects || []).filter((p) => p.project_id != null && !p.delivery);
    return rs.map((r) => {
      const sh = (r.short || r.new || r.list || []).slice(0, 10).map((x) => typeof x === 'string' ? x : `${x.rel || x.name || ''}${x.copies != null ? ` (${x.copies} of 2 copies${(x.on || []).length ? ', on ' + x.on.join(', ') : ''})` : ''}`);
      return `<div class="fm-ref" role="alert" data-code="${esc(r.code)}"><b>${esc(refText(r))}</b>${sh.length ? `<ul>${sh.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>` : ''}${r.code === 'keep_two' ? open.map((p) => `<br>${delivBtn(p)}`).join('') : ''}${r.fix && r.fix.go ? `<br><button type="button" class="btn" data-fm="fix" data-go="${esc(r.fix.go)}">${esc(r.fix.label || 'Fix it')}</button>` : ''}${r.clears_by_waiting ? '<br><button type="button" class="btn" data-fm="again">Check again</button>' : ''}</div>`;
    }).join('');
  }
  function reviewBody() {
    const rv = F.rv || {};
    if (rv.state === 'indexing') return `<h3 id="fm-s1" tabindex="-1">Review</h3><div class="fm-note">${esc(warnT())}</div><div class="fm-verdict" aria-hidden="true">&nbsp;</div><p class="fm-count" id="fm-cnt" aria-live="off">${esc(T.reading((rv.counter || {}).files))}</p><div class="fm-skel" aria-hidden="true"></div>`;
    const v = rv.verdict || {}, ok = rv.state === 'ready' && !(rv.refusals || []).length, vt = v.text || (ok ? 'Can be formatted: every clip keeps 2 copies.' : 'Cannot be formatted.');
    const d = rv.drive || {}, c = rv.contents || {};
    const facts = [['Drive', d.name], ['Capacity', d.capacity != null ? sz(d.capacity) : ''], ['Format now', d.fs], ['Bus', d.bus], ['Partition scheme', d.scheme], ['Serial', d.serial], ['Mounted at', d.mount]].filter((r) => r[1]);
    let h = `<h3 id="fm-s1" tabindex="-1">Review</h3><div class="fm-note">${esc(warnT())}</div><div class="fm-verdict ${ok ? 'ok' : 'no'}" role="status">${esc(vt)}</div>${refHtml(rv)}`;
    if (facts.length) h += `<dl class="fm-kv">${facts.map((r) => `<dt>${esc(r[0])}</dt><dd>${esc(r[1])}</dd>`).join('')}</dl>`;
    if (c.files != null) h += `<h4>On this drive</h4><p>${esc(N(c.files))} files, ${esc(sz(c.bytes || 0))}. File list updated ${esc(c.updated || 'just now')}.</p>` + ((c.folders || []).length ? list(c.folders, 'fold', (f) => `<li><span>${esc(f.name)}</span><span class="fm-sz">${esc(N(f.files))} files · ${esc(sz(f.bytes || 0))}</span></li>`) : '');
    h += jobsHtml(rv);
    const u = rv.unknown; if (u && u.files) h += `<h4>Files DIT+ does not know</h4><p>${esc(N(u.files))} files, ${esc(sz(u.bytes || 0))}.</p>` + ((u.samples || []).length ? `<ul class="fm-list">${u.samples.slice(0, 10).map((s) => `<li><span>${esc(s)}</span></li>`).join('')}</ul>` : '');
    if ((rv.ending || []).length) h += `<h4>Ending</h4><ul class="fm-list">${rv.ending.map((e) => `<li><span>${esc(typeof e === 'string' ? e : e.text || `It will stop being Copy ${e.role} for ${e.project}.`)}</span></li>`).join('')}</ul>`;
    return h;
  }
  function paintReviewBody() { if (F.view === 'review') { $('#fm-body').innerHTML = reviewBody(); if (!$('#fm-dr').contains(document.activeElement)) focusHeading(); } }

  /* ---------- 2. choose ---------- */
  function chooseBody() {
    const rv = F.rv, c = rv.choices || {}, fmts = (c.formats && c.formats.length ? c.formats : FS).map((x) => Object.assign({}, FS.find((f) => f.id === x.id) || {}, Object.fromEntries(Object.entries(x).filter(([, v]) => v != null && v !== ''))));
    const sug = c.suggestion;
    return `<h3 id="fm-s2" tabindex="-1">Choose</h3><div class="fm-note">${esc(warnT())}</div><p>${esc(T.list)}</p>
      ${DITFieldRow.html({ id: 'fm-project', label: F.rv.isCard ? T.usedForCard : T.usedFor, value: F.project, keep: true, hint: '', attrs: 'data-fm-in="project" maxlength="80"' })}
      ${DITFieldRow.html({ id: 'fm-name', label: 'New name', value: F.name, keep: true, hint: esc(sug ? 'Suggested: ' + sug : 'Use letters, numbers, - and _, up to 11 characters.'), attrs: 'data-fm-in="name" maxlength="11" aria-describedby="fm-name-h"' })}
      <fieldset class="fm-fs"><legend>Format</legend>${fmts.map((f) => {
        const dis = !!f.disabled, id = 'fm-fs-' + f.id.replace(/\W/g, '');
        return `<label class="fm-opt"><input type="radio" name="fm-fs" value="${esc(f.id)}"${F.fs === f.id && !dis ? ' checked' : ''}${dis ? ' disabled' : ''} aria-describedby="${id}-n"><span class="fm-ot">${esc(f.label || FSNAME[f.id])}</span><span class="fm-on" id="${id}-n">${esc(dis ? (f.why || f.note) : f.note + (f.warning ? ' ' + f.warning : ''))}</span></label>`;
      }).join('')}</fieldset>
      ${DITFieldRow.html({ id: 'fm-who', label: 'Who is formatting this drive?', value: F.who, keep: true, hint: '', attrs: 'data-fm-in="who" maxlength="60"' })}`;
  }
  function nameProblem(n) {
    if (!n) return 'Enter a new name.';
    if (!NAME_RE.test(n)) return T.nameBad;
    const pr = protRe(); if (pr && pr.test(n)) return T.nameProt;
    if (n.toLowerCase() === 'untitled') return T.nameTaken;                  /* a name used by another drive is only known to the server: it answers name_taken at arm */
    return '';
  }
  function chooseProblem() {
    const p = F.project.trim(); if (p.length < 2 || p.length > 80) return 'Say what this drive was used for.';
    const np = nameProblem(F.name); if (np) return np;
    if (F.who.trim().length < 2) return 'Enter who is formatting this drive.';
    return '';
  }

  /* ---------- 3. confirm ---------- */
  const curName = () => nfc(((F.rv.choices || {}).current != null ? F.rv.choices.current : (F.rv.drive || {}).name) || F.card.name || '') || 'Untitled';
  const tickList = () => (F.rv.ticks || []).map((t) => {
    let text = t.text;                                                  /* the server's sentence, as sent; ours only when it sent none */
    if (!text && t.id === 'peer_unknown') text = 'The other Mac cannot be reached. I checked that nobody uses this drive there.';
    if (!text && t.id === 'unknown_files' && F.rv.unknown) text = `${N(F.rv.unknown.files)} files here (${sz(F.rv.unknown.bytes || 0)}) have no backup in DIT+. I know they will be gone.`;
    return { id: t.id, text };
  });
  function confirmBody() {
    const d = F.rv.drive || {}, cur = curName(), fsl = FSNAME[F.fs] || F.fs;
    const small = [d.capacity != null ? sz(d.capacity) : '', d.serial ? 'serial ' + String(d.serial).slice(-6) : '', d.mount ? 'mounted at ' + d.mount : ''].filter(Boolean).join(' · ');
    return `<h3 id="fm-s3" tabindex="-1">Confirm</h3><div class="fm-note red">${esc(warnT())}</div>
      <div class="fm-sum"><b>${esc(cur)} will be erased and become ${esc(F.name)} (${esc(fsl)}).</b><small>${esc(small)}</small></div>
      <label class="fm-typed" for="fm-typed">Type the current name to continue: <b>${esc(cur)}</b></label>
      ${DITFieldRow.html({ id: 'fm-typed', value: F.typed, keep: true, hint: esc(T.typeHint), attrs: 'data-fm-in="typed" aria-describedby="fm-typed-h" autocapitalize="off"' })}
      ${tickList().map((t) => `<label class="fm-tick"><input type="checkbox" data-fm-tick="${esc(t.id)}"${F.ticks[t.id] ? ' checked' : ''}><span>${esc(t.text)}</span></label>`).join('')}
      <div class="fm-cd idle" id="fm-cd" aria-live="off"><div class="fm-cl" id="fm-cl"></div><div class="fm-cs" id="fm-cs" role="status">${esc(F.reason)}</div></div>`;
  }
  function confirmProblem() {
    if (nfc(F.typed) !== curName()) return 'Type the current name to continue.';
    const miss = tickList().filter((t) => !F.ticks[t.id]);
    if (miss.length) return miss.length === 1 ? 'Tick the box above to continue.' : 'Tick the boxes above to continue.';
    return '';
  }

  /* ---------- paint: body + steps + footer for the current view ---------- */
  function footer(o) {
    const l = $('#fm-l'), m = $('#fm-main');
    const [b, c] = $$('button', l);                                    /* both stay in the layout (visibility only), so the primary never changes size between steps */
    b.style.visibility = o.back && !o.leftOff ? '' : 'hidden'; b.disabled = !(o.back && !o.leftOff); if (o.back) b.textContent = o.back === true ? 'Back' : o.back;
    c.style.visibility = o.cancel && !o.leftOff ? '' : 'hidden'; c.disabled = !(o.cancel && !o.leftOff); if (o.cancel) c.textContent = o.cancel;
    c.setAttribute('data-fm', o.cancelAct || 'cancel');
    l.toggleAttribute('data-off', !!o.leftOff);
    m.textContent = o.main; m.className = 'btn fm-main ' + (o.red ? 'red' : 'pri'); m.disabled = !!o.disabled; m.dataset.fm = o.act || 'main'; m.title = o.main;
    $('.dw-x', $('#fm-dr')).disabled = !!o.xOff; $('.dw-x', $('#fm-dr')).setAttribute('aria-disabled', String(!!o.xOff));
  }
  function paint() {
    const body = $('#fm-body'), v = F.view; $('#fm-dr').dataset.view = v; if (v !== 'confirm') $('#fm-say').textContent = '';       /* the countdown announcement is not left behind */
    if (v === 'review') { setStep(1); body.innerHTML = reviewBody(); const rv = F.rv, ready = rv.state === 'ready' && !(rv.refusals || []).length, refused = rv.state === 'refused' || (rv.refusals || []).length;
      footer({ cancel: refused ? 'Close' : 'Cancel', main: 'Next', disabled: !ready, leftOff: false }); hint(''); }
    else if (v === 'delivery') { setStep(1); body.innerHTML = deliveryBody(); footer({ back: 'Back', main: 'Save', act: 'save', disabled: false }); hint(''); syncDelivery(); }
    else if (v === 'choose') { setStep(2); body.innerHTML = chooseBody(); footer({ back: true, cancel: 'Cancel', main: 'Next' }); syncChoose(); }
    else if (v === 'confirm') { setStep(3); body.innerHTML = confirmBody(); footer({ back: true, cancel: 'Cancel', main: 'Format ' + F.card.name, red: true, act: 'arm' }); syncConfirm(); }
    else if (v === 'running') { setStep(3); body.innerHTML = `<h3 id="fm-s4" tabindex="-1">Formatting</h3><div class="fm-state"><p>${esc(T.running(F.card.name))}</p></div>`; footer({ main: 'Formatting…', disabled: true, leftOff: true, cancel: 'Cancel', back: false, xOff: true }); hint(''); }
    else if (v === 'done') { doneView(); }
    else if (v === 'failed') { failedView(); }
    if (v !== 'running') { $('#fm-dr .dw-x').disabled = false; $('#fm-dr .dw-x').setAttribute('aria-disabled', 'false'); }
    body.scrollTop = 0;
    if (!(v === 'done' && F.result && F.result.mounted !== false)) focusHeading();                     /* every step puts focus on its own heading */
  }
  function syncChoose() {
    const p = chooseProblem(); $('#fm-main').disabled = !!p; hint(p);
    const nh = $('#fm-name-h'); if (nh) { const sug = (F.rv.choices || {}).suggestion || (F.rv.choices || {}).name; nh.textContent = sug ? 'Suggested: ' + sug : T.nameBad; }
  }
  function syncConfirm() { const p = F.cd ? '' : confirmProblem(); $('#fm-main').disabled = F.cd ? false : !!p; hint(F.cd ? '' : p); }
  function doneView() {
    const r = F.result || {}, nn = r.new_name || F.name, mounted = r.mounted !== false;
    setStep(0);
    const head = r.text || (mounted ? `Formatted. ${nn} is empty. ${T.notSecure}` : 'Formatted. The drive has not mounted yet.');       /* the server's sentences, as sent */
    const fl = r.list_text || (r.saved_list == null && !r.file_list_name ? 'Nothing to save: the drive was empty.' : `File list saved as ${r.file_list_name || nn}, as it was for ${r.project || F.project}.`);
    $('#fm-body').innerHTML = `<h3 id="fm-s5" tabindex="-1">Done</h3><div class="fm-state"><p><b>${esc(head)}</b></p><p>${esc(fl)}</p></div>`;
    footer(mounted ? { cancel: 'Not now', main: 'Prepare as backup drive', act: 'prepare' } : { main: 'Close', act: 'cancel', leftOff: true, cancel: 'Not now' }); hint('');
    if (mounted) $('#fm-main').focus({ preventScroll: true }); else focusHeading();
  }
  const FAILTEXT = { did_not_start: () => T.fail.not_started, partway: () => T.fail.partway, lost: () => T.fail.unknown, archive_failed: () => T.archiveFailed, changed: () => T.changed };
  function failedView() {
    const r = F.result || {}, f = FAILTEXT[r.code], text = r.text || (f ? f() : T.fail.unknown);
    setStep(0); $('#fm-body').innerHTML = `<h3 id="fm-s6" tabindex="-1">Failed</h3><div class="fm-state"><div class="fm-ref" role="alert"><b>${esc(text)}</b></div></div>`;
    footer({ cancel: 'Close', main: 'Try again', act: 'retry' }); hint(''); focusHeading();
  }

  /* ---------- delivery form (Mark as Delivered / Archived) ---------- */
  function deliveryBody() {
    const D = F.dl; const today = new Date().toISOString().slice(0, 10);
    return `<h3 id="fm-s7" tabindex="-1">Mark as Delivered / Archived</h3><p>${esc(D.pname)}</p>
      <fieldset class="fm-radios"><legend>State</legend>${[['delivered', 'Delivered'], ['archived', 'Archived']].map(([v, l]) => `<label class="fm-opt"><input type="radio" name="fm-dstate" value="${v}"${D.state === v ? ' checked' : ''}><span class="fm-ot">${l}</span></label>`).join('')}</fieldset>
      <fieldset class="fm-radios"><legend>Where is the other copy?</legend>${WHERE.map(([v, l]) => `<label class="fm-opt"><input type="radio" name="fm-dwhere" value="${v}"${D.where === v ? ' checked' : ''}><span class="fm-ot">${l}</span></label>`).join('')}</fieldset>
      ${DITFieldRow.html({ id: 'fm-dref', label: 'Reference', value: D.ref, keep: true, hint: '', attrs: 'data-fm-dl="ref" maxlength="200"' })}
      ${DITFieldRow.html({ id: 'fm-dwho', label: 'Who is entering this?', value: D.who, keep: true, hint: '', attrs: 'data-fm-dl="who" maxlength="60"' })}
      ${DITFieldRow.html({ id: 'fm-ddate', label: 'Date', value: D.date || today, type: 'date', keep: true, hint: '', attrs: 'data-fm-dl="date"' })}`;
  }
  function syncDelivery() {
    const D = F.dl; let p = '';
    if (!D.where) p = 'Choose where the other copy is.'; else if (D.ref.trim().length < 3) p = 'Enter a reference, 3 to 200 characters.'; else if (D.who.trim().length < 2) p = 'Enter who is entering this.';
    $('#fm-main').disabled = !!p; hint(p);
  }
  async function saveDelivery() {
    const D = F.dl; err(''); $('#fm-main').disabled = true;
    const r = await call('POST', '/project/delivery', { kind: 'set', project_id: D.pid, state: D.state, where_kind: D.where, ref: D.ref.trim(), who: D.who.trim(), on_date: D.date });
    if (!r.ok) { $('#fm-main').disabled = false; return err(r.j.error || 'The note could not be saved.'); }
    F.who = F.who || D.who; review();
  }

  /* ---------- arm, countdown, run ---------- */
  async function arm() {
    const p = confirmProblem(); if (p) return hint(p);
    err(''); F.reason = ''; F.busy = true; $('#fm-main').disabled = true; hint('Checking the drive…');         /* the server re-checks everything, incl. a test unmount: it can take a few seconds */
    const r = await call('POST', '/drive/format/arm', { session: F.session, token: F.token, name: F.name, fs: F.fs, project: F.project.trim(), typed: F.typed, ticks: tickList().filter((t) => F.ticks[t.id]).map((t) => t.id), who: F.who.trim() });
    F.busy = false;
    if (!r.ok) {
      const c = String(r.j.code || '').toLowerCase(), first = (r.j.refusals || [])[0];
      if (r.status === 409 && (c === 'changed' || c === 'stale')) { toast(c === 'changed' ? T.changed : T.stale, 6000); return review(); }
      const say = r.net ? 'DIT+ could not be reached. Nothing was erased.' : first ? refText(first) : (r.j.error || 'DIT+ could not arm the format. Nothing was erased.');
      if (/^name_/.test(c)) { F.view = 'choose'; paint(); return err(say); }
      $('#fm-main').disabled = false; return err(say);
    }
    F.cd = { id: r.j.armed_id, go: Math.max(0, +r.j.go_after_ms || 5000), t0: performance.now(), shown: 0, bad: 0 };
    countStart();
  }
  function countStart() {
    const secs = Math.ceil(F.cd.go / 1000), nm = F.card.name, cl = $('#fm-cl');
    $('#fm-dr').classList.add('fm-lock'); $$('#fm-body input').forEach((i) => { i.disabled = true; });
    const cd = $('#fm-cd'); cd.classList.remove('idle'); $('#fm-cs').textContent = '';
    cl.innerHTML = `<span class="fm-cw">Formatting ${esc(nm)} in</span><span class="fm-cbox" id="fm-n">${secs}</span><span aria-hidden="true">…</span>`;
    footer({ cancel: 'Cancel', cancelAct: 'cancel', back: true, leftOff: true, main: 'Cancel', act: 'cdcancel', red: false, xOff: false }); hint('');
    $('#fm-main').className = 'btn pri fm-main'; $('#fm-main').disabled = false; $('#fm-main').focus({ preventScroll: true });
    $('#fm-say').textContent = T.announce(secs);                       /* announced ONCE; the digit box never speaks (aria-live off) */
    F.timers.cd = setInterval(() => {
      if (!F.cd) return; const rem = F.cd.go - (performance.now() - F.cd.t0), n = Math.max(1, Math.ceil(rem / 1000));
      if (n !== F.cd.shown) { F.cd.shown = n; const b = $('#fm-n'); if (b) b.textContent = n; }
      if (rem <= 0) { clearInterval(F.timers.cd); runNow(); }
    }, 100);
    F.timers.hb = setInterval(async () => {                               /* the link: two failed beats in a row = dropped; a session that is no longer armed (canceled or expired on the server) = back to Confirm */
      if (!F.cd) return; const s = await call('GET', '/drive/format/status?session=' + encodeURIComponent(F.session));
      if (!F.cd) return; if (s.net) { if (++F.cd.bad >= 2) countCancel('link'); } else { F.cd.bad = 0; if (s.ok && s.j.state && s.j.state !== 'armed') countCancel('user'); }
    }, 1000);
  }
  async function countCancel(why) {
    if (!F.cd) return; clearInterval(F.timers.cd); clearInterval(F.timers.hb); F.cd = null;
    const reason = why === 'hidden' ? T.canceledHidden : why === 'link' ? T.canceledLink : T.canceled;
    F.reason = reason; F.typed = ''; F.ticks = {}; F.token = '';
    $('#fm-dr').classList.remove('fm-lock'); paint(); $('#fm-say').textContent = reason;
    const r = await call('POST', '/drive/format/cancel', { session: F.session, reason: why === 'hidden' ? 'page hidden' : why === 'link' ? 'connection dropped' : 'canceled' });
    if (r.ok && r.j.token) F.token = r.j.token;
    else {                                                                 /* the answer never came: a fresh token comes with the session's review */
      const g = await call('GET', '/drive/format/review?session=' + encodeURIComponent(F.session));
      if (g.ok && g.j.token) F.token = g.j.token;
    }
    const t = $('#fm-typed'); if (t) t.focus({ preventScroll: true });
  }
  async function runNow() {
    const cd = F.cd; if (!cd) return; clearInterval(F.timers.hb);
    let r; for (let i = 0; i < 4; i++) { r = await call('POST', '/drive/format/run', { session: F.session, armed_id: cd.id }); if (!(r.status === 409 && /early|countdown/i.test(JSON.stringify(r.j)))) break; await new Promise((x) => setTimeout(x, 400)); }
    F.cd = null;
    if (!r.ok) { F.result = { code: r.net ? 'lost' : 'did_not_start', text: r.net ? T.fail.unknown : (r.j.code === 'stale' ? T.stale : r.j.code === 'archive_failed' ? T.archiveFailed : r.j.code === 'changed' ? T.changed : T.fail.not_started) }; F.view = 'failed'; return paint(); }
    F.view = 'running'; $('#fm-dr').classList.remove('fm-lock'); paint(); watch(r.j);
  }
  function watch(first) {
    const stopWatch = () => clearInterval(F.timers.st);
    const apply = (j) => {
      if (!j) return false; const s = j.state;
      if (s === 'done') { F.result = Object.assign({}, j.result || {}, { new_mount: j.new_mount || (j.result || {}).new_mount }); F.view = 'done'; stopWatch(); paint(); return true; }
      if (s === 'failed') { F.result = j.result || { code: 'did_not_start' }; F.view = 'failed'; stopWatch(); paint(); return true; }
      if (s === 'unknown') { const p = $('#fm-body .fm-state p'); if (p) p.textContent = 'Still formatting… Do not unplug the drive.'; }       /* more than 15 minutes: DIT+ keeps waiting and never stops it */
      return false;
    };
    if (apply(first)) return;
    F.timers.st = setInterval(async () => { const s = await call('GET', '/drive/format/status?session=' + encodeURIComponent(F.session)); if (!F.open) return stopWatch(); if (s.ok) apply(s.j); }, 1200);
  }
  async function prepare() {
    $('#fm-main').disabled = true;
    const st = await call('GET', '/drive/format/status?session=' + encodeURIComponent(F.session));          /* re-read the new mount path first (spec 5.2 step 8) */
    const m = (st.ok && st.j.new_mount) || (F.result || {}).new_mount;
    const r = await call('POST', '/drive/prepare', { mount: m });
    if (!r.ok) { $('#fm-main').disabled = false; return err(r.j.error || 'The drive could not be prepared. Try again.'); }
    toast(((F.result || {}).new_name || F.name) + ' is ready as a backup drive.', 5000); close(true);
  }

  /* ---------- the Disk Utility row, the eligible list, and a reload ---------- */
  function duHtml() { return F.du.map((e, i) => `<p class="fm-du"${i ? '' : ' id="fm-du-row"'}>${esc(e.text || T.duRow)}</p>`).join(''); }
  /* the Drives page asks for this WITHOUT waiting for it (a view that waits on it would show its skeleton for as long as the server needs: the first answer takes a few seconds, it probes the disks) */
  async function refreshDu(fresh) {                                        /* which cards get Format..., the Disk Utility rows. Cached on the server for 15 s; fresh=true asks it to look again (after a plug event) */
    if (!on()) return; const s = await call('GET', '/drive/format/eligible' + (fresh ? '?refresh=1' : '')); if (!s.ok) return;
    F.el = Array.isArray(s.j.drives) ? s.j.drives : []; F.du = Array.isArray(s.j.disk_utility) ? s.j.disk_utility : [];
    const sig = JSON.stringify(F.el); if (sig !== F.elSig) { F.elSig = sig; if (window.DITDrivesTab && DITDrivesTab.paint) DITDrivesTab.paint(); }
    const h = $('#fm-du'); if (h) h.innerHTML = duHtml();
  }
  async function resume() {                                                /* a reload cannot lose a running format and cannot resume an armed one silently */
    if (F.resumed || F.open || !on()) return; F.resumed = true;
    const st = await call('GET', '/drive/format/status'); if (!st.ok || F.open) return;
    if (st.j.state === 'armed') call('POST', '/drive/format/cancel', { session: st.j.session, reason: 'page reloaded' }).then(() => toast(T.canceled, 4000));
    else if (st.j.state === 'running' || st.j.state === 'unknown') resumeRun(st.j);
  }
  function resumeRun(j) {
    const d = { key: '', name: j.drive || 'the drive' };
    Object.assign(F, { open: true, key: d.key, card: d, session: j.session || '', view: 'running', rv: { drive: { name: d.name } }, result: null, opener: null });
    const r = shell(); $('#fm-h').textContent = 'Format ' + d.name; r.hidden = false; document.body.classList.add('dx-open'); requestAnimationFrame(() => r.classList.add('on'));
    paint(); watch(j);
  }

  /* ---------- events ---------- */
  document.addEventListener('click', (e) => {
    const b = e.target.closest && e.target.closest('[data-fm]'); if (!b) { if (menu && !e.target.closest('#fm-menu')) closeMenu(false); return; }
    const a = b.dataset.fm;
    if (a === 'menu') { if (menu && menu.btn === b) return closeMenu(true); return openMenu(b); }
    if (a === 'format') { if (b.getAttribute('aria-disabled') === 'true') return; const k = menu && menu.key, o = menu && menu.btn; return start(k, o); }
    if (b.disabled) return;
    switch (a) {
      case 'x': case 'scrim': case 'cancel': if (F.view === 'running') return; if (F.cd) return countCancel('user'); return leave();
      case 'cdcancel': return countCancel('user');
      case 'back': if (F.view === 'choose') { F.view = 'review'; return paint(); } if (F.view === 'confirm') { F.view = 'choose'; F.reason = ''; return paint(); } if (F.view === 'delivery') { F.view = 'review'; return paint(); } return;
      case 'main': if (F.view === 'review') { F.view = 'choose'; return paint(); } if (F.view === 'choose') { F.view = 'confirm'; return paint(); } return;
      case 'arm': return arm();
      case 'all': F.showAll[b.dataset.k] = !F.showAll[b.dataset.k]; { const sc = $('#fm-body').scrollTop; paintReviewBody(); $('#fm-body').scrollTop = sc; const nb = $(`[data-fm="all"][data-k="${b.dataset.k}"]`); if (nb) nb.focus({ preventScroll: true }); } return;
      case 'again': return review();
      case 'fix': { const go = b.dataset.go; close(false); if (typeof show === 'function') show(go); return; }      /* the next step that fixes the refusal: leave the drawer, open that page */
      case 'deliver': F.dl = { pid: b.dataset.pid, pname: b.dataset.pname, state: 'delivered', where: '', ref: '', who: F.who || '', date: '' }; F.view = 'delivery'; return paint();
      case 'save': return saveDelivery();
      case 'prepare': return prepare();
      case 'retry': return review();
    }
  });
  document.addEventListener('input', (e) => {
    const t = e.target;
    if (t.dataset && t.dataset.fmIn) { F[t.dataset.fmIn] = t.value; if (F.view === 'choose') syncChoose(); else if (F.view === 'confirm') syncConfirm(); }
    if (t.dataset && t.dataset.fmDl) { F.dl[t.dataset.fmDl] = t.value; syncDelivery(); }
    if (t.dataset && t.dataset.fmTick !== undefined) { F.ticks[t.dataset.fmTick] = t.checked; syncConfirm(); }
  });
  document.addEventListener('change', (e) => {
    const t = e.target;
    if (t.name === 'fm-fs') F.fs = t.value;
    if (t.name === 'fm-dstate') F.dl.state = t.value;
    if (t.name === 'fm-dwhere') { F.dl.where = t.value; syncDelivery(); }
    if (t.dataset && t.dataset.fmTick !== undefined) { F.ticks[t.dataset.fmTick] = t.checked; syncConfirm(); }
  });
  document.addEventListener('keydown', (e) => {
    if (menu) {
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); return closeMenu(true); }
      if (e.key === 'Tab') return closeMenu(false);
    }
    if (!F.open) return;
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); if (F.view === 'running') return; if (F.cd) return countCancel('user'); return leave(); }
    if (e.key === 'Enter' && e.target.matches && e.target.matches('input')) { e.preventDefault(); return; }       /* Enter in a field never goes on: only the button does */
    if (e.key === 'Tab') {
      const r = $('#fm-dr .dw-panel'), f = $$('button:not([disabled]),input:not([disabled]),select:not([disabled]),[tabindex="0"]', r).filter((x) => x.offsetParent !== null && !x.closest('[data-off]'));
      if (!f.length) { e.preventDefault(); return; }
      const i = f.indexOf(document.activeElement);
      if (e.shiftKey && i <= 0) { e.preventDefault(); f[f.length - 1].focus(); } else if (!e.shiftKey && (i === f.length - 1 || i < 0)) { e.preventDefault(); f[0].focus(); }
    }
  }, true);
  document.addEventListener('visibilitychange', () => { if (document.hidden && F.cd) countCancel('hidden'); });
  addEventListener('offline', () => { if (F.cd) countCancel('link'); });
  addEventListener('pagehide', () => { if (F.cd && F.session) call('POST', '/drive/format/cancel', { session: F.session }, true); });
  document.addEventListener('mousedown', (e) => { if (menu && !e.target.closest('#fm-menu,.fm-more')) closeMenu(false); });
  addEventListener('resize', placeMenu); addEventListener('scroll', placeMenu, true);

  window.DITFormat = { menuBtn, duHtml, refreshDu, resume, state: F, T, REF };
  const later = () => setTimeout(function again() { if (!on()) return setTimeout(again, 1500); resume(); }, 1500);       /* the first state answer carries the setting; then ONE cheap status call */
  if (document.readyState !== 'loading') later(); else document.addEventListener('DOMContentLoaded', later);
})();
