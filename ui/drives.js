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
  const ROLES = { card: 'Copy this card', target: 'Use as a backup drive', ignore: 'Ignore this drive' };
  const SUB = { card: 'Its files are copied to your backup drives. Nothing is written to the card.', target: 'Offloads are copied onto it.', ignore: 'The app will not touch it. You can change this later in Setup.' };
  const DONE = { card: 'will be copied as a camera card', target: 'will be used as a backup drive', ignore: 'is ignored. The app will not touch it' };
  const WORD = { card: 'Camera card', target: 'Backup drive', ignore: 'Ignored' };
  const BLOCK_DEFAULT = 'This is an archive drive, so it can never be a camera card.';
  let perr = '', list = [], later = false, lastCount = null, lastFetch = 0, busy = false, sigShown = '', opener = null, known = null, deferredSig = '', shownAt = 0;
  const isTyping = (el) => !!el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT' || el.isContentEditable);
  /* The choice is taken on this Mac's own address. state.drive_choice (new) says so; an older server only has read_only. */
  const roD = () => !!(S.st && 'drive_choice' in S.st ? S.st.drive_choice === false : S.ro);
  const ok = () => !!(S.st && 'drives_pending' in S.st);
  const cardOk = (d) => d.card_allowed !== false;
  const tgtOk = (d) => d.target_allowed !== false;                       /* absent field (older server) = allowed, as before */
  const TGT_DEFAULT = 'This is a system drive, so it can never be a backup drive.';
  const defOf = (d) => d.kind === 'start' ? 'card' : ((d.suggestion === 'card' && !cardOk(d)) || (d.suggestion === 'target' && !tgtOk(d))) ? 'ignore' : (d.suggestion || '');
  const meta = (d) => [d.size != null ? fb(d.size) : '', d.fs || ''].filter(Boolean).join(' · ');

  /* ---------- the prompt ---------- */
  function root() {
    let r = $('#dv-scrim');
    if (!r) { r = document.createElement('div'); r.id = 'dv-scrim'; r.className = 'dv-scrim'; r.hidden = true; document.body.appendChild(r); }
    return r;
  }
  function bar() { return $('#dvbar'); }
  function buttons(d) {
    if (d.kind === 'start') return `<button type="button" class="dv-b dv-def" data-dv-role="card" data-def="1"><b>Copy this card</b><span>Nothing has been copied yet. It starts when you click.</span></button>`;
    const def = defOf(d);
    return ['card', 'target', 'ignore'].filter((r) => r !== 'card' || cardOk(d)).map((r) => `<button type="button" class="dv-b${r === def ? ' dv-def' : ''}" data-dv-role="${r}"${r === def ? ' data-def="1"' : ''}${r === 'target' && !tgtOk(d) ? ' disabled data-blocked="1"' : ''}><b>${ROLES[r]}</b>${r === def ? '<i class="dv-sug">Suggested</i>' : ''}<span>${SUB[r]}</span></button>`).join('');
  }
  function paint() {
    const r = root(), b = bar();
    const n = list.length;
    if (!n) { r.hidden = true; r.innerHTML = ''; sigShown = ''; if (b) b.hidden = true; document.body.classList.remove('dv-open'); if (opener && document.contains(opener)) { try { opener.focus(); } catch (e) {} } opener = null; return; }
    const sig = list.map((d) => d.drive_key + (d.kind || '')).join('|') + '|' + (roD() ? 'ro' : '');
    if (sig !== deferredSig) { later = false; deferredSig = sig; }
    if (later) { r.hidden = true; document.body.classList.remove('dv-open'); sigShown = ''; if (b) { b.hidden = false; $('#dvtext', b).innerHTML = `<b>${n === 1 ? '1 drive is waiting' : n + ' drives are waiting'} for your choice.</b> Nothing is touched until you choose.`; } return; }
    if (b) b.hidden = true;
    const d = list[0], start = d.kind === 'start';
    const html = `<div class="dv" role="alertdialog" aria-modal="true" aria-labelledby="dv-h" aria-describedby="dv-d">
      <div class="dv-top"><span class="dv-count">${start ? 'A card is ready' : 'New drive'}${n > 1 ? ` · 1 of ${n}` : ''}</span><button type="button" class="dv-later" data-dv-later>Decide later</button></div>
      <h2 id="dv-h" class="dv-name">${esc(d.name)}</h2>
      <div class="dv-facts">${[esc(meta(d)), start && d.camera ? esc(d.camera) : '', d.mount ? '<span class="mono">' + esc(d.mount) + '</span>' : ''].filter(Boolean).join(' · ')}</div>
      <p id="dv-d" class="dv-why">${start ? '<b>You chose to copy this card before.</b> ' : (defOf(d) ? '<b>Suggestion: ' + ROLES[defOf(d)] + '.</b> ' : '<b>No suggestion.</b> ')}${esc(d.why || '')}</p>
      ${!cardOk(d) && !start ? `<p class="dv-block" role="note">${esc(d.card_blocked_why || BLOCK_DEFAULT)}</p>` : ''}
      ${!tgtOk(d) && !start ? `<p class="dv-block" role="note" data-tgt-why>${esc(d.target_blocked_why || TGT_DEFAULT)}</p>` : ''}
      ${roD() ? '<div class="note" data-dv-ro>This page is read-only from here. Open DIT+ on the Mac this drive is plugged into to choose.</div>' : ''}
      <p class="dv-err" role="alert" aria-live="assertive" id="dv-err">${esc(perr)}</p>
      <div class="dv-btns">${buttons(d)}</div>
      ${n > 1 ? `<div class="dv-next"><b>Waiting after this one</b><ul>${list.slice(1).map((x) => `<li>${esc(x.name)}<span>${esc(meta(x))}</span></li>`).join('')}</ul></div>` : ''}
      <div class="dv-hint">${defOf(d) ? 'Enter picks the suggested choice. ' : 'Pick one of the choices above. '}Nothing is changed on the drive.</div></div>`;
    const first = r.hidden || sigShown !== sig;
    if (first) {
      const typing = isTyping(document.activeElement);
      if (r.hidden) opener = document.activeElement;
      r.innerHTML = html; sigShown = sig; shownAt = Date.now(); r.hidden = false; document.body.classList.add('dv-open');
      /* A drive that mounts while someone types a slate must not take the keyboard, and Enter must never copy a whole drive by accident (review stranger-drives-player-04):
         no focus move while typing; the dialog itself (not the Copy button) takes focus when the suggestion is "Camera card"; Enter is ignored for the first moment. */
      const dlg = $('.dv', r), f = $('[data-def]', r) || $('[data-dv-later]', r) || $('button', r);
      if (dlg) dlg.setAttribute('tabindex', '-1');
      if (!typing) { const safe = f && f.dataset.dvRole !== 'card' ? f : dlg; if (safe) safe.focus({ preventScroll: true }); }
    }
    $$('.dv-b', r).forEach((x) => { x.disabled = roD() || busy || x.dataset.blocked === '1'; });
  }

  async function fetchPending() {
    lastFetch = Date.now();
    try { const r = await fetch('/api/drives/pending'); if (!r.ok) throw 0; const j = await r.json(); list = (Array.isArray(j) ? j : j.drives || j.pending || []).slice().sort((a, b) => (a.seen_at || '').localeCompare(b.seen_at || '')); }
    catch (e) { return; }
    paint();
  }
  function tick() {
    if (!ok() || document.hidden) return;                  /* a hidden tab does not poll; visibilitychange below catches up at once */
    const n = S.st.drives_pending | 0;
    if (n !== lastCount || (n > 0 && Date.now() - lastFetch > 8000)) { lastCount = n; fetchPending(); }
  }
  setInterval(tick, 1200);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) tick(); });

  async function choose(role) {
    const d = list[0]; if (!d || busy || roD()) return;
    busy = true; perr = ''; const ee = $('#dv-err'); if (ee) ee.textContent = ''; paint();
    let res = null;
    try {
      if (d.kind === 'start') { await api('/drives/' + encodeURIComponent(d.drive_key) + '/start', {}); toast(d.name + ': copying started'); }
      else {
        res = await api('/drives/' + encodeURIComponent(d.drive_key) + '/choose', { role });
        const key = d.drive_key, nm = d.name;
        undoMsg(nm + ' ' + DONE[role] + '.', async () => { await api('/drives/' + encodeURIComponent(key) + '/forget', {}); await refresh(); }, nm + ' is forgotten. It will ask again.', 8000);
      }
      list = list.filter((x) => x.drive_key !== d.drive_key); lastCount = Math.max(0, (S.st.drives_pending | 0) - 1);
    } catch (e) { perr = e.message || 'That did not work.'; toast(perr, 5000); }      /* the popup stays open and says why, in place: never a silent no-op */
    busy = false; paint(); const ee2 = $('#dv-err'); if (ee2) ee2.textContent = perr;
    if (!perr && res && res.role === 'card' && window.DITNewCard) { const k = res.card_key; poll().then(() => DITNewCard.go(k)); return; }      /* Copy this card -> the Offload page, that card selected */
    poll(); if (known) refreshKnown();
  }
  async function refresh() { lastFetch = 0; lastCount = null; await poll(); await fetchPending(); if (known) refreshKnown(); }

  document.addEventListener('click', (e) => {
    const b = e.target.closest && e.target.closest('button'); if (!b) return;
    if (b.dataset.dvRole && b.closest('#dv-scrim')) { e.preventDefault(); choose(b.dataset.dvRole); }
    else if (b.hasAttribute('data-dv-later')) { later = true; paint(); const bb = bar(); if (bb) $('button', bb).focus(); }
    else if (b.id === 'dvmore') { later = false; paint(); }
  });
  document.addEventListener('keydown', (e) => {
    const r = $('#dv-scrim'); if (!r || r.hidden) return;
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); later = true; paint(); const bb = bar(); if (bb) $('button', bb).focus(); return; }
    if (e.key === 'Tab') { const f = $$('button:not([disabled])', r); if (!f.length) return; const i = f.indexOf(document.activeElement); if (e.shiftKey && (i <= 0)) { e.preventDefault(); f[f.length - 1].focus(); } else if (!e.shiftKey && (i === f.length - 1 || i < 0)) { e.preventDefault(); f[0].focus(); } return; }
    if (e.key === 'Enter') {
      if (Date.now() - shownAt < 800) { e.preventDefault(); e.stopPropagation(); return; }              /* a keystroke already in flight when the prompt opened */
      const ae = document.activeElement;
      if (isTyping(ae)) return;                                                                          /* Enter in a text field belongs to the field */
      if (!(ae && ae.tagName === 'BUTTON')) { const d = $('[data-def]', r); if (d && !d.disabled) { e.preventDefault(); d.click(); } }
    }
  }, true);

  /* ---------- Setup -> Drives ---------- */
  const when = (t) => { try { const d = new Date(String(t).replace(' ', 'T')); return isNaN(d) ? (t || '') : d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' }); } catch (e) { return t || ''; } };
  function knownHtml() {
    const cs = S.st && S.st.settings && S.st.settings.card_start;
    const dis = S.ro ? 'disabled' : '';
    const sysIgnored = (S.st && Array.isArray(S.st.system_ignored)) ? S.st.system_ignored : [];
    const startBox = cs === undefined ? '' : `<fieldset class="dv-fs"><legend>When a card I chose before is inserted</legend>
      <label class="chk"><input type="radio" name="dv-cs" value="auto" ${cs === 'auto' ? 'checked' : ''} ${dis}> Start copying automatically</label>
      <label class="chk"><input type="radio" name="dv-cs" value="ask" ${cs !== 'auto' ? 'checked' : ''} ${dis}> Wait until I click Copy</label>
      <div class="muted small">Waiting is safer on a busy set: nothing is copied until you click. Automatic is faster when you always use the same cards.</div></fieldset>`;
    const rows = (known || []).map((d) => {
      const key = esc(d.drive_key);
      return `<div class="dv-row" data-key="${key}"><div class="dv-rn"><b>${esc(d.name)}</b><span class="muted small">${esc(meta(d))}${d.chosen_at ? ' · chosen ' + esc(when(d.chosen_at)) : ''} · ${d.attached ? 'plugged in' : 'not plugged in'}</span>${tgtOk(d) ? '' : `<span class="dv-block" role="note" data-tgt-why>${esc(d.target_blocked_why || TGT_DEFAULT)}</span>`}</div>
        <div class="dv-role" role="group" aria-label="Role of ${esc(d.name)}">${['card', 'target', 'ignore'].map((r) => { const offT = r === 'target' && !tgtOk(d), off = (r === 'card' && !cardOk(d)) || offT; return `<button type="button" class="btn${d.role === r ? ' pri' : ''}" data-dv-set="${r}" data-key="${key}" aria-pressed="${d.role === r}" ${off || S.ro ? 'disabled' : ''} ${off ? `title="${esc(offT ? (d.target_blocked_why || TGT_DEFAULT) : (d.card_blocked_why || BLOCK_DEFAULT))}"` : ''}>${WORD[r]}</button>`; }).join('')}</div>
        <button type="button" class="btn" data-dv-forget="${key}" data-name="${esc(d.name)}" ${S.ro ? 'disabled' : ''}>Forget</button></div>`;
    }).join('');
    return `${startBox}${rows ? `<div class="dv-list">${rows}</div>` : '<div class="muted">No drive is remembered yet. A new drive asks you once, then it is listed here.</div>'}<div class="muted small">Forget makes a drive ask again the next time it is plugged in.</div><div class="muted small dv-sys" data-dv-sysnote>${sysIgnored.length ? 'System drives are never a card or a backup drive. Ignored now: ' + sysIgnored.map(esc).join(', ') + '.' : 'System drives are never a card or a backup drive. None plugged in.'}</div>`;
  }
  async function refreshKnown() {
    const p = $('#dv-panel'); if (!p) return;
    try { const r = await fetch('/api/drives/known'); if (!r.ok) throw new Error(r.statusText); const j = await r.json(); known = Array.isArray(j) ? j : j.drives || j.pending || []; }
    catch (e) { p.innerHTML = `<div class="note bad">The remembered list did not load. <span class="muted">${esc(e.message)}</span></div>`; return; }
    p.innerHTML = knownHtml();
  }
  /* UI round 2: the remembered list moved from Setup to the Drives tab (drives-tab.js renders <div id="dv-panel"> and calls mountKnown). */
  async function mountKnown() {
    const p = $('#dv-panel'); if (!p) return;
    if (!ok()) { p.innerHTML = '<div class="muted">Remembered choices need the updated server.</div>'; return; }
    known = null; await refreshKnown();
  }
  document.addEventListener('change', async (e) => {
    if (e.target.name !== 'dv-cs') return;
    const v = e.target.value; await act('/settings', { card_start: v }, 'Saved'); const p = $('#dv-panel'); if (p && known) p.innerHTML = knownHtml();
  });
  document.addEventListener('click', async (e) => {
    const b = e.target.closest && e.target.closest('#dv-panel button'); if (!b || S.ro) return;
    if (b.dataset.dvSet) {
      if (b.getAttribute('aria-pressed') === 'true') return;
      try { await api('/drives/' + encodeURIComponent(b.dataset.key) + '/choose', { role: b.dataset.dvSet }); toast('Saved: ' + WORD[b.dataset.dvSet]); await refreshKnown(); const nb = $(`#dv-panel [data-dv-set="${b.dataset.dvSet}"][data-key="${CSS.escape(b.dataset.key)}"]`); if (nb) nb.focus(); }
      catch (er) { toast(er.message, 5000); }
    } else if (b.dataset.dvForget) {
      try { await api('/drives/' + encodeURIComponent(b.dataset.dvForget) + '/forget', {}); toast(b.dataset.name + ' is forgotten. It will ask again.'); await refresh(); }
      catch (er) { toast(er.message, 5000); }
    }
  });
  window.DITDrives = { refresh, pending: () => list.slice(), mountKnown, known: () => (known || []).slice() };
})();
