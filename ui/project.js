'use strict';
/* PROJECT TAB.
   Everything about ONE project in one page, in collapsible sections (shell.js gives every h2.sec its chevron, sections.js its grip), all editable at any time, no modals:
   Project (current + picker + New project), Details, Cameras, Shooting days, Backup drives, Destination folders, Objects, Reports defaults, Rename and delete, Deleted projects.
   Settings > Setup keeps only what is app-wide. It reuses: DITProjDetails (details grid), DITModelPick (camera model list), DITChoosers (Copy A / Copy B), DITFolders + DITRules (folders),
   DITLocate.mountProject (objects override), DITEditors / DITSafety / DITSound panels (expected settings, cards per day, camera and sound names). Uses $, $$, esc, fb, S, api, act, show, toast, poll (app.js). */
(() => {
  const dis = () => (S.ro ? 'disabled' : '');
  const isDel = (p) => !!(p.deleted_at && (!p.restored_at || p.restored_at < p.deleted_at));

  function topHtml(pr, cur) {
    const live = pr.filter((p) => !isDel(p));
    const opts = live.map((p) => `<option value="${p.id}" ${cur && cur.id === p.id ? 'selected' : ''}>${esc(p.name)}</option>`).join('');
    return `<h2 class="sec" data-sec="project-now">Project</h2><div class="panel pj-top" id="pj-top">
      <div class="pj-now"><span class="pj-cur ${cur ? '' : 'muted'}" id="pj-cur">${cur ? esc(cur.name) : 'No project'}</span></div>
      <div class="row pj-pick">${live.length ? `<label class="f">Project<select id="pj-pick" ${dis()}>${cur ? '' : '<option value="">Choose a project</option>'}${opts}</select></label>` : '<span class="muted">No project yet. Create the first one below.</span>'}<button type="button" class="btn" id="pj-newgo" ${dis()}>New project</button></div></div>`;
  }
  function newHtml() {
    return `<h2 class="sec" data-sec="project-new">New project</h2><div class="panel" id="pj-new">
      <div class="row"><label class="f">Project name<input id="np" size="34" maxlength="80" placeholder="2026-11-CLIENT-DESCRIPTION" autocomplete="off"></label><label class="f">Client<input id="npc" size="14" autocomplete="off"></label><label class="f">GB per shooting day (estimate)<input id="npg" size="6" value="200" inputmode="decimal"></label></div>
      ${window.DITProjDetails ? DITProjDetails.createBlock() : ''}
      <div class="row"><button class="btn pri" data-a="newproject" ${dis()}>Create and use</button><span class="muted small">Any name works. If it is not in the studio style, one line offers the formatted version.</span></div></div>`;
  }
  function daysHtml(cur, det) {
    return `<h2 class="sec" data-sec="project-days">Shooting days</h2><div class="panel"><div class="row">${det.days.map((d) => `<span class="chip ${d.status === 'open' ? 'ok' : ''}">D${String(d.n).padStart(2, '0')} ${esc(d.date)} · ${d.cards} cards · ${esc(d.status)}</span>`).join('') || '<span class="muted">No shooting day yet.</span>'}<button class="btn" data-a="addday" ${dis()}>Add today's shooting day</button></div><div class="muted small">A first card also opens today's day by itself.</div></div>`;
  }
  function camsHtml(cur, det, gear) {
    const cams = gear.gear.filter((g) => g.grp === 'Cameras'), lenses = gear.gear.filter((g) => g.grp === 'Lenses');
    const nextName = window.DITModelPick ? DITModelPick.nextName(det.cameras || []) : 'Cam A';
    return `<h2 class="sec" data-sec="project-cameras">Cameras</h2><div class="panel">${det.cameras.length ? `<table><tr><th>Camera</th><th>Asset</th><th>Brand / model</th><th>Body serial</th><th>Operator</th><th>Formats / color</th><th>Lenses</th></tr>${det.cameras.map((c) => `<tr><td>${esc(c.label)}</td><td>${esc(c.gear ? c.gear.code || c.gear.uid : '')}</td><td>${esc(c.brand || '')} ${esc(c.model || '')}</td><td>${esc(c.body_serial || '')}</td><td>${esc(c.operator || '')}</td><td>${esc(c.formats || '')} ${esc(c.colour || '')}</td><td>${c.lenses.map((l) => esc(l.name)).join(', ')}</td></tr>`).join('')}</table>` : '<div class="muted">No cameras yet. Add one below.</div>'}
      <div class="row mp-row"><label class="f">Name<input id="cm-l" placeholder="${esc(nextName)}" size="8"></label>
        <div class="f"><label for="cm-mp">Camera model</label><span class="mp" data-mp><input id="cm-mp" data-mp-input role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="cm-mp-list" autocomplete="off" spellcheck="false" placeholder="Search the list or type your own" size="26"><ul id="cm-mp-list" role="listbox" aria-label="Camera models" hidden></ul><span class="sr mp-say" aria-live="polite"></span></span></div>
        <label class="f">Gear item (fills the serial)<select id="cm-g"><option value="">none</option>${cams.map((g) => `<option value="${esc(g.uid)}" data-serial="${esc(g.serial || '')}">${esc(g.code || g.uid)} ${esc(g.name)}${g.serial ? ' · ' + esc(g.serial) : ''}</option>`).join('')}</select></label>
        <label class="f">Body serial (optional)<input id="cm-s" size="12" placeholder="read from the clips"></label><label class="f">Operator<input id="cm-o" size="10"></label><label class="f">Native formats / log<input id="cm-f" size="16" placeholder="XAVC-I, S-Log3"></label>
        <label class="f">Lens<select id="cm-lens"><option value="">none</option>${lenses.map((g) => `<option value="${esc(g.uid)}">${esc(g.code || g.uid)} ${esc(g.name)}</option>`).join('')}</select></label><button class="btn pri" data-a="addcam" ${dis()}>Add camera</button></div>
      ${det.cards.length ? `<details class="sec2"><summary>Card roster (${det.cards.length})</summary><table><tr><th>Card</th><th>Camera</th><th>Operator</th><th>Identity evidence stored</th></tr>${det.cards.map((c) => `<tr><td>${esc(c.card_label)}</td><td>${esc(c.camera || '')}</td><td>${esc(c.operator || '')}</td><td>${[c.volume_uuid && 'volume UUID', c.serial && 'serial', c.id_token && 'ID file', c.volume_name && 'name ' + c.volume_name].filter(Boolean).join(', ')}</td></tr>`).join('')}</table><div class="muted small">Cards also register themselves when their files clearly name one of the cameras above, or from the action card (Choose camera).</div></details>` : ''}</div>`;
  }
  async function drivesHtml(cur, det) {
    const ch = window.DITChoosers ? await DITChoosers.fetchOptions() : [];             /* the dropdown options come from the server (dit/alldrives.backup_options) */
    return `<h2 class="sec" data-sec="project-drives">Backup drives</h2><div class="panel" id="pj-drives">${window.DITChoosers ? DITChoosers.html({ backup_choices: ch, other_known: 0 }) : ''}<div class="muted small">Plug a new drive in and choose "Use as a backup drive" when it asks. A drive that says "Not proven" first needs Prepare drive on its card. Choosing a drive starts nothing.</div></div>`;
  }
  async function repaintDrives() {                              /* the Backup drives panel only: a choice must not redraw the whole page */
    const h = $('#pj-drives'); if (!h || S.view !== 'project' || !window.DITChoosers) return;
    const el = h.querySelector('[data-ch]'); if (!el) return;
    const ch = await DITChoosers.fetchOptions(); if (!document.body.contains(el)) return;
    const af = document.activeElement, fk = af && el.contains(af) && af.dataset && af.dataset.chSelect ? af.dataset.chSelect : null;
    el.outerHTML = DITChoosers.html({ backup_choices: ch, other_known: 0 });
    if (fk) { const f = h.querySelector(`[data-ch-select="${fk}"]`); if (f) f.focus({ preventScroll: true }); }
  }
  async function repHtml(cur) {
    let f = null; try { f = await api('/report/furniture?project=' + cur.id); } catch (e) { f = null; }
    if (!f || !f.project_defaults) return '';
    const d = f.project_defaults, ro = dis();
    const opt = (list, v, blank) => `<option value="">${blank}</option>` + list.map((x) => `<option ${x === v ? 'selected' : ''}>${esc(x)}</option>`).join('');
    const rl = Object.fromEntries((f.roles || []));
    const roleKeys = Object.keys(d.roles || {});
    return `<h2 class="sec" data-sec="project-reports">Reports defaults</h2><div class="panel" id="pj-rep"><div class="muted small" style="margin-bottom:8px">Blank means this Mac's setting. These apply to every report of ${esc(cur.name)}.</div>
      <div class="pd-grid"><label class="f">Report set made after each card<select id="rd-preset" ${ro}>${opt(Object.keys(f.presets || {}), d.preset, 'Mac setting (' + esc(f.auto || 'Auto per card') + ')')}</select></label>
      <label class="f">Clip report layout<select id="rd-layout" ${ro}>${opt(Object.keys(f.layouts || {}), d.layout, 'Mac setting')}</select></label>
      <label class="f">Contact line<input id="rd-contact" value="${esc(d.contact || '')}" maxlength="200" ${ro}></label>
      ${roleKeys.map((k) => `<label class="f">${esc(rl[k] || k)}<input data-rd-role="${esc(k)}" value="${esc(d.roles[k] || '')}" maxlength="200" ${ro}></label>`).join('')}</div>
      <div class="row pd-foot"><button type="button" class="btn pri" id="rd-save" ${ro}>Save report defaults</button><span class="muted small" id="rd-msg" role="status" aria-live="polite"></span></div></div>`;
  }
  function renameHtml(cur) {
    return `<h2 class="sec" data-sec="project-rename">Rename and delete</h2><div class="panel" id="pj-ren"><div class="row"><label class="f">Project name<input id="pj-rn" size="34" maxlength="80" value="${esc(cur.name)}" ${dis()} autocomplete="off"></label><button class="btn" id="pj-rngo" ${dis()}>Rename</button>${delBtn('project', cur.id, cur.name)}</div>
      <div class="muted small" id="pj-rnmsg" role="status" aria-live="polite">Folders already copied on backup drives keep their names. New offloads and reports use the new one.</div></div>`;
  }

  async function paintProject() {
    const pr = (await api('/projects')).projects || [], cur = S.st.project, main = $('#main');
    const det = cur ? await api('/project/' + cur.id) : null; S.proj = det;
    const gear = cur ? await api('/gear') : null;
    if (window.DITProjDetails) await DITProjDetails.loadDefaults(true);
    const fo = cur && window.DITFolders && DITFolders.available() ? await DITFolders.load(cur.id).catch(() => null) : null;
    const parts = [topHtml(pr, cur), newHtml()];
    if (cur) {
      parts.push(window.DITProjDetails ? `<h2 class="sec" data-sec="project-details">Details</h2>` + DITProjDetails.sectionHtml(cur, det.details) : '');
      parts.push(camsHtml(cur, det, gear), daysHtml(cur, det), await drivesHtml(cur, det));
      parts.push(window.DITRules ? DITRules.foldersHtml(fo, cur) : '');
      parts.push(`<h2 class="sec" data-sec="project-objects">Objects</h2><div class="panel pj-objects" id="pj-objects"><span class="skel"></span></div>`);
      parts.push(await repHtml(cur), renameHtml(cur));
    }
    if (S.view !== 'project') return;                       /* he moved on while the data loaded: draw nothing over his page */
    const kept = window.DITKeep && main.dataset.pj === String(cur ? cur.id : '') ? DITKeep.snap(main) : null;                          /* everything he has typed on this page (New project, Cameras, Reports defaults, Rename...) survives every redraw of it (a tab revalidation must never empty a form) */
    main.innerHTML = parts.join('');
    if (kept) DITKeep.restore(main, kept);
    main.dataset.pj = String(cur ? cur.id : '');
    if (cur) {
      if (window.DITRules) DITRules.bindFolders(main);
      if (window.DITFolders && fo) DITFolders.paintSummary(cur.id);
      if (window.DITLocate && DITLocate.mountProject) DITLocate.mountProject($('#pj-objects', main), cur).catch(() => {});
      else { const h = $('#pj-objects', main); if (h) { h.previousElementSibling.remove(); h.remove(); } }
      for (const f of [window.DITEditors && DITEditors.expectedPanel, window.DITSafety && DITSafety.cardsPanel, window.DITSound && DITSound.namesPanel]) if (f && S.view === 'project') await f().catch((e) => console.error(e));
      if (S.st.dual && S.view === 'project') { const d = await deletedList('projects'); if (d && S.view === 'project') { const h = document.createElement('div'); h.id = 'pjdel-host'; h.innerHTML = d; main.appendChild(h); } }
    } else if (S.st.dual) { const d = await deletedList('projects'); if (d) main.insertAdjacentHTML('beforeend', d); }
  }

  /* one paint at a time: the panels of other files append themselves to #main, so two paints at once would stack their sections twice. A call during a paint asks for one more paint after it. */
  let busy = null, again = false;
  function viewProject() {
    if (busy) { again = true; return busy; }
    busy = (async () => { do { again = false; await paintProject(); } while (again); })().finally(() => { busy = null; });
    return busy;
  }

  /* the formatted-name offer on create is DITProjName (projname.js): a typed name is never refused, one line offers the formatted version */
  document.addEventListener('input', (e) => { if (e.target.id === 'np' && window.DITProjName) DITProjName.clear('project'); });
  document.addEventListener('change', async (e) => {
    const t = e.target;
    if (t.id === 'pj-pick' && t.value) { await act('/project/active', { id: +t.value }, 'Active'); show('project'); }
  });
  document.addEventListener('click', async (e) => {
    const b = e.target.closest && e.target.closest('button'); if (!b) return;
    if (b.id === 'pj-newgo') { const f = $('#np'); if (f) { f.scrollIntoView({ block: 'center' }); f.focus(); } return; }
    if (b.id === 'pj-rngo') {
      const cur = S.st.project, inp = $('#pj-rn'), msg = $('#pj-rnmsg'); if (!cur || !inp) return;
      try { const r = await api('/project/' + cur.id + '/rename', { name: inp.value }); await poll(); await show('project'); toast(r.old_name === r.name ? 'Name unchanged' : 'Renamed to ' + r.name); }
      catch (er) { if (msg) msg.textContent = er.message || 'That name was not accepted.'; }
      return;
    }
    if (b.id === 'rd-save') {
      const cur = S.st.project, msg = $('#rd-msg'); if (!cur) return;
      const roles = {}; $$('[data-rd-role]').forEach((i) => { roles[i.dataset.rdRole] = i.value; });
      try { await api('/project/' + cur.id + '/report-defaults', { preset: $('#rd-preset').value, layout: $('#rd-layout').value, contact: $('#rd-contact').value, roles }); if (msg) msg.textContent = 'Saved. The next report of this project uses them.'; }
      catch (er) { if (msg) msg.textContent = er.message || 'The defaults were not saved.'; }
    }
  });
  if (typeof VIEWS !== 'undefined') VIEWS.project = viewProject;
  if (typeof TABOF !== 'undefined') TABOF.project = 'project';
  window.DITProject = { view: viewProject, repaintDrives };
})();
