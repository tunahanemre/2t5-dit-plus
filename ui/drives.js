'use strict';
/* "Every drive asks once" for 2T5 DIT+.
   A drive seen for the first time (cards included) waits for ONE click before the app touches it. This file is the prompt, the remembered list in Setup -> Drives, and the
   "when a remembered card is inserted" setting. Uses $, $$, esc, fb, S, api, act, poll, toast, undoMsg, VIEWS (app.js).
   Contract (feature/drive-ask-once; every route below is mocked in tests/ui_drives.py until it lands):
     /api/state                          drives_pending: N  (a number; its presence tells this file the feature exists, so an older server is never asked for a missing route)
                                         settings.card_start: "auto" | "ask"
     GET  /api/drives/pending            [{drive_key, name, mount, size, fs, suggestion: card|target|ignore, why, card_family?, seen_at,
                                           target_allowed?: false (+ target_blocked_why?) -> the backup-drive choice is disabled and the reason shown
                                           card_allowed?: false (+ card_blocked_why?)   -> the "Copy this card" choice is hidden and the reason shown,
                                           kind?: "start" (a remembered card waits for its Copy click, card_start = ask), camera?}]
     POST /api/drives/{drive_key}/choose {role: card|target|ignore}      (also used to change the role of a remembered drive)
     POST /api/drives/{drive_key}/start  {}                             (the Copy click of a remembered card)
     GET  /api/drives/known              [{drive_key, name, size, fs, role, chosen_at, attached, card_allowed?, card_blocked_why?}]
     POST /api/drives/{drive_key}/forget {}                             (Undo of a choice is this call)
   Look A: no radius, no one-sided stripe (drives.css). Keyboard: the suggested button has focus and Enter picks it; Tab stays inside; Esc = Decide later. */
(() => {
  const ROLES = { card: 'Copy this card', target: 'Use as a backup drive', ignore: 'Ignore this drive', off_limits: 'Off limits' };
  const SUB = { card: 'Its files are copied to your backup drives. Nothing is written to the card.', target: 'Offloads are copied onto it.', ignore: 'The app will not touch it. You can change this later in Setup.', off_limits: 'The app never reads, scans, copies to or writes it.' };
  const DONE = { card: 'will be copied as a camera card', target: 'will be used as a backup drive', ignore: 'is ignored. The app will not touch it', off_limits: 'is set to Off limits. The app never reads it' };
  const WORD = { card: 'Camera card', target: 'Backup drive', ignore: 'Ignored', off_limits: 'Off limits' };
  const BLOCK_DEFAULT = 'This is an archive drive, so it can never be a camera card.';
  let perr = '', list = [], later = false, lastCount = null, lastFetch = 0, busy = false, sigShown = '', opener = null, known = null, deferredSig = '', shownAt = 0;
  const isTyping = (el) => !!el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT' || el.isContentEditable);
  /* The choice is taken on this Mac's own address. state.drive_choice (new) says so; an older server only has read_only. */
  const roD = () => !!(S.st && 'drive_choice' in S.st ? S.st.drive_choice === false : S.ro);
  const ok = () => !!(S.st && 'drives_pending' in S.st);
  const cardOk = (d) => d.card_allowed !== false;
  const tgtOk = (d) => d.target_allowed !== false;                       /* absent field (older server) = allowed, as before */
  const TGT_DEFAULT = "This drive is Off limits or is this Mac's system disk, so it cannot be a backup drive. Change its role in the Drives tab first.";
  const defOf = (d) => d.kind === 'start' ? 'card' : ((d.suggestion === 'card' && !cardOk(d)) || (d.suggestion === 'target' && !tgtOk(d))) ? 'ignore' : (d.suggestion || '');
  const meta = (d) => [d.size != null ? fb(d.size) : '', d.fs || ''].filter(Boolean).join(' · ');

  /* ---------- drives without a role: tiles in "Cards and drives" ----------
     A drive that has no role yet is a tile of its own in the Offload page's "Cards and drives" section: plain facts (name, size, format) and the role buttons right on it. Nothing is suggested, picked or
     asked for it, except camera media (a drive the app detects as a camera card), which says so. When a role is set the tile stays where it is and its buttons become the role chip with Change
     (no layout jump). A refusal he can overrule keeps its message ONCE in the tile with ONE button for the second step. */
  const done = new Map();                                   /* key -> role set in this session: the tile stays as a chip until the page is reloaded */
  const edit = new Set();                                   /* keys whose "Change" was pressed: buttons again */
  const msg = new Map();                                    /* key -> { text, conf: {role, flag, label} } */
  let sigTiles = '';
  const tileBtns = (d) => (d.kind === 'start'
    ? `<button type="button" class="btn pri" data-dvt-role="card" data-key="${esc(d.drive_key)}">Copy this card</button>`
    : ['card', 'target', 'ignore', 'off_limits'].filter((r) => r !== 'card' || cardOk(d)).map((r) => `<button type="button" class="btn" data-dvt-role="${r}" data-key="${esc(d.drive_key)}"${r === 'target' && !tgtOk(d) ? ' disabled' : ''}>${WORD[r]}</button>`).join(''));
  function tileHtml(d) {
    const k = d.drive_key, role = done.get(k), m = msg.get(k);
    const camera = d.suggestion === 'card' || d.kind === 'start';
    const facts = [meta(d), d.mount ? '<span class="mono">' + esc(d.mount) + '</span>' : ''].filter(Boolean).join(' · ');
    const why = camera ? `<p class="muted small dvt-why">${d.kind === 'start' ? 'A camera card you chose to copy before. Nothing is copied until you click.' : esc(d.why || 'It looks like a camera card.')}</p>` : '';
    const blockT = !tgtOk(d) && d.kind !== 'start' ? `<p class="muted small" role="note" data-tgt-why>${esc(d.target_blocked_why || TGT_DEFAULT)}</p>` : '';
    const blockC = !cardOk(d) && d.kind !== 'start' ? `<p class="muted small" role="note">${esc(d.card_blocked_why || BLOCK_DEFAULT)}</p>` : '';
    const ctl = (role && !edit.has(k)) ? `<span class="chip ok">${esc(WORD[role] || role)}</span> <button type="button" class="btn ghost" data-dvt-change data-key="${esc(k)}">Change</button>`
      : `<div class="dvt-btns" role="group" aria-label="Role of ${esc(d.name)}">${tileBtns(d)}</div>`;
    const err = m ? `<p class="dv-err" role="alert">${esc(m.text)}</p>${m.conf ? `<button type="button" class="btn" data-dvt-confirm data-key="${esc(k)}">${esc(m.conf.label || 'Do it anyway')}</button>` : ''}` : '';
    return `<div class="panel dvt" data-dvt="${esc(k)}"><div class="dvt-h"><b class="dvt-name">${esc(d.name)}</b><span class="muted small dvt-facts">${facts}</span></div>${why}${blockT}${blockC}<div class="dvt-ctl">${ctl}</div><div class="dvt-err" aria-live="polite">${err}</div>${roD() ? '<p class="muted small" data-dv-ro>This page is read-only from here. Open DIT+ on the Mac this drive is plugged into to choose.</p>' : ''}</div>`;
  }
  function paintTiles() {
    const h = $('#cards-h'); if (!h) return;
    let box = $('#dv-tiles');
    const items = list.slice();
    const sig = items.map((d) => d.drive_key + '|' + (done.get(d.drive_key) || '') + '|' + (edit.has(d.drive_key) ? 'e' : '') + '|' + ((msg.get(d.drive_key) || {}).text || '')).join('~') + (roD() ? 'ro' : '');
    if (!items.length && !done.size) { if (box) box.remove(); sigTiles = ''; return; }
    if (!box) { box = document.createElement('div'); box.className = 'grid'; box.id = 'dv-tiles'; h.insertAdjacentElement('afterend', box); sigTiles = ''; }
    if (sig === sigTiles) return;
    sigTiles = sig;
    const keep = items.map((d) => d.drive_key);
    const stay = [...done.keys()].filter((k) => !keep.includes(k)).map((k) => (box.__last || {})[k]).filter(Boolean);      /* a tile whose role was just set stays in place as a chip */
    const all = [...items, ...stay];
    box.__last = Object.fromEntries(all.map((d) => [d.drive_key, d]));
    box.innerHTML = all.map(tileHtml).join('');
    try { box.style.minHeight = ''; localStorage.setItem('dit-dvt-h', JSON.stringify({ n: all.length, h: box.offsetHeight })); } catch (e) {}      /* the measured height is the next page's reservation */
  }
  /* NO LAYOUT SHIFT (DIT-ST-02): the state already says how many drives wait for a role; the box is made at once at the height those tiles had last time, so the cards under it do not jump when they arrive */
  window.__dvReserve = () => {
    try {
      const n = (S.st && S.st.drives_pending) | 0, h = $('#cards-h'); if (!n || !h || $('#dv-tiles')) return;
      let est = n * 200; try { const m = JSON.parse(localStorage.getItem('dit-dvt-h') || 'null'); if (m && m.n === n && m.h > 0) est = m.h; } catch (e) {}
      const box = document.createElement('div'); box.className = 'grid'; box.id = 'dv-tiles'; box.style.minHeight = est + 'px'; h.insertAdjacentElement('afterend', box);
    } catch (e) {}
  };
  async function fetchPending() {
    lastFetch = Date.now();
    try { const r = await fetch('/api/drives/pending'); if (!r.ok) throw 0; const j = await r.json(); list = (Array.isArray(j) ? j : j.drives || j.pending || []).slice().sort((a, b) => (a.seen_at || '').localeCompare(b.seen_at || '')); }
    catch (e) { return; }
    paintTiles();
  }
  function tick() {
    if (!ok() || document.hidden) return;                  /* a hidden tab does not poll; visibilitychange below catches up at once */
    const n = S.st.drives_pending | 0;
    if (n !== lastCount || (n > 0 && Date.now() - lastFetch > 8000)) { lastCount = n; fetchPending(); } else paintTiles();
  }
  setInterval(tick, 1200);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) tick(); });

  async function setTile(key, role, flag) {
    if (busy || roD()) return; busy = true; msg.delete(key); sigTiles = '';
    const d = list.find((x) => x.drive_key === key) || ($('#dv-tiles') && $('#dv-tiles').__last || {})[key];
    try {
      if (d && d.kind === 'start') { await api('/drives/' + encodeURIComponent(key) + '/start', {}); toast(d.name + ': copying started'); }
      else {
        const res = await api('/drives/' + encodeURIComponent(key) + '/choose', flag ? { role, [flag]: true } : { role });
        done.set(key, role); edit.delete(key);
        if (d) undoMsg(d.name + ' ' + DONE[role] + '.', async () => { await api('/drives/' + encodeURIComponent(key) + '/forget', {}); done.delete(key); await refresh(); }, d.name + ' is forgotten. It will ask again.', 8000);
        if (res && res.role === 'card' && window.DITNewCard) { busy = false; paintTiles(); poll().then(() => DITNewCard.go(res.card_key)); return; }
      }
    } catch (e) { msg.set(key, { text: e.message || 'That did not work.', conf: e.confirm ? { role, flag: e.confirm, label: e.confirmLabel } : null }); }      /* the message shows ONCE, in the tile; never a toast as well */
    busy = false; paintTiles(); poll(); if (known) refreshKnown();
  }
  async function refresh() { lastFetch = 0; lastCount = null; await poll(); await fetchPending(); if (known) refreshKnown(); }

  document.addEventListener('click', (e) => {
    const b = e.target.closest && e.target.closest('#dv-tiles button'); if (!b) return;
    e.preventDefault();
    if (b.dataset.dvtRole) setTile(b.dataset.key, b.dataset.dvtRole, '');
    else if (b.hasAttribute('data-dvt-change')) { edit.add(b.dataset.key); sigTiles = ''; paintTiles(); }
    else if (b.hasAttribute('data-dvt-confirm')) { const m = msg.get(b.dataset.key); if (m && m.conf) setTile(b.dataset.key, m.conf.role, m.conf.flag); }
  });

  /* ---------- Setup -> Drives ---------- */
  const normName = (s) => String(s || '').trim().replace(/\s+/g, ' ').toUpperCase();
  const API2UI = { target: 'backup', card: 'card', ignore: 'ignore', off_limits: 'off_limits' };
  const UI_LABEL = { backup: 'Backup drive', card: 'Camera card', ignore: 'Ignored', off_limits: 'Off limits', system: "This Mac's system disk", choose: 'Choose' };
  let visitPin = null;                                      /* keeps rows in place (even Off limits / Ignore) until the next visit to the Drives tab */
  function beginVisit() { visitPin = null; }
  const when = (t) => { try { const d = new Date(String(t).replace(' ', 'T')); return isNaN(d) ? (t || '') : d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' }); } catch (e) { return t || ''; } };
  function knownHtml() {
    const cs = S.st && S.st.settings && S.st.settings.card_start;
    const dis = S.ro ? 'disabled' : '';
    const sysIgnored = (S.st && Array.isArray(S.st.system_ignored)) ? S.st.system_ignored : [];
    const startBox = cs === undefined ? '' : `<fieldset class="dv-fs"><legend>When a card I chose before is inserted</legend>
      <label class="chk"><input type="radio" name="dv-cs" value="ask" ${cs !== 'auto' ? 'checked' : ''} ${dis}> Wait until I press Start (default)</label>
      <label class="chk"><input type="radio" name="dv-cs" value="auto" ${cs === 'auto' ? 'checked' : ''} ${dis}> Start copying by itself as soon as the card and the backup drives are ready</label>
      <div class="muted small">With the default, nothing is copied until you press Start offload. Turn the second option on only if you want a card to start the moment it is ready.</div></fieldset>`;
    const cf = S.st && S.st.settings ? S.st.settings.card_format_allowed : undefined;      /* an older server does not send it: no switch */
    const cardFmtBox = cf === undefined ? '' : `<fieldset class="dv-fs" id="dv-cardfmt"><legend>Formatting camera cards</legend>
      <label class="chk"><input type="checkbox" name="dv-cf" ${cf === true ? 'checked' : ''} ${dis}> Allow formatting camera cards in the app</label>
      <div class="muted small">Cards are normally formatted on the camera.</div></fieldset>`;
    /* every drive the app knows (GET /api/drives/all): plugged in and not, any role. An older server only has /drives/known (the old shape is mapped here). */
    const API = { backup: 'target', card: 'card', ignore: 'ignore', off_limits: 'off_limits', choose: '', system: '' };
    const norm = (d) => d.key !== undefined ? d : { key: d.drive_key, name: d.name, role: d.role === 'target' ? 'backup' : d.role, plugged_in: !!d.attached, capacity: d.size, free: null, last_seen: d.last_seen, group: d.role === 'ignore' ? 'other' : 'main',
      card_allowed: d.card_allowed, card_blocked_why: d.card_blocked_why, selectable_as_target: d.target_allowed !== false, why: d.target_allowed === false ? d.target_blocked_why : null, can_change_role: true, format_protected: null, chosen_at: d.chosen_at };
    const cardAllowed = (d) => d.card_allowed !== false;
    const roleLine = (d) => {
      const bits = [d.plugged_in ? 'Plugged in' : d.state === 'unmounted' ? 'Connected, not mounted' : 'Not plugged in' +(d.last_seen ? ' · last seen ' + when(d.last_seen) + (d.last_seen_mac && d.last_seen_mac !== 'this Mac' ? ' on ' + d.last_seen_mac : '') : '')];
      if (d.capacity) bits.push(fb(d.capacity));
      if (d.chosen_at) bits.push('chosen ' + when(d.chosen_at));
      if (d.free != null) bits.push(fb(d.free) + ' free' + (d.free_is_last_known ? ' when last seen' + (d.free_at ? ' ' + when(d.free_at) : '') : ''));
      if (d.format_protected === true) bits.push('format-protected'); else if (d.format_protected === false) bits.push('can be formatted only by the Format steps');
      if ((d.assigned || []).length) bits.push(d.assigned.join(', '));
      return bits.join(' · ');
    };
    const rowHtml = (d) => {
      const key = esc(d.key), label = UI_LABEL[d.role] || d.role;
      const btns = d.can_change_role === false ? '' : `<div class="dv-role" role="group" aria-label="Role of ${esc(d.name)}">${['card', 'target', 'ignore', 'off_limits'].map((r) => { const cur = (API[d.role] === r), off = r === 'card' && !cardAllowed(d); return `<button type="button" class="btn${cur ? ' pri' : ''}" data-dv-set="${r}" data-key="${key}" data-cur="${esc(d.role)}" data-name="${esc(d.name)}" aria-pressed="${cur}" ${off || S.ro ? 'disabled' : ''} ${off ? `title="${esc(d.card_blocked_why || BLOCK_DEFAULT)}"` : ''}>${WORD[r]}</button>`; }).join('')}</div>`;
      return `<div class="dv-row" data-key="${key}" data-role="${esc(d.role)}"><div class="dv-rn"><b>${esc(d.name)}</b> <span class="chip${d.role === 'backup' ? ' ok' : ''}">${esc(label)}</span><span class="muted small">${esc(roleLine(d))}</span>${d.why ? `<span class="${d.role === 'off_limits' || d.role === 'system' ? 'muted small' : 'dv-block'}" role="note" data-why>${esc(d.why)}</span>` : ''}${d.role === 'off_limits' ? '<span class="muted small" data-offlimits>Off limits: nothing about this drive is read.</span>' : ''}</div>
        ${btns}<span class="dv-warn small" data-dv-warn="${key}" hidden role="alert"></span>
        ${d.mountable && d.state === 'unmounted' ? `<button type="button" class="btn" data-dv-mount="${key}" data-name="${esc(d.name)}" ${S.ro ? 'disabled' : ''}>Mount</button>` : ''}
        ${d.can_change_role === false || !String(d.key).startsWith('k') ? '' : `<button type="button" class="btn dng" data-dv-forget="${key}" data-name="${esc(d.name)}" ${S.ro ? 'disabled' : ''}>Forget</button>`}</div>`;
    };
    const allRaw = (known || []).map(norm);
    if (!visitPin && allRaw.length) {
      visitPin = { group: new Map(), order: new Map(), byName: new Map() };
      allRaw.forEach((d, idx) => {
        const g = d.group === 'other' ? 'other' : 'main';
        visitPin.group.set(d.key, g); visitPin.order.set(d.key, idx);
        const nm = normName(d.name); if (nm && !visitPin.byName.has(nm)) visitPin.byName.set(nm, { group: g, order: idx });
      });
    }
    const grpOf = (d) => {
      if (!visitPin) return d.group === 'other' ? 'other' : 'main';
      if (visitPin.group.has(d.key)) return visitPin.group.get(d.key);
      const byN = visitPin.byName.get(normName(d.name));
      return byN ? byN.group : (d.group === 'other' ? 'other' : 'main');
    };
    const ordOf = (d, idx) => {
      if (!visitPin) return idx;
      if (visitPin.order.has(d.key)) return visitPin.order.get(d.key);
      const byN = visitPin.byName.get(normName(d.name));
      return byN ? byN.order : 1e6 + idx;
    };
    const all = allRaw.map((d, idx) => ({ d, idx })).sort((a, b) => ordOf(a.d, a.idx) - ordOf(b.d, b.idx)).map((x) => x.d);
    const main = all.filter((d) => grpOf(d) !== 'other'), other = all.filter((d) => grpOf(d) === 'other');
    const otherHtml = other.length ? `<details class="dv-other" data-dv-other${window.__dvOtherOpen ? ' open' : ''}><summary>Other drives (${other.length}): ignored, off limits and system disks. Visible, not offered as backup targets.</summary><div class="dv-list">${other.map(rowHtml).join('')}</div></details>` : '';
    return `${startBox}${cardFmtBox}${main.length ? `<div class="dv-list">${main.map(rowHtml).join('')}</div>` : '<div class="muted">No drive is remembered yet. A new drive asks you once, then it is listed here.</div>'}${otherHtml}<div class="muted small">Every role is yours to set here. Forget makes a drive ask again the next time it is plugged in.</div>`;
  }
  async function refreshKnown() {
    const p = $('#dv-panel'); if (!p) return;
    try {
      let r = await fetch('/api/drives/all?fresh=1', { cache: 'no-store' }); if (!r.ok) r = await fetch('/api/drives/known', { cache: 'no-store' });
      if (!r.ok) throw new Error(r.statusText); const j = await r.json(); known = Array.isArray(j) ? j : j.drives || j.pending || [];
    }
    catch (e) { known = null; p.innerHTML = `<div class="note bad">The remembered list did not load. <span class="muted">${esc(e.message)}</span></div>`; return; }
    p.innerHTML = knownHtml();
  }
  /* UI round 2: the remembered list moved from Setup to the Drives tab (drives-tab.js renders <div id="dv-panel"> and calls mountKnown). */
  async function mountKnown() {
    const p = $('#dv-panel'); if (!p) return;
    if (!ok()) { p.innerHTML = '<div class="muted">Remembered choices need the updated server.</div>'; return; }
    await refreshKnown();
  }
  function paintDvRow(key, uiRole, apiRole) {
    const row = $(`#dv-panel .dv-row[data-key="${CSS.escape(key)}"]`);
    if (!row) return null;
    const prevRole = row.dataset.role || '';
    const chip = $('.dv-rn .chip', row), prevChip = chip ? [chip.textContent, chip.className] : null;
    const warn = $(`[data-dv-warn="${CSS.escape(key)}"]`, row), prevWarn = warn ? [warn.hidden, warn.innerHTML] : null;
    const btns = $$('button[data-dv-set]', row);
    const prevBtns = btns.map((bt) => [bt.classList.contains('pri'), bt.getAttribute('aria-pressed'), bt.dataset.cur || '', bt.dataset.confirmed || '']);
    row.dataset.role = uiRole;
    if (chip) { chip.textContent = UI_LABEL[uiRole] || uiRole; chip.classList.toggle('ok', uiRole === 'backup'); }
    if (warn) { warn.hidden = true; warn.textContent = ''; }
    btns.forEach((bt) => {
      const on = bt.dataset.dvSet === apiRole;
      bt.classList.toggle('pri', on);
      bt.setAttribute('aria-pressed', String(on));
      bt.dataset.cur = uiRole;
      delete bt.dataset.confirmed;
    });
    return () => {
      const r2 = $(`#dv-panel .dv-row[data-key="${CSS.escape(key)}"]`); if (!r2) return;
      r2.dataset.role = prevRole;
      const c2 = $('.dv-rn .chip', r2); if (c2 && prevChip) { c2.textContent = prevChip[0]; c2.className = prevChip[1]; }
      const w2 = $(`[data-dv-warn="${CSS.escape(key)}"]`, r2); if (w2 && prevWarn) { w2.hidden = prevWarn[0]; w2.innerHTML = prevWarn[1]; }
      $$('button[data-dv-set]', r2).forEach((bt, i) => {
        const pv = prevBtns[i]; if (!pv) return;
        bt.classList.toggle('pri', pv[0]); bt.setAttribute('aria-pressed', pv[1]); bt.dataset.cur = pv[2];
        if (pv[3]) bt.dataset.confirmed = pv[3]; else delete bt.dataset.confirmed;
      });
    };
  }
  function optimisticRole(key, apiRole) {
    const uiRole = API2UI[apiRole] || apiRole;
    let revertKnown = null;
    if (Array.isArray(known)) {
      const idx = known.findIndex((x) => (x.key !== undefined ? x.key : x.drive_key) === key);
      if (idx >= 0) {
        const prev = Object.assign({}, known[idx]);
        known[idx] = Object.assign({}, prev, { role: prev.key !== undefined ? uiRole : apiRole });
        revertKnown = () => { if (Array.isArray(known) && known[idx]) known[idx] = prev; };
      }
    }
    const revertDv = paintDvRow(key, uiRole, apiRole);
    const revertCard = (window.DITDrivesTab && DITDrivesTab.applyOptimistic) ? DITDrivesTab.applyOptimistic(key, apiRole) : null;
    return () => {
      if (revertKnown) revertKnown();
      if (revertDv) revertDv();
      if (revertCard) revertCard();
    };
  }
  document.addEventListener('change', async (e) => {
    if (e.target.name === 'dv-cf') {                                                           /* the card-format switch: the person's click only; a refusal puts the box back and says why */
      const want = !!e.target.checked; const r = await act('/settings', { card_format_allowed: want }, want ? 'Camera cards can be formatted in the app' : 'Camera cards are formatted on the camera');
      if (!r) e.target.checked = !want; const p = $('#dv-panel'); if (p && known) p.innerHTML = knownHtml(); return;
    }
    if (e.target.name !== 'dv-cs') return;
    const v = e.target.value; await act('/settings', { card_start: v }, 'Saved'); const p = $('#dv-panel'); if (p && known) p.innerHTML = knownHtml();
  });
  /* Any role, any time, plugged in or not. A refusal he can overrule (a card layout on a drive he wants as a backup drive) keeps its message in the row with ONE button for the second step;
     any other refusal says exactly what to do (the server's words). No native dialog. */
  async function setRole(key, role, flag) {
    const warn = () => $(`#dv-panel [data-dv-warn="${CSS.escape(key)}"]`);
    const p = $('#dv-panel'), hadFocus = !!(p && document.activeElement && p.contains(document.activeElement));
    const revert = optimisticRole(key, role);
    try {
      await api('/drives/' + encodeURIComponent(key) + '/choose', flag ? { role, [flag]: true } : { role });
      toast('Saved: ' + WORD[role]); await refreshKnown();
      if (window.DITDrivesTab && DITDrivesTab.syncRole) await DITDrivesTab.syncRole();
      if (hadFocus) { const nb = $(`#dv-panel [data-dv-set="${role}"][data-key="${CSS.escape(key)}"]`); if (nb) nb.focus({ preventScroll: true }); }
    } catch (er) {
      revert();
      const w = warn();
      if (w) {
        w.hidden = false; w.textContent = er.message + ' ';
        if (er.confirm) { const bt = document.createElement('button'); bt.type = 'button'; bt.className = 'btn'; bt.textContent = er.confirmLabel || 'Do it anyway'; bt.dataset.dvConfirmKey = key; bt.dataset.dvConfirmRole = role; bt.dataset.dvConfirmFlag = er.confirm; w.appendChild(bt); }
      } else toast(er.message, 5000);
    }
  }
  document.addEventListener('click', async (e) => {
    const b = e.target.closest && e.target.closest('#dv-panel button'); if (!b || S.ro) return;
    if (b.dataset.dvSet) {
      if (b.getAttribute('aria-pressed') === 'true') return;
      if (b.dataset.cur === 'off_limits' && b.dataset.confirmed !== '1') {                 /* leaving Off limits: ONE plain warning line, then his second click takes his choice */
        const w = $(`#dv-panel [data-dv-warn="${CSS.escape(b.dataset.key)}"]`);
        if (w) { w.hidden = false; w.textContent = b.dataset.name + ' is set to Off limits so the app never reads it. Changing this lets the app read it. Click ' + WORD[b.dataset.dvSet] + ' again to confirm.'; }
        b.dataset.confirmed = '1'; return;
      }
      await setRole(b.dataset.key, b.dataset.dvSet, (b.dataset.cur === 'off_limits' && b.dataset.dvSet === 'target') ? 'confirm_leave_off_limits' : '');      /* his second click on the Off limits warning IS the confirmation */
    } else if (b.dataset.dvConfirmKey) {                                                  /* the second step of a refusal he can overrule */
      await setRole(b.dataset.dvConfirmKey, b.dataset.dvConfirmRole, b.dataset.dvConfirmFlag);
    } else if (b.dataset.dvMount) {                                                       /* mount a drive that is connected but not mounted: only on this click */
      b.disabled = true;
      try { const r = await api('/drive/mount', { key: b.dataset.dvMount }); toast((r && r.text) || (b.dataset.name + ' is mounted.')); }
      catch (er) { toast(er.message, 5000); }
      setTimeout(() => { refresh(); }, 900); setTimeout(() => { refresh(); }, 2500);
    } else if (b.dataset.dvForget) {
      try {
        await api('/drives/' + encodeURIComponent(b.dataset.dvForget) + '/forget', {});
        if (visitPin) { visitPin.group.delete(b.dataset.dvForget); visitPin.order.delete(b.dataset.dvForget); visitPin.byName.delete(normName(b.dataset.name)); }
        toast(b.dataset.name + ' is forgotten. It will ask again.'); await refresh();
        if (window.DITDrivesTab && DITDrivesTab.syncRole) await DITDrivesTab.syncRole();
      }
      catch (er) { toast(er.message, 5000); }
    }
  });
  document.addEventListener('toggle', (e) => { if (e.target && e.target.matches && e.target.matches('[data-dv-other]')) window.__dvOtherOpen = e.target.open; }, true);      /* the "Other drives" group stays as he left it across repaints */
  const rowFor = (d) => {
    if (!Array.isArray(known)) return null;
    if (known.length && known[0].key === undefined) return undefined;
    if (d.drive_key) { const byDk = known.find((x) => x.key === d.drive_key); if (byDk) return byDk; }
    const k = String(d.key || '');
    if (k) { const byKey = known.find((x) => x.key === k); if (byKey) return byKey; }
    const ku = k.toUpperCase(), du = d.uuid ? String(d.uuid).toUpperCase() : '';
    const byUuid = (ku && known.find((x) => x.uuid && String(x.uuid).toUpperCase() === ku))
      || (du && known.find((x) => x.uuid && String(x.uuid).toUpperCase() === du));
    if (byUuid) return byUuid;
    const dn = normName(d.name);
    if (dn) { const byName = known.find((x) => !x.uuid && x.role !== 'system' && normName(x.name) === dn); if (byName) return byName; }
    return null;
  };
  window.DITDrives = { refresh, refreshKnown, beginVisit, optimisticRole, rowFor, pending: () => list.slice(), mountKnown, known: () => (known || []).filter((d) => d.drive_key !== undefined || String(d.key).startsWith('k')).map((d) => d.drive_key !== undefined ? d : { drive_key: d.key, name: d.name, size: d.capacity, fs: null, role: d.role === 'backup' ? 'target' : d.role, chosen_at: null, attached: !!d.plugged_in, card_allowed: d.card_allowed, card_blocked_why: d.card_blocked_why, target_allowed: d.selectable_as_target !== false, target_blocked_why: d.why }) };
})();
