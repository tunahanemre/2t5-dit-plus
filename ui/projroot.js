'use strict';
/* PROJECT FOLDERS AT THE DRIVE ROOT. Classic script, loaded after app.js. Uses api, askMsg, undoMsg, toast, poll, esc (app.js).
   GET /api/project-root -> {old_layout:{<drive root>:{wrapper, projects:[], proxies}}, last:{batch, ts, ops}|null, busy}
   POST /api/project-root/migrate {dry_run: false moves; without it the call only plans} -> {batch, drives:{<root>:{moved, collisions, docs, proxies, removed_dirs, left, mhl:[{ok}], partial_duplicates}}}
   POST /api/project-root/undo {batch?} -> {undone, errors, mhl}
   The old layout (a _DIT-OFFLOADS wrapper, a drive-level _DIT-PROXIES) is offered ONCE per page load as a message with "Move now"; the result message carries Undo. A rename on the same drive only. */
(() => {
  const label = (root) => String(root).split('/').filter(Boolean).pop();
  async function once() {
    let st; try { st = await api('/project-root'); } catch (e) { return; }
    if (!st || st.busy) return;
    const old = Object.entries(st.old_layout || {}).filter(([, v]) => v.wrapper || v.proxies);
    if (!old.length) return;
    const names = old.map(([r, v]) => label(r) + (v.projects.length ? ' (' + v.projects.join(', ') + ')' : '')).join('; ');
    askMsg('Project folders on ' + names + ' still sit inside _DIT-OFFLOADS. Move them to the drive root, with the reports in 01-DOCs and the proxies in 00-ASSETs?', 'Move now', async () => {
      const r = await api('/project-root/migrate', { dry_run: false });
      const d = Object.values(r.drives || {});
      const bad = d.some((x) => (x.mhl || []).some((m) => m.ok === false) || (x.errors || []).length);
      const stop = d.reduce((n, x) => n + (x.collisions || []).length, 0);
      undoMsg((bad ? 'Moved, but check the report: ' : 'Moved. ') + (stop ? stop + ' name(s) already existed and were left alone. ' : '') + 'Undo puts everything back.',
        async () => { await api('/project-root/undo', { batch: r.batch }); await poll(); }, 'Put back', 600000);
      await poll();
    }, 'Moved');
  }
  window.addEventListener('load', () => { setTimeout(once, 2500); });
})();
