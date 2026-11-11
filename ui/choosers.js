'use strict';
/* Copy A / Copy B CHOOSERS.
   Used by the Card ready panel (newcard.js) and by the tile of a card that waits for a backup drive (app.js). The known backup drives come WITH the card from /api/state
   (card.backup_choices, built from the same list as GET /api/drives/all: name, free space, plugged in or not), so the box repaints by itself when a drive appears.
   Picking one assigns it to this project's Copy A / Copy B with the SAME call Setup uses (POST /api/drive/assign). Assigning starts nothing by itself here: whether the card then
   starts by itself is the existing setting card_start, said in plain words. Drives that are not offered (Ignored, Off limits, system disks, cards, never answered) are one muted
   line with a direct link to the Drives tab. Uses esc, fb, api, poll, toast, show, S (app.js). */
(() => {
  let err = '', busy = false, staged = { A: null, B: null };
  const proj = () => (S.st && S.st.project) || null;
  const assigned = (role) => ((S.st && S.st.cards) || []).find((x) => x.type === 'drive' && x.role === role) || null;
  const findChoice = (driveId, c) => {
    if (c && Array.isArray(c.backup_choices)) { const hit = c.backup_choices.find((d) => String(d.drive_id) === String(driveId)); if (hit) return hit; }
    for (const x of (S.st && S.st.cards) || []) {
      if (Array.isArray(x.backup_choices)) { const hit = x.backup_choices.find((d) => String(d.drive_id) === String(driveId)); if (hit) return hit; }
    }
    return null;
  };
  function slot(role, c) {
    if (proj()) {
      const a = assigned(role);
      return a ? { drive_id: a.drive_id, name: a.name, attached: a.attached !== false, plugged_in: a.attached !== false, free: a.free, free_is_last_known: false } : null;
    }
    const s = staged[role]; if (!s) return null;
    const f = findChoice(s.drive_id, c) || s;
    return { drive_id: f.drive_id, name: f.name, attached: !!f.plugged_in, plugged_in: !!f.plugged_in, free: f.free, free_is_last_known: !!f.free_is_last_known, free_at: f.free_at };
  }
  const hasReadyDrive = (c) => {
    if (proj()) return !!(c && c.backup_ready) || ['A', 'B'].some((r) => { const d = slot(r, c); return !!(d && d.plugged_in); });
    return ['A', 'B'].some((r) => { const d = slot(r, c); return !!(d && d.plugged_in); });
  };
  const status = (d) => (d.plugged_in ? 'plugged in' : 'not plugged in') + (d.free != null ? ' · ' + fb(d.free) + ' free' + (d.free_is_last_known ? ' (last known' + (d.free_at ? ' ' + String(d.free_at).slice(0, 10) : '') + ')' : '') : '');
  function box(role, c, dis) {
    const otherRole = role === 'A' ? 'B' : 'A';
    const cur = slot(role, c), other = slot(otherRole, c);
    const all = c.backup_choices || [];
    const opts = all.filter((d) => (!cur || String(cur.drive_id) !== String(d.drive_id)) && (!other || String(other.drive_id) !== String(d.drive_id)));
    const emptyMsg = other && all.some((d) => String(d.drive_id) === String(other.drive_id)) ? `Already chosen for Copy ${otherRole} — connect another backup drive for a second copy.` : 'No other backup drive is known.';
    return `<div class="ch-box" data-ch-role="${role}"><b>Copy ${role}</b>
      ${cur ? `<div class="ch-cur" data-ch-cur><span class="ch-cur-t">${esc(cur.name)} · ${cur.plugged_in ? 'plugged in' : 'not plugged in'}${cur.free != null ? ' · ' + esc(fb(cur.free)) + ' free' + (cur.free_is_last_known ? ' (last known' + (cur.free_at ? ' ' + String(cur.free_at).slice(0, 10) : '') + ')' : '') : ''}</span>${S.ro ? '' : `<button type="button" class="btn ghost" data-ch-clear="${role}">Remove</button>`}</div>` : `<div class="ch-cur muted" data-ch-cur>No backup drive chosen for Copy ${role}</div>`}
      <div class="ch-opts" role="group" aria-label="Choose the backup drive for Copy ${role}">${opts.length ? opts.map((d) => `<button type="button" class="btn ch-b" data-ch-assign="${d.drive_id}" data-ch-r="${role}" ${dis}><b>${esc(d.name)}</b><span class="muted small">${esc(status(d))}</span></button>`).join('') : `<span class="muted small">${esc(emptyMsg)}</span>`}</div></div>`;
  }
  function html(c) {
    const dis = S.ro || busy ? 'disabled' : '';
    const auto = S.st && S.st.settings && S.st.settings.card_start === 'auto';
    const n = c.other_known || 0;
    const autoTxt = auto
      ? (proj() ? 'Your setting starts a card by itself as soon as a backup drive is ready.' : 'Your setting starts a card by itself as soon as a project and a backup drive are ready.')
      : 'Choosing a drive does not start the copy. Press Start offload when you are ready.';
    return `<div class="ch" data-ch><div class="ch-grid">${box('A', c, dis)}${box('B', c, dis)}</div>
      <p class="muted small" data-ch-auto>${autoTxt}</p>
      ${err ? `<div class="note" role="alert" data-ch-err>${esc(err)}${again && !S.ro ? ` <button type="button" class="btn" data-ch-force>Assign it here anyway</button>` : ''}</div>` : ''}
      <p class="muted small" data-ch-more>${n ? esc(n + (n === 1 ? ' other drive is' : ' other drives are') + ' known but not offered as backup targets (not chosen yet, ignored, off limits, or a card). ') : ''}<button type="button" class="linkbtn" data-ch-go="drives">Open the Drives tab to see every drive and set its role</button></p></div>`;
  }
  let again = null;                                   /* {driveId, role}: a refusal he can overrule ("belongs to another project"): one button sends it again with force */
  const repaintTiles = () => { if (S.st && S.view === 'offload' && typeof patchCards === 'function') patchCards(S.st.cards); if (window.DITNewCard) DITNewCard.render(true); };
  async function assign(driveId, role, force) {
    if (busy) return;
    const p = proj();
    if (!p) {
      const otherRole = role === 'A' ? 'B' : 'A';
      const d = findChoice(driveId) || { drive_id: +driveId, name: 'Drive ' + driveId, plugged_in: true };
      if (staged[otherRole] && String(staged[otherRole].drive_id) === String(driveId)) staged[otherRole] = null;
      staged[role] = d; err = ''; again = null;
      toast('Copy ' + role + ' chosen'); repaintTiles();
      return;
    }
    busy = true; err = ''; again = null;
    try { await api('/drive/assign', force ? { drive_id: +driveId, project_id: p.id, role, force: true } : { drive_id: +driveId, project_id: p.id, role }); toast('Copy ' + role + ' chosen'); }
    catch (e) { err = e.message || 'That drive could not be assigned.'; if (e.canForce) again = { driveId, role }; }
    busy = false; await poll(); repaintTiles();
  }
  async function clear(role) {                         /* his undo of a wrong choice: the slot is emptied, nothing on the drive is touched */
    if (busy) return;
    const p = proj();
    if (!p) {
      staged[role] = null; err = ''; again = null;
      toast('Copy ' + role + ' cleared'); repaintTiles();
      return;
    }
    busy = true; err = ''; again = null;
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
  document.addEventListener('click', (ev) => {
    const b = ev.target.closest && ev.target.closest('button'); if (!b) return;
    if (b.dataset.chAssign) { ev.preventDefault(); assign(b.dataset.chAssign, b.dataset.chR); }
    else if (b.dataset.chForce && again) { ev.preventDefault(); assign(again.driveId, again.role, true); }
    else if (b.dataset.chClear) { ev.preventDefault(); clear(b.dataset.chClear); }
    else if (b.dataset.chGo) { ev.preventDefault(); if (typeof show === 'function') show(b.dataset.chGo); }
  });
  const sig = () => (staged.A ? staged.A.drive_id : '') + ':' + (staged.B ? staged.B.drive_id : '') + ':' + err + ':' + (busy ? '1' : '0');
  window.DITChoosers = { html, assign, clear, flushToProject, slot, hasReadyDrive, sig, state: () => ({ err, busy, staged }) };
})();
