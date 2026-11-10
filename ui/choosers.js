'use strict';
/* Copy A / Copy B CHOOSERS.
   Used by the Card ready panel (newcard.js) and by the tile of a card that waits for a backup drive (app.js). The known backup drives come WITH the card from /api/state
   (card.backup_choices, built from the same list as GET /api/drives/all: name, free space, plugged in or not), so the box repaints by itself when a drive appears.
   Picking one assigns it to this project's Copy A / Copy B with the SAME call Setup uses (POST /api/drive/assign). Assigning starts nothing by itself here: whether the card then
   starts by itself is the existing setting card_start, said in plain words. Drives that are not offered (Ignored, Off limits, system disks, cards, never answered) are one muted
   line with a direct link to the Drives tab. Uses esc, fb, api, poll, toast, show, S (app.js). */
(() => {
  let err = '', busy = false;
  const proj = () => (S.st && S.st.project) || null;
  const assigned = (role) => ((S.st && S.st.cards) || []).find((x) => x.type === 'drive' && x.role === role) || null;
  const status = (d) => (d.plugged_in ? 'plugged in' : 'not plugged in') + (d.free != null ? ' · ' + fb(d.free) + ' free' + (d.free_is_last_known ? ' (last known' + (d.free_at ? ' ' + String(d.free_at).slice(0, 10) : '') + ')' : '') : '');
  function box(role, c, dis) {
    const cur = assigned(role);
    const opts = (c.backup_choices || []).filter((d) => !cur || cur.drive_id !== d.drive_id);
    return `<div class="ch-box" data-ch-role="${role}"><b>Copy ${role}</b>
      ${cur ? `<div class="ch-cur" data-ch-cur>${esc(cur.name)} · ${cur.attached ? 'plugged in' : 'not plugged in'}${cur.free != null ? ' · ' + esc(fb(cur.free)) + ' free' : ''} ${S.ro ? '' : `<button type="button" class="btn ghost" data-ch-clear="${role}">Remove</button>`}</div>` : `<div class="ch-cur muted" data-ch-cur>No backup drive chosen for Copy ${role}</div>`}
      <div class="ch-opts" role="group" aria-label="Choose the backup drive for Copy ${role}">${opts.length ? opts.map((d) => `<button type="button" class="btn ch-b" data-ch-assign="${d.drive_id}" data-ch-r="${role}" ${dis}><b>${esc(d.name)}</b><span class="muted small">${esc(status(d))}</span></button>`).join('') : '<span class="muted small">No other backup drive is known.</span>'}</div></div>`;
  }
  function html(c) {
    if (!proj()) return '';
    const dis = S.ro || busy ? 'disabled' : '';
    const auto = S.st && S.st.settings && S.st.settings.card_start === 'auto';
    const n = c.other_known || 0;
    return `<div class="ch" data-ch><div class="ch-grid">${box('A', c, dis)}${box('B', c, dis)}</div>
      <p class="muted small" data-ch-auto>${auto ? 'Your setting starts a card by itself as soon as a backup drive is ready.' : 'Choosing a drive does not start the copy. Press Start when you are ready.'}</p>
      ${err ? `<div class="note" role="alert" data-ch-err>${esc(err)}${again && !S.ro ? ` <button type="button" class="btn" data-ch-force>Assign it here anyway</button>` : ''}</div>` : ''}
      <p class="muted small" data-ch-more>${n ? esc(n + (n === 1 ? ' other drive is' : ' other drives are') + ' known but not offered as backup targets (not chosen yet, ignored, off limits, or a card). ') : ''}<button type="button" class="linkbtn" data-ch-go="drives">Open the Drives tab to see every drive and set its role</button></p></div>`;
  }
  let again = null;                                   /* {driveId, role}: a refusal he can overrule ("belongs to another project"): one button sends it again with force */
  async function assign(driveId, role, force) {
    const p = proj(); if (!p || busy) return;
    busy = true; err = ''; again = null;
    try { await api('/drive/assign', force ? { drive_id: +driveId, project_id: p.id, role, force: true } : { drive_id: +driveId, project_id: p.id, role }); toast('Copy ' + role + ' chosen'); }
    catch (e) { err = e.message || 'That drive could not be assigned.'; if (e.canForce) again = { driveId, role }; }
    busy = false; await poll();
    if (window.DITNewCard) DITNewCard.render(true);
  }
  async function clear(role) {                         /* his undo of a wrong choice: the slot is emptied, nothing on the drive is touched */
    const p = proj(); if (!p || busy) return;
    busy = true; err = ''; again = null;
    try { await api('/drive/unassign', { project_id: p.id, role }); toast('Copy ' + role + ' cleared'); }
    catch (e) { err = e.message || 'That could not be cleared.'; }
    busy = false; await poll();
    if (window.DITNewCard) DITNewCard.render(true);
  }
  document.addEventListener('click', (ev) => {
    const b = ev.target.closest && ev.target.closest('button'); if (!b) return;
    if (b.dataset.chAssign) { ev.preventDefault(); assign(b.dataset.chAssign, b.dataset.chR); }
    else if (b.dataset.chForce && again) { ev.preventDefault(); assign(again.driveId, again.role, true); }
    else if (b.dataset.chClear) { ev.preventDefault(); clear(b.dataset.chClear); }
    else if (b.dataset.chGo) { ev.preventDefault(); if (typeof show === 'function') show(b.dataset.chGo); }
  });
  window.DITChoosers = { html, assign, state: () => ({ err, busy }) };
})();
