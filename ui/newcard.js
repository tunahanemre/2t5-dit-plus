'use strict';
/* "Copy this card" lands here.
   A card he answered "Copy this card" for waits on the Offload page (cards[].awaiting_copy). This panel is its offload settings: the project (pick or create it right here when none is set)
   and ONE explicit Start. Nothing is copied before Start. Every refusal from the server is written in the panel itself, never only in a toast.
   Uses $, $$, esc, api, poll, toast, S, show (app.js). Look A: radius 0, no one-sided stripe (newcard.css). */
(() => {
  let sig = '', projects = null, err = {}, busy = false, want = null, sel = null, projErr = '', projAsk = null, ncDraft = '', ncMaking = false, ncMade = 0;
  const waiting = () => ((S.st && S.st.cards) || []).filter((c) => c.type === 'card' && c.awaiting_copy && c.drive_key && !(window.DITCardSetup && DITCardSetup.needs(c)));      /* the card tile carries its own setup (cardsetup.js) unless he chose Copy this card */
  const mkSig = (ws) => ws.map((c) => c.drive_key + ':' + (c.mount || '')).join('|') + '|p' + ((S.st && S.st.project && S.st.project.id) || 0) + '|' + (busy ? 'b' : '') + '|' + JSON.stringify(err) + '|' + projErr + '|' + (S.ro ? 'ro' : '') + '|' + (projects ? projects.length : '-') + '|' + ws.map((c) => (c.backup_ready ? 'r' : 'n')).join('') + '|' + (window.DITChoosers ? DITChoosers.state().err : '') + ws.map((c) => (c.backup_choices || []).map((d) => (d.key || d.drive_id) + (d.state || (d.plugged_in ? 'p' : 'u')) + (d.free || 0) + (d.group || '')).join(',')).join('|') + '|' + ((S.st && S.st.cards) || []).filter((x) => x.type === 'drive').map((d) => d.role + ':' + d.drive_id + ':' + (d.attached ? 1 : 0)).join(',');
  const meta = (c) => [c.capacity != null ? fb(c.capacity) : '', c.family ? c.family : ''].filter(Boolean).join(' · ');
  async function loadProjects() {
    try { projects = (await api('/projects')).projects || []; } catch (e) { projects = []; projErr = 'The project list did not load: ' + e.message; }
  }
  function panel(c, proj) {
    const e = err[c.drive_key], dis = S.ro || busy ? 'disabled' : '';
    const noProj = !proj;
    const picker = noProj ? `<div class="nc-proj" data-nc-noproj>
        <p class="nc-say"><b>No project is set.</b> Pick the project this card belongs to, or create it here. Then press Start. Nothing is copied before that.</p>
        ${projErr ? `<div class="note bad" role="alert">${esc(projErr)}</div>` : ''}
        ${(projects || []).length ? `<div class="nc-row" role="group" aria-label="Existing projects">${projects.map((p) => `<button type="button" class="btn" data-nc-pick="${p.id}" ${dis}>${esc(p.name)}</button>`).join('')}</div>` : ''}
        <div class="nc-row"><label class="f">New project name<input id="nc-np" size="30" placeholder="2026-11-CLIENT-DESCRIPTION" value="${esc(ncDraft)}" autocomplete="off" ${dis}></label><button type="button" class="btn" data-nc-create ${dis}>Create and use</button></div>
        ${window.DITProjName ? DITProjName.lineHtml('nc', projAsk) : ''}
      </div>` : `<p class="nc-say" data-nc-proj>Project: <b>${esc(proj.name)}</b>. Ready: nothing has been copied yet. It starts when you press Start.</p>`;
    const noDrive = !noProj && c.backup_ready === false;
    const noDriveMsg = noDrive ? `<div class="note warn" role="status" data-nc-nodrive><b>No backup drive selected.</b> Choose at least one backup drive for this project (Copy A or Copy B) below, then press Start. Nothing has been copied.</div>` : '';
    return `<section class="panel nc" data-nc-key="${esc(c.drive_key)}"${c.drive_key === sel ? ' data-selected="1"' : ''} aria-labelledby="nc-h-${esc(c.drive_key)}">
      <div class="nc-top"><h2 class="sec nc-h" id="nc-h-${esc(c.drive_key)}">Card ready: ${esc(c.name)}</h2><span class="muted small">${esc(meta(c))}</span></div>
      <p class="nc-say">You chose <b>Copy this card</b>. Its files are copied to your backup drives. Nothing is written to the card.</p>
      ${picker}
      ${noDriveMsg}
      ${!noProj && window.DITChoosers ? DITChoosers.html(c) : ''}
      ${e ? `<div class="note ${/^No backup drive/.test(e) ? 'warn' : 'bad'}" role="${/^No backup drive/.test(e) ? 'status' : 'alert'}" data-nc-err>${esc(e)}</div>` : ''}
      ${S.ro ? '<div class="note" role="note">This page is read-only from here. Open DIT+ on the Mac the card is plugged into to start the copy.</div>' : ''}
      <div class="nc-row"><button type="button" class="btn pri big" data-nc-start="${esc(c.drive_key)}" data-mount="${esc(c.mount || '')}" ${noProj || noDrive ? 'disabled' : dis}${noDrive ? ' title="Choose a backup drive first"' : ''}>Start copying</button></div></section>`;
  }
  function render(force) {
    const host = $('#newcard'); if (!host) return;
    const ws = waiting();
    if (ws.length && projects === null) { projects = []; loadProjects().then(() => render(true)); }
    const s = mkSig(ws);
    if (!force && s === sig) return;
    const typing = document.activeElement && document.activeElement.id === 'nc-np';
    if (typing && !force) return;                                  /* never rebuild under a half-typed project name */
    sig = s;
    const proj = S.st && S.st.project;
    host.innerHTML = ws.map((c) => panel(c, proj)).join('');
    if (sel && !ws.some((c) => c.drive_key === sel)) sel = null;
    if (want) {
      const t = ws.find((c) => c.drive_key === want);
      if (t) { sel = want; const p = $('[data-nc-key]', host); const el = $(`[data-nc-key="${CSS.escape(want)}"]`, host) || p; if (el) { el.setAttribute('data-selected', '1'); try { el.scrollIntoView({ block: 'nearest' }); } catch (x) {} const b = $('[data-nc-start]:not([disabled])', el) || $('input,button:not([disabled])', el); if (b) b.focus({ preventScroll: true }); } want = null; }
    }
  }
  /* drives.js calls this after "Copy this card": close nothing here, just go to the Offload page with that card selected */
  async function go(driveKey) {
    want = driveKey; err = {}; sig = '';
    if (S.view !== 'offload') await show('offload'); else if (!$('#newcard')) await show('offload');
    await poll(); render(true);
  }
  async function start(key, mount, b) {
    if (busy) return; busy = true; delete err[key]; render(true);
    try { await api('/drives/' + encodeURIComponent(key) + '/start', mount ? { mount } : {}); toast('Copying started'); }
    catch (e) { err[key] = e.message || 'The copy did not start.'; }
    busy = false; await poll(); render(true);
  }
  document.addEventListener('click', async (ev) => {
    const b = ev.target.closest && ev.target.closest('button'); if (!b || !b.closest('#newcard')) return;
    if (b.hasAttribute('data-nc-start')) { ev.preventDefault(); start(b.dataset.ncStart, b.dataset.mount, b); return; }
    if (b.dataset.ncPick) {
      busy = true; render(true);
      try { await api('/project/active', { id: +b.dataset.ncPick }); } catch (e) { projErr = e.message; }
      busy = false; await poll(); render(true); return;
    }
    if (b.hasAttribute('data-nc-create')) {
      const name = (($('#nc-np') || {}).value || ncDraft || '').trim();            /* read now, before any await: the panel can be drawn again meanwhile */
      if (ncMaking) return;                                                     /* a double click or Enter + click is ONE create */
      if (!name) { if (Date.now() - ncMade < 5000) return; projErr = 'Type a project name first.'; render(true); const i = $('#nc-np'); if (i) i.focus(); return; }
      projErr = ''; projAsk = null; ncMaking = true;
      try {
        const c = window.DITProjName ? await DITProjName.check(name) : { ok: true, house: true };
        if (!c.ok || !c.house) { projAsk = c; render(true); return; }               /* not house style / unusable: ONE line with the formatted name and the buttons */
        await createProject(name);
      } finally { ncMaking = false; }
    }
  });
  async function createProject(name) {
    busy = true; projErr = ''; projAsk = null; render(true);
    try { const r = await api('/project', { name: String(name).trim(), client: '', daily_gb: 200 }); if (r && r.id) { try { await api('/project/active', { id: r.id }); } catch (x) {} } projects = null; ncDraft = ''; ncMade = Date.now(); }
    catch (e) { projErr = e.message; }
    busy = false; await poll(); render(true);
  }
  if (window.DITProjName) DITProjName.on.nc = createProject;
  document.addEventListener('input', (e) => { if (!e.target || e.target.id !== 'nc-np') return; ncDraft = e.target.value; if (projErr) { projErr = ''; const n = e.target.closest('.nc-proj'), bad = n && n.querySelector('.note.bad'); if (bad) bad.remove(); } if (projAsk) { projAsk = null; if (window.DITProjName) DITProjName.clear('nc'); } });
  /* the Offload page keeps polling: repaint (only when something changed) after every state answer */
  setInterval(() => { if (S.view === 'offload' && S.st && !document.hidden) render(false); }, 700);      /* nothing is drawn for a hidden tab */
  document.addEventListener('dit-view', () => { sig = ''; if (S.view === 'offload') setTimeout(() => render(true), 0); });
  window.DITNewCard = { go, render };
})();
