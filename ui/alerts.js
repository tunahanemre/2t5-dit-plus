'use strict';
/* ALERTS DRAWER.
   Every alert-table row that used to stack as a banner on the Offload page now lives in a drawer opened by the bell in the header.
   Classic script, loaded after app.js. Uses $, $$, esc, S, api, show, toast, poll from app.js and KIT.ago from kit.js (both guarded).
   Data: S.st.alerts (active rows, newest first, capped at 40 by /api/state). Dismiss: POST /api/alert/<id>/dismiss (existing). Undo: POST /api/alert/<id>/restore.
   Read state is per browser (localStorage), like the theme; dismissed alerts are kept here for 5 minutes so they can be viewed and undone.
   Merge notes: this file and alerts.css are new; the only hooks elsewhere are marked "ALERTS" in index.html. app.js is NOT edited:
   poll() and banner() are wrapped / replaced from here (see the end of the file). */
(() => {
  const UNDO_MS = 5 * 60 * 1000, TOAST_MS = 7000, LS_READ = 'dit-alerts-read', SS_GONE = 'dit-alerts-gone';
  /* kind -> [plain title, view that "Show" opens when no card is found] */
  const KIND = {
    disk_nearly_full: ['Low drive space', 'disks'], internal_low: ['Low internal space', 'system'], internal_full: ['Internal disk full', 'system'],
    camera_mismatch: ['Camera mismatch', 'offload'], unresolved_identity: ['Camera not identified', 'offload'], source_mismatch: ['Source mismatch', 'offload'],
    copy_error: ['Copy error', 'offload'], verification_failed: ['Verification failed', 'offload'], card_halted: ['Copy halted', 'offload'], blocked: ['Copy stopped', 'offload'],
    one_copy: ['One copy only', 'offload'], card_removed: ['Card removed', 'offload'], drive_missing: ['Backup drive not connected', 'project'], no_drive: ['No backup drive', 'project'],
    mhl_failed: ['MHL not written', 'offload'], move_failed: ['Card not filed', 'offload'], done_job_incomplete: ['Job incomplete', 'offload'],
    new_drive: ['New drive', 'offload'], unclassified: ['Unknown drive', 'offload'], excluded_plugged: ['Drive ignored', 'offload'], drive_other_project: ['Drive of another project', 'project'],
    ro_failed: ['Card not locked', 'offload'], card_waiting: ['Card waiting', 'offload'], not_primary: ['Not the primary Mac', 'system'], no_project: ['No project', 'project'],
    verify_method_changed: ['Verification method changed', 'setup'], settings_check: ['Settings check', 'setup'], meta_failed: ['Metadata not written', 'offload'],
    report_failed: ['Report not built', 'reports'], safe: ['Safe to eject', 'offload'], day_summary: ['Day closed', 'reports'], door: ['Agent action', 'agents'],
    link_away: ['Other Mac away', ''], link_paused: ['Sync paused', ''],       /* UI2: raised here from the link state (see "link alert" below), not by the server */
    drive_formatted: ['Drive formatted', 'disks'],       /* format a backup drive (2026-11-09): raised by dit/driveformat.py after a verified format */
    /* card safety (spec 3.5) and sound sync (D7): titles; "Show" opens the clearance drawer for the first group */
    decode_failed: ['Decode check failed', 'offload'], decode_warn: ['Decode check warning', 'offload'], clearance_withdrawn: ['Clearance withdrawn', 'offload'], clearance_invalid: ['Clearance no longer valid', 'offload'],
    gaps_open: ['Missing clips', 'reports'], gaps_at_close: ['Gaps at day close', 'reports'],
    sync_unmatched_picture: ['Picture without sound', 'library'], sync_unmatched_sound: ['Sound without picture', 'library'], sync_waiting: ['Waiting for the sound card', 'library'], sync_sound_card: ['No sound card for this day', 'library'], sync_drift: ['Sound drifts', 'library'],
    sync_tc_jam: ['Timecode jam lost', 'library'], sync_not_placed: ['Camera not placed', 'library'], sync_group: ['Sound sync', 'library']
  };
  /* info alerts of these kinds never count in the bell badge (they are lists, not events); the sound-sync kinds fold into ONE row per card */
  const NO_BADGE = new Set(['decode_warn', 'gaps_open', 'sync_unmatched_picture', 'sync_unmatched_sound', 'sync_waiting', 'sync_sound_card', 'sync_drift', 'sync_tc_jam', 'sync_not_placed', 'sync_group']);
  const SAFETY_KINDS = new Set(['decode_failed', 'decode_warn', 'clearance_withdrawn', 'clearance_invalid', 'gaps_open', 'gaps_at_close']);
  function foldSync(list) {
    const by = new Map(), out = [];
    list.forEach((a) => { if (!/^sync_/.test(a.kind)) return out.push(a); const k = a.card_key || '-'; if (!by.has(k)) { const g = { ...a, kind: 'sync_group', members: [], text: '' }; by.set(k, g); out.push(g); } by.get(k).members.push(a); });
    by.forEach((g) => { g.id = Math.max(...g.members.map((m) => m.id)); g.text = g.members.length === 1 ? g.members[0].text : `Sound sync: ${g.members.length} items. ${g.members.map((m) => m.text).slice(0, 3).join(' ')}`; g.level = 'info'; g.created = g.members[0].created; });
    return out;
  }
  const kindTitle = (k) => (KIND[k] && KIND[k][0]) || String(k || 'Alert').replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase());
  /* needs action = a failure, or something unplugged mid-copy; warnings = level warn; the rest is info */
  const URGENT_KINDS = ['card_removed', 'drive_missing', 'no_drive', 'card_waiting'];
  const urgent = (a) => a.level === 'bad' || URGENT_KINDS.includes(a.kind);
  const group = (a) => urgent(a) ? 'act' : a.level === 'warn' ? 'warn' : 'info';
  /* THE COLOR of the marker.
     Red (bad) is ONLY a real error or failure: a server level 'bad', or something unplugged mid-copy (RED_KINDS). Waiting and
     "needs your choice" rows are info (blue/cyan), warnings amber, ok green. The group ("Needs action") no longer decides the color. */
  const RED_KINDS = ['card_removed', 'drive_missing'];
  const tone = (a) => a.level === 'bad' || RED_KINDS.includes(a.kind) ? 'bad' : a.level === 'warn' ? 'warn' : a.level === 'ok' ? 'ok' : 'info';
  const GROUPS = [['act', 'Needs action'], ['warn', 'Warnings'], ['info', 'Info']];
  const KIND_AGO = (iso) => (typeof KIT !== 'undefined' && KIT.ago ? KIT.ago(iso) : '');
  const ago = KIND_AGO;
  const cap = (n) => n > 99 ? '99+' : String(n);

  const jget = (store, k, d) => { try { const v = JSON.parse(store.getItem(k) || ''); return v == null ? d : v; } catch (e) { return d; } };
  const jset = (store, k, v) => { try { store.setItem(k, JSON.stringify(v)); } catch (e) {} };

  let items = [], readIds = new Set(jget(localStorage, LS_READ, [])), gone = jget(sessionStorage, SS_GONE, []).filter((g) => g && g.a && Date.now() - g.at < UNDO_MS);
  let seen = null, drawer = null, lastHtml = '', undoBar = null, undoTimer = 0, toastEl = null, toastTimer = 0, opener = null;
  const goneIds = () => new Set(gone.map((g) => g.a.id));
  const saveRead = () => jset(localStorage, LS_READ, [...readIds].slice(-400));
  const saveGone = () => jset(sessionStorage, SS_GONE, gone);
  const isRo = () => !!(typeof S !== 'undefined' && S.ro);

  /* ---------- the bell ---------- */
  function paintBell() {
    const b = document.getElementById('alerts-btn'), n = document.getElementById('al-badge'); if (!b || !n) return;
    const unread = items.filter((a) => !readIds.has(a.id) && !(NO_BADGE.has(a.kind) && !urgent(a))), u = unread.length, hot = unread.some(urgent);
    n.textContent = u ? cap(u) : ''; n.hidden = !u; n.classList.toggle('hot', hot);
    b.setAttribute('aria-label', u ? `Alerts, ${u} unread${hot ? ', some need action' : ''}` : items.length ? `Alerts, none unread, ${items.length} open` : 'Alerts, none');
    b.title = 'Alerts (A)';
    b.classList.toggle('has', !!items.length);
  }

  /* ---------- where "Show" goes ---------- */
  const cardKeyOf = (c) => [c.camera, c.card_label, c.roll && 'roll ' + c.roll].filter(Boolean).join(' · ') || c.source_name || 'card';
  function locate(a) {
    if (a.virtual) return null;                                                   /* the link alert has its own Details button */
    if (a.job_id != null && SAFETY_KINDS.has(a.kind) && window.DITSafety) return { clearance: a.job_id, label: 'clearance' };
    const cards = (typeof S !== 'undefined' && S.st && S.st.cards) || [];
    let c = a.job_id != null ? cards.find((x) => x.job_id == a.job_id) : null;
    if (!c && a.card_key) c = cards.find((x) => x.name === a.card_key || x.type === 'card' && cardKeyOf(x) === a.card_key);
    if (c) return { card: c.key, label: 'card' };
    const k = KIND[a.kind]; return k ? { view: k[1], label: k[1] === 'offload' ? 'Offload' : k[1] === 'disks' ? 'Disks' : k[1] === 'setup' ? 'Setup' : k[1] === 'system' ? 'System' : k[1] === 'reports' ? 'Reports' : 'page' } : null;
  }
  async function go(a) {
    const t = locate(a); if (!t) return;
    markRead([a.id]); close(true);
    if (t.clearance) { DITSafety.open(t.clearance); return; }
    if (t.view) { await show(t.view); return; }
    if (S.view !== 'offload') await show('offload');
    let el = null;
    for (let i = 0; i < 60 && !el; i++) { el = $(`.dc[data-key="${CSS.escape(t.card)}"]`); if (!el) await new Promise((r) => setTimeout(r, 50)); }
    if (!el) { toast('That card is not on screen any more.'); return; }
    el.scrollIntoView({ block: 'center', behavior: matchMedia('(prefers-reduced-motion:reduce)').matches ? 'auto' : 'smooth' });
    const land = () => { const n = $(`.dc[data-key="${CSS.escape(t.card)}"]`); if (!n) return; n.classList.add('al-flash'); n.setAttribute('tabindex', '-1'); n.focus({ preventScroll: true }); };
    land();
    /* the page rebuilds / re-wraps its sections when the drawer leaves the DOM (sections.js): put focus and the flash back if that moved the card */
    [300, 700].forEach((ms) => setTimeout(() => { const n = $(`.dc[data-key="${CSS.escape(t.card)}"]`); if (n && document.activeElement !== n && (document.activeElement === document.body || !document.activeElement)) land(); }, ms));
    setTimeout(() => $$('.al-flash').forEach((n) => n.classList.remove('al-flash')), 2400);
  }

  /* ---------- read / dismiss / undo ---------- */
  function markRead(ids) { ids.forEach((i) => readIds.add(i)); saveRead(); refresh(); }
  function markAllRead() { markRead(items.map((a) => a.id)); }
  async function dismissMany(list) {
    list = list.filter((a) => !a.virtual).flatMap((a) => a.members || [a]);          /* a folded sound-sync row dismisses every alert it holds; the link alert is never dismissed, it ends when the Mac is back */
    if (!list.length) return;
    const res = await Promise.allSettled(list.map((a) => api(`/alert/${a.id}/dismiss`, {})));
    const ok = list.filter((_, i) => res[i].status === 'fulfilled');
    ok.forEach((a) => { readIds.add(a.id); gone = gone.filter((g) => g.a.id !== a.id); gone.unshift({ a, at: Date.now() }); });
    gone = gone.slice(0, 60); saveGone(); saveRead();
    items = items.filter((a) => !ok.some((o) => o.id === a.id)); refresh();
    if (ok.length) say(ok.length === 1 ? 'Alert dismissed.' : `${ok.length} alerts dismissed.`, ok);
    if (ok.length < list.length) toast(`${list.length - ok.length} could not be dismissed.`, 5000);
    if (typeof poll === 'function') poll();
  }
  async function restoreMany(list) {
    const res = await Promise.allSettled(list.map((a) => api(`/alert/${a.id}/restore`, {})));
    const back = list.filter((_, i) => res[i].status === 'fulfilled' && res[i].value && res[i].value.restored !== false);
    gone = gone.filter((g) => !list.some((a) => a.id === g.a.id)); saveGone();
    clearSay(); refresh();
    if (typeof poll === 'function') await poll();
    const n = back.length; toast(n ? (n === 1 ? 'Alert brought back.' : `${n} alerts brought back.`) : 'Nothing to bring back: the same alert is already open.', 3500);
  }
  /* the in-page Undo bar inside the drawer (no native dialogs) */
  function say(text, list) {
    clearSay(); if (!drawer) return;
    const bar = document.createElement('div'); bar.className = 'al-undo'; bar.setAttribute('role', 'status');
    bar.innerHTML = `<span>${esc(text)}</span><button type="button" class="al-b" data-al="undo">${list.length > 1 ? 'Undo all' : 'Undo'}</button>`;
    bar.querySelector('button').addEventListener('click', () => restoreMany(list));
    drawer.panel.appendChild(bar); undoBar = bar;       /* overlaid on the bottom of the panel (position:absolute): the list never moves when it appears or goes */ undoTimer = setTimeout(clearSay, 9000);
  }
  function clearSay() { clearTimeout(undoTimer); if (undoBar) undoBar.remove(); undoBar = null; }

  /* ---------- the drawer ---------- */
  function rowHtml(a) {
    const unread = !readIds.has(a.id), t = locate(a), src = a.card_key || kindTitle(a.kind);
    return `<li class="al-row${unread ? ' unread' : ''}" data-id="${a.id}" data-lv="${group(a)}" data-tone="${tone(a)}">
      <span class="al-sw" aria-hidden="true"></span>
      <div class="al-main">
        <div class="al-top"><b class="al-src">${esc(src)}</b>${a.card_key ? `<span class="al-kind">${esc(kindTitle(a.kind))}</span>` : ''}${window.delChip ? window.delChip(a) : ''}<span class="al-new">New</span><time class="al-t" datetime="${esc(a.created || '')}" title="${esc(a.created || '')}">${esc(ago(a.created))}</time></div>
        <p class="al-msg">${esc(a.text)}</p>
        <div class="al-act">${t ? `<button type="button" class="al-b" data-al="show" data-id="${a.id}" aria-label="Show ${esc(src)}">Show</button>` : ''}${a.virtual ? `<button type="button" class="al-b" data-al="linkdetails" data-id="${a.id}">Details</button>` : isRo() ? '' : `<button type="button" class="al-b" data-al="dismiss" data-id="${a.id}" aria-label="Dismiss: ${esc(src)}">Dismiss</button>`}</div>
      </div></li>`;
  }
  function goneHtml() {
    gone = gone.filter((g) => Date.now() - g.at < UNDO_MS); if (!gone.length) return '';
    return `<details class="al-gone"${drawer && drawer.goneOpen ? ' open' : ''}><summary>Recently dismissed (${gone.length})</summary><ul class="al-list">${gone.map((g) => `<li class="al-row dim" data-id="${g.a.id}"><span class="al-sw" aria-hidden="true"></span><div class="al-main"><div class="al-top"><b class="al-src">${esc(g.a.card_key || kindTitle(g.a.kind))}</b><time class="al-t">dismissed ${esc(KIND_AGO(new Date(g.at).toISOString().slice(0, 19)))}</time></div><p class="al-msg">${esc(g.a.text)}</p>${isRo() ? '' : `<div class="al-act"><button type="button" class="al-b" data-al="restore" data-id="${g.a.id}">Undo</button></div>`}</div></li>`).join('')}</ul></details>`;
  }
  function bodyHtml() {
    const parts = GROUPS.map(([g, label]) => {
      const rows = items.filter((a) => group(a) === g); if (!rows.length) return '';
      return `<section class="al-sec" aria-labelledby="al-h-${g}"><h3 id="al-h-${g}">${label} <span class="al-n">${rows.length}</span></h3><ul class="al-list">${rows.map(rowHtml).join('')}</ul></section>`;
    }).join('');
    const empty = items.length ? '' : `<div class="al-empty"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg><b>No alerts</b><span>Nothing needs your attention. New warnings and failures appear here.</span></div>`;
    return empty + parts + goneHtml();
  }
  function subText() {
    const a = items.filter((x) => group(x) === 'act').length, w = items.filter((x) => group(x) === 'warn').length, i = items.length - a - w;
    return items.length ? [a && `${a} need${a === 1 ? 's' : ''} action`, w && `${w} warning${w === 1 ? '' : 's'}`, i && `${i} info`].filter(Boolean).join(' · ') : 'All clear';
  }
  function refresh() {
    paintBell(); if (!drawer) return;
    const p = drawer.panel, body = p.querySelector('.al-body'), html = bodyHtml(), sub = subText();
    p.querySelector('[data-al-sub]').textContent = sub;
    const none = !items.length, ro = isRo();
    const mr = p.querySelector('[data-al="markall"]'), da = p.querySelector('[data-al="dismissall"]');
    mr.disabled = !items.some((a) => !readIds.has(a.id)); da.disabled = none || items.every((a) => a.virtual); da.hidden = ro;
    if (html === lastHtml) return; lastHtml = html;
    const ae = document.activeElement, keep = ae && body.contains(ae) ? { al: ae.dataset.al, id: ae.dataset.id } : null, top = body.scrollTop;
    body.innerHTML = html; body.scrollTop = top;
    if (keep) {
      const same = body.querySelector(`[data-al="${keep.al}"][data-id="${keep.id}"]`) || body.querySelector('[data-al="dismiss"],[data-al="show"],[data-al="restore"]') || p.querySelector('[data-al-x]');
      if (same) same.focus({ preventScroll: true });
    }
  }
  function open(from) {
    if (drawer) return;
    opener = from || document.activeElement; clearToast();
    const root = document.createElement('div'); root.className = 'al-drw'; root.id = 'al-drw';
    root.innerHTML = `<div class="al-scrim" data-al-x></div><aside class="al-panel" role="dialog" aria-modal="true" aria-labelledby="al-title">
      <header><div class="al-head"><h2 id="al-title" tabindex="-1">Alerts</h2><div class="al-sub" data-al-sub></div></div><button type="button" class="al-x" data-al-x aria-label="Close alerts">&times;</button></header>
      <div class="al-bar"><button type="button" class="al-b" data-al="markall">Mark all read</button><button type="button" class="al-b" data-al="dismissall">Dismiss all</button></div>
      <div class="al-body"></div></aside>`;
    document.body.appendChild(root);
    const app = $('.app'); if (app) app.setAttribute('inert', '');
    drawer = { root, panel: root.querySelector('.al-panel'), goneOpen: false };
    drawer.panel.addEventListener('click', onClick);
    drawer.root.addEventListener('click', (e) => { if (e.target.closest('[data-al-x]')) close(); });
    drawer.panel.addEventListener('toggle', (e) => { if (e.target.classList && e.target.classList.contains('al-gone')) drawer.goneOpen = e.target.open; }, true);
    document.addEventListener('keydown', onKey, true);
    document.getElementById('alerts-btn').setAttribute('aria-expanded', 'true');
    lastHtml = ''; refresh();
    requestAnimationFrame(() => root.classList.add('on'));
    drawer.panel.querySelector('#al-title').focus({ preventScroll: true });
  }
  function close(noFocus) {
    if (!drawer) return; const d = drawer; drawer = null; clearSay();
    document.removeEventListener('keydown', onKey, true);
    const app = $('.app'); if (app) app.removeAttribute('inert');
    d.root.classList.remove('on'); const fin = () => d.root.remove();
    if (matchMedia('(prefers-reduced-motion:reduce)').matches) fin(); else setTimeout(fin, 260);
    const bell = document.getElementById('alerts-btn'); bell.setAttribute('aria-expanded', 'false');
    if (noFocus !== true) { const f = opener && document.contains(opener) ? opener : bell; f.focus(); }
  }
  function onClick(e) {
    const b = e.target.closest('[data-al]'); if (!b) return;
    const id = +b.dataset.id, a = items.find((x) => x.id === id), g = gone.find((x) => x.a.id === id);
    switch (b.dataset.al) {
      case 'linkdetails': close(true); if (window.DITMacs && DITMacs.openFor()) return; if (typeof openStatus === 'function') openStatus(true); { const s = document.getElementById('stat'); const f = s && (s.querySelector('button') || s); if (f) f.focus(); } return;
      case 'markall': return markAllRead();
      case 'dismissall': return dismissMany(items.slice());
      case 'dismiss': return a && dismissMany([a]);
      case 'show': return a && go(a);
      case 'restore': return g && restoreMany([g.a]);
    }
  }
  const FOCUSABLE = 'button:not([disabled]),summary,[href],input:not([disabled]),select:not([disabled]),[tabindex]:not([tabindex="-1"])';
  function onKey(e) {
    if (!drawer) return;
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); return; }
    if (e.key === 'Tab') {
      const f = $$(FOCUSABLE, drawer.panel).filter((x) => x.offsetParent !== null || x === document.activeElement); if (!f.length) { e.preventDefault(); return; }
      const first = f[0], last = f[f.length - 1], at = document.activeElement;
      if (e.shiftKey && (at === first || !drawer.panel.contains(at) || at.id === 'al-title')) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && (at === last || !drawer.panel.contains(at))) { e.preventDefault(); first.focus(); }
    }
  }

  /* ---------- the toast: ONE compact message for a NEW alert that needs action now ---------- */
  function clearToast() { clearTimeout(toastTimer); if (toastEl) { toastEl.classList.remove('on'); const t = toastEl; setTimeout(() => t.remove(), 220); toastEl = null; } }
  function showToast(list) {
    if (drawer) return;
    clearToast();
    list = list.slice().sort((p, q) => (q.level === 'bad') - (p.level === 'bad') || q.id - p.id);      /* the failure first, then the newest */
    const a = list[0], more = list.length - 1, src = a.card_key || kindTitle(a.kind);
    const t = document.createElement('div'); t.className = 'al-toast'; t.dataset.tone = tone(a); t.setAttribute('role', 'alert');
    t.innerHTML = `<span class="al-sw" aria-hidden="true"></span><div class="al-tx"><b>${esc(kindTitle(a.kind))}${a.card_key ? ' · ' + esc(a.card_key) : ''}</b><span>${esc(a.text)}${more > 0 ? ` (+${more} more)` : ''}</span></div><button type="button" class="al-b" data-t="view">View</button><button type="button" class="al-x" data-t="x" aria-label="Close this message">&times;</button>`;
    document.body.appendChild(t); toastEl = t; requestAnimationFrame(() => t.classList.add('on'));
    t.addEventListener('click', (e) => { const k = e.target.closest('[data-t]'); if (!k) return; if (k.dataset.t === 'view') open(document.getElementById('alerts-btn')); else clearToast(); });
    const arm = () => { clearTimeout(toastTimer); toastTimer = setTimeout(clearToast, TOAST_MS); };
    t.addEventListener('pointerenter', () => clearTimeout(toastTimer)); t.addEventListener('pointerleave', arm); t.addEventListener('focusin', () => clearTimeout(toastTimer)); t.addEventListener('focusout', arm);
    arm();
  }

  /* ---------- the link alert (UI2) ----------
     The banner is gone; the header icon turns red (repl.js) and THIS alert
     says why. It is raised when the other Mac goes away (repl.js gives the line only after the Mac has been gone for a minute, so a blip is not an alert), kept out of Dismiss (nothing to dismiss), and resolves by itself when the Mac
     is back (an unread one disappears, a read one is forgotten, so the next time is new again). "Details" opens the same link panel the icon opens. Same for "sync paused: different versions". */
  const VID = 2147483000, AWAY_MS = 8000;
  let base = [], linkAlert = null, awayTimer = 0;
  const vrow = () => ({ id: VID, kind: linkAlert.kind, level: linkAlert.level, text: linkAlert.text, created: linkAlert.created, card_key: '', virtual: true });
  function merge() { items = linkAlert ? [vrow(), ...base] : base.slice(); }
  function onLink(info) {
    clearTimeout(awayTimer);
    const set = () => {
      linkAlert = { kind: info.state === 'away' ? 'link_away' : 'link_paused', level: info.state === 'paused' && /superseded|no role|role yet/i.test(info.line) ? 'bad' : 'warn', text: info.line, created: new Date().toISOString() };
      merge(); const fresh = linkAlert.level === 'bad' ? [vrow()] : []; if (seen && fresh.length && !seen.has(VID)) { seen.add(VID); showToast(fresh); } refresh();
      if (typeof S !== 'undefined' && S.view === 'alerts' && typeof show === 'function') show('alerts');
    };
    if (!info.line || (info.state !== 'away' && info.state !== 'paused')) {
      if (linkAlert) { linkAlert = null; readIds.delete(VID); saveRead(); if (seen) seen.delete(VID); merge(); refresh(); if (typeof S !== 'undefined' && S.view === 'alerts' && typeof show === 'function') show('alerts'); }
      return;
    }
    if (linkAlert) { if (linkAlert.text === info.line) return; return set(); }
    if (info.state === 'away' && !info.waited) awayTimer = setTimeout(set, AWAY_MS); else set();       /* with the per-Mac code (waited) repl.js already held the line back for a minute; without it (older server) the 8 s timer stays */
  }
  document.addEventListener('dit-link', (e) => onLink(e.detail));
  if (window.__link) onLink(window.__link);

  /* ---------- state in ---------- */
  function onState() {
    const st = typeof S !== 'undefined' ? S.st : null; if (!st || !Array.isArray(st.alerts)) return;
    const hide = goneIds(); gone = gone.filter((g) => Date.now() - g.at < UNDO_MS);
    base = foldSync(st.alerts.filter((a) => !hide.has(a.id))).sort((p, q) => q.id - p.id); merge();
    const fresh = items.filter((a) => seen && !seen.has(a.id));
    if (!seen) seen = new Set();                                                   /* the first state after load only seeds: nothing that was already there is "new" */
    items.forEach((a) => seen.add(a.id));
    const hot = fresh.filter(urgent); if (hot.length) showToast(hot);
    refresh();
  }

  /* ---------- hooks into the page ---------- */
  document.addEventListener('click', (e) => { const b = e.target.closest && e.target.closest('#alerts-btn'); if (b) { drawer ? close() : open(b); } });
  document.addEventListener('keydown', (e) => {
    if (e.key !== 'a' && e.key !== 'A' || e.ctrlKey || e.metaKey || e.altKey || drawer) return;
    const t = e.target, tag = t && t.tagName; if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (t && t.isContentEditable)) return;
    if (document.querySelector('.plyr, .dlg-bg, .drw.on')) return;                /* the player and other layers own the keyboard */
    e.preventDefault(); open(document.getElementById('alerts-btn'));
  });
  setInterval(() => { if (drawer && !document.hidden) refresh(); }, 30000);          /* "5 min ago" moves on while the drawer stays open */
  /* poll(): every state refresh feeds the drawer. banner(): the old inline banners are gone; this removes the host element the Offload page still creates. */
  if (typeof poll === 'function') { const p0 = window.poll; window.poll = async function () { const r = await p0.apply(this, arguments); try { onState(); } catch (e) { console.error(e); } return r; }; }
  window.banner = function () { const b = document.getElementById('banner'); if (b) b.remove(); };
  window.DITAlerts = { tone, group, open: () => open(document.getElementById('alerts-btn')), close, items: () => items.slice(), virtual: () => (linkAlert ? [vrow()] : []), unread: () => items.filter((a) => !readIds.has(a.id)).length };
  paintBell();
})();
