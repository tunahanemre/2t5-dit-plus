'use strict';
/* "Get this Mac ready": what 2T5 DIT+ needs on this Mac, what is missing, and the one right action for each item. Contract: docs/first-run.md of feature/first-run-api.
   GET /api/setup/deps -> {product, mac:{host,macos,arch,id}, first_run, setup_needed, items:[{id, name, required, needed_for:[...], status: ok|missing|outdated|broken|unknown, version, found_at,
   how:{kind: auto|link|settings|command, label, url?, action?, command?, note?}, can_install, install: null|{job_id, state, pct, phase, reason}, providers?/chosen? (slate_ai)}]}
   POST /api/setup/deps/<id>/install (auto items; a "setup" job in the normal queue: Stop / Resume / Cancel = POST /api/queue/<job_id>/stop|resume|cancel), POST /api/setup/done,
   GET /api/setup/gates -> {gates:{feature: null|{error, feature, dep, name, status, required, message, how, can_install}}}, /api/state.setup_needed.
   Opens by itself on a first run or when a required item is missing (once per browser session), and from Setup, This Mac. In-page messages only, no native dialog.
   Permissions macOS does not let anyone ask about report `unknown`: never an error, worded "check if blocked". Other screens ask DITReady.need('raw' | 'agents' | 'group') (or DITReady.gate(g)) for an
   inline "Needs X: Install". Offline: links need internet, and an Install pressed offline waits here and starts by itself when the Mac is online. Classic script: uses $, $$, esc, api, poll, show, S, toast, KIT, VIEWS, TABOF. */
(() => {
  const R = { d: null, g: null, timer: null, focus: '', wait: new Set(), msg: '', pend: new Set() };
  const STAT = { ok: ['Ready', 'ok'], missing: ['Missing', 'bad'], outdated: ['Needs an update', 'warn'], broken: ['Not working', 'bad'], unknown: ['Not checked yet', 'warn'] };
  const PERM = ['removable_volumes', 'local_network', 'full_disk_access', 'notifications'];       // macOS does not let anyone ask: `unknown` is normal, never an error
  const ACTIVE = (s) => s === 'queued' || s === 'running' || s === 'paused' || /^waiting/.test(s || '');
  /* the inline "Needs X" for features that have no gate of their own is read from the items' needed_for text */
  const FEAT_ITEM = { group: /group|other mac|sharing/i };                       // fallback for an older server that has no group_sync gate
  const FEAT_GATE = { raw: ['r3d', 'arri', 'braw'], agents: ['slate_agents'], group: ['group_sync'] };
  const items = () => (R.d && R.d.items) || [];
  const lc = (t) => String(t).replace(/^[A-Z](?![A-Z])/, (c) => c.toLowerCase());
  const lacking = (i) => ['missing', 'outdated', 'broken'].includes(i.status);
  const online = () => navigator.onLine !== false;
  const list = (a) => { a = [...new Set(a)]; return a.length < 2 ? (a[0] || '') : a.slice(0, -1).join(', ') + ' and ' + a[a.length - 1]; };
  const safeUrl = (u) => (/^(https?:\/\/|x-apple\.systempreferences:)/i.test(String(u || '')) ? String(u) : '');
  const reqLack = () => items().filter((i) => i.required && lacking(i));
  const dismissed = () => { try { return sessionStorage.getItem('dit-ready-seen') === '1'; } catch (e) { return false; } };
  const markSeen = () => { try { sessionStorage.setItem('dit-ready-seen', '1'); } catch (e) {} };
  const macText = (m) => (!m ? '' : typeof m === 'string' ? m : [m.host, m.macos && 'macOS ' + m.macos, m.arch].filter(Boolean).join(' · '));
  const jobOf = (i) => { const x = i.install; return x && x.job_id != null ? { id: x.job_id, state: x.state || '', pct: x.pct, phase: x.phase, reason: x.reason } : null; };

  /* plain fetch: a 404 (an older server) or a 403 must not raise the page-wide read-only banner that api() raises */
  async function load() {
    try { const r = await fetch('/api/setup/deps'); R.d = r.ok ? await r.json() : null; } catch (e) { R.d = null; }
    try { const r = R.d ? await fetch('/api/setup/gates') : null; R.g = r && r.ok ? ((await r.json()).gates || {}) : null; } catch (e) { R.g = null; }
    return R.d;
  }

  /* ---------- one item ---------- */
  function actionHtml(i) {
    const h = i.how || {}, job = jobOf(i), id = esc(i.id), off = !online(), note = h.note ? `<p class="small muted rdy-note">${esc(h.note)}</p>` : '';
    const slate = i.id === 'slate_ai';
    if (i.status === 'ok' && !slate) return '';
    if (R.wait.has(i.id)) return `<div class="rdy-prog"><span class="rdy-pt" role="status">Waiting until this Mac is online. It starts by itself.</span><button type="button" class="btn" data-rdy-unwait="${id}" data-fk="uw-${id}">Cancel</button></div>`;
    if (job && ACTIVE(job.state) || R.pend.has(i.id)) {
      const pct = job && job.pct != null ? Math.max(0, Math.min(100, Math.round(+job.pct * (+job.pct <= 1 ? 100 : 1)))) : null, paused = job && job.state === 'paused';
      return `<div class="rdy-prog"><span class="bar" role="progressbar" aria-label="Installing ${esc(i.name)}" aria-valuemin="0" aria-valuemax="100" ${pct == null ? '' : `aria-valuenow="${pct}"`}><i style="width:${pct == null ? 8 : pct}%"></i></span>
        <span class="rdy-pt" role="status">${esc(paused ? 'Paused' : (job && job.phase) || (job && job.state === 'queued' ? 'Waiting in the queue' : 'Installing'))}${pct == null ? '' : ' ' + pct + '%'}</span>
        ${job ? `<button type="button" class="btn" data-rdy-stop="${esc(job.id)}" data-fk="stop-${id}">Stop</button>` : ''}</div>`;
    }
    if (job && job.state === 'stopped') return `<div class="rdy-prog"><span class="rdy-pt" role="status">Stopped. Nothing was changed.</span><button type="button" class="btn pri" data-rdy-resume="${esc(job.id)}" data-fk="res-${id}">Resume</button><button type="button" class="btn" data-rdy-cancel="${esc(job.id)}" data-fk="can-${id}">Cancel</button></div>`;
    const fail = job && job.state === 'failed' ? `<p class="rdy-fail" role="status"><b>The install did not finish.</b> ${esc(job.reason || 'Try again, or install it by hand.')}</p>` : '';
    if (h.kind === 'auto') {
      if (!i.can_install) return `${fail}<div class="rdy-do"><button type="button" class="btn" disabled>${esc(h.label || 'Install')}</button><span class="small muted">Not possible on this Mac right now.</span></div>${note}`;
      return `${fail}<div class="rdy-do"><button type="button" class="btn pri" data-rdy-install="${id}" data-fk="inst-${id}">${esc(job && job.state === 'failed' ? 'Try again' : h.label || (i.status === 'outdated' ? 'Update' : 'Install'))}</button>
        ${off ? '<span class="small muted">This Mac is offline: it installs as soon as it is online again.</span>' : ''}</div>${note}`;
    }
    if (h.kind === 'link') { const u = safeUrl(h.url); return `<div class="rdy-do">${u ? `<a class="btn pri" href="${esc(u)}" target="_blank" rel="noopener noreferrer" data-fk="lnk-${id}">${esc(h.label || 'Open the download page')}<span class="vh"> (opens in a new tab)</span></a>` : ''}
      <span class="small muted">${off ? 'Needs internet: this Mac is offline right now.' : 'Opens the vendor page in a new tab.'}</span></div>${note}`; }
    if (h.kind === 'settings') {
      const u = String(h.url || h.action || '');
      if (/^app:/.test(u)) return `<div class="rdy-do"><button type="button" class="btn ${i.status === 'ok' ? '' : 'pri'}" data-rdy-app="${esc(u.slice(4))}" data-fk="app-${id}">${esc(h.label || 'Open Setup')}</button><span class="small muted">Opens a screen in this app.</span></div>${note}`;
      const su = safeUrl(u); return `<div class="rdy-do">${su ? `<a class="btn pri" href="${esc(su)}" data-fk="set-${id}">${esc(h.label || 'Open System Settings')}</a>` : ''}<span class="small muted">Opens the right pane of System Settings.</span></div>${note}`;
    }
    if (h.kind === 'command' && h.command) return `<div class="rdy-cmd"><code>${esc(h.command)}</code><button type="button" class="btn" data-rdy-copy="${id}" data-fk="cp-${id}">Copy</button></div>
      <p class="small muted rdy-note">Paste it into Terminal. It may ask for your Mac password (nothing shows while you type it).${h.note ? ' ' + esc(h.note) : ''}</p>`;
    return note;
  }
  function rowHtml(i) {
    const perm = PERM.includes(i.id) && i.status === 'unknown', [lab0, cls0] = STAT[i.status] || STAT.unknown, nf = i.needed_for || [];
    const lab = perm ? 'Check if blocked' : lab0, cls = perm ? '' : cls0, name = i.id === 'slate_ai' ? 'Slate reading AI (pick yours)' : i.name;
    const why = i.why || (nf.length ? `Needed for ${list(nf.map(lc))}.` : i.required ? 'The app needs this to work.' : 'Optional.');
    const meta = [i.version && 'Version ' + i.version, i.found_at && 'Found at ' + i.found_at].filter(Boolean).join(' · ');
    return `<article class="rdy-row ${esc(perm ? 'unknown perm' : i.status)}" id="rdy-${esc(i.id)}" data-id="${esc(i.id)}" aria-label="${esc(name)}, ${esc(lab)}">
      <div class="rdy-h"><b>${esc(name)}</b><span class="chip ${cls}">${lab}</span>${i.required ? '<span class="chip">Required</span>' : ''}</div>
      <p class="rdy-why">${esc(why)}</p>${perm ? '<p class="small muted rdy-meta">macOS does not let an app ask about this. If a card or the other Mac is blocked, open the pane and switch 2T5 DIT+ on (it may be listed as Python).</p>' : ''}${meta ? `<p class="small muted rdy-meta">${esc(meta)}</p>` : ''}${actionHtml(i)}</article>`;
  }
  const order = (a, b) => (a.status === 'ok') - (b.status === 'ok');

  /* ---------- the screen ---------- */
  function screenHtml() {
    const d = R.d; if (!d) return `<div class="pgh"><h1>Get this Mac ready</h1></div><div class="note">This version of the server cannot check this Mac yet. Nothing is wrong: you can carry on.</div><div class="rdy-bar"><button type="button" class="btn pri" data-rdy-go>Continue</button></div>`;
    const all = items(), req = all.filter((i) => i.required).sort(order), opt = all.filter((i) => !i.required), miss = reqLack();
    const groups = {}; opt.forEach((i) => { const g = (i.needed_for && i.needed_for[0]) || 'Other'; (groups[g] = groups[g] || []).push(i); });
    const lead = d.first_run ? 'This is the first time 2T5 DIT+ runs on this Mac. Here is what it needs. Install what is missing, then press Re-check.' : 'This is what 2T5 DIT+ uses on this Mac. Install what is missing, then press Re-check.';
    const sum = miss.length ? `${miss.length} required item${miss.length > 1 ? 's' : ''} to fix` : opt.some(lacking) ? 'Everything required is ready. Some optional items are missing.' : 'Everything is ready.';
    const bar = (k) => `<div class="rdy-bar"><button type="button" class="btn" data-rdy-check data-fk="chk-${k}">Re-check</button><button type="button" class="btn ${miss.length ? '' : 'pri'}" data-rdy-go data-fk="go-${k}">${miss.length ? 'Continue anyway' : 'Continue'}</button></div>`;
    const wontWork = list(miss.flatMap((i) => i.needed_for || []).map(lc));
    return `<div class="pgh"><h1>Get this Mac ready</h1>${macText(d.mac) ? `<span class="chip">${esc(macText(d.mac))}</span>` : ''}</div>
      <p class="rdy-lead">${esc(lead)}</p>
      <div id="rdy-msg" class="note" role="status" ${R.msg ? '' : 'hidden'}>${esc(R.msg)}</div>
      ${online() ? '' : '<div class="note rdy-off"><b>This Mac is offline.</b> Download links need internet to open. Automatic installs wait until it is online again.</div>'}
      <p class="rdy-sum"><span class="chip ${miss.length ? 'bad' : 'ok'}">${esc(sum)}</span></p>
      ${miss.length ? `<div class="note rdy-warn"><b>Not everything will work yet.</b> Until the required items below are fixed${wontWork ? ', ' + esc(wontWork) + ' will not work' : ' parts of the app will not work'}. You can still continue and finish this later in Setup, This Mac.</div>` : ''}
      ${bar('top')}
      <h2 class="sec">Required</h2><div class="rdy-list">${req.map(rowHtml).join('') || '<div class="panel list-empty">Nothing is required.</div>'}</div>
      ${opt.length ? `<h2 class="sec">Optional, by what they unlock</h2>${Object.entries(groups).map(([g, a]) => `<h3 class="rdy-g">${esc(g.charAt(0).toUpperCase() + g.slice(1))}</h3><div class="rdy-list">${a.sort(order).map(rowHtml).join('')}</div>`).join('')}` : ''}
      ${bar('end')}`;
  }
  const busy = () => items().some((i) => { const j = jobOf(i); return (j && ACTIVE(j.state)) || R.pend.has(i.id); }) || R.wait.size;
  function paint() {
    const m = $('#main'); if (!m || S.view !== 'ready') return;
    const ae = document.activeElement, fk = ae && ae.dataset && ae.dataset.fk, y = window.scrollY;
    m.innerHTML = screenHtml();
    if (fk) { const n = $(`[data-fk="${fk}"]`, m); if (n) n.focus({ preventScroll: true }); }
    window.scrollTo(0, y);
    clearTimeout(R.timer);
    if (busy()) R.timer = setTimeout(async () => { await load(); R.pend.forEach((id) => { const it = items().find((x) => x.id === id); if (!it || jobOf(it) || it.status === 'ok') R.pend.delete(id); }); await startWaiting(); paint(); }, 1500);
  }
  async function viewReady() {
    await load(); R.msg = '';
    if (S.view !== 'ready') return;
    paint();
    const m = $('#main'); m.onclick = onClick;
    if (R.focus) { const r = $('#rdy-' + CSS.escape(R.focus)); R.focus = ''; if (r) { r.scrollIntoView({ block: 'center' }); r.classList.add('flash'); setTimeout(() => r.classList.remove('flash'), 1700); const b = $('a.btn,button.btn:not([disabled])', r); if (b) b.focus({ preventScroll: true }); } }
    else { const h = $('#main h1'); if (h) { h.tabIndex = -1; h.focus({ preventScroll: true }); } }
  }
  function say(t, kind) { R.msg = t || ''; const n = $('#rdy-msg'); if (n) { n.hidden = !t; n.className = 'note ' + (kind || ''); n.textContent = t || ''; } }
  async function done() {
    try { await api('/setup/done', {}); } catch (e) { say('Could not save that: ' + e.message); return; }
    markSeen(); try { await poll(); } catch (e) {}
    show('offload');
  }
  async function startInstall(id) {
    if (!online()) { R.wait.add(id); return; }            // offline: it waits here and starts by itself when this Mac is online again
    R.pend.add(id);
    try { await api('/setup/deps/' + encodeURIComponent(id) + '/install', {}); } catch (x) { R.pend.delete(id); say('Could not start the install: ' + x.message); }
    await load();
  }
  async function startWaiting() { if (!online() || !R.wait.size) return; for (const id of [...R.wait]) { R.wait.delete(id); await startInstall(id); } }
  const q = async (id, what, okMsg) => { try { await api('/queue/' + encodeURIComponent(id) + '/' + what, {}); if (okMsg) toast(okMsg, 1800); } catch (x) { say('Could not do that: ' + x.message); } R.pend.clear(); await load(); paint(); };
  async function onClick(e) {
    const b = e.target.closest('button'); if (!b) return;
    if (b.dataset.rdyGo !== undefined) return done();
    if (b.dataset.rdyApp) return goApp(b.dataset.rdyApp);
    if (b.dataset.rdyCheck !== undefined) { b.disabled = true; b.textContent = 'Checking...'; try { await fetch('/api/setup/deps?refresh=1'); } catch (x) {} await load(); try { await poll(); } catch (x) {} paint(); say(reqLack().length ? '' : 'Checked: everything required is ready.', 'ok'); return; }
    if (b.dataset.rdyInstall) { await startInstall(b.dataset.rdyInstall); paint(); return; }
    if (b.dataset.rdyUnwait) { R.wait.delete(b.dataset.rdyUnwait); paint(); return; }
    if (b.dataset.rdyStop) return q(b.dataset.rdyStop, 'stop', 'Stopped');
    if (b.dataset.rdyResume) return q(b.dataset.rdyResume, 'resume');
    if (b.dataset.rdyCancel) return q(b.dataset.rdyCancel, 'cancel', 'Canceled');
    if (b.dataset.rdyCopy) {
      const it = items().find((x) => x.id === b.dataset.rdyCopy), t = it && it.how && it.how.command; if (!t) return;
      let ok = false; try { await navigator.clipboard.writeText(t); ok = true; } catch (x) { const ta = document.createElement('textarea'); ta.value = t; ta.setAttribute('readonly', ''); ta.style.cssText = 'position:fixed;opacity:0'; document.body.appendChild(ta); ta.select(); try { ok = document.execCommand('copy'); } catch (y) {} ta.remove(); }
      b.textContent = ok ? 'Copied' : 'Select and copy it by hand'; setTimeout(() => { if (b.isConnected) b.textContent = 'Copy'; }, 2000); return;
    }
  }
  /* a link that starts with app: is a screen inside this app ("app:setup/slates" = Setup, Slates, at the slate AI picker) */
  async function goApp(target) {
    const [view, part] = String(target).split('/'); await show(view || 'setup');
    if (part === 'slates') { const n = $('#sl-ai') || $('#sl-on'); if (n) { n.scrollIntoView({ block: 'start' }); const f = $('input[name="ai-p"]:checked', n) || $('input,button', n); if (f) f.focus({ preventScroll: true }); } }
  }

  /* ---------- other screens ---------- */
  /* "Needs X: Install" for one gate object of GET /api/setup/gates (or the `needs` of a player document); '' when there is none */
  function gate(g) {
    if (!g || !g.dep) return '';
    return `<span class="rdy-need" data-rdy-need>Needs <b>${esc(g.name || g.dep)}</b>: <button type="button" class="btn" data-ready-item="${esc(g.dep)}" ${g.can_install ? 'data-ready-auto="1"' : ''}>Install</button></span>`;
  }
  function need(feat) {
    if (!R.d) return '';
    if (FEAT_GATE[feat] && R.g && FEAT_GATE[feat].some((k) => k in R.g)) { const g = FEAT_GATE[feat].map((k) => R.g[k]).find(Boolean); return gate(g); }      // the server knows this gate
    if (FEAT_GATE[feat] && feat !== 'group') return '';
    const re = FEAT_ITEM[feat]; if (!re) return '';
    const a = items().filter((i) => lacking(i) && (i.needed_for || []).some((t) => re.test(t))).slice(0, 2);
    return a.map((i) => gate({ dep: i.id, name: i.name, can_install: i.can_install })).join(' ');
  }
  /* Setup, This Mac */
  function panelBody() {
    const miss = reqLack().length, opt = items().filter((i) => !i.required && lacking(i)).length;
    return `<span class="chip ${miss ? 'bad' : 'ok'}">${miss ? miss + ' required item' + (miss > 1 ? 's' : '') + ' to fix' : opt ? 'Required items ready, ' + opt + ' optional missing' : 'Ready'}</span>
      <span class="muted grow">What 2T5 DIT+ needs on this Mac, and how to install it.</span><button type="button" class="btn" data-go="ready">Get this Mac ready</button>`;
  }
  const panel = () => (R.d ? `<h2 class="sec">This Mac</h2><div class="panel rdy-panel">${panelBody()}</div>` : '');
  document.addEventListener('click', async (e) => {
    const b = e.target.closest && e.target.closest('[data-ready-item]'); if (!b) return;
    e.preventDefault(); const id = b.dataset.readyItem; R.focus = id;
    try { if (window.DITPlayer) DITPlayer.close(); } catch (x) {} KIT.layers.slice().forEach((l) => l.close && l.close(true));
    if (b.dataset.readyAuto) { await startInstall(id); }
    show('ready');
  });
  window.addEventListener('online', async () => { await startWaiting(); if (S.view === 'ready') { await load(); paint(); } });
  window.addEventListener('offline', () => { if (S.view === 'ready') paint(); });
  window.DITReady = { load, need, gate, panel, panelBody, item: (id) => items().find((i) => i.id === id) || null, shouldOpen: () => !!(S.st && S.st.setup_needed) && !dismissed(), cache: () => R.d };
  if (typeof VIEWS !== 'undefined') VIEWS.ready = viewReady;
  if (typeof TABOF !== 'undefined') TABOF.ready = 'settings';
})();
