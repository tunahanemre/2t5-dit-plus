'use strict';
/* RELINK MEDIA (2026-11-11).
   An offline clip shows an offline thumbnail; there is no change-source-folder function.
   Mirrors DaVinci Resolve's names and steps: a clip whose file is gone shows the red "Media Offline" picture; the right-click menu has "Relink Selected Clips..." (and "Relink All
   Offline Clips..."); the dialog "Relink Media" asks for a folder, searches its subfolders and offers a disk search when something is not found. Underneath, DIT+ is stricter than
   Resolve: name + size find the candidates and the checksum recorded at the offload CONFIRMS them. Nothing on a drive is moved or changed: only DIT+'s own paths are updated, with Undo.
   There is NO "Change Source Folder" and no bulk old-root to new-root replacement.
   Data: the library payload carries `offline: null | {reason, kind: drive|file|nocopy, drive, missing: [rel...]}` per clip; the thumbnail route itself answers the Media Offline picture.
   API: GET /api/relink/missing, POST /api/relink/search {folder, clips|all_missing}, GET /api/relink/search/<id>, POST /api/relink/apply {search, picks}, POST /api/relink/undo {batch},
        POST /api/relink/find-moved {drive}. Classic script, after player.js and slate.js. Uses $, $$, esc, api, toast, undoMsg, KIT, S, DITSlate, DITPlayer, DITFieldRow. No native dialog. */
const DITRelink = (() => {
  const key = (c) => c.job_id + '|' + c.rel;
  const SL = () => window.DITSlate;
  const clipsAll = () => (SL() ? SL().L.clips : []);
  const nameOf = (c) => (SL() && SL().cname ? SL().cname(c) : (c.name || String(c.rel).split('/').pop()));
  const offline = (c) => !!(c && c.offline);
  const base = (p) => String(p || '').split('/').pop();
  const QUAL = { 'name+size+checksum': 'Name, size and checksum', 'checksum (renamed)': 'Renamed: same checksum', 'name+size': 'Name and size only' };
  let dlg = null, run = null;

  /* the files a set of clips needs: every member of a take that is not there */
  const targetsOf = (cs) => { const out = [], seen = new Set(); cs.filter(offline).forEach((c) => (c.offline.missing || [c.rel]).forEach((r) => { const k = c.job_id + '|' + r; if (!seen.has(k)) { seen.add(k); out.push({ job_id: c.job_id, rel: r }); } })); return out; };
  const selected = () => (SL() ? [...SL().L.sel].map(SL().find).filter(Boolean) : []);

  /* ---------------------------------------------------------------- the dialog */
  const head = (t) => t;
  function close() { if (run) { run.dead = true; if (run.sid) api('/relink/search/' + run.sid + '/cancel', {}).catch(() => {}); } if (dlg) { const d = dlg; dlg = null; d.close(); } run = null; }
  function frame(title, html) {
    if (!dlg) { dlg = KIT.dialog({ title: head(title), wide: true, html: '<div id="rl-root" class="rl-root"></div>', onclose: () => { if (dlg) { dlg = null; if (run) { run.dead = true; } run = null; } } }); dlg.el.classList.add('rl-dlg'); }
    else { const h = dlg.el.querySelector('header h2'); if (h) h.textContent = title; }
    $('#rl-root', dlg.el).innerHTML = html;
    return $('#rl-root', dlg.el);
  }

  /* step 1: choose the folder (Resolve: "choose the folder where the media is") */
  function chooseStep(targets, label, opts) {
    opts = opts || {};
    const fr = typeof DITFieldRow !== 'undefined' ? DITFieldRow.html({ id: 'rl-folder', label: 'Folder or drive with the media', value: opts.folder || '', placeholder: '/Volumes/…', browse: true, keep: true, hint: 'DIT+ searches this folder and all the folders inside it.' })
      : '<input id="rl-folder" type="text" placeholder="/Volumes/…" spellcheck="false">';
    const root = frame('Relink Media', `<p class="rl-lead" data-rl-lead>${esc(label)}</p>${fr}<div class="rl-how small muted">A file is matched by name and size, then confirmed by the checksum DIT+ recorded when it was offloaded. Nothing is moved, renamed or changed on any drive.</div>
      <p class="why bad" id="rl-err" role="alert" hidden></p><div class="dlg-foot"><button type="button" class="btn" data-rl-cancel>Cancel</button><button type="button" class="btn pri" data-rl-search>Search</button></div>`);
    const go = () => { const f = ($('#rl-folder', root).value || '').trim(); if (!f) { const e = $('#rl-err', root); e.hidden = false; e.textContent = 'Choose the folder first.'; return; } search(targets, f, label); };
    root.onclick = (e) => { if (e.target.closest('[data-rl-cancel]')) close(); else if (e.target.closest('[data-rl-search]')) go(); };
    root.onkeydown = (e) => { if (e.key === 'Enter' && e.target.id === 'rl-folder') { e.preventDefault(); go(); } };
    setTimeout(() => { const i = $('#rl-folder', root); if (i) i.focus({ preventScroll: true }); }, 30);
  }

  /* step 2: the search runs; step 3: the preview */
  async function search(targets, folder, label, prevResults) {
    const mine = run = { dead: false, sid: null, targets, folder, label, kept: prevResults || [] };
    const root = frame('Relink Media', `<p class="rl-lead">Searching <b>${esc(folder)}</b> and its folders for ${targets.length} file${targets.length === 1 ? '' : 's'}…</p>
      <div class="rl-prog" role="status" aria-live="polite" id="rl-prog">Starting…</div><div class="dlg-foot"><button type="button" class="btn" data-rl-cancel>Cancel</button></div>`);
    root.onclick = (e) => { if (e.target.closest('[data-rl-cancel]')) close(); };
    let sid;
    try { sid = (await api('/relink/search', { folder, clips: targets })).id; } catch (e) { return chooseStep(targets, label, { folder }), (() => { const x = $('#rl-err'); if (x) { x.hidden = false; x.textContent = e.message; } })(); }
    mine.sid = sid;
    for (;;) {
      if (mine.dead) return;
      let v; try { v = await api('/relink/search/' + sid); } catch (e) { return fail(e.message); }
      const p = $('#rl-prog'); if (p) p.textContent = v.state === 'scanning' ? `Looking through folders… ${v.scanned.toLocaleString()} files seen` : v.state === 'matching' ? 'Matching names and sizes…' : v.state === 'hashing' ? `Checking checksums… ${v.hashed} of ${v.hash_total}` : v.state;
      if (v.state === 'done') return preview(v, targets, folder, label);
      if (v.state === 'error' || v.state === 'cancelled') return fail(v.error || 'The search was cancelled.');
      await new Promise((r) => setTimeout(r, 350));
    }
  }
  function fail(msg) { const r = frame('Relink Media', `<p class="why bad" role="alert">${esc(msg)}</p><div class="dlg-foot"><button type="button" class="btn pri" data-rl-cancel>Close</button></div>`); r.onclick = (e) => { if (e.target.closest('[data-rl-cancel]')) close(); }; }

  const matchText = (r) => (r.status === 'found' ? QUAL[r.quality] || r.quality : r.status === 'ambiguous' ? 'More than one file matches: choose one' : r.status === 'unverified' ? 'Name and size only (no checksum on record)' : (r.note || 'Not found'));
  function preview(v, targets, folder, label) {
    const prev = run && run.kept ? run.kept : [];
    const rows = v.results.slice(), nameOfRel = (r) => base(r.rel);
    const found = rows.filter((r) => r.status === 'found'), amb = rows.filter((r) => r.status === 'ambiguous'), unv = rows.filter((r) => r.status === 'unverified'), nf = rows.filter((r) => r.status === 'notfound');
    const line = (r, i) => {
      let where = '<span class="muted">—</span>', ctl = '';
      if (r.status === 'found') where = `<span class="rl-path" title="${esc(r.path)}">${esc(r.path)}</span>`;
      else if (r.status === 'unverified') { where = `<span class="rl-path" title="${esc(r.path)}">${esc(r.path)}</span>`; ctl = `<label class="rl-use"><input type="checkbox" data-rl-use="${i}"> Use this file anyway</label>`; }
      else if (r.status === 'ambiguous') where = `<span class="rl-choices" role="radiogroup" aria-label="Files that match ${esc(nameOfRel(r))}">${r.choices.map((c, j) => `<label class="rl-ch"><input type="radio" name="rl-pick-${i}" value="${j}" data-rl-pick="${i}"> <span class="rl-path" title="${esc(c.path)}">${esc(c.path)}</span></label>`).join('')}<label class="rl-ch"><input type="radio" name="rl-pick-${i}" value="-1" data-rl-pick="${i}" checked> Skip this clip</label></span>`;
      return `<tr data-rl-row="${i}" class="rl-${r.status}"><td class="rl-n" title="${esc(r.rel)}">${esc(nameOfRel(r))}</td><td>${where}${ctl}</td><td class="rl-m">${esc(matchText(r))}</td></tr>`;
    };
    const root = frame('Relink Media', `<p class="rl-lead" role="status" id="rl-sum"></p>
      <div class="rl-tw"><table class="rl-t"><thead><tr><th>Clip</th><th>Found at</th><th>Match</th></tr></thead><tbody>${rows.map(line).join('')}</tbody></table></div>
      <p class="small muted rl-note">${nf.length ? 'Not found in this folder. You can search a whole disk, or leave them offline.' : 'Only the paths DIT+ keeps are updated. Nothing on a drive is moved, renamed or changed, and you can Undo.'}</p>
      <p class="why bad" id="rl-err" role="alert" hidden></p>
      <div class="dlg-foot"><button type="button" class="btn" data-rl-cancel>Cancel</button>${nf.length || amb.length ? '<button type="button" class="btn" data-rl-disk>Search a Disk…</button>' : ''}<button type="button" class="btn" data-rl-again>Other Folder…</button><button type="button" class="btn pri" data-rl-apply>Relink</button></div>`);
    const picks = () => {
      const out = [];
      found.forEach((r) => out.push({ job_id: r.job_id, rel: r.rel, path: r.path }));
      rows.forEach((r, i) => {
        if (r.status === 'ambiguous') { const rd = $(`input[data-rl-pick="${i}"]:checked`, root); if (rd && +rd.value >= 0) out.push({ job_id: r.job_id, rel: r.rel, path: r.choices[+rd.value].path }); }
        if (r.status === 'unverified') { const cb = $(`input[data-rl-use="${i}"]`, root); if (cb && cb.checked) out.push({ job_id: r.job_id, rel: r.rel, path: r.path }); }
      });
      return out;
    };
    const sum = () => { const n = picks().length; $('#rl-sum', root).textContent = `${n} of ${rows.length} file${rows.length === 1 ? '' : 's'} will be relinked` + (nf.length ? ` · ${nf.length} not found` : '') + (amb.length ? ` · ${amb.length} to choose` : ''); const b = $('[data-rl-apply]', root); b.disabled = !n; b.textContent = n ? `Relink ${n} File${n === 1 ? '' : 's'}` : 'Relink'; };
    sum();
    root.onchange = sum;
    root.onclick = async (e) => {
      if (e.target.closest('[data-rl-cancel]')) return close();
      if (e.target.closest('[data-rl-again]')) return chooseStep(targets, label, { folder });
      if (e.target.closest('[data-rl-disk]')) return diskStep(rows.filter((r) => r.status !== 'found'), targets, label);
      if (e.target.closest('[data-rl-apply]')) {
        const b = $('[data-rl-apply]', root); b.disabled = true; b.textContent = 'Relinking…';
        try { const r = await api('/relink/apply', { search: v.id, picks: picks() }); done(r, label); } catch (x) { const er = $('#rl-err', root); er.hidden = false; er.textContent = x.message; b.disabled = false; sum(); }
      }
    };
  }

  /* "Search a Disk…": Resolve offers a disk search when the folder did not have it. Pick a mounted drive; the search runs over the whole drive for what is still missing. */
  async function diskStep(left, targets, label) {
    let vols = []; try { vols = (await api('/fs/browse?path=')).volumes || []; } catch (e) { /* none */ }
    vols = vols.filter((v) => v.name !== 'Home');
    const root = frame('Relink Media', `<p class="rl-lead">Search a whole disk for the ${left.length} file${left.length === 1 ? '' : 's'} still missing.</p>
      <div class="rl-vols" role="group" aria-label="Disks">${vols.map((v) => `<button type="button" class="btn rl-vol" data-rl-vol="${esc(v.path)}">${esc(v.name)}</button>`).join('') || '<p class="muted">No disk is plugged in.</p>'}</div>
      <div class="dlg-foot"><button type="button" class="btn" data-rl-cancel>Cancel</button></div>`);
    root.onclick = (e) => { if (e.target.closest('[data-rl-cancel]')) return close(); const b = e.target.closest('[data-rl-vol]'); if (b) search(left.map((r) => ({ job_id: r.job_id, rel: r.rel })), b.dataset.rlVol, label); };
  }

  /* done: say what happened, offer Undo (the one shared message) */
  async function done(r, label) {
    const n = (r.done || []).length, bad = r.refused || [];
    close();
    await refreshAll();
    if (n) undoMsg(`Relinked ${n} file${n === 1 ? '' : 's'}.` + (bad.length ? ` ${bad.length} refused.` : ''), async () => { await api('/relink/undo', { batch: r.batch }); await refreshAll(); }, 'Relink undone', 14000);
    else toast(bad.length ? 'Nothing was relinked: ' + bad[0].why : 'Nothing was relinked', 5000);
  }
  /* the Clips tab, the open Player, the open drawer and every count take the new paths */
  async function refreshAll() {
    const p = window.DITPlayer && DITPlayer.clip && DITPlayer.clip(), pk = p && key(p);
    try { if (SL() && document.querySelector('#lib')) await SL().reload(); } catch (e) { /* the page keeps what it has */ }
    clipsAll().forEach(() => 0);
    if (p && DITPlayer.open && SL()) { const c = SL().find(pk) || Object.assign(p, { offline: null }); try { DITPlayer.close(); } catch (e) { /* closed */ } DITPlayer.open(c); }
    decorate(); try { if (typeof poll === 'function') poll(); } catch (e) { /* none */ }
  }

  /* ---------------------------------------------------------------- the entry points */
  function open(cs, label) {
    const t = targetsOf(cs);
    if (!t.length) return toast('None of these clips is offline.', 2500);
    chooseStep(t, label || (cs.filter(offline).length === 1 ? `Relink ${nameOf(cs.filter(offline)[0])}. Choose the folder where the media is.` : `Relink ${cs.filter(offline).length} offline clips. Choose the folder where the media is.`));
  }
  const openSelected = () => open(selected(), null);
  async function openAll() {
    let m; try { m = await api('/relink/missing'); } catch (e) { return toast(e.message, 4000); }
    if (!m.count) return toast('No clip is offline.', 2500);
    chooseStep(m.missing.map((x) => ({ job_id: x.job_id, rel: x.rel })), `Relink all ${m.count} offline file${m.count === 1 ? '' : 's'}. Choose the folder where the media is.`);
  }
  /* "Find moved files on this drive": the whole drive is searched, the checksum decides; what is certain is relinked at once (Undo), the rest is asked */
  async function findMoved(mount, name) {
    run = { dead: false, sid: null };
    const root = frame('Find Moved Files', `<p class="rl-lead">Looking through <b>${esc(name || mount)}</b> for clips that were moved or renamed outside DIT+…</p><div class="rl-prog" role="status" aria-live="polite" id="rl-prog">Starting…</div><div class="dlg-foot"><button type="button" class="btn" data-rl-cancel>Cancel</button></div>`);
    root.onclick = (e) => { if (e.target.closest('[data-rl-cancel]')) close(); };
    const mine = run; let sid;
    try { sid = (await api('/relink/find-moved', { drive: mount })).id; } catch (e) { return fail(e.message); }
    mine.sid = sid;
    for (;;) {
      if (mine.dead) return;
      let v; try { v = await api('/relink/search/' + sid); } catch (e) { return fail(e.message); }
      const p = $('#rl-prog'); if (p) p.textContent = v.state === 'scanning' ? `Looking through the drive… ${v.scanned.toLocaleString()} files seen` : v.state === 'hashing' ? `Checking checksums… ${v.hashed} of ${v.hash_total}` : 'Matching…';
      if (v.state === 'error' || v.state === 'cancelled') return fail(v.error || 'Cancelled.');
      if (v.state === 'done') {
        const ask = v.results.some((r) => r.status === 'ambiguous' || r.status === 'unverified'), nfound = v.results.filter((r) => r.status === 'found').length;
        if (ask) return preview(v, v.results.map((r) => ({ job_id: r.job_id, rel: r.rel })), mount, 'Find moved files');
        if (!nfound) { const r = frame('Find Moved Files', `<p class="rl-lead">No moved file was found on this drive.</p><p class="small muted">${esc(v.results.length)} clip${v.results.length === 1 ? '' : 's'} recorded on it ${v.results.length === 1 ? 'is' : 'are'} still missing.</p><div class="dlg-foot"><button type="button" class="btn pri" data-rl-cancel>Close</button></div>`); r.onclick = (e) => { if (e.target.closest('[data-rl-cancel]')) close(); }; return; }
        try { const r = await api('/relink/apply', { search: sid, picks: [] }); return done(r, 'Find moved files'); } catch (e) { return fail(e.message); }
      }
      await new Promise((r) => setTimeout(r, 350));
    }
  }

  /* ---------------------------------------------------------------- the right-click menu (Resolve: Relink Selected Clips...) */
  let menu = null;
  function closeMenu() { if (menu) { menu.remove(); menu = null; document.removeEventListener('keydown', menuKey, true); } }
  function menuKey(e) {
    if (!menu) return; const items = $$('[role=menuitem]:not([aria-disabled=true])', menu), i = items.indexOf(document.activeElement);
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeMenu(); }
    else if (e.key === 'ArrowDown') { e.preventDefault(); (items[i + 1] || items[0]).focus(); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); (items[i - 1] || items[items.length - 1]).focus(); }
    else if (e.key === 'Tab') closeMenu();
  }
  async function showMenu(x, y, clip) {
    closeMenu();
    const sel = selected(), set = sel.some((c) => key(c) === key(clip)) ? sel : [clip], offSel = set.filter(offline), nOff = clipsAll().filter(offline).length;
    let drives = []; try { drives = (await api('/relink/missing')).drives || []; } catch (e) { /* the menu still works */ }
    const it = (id, text, on, extra) => `<button type="button" role="menuitem" class="rl-mi" data-rl-mi="${id}"${extra || ''} ${on ? '' : 'aria-disabled="true" tabindex="-1"'}>${esc(text)}</button>`;
    const m = menu = document.createElement('div'); m.className = 'rl-menu'; m.setAttribute('role', 'menu'); m.setAttribute('aria-label', 'Relink');
    m.innerHTML = it('sel', offSel.length > 1 ? 'Relink Selected Clips…' : 'Relink Selected Clips…', offSel.length > 0 && !S.ro) + it('all', 'Relink All Offline Clips…', (nOff > 0 || drives.length > 0) && !S.ro)
      + drives.map((d) => it('moved', `Find Moved Files on ${d.name}…`, !S.ro, ` data-mount="${esc(d.mount)}" data-name="${esc(d.name)}"`)).join('');
    document.body.appendChild(m);
    const w = m.offsetWidth, h = m.offsetHeight; m.style.left = Math.max(4, Math.min(x, innerWidth - w - 4)) + 'px'; m.style.top = Math.max(4, Math.min(y, innerHeight - h - 4)) + 'px';
    const f = $('[role=menuitem]:not([aria-disabled=true])', m); (f || m).focus && (f || m).focus();
    document.addEventListener('keydown', menuKey, true);
    m.addEventListener('click', (e) => {
      const b = e.target.closest('[data-rl-mi]'); if (!b || b.getAttribute('aria-disabled') === 'true') return; closeMenu();
      if (b.dataset.rlMi === 'sel') open(set, null); else if (b.dataset.rlMi === 'all') openAll(); else findMoved(b.dataset.mount, b.dataset.name);
    });
  }
  document.addEventListener('contextmenu', (e) => {
    if (e.shiftKey || !SL() || !document.querySelector('#lib')) return;
    const row = e.target.closest && e.target.closest('.clr[data-k]'); if (!row) return;
    const c = SL().find(row.dataset.k); if (!c) return;
    e.preventDefault(); showMenu(e.clientX, e.clientY, c);
  });
  document.addEventListener('mousedown', (e) => { if (menu && !menu.contains(e.target)) closeMenu(); }, true);
  addEventListener('scroll', closeMenu, true); addEventListener('blur', closeMenu); addEventListener('resize', closeMenu);

  /* ---------------------------------------------------------------- the marks on the page */
  const reasonOf = (c) => (c.offline && c.offline.reason) || 'The file is not where it was recorded';
  function decorateRow(row, c) {
    if (!c || !c.offline) { if (row.classList.contains('rl-off')) { row.classList.remove('rl-off'); row.removeAttribute('data-off'); $$('[data-rl-x]', row).forEach((n) => { if (n.getAttribute('data-rl-x') !== 'img') n.remove(); }); const st = $('.cc-st', row); if (st) { st.hidden = false; $$(':scope > *', st).forEach((n) => { n.hidden = false; }); } } return; }
    const why = reasonOf(c); row.classList.add('rl-off'); row.dataset.off = why;
    const th = $('.cc-th', row) || $('.th', row);
    if (th && !$('img.th', row) && c.kind !== 'sound' && !$('[data-rl-x="img"]', row)) { const sp = $('span.th', row); if (sp) { const im = document.createElement('img'); im.className = 'th'; im.alt = ''; im.setAttribute('data-rl-x', 'img'); im.src = `/api/thumb/${c.job_id}/${encodeURIComponent(c.rel)}`; sp.replaceWith(im); } }
    const st = $('.cc-st', row);
    if (st) {                                                                                  /* the grid card: its ONE status line says Media Offline + why, with the Relink button */
      if (!$('[data-rl-x="st"]', st)) { st.hidden = false; const line = document.createElement('span'); line.className = 'rl-st'; line.setAttribute('data-rl-x', 'st'); line.innerHTML = `<i class="cc-led off" aria-hidden="true"></i><span class="rl-stt" title="${esc(why)}">Media Offline · ${esc(why)}</span>${S.ro ? '' : '<button type="button" class="rl-mini" data-relink>Relink…</button>'}`; st.prepend(line); $$(':scope > :not([data-rl-x])', st).forEach((n) => { n.hidden = true; }); }
    } else if (!$('[data-rl-x="chip"]', row)) {                                               /* the list row */
      const chips = $('.chips', row) || $('.cl-id', row); if (chips) chips.insertAdjacentHTML('afterbegin', `<span class="chip bad rl-chip" data-rl-x="chip" title="${esc(why)}">Media Offline</span><span class="small rl-why" data-rl-x="why">${esc(why)}</span>${S.ro ? '' : ' <button type="button" class="btn ghost rl-mini" data-relink data-rl-x="btn">Relink…</button>'}`);
    }
  }
  let barBusy = false;
  function decorate() {
    if (!SL()) return;
    $$('.clr[data-k]').forEach((r) => decorateRow(r, SL().find(r.dataset.k))); fixImgs();
    const main = $('#libwrap .lib-main'), n = clipsAll().filter(offline).length;
    let bar = $('#rl-bar');
    if (!main || !n) { if (bar) bar.remove(); }
    else {
      const html = `<span class="rl-bt" role="status"><b>${n} clip${n === 1 ? '' : 's'} offline.</b> The file is not where DIT+ recorded it (moved, renamed or deleted outside the app, or the drive is not plugged in).</span>${S.ro ? '' : '<button type="button" class="btn" data-rl-bar="sel">Relink Selected Clips…</button><button type="button" class="btn" data-rl-bar="all">Relink All Offline Clips…</button>'}`;
      if (!bar) { bar = document.createElement('div'); bar.id = 'rl-bar'; bar.className = 'rl-bar'; const after = $('#colbar', main) || $('#lmsg', main); if (after) after.after(bar); else main.prepend(bar); }
      if (bar.dataset.n !== String(n) + (S.ro ? 'r' : '')) { bar.dataset.n = String(n) + (S.ro ? 'r' : ''); bar.innerHTML = html; }
      const sb = $('[data-rl-bar="sel"]', bar); if (sb) { const has = selected().some(offline); sb.disabled = !has; sb.title = has ? '' : 'Select an offline clip first'; }
    }
    const dk = SL().L.dk && SL().find(SL().L.dk), body = $('.drw-body');                      /* the open clip drawer */
    if (dk && body && $('.drw-panel') && dk.offline && !$('[data-rl-drawer]', body)) body.insertAdjacentHTML('afterbegin', `<section class="drw-sec rl-drw" data-rl-drawer><h3>Media Offline</h3><p>${esc(reasonOf(dk))}</p>${dk.offline.expected ? `<p class="small muted rl-path" title="${esc(dk.offline.expected)}">${esc(dk.offline.expected)}</p>` : ''}${S.ro ? '' : '<button type="button" class="btn" data-relink>Relink…</button>'}</section>`);
    if (!dk || !dk.offline) $$('[data-rl-drawer]').forEach((n2) => n2.remove());
  }
  document.addEventListener('click', (e) => {
    const bb = e.target.closest && e.target.closest('[data-rl-bar]');
    if (bb) { e.preventDefault(); return bb.dataset.rlBar === 'sel' ? openSelected() : openAll(); }
    const pl = e.target.closest && e.target.closest('[data-pl-relink]');
    if (pl) { e.preventDefault(); const c = window.DITPlayer && DITPlayer.clip && DITPlayer.clip(); if (c) open([c], null); return; }
    const rb = e.target.closest && e.target.closest('[data-relink]');
    if (rb) {
      e.preventDefault(); e.stopPropagation();
      const row = rb.closest('.clr[data-k]'); const c = row ? SL().find(row.dataset.k) : (SL() && SL().L.dk && SL().find(SL().L.dk));
      if (c) open([c], null);
    }
  }, true);
  /* A browser keeps the picture it already has for a URL for the whole page session, so a clip that goes offline (or comes back) after its thumbnail was shown would keep the old picture.
     The offline state is part of the URL (?off=1), set before the request goes out (a microtask after the node is added) and taken off again when the clip is back. */
  function fixImgs() {
    if (!SL()) return;
    $$('img[src^="/api/thumb/"]').forEach((im) => {
      const src = im.getAttribute('src'), m = /^\/api\/thumb\/(\d+)\/([^?]*)(\?.*)?$/.exec(src); if (!m) return;
      let rel; try { rel = decodeURIComponent(m[2]); } catch (e) { return; }
      const c = SL().find(m[1] + '|' + rel); if (!c) return;
      const q = new URLSearchParams(m[3] || ''); if (q.get('kind')) return;
      const want = `/api/thumb/${m[1]}/${m[2]}${c.offline ? '?off=1' : ''}`;
      if (src !== want) im.setAttribute('src', want);
    });
  }
  let micro = false; const imgMo = new MutationObserver(() => { if (micro) return; micro = true; queueMicrotask(() => { micro = false; try { fixImgs(); } catch (e) { /* never breaks a page */ } }); });
  imgMo.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ['src'] });
  let t = 0; const later = () => { if (t) return; t = requestAnimationFrame(() => { t = 0; try { decorate(); } catch (e) { /* a mark never breaks a page */ } }); };
  const mo = new MutationObserver(later); mo.observe(document.body, { childList: true, subtree: true });

  /* Dailies: the clips that are offline are skipped; say so, with Relink */
  function dailiesNote(host, clips) {
    const off = (clips || []).filter(offline); const old = $('[data-rl-dailies]', host); if (old) old.remove();
    if (!off.length) return;
    const d = document.createElement('div'); d.className = 'note rl-note-d'; d.setAttribute('data-rl-dailies', ''); d.setAttribute('role', 'status');
    d.innerHTML = `<b>${off.length} of ${clips.length} clip${clips.length === 1 ? ' is' : 's are'} Media Offline</b> and will be skipped: ${esc(reasonOf(off[0]))}. ${S.ro ? '' : '<button type="button" class="btn rl-mini" data-rl-dl>Relink…</button>'}`;
    host.prepend(d); const b = $('[data-rl-dl]', d); if (b) b.onclick = () => open(off, null);
  }
  return { open, openSelected, openAll, findMoved, showMenu, decorate, dailiesNote, targetsOf };
})();
window.DITRelink = DITRelink;
