'use strict';
/* Setup tab, round 5: (1) the destination folder wizard (wildcard template with a token picker and a live preview path from a real card) and
   (2) the offload guard rails (free-space reserve per destination, duplicate and partial-card switches). Saved through POST /api/settings; each save
   offers Undo; no native dialogs. Uses $, $$, esc, api, fb, S, KIT, VIEWS. */
(() => {
  const EXAMPLES = [['{project}/{day}_{date}/{camera}_{operator}/{roll}', 'Project, day, camera and operator'], ['{project}/{date}/{camera}/{bin}', 'Project, date, camera, card'], ['{project}/{day}/{camera}/{bin}/{scene}', 'With the scene (when the whole card shares one)']];
  const GROUPS = { job: 'About the card (always has a value)', clip: 'From the clips (only when every clip of the card agrees)' };

  async function wizard() {
    const cur = (S.st.settings || {}).dest_template || '';
    const lib = await api('/library?q=&limit=20000');
    const cards = [...new Map(lib.clips.map((c) => [c.job_id, c.card || ('job ' + c.job_id)])).entries()].sort((a, b) => b[0] - a[0]);
    const own = cur && !EXAMPLES.some(([x]) => x === cur);
    const dlg = KIT.dialog({ title: 'Destination folders', wide: true, html: `<div id="wmsg" class="note" hidden role="status"></div>
      <p class="muted">Every card is copied into one folder on both copies. Pick a layout; the example uses a real card.</p>
      <div class="row"><label class="f">Example from<select id="w-job">${cards.length ? cards.map(([id, n]) => `<option value="${id}">${esc(n)} (job ${id})</option>`).join('') : '<option value="">no card yet</option>'}</select></label></div>
      <div class="pcards" id="w-cards">${EXAMPLES.map(([t, l]) => `<button type="button" class="pcard" data-tpl="${esc(t)}" aria-pressed="false"><b>${esc(l)}</b><span class="mono">${esc(t)}</span><span class="ex" data-pex="${esc(t)}"></span></button>`).join('')}<button type="button" class="pcard" data-tpl="" aria-pressed="false"><b>Original layout</b><span class="mono">project / day / camera_operator / roll</span></button></div>
      <h2 class="sec">Result</h2><div class="pre" id="w-prev" aria-live="polite"></div><div id="w-why"></div>
      <details class="panel sec2" id="w-own" ${own ? 'open' : ''}><summary>Build my own</summary>
        <div class="row"><label class="f" style="flex:1 1 360px">Template<input id="w-tpl" style="width:100%;font-family:var(--mono)" value="${esc(cur)}" spellcheck="false" autocomplete="off" placeholder="empty = the original layout"></label><button class="btn" data-ins="/">/ new folder</button></div>
        <h2 class="sec">Pieces</h2><div id="w-tok"></div></details>
      <div class="expl">A missing value prints <span class="mono">no-&lt;piece&gt;</span> (for example <span class="mono">no-scene</span>); the offload never stops over a folder name. A folder that already holds files is never reused: the new one becomes -2, -3.</div>
      <div class="dlg-foot"><button class="btn" id="w-close">Close</button><button class="btn pri" id="w-save" ${S.ro ? 'disabled' : ''}>Save</button></div>` });
    const el = dlg.el, tpl = $('#w-tpl', el);
    const msg = $('#wmsg', el);
    let seq = 0;
    async function preview() {
      const my = ++seq, t = tpl.value.trim();
      const j = await api('/wildcards/preview?template=' + encodeURIComponent(t) + ($('#w-job', el).value ? '&job=' + $('#w-job', el).value : ''));
      if (my !== seq) return;
      const prev = $('#w-prev', el), why = $('#w-why', el);
      if (!t) prev.innerHTML = '<span class="muted">Original layout: project / day / camera_operator / roll</span>';
      else if (j.problems.length) prev.innerHTML = '<span class="muted">No example yet.</span>';
      else prev.innerHTML = esc(j.path || '').split('/').map((seg) => /^no-[a-z_]+$/.test(seg) ? `<span class="miss">${seg}</span>` : seg).join('<span class="muted"> / </span>') + '<span class="muted"> / (the card\'s own folders)</span>';
      why.innerHTML = j.problems.map((p) => `<div class="note bad">${esc(p)}</div>`).join('') + (j.missing || []).map((m) => `<div class="note">${esc(m)}: this folder name becomes no-${esc(m.match(/^\{(\w+)\}/)[1])}.</div>`).join('');
      $('#w-tok', el).innerHTML = ['job', 'clip'].map((g) => `<div class="muted small" style="margin:8px 0 4px">${GROUPS[g]}</div><div class="tokgrid">${j.tokens.filter((x) => x.group === g).map((x) => {
        const part = g === 'clip' ? (x.have == null ? '' : x.varies ? 'clips disagree' : `${x.have} of ${x.of} clips have it`) : '';
        return `<button type="button" class="tokb ${g === 'clip' && !x.example ? 'warnb' : ''}" data-ins="{${x.token}}" title="${esc(x.label)}"><b>{${x.token}}</b><small>${esc(x.example || (g === 'clip' ? 'no shared value' : '-'))}${part ? ' · ' + esc(part) : ''}</small></button>`; }).join('')}</div>`).join('');
      el._ok = !j.problems.length;
      $$('.pcard', el).forEach((x) => x.setAttribute('aria-pressed', String(x.dataset.tpl === tpl.value.trim())));
    }
    async function examples() {
      const job = $('#w-job', el).value;
      for (const x of $$('[data-pex]', el)) { try { const j = await api('/wildcards/preview?template=' + encodeURIComponent(x.dataset.pex) + (job ? '&job=' + job : '')); x.textContent = j.problems.length ? '' : 'e.g. ' + (j.path || ''); } catch (e) { x.textContent = ''; } }
    }
    const deb = debounce(() => preview().catch((e) => KIT.say(msg, e.message, 'bad')), 160);
    tpl.addEventListener('input', deb); $('#w-job', el).addEventListener('change', () => { deb(); examples(); });
    el.addEventListener('click', async (e) => {
      const b = e.target.closest('button'); if (!b) return;
      if (b.dataset.ins != null) { const a = tpl.selectionStart == null ? tpl.value.length : tpl.selectionStart, z = tpl.selectionEnd == null ? a : tpl.selectionEnd; tpl.value = tpl.value.slice(0, a) + b.dataset.ins + tpl.value.slice(z); tpl.focus(); const c = a + b.dataset.ins.length; tpl.setSelectionRange(c, c); deb(); }
      else if (b.dataset.tpl != null) { tpl.value = b.dataset.tpl; deb(); }
      else if (b.id === 'w-close') dlg.close();
      else if (b.id === 'w-save') {
        const t = tpl.value.trim(), old = (S.st.settings || {}).dest_template || '';
        try { await api('/settings', { dest_template: t }); await poll(); KIT.say(msg, t ? 'Saved. The next card uses this template.' : 'Saved. Cards use the original layout.', 'ok');
          KIT.undo('Destination folders changed.', async () => { await api('/settings', { dest_template: old }); await poll(); if (S.view === 'project' || S.view === 'setup') show(S.view); }); if (S.view === 'project' || S.view === 'setup') show(S.view); }
        catch (er) { KIT.say(msg, er.message, 'bad'); }
      }
    });
    await preview(); examples();
  }

  function foldersHtml(fo, cur) {
    if (!cur) return '';
    const s = (S.st && S.st.settings) || {}, ro = S.ro ? 'disabled' : '';
    return fo ? DITFolders.sectionHtml(fo, cur.id) : `<h2 class="sec">Destination folders</h2><div class="panel"><div class="row"><div class="grow"><b>Template</b> <span class="mono" id="r-tpl">${esc(s.dest_template || '') || '<span class="muted">original layout</span>'}</span>
      <div class="muted small">Where each card is filed on the backup drives. Pick pieces and see the real path before you save.</div></div><button class="btn pri" id="r-wiz" ${ro}>Change destination folders...</button></div></div>`;
  }

  function bindFolders(root) {
    const wiz = $('#r-wiz', root || document);
    if (wiz) wiz.addEventListener('click', () => wizard().catch((e) => toast(e.message, 5000)));
  }

  async function panels() {
    const s = S.st.settings || {}, ro = S.ro ? 'disabled' : '', cur = S.st.project;
    const det = cur ? await api('/project/' + cur.id).catch(() => null) : null;
    const byRole = s.reserve_gb_by_role || {}, def = s.reserve_gb;
    const roles = (det ? det.drives : []).filter((d) => d.role === 'A' || d.role === 'B');
    const free = (name) => { const c = (S.st.cards || []).find((x) => x.type === 'drive' && x.name === name); return c && c.free != null ? c.free : null; };
    const host = document.createElement('div'); host.id = 'rules-host';
    host.innerHTML = `<h2 class="sec">Offload guard rails</h2><div class="panel"><div id="r-msg" class="note" hidden role="status"></div><div class="rules-grid">
        <div class="rule"><h4>Free space to keep</h4><p>A copy must leave at least this much free on each backup drive ("Free after copy"). Below it that copy is not made: the job says so and shows ONE COPY ONLY, instead of filling the drive.</p>
          <div class="row"><label class="f">All drives (GB)<input id="r-res" size="6" inputmode="decimal" value="${esc(def)}" ${ro}></label>
          ${['A', 'B'].map((r) => { const d = roles.find((x) => x.role === r), f = d ? free(d.name) : null; return `<label class="f">Copy ${r}${d ? ' · ' + esc(d.name) : ''} (GB)<input data-rr="${r}" size="6" inputmode="decimal" placeholder="${esc(def)}" value="${byRole[r] == null ? '' : esc(byRole[r])}" ${ro}></label>${f != null ? `<span class="muted small">${fb(f)} free now</span>` : ''}`; }).join('')}</div>
          <div class="row"><button class="btn pri" id="r-save-res" ${ro}>Save</button><span class="muted small">Empty box = the "All drives" value.</span></div></div>
        <div class="rule"><label class="swt"><input type="checkbox" id="r-dup" ${s.allow_duplicates ? 'checked' : ''} ${ro}><span><h4>Copy files that were offloaded before</h4><p>On: a card offloaded twice is copied twice (the old behavior). Off: files already verified from the same card (name, size, time) are not copied again.</p></span></label></div>
        <div class="rule"><label class="swt"><input type="checkbox" id="r-part" ${s.allow_partial ? 'checked' : ''} ${ro}><span><h4>Continue a partly offloaded card</h4><p>On: a card where some files went earlier carries on with only the new ones. Off: the job is blocked and tells you, so nothing is half-filed.</p></span></label></div></div>
        <div class="rule"><h4>Checksum type</h4><p>The fingerprint written for every file and recorded in the ASC MHL. xxHash is the fastest. Choose MD5 or SHA-1 when a studio or streamer asks for it in their delivery spec. It applies to the next card; a card already copying keeps its type.</p>
          <div class="row"><label class="f">Type<select id="r-algo" ${ro}>${[['xxh64', 'xxHash64 (fast, the default)'], ['xxh128', 'xxHash128'], ['md5', 'MD5'], ['sha1', 'SHA-1']].map(([v, l]) => `<option value="${v}" ${(s.algo || 'xxh64') === v ? 'selected' : ''}>${l}</option>`).join('')}</select></label></div></div>
        <div class="muted small" style="margin-top:8px">If both copies verify but the ASC MHL fails, the job shows <b>MHL error</b> with a Retry button on the Offload screen. Only the MHL is redone.</div></div>
      <h2 class="sec">Group keys</h2><div class="panel"><div id="k-msg" class="note" hidden role="status"></div><div class="rule"><label class="swt"><input type="checkbox" id="k-rot" ${s.group_rotate ? 'checked' : ''} ${ro}><span><h4>Rotate group keys</h4><p>Off (the default): nothing rotates and keys never expire; they stay valid until a machine is revoked. On: the machine that made the group makes a new key on a schedule and the others take it over by themselves.</p></span></label>
        <div class="row"><label class="f">Every (days)<input id="k-days" size="4" inputmode="numeric" value="${esc(s.group_rotate_days == null ? 30 : s.group_rotate_days)}" ${ro}></label><button class="btn" id="k-save" ${ro}>Save days</button></div></div></div>
      <h2 class="sec">Slates</h2><div class="panel"><div id="sl-msg" class="note" hidden role="status"></div><div class="rule"><label class="swt"><input type="checkbox" id="sl-on" ${s.read_slates === false ? '' : 'checked'} ${ro}><span><h4>Read slates</h4><p>On (the default): after a clip is copied and verified, the first and last 10 seconds are searched for a clapperboard, in the background, and the scene, shot and take on it fill the Clips fields that are still empty (marked "from slate"). Nothing you typed is ever changed. Off: nothing is read.</p></span></label></div>
        ${window.DITSlateAI ? DITSlateAI.html(s, S.ro) : ''}
        ${'slate_agent_fill' in s ? `<div class="rule">${window.DITReady ? DITReady.need('agents') : ''}<label class="swt"><input type="checkbox" id="sl-agent" ${s.slate_agent_fill === false ? '' : 'checked'} ${ro}><span><h4>Agents can fill unreadable slates</h4><p>On: when a slate cannot be read, a connected agent may fill scene, shot and take, or suggest them for you to accept. Off: you type them.</p></span></label></div>` : ''}</div>`;
    const old = $('#rules-host'); if (old) old.remove();          // two Setup paints can overlap (a reload plus a click): the later one replaces the earlier, never doubles it
    $('#main').appendChild(host);
    if (window.DITSlateAI) DITSlateAI.bind($('#sl-ai'));
    if (window.DITReady) DITReady.load().then(() => { if (S.view !== 'setup') return; const n = $('#sl-ai'); if (n && window.DITSlateAI && !n.contains(document.activeElement)) { n.outerHTML = DITSlateAI.html(S.st.settings, S.ro); DITSlateAI.bind($('#sl-ai')); } const pn = $('.rdy-panel'); if (pn) pn.innerHTML = DITReady.panelBody(); });   // the picture of this Mac is refreshed behind the page, never waited for
    const msg = $('#r-msg');
    const save = async (patch, ok, undoPatch) => { try { await api('/settings', patch); await poll(); KIT.say(msg, ok, 'ok'); if (undoPatch) KIT.undo(ok.replace(/\.$/, '') + '.', async () => { await api('/settings', undoPatch); await poll(); show('setup'); }); } catch (e) { KIT.say(msg, e.message, 'bad'); show('setup'); } };
    if ($('#r-wiz')) $('#r-wiz').addEventListener('click', () => wizard().catch((e) => KIT.say(msg, e.message, 'bad')));
    $('#r-dup').addEventListener('change', (e) => save({ allow_duplicates: e.target.checked }, e.target.checked ? 'Files offloaded before are copied again.' : 'Files already offloaded from the same card are skipped.', { allow_duplicates: !e.target.checked }));
    $('#r-algo').addEventListener('change', (e) => save({ algo: e.target.value }, 'Checksum type for the next card: ' + e.target.selectedOptions[0].textContent + '.', { algo: s.algo || 'xxh64' }));
    $('#r-part').addEventListener('change', (e) => save({ allow_partial: e.target.checked }, e.target.checked ? 'A partly offloaded card continues with the new files.' : 'A partly offloaded card is blocked.', { allow_partial: !e.target.checked }));
    const ksay = (t, k) => KIT.say($('#k-msg'), t, k);
    $('#k-rot').addEventListener('change', async (e) => { const on = e.target.checked, days = $('#k-days').value; try { await api('/settings', { group_rotate: on }); await poll(); ksay(on ? 'Group keys will rotate every ' + days + ' days.' : 'Group keys do not rotate and never expire.', 'ok'); } catch (er) { e.target.checked = !e.target.checked; ksay(er.message, 'bad'); } });
    $('#sl-on').addEventListener('change', async (e) => { try { await api('/settings', { read_slates: e.target.checked }); await poll(); KIT.say($('#sl-msg'), e.target.checked ? 'Slates are read after each offload.' : 'Slates are not read.', 'ok'); } catch (er) { e.target.checked = !e.target.checked; KIT.say($('#sl-msg'), er.message, 'bad'); } });
    const sa = $('#sl-agent');
    if (sa) sa.addEventListener('change', async (e) => { const on = e.target.checked; try { await api('/settings', { slate_agent_fill: on }); await poll(); KIT.say($('#sl-msg'), on ? 'Agents can fill unreadable slates.' : 'Agents do not fill slates. Unreadable slates wait for you to type them.', 'ok'); KIT.undo(on ? 'Agents can now fill unreadable slates.' : 'Agent slate filling is off.', async () => { await api('/settings', { slate_agent_fill: !on }); await poll(); show('setup'); }); } catch (er) { e.target.checked = !on; KIT.say($('#sl-msg'), er.message, 'bad'); } });
    $('#k-save').addEventListener('click', async () => { const d = +$('#k-days').value.trim(), rotOn = $('#k-rot').checked; if (!Number.isInteger(d) || d < 1 || d > 365) return ksay('Enter a whole number of days, 1 to 365.', 'bad'); try { await api('/settings', { group_rotate_days: d }); await poll(); ksay('Saved: every ' + d + ' days' + (rotOn ? '.' : ' (rotation is off).'), 'ok'); } catch (er) { ksay(er.message, 'bad'); } });
    $('#r-save-res').addEventListener('click', () => {
      const n = (x) => String(x).trim().replace(',', '.'), g = +n($('#r-res').value); if (!(g >= 0) || n($('#r-res').value) === '') return KIT.say(msg, 'Enter the free space to keep as a number of GB, 0 or more.', 'bad');
      const by = {}; for (const i of $$('[data-rr]')) { const v = n(i.value); if (v === '') continue; if (!(+v >= 0)) return KIT.say(msg, 'Copy ' + i.dataset.rr + ': enter a number of GB, 0 or more.', 'bad'); by[i.dataset.rr] = +v; }
      const keepOther = Object.fromEntries(Object.entries(byRole).filter(([r]) => !['A', 'B'].includes(r)));
      save({ reserve_gb: g, reserve_gb_by_role: { ...keepOther, ...by } }, `Saved: keep ${g} GB free${Object.keys(by).length ? ', ' + Object.entries(by).map(([r, v]) => 'Copy ' + r + ' ' + v + ' GB').join(', ') : ''}.`, { reserve_gb: def, reserve_gb_by_role: byRole });
    });
  }
  window.DITRules = { wizard, foldersHtml, bindFolders };
  if (typeof VIEWS !== 'undefined') { const s0 = VIEWS.setup; VIEWS.setup = async () => { await s0(); await panels().catch((e) => { const n = document.createElement('div'); n.className = 'note'; n.textContent = e.message; $('#main').appendChild(n); }); }; }
})();
