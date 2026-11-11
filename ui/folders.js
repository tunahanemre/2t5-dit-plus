'use strict';
/* PROJECT FOLDERS (feature/folders-ui, spec v2 section 13, against docs/FOLDERS-API.md of feature/folders). Classic script, loaded after rules.js, folders-text.js, fieldrow.js.
   Uses $, $$, esc, S, api, toast, fb (app.js), KIT, DITFieldRow.
   - Setup: a summary card ("17 folders, started from 2T5") with Edit folders; a legacy project gets "Switch to a folder structure...".
   - Edit folders: a wide right drawer (ui/drawer.css family). Tree left (roving tabindex, Tab always leaves it, Alt+arrows reorder), Problems panel under it,
     a non-live Preview on the right with a short live summary. A nested drawer holds one folder's details and the pieces; templates open in a second nested drawer.
   - Draft guard on project switch, on close and on a 409. Save is aria-disabled with the reason printed beside it; a save dialog lists counts and role moves.
   - Offload rows and Roll details: the card identity (card_line / card_info). The Backup B question (job.role_choice): Copy to A now / Wait for B.
   No native confirm / alert / prompt anywhere. */
const DITFolders = (() => {
  const T = FO_T;
  /* ---------------- the service (docs/FOLDERS-API.md) ----------------
     tree = {v:1, nodes:[{id, name, role:null|'footage'|'sound'|'stills', lazy, children:[...]}]}; the project folder {project} is implicit. Node ids are kept when a node is renamed or moved.
     GET  /api/foldertree/project/<id> -> {has_structure, legacy, legacy_tpl, rev, tree|null, started_from, apply_from_day, roll_reset_daily, conflict:[{id,rev,who,created,tree}], from_legacy:{tree,lossless,note}|null, pieces, cameras}
     POST /api/foldertree/preview {tree, project_id, job?} -> {problems:[{node,msg}], warnings:[{node,msg}], notes:[str], count, fixed:[paths], examples:[{role,label,path,not_filled,error?}], next:[{label,path}], pieces}
     POST /api/foldertree/project/<id> {tree, expect_rev, apply_from_day?, roll_reset_daily?, started_from?} -> {ok, rev, diff:{added,renamed,moved,removed,merges,populated}} | 409 {error, ...state} | 422 {error, problems}
     POST .../full {preview:true} -> {count} ; {expect_rev} -> {ok, rev, added}     POST .../legacy -> {ok, rev}
     GET /api/foldertree/templates -> {templates:[{id,name,builtin,tree}], default}   POST {name,tree,id?} -> {ok,id} (400 + message)   POST /templates/<id>/hide -> {ok}
     POST /api/job/<id>/choose {action:'copy_now'|'wait'}      job card: card_info, card_line, layout, role_choice:{failed:{B:reason}, ok:['A'], waiting, question, actions:[{id,label}]} */
  async function fx(method, path, body) { return raw(method, '/api/foldertree' + path, body); }
  async function raw(method, url, body) {
    const r = await fetch(url, { method, headers: { 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) });
    let j = {}; try { j = await r.json(); } catch (e) {}
    if (r.status === 403 && typeof S !== 'undefined') { S.ro = true; const b = $('#rob'); if (b) b.hidden = false; }
    return { ok: r.ok, status: r.status, j };
  }
  const errText = (r) => (r.j && (r.j.error || r.j.message)) || ('HTTP ' + r.status);

  /* ---------------- tree model ---------------- */
  let nid = 0; const uid = () => 'n' + Math.random().toString(36).slice(2, 9) + (++nid).toString(36);
  const treeNodes = (t) => (t && (t.nodes || t.children)) || [];
  const fromServer = (nodes, fresh) => (nodes || []).map((n) => ({ id: !fresh && typeof n.id === 'string' && n.id ? n.id : uid(), name: n.name == null ? '' : String(n.name), lazy: !!n.lazy, role: n.role || '', children: fromServer(n.children, fresh) }));
  const toServer = (nodes) => nodes.map((n) => ({ id: n.id, name: n.name, role: n.role || null, lazy: !!n.lazy, children: toServer(n.children) }));
  const wrap = (nodes) => ({ v: 1, nodes: toServer(nodes) });
  const cloneT = (nodes) => nodes.map((n) => ({ ...n, children: cloneT(n.children) }));
  const cardTok = (name) => /\{(?!project\})[a-z_]+\}/.test(name || '');
  const countAll = (nodes) => nodes.reduce((a, n) => a + 1 + countAll(n.children), 0);
  /* a folder is made at the first offload (fixed) unless it, or a folder above it, is lazy or carries a per-card piece */
  const countFixed = (nodes, inLazy) => { let n = 0; (nodes || []).forEach((x) => { const lazy = inLazy || x.lazy || cardTok(x.name); if (!lazy) n++; n += countFixed(x.children, lazy); }); return n; };
  const folderCount = (tree) => 1 + countFixed(treeNodes(tree));          /* + the project folder */

  /* ---------------- the editor state ---------------- */
  let D = null;
  const find = (id, nodes, parent) => { nodes = nodes || D.tree; for (let i = 0; i < nodes.length; i++) { if (nodes[i].id === id) return { n: nodes[i], list: nodes, i, parent: parent || null }; const r = find(id, nodes[i].children, nodes[i]); if (r) return r; } return null; };
  const levelOf = (id) => { let lv = 2; const rec = (nodes, l) => { for (const n of nodes) { if (n.id === id) { lv = l; return true; } if (rec(n.children, l + 1)) return true; } return false; }; rec(D.tree, 2); return lv; };
  const ROOT = () => ({ id: 'root', name: '{project}', root: true, children: D.tree });
  const key = () => JSON.stringify(wrap(D.tree)) + JSON.stringify(D.opts);
  const dirty = () => !!D && key() !== D.baseJson;
  const SVG = (p) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${p}</svg>`;
  const IC = {
    folder: SVG('<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>'),
    footage: SVG('<rect x="3" y="6" width="13" height="12"/><path d="M16 10l5-3v10l-5-3"/>'),
    sound: SVG('<path d="M4 9v6h4l5 4V5L8 9z"/><path d="M16 9a4 4 0 0 1 0 6"/>'),
    stills: SVG('<rect x="3" y="5" width="18" height="14"/><circle cx="9" cy="10" r="2"/><path d="M21 16l-5-5-8 8"/>'),
    card: SVG('<path d="M12 3l9 5-9 5-9-5zM3 13l9 5 9-5"/>'),
    lazy: SVG('<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>'),
    warn: SVG('<path d="M12 3l10 18H2zM12 10v5M12 18h.01"/>'),
    chev: SVG('<path d="M9 6l6 6-6 6"/>')
  };
  const ID = { drawer: 'fo-dwr', tree: 'fo-tree', pv: 'fo-pvb' };

  /* ---------------- helpers: layers (Esc closes the top one, Tab stays inside), panels, dialogs ---------------- */
  const FOC = 'button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),a[href],summary,[tabindex]:not([tabindex="-1"])';
  function trap(el, e) {
    const f = $$(FOC, el).filter((x) => x.offsetParent !== null || x === document.activeElement); if (!f.length) { e.preventDefault(); return; }
    const a = f[0], z = f[f.length - 1];
    if (e.shiftKey && (document.activeElement === a || !el.contains(document.activeElement))) { e.preventDefault(); z.focus(); }
    else if (!e.shiftKey && (document.activeElement === z || !el.contains(document.activeElement))) { e.preventDefault(); a.focus(); }
  }
  function layer(el, onEsc) {
    const me = { el }; KIT.layers.push(me);
    const k = (e) => {
      if (KIT.layers[KIT.layers.length - 1] !== me) return;
      if (e.key === 'Escape') { if (e.target.closest && e.target.closest('[data-fo-esc]')) return; e.stopPropagation(); e.preventDefault(); onEsc(); }
      else if (e.key === 'Tab') trap(el, e);
    };
    document.addEventListener('keydown', k, true);
    return () => { const i = KIT.layers.indexOf(me); if (i >= 0) KIT.layers.splice(i, 1); document.removeEventListener('keydown', k, true); };
  }
  const reduced = () => matchMedia('(prefers-reduced-motion:reduce)').matches;
  /* a right panel in the .dwr family; close() animates out and removes it */
  function panel(id, cls, inner, onEsc) {
    const old = document.getElementById(id); if (old) old.remove();
    const back = document.activeElement;
    const root = document.createElement('div'); root.id = id; root.className = 'dwr fo-dwr ' + cls;
    root.innerHTML = `<div class="dw-scrim" data-fo-x="${id}"></div><aside class="dw-panel" role="dialog" aria-modal="true" aria-labelledby="${id}-h">${inner}</aside>`;
    document.body.appendChild(root); document.body.classList.add('dx-open', 'fo-open');
    const off = layer($('.dw-panel', root), onEsc);
    requestAnimationFrame(() => root.classList.add('on'));
    let gone = false;
    const close = (noFocus) => {
      if (gone) return; gone = true; off(); root.classList.remove('on');
      const fin = () => { root.remove(); if (!$('.fo-dwr')) document.body.classList.remove('dx-open', 'fo-open'); };
      if (reduced()) fin(); else setTimeout(fin, 270);
      if (!noFocus && back && back.focus && document.contains(back)) back.focus({ preventScroll: true });
    };
    return { root, el: $('.dw-panel', root), close };
  }
  /* an in-page question: resolves with the id of the button pressed, or null when closed (Esc, backdrop, x) */
  function ask(o) {
    return new Promise((resolve) => {
      let done = false;
      const d = KIT.dialog({ title: o.title, wide: !!o.wide, onclose: () => { if (!done) { done = true; resolve(null); } },
        html: `${o.html || ''}<div class="dlg-foot">${o.buttons.map((b) => `<button type="button" class="btn${b.cls ? ' ' + b.cls : ''}" data-ask="${b.id}"${b.attrs || ''}>${esc(b.label)}</button>`).join('')}</div>` });
      d.el.addEventListener('click', (e) => { const b = e.target.closest('[data-ask]'); if (!b || b.disabled) return; done = true; d.close(); resolve(b.dataset.ask); });
      if (o.focus) { const f = $(o.focus, d.el); if (f) f.focus(); }
      if (o.ready) o.ready(d);
    });
  }

  /* ---------------- project data ---------------- */
  const CACHE = new Map();
  async function load(pid) {
    const r = await fx('GET', '/project/' + encodeURIComponent(pid));
    if (!r.ok) { const e = new Error(errText(r)); e.status = r.status; throw e; }
    const j = r.j;
    if (j.legacy && !j.legacy_example && j.from_legacy && j.from_legacy.tree) {        /* "Example: <path>" for the legacy card: the original layout run through the preview with the sample card */
      const p = await fx('POST', '/preview', { tree: j.from_legacy.tree, project_id: +pid });
      const ex = p.ok && (p.j.examples || []).find((x) => x.path); if (ex) j.legacy_example = ex.path;
    }
    CACHE.set(String(pid), j); return j;
  }
  const savedAgo = (iso) => (iso ? KIT.ago(iso) : '');

  /* ---------------- Setup: the summary card ---------------- */
  function sumBody(j, pid) {
    const ro = S.ro ? ' disabled' : '';
    if (j.legacy) {
      return `<p class="fo-sl"><b>${esc(T.legacyHead)}</b>${j.legacy_example ? ` <span class="muted">${esc(T.legacyEx)}</span><span class="mono">${esc(j.legacy_example)}</span>` : ''}</p>
        ${j.legacy_tpl ? `<p class="muted small mono fo-tpl">${esc(j.legacy_tpl)}</p>` : ''}<p class="muted small">${esc(T.legacyNothing)}</p>
        <div class="row"><button type="button" class="btn pri" data-fo="switch" data-pid="${esc(pid)}"${ro}>Switch to a folder structure...</button></div>`;
    }
    const n = folderCount(j.tree), from = j.started_from || 'your own structure';
    const two = (j.conflict || []).length ? ' <span class="chip warn">Two versions</span>' : '';
    const cams = (j.cameras || []).map((c) => DITFieldRow.html({ id: 'fo-cs-' + c.id, label: 'Camera name for folders · ' + c.label, value: c.slug || '', placeholder: 'A-Z and 0-9', mono: true, keep: true, cls: 'fo-cs',
      attrs: `maxlength="12" data-cam="${esc(c.id)}" data-was="${esc(c.slug || '')}" autocapitalize="characters"${S.ro ? ' disabled' : ''}`, hint: esc(camHint(c)),
      buttons: [{ label: 'Save name', attrs: `data-fo="slug" data-cam="${esc(c.id)}"` }] })).join('');
    return `<p class="fo-sl"><b data-fo-count>${n} folders</b>, started from <b data-fo-from>${esc(from)}</b>${j.rev != null ? ` <span class="muted">· revision ${esc(j.rev)}</span>` : ''}${two}</p>
      <p class="muted small">${esc(T.intro)}</p>
      <div class="row"><button type="button" class="btn pri" data-fo="edit" data-pid="${esc(pid)}">Edit folders</button><button type="button" class="btn" data-fo="orig" data-pid="${esc(pid)}"${ro}>Use original layout</button></div>${cams ? `<div class="fo-cams">${cams}</div>` : ''}`;
  }
  /* the camera name in folder names (cameras[].slug / locked of the project GET; POST /api/camera/<id>/slug): A-Z and 0-9, uppercase, locked after the camera's first offload */
  const camHint = (c) => (c.locked ? 'Locked after its first offload. ' + (c.slug ? c.slug + ' has offloads: ' : '') + 'a new name starts a new folder name; old folders stay.' : (c.slug ? '' : 'Used in the day and roll folder names. A-Z and 0-9 only.'));
  async function saveSlug(btn) {
    const id = btn.dataset.cam, inp = $(`#fo-cs-${CSS.escape(id)}`), hint = $(`#fo-cs-${CSS.escape(id)}-h`); if (!inp) return;
    const say2 = (t, bad) => { hint.textContent = t; hint.classList.toggle('bad', !!bad); };
    const v = inp.value.trim().toUpperCase();
    if (!/^[A-Z0-9]{1,12}$/.test(v)) { say2('Use 1 to 12 letters A-Z and digits 0-9.', true); inp.focus(); return; }
    if (v === inp.dataset.was) { say2('That is the name now.', false); return; }
    let r = await raw('POST', '/api/camera/' + encodeURIComponent(id) + '/slug', { slug: v });
    if (!r.ok && /has offloads/.test(errText(r))) {
      const c = await ask({ title: 'Change the camera name?', html: `<p>${esc(errText(r))}</p>`, buttons: [{ id: 'no', label: 'Keep ' + (inp.dataset.was || 'it') }, { id: 'go', label: 'Change name', cls: 'pri' }], focus: '[data-ask="no"]' });
      if (c !== 'go') { inp.value = inp.dataset.was; return; }
      r = await raw('POST', '/api/camera/' + encodeURIComponent(id) + '/slug', { slug: v, confirm: true });
    }
    if (!r.ok) { say2(errText(r), true); inp.focus(); return; }
    const pid = $('#fo-sum').dataset.pid; await refreshSummary(pid); const n = $(`#fo-cs-${CSS.escape(id)}`); if (n) { n.focus(); const h = $(`#fo-cs-${CSS.escape(id)}-h`); if (h) h.textContent = 'Saved. The next offload uses ' + (r.j.slug || v) + '.'; }
  }
  document.addEventListener('input', (e) => { const i = e.target; if (i.matches && i.matches('#fo-sum input[data-cam]')) { const v = i.value.toUpperCase().replace(/[^A-Z0-9]/g, ''); if (v !== i.value) i.value = v; } });
  /* sectionHtml(j, pid): j = the loaded project data, or null when the folder service is not there (the caller then keeps the old panel) */
  function sectionHtml(j, pid) {
    return `<h2 class="sec">${esc(T.title)}</h2><div class="panel fo-sum" id="fo-sum" data-pid="${esc(pid || '')}">${pid && j ? sumBody(j, pid) : `<p class="muted">${esc(T.empty)}</p>`}${S.ro ? `<div class="note fo-ro">${esc(T.roMac)}</div>` : ''}</div>`;
  }
  function paintSummary(pid) {
    const host = $('#fo-sum'), j = CACHE.get(String(pid)); if (!host || !j || host.dataset.pid !== String(pid)) return;
    const ro = host.querySelector('.fo-ro'), had = host.contains(document.activeElement) || document.activeElement === document.body;
    host.innerHTML = sumBody(j, pid) + (ro ? ro.outerHTML : '');
    if (had && !D) { const b = $('[data-fo=edit],[data-fo=switch]', host); if (b) b.focus({ preventScroll: true }); }        /* the repaint must not drop the focus the drawer just handed back */
  }
  async function refreshSummary(pid) { try { await load(pid); paintSummary(pid); } catch (e) { /* the card keeps its last text */ } }

  /* ---------------- the editor drawer ---------------- */
  async function projectList() {
    try { const r = await api('/projects'); const l = Array.isArray(r) ? r : (r.projects || []); return l.filter((p) => !p.deleted_at && p.status !== 'deleted').map((p) => [String(p.id), p.name]); } catch (e) { return []; }
  }
  /* "Example card": a real card's camera, day, operator and card label in the preview (job param of the preview); the sample card when none */
  function exampleOptions() {
    const seen = new Set(), out = [['', 'Sample card']];
    [].concat((S.st && S.st.cards) || [], (S.st && S.st.recent_jobs) || []).forEach((c) => { const id = c.job_id || c.id; if (!id || seen.has(id) || c.type === 'drive') return; seen.add(id); out.push([String(id), (c.card_label || c.name || c.source_name || ('job ' + id)) + ' (job ' + id + ')']); });
    return out;
  }
  function shell(projects, pid) {
    const sel = DITFieldRow.html({ id: 'fo-proj', label: 'Project', options: projects.length ? projects : [[pid, (S.st.project && S.st.project.name) || 'Project']], value: String(pid), cls: 'fo-fr', buttons: [{ label: 'Start from template...', attrs: 'data-fo="tpl"' }] });
    return `<header class="dw-head"><h2 id="fo-dwr-h">${esc(T.title)}</h2><button type="button" class="dw-x" data-fo="close" aria-label="Close">&times;</button></header>
      <div class="fo-top">
        <div class="fo-bar">${sel}<div class="fo-acts"><button type="button" class="btn" data-fo="tsave">Save as template...</button><button type="button" class="btn" data-fo="full">Create full tree</button>
          <label class="chk fo-opt"><input type="checkbox" id="fo-reset"> Reset roll count each day</label></div></div>
        <div class="fo-legacy" id="fo-legacy" hidden><label class="f" for="fo-from">Apply from day<input id="fo-from" type="number" min="1" inputmode="numeric" aria-describedby="fo-from-h"></label><span class="muted small" id="fo-from-h"></span><span class="small fo-lg-note" id="fo-lg-note" hidden></span></div>
        <div class="fo-note" id="fo-note" role="note"><span>${esc(T.note)}</span><span class="fo-ron" id="fo-ron" hidden>${esc(T.roMac)}</span></div>
      </div>
      <div class="dw-body fo-body" id="fo-body">
        <section class="fo-left" aria-label="Folders">
          <div class="fo-tb" role="toolbar" aria-label="Change the selected folder">
            <button type="button" class="btn" data-fo="add">Add folder</button><button type="button" class="btn" data-fo="sub">Add subfolder</button>
            <button type="button" class="btn" data-fo="up">Move up</button><button type="button" class="btn" data-fo="down">Move down</button>
            <button type="button" class="btn" data-fo="in">Indent</button><button type="button" class="btn" data-fo="out">Outdent</button>
            <button type="button" class="btn dng" data-fo="del">Delete</button><button type="button" class="btn" data-fo="details">Folder details...</button>
          </div>
          <div class="fo-tree" id="fo-tree" role="tree" aria-label="Project folders" aria-describedby="fo-keys"></div>
          <p class="fo-keys small muted" id="fo-keys">Arrow keys move. Enter or F2 renames. Alt and the arrow keys reorder. Tab leaves the tree.</p>
          <section class="fo-prob" aria-labelledby="fo-ph"><h3 id="fo-ph">Problems <span class="chip" id="fo-pc">0</span></h3><ul class="fo-pl" id="fo-pl"></ul></section>
        </section>
        <section class="fo-right" id="fo-pv" role="region" aria-label="Preview" tabindex="0">
          <header class="fo-pvh"><h3>Preview</h3><span class="small muted fo-live" id="fo-live" role="status" aria-live="polite"></span></header>
          <div class="fo-ex"><label class="f" for="fo-job">Example card<select id="fo-job">${exampleOptions().map(([v, l]) => `<option value="${esc(v)}">${esc(l)}</option>`).join('')}</select></label></div>
          <div class="fo-pvb" id="fo-pvb"></div>
        </section>
      </div>
      <footer class="dw-foot fo-foot"><button type="button" class="btn dng" data-fo="discard">Discard</button><span class="fo-st" id="fo-st" aria-live="polite"></span><button type="button" class="btn pri" id="fo-save" data-fo="save" aria-disabled="true" aria-describedby="fo-st">Save...</button></footer>
      <span class="sr" id="fo-sr" role="status" aria-live="polite"></span>`;
  }
  async function openEditor(pid, opener) {
    if (D && D.open) return;
    const projects = await projectList();
    D = { open: true, pid: String(pid), tree: [], exp: new Set(['root']), sel: 'root', edit: null, probs: [], pv: null, pseq: 0, opts: { roll_reset_daily: false }, rev: null, legacy: false, started: '', last: null, opener: opener || null, loadErr: null, pieces: null, job: '', force: false };
    const P = panel(ID.drawer, 'fo-wide', shell(projects, pid), () => closeEditor());
    D.P = P; D.root = P.el;
    wire(P.el); P.root.addEventListener('click', (e) => { if (e.target.closest('.dw-scrim')) closeEditor(); });
    await loadInto(pid);
    const t = $('#' + ID.tree); const r = t && $(`[data-id="${D.sel}"]`, t); if (r) r.focus({ preventScroll: true });
    if (D.conflict) resolveConflict();
  }
  async function loadInto(pid) {
    D.pid = String(pid);
    let j;
    try { j = await load(pid); D.loadErr = null; }
    catch (e) { D.loadErr = e; paintAll(); return; }
    D.legacy = !!j.legacy || !j.tree;
    const src = D.legacy ? (j.from_legacy && j.from_legacy.tree) : j.tree;
    D.tree = fromServer(treeNodes(src)); D.rev = j.rev; D.started = D.legacy ? '' : (j.started_from || ''); D.pieces = j.pieces || null;
    D.opts = { roll_reset_daily: !!j.roll_reset_daily }; D.nextDay = j.apply_from_day || 1; D.fromDay = D.nextDay;
    D.lossless = !(D.legacy && j.from_legacy) || j.from_legacy.lossless !== false; D.lnote = (D.legacy && j.from_legacy && j.from_legacy.note) || '';
    D.conflict = !D.legacy && (j.conflict || []).length ? j.conflict[0] : null; D.force = false;
    D.base = cloneT(D.tree); D.baseOpts = { ...D.opts }; D.baseJson = key();
    D.exp = new Set(['root']); const open = (nodes) => nodes.forEach((n) => { if (n.children.length && !/^(04-AI|03-EXPORTs)$/.test(n.name)) D.exp.add(n.id); open(n.children); }); open(D.tree);
    D.sel = D.tree.length ? D.tree[0].id : 'root'; D.edit = null; D.probs = []; D.pv = null; D.last = null; D.annKey = null;
    D.pending = true; paintAll(); schedulePreview(true);
  }
  function paintAll() {
    const el = D.root; if (!el) return;
    const sel = $('#fo-proj', el); if (sel && sel.value !== D.pid) sel.value = D.pid;
    $('#fo-reset', el).checked = !!D.opts.roll_reset_daily;
    $('#fo-legacy', el).hidden = !D.legacy;
    if (D.legacy) { $('#fo-from', el).value = D.fromDay; $('#fo-from-h', el).textContent = T.legacyFrom(D.nextDay); const ln = $('#fo-lg-note', el); ln.hidden = !(D.lnote || !D.lossless); ln.textContent = (D.lossless ? '' : 'This layout could not be copied exactly. Check the folders before you save. ') + (D.lnote || ''); }
    $('#fo-ron', el).hidden = !S.ro;
    const ro = !!S.ro;
    $$('[data-fo]', el).forEach((b) => { if (['add', 'sub', 'up', 'down', 'in', 'out', 'del', 'full', 'tsave', 'tpl'].includes(b.dataset.fo)) b.disabled = ro; });
    $('#fo-reset', el).disabled = ro; $('#fo-proj', el).disabled = false;
    $('#fo-body', el).classList.toggle('fo-fail', !!D.loadErr);
    if (D.loadErr) { $('#' + ID.tree, el).innerHTML = `<div class="note bad fo-err" role="alert"><b>The folders did not load.</b> <span class="muted">${esc(D.loadErr.message)}</span> <button type="button" class="btn" data-fo="retry">Retry</button></div>`; $('#fo-pl', el).innerHTML = ''; $('#' + ID.pv, el).innerHTML = ''; foot(); return; }
    paintTree(); paintProblems(); paintPreview(); foot(); toolbar();
  }

  /* ---- tree ---- */
  function visibleRows() {
    const out = [];
    const rec = (nodes, level, parent) => nodes.forEach((n, i) => { out.push({ n, level, pos: i + 1, size: nodes.length, parent }); if (n.children.length && D.exp.has(n.id)) rec(n.children, level + 1, n); });
    const r = ROOT(); out.push({ n: r, level: 1, pos: 1, size: 1, parent: null }); if (D.exp.has('root')) rec(D.tree, 2, r);
    return out;
  }
  function badges(n) {
    const b = [];
    if (n.role) b.push(`<span class="fo-bd role r-${n.role}">${IC[n.role]}${esc(T.badges[n.role])}</span>`);
    if (cardTok(n.name)) b.push(`<span class="fo-bd">${IC.card}${esc(T.badges.card)}</span>`);     /* a per-card piece makes a folder lazy by definition: one badge says it */
    else if (n.lazy) b.push(`<span class="fo-bd">${IC.lazy}${esc(T.badges.lazy)}</span>`);
    return b.join('');
  }
  function rowHtml(r) {
    const n = r.n, kids = n.children.length > 0, ex = D.exp.has(n.id), me = D.sel === n.id, ed = D.edit === n.id;
    const name = ed ? `<input class="fo-in mono" data-fo-edit data-fo-esc aria-label="Folder name" value="${esc(n.name)}" spellcheck="false" autocomplete="off" maxlength="80">` : `<span class="fo-nm mono">${esc(n.name) || '<i class="muted">(no name)</i>'}</span>`;
    return `<div class="fo-row${me ? ' sel' : ''}" role="treeitem" id="fo-r-${n.id}" data-id="${n.id}" aria-level="${r.level}" aria-posinset="${r.pos}" aria-setsize="${r.size}"${kids ? ` aria-expanded="${ex}"` : ''} aria-selected="${me}" tabindex="${me ? 0 : -1}" style="--lv:${r.level - 1}">
      <span class="fo-tg" data-tg aria-hidden="true">${kids ? IC.chev : ''}</span><span class="fo-fi" aria-hidden="true">${IC.folder}</span>${name}<span class="fo-bds">${n.root ? '<span class="fo-bd">Fixed</span>' : badges(n)}</span><span class="fo-pb" data-pb></span></div>`;
  }
  function paintTree(focusId) {
    const t = $('#' + ID.tree, D.root); if (!t) return;
    const had = t.contains(document.activeElement), sc = t.scrollTop;
    t.innerHTML = visibleRows().map(rowHtml).join(''); t.scrollTop = sc;
    if (!find(D.sel) && D.sel !== 'root') D.sel = 'root';
    markRows();
    const f = focusId || (had ? D.sel : null);
    if (D.edit) { const i = $('[data-fo-edit]', t); if (i) { i.focus(); i.select(); } }
    else if (f) focusRow(f);
  }
  function focusRow(id) {
    const t = $('#' + ID.tree, D.root), r = t && $(`[data-id="${id}"]`, t); if (!r) return;
    D.sel = id; $$('.fo-row', t).forEach((x) => { const on = x === r; x.classList.toggle('sel', on); x.setAttribute('aria-selected', String(on)); x.tabIndex = on ? 0 : -1; });
    r.focus({ preventScroll: true });
    const a = r.offsetTop, z = a + r.offsetHeight; if (a < t.scrollTop) t.scrollTop = a - 4; else if (z > t.scrollTop + t.clientHeight) t.scrollTop = z - t.clientHeight + 4;
    toolbar();
  }
  function markRows() {
    const t = $('#' + ID.tree, D.root); if (!t) return;
    const bad = new Map(); D.probs.forEach((p) => { if (p.id && p.level === 'error' && !bad.has(p.id)) bad.set(p.id, p); });
    $$('.fo-row', t).forEach((r) => { const p = bad.get(r.dataset.id); r.classList.toggle('bad', !!p); if (p) r.setAttribute('aria-invalid', 'true'); else r.removeAttribute('aria-invalid'); const b = $('[data-pb]', r); b.innerHTML = p ? IC.warn + 'Problem' : ''; b.classList.toggle('on', !!p); });
  }
  function toolbar() {
    const el = D.root, r = D.sel === 'root' ? null : find(D.sel), ro = !!S.ro;
    const set = (k, off) => { const b = $(`[data-fo="${k}"]`, el); if (b) b.disabled = ro || off; };
    set('add', !r); set('sub', false); set('up', !r || r.i === 0); set('down', !r || r.i === r.list.length - 1); set('in', !r || r.i === 0); set('out', !r || !r.parent); set('del', !r);
    const d = $('[data-fo="details"]', el); if (d) d.disabled = !r;
  }
  const say = (t) => { const s = $('#fo-sr', D.root); if (s) { s.textContent = ''; setTimeout(() => { s.textContent = t; }, 30); } };
  function touched(focusId, msg) {
    D.last = null; paintTree(focusId || D.sel); toolbar(); schedulePreview(); foot(); if (msg) say(msg);
  }
  /* ---- tree actions ---- */
  function addNode(asChild) {
    if (S.ro) return;
    const cur = D.sel === 'root' ? null : find(D.sel), node = { id: uid(), name: '', lazy: false, role: '', children: [], fresh: true };
    if (asChild || !cur) { const host = cur ? cur.n : null; (host ? host.children : D.tree).push(node); if (host) D.exp.add(host.id); }
    else cur.list.splice(cur.i + 1, 0, node);
    D.sel = node.id; D.edit = node.id; D.last = null; paintTree(); toolbar(); foot();
  }
  function move(dir) {
    const r = find(D.sel); if (!r || S.ro) return;
    const j = r.i + dir; if (j < 0 || j >= r.list.length) { say(dir < 0 ? 'Already first.' : 'Already last.'); return; }
    [r.list[r.i], r.list[j]] = [r.list[j], r.list[r.i]];
    touched(D.sel, (dir < 0 ? 'Moved up. ' : 'Moved down. ') + 'Position ' + (j + 1) + ' of ' + r.list.length + '.');
  }
  function indent() {
    const r = find(D.sel); if (!r || S.ro) return; if (r.i === 0) { say('Cannot indent the first folder.'); return; }
    const prev = r.list[r.i - 1]; r.list.splice(r.i, 1); prev.children.push(r.n); D.exp.add(prev.id);
    touched(D.sel, 'Indented under ' + prev.name + '. Level ' + levelOf(D.sel) + '.');
  }
  function outdent() {
    const r = find(D.sel); if (!r || S.ro) return; if (!r.parent) { say('Already at the top level.'); return; }
    const g = find(r.parent.id); r.list.splice(r.i, 1); g.list.splice(g.i + 1, 0, r.n);
    touched(D.sel, 'Outdented. Level ' + levelOf(D.sel) + '.');
  }
  function remove() {
    const r = find(D.sel); if (!r || S.ro) return;
    const nb = r.list[r.i + 1] || r.list[r.i - 1] || r.parent || null, snap = { node: r.n, pid: r.parent ? r.parent.id : null, i: r.i }, kids = countAll(r.n.children);
    r.list.splice(r.i, 1); D.sel = nb ? nb.id : 'root';
    touched(D.sel, 'Deleted.');
    note('Deleted ' + (snap.node.name || 'the folder') + (kids ? ' and ' + kids + (kids === 1 ? ' subfolder' : ' subfolders') : '') + '.', () => { const host = snap.pid ? find(snap.pid) : null, list = host ? host.n.children : D.tree; list.splice(Math.min(snap.i, list.length), 0, snap.node); D.sel = snap.node.id; touched(snap.node.id, 'Folder restored.'); });
    foot();
  }
  function commitEdit(cancel) {
    const id = D.edit; if (!id) return;
    const r = find(id), i = $('[data-fo-edit]', D.root); D.edit = null;
    if (r) {
      const v = i ? i.value.trim() : r.n.name;
      if (cancel || (!v && r.n.fresh)) { if (r.n.fresh && !r.n.name) { r.list.splice(r.i, 1); D.sel = r.parent ? r.parent.id : (r.list[0] ? r.list[0].id : 'root'); } }
      else if (v) r.n.name = v;
      if (r.n) delete r.n.fresh;
    }
    if (!cancel) D.last = null;
    paintTree(D.sel); toolbar(); schedulePreview(); foot();
    const t = $('#' + ID.tree, D.root); const row = t && $(`[data-id="${D.sel}"]`, t); if (row) row.focus({ preventScroll: true });
  }
  /* a short message in the footer, optionally with Undo (the page's own Undo bar sits under the drawer's scrim) */
  function note(text, undo) { D.last = { text, undo, at: Date.now() }; setTimeout(() => { if (D && D.last && D.last.text === text) { D.last = null; if (D.root) foot(); } }, 10000); }

  /* ---- tree events ---- */
  function wire(el) {
    const tree = $('#' + ID.tree, el);
    tree.addEventListener('click', (e) => {
      const r = e.target.closest('.fo-row'); if (!r || e.target.closest('input')) return;
      const id = r.dataset.id, n = id === 'root' ? ROOT() : (find(id) || {}).n; if (!n) return;
      if (e.target.closest('[data-tg]') && n.children.length) { D.exp.has(id) ? D.exp.delete(id) : D.exp.add(id); D.sel = id; paintTree(id); return; }
      const was = D.sel === id; focusRow(id);
      if (was && e.target.closest('.fo-nm') && id !== 'root' && !S.ro) { D.edit = id; paintTree(); }
    });
    tree.addEventListener('dblclick', (e) => { const r = e.target.closest('.fo-row'); if (r && r.dataset.id !== 'root' && !S.ro && !e.target.closest('input')) { D.sel = r.dataset.id; D.edit = r.dataset.id; paintTree(); } });
    tree.addEventListener('keydown', (e) => {
      if (e.target.matches('[data-fo-edit]')) {
        if (e.key === 'Enter') { e.preventDefault(); commitEdit(false); } else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); commitEdit(true); }
        return;
      }
      const r = e.target.closest('.fo-row'); if (!r) return;
      const rows = visibleRows(), i = rows.findIndex((x) => x.n.id === r.dataset.id), cur = rows[i]; if (!cur) return;
      const go = (k) => { if (rows[k]) focusRow(rows[k].n.id); };
      if (e.altKey && !e.ctrlKey && !e.metaKey) {
        if (['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(e.key)) { e.preventDefault(); if (cur.n.root) return; ({ ArrowUp: () => move(-1), ArrowDown: () => move(1), ArrowLeft: outdent, ArrowRight: indent })[e.key](); }
        return;
      }
      if (e.ctrlKey || e.metaKey) return;
      switch (e.key) {
        case 'ArrowDown': e.preventDefault(); go(i + 1); break;
        case 'ArrowUp': e.preventDefault(); go(i - 1); break;
        case 'Home': e.preventDefault(); go(0); break;
        case 'End': e.preventDefault(); go(rows.length - 1); break;
        case 'ArrowRight': e.preventDefault(); if (cur.n.children.length) { if (!D.exp.has(cur.n.id)) { D.exp.add(cur.n.id); paintTree(cur.n.id); } else go(i + 1); } break;
        case 'ArrowLeft': e.preventDefault(); if (cur.n.children.length && D.exp.has(cur.n.id)) { D.exp.delete(cur.n.id); paintTree(cur.n.id); } else if (cur.parent) focusRow(cur.parent.id); break;
        case 'Enter': case 'F2': e.preventDefault(); if (!cur.n.root && !S.ro) { D.edit = cur.n.id; paintTree(); } break;
        case 'Delete': case 'Backspace': e.preventDefault(); if (!cur.n.root) remove(); break;
        case 'Insert': e.preventDefault(); addNode(false); break;
        default: break;
      }
    });
    tree.addEventListener('focusout', (e) => { if (e.target.matches && e.target.matches('[data-fo-edit]') && D.edit && !(e.relatedTarget && e.relatedTarget.matches && e.relatedTarget.matches('[data-fo-edit]'))) commitEdit(false); });
    el.addEventListener('click', onClick);
    $('#fo-pl', el).addEventListener('click', (e) => { const b = e.target.closest('[data-pid2]'); if (!b) return; const id = b.dataset.pid2; if (id) { revealRow(id); } else { const r = $(`[data-id="${D.sel}"]`, tree) || $('.fo-row', tree); if (r) r.focus({ preventScroll: true }); } });
    $('#fo-proj', el).addEventListener('change', async (e) => { const to = e.target.value; if (!(await guard())) { e.target.value = D.pid; return; } await loadInto(to); const r = $(`[data-id="${D.sel}"]`, tree); if (r) r.focus({ preventScroll: true }); if (D.conflict) resolveConflict(); });
    $('#fo-reset', el).addEventListener('change', (e) => { D.opts.roll_reset_daily = e.target.checked; D.last = null; foot(); schedulePreview(); });
    $('#fo-from', el).addEventListener('input', (e) => { D.fromDay = Math.max(1, parseInt(e.target.value, 10) || D.nextDay); });
    $('#fo-job', el).addEventListener('change', (e) => { D.job = e.target.value; schedulePreview(true); });
  }
  function revealRow(id) {
    const r = find(id); if (!r) return; let p = r.parent; while (p) { D.exp.add(p.id); const g = find(p.id); p = g ? g.parent : null; }
    D.sel = id; paintTree(id);
  }
  function onClick(e) {
    const b = e.target.closest('[data-fo],[data-fo-x]'); if (!b || b.disabled) return;
    if (b.dataset.foX) { if (b.dataset.foX === ID.drawer) closeEditor(); return; }
    switch (b.dataset.fo) {
      case 'close': closeEditor(); break;
      case 'add': addNode(false); break; case 'sub': addNode(true); break;
      case 'up': move(-1); break; case 'down': move(1); break; case 'in': indent(); break; case 'out': outdent(); break; case 'del': remove(); break;
      case 'details': if (D.sel !== 'root') openDetails(D.sel); break;
      case 'tpl': openTemplates(); break; case 'tsave': saveTemplate(); break; case 'full': createFull(); break;
      case 'discard': discard(); break; case 'save': saveClick(); break; case 'retry': loadInto(D.pid); break;
      default: break;
    }
  }
  async function discard() {
    if (!dirty()) return;
    D.tree = cloneT(D.base); D.opts = { ...D.baseOpts }; D.edit = null; D.sel = D.tree.length ? D.tree[0].id : 'root';
    $('#fo-reset', D.root).checked = !!D.opts.roll_reset_daily; note('Changes discarded.'); paintTree(); schedulePreview(); foot(); say('Changes discarded.');
  }
  async function guard() {
    if (!D || !dirty()) return true;
    const c = await ask({ title: T.unsaved, html: '<p>Save them, discard them, or keep editing.</p>', buttons: [{ id: 'keep', label: 'Keep editing' }, { id: 'discard', label: 'Discard', cls: 'dng' }, { id: 'save', label: 'Save...', cls: 'pri' }], focus: '[data-ask="keep"]' });
    if (c === 'discard') return true;
    if (c === 'save') return await saveFlow();
    return false;
  }
  async function closeEditor() {
    if (!D || !D.open) return;
    if (!(await guard())) return;
    const pid = D.pid, op = D.opener; D.open = false; D.P.close(true); D = null;
    if (op && op.focus && document.contains(op)) op.focus({ preventScroll: true });
    else { const b = $('#fo-sum [data-fo=edit],#fo-sum [data-fo=switch]'); if (b) b.focus({ preventScroll: true }); }
    refreshSummary(pid);
  }
  /* two Macs saved from the same revision: both versions are on the table; whichever is chosen is saved over this revision */
  async function resolveConflict() {
    const c = D.conflict; if (!c) return;
    const r = await ask({ title: T.conflict, html: '<p>Two versions of this structure exist. See the other one, or keep this one. Saving makes your choice the structure.</p>', buttons: [{ id: 'theirs', label: 'Show theirs' }, { id: 'mine', label: 'Keep mine', cls: 'pri' }], focus: '[data-ask="mine"]' });
    if (!D || !D.root) return;
    D.conflict = null; D.force = true;
    if (r === 'theirs') {
      const mine = cloneT(D.tree); D.tree = fromServer(treeNodes(c.tree)); D.sel = D.tree[0] ? D.tree[0].id : 'root'; paintTree(); schedulePreview(true);
      note('Showing the other version.', () => { D.tree = mine; paintTree(); schedulePreview(true); note('Your version is back.'); foot(); });
    }
    foot();
  }

  /* ---- problems + preview ---- */
  const norm = (list, level) => (list || []).map((p) => (typeof p === 'string' ? { msg: p } : p)).map((p) => ({ id: p.node || null, msg: p.msg || p.message || '', level: p.level || level }));
  function schedulePreview(now) { if (!D) return; D.pending = true; foot(); clearTimeout(D.pt); D.pt = setTimeout(runPreview, now ? 0 : 320); }
  async function runPreview() {
    if (!D) return; const my = ++D.pseq;
    const body = { tree: wrap(D.tree), project_id: +D.pid }; if (D.job) body.job = +D.job;
    const r = await fx('POST', '/preview', body);
    if (!D || my !== D.pseq) return;
    D.pending = false;
    if (!r.ok) { D.pv = null; D.probs = [{ id: null, level: 'error', msg: 'The preview could not run: ' + errText(r) }]; D.pvErr = true; }
    else {
      D.pvErr = false; D.pv = r.j; if (r.j.pieces) D.pieces = r.j.pieces;
      D.probs = [].concat(norm(r.j.problems, 'error'), norm(r.j.warnings, 'warning'), norm((r.j.notes || []).map((m) => ({ msg: m })), 'note')).map((p) => ({ id: p.id && find(p.id) ? p.id : null, level: p.level, msg: p.msg }));
    }
    paintProblems(); paintPreview(); markRows(); foot(); announce();
  }
  const errN = () => D.probs.filter((p) => p.level === 'error').length;
  function paintProblems() {
    const ul = $('#fo-pl', D.root); if (!ul) return;
    const names = new Map(); const rec = (nodes) => nodes.forEach((n) => { names.set(n.id, n.name); rec(n.children); }); rec(D.tree);
    ul.innerHTML = D.probs.length ? D.probs.map((p) => `<li><button type="button" class="fo-pr ${p.level}" data-pid2="${p.id || ''}" title="${esc(p.msg)}"><span class="fo-pk">${p.level === 'error' ? IC.warn + 'Problem' : p.level === 'warning' ? IC.warn + 'Warning' : 'Note'}</span>${p.id ? `<span class="mono fo-pn">${esc(names.get(p.id) || '')}</span>` : ''}<span class="fo-pm">${esc(p.msg)}</span></button></li>`).join('') : `<li class="fo-none muted">${D.pending ? 'Checking the folders...' : 'No problems.'}</li>`;
    const c = $('#fo-pc', D.root); c.textContent = String(errN()); c.className = 'chip' + (errN() ? ' bad' : '');
  }
  function paintPreview() {
    const host = $('#' + ID.pv, D.root); if (!host) return;
    const v = D.pv; if (!v) { host.innerHTML = `<p class="muted">${D.pvErr ? 'No preview yet.' : 'Checking the folders...'}</p>`; return; }
    const fixed = v.fixed || [];
    const f = fixed.map((p) => { const s = p.split('/'); return `<li style="--d:${s.length - 1}"><span class="mono">${esc(s[s.length - 1])}</span></li>`; }).join('');
    const line = (lab, path) => `<div class="fo-wh"><span class="chip">${esc(lab)}</span><span class="mono fo-wp">${esc(path)}</span></div>`;
    const miss = (x) => (x.not_filled || []).map((t) => `<p class="small muted fo-nf">${esc('The folder piece {' + String(t).replace(/^\{|\}$/g, '') + '} had no value for this card and became no-' + String(t).replace(/^\{|\}$/g, '') + '.')}</p>`).join('');
    const ex = (v.examples || []).map((x) => (x.path ? line(x.label || x.role, x.path) + miss(x) : `<div class="fo-wh"><span class="chip">${esc(x.label || x.role)}</span><span class="small fo-bad">${esc(x.error || '')}</span></div>`)).join('');
    host.innerHTML = `<section><h4><span class="fo-n">1</span>${esc(T.pvFixed(fixed.length))}</h4><ul class="fo-fx">${f}</ul></section>
      <section><h4><span class="fo-n">2</span>${esc(T.pvWhere)}</h4>${ex || '<p class="muted small">Fix the problems to see where a card goes.</p>'}<p class="muted small">${esc(T.pvBelow)}</p></section>
      <section><h4><span class="fo-n">3</span>${esc(T.pvNext)}</h4>${(v.next || []).map((x) => line(x.label && x.label !== T.pvNext ? x.label : 'Backup A and B', x.path)).join('') || '<p class="muted small">-</p>'}</section>`;
  }
  /* the short live message: only when the counts change, about 800 ms after the last edit */
  function announce() {
    const fixed = D.pv ? (D.pv.fixed || []).length : null, e = errN(), k = fixed + '|' + e; if (D.pv == null || D.annKey === k) return; D.annKey = k;
    clearTimeout(D.at); D.at = setTimeout(() => { if (!D || !D.root) return; const t = 'Preview updated. ' + fixed + ' folders. ' + e + (e === 1 ? ' problem.' : ' problems.'); const s = $('#fo-live', D.root); if (s) s.textContent = t; }, 800);
  }

  /* ---- footer: Save with the reason printed beside it ---- */
  function saveState() {
    if (S.ro) return { ok: false, why: T.roMac };
    if (D.loadErr) return { ok: false, why: 'The folders did not load.' };
    if (D.pending) return { ok: false, why: 'Checking the folders...' };
    const errs = D.probs.filter((p) => p.level === 'error');
    if (errs.length) return { ok: false, why: errs[0].msg + (errs.length > 1 ? ' (and ' + (errs.length - 1) + ' more)' : '') };          /* the first message, as the service asks */
    if (!dirty() && !D.legacy && !D.force) return { ok: false, why: 'No changes to save.' };
    return { ok: true, why: '' };
  }
  function foot() {
    if (!D || !D.root) return;
    const s = saveState(), b = $('#fo-save', D.root), st = $('#fo-st', D.root); if (!b) return;
    b.setAttribute('aria-disabled', String(!s.ok)); $('[data-fo="discard"]', D.root).disabled = !dirty();
    const m = D.last && (s.ok || !(errN() || S.ro || D.loadErr)) ? D.last : null;       /* a blocking reason always wins over an old message */
    st.innerHTML = m ? `<span>${esc(m.text)}</span>${m.undo ? '<button type="button" class="btn ghost fo-undo" data-fo-undo>Undo</button>' : ''}` : `<span class="${s.ok ? '' : 'muted'}">${esc(s.ok ? (dirty() || D.legacy || D.force ? 'Ready to save.' : '') : s.why)}</span>`;
    const u = $('[data-fo-undo]', st); if (u) u.onclick = () => { const f = m.undo; D.last = null; f(); };
  }
  function saveClick() {
    const s = saveState();
    if (!s.ok) { const first = $('.fo-pr.error', D.root); if (errN() && first) first.focus(); return; }
    saveFlow();
  }

  /* ---- save: dialog with counts, then the call ---- */
  function flat(nodes, parent, path, out) { nodes.forEach((n) => { const p = path.concat(n.name); out.set(n.id, { n, parent, path: p, key: p.join('/') }); flat(n.children, n.id, p, out); }); return out; }
  function computeDiff() {
    const a = flat(D.base, 'root', [], new Map()), b = flat(D.tree, 'root', [], new Map());
    const added = [], removed = [], renamed = [], moved = [], merges = [], roles = [];
    b.forEach((x, id) => {
      const o = a.get(id);
      if (!o) added.push(x); else { if (o.n.name !== x.n.name) renamed.push([o, x]); if (o.parent !== x.parent) moved.push([o, x]); }
      if ((!o || o.key !== x.key) && !x.n.lazy && !cardTok(x.n.name)) { for (const [k, v] of a) { if (k !== id && !cardTok(v.n.name) && v.key.toLowerCase() === x.key.toLowerCase()) { merges.push(x); break; } } }
    });
    a.forEach((x, id) => { if (!b.has(id)) removed.push(x); });
    ['footage', 'sound', 'stills'].forEach((r) => { const was = [...a.values()].find((x) => x.n.role === r), now = [...b.values()].find((x) => x.n.role === r); const wn = was ? was.key : '', nn = now ? now.key : ''; if (wn !== nn) roles.push([r, wn, nn]); });
    return { added, removed, renamed, moved, merges, roles };
  }
  function listOf(items, f) { const l = items.slice(0, 6).map((x) => `<li class="mono">${esc(f(x))}</li>`).join(''); return l ? `<ul class="fo-dl">${l}${items.length > 6 ? `<li class="muted">and ${items.length - 6} more</li>` : ''}</ul>` : ''; }
  function diffHtml(d) {
    const cnt = `Added: ${d.added.length}. Renamed: ${d.renamed.length}. Moved: ${d.moved.length}. Removed: ${d.removed.length}.`;
    const rl = { footage: 'Footage', sound: 'Sound', stills: 'Photos' };
    return `<p class="fo-cnt"><b>${esc(cnt)}</b></p>
      ${d.added.length ? `<div class="small muted">Added</div>${listOf(d.added, (x) => x.key)}` : ''}${d.renamed.length ? `<div class="small muted">Renamed</div>${listOf(d.renamed, ([o, x]) => o.n.name + ' to ' + x.n.name)}` : ''}
      ${d.moved.length ? `<div class="small muted">Moved</div>${listOf(d.moved, ([o, x]) => o.key + ' to ' + x.key)}` : ''}${d.removed.length ? `<div class="small muted">Removed</div>${listOf(d.removed, (x) => x.key)}` : ''}
      ${d.roles.length ? `<div class="small muted">Role moves</div><ul class="fo-dl">${d.roles.map(([r, a, b]) => `<li>${esc(rl[r])}: <span class="mono">${esc(a || 'none')}</span> to <span class="mono">${esc(b || 'none')}</span></li>`).join('')}</ul>` : ''}
      ${d.merges.length ? `<div class="note">${esc(T.merge)}${listOf(d.merges, (x) => x.key)}</div>` : ''}
      ${D.legacy ? `<p class="small">${esc(T.legacyFrom(D.fromDay))}</p>` : ''}
      <p class="muted small">${esc(T.saveNote)}</p>`;
  }
  async function saveFlow() {
    if (!saveState().ok) return false;
    const d = computeDiff();
    const c = await ask({ title: 'Save structure', wide: true, html: diffHtml(d), buttons: [{ id: 'no', label: 'Cancel' }, { id: 'go', label: 'Save structure', cls: 'pri' }], focus: '[data-ask="go"]' });
    if (c !== 'go') return false;
    return await doSave();
  }
  async function doSave() {
    const prev = { tree: wrap(D.base), roll: !!D.baseOpts.roll_reset_daily }, wasLegacy = D.legacy;
    const body = { tree: wrap(D.tree), expect_rev: D.rev, roll_reset_daily: !!D.opts.roll_reset_daily };
    if (D.started) body.started_from = D.started;
    if (D.legacy) body.apply_from_day = D.fromDay;
    const r = await fx('POST', '/project/' + encodeURIComponent(D.pid), body);
    if (r.status === 409) return await conflict(r.j);
    if (!r.ok) {
      if (r.status === 422 && r.j.problems) { D.probs = norm(r.j.problems, 'error').map((p) => ({ id: p.id && find(p.id) ? p.id : null, level: 'error', msg: p.msg })).concat(D.probs.filter((p) => p.level !== 'error')); paintProblems(); markRows(); }
      note(errText(r)); foot(); return false;
    }
    D.rev = r.j.rev != null ? r.j.rev : D.rev + 1; D.legacy = false; D.force = false; D.base = cloneT(D.tree); D.baseOpts = { ...D.opts }; D.baseJson = key();
    $('#fo-legacy', D.root).hidden = true; CACHE.delete(D.pid); load(D.pid).then(() => paintSummary(D.pid)).catch(() => {});
    note(T.saved, async () => {
      if (!D) return;
      const u = wasLegacy ? await fx('POST', '/project/' + encodeURIComponent(D.pid) + '/legacy', {}) : await fx('POST', '/project/' + encodeURIComponent(D.pid), { tree: prev.tree, expect_rev: D.rev, roll_reset_daily: prev.roll });
      if (!u.ok) { note(errText(u)); foot(); return; }
      await loadInto(D.pid); note(T.undone); foot(); say(T.undone); load(D.pid).then(() => paintSummary(D.pid)).catch(() => {});
    });
    foot(); say(T.saved); paintTree(D.sel); schedulePreview(true);
    const pop = (r.j.diff && r.j.diff.populated) || {}, keys = Object.keys(pop).filter((k) => pop[k] > 0);
    if (keys.length) ask({ title: 'Saved. Some folders already hold offloads', html: `<div class="note">${keys.map((k) => `<div><span class="mono">${esc(k)}</span>: ${esc(T.populated(pop[k]))}</div>`).join('')}</div><p class="muted small">${esc(T.saveNote)}</p>`, buttons: [{ id: 'ok', label: 'OK', cls: 'pri' }], focus: '[data-ask="ok"]' });
    return true;
  }
  async function conflict(theirs) {
    let t = theirs && (theirs.tree || theirs.has_structure !== undefined) && theirs.tree ? theirs : null; if (!t) { try { t = await load(D.pid); } catch (e) { t = null; } }
    const c = await ask({ title: T.conflict, html: '<p>Your changes are still here. See the other version, or keep yours and save over it.</p>', buttons: [{ id: 'theirs', label: 'Show theirs' }, { id: 'mine', label: 'Keep mine', cls: 'pri' }], focus: '[data-ask="mine"]' });
    if (!t) return false;
    if (c === 'theirs') {
      const mine = { tree: cloneT(D.tree), opts: { ...D.opts } };
      D.tree = fromServer(treeNodes(t.tree)); D.rev = t.rev; D.opts = { roll_reset_daily: !!t.roll_reset_daily }; D.base = cloneT(D.tree); D.baseOpts = { ...D.opts }; D.baseJson = key();
      D.sel = D.tree[0] ? D.tree[0].id : 'root'; D.exp = new Set(['root']); const op = (nodes) => nodes.forEach((n) => { if (n.children.length) D.exp.add(n.id); op(n.children); }); op(D.tree);
      $('#fo-reset', D.root).checked = !!D.opts.roll_reset_daily; paintTree(); schedulePreview(true);
      note('Showing the other version.', () => { D.tree = mine.tree; D.opts = mine.opts; $('#fo-reset', D.root).checked = !!D.opts.roll_reset_daily; paintTree(); schedulePreview(true); note('Your version is back.'); foot(); });
      foot(); return false;
    }
    if (c === 'mine') { D.rev = t.rev; return await doSave(); }
    return false;
  }

  /* ---- details drawer: one folder (name, role, created with the first card, pieces) ---- */
  function whatGoes(n) {
    if (n.role === 'footage') return 'Camera cards. Each card gets its own roll folder here, and the card\'s own folders go below it.';
    if (n.role === 'sound') return 'Sound recorder cards. Each card gets its own roll folder here, and the card\'s own folders go below it.';
    if (n.role === 'stills') return 'Photo cards. Each card gets its own roll folder here, and the card\'s own folders go below it.';
    if (cardTok(n.name) || n.lazy) return 'Made with the first card that needs it, never before.';
    return 'Made with the first offload, on every backup drive. It stays empty until you put something in it.';
  }
  function tokenGrid() {
    const fb2 = [].concat(FO_TOKENS.main.map(([t, l, e]) => ({ token: t, label: l + ' (' + e + ')', group: 'main' })), FO_TOKENS.parts.concat(FO_TOKENS.more).map(([t, l, e]) => ({ token: t, label: l + ' (' + e + ')', group: 'more' })));
    const list = D.pieces && D.pieces.length ? D.pieces : fb2;
    const split = (lab) => { const m = /^(.*?)\s*\((.*)\)\s*$/.exec(lab || ''); return m ? [m[1], m[2]] : [lab || '', '']; };
    const g = (rows) => `<div class="tokgrid">${rows.map((p) => { const [l, ex] = split(p.label); return `<button type="button" class="tokb" data-ins="{${esc(p.token)}}"><b>${esc(l)}</b><small>{${esc(p.token)}}${ex ? ' · ' + esc(ex) : ''}</small></button>`; }).join('')}</div>`;
    return `<div class="fo-tk"><h4>Pieces</h4><p class="small muted">Click a piece to put it in the name where the cursor is.</p>
      <div class="small muted fo-tg2">Main pieces</div>${g(list.filter((p) => p.group === 'main'))}
      <details class="fo-more"><summary>More pieces</summary><p class="small muted">Scene and Reel print no-scene on most cards.</p>${g(list.filter((p) => p.group !== 'main'))}</details></div>`;
  }
  function openDetails(id) {
    const r = find(id); if (!r) return; const n = r.n, ro = S.ro ? ' disabled' : '';
    const nameRow = DITFieldRow.html({ id: 'fo-dn', label: 'Folder name', value: n.name, mono: true, attrs: `maxlength="80"${ro}` });
    const inner = `<header class="dw-head"><h2 id="fo-dtl-h">Folder details</h2><button type="button" class="dw-x" data-fo-x="fo-dtl" aria-label="Close">&times;</button></header>
      <div class="dw-body fo-dbody">${nameRow}
        <div class="fo-what"><div class="small muted">What goes here</div><p id="fo-dw">${esc(whatGoes(n))}</p></div>
        <label class="f">Role<select id="fo-dr"${ro}>${T.roles.map(([v, l]) => `<option value="${v}"${n.role === v ? ' selected' : ''}>${l}</option>`).join('')}</select></label>
        <label class="chk"><input type="checkbox" id="fo-dl"${n.lazy ? ' checked' : ''}${ro}> Created with the first card that needs it</label>
        <p class="muted small">A role folder holds one kind of card (Footage, Sound or Photos) and its name changes per card. The card's own folders go below it.</p>
        ${tokenGrid()}</div>`;
    const P = panel('fo-dtl', 'fo-narrow', inner, () => { P.close(true); backToTree(id); });
    const inp = $('#fo-dn', P.el), upd = () => { const row = $(`[data-id="${id}"]`, D.root); if (row) { $('.fo-nm', row).textContent = n.name || '(no name)'; $('.fo-bds', row).innerHTML = badges(n); } $('#fo-dw', P.el).textContent = whatGoes(n); D.last = null; schedulePreview(); foot(); };
    inp.addEventListener('input', () => { n.name = inp.value; upd(); });
    $('#fo-dr', P.el).addEventListener('change', (e) => { n.role = e.target.value; upd(); });
    $('#fo-dl', P.el).addEventListener('change', (e) => { n.lazy = e.target.checked; upd(); });
    P.el.addEventListener('click', (e) => {
      const x = e.target.closest('[data-fo-x]'); if (x) { P.close(true); backToTree(id); return; }
      const t = e.target.closest('[data-ins]'); if (!t || S.ro) return;
      const a = inp.selectionStart == null ? inp.value.length : inp.selectionStart, z = inp.selectionEnd == null ? a : inp.selectionEnd;
      inp.value = inp.value.slice(0, a) + t.dataset.ins + inp.value.slice(z); const c = a + t.dataset.ins.length; inp.focus(); inp.setSelectionRange(c, c); inp.dispatchEvent(new Event('input'));
    });
    P.root.addEventListener('click', (e) => { if (e.target.closest('.dw-scrim')) { P.close(true); backToTree(id); } });
    inp.focus();
    D.dtl = P;
  }
  function backToTree(id) { if (!D) return; D.dtl = null; paintTree(); const r = $(`[data-id="${id}"]`, D.root); if (r) r.focus({ preventScroll: true }); }

  /* ---- templates ---- */
  async function openTemplates() {
    const r = await fx('GET', '/templates');
    const list = (r.ok ? (r.j.templates || []) : []).filter((t) => !t.fragment);
    let sel = list.length ? list[0].id : null;
    const inner = `<header class="dw-head"><h2 id="fo-tpl-h">Start from template</h2><button type="button" class="dw-x" data-fo-x="fo-tpl" aria-label="Close">&times;</button></header>
      <div class="dw-body fo-tbody"><div class="fo-tl" id="fo-tl" role="listbox" aria-label="Templates"></div><div class="fo-tp" id="fo-tp" role="region" aria-label="Template preview" tabindex="0"></div></div>
      <footer class="dw-foot fo-foot"><button type="button" class="btn dng" data-t="del" disabled>Delete</button><span class="grow"></span><button type="button" class="btn" data-t="copy">Make my own copy</button><button type="button" class="btn pri" data-t="use">Use</button></footer>`;
    const P = panel('fo-tpl', 'fo-mid', inner, () => P.close());
    const paint = () => {
      $('#fo-tl', P.el).innerHTML = list.map((t) => `<button type="button" role="option" class="fo-ti" data-tid="${esc(t.id)}" aria-selected="${t.id === sel}"><b>${esc(t.name)}</b><span class="small">${t.builtin ? 'Built in' : 'Yours'} · ${folderCount(t.tree)} folders</span></button>`).join('') || '<p class="muted">No templates yet.</p>';
      const t = list.find((x) => x.id === sel), tp = $('#fo-tp', P.el);
      const tr = (nodes, d) => (nodes || []).map((n) => `<li style="--d:${d}"><span class="mono">${esc(n.name)}</span>${n.role ? ` <span class="fo-bd role">${esc(T.badges[n.role])}</span>` : ''}</li>` + tr(n.children || [], d + 1)).join('');
      tp.innerHTML = t ? `<h4>${esc(t.name)}</h4><p class="small muted">${t.builtin ? 'Built in. It cannot be changed; make your own copy to change names.' : 'Your template.'}</p><ul class="fo-fx"><li style="--d:0"><span class="mono">{project}</span></li>${tr(treeNodes(t.tree), 1)}</ul>` : '';
      const del = $('[data-t="del"]', P.el); del.disabled = !t || !!t.builtin || !!S.ro; $('[data-t="copy"]', P.el).disabled = !t || !!S.ro; $('[data-t="use"]', P.el).disabled = !t || !!S.ro;
    };
    paint();
    P.el.addEventListener('click', async (e) => {
      const x = e.target.closest('[data-fo-x]'); if (x) { P.close(); return; }
      const ti = e.target.closest('[data-tid]'); if (ti) { sel = ti.dataset.tid; paint(); const n = $(`[data-tid="${CSS.escape(sel)}"]`, P.el); if (n) n.focus(); return; }
      const a = e.target.closest('[data-t]'); if (!a || a.disabled) return; const t = list.find((q) => q.id === sel); if (!t) return;
      if (a.dataset.t === 'use') {
        if (dirty()) { const c = await ask({ title: 'Replace your changes?', html: '<p>The template replaces the folders you have now. Your unsaved changes are lost.</p>', buttons: [{ id: 'no', label: 'Keep editing' }, { id: 'yes', label: 'Replace', cls: 'pri' }], focus: '[data-ask="no"]' }); if (c !== 'yes') return; }
        D.tree = fromServer(treeNodes(t.tree), true); D.started = t.name; D.exp = new Set(['root']); const op = (nodes) => nodes.forEach((n) => { if (n.children.length && !/^(04-AI|03-EXPORTs)$/.test(n.name)) D.exp.add(n.id); op(n.children); }); op(D.tree);
        D.sel = D.tree[0] ? D.tree[0].id : 'root'; D.edit = null; P.close(true); paintTree(); schedulePreview(true); note('Started from ' + t.name + '.'); foot(); say('Started from ' + t.name + '.');
        const r2 = $(`[data-id="${D.sel}"]`, D.root); if (r2) r2.focus({ preventScroll: true });
      } else if (a.dataset.t === 'copy') {
        const nm = ('My ' + t.name).slice(0, 40), cr = await fx('POST', '/templates', { name: nm, tree: wrap(fromServer(treeNodes(t.tree), true)) });
        if (!cr.ok) { toastIn(P, errText(cr)); return; }
        list.push({ id: cr.j.id, name: nm, builtin: false, tree: t.tree }); sel = cr.j.id; paint(); toastIn(P, 'Saved as ' + nm + '.');
      } else if (a.dataset.t === 'del') {
        const c = await ask({ title: 'Delete this template?', html: `<p>${esc(t.name)} is removed from the list. Projects that started from it keep their folders.</p>`, buttons: [{ id: 'no', label: 'Cancel' }, { id: 'yes', label: 'Delete', cls: 'dng' }], focus: '[data-ask="no"]' });
        if (c !== 'yes') return; const dr = await fx('POST', '/templates/' + encodeURIComponent(t.id) + '/hide', {}); if (!dr.ok) { toastIn(P, errText(dr)); return; }
        list.splice(list.indexOf(t), 1); sel = list.length ? list[0].id : null; paint(); toastIn(P, 'Template deleted.');
      }
    });
    P.root.addEventListener('click', (e) => { if (e.target.closest('.dw-scrim')) P.close(); });
    const f = $('.fo-ti', P.el); if (f) f.focus();
  }
  function toastIn(P, text) { let n = $('.fo-tt', P.el); if (!n) { n = document.createElement('span'); n.className = 'fo-tt small'; n.setAttribute('role', 'status'); const f = $('.dw-foot .grow', P.el); f.replaceWith(n); n.classList.add('grow'); } n.textContent = text; }
  async function saveTemplate() {
    return ask({ title: 'Save as template', html: DITFieldRow.html({ id: 'fo-tn', label: 'Template name', placeholder: '1 to 40 characters', attrs: 'maxlength="40"', keep: true, buttons: [{ label: 'Save template', cls: 'pri', attrs: 'data-ask="go"' }] }), buttons: [{ id: 'no', label: 'Cancel' }], focus: '#fo-tn', ready: (dd) => {
      const inp = $('#fo-tn', dd.el), hint = $('#fo-tn-h', dd.el);
      inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); $('[data-ask="go"]', dd.el).click(); } });
      dd.el.addEventListener('click', async (e) => {
        const g = e.target.closest('[data-ask="go"]'); if (!g) return; e.stopImmediatePropagation(); e.preventDefault();
        const nm = inp.value.trim(); if (!nm || nm.length > 40) { hint.textContent = 'Names are 1 to 40 characters.'; hint.classList.add('bad'); inp.focus(); return; }
        const r = await fx('POST', '/templates', { name: nm, tree: wrap(D.tree) });
        if (!r.ok) { hint.textContent = errText(r); hint.classList.add('bad'); inp.focus(); return; }
        dd.close(); note('Saved as template ' + nm + '.'); foot(); say('Saved as template ' + nm + '.');
      }, true);
    } });
  }
  async function createFull() {
    if (!(await guard())) return;
    const pr = await fx('POST', '/project/' + encodeURIComponent(D.pid) + '/full', { preview: true });
    if (!pr.ok) { note(errText(pr)); foot(); return; }
    const add = pr.j.count || 0;
    if (!add) { note(T.fullNone); foot(); say(T.fullNone); return; }
    const c = await ask({ title: 'Create full tree', html: `<p>${esc(T.fullAsk(add))}</p>`, buttons: [{ id: 'no', label: 'Cancel' }, { id: 'go', label: 'Create full tree', cls: 'pri' }], focus: '[data-ask="go"]' });
    if (c !== 'go') return;
    const r = await fx('POST', '/project/' + encodeURIComponent(D.pid) + '/full', { expect_rev: D.rev });
    if (!r.ok) { if (r.status === 409) { await loadInto(D.pid); } note(errText(r)); foot(); return; }
    await loadInto(D.pid); note('Added ' + (r.j.added || add) + ' folders. They are created with the next offload.'); foot(); say('Full tree added.'); load(D.pid).then(() => paintSummary(D.pid)).catch(() => {});
  }

  /* ---------------- Use original layout ---------------- */
  async function useOriginal(pid) {
    const c = await ask({ title: 'Use the original folder layout?', html: '<p>New cards use the original layout again. Folders already made stay where they are, and no file moves.</p>', buttons: [{ id: 'no', label: 'Cancel' }, { id: 'go', label: 'Use original layout', cls: 'pri' }], focus: '[data-ask="no"]' });
    if (c !== 'go') return;
    const r = await fx('POST', '/project/' + encodeURIComponent(pid) + '/legacy', {});
    if (!r.ok) { toast(errText(r), 5000); return; }
    await refreshSummary(pid); toast('Done. New cards use the original layout.');
    const b = $('[data-fo="switch"]'); if (b) b.focus();
  }

  /* ---------------- card identity (offload rows, Roll details) ---------------- */
  const serialLabel = (k) => (k === 'reader' ? 'Reader serial' : 'Serial');
  function cardText(i) {
    const mk = [i.brand, i.model].filter(Boolean).join(' ');
    return ['Card: ' + (i.volume_name || ''), mk, i.serial ? serialLabel(i.serial_kind) + ' ' + i.serial : ''].filter((x, k) => k === 0 || x).join(' · ');
  }
  function cardLine(c) {
    const i = c && c.card_info; if (!i && !(c && c.card_line)) return '';
    if (c.card_line) return `<div class="cardid" data-cardid>${esc(c.card_line)}</div>`;        /* the service words it: used as it comes */
    return `<div class="cardid" data-cardid>${esc(cardText(i))}${i.serial ? '' : `<span class="muted"> · ${esc(T.noSerial)}</span>`}</div>`;
  }
  function cardRows(c) {
    const i = c && c.card_info; if (!i) return '';
    const row = (k, v) => (v ? `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>` : '');
    const roll = c.layout && c.layout.rel ? c.layout.rel.split('/').pop() : '';
    return row('Card name', i.volume_name) + row('Brand', i.brand) + row('Model', i.model) + (i.serial ? row(serialLabel(i.serial_kind), i.serial) : `<dt>Serial</dt><dd>${esc(T.noSerial)}</dd>`) + row('Volume UUID', i.volume_uuid) + row('Capacity', i.capacity ? fb(i.capacity) : '') + row('File system', i.filesystem) + row('Roll folder', roll);
  }
  function cardCell(c) { const i = c && c.card_info; return i ? `<div class="cardid-s small muted">${esc([i.brand, i.model].filter(Boolean).join(' '))}${i.serial ? (i.brand || i.model ? ' · ' : '') + esc(serialLabel(i.serial_kind) + ' ' + i.serial) : ''}</div>` : ''; }

  /* ---------------- Backup B could not get its folders: the question on the job card (job.role_choice) ---------------- */
  const OVR = new Map();
  function treeFail(c) {
    const rc = c && c.role_choice; if (!rc || !(rc.actions || []).length) return '';
    const letters = Object.keys(rc.failed || {}), L = letters[0] || 'B', lbl = 'Backup ' + L, why = (rc.failed || {})[L] || '', ok = (rc.ok || [])[0];
    const ch = OVR.has(String(c.job_id)) ? OVR.get(String(c.job_id)) : (rc.waiting ? 'wait' : null);
    const msg = [T.fail.head(lbl, why), ch === 'copy_now' && ok ? T.fail.going('Backup ' + ok) : ch === 'wait' ? T.fail.waiting(lbl) : T.fail.choose, T.fail.safe];
    const btns = rc.actions.map((a) => `<button type="button" class="btn" data-fo-choice="${esc(a.id)}" data-id="${esc(c.job_id)}" aria-pressed="${ch === a.id}"${S.ro ? ' disabled' : ''}>${esc(a.label)}</button>`).join('');
    return `<div class="note bad fo-fail" data-fail="${esc(c.job_id)}" role="group" aria-label="${esc(lbl)} could not create its folders"><div class="fo-ft">${msg.map((s) => `<span>${esc(s)}</span>`).join(' ')}</div><div class="fo-seg" role="group" aria-label="What happens next">${btns}</div></div>`;
  }
  document.addEventListener('click', async (e) => {
    const b = e.target.closest('[data-fo-choice]'); if (!b || b.disabled) return;
    const id = b.dataset.id, act = b.dataset.foChoice, tile = b.closest('.fo-fail'); OVR.set(String(id), act);
    const c = ((S.st && S.st.cards) || []).find((x) => String(x.job_id) === String(id));
    if (c && tile) { tile.outerHTML = treeFail(c); const n = $(`.fo-fail[data-fail="${CSS.escape(id)}"] [data-fo-choice="${act}"]`); if (n) n.focus({ preventScroll: true }); }
    const r = await raw('POST', '/api/job/' + encodeURIComponent(id) + '/choose', { action: act });
    if (!r.ok) { OVR.delete(String(id)); if (c) { const t2 = $(`.fo-fail[data-fail="${CSS.escape(id)}"]`); if (t2) t2.outerHTML = treeFail(c); } toast(errText(r), 5000); }
    else if (window.poll) poll();
  });

  /* ---------------- Setup page wiring ---------------- */
  document.addEventListener('click', (e) => {
    const b = e.target.closest('#fo-sum [data-fo]'); if (!b) return;
    if (b.dataset.fo === 'edit' || b.dataset.fo === 'switch') openEditor(b.dataset.pid, b);
    else if (b.dataset.fo === 'orig') useOriginal(b.dataset.pid);
    else if (b.dataset.fo === 'slug') saveSlug(b);
  });
  /* Is the folder service on this server? A page that asks a route that does not exist gets a console error (and the UI tests fail on it), so Setup asks only when the server says it has the feature:
     the setting `default_folder_template` (spec section 8; feature/folders adds it to config.DEFAULTS) is in the state's settings. */
  const available = () => !!(S.st && S.st.settings && 'default_folder_template' in S.st.settings);
  return { available, sectionHtml, load, paintSummary, openEditor, cardLine, cardRows, cardCell, treeFail, folderCount, _state: () => D };
})();
window.DITFolders = DITFolders;      /* a top-level const is not a window property: app.js, live.js and rules.js ask for window.DITFolders */
