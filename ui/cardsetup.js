'use strict';
/* IN-TILE CARD OFFLOAD SETUP.
   Renders Project (existing project picker newest-first + New project with 2026-11-CLIENT-DESCRIPTION + Create and use + More details via DITProjDetails)
   and Copy A / Copy B choosers (DITChoosers) directly inside an uncopied waiting card tile on the Offload page, with one "Start offload" button in the footer.
   In-page, no modal, no layout jumps, US spelling; every sentence points to a control visible right inside the tile. */
(() => {
  let projects = null, loadingProj = false, defaultsReady = false, loadingDef = false, busy = false;
  const drafts = {}, err = {}, asks = {};
  const slug = (k) => String(k || 'card').replace(/[^A-Za-z0-9_-]/g, '_');
  const needs = (c) => !!(c && c.type === 'card' && !c.copied && !c.job_id && (c.state === 'waiting' || c.state === 'waiting_copy') && c.label !== 'Identifying' && !c.role_choice);      /* a waiting card with no job ALWAYS carries its own setup (project, Copy A/B, Start), also when he answered Copy this card (copy_chosen): the "Card ready" panel below the grid was out of sight. Was: a card he answered Copy this card for has the Card ready panel (newcard.js): never two Start buttons */
  const canStart = (c) => !!(needs(c) && !S.ro && !busy && S.st && S.st.project && (window.DITChoosers ? DITChoosers.hasReadyDrive(c) : c.backup_ready));
  const repaint = () => { if (S.st && S.view === 'offload' && typeof patchCards === 'function') patchCards(S.st.cards); };

  function ensureLoaded() {
    const cur = S.st && S.st.project;
    if ((projects === null || (cur && !projects.some((p) => p.id === cur.id))) && !loadingProj) {
      loadingProj = true;
      api('/projects').then((r) => {
        projects = ((r && r.projects) || []).filter((p) => !p.deleted_at && !p.deleted);
      }).catch(() => { if (projects === null) projects = []; }).finally(() => { loadingProj = false; repaint(); });
    }
    if (!defaultsReady && !loadingDef && window.DITProjDetails && DITProjDetails.loadDefaults) {
      loadingDef = true;
      DITProjDetails.loadDefaults().then(() => { defaultsReady = true; }).catch(() => { defaultsReady = true; }).finally(() => { loadingDef = false; repaint(); });
    }
  }

  function sortedProjects() {
    const cur = S.st && S.st.project;
    const base = (projects || []).filter((p) => !p.deleted_at && !p.deleted);
    if (cur && !base.some((p) => p.id === cur.id)) base.push({ id: cur.id, name: cur.name });
    return base.slice().sort((a, b) => String(b.name).localeCompare(String(a.name)) || (b.id - a.id));
  }

  function stateLine(c) {
    const hasProj = !!(S.st && S.st.project);
    const hasDrive = window.DITChoosers ? DITChoosers.hasReadyDrive(c) : !!c.backup_ready;
    const auto = !!(S.st && S.st.settings && S.st.settings.card_start === 'auto');
    if (!hasProj && !hasDrive) {
      return auto
        ? 'No active project: pick or create one below and choose a backup drive — offload starts by itself'
        : 'No active project: pick or create one below, choose a backup drive, then press Start offload';
    }
    if (!hasProj && hasDrive) {
      return auto
        ? 'No active project: pick or create one below — offload starts by itself'
        : 'No active project: pick or create one below, then press Start offload';
    }
    if (!hasDrive) return 'Waiting: no backup drive selected';
    return 'Ready: press Start offload to copy this card';
  }

  function noteHtml(c) {
    const hasProj = !!(S.st && S.st.project);
    const hasDrive = window.DITChoosers ? DITChoosers.hasReadyDrive(c) : !!c.backup_ready;
    const hasChoices = Array.isArray(c.backup_choices) && c.backup_choices.length > 0;
    const auto = !!(S.st && S.st.settings && S.st.settings.card_start === 'auto');
    if (!hasProj && !hasDrive) {
      return hasChoices
        ? `<div class="note warn" data-waiting><b>Offload setup needed.</b> Nothing has been copied. Pick or create a project and choose Copy A or Copy B below${auto ? ' — offload starts by itself once both are set.' : ', then press Start offload.'}</div>`
        : `<div class="note warn" data-waiting><b>Waiting for a project and backup drive.</b> Nothing has been copied. Pick or create a project below, and connect a backup drive or open the Drives tab below to set its role.</div>`;
    }
    if (!hasProj && hasDrive) {
      return `<div class="note warn" data-waiting><b>Project needed before copying.</b> Nothing has been copied. Pick an existing project or create a new one below${auto ? ' — offload starts by itself once set.' : ', then press Start offload.'}</div>`;
    }
    if (!hasDrive) {
      return hasChoices
        ? `<div class="note warn" data-waiting><b>Waiting for a backup drive.</b> Nothing has been copied. ${auto ? 'It starts by itself once a plugged-in backup drive is chosen. Choose one below.' : 'Choose one below, then press Start offload.'}</div>`
        : `<div class="note warn" data-waiting><b>Waiting for a backup drive.</b> Nothing has been copied. Connect a backup drive or open the Drives tab below to set its role${auto ? ' — it starts by itself once ready.' : ', then press Start offload.'}</div>`;
    }
    return `<div class="note" data-waiting><b>Ready to copy.</b> Nothing has been copied yet. Check Project and Copy A / Copy B below, then press <b>Start offload</b>.</div>`;
  }

  function html(c) {
    if (!needs(c)) return '';
    ensureLoaded();
    const id = slug(c.key), pdPrefix = 'cs-' + id;
    const cur = S.st && S.st.project;
    const list = sortedProjects();
    const dis = S.ro || busy ? 'disabled' : '';
    const selDis = S.ro || busy || !list.length ? 'disabled' : '';
    const d = window.DITProjDetails && DITProjDetails.defaults ? DITProjDetails.defaults() : {};
    const keep = window.DITProjDetails && DITProjDetails.keep ? DITProjDetails.keep : { open: {}, draft: {} };
    const more = window.DITProjDetails && DITProjDetails.grid
      ? `<details class="sec2 pd" id="${pdPrefix}-more" data-cs-more="${esc(c.key)}" data-pd-open="${pdPrefix}"${keep.open[pdPrefix] ? ' open' : ''}><summary>More details <span class="muted small">(production company, client, producer, director, DOP, DIT ... all optional)</span></summary>${DITProjDetails.grid(pdPrefix, { company: d.company, dit: d.dit, dop: d.dop, ...(keep.draft[pdPrefix] || {}) })}</details>`
      : '';
    const e = err[c.key] || '';
    return `<div class="cs-setup" data-cs="${esc(c.key)}" data-pd-prefix="${pdPrefix}" data-drive-key="${esc(c.drive_key || '')}" data-mount="${esc(c.mount || '')}">
      ${noteHtml(c)}
      <div class="cs-proj" data-cs-proj>
        <b>Project</b>
        <div class="fr">
          <label class="fr-l" for="cs-pick-${id}">Existing project</label>
          <div class="fr-c">
            <select id="cs-pick-${id}" data-cs-pick ${selDis}>${list.length ? `${cur ? '' : '<option value="" selected>Choose an existing project...</option>'}${list.map((p) => `<option value="${p.id}"${cur && p.id === cur.id ? ' selected' : ''}>${esc(p.name)}</option>`).join('')}` : '<option value="">No existing projects yet</option>'}</select>
          </div>
        </div>
        <div class="fr">
          <label class="fr-l" for="cs-np-${id}">New project</label>
          <div class="fr-c">
            <input id="cs-np-${id}" data-cs-np placeholder="2026-11-CLIENT-DESCRIPTION" value="${esc(drafts[c.key] || '')}" maxlength="120" autocomplete="off" spellcheck="false" ${dis}>
            <button type="button" class="btn${cur ? '' : ' pri'}" data-cs-create ${dis}>Create and use</button>
          </div>
        </div>
        ${window.DITProjName && asks[c.key] ? DITProjName.lineHtml('cs', asks[c.key]) : ''}
        ${more}
        ${e ? `<div class="note bad" role="alert" data-cs-err>${esc(e)}</div>` : ''}
      </div>
      ${window.DITChoosers ? DITChoosers.html(c) : ''}
    </div>`;
  }

  async function pickProject(sel) {
    const host = sel.closest('[data-cs]'); if (!host || busy) return;
    const key = host.dataset.cs, pid = +sel.value;
    if (!pid || (S.st && S.st.project && S.st.project.id === pid)) return;
    const opt = sel.selectedOptions && sel.selectedOptions[0];
    const pname = opt ? opt.textContent : '';
    busy = true; delete err[key];
    if (window.DITInstant && DITInstant.guess) {
      DITInstant.guess((st) => { st.project = { id: pid, name: pname }; st.day = null; }, (p) => p === '/project/active');
    }
    try {
      await api('/project/active', { id: pid });
      if (window.DITChoosers && DITChoosers.flushToProject) await DITChoosers.flushToProject(pid);
      toast('Project selected');
    } catch (e) { err[key] = e.message || 'Could not switch project.'; }
    busy = false; await poll(); repaint();
  }

  const creating = new Set(), justMade = {};                /* tile key -> a create is in flight / finished a moment ago */
  async function createProject(host, chosen) {
    if (!host || busy) return;
    const key = host.dataset.cs, pdPrefix = host.dataset.pdPrefix;
    if (creating.has(key)) return;                         /* Enter + click, or a double click: ONE create per tile, claimed before the first await (the second call used to find the form already emptied and show "Type a project name first." right after the project was made) */
    const inp = $('[data-cs-np]', host);
    const raw = (chosen || (inp && inp.value) || drafts[key] || '').trim();
    if (!raw && Date.now() - (justMade[key] || 0) < 5000) return;     /* the project was just created from this tile: an echo of the same gesture is not "no name" */
    if (raw) creating.add(key);
    const det = window.DITProjDetails && DITProjDetails.read ? (DITProjDetails.read(pdPrefix) || {}) : {};      /* every typed value is read NOW, in the click: the name check below is a network call and the tile is drawn again meanwhile */
    try { await createProject2(host, key, pdPrefix, raw, chosen, det); } finally { creating.delete(key); }
  }
  async function createProject2(host, key, pdPrefix, raw, chosen, det) {
    if (!raw) {
      err[key] = 'Type a project name first (for example 2026-11-CLIENT-DESCRIPTION).';
      repaint();
      const f = $(`.dc[data-key="${CSS.escape(key)}"] [data-cs-np]`); if (f) f.focus();
      return;
    }
    delete asks[key];
    if (!chosen && window.DITProjName) {                  /* any usable name is accepted: a name that is not house style gets ONE in-tile line with the formatted version (projname.js) */
      const c = await DITProjName.check(raw);
      if (!c.ok || !c.house) { asks[key] = c; repaint(); return; }
    }
    busy = true; delete err[key]; repaint();
    try {
      const r = await api('/project', { name: raw, client: det.client || '', notes: det.notes || '', daily_gb: 200, details: det });
      const pid = r && r.id;
      delete drafts[key]; delete asks[key]; delete err[key]; justMade[key] = Date.now();
      if (window.DITProjDetails && DITProjDetails.clearDraft) DITProjDetails.clearDraft(pdPrefix);
      projects = null;
      defaultsReady = false;
      if (pid && window.DITChoosers && DITChoosers.flushToProject) await DITChoosers.flushToProject(pid);
      toast('Project created');
    } catch (e) {
      err[key] = e.message || 'Could not create project.';
    }
    busy = false; await poll(); repaint();
    if (err[key]) { const f = $(`.dc[data-key="${CSS.escape(key)}"] [data-cs-np]`); if (f) f.focus(); }
  }

  async function startOffload(btn) {
    if (busy) return;
    const tile = btn.closest('.dc'), cardKey = tile ? tile.dataset.key : '';
    const driveKey = btn.dataset.driveKey || '', mount = btn.dataset.mount || '';
    if (!driveKey) return;
    busy = true; if (cardKey) delete err[cardKey];
    try {
      await api('/drives/' + encodeURIComponent(driveKey) + '/start', mount ? { mount } : {});
      toast('Offload started');
    } catch (e) {
      if (cardKey) err[cardKey] = e.message || 'The offload did not start.';
      else toast(e.message || 'The offload did not start.', 5000);
    }
    busy = false; await poll(); repaint();
  }

  document.addEventListener('input', (ev) => {
    const i = ev.target; if (!i || !i.hasAttribute || !i.hasAttribute('data-cs-np')) return;
    const host = i.closest('[data-cs]'); if (!host) return;
    drafts[host.dataset.cs] = i.value;
    if (err[host.dataset.cs]) { delete err[host.dataset.cs]; const e = $('[data-cs-err]', host); if (e) e.remove(); }          /* a refusal about the OLD text goes away when he types again */
    if (asks[host.dataset.cs]) { delete asks[host.dataset.cs]; if (window.DITProjName) DITProjName.clear('cs'); }
  });
  document.addEventListener('keydown', (ev) => {
    const i = ev.target; if (ev.key !== 'Enter' || !i || !i.hasAttribute || !i.hasAttribute('data-cs-np')) return;
    ev.preventDefault(); createProject(i.closest('[data-cs]'));
  });
  document.addEventListener('change', (ev) => {
    const s = ev.target; if (!s || !s.hasAttribute || !s.hasAttribute('data-cs-pick')) return;
    pickProject(s);
  });
  document.addEventListener('click', (ev) => {
    const b = ev.target.closest && ev.target.closest('button'); if (!b) return;
    if (b.hasAttribute('data-cs-create')) { ev.preventDefault(); createProject(b.closest('[data-cs]')); return; }
    if (b.dataset.a === 'startcard') { ev.preventDefault(); startOffload(b); return; }
    if (['delproject', 'undoproject', 'newproject'].includes(b.dataset.a)) { projects = null; }
  });

  function sig(c) {
    const p = S.st && S.st.project;
    const cs = (S.st && S.st.settings && S.st.settings.card_start) || 'ask';
    const pl = projects === null ? 'loading' : projects.map((x) => x.id + ':' + x.name).join(',');
    const ch = window.DITChoosers && DITChoosers.sig ? DITChoosers.sig() : '';
    return [p ? p.id + ':' + p.name : 'none', cs, pl, defaultsReady ? '1' : '0', busy ? '1' : '0', err[c.key] || '', asks[c.key] ? (asks[c.key].formatted || asks[c.key].error || 'ask') : '', ch].join('|');
  }

  if (window.DITProjName) DITProjName.on.cs = (name, el) => createProject((el && el.closest && el.closest('[data-cs]')) || $('[data-cs]'), name);     /* the tile the line belongs to, not the first tile */
  window.DITCardSetup = { needs, canStart, stateLine, html, sig, invalidateProjects: () => { projects = null; } };
})();
