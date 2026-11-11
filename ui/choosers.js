'use strict';
/* Copy A / Copy B CHOOSERS, as two DROPDOWNS.
   Used by the Card ready panel (newcard.js), the tile of a card that waits for a backup drive (cardsetup.js / app.js) and the Project tab's Backup drives (project.js).
   The options come WITH the card from /api/state (card.backup_choices) or from GET /api/drives/all (.options): dit/alldrives.backup_options. One option per drive:
   "name · Ready | Connected, not mounted | Not plugged in · 2.67 TB free (last known 2026-11-10)", ready first, then connected-not-mounted, then not plugged in.
   Group 1 "Backup drives"; group 2 "Other drives (becomes a backup drive when chosen)": choosing one sets its role to Backup (POST /api/drives/<key>/role, the Drives tab's route) and then
   assigns it. Camera cards, Off limits drives, this Mac's system disk and the STUDIO-SYS-* drives are never listed (the server drops them). The drive chosen for the other copy is shown disabled
   with the reason, so one drive is never both A and B. "None" empties the slot. NOTHING blocks: a drive that is not mounted can be chosen (for later) and, on his click, mounted (Mount button
   under the dropdown, POST /api/drive/mount). Assigning starts nothing by itself. Uses esc, fb, api, poll, toast, show, S (app.js). */
(() => {
  let err = '', busy = false, staged = { A: null, B: null }, note = {}, mounting = null, mountErr = {};
  const STATE = { ready: 'Ready', unmounted: 'Connected, not mounted', absent: 'Not plugged in' };
  const proj = () => (S.st && S.st.project) || null;
  const assigned = (role) => ((S.st && S.st.cards) || []).find((x) => x.type === 'drive' && x.role === role) || null;
  const stOf = (d) => d.state || (d.plugged_in ? 'ready' : 'absent');
  const idOf = (d) => d.key || ('id:' + d.drive_id);                             /* option value */
  const sameDrive = (a, b) => !!a && !!b && (idOf(a) === idOf(b) || (a.drive_id != null && String(a.drive_id) === String(b.drive_id)));
  const choicesOf = (c) => {
    if (c && Array.isArray(c.backup_choices)) return c.backup_choices;
    for (const x of (S.st && S.st.cards) || []) if (Array.isArray(x.backup_choices)) return x.backup_choices;
    return [];
  };
  const seen = new Map();                                                          /* every option list that was drawn (the Project tab draws its own, from /api/drives/all) */
  const remember = (list) => { for (const d of list || []) seen.set(idOf(d), d); };
  const findChoice = (val, c) => { const v = String(val); return choicesOf(c).find((d) => idOf(d) === v) || choicesOf(null).find((d) => idOf(d) === v) || seen.get(v) || null; };
  const byDriveId = (driveId, c) => choicesOf(c).find((d) => String(d.drive_id) === String(driveId)) || choicesOf(null).find((d) => String(d.drive_id) === String(driveId)) || [...seen.values()].find((d) => String(d.drive_id) === String(driveId)) || null;
  const fetchOptions = async () => { try { const o = ((await api('/drives/all')) || {}).options || []; remember(o); return o; } catch (e) { return []; } };
  function slot(role, c) {
    if (proj()) {
      const a = assigned(role); if (!a) return null;
      const f = byDriveId(a.drive_id, c);
      return { ...(f || {}), drive_id: a.drive_id, name: a.name, state: f ? stOf(f) : (a.attached !== false ? 'ready' : 'absent'), attached: a.attached !== false, plugged_in: a.attached !== false, free: a.free != null ? a.free : (f && f.free), free_is_last_known: f ? !!f.free_is_last_known : false, free_at: f && f.free_at };
    }
    const s = staged[role]; if (!s) return null;
    const f = findChoice(idOf(s), c) || s;
    return { ...f, plugged_in: stOf(f) === 'ready', attached: stOf(f) === 'ready' };
  }
  const hasReadyDrive = (c) => {
    if (proj() && c && c.backup_ready) return true;
    return ['A', 'B'].some((r) => { const d = slot(r, c); return !!(d && stOf(d) === 'ready'); });
  };
  const lastKnown = (d) => stOf(d) !== 'ready' || d.free_is_last_known;
  const freeTxt = (d) => (d.free != null ? fb(d.free) + ' free' + (lastKnown(d) ? ' (last known' + (d.free_at ? ' ' + String(d.free_at).slice(0, 10) : '') + ')' : '') : '');
  const lineOf = (d) => [d.name, STATE[stOf(d)], freeTxt(d)].filter(Boolean).join(' · ');
  const option = (d, cur, otherSlot, otherRole) => {
    const taken = otherSlot && sameDrive(d, otherSlot);
    const sel = cur && sameDrive(d, cur);
    return `<option value="${esc(idOf(d))}"${sel ? ' selected' : ''}${taken ? ' disabled' : ''}>${esc(taken ? [d.name, 'chosen for Copy ' + otherRole].join(' · ') : lineOf(d))}</option>`;
  };
  function statusLine(role, cur, dis) {
    const n = note[role];
    if (!cur) return `<span class="muted" data-ch-state>${esc(n || 'No backup drive chosen for Copy ' + role)}</span>`;
    const st = stOf(cur);
    const isM = mounting && mounting.key === idOf(cur) && st !== 'ready', me = mountErr[idOf(cur)];
    const msg = n || (isM ? 'Mounting ' + cur.name + '…' : me && st !== 'ready' ? me : STATE[st] + (cur.free != null && st !== 'unmounted' ? ' · ' + freeTxt(cur) : ''));
    const mnt = st === 'unmounted' && cur.mountable && !S.ro && !(mounting && mounting.key === idOf(cur))
      ? `<button type="button" class="btn" data-ch-mount="${esc(cur.key)}" ${dis}>${me ? 'Retry' : 'Mount'}</button>` : '';
    return `<span class="ch-stt${st === 'ready' ? ' ok' : ''}" data-ch-state data-st="${st}">${esc(msg)}</span>${mnt}`;
  }
  function box(role, c, dis) {
    const otherRole = role === 'A' ? 'B' : 'A';
    const cur = slot(role, c), other = slot(otherRole, c);
    const all = choicesOf(c);
    const inList = cur && all.some((d) => sameDrive(d, cur));
    const grp = (g) => all.filter((d) => (d.group || 'backup') === g);
    const backup = grp('backup'), more = grp('other');
    const label = `Backup drive for Copy ${role}`;
    return `<div class="ch-box" data-ch-role="${role}"><b>Copy ${role}</b>
      <div class="ch-cur" data-ch-cur><select class="ch-sel" data-ch-select="${role}" data-a="chsel" data-sec="${role}" aria-label="${label}" ${dis}>
        <option value="">None</option>
        ${cur && !inList ? `<option value="${esc(idOf(cur))}" selected>${esc(lineOf(cur))}</option>` : ''}
        ${backup.length ? `<optgroup label="Backup drives">${backup.map((d) => option(d, cur, other, otherRole)).join('')}</optgroup>` : ''}
        ${more.length ? `<optgroup label="Other drives (becomes a backup drive when chosen)">${more.map((d) => option(d, cur, other, otherRole)).join('')}</optgroup>` : ''}
      </select></div>
      <div class="ch-st" data-ch-st role="status">${statusLine(role, cur, dis)}</div></div>`;
  }
  function html(c) {
    remember(choicesOf(c));
    const dis = S.ro || busy ? 'disabled' : '';
    const auto = S.st && S.st.settings && S.st.settings.card_start === 'auto';
    const autoTxt = auto
      ? (proj() ? 'Your setting starts a card by itself as soon as a backup drive is ready.' : 'Your setting starts a card by itself as soon as a project and a backup drive are ready.')
      : 'Choosing a drive does not start the copy. Press Start offload when you are ready.';
    return `<div class="ch" data-ch><div class="ch-grid">${box('A', c, dis)}${box('B', c, dis)}</div>
      <p class="muted small" data-ch-auto>${autoTxt}</p>
      ${err ? `<div class="note" role="alert" data-ch-err>${esc(err)}${again && !S.ro ? ` <button type="button" class="btn" data-ch-force>Assign it here anyway</button>` : ''}</div>` : ''}
      <p class="muted small" data-ch-more><button type="button" class="linkbtn" data-ch-go="drives">Open the Drives tab to see every drive and set its role</button></p></div>`;
  }
  let again = null;                                   /* {driveId, role}: a refusal he can overrule ("belongs to another project"): one button sends it again with force */
  const repaintTiles = () => { if (S.st && S.view === 'offload' && typeof patchCards === 'function') patchCards(S.st.cards); if (window.DITNewCard) DITNewCard.render(true); if (window.DITProject && DITProject.repaintDrives) DITProject.repaintDrives(); };
  async function assign(driveId, role, force) {
    if (busy) return;
    const p = proj();
    if (!p) {
      const otherRole = role === 'A' ? 'B' : 'A';
      const d = byDriveId(driveId) || { drive_id: +driveId, name: 'Drive ' + driveId, state: 'ready' };
      if (staged[otherRole] && sameDrive(staged[otherRole], d)) staged[otherRole] = null;
      staged[role] = d; err = ''; again = null; note[role] = '';
      toast('Copy ' + role + ' chosen'); repaintTiles();
      return;
    }
    busy = true; err = ''; again = null; note[role] = '';
    try { await api('/drive/assign', force ? { drive_id: +driveId, project_id: p.id, role, force: true } : { drive_id: +driveId, project_id: p.id, role }); toast('Copy ' + role + ' chosen'); }
    catch (e) { err = e.message || 'That drive could not be assigned.'; if (e.canForce) again = { driveId, role }; }
    busy = false; await poll(); repaintTiles();
  }
  async function pick(role, val) {                     /* a dropdown changed */
    if (busy) return;
    if (!val) { await clear(role); return; }
    let d = findChoice(val);
    if (!d) { repaintTiles(); return; }
    err = ''; again = null; note[role] = '';
    if (d.needs_role || !d.drive_id) {                 /* Other drives: choosing one makes it a Backup drive first (POST /api/drives/<key>/choose, the Drives tab route), then it is assigned */
      busy = true; repaintTiles();
      try { await api('/drives/' + encodeURIComponent(d.key) + '/choose', { role: 'target' }); }
      catch (e) { err = e.message || (d.name + ' could not be made a backup drive.'); busy = false; repaintTiles(); return; }
      busy = false; await poll(); await fetchOptions();
      const fresh = findChoice(idOf(d));
      if (!fresh || !fresh.drive_id) { note[role] = d.name + ' is now a backup drive. It can be chosen for Copy ' + role + ' once it is plugged in and mounted.'; toast(d.name + ' is a backup drive now'); repaintTiles(); return; }
      d = fresh;
    }
    if (stOf(d) === 'unmounted' && d.mountable && !S.ro) {                 /* choosing a connected-but-not-mounted drive mounts it, then assigns it: one step */
      const r = await doMount(d.key);
      const f2 = findChoice(idOf(d)); if (f2 && f2.drive_id) d = f2;
      if (!r.ok && !d.drive_id) { repaintTiles(); return; }
    }
    await assign(d.drive_id, role);
  }
  const cap = (p, ms) => Promise.race([p, new Promise((r) => setTimeout(r, ms))]);             /* a slow poll never keeps "Mounting" on screen */
  /* Mount one drive (POST /api/drive/mount, his selection or his click only). Says "Mounting NAME…" while it runs; a failure is written in the drive's own row with a Retry button. -> {ok, msg} */
  async function doMount(key) {
    if (mounting) return { ok: false, msg: 'Another drive is being mounted.' };
    const d = findChoice(key) || choicesOf(null).find((x) => x.key === key), id = idOf(d || { key });
    mounting = { key: id }; err = ''; delete mountErr[id]; repaintTiles();
    let ok = true, msg = '';
    try { const r = await api('/drive/mount', { key }); msg = (r && r.text) || 'Mounted'; toast(msg); }
    catch (e) { ok = false; msg = e.message || 'That drive could not be mounted.'; mountErr[id] = msg; mounting = null; repaintTiles(); return { ok, msg }; }
    try {
      for (let i = 0; i < 6; i++) {                      /* macOS mounts at once, the app notices on its next volume scan */
        await new Promise((r) => setTimeout(r, 700)); await cap(poll(), 4000); await cap(fetchOptions(), 4000);
        const f = findChoice(key) || choicesOf(null).find((x) => x.key === key);
        if (f && stOf(f) === 'ready') break;
      }
    } catch (e) { /* a poll that failed once: the finally below still clears the "Mounting" line */ }
    finally { mounting = null; repaintTiles(); }
    if (window.DITDrives && DITDrives.refresh) { try { DITDrives.refresh(); } catch (x) {} }
    return { ok, msg };
  }
  async function mount(key) { if (busy) return; await doMount(key); }              /* the Mount / Retry button under a dropdown */
  async function clear(role) {                         /* his undo of a wrong choice: the slot is emptied, nothing on the drive is touched */
    if (busy) return;
    const p = proj();
    if (!p) {
      if (!staged[role]) { repaintTiles(); return; }
      staged[role] = null; err = ''; again = null; note[role] = '';
      toast('Copy ' + role + ' cleared'); repaintTiles();
      return;
    }
    if (!assigned(role)) { repaintTiles(); return; }
    busy = true; err = ''; again = null; note[role] = '';
    try { await api('/drive/unassign', { project_id: p.id, role }); toast('Copy ' + role + ' cleared'); }
    catch (e) { err = e.message || 'That could not be cleared.'; }
    busy = false; await poll(); repaintTiles();
  }
  async function flushToProject(projectId) {
    const a = staged.A, b = staged.B;
    staged = { A: null, B: null };
    if (!a && !b) return;
    err = ''; again = null;
    const items = a && b ? [['A', a, true], ['B', b, false]] : (a ? [['A', a, false]] : [['B', b, false]]);
    let deferredOnly = false;
    for (const [role, d, defer] of items) {
      try {
        await api('/drive/assign', defer ? { drive_id: +d.drive_id, project_id: +projectId, role, defer_reconcile: true } : { drive_id: +d.drive_id, project_id: +projectId, role });
        deferredOnly = !!defer;
      } catch (e) {
        err = e.message || 'That drive could not be assigned.';
        if (e.canForce) again = { driveId: d.drive_id, role };
        if (deferredOnly) { try { await api('/project/active', { id: +projectId }); } catch (x) {} deferredOnly = false; }
      }
    }
  }
  /* Opening a Copy A/B dropdown (or the Drives tab, or the file browser) asks the server to look at the disks again: ?fresh=1, at most once per 20 s here and once per 10 s there (dit/unmounted.py). No timer does this. */
  let freshAt = 0;
  const kickFresh = () => { const n = Date.now(); if (n - freshAt < 20000) return; freshAt = n; try { fetch('/api/drives/all?fresh=1', { cache: 'no-store' }).catch(() => {}); } catch (e) { /* nothing to do */ } };
  for (const ev of ['mousedown', 'focusin']) document.addEventListener(ev, (e) => { if (e.target && e.target.closest && e.target.closest('select[data-ch-select]')) kickFresh(); }, true);
  window.DITFreshDrives = kickFresh;
  document.addEventListener('change', (ev) => {
    const s = ev.target; if (!s || !s.dataset || !s.dataset.chSelect) return;
    pick(s.dataset.chSelect, s.value);
  });
  document.addEventListener('click', (ev) => {
    const b = ev.target.closest && ev.target.closest('button'); if (!b) return;
    if (b.dataset.chMount) { ev.preventDefault(); mount(b.dataset.chMount, b); }
    else if (b.dataset.chForce && again) { ev.preventDefault(); assign(again.driveId, again.role, true); }
    else if (b.dataset.chGo) { ev.preventDefault(); if (typeof show === 'function') show(b.dataset.chGo); }
  });
  const sig = () => (staged.A ? idOf(staged.A) : '') + ':' + (staged.B ? idOf(staged.B) : '') + ':' + err + ':' + (busy ? '1' : '0') + ':' + (mounting ? mounting.key : '') + ':' + (note.A || '') + (note.B || '');
  const driveIdOf = (val) => { const d = findChoice(val); return d && d.drive_id && !d.needs_role ? d.drive_id : null; };        /* the instant layer paints a guess for a drive that needs no role step */
  window.DITChoosers = { driveIdOf, html, assign, pick, clear, mount, doMount, fetchOptions, flushToProject, slot, hasReadyDrive, sig, state: () => ({ err, busy, staged }) };
})();
