'use strict';
/* UNINSTALL: a card at the end of Setup, this Mac's own window only (a phone sees it disabled: "Change this on the Mac").
   Routes: POST /api/uninstall/plan -> {removes[], stays[], also_option, possible, why_not}; POST /api/uninstall {confirm:true, data:"keep"|"bin", confirm_data:true when bin}.
   Flow: "Show what will happen" (the plan in words) -> a confirm with Cancel focused -> "Done. Drag the app to the Bin." "Also move my data to the Bin" is a SEPARATE button with its own
   confirm that says reports and history go with it. Never a terminal command. Every error is the server's own text, escaped. Classic script after app.js and kit.js: uses $, esc, S, api, toast, KIT. */
(() => {
  const LOOP = ['127.0.0.1', 'localhost', '[::1]'].includes(location.hostname);
  let done = false;
  const why = () => (!LOOP ? 'Change this on the Mac' : S.ro ? 'Updating and uninstalling are done on the Mac itself.' : '');
  const ul = (title, a) => (Array.isArray(a) && a.length ? `<h4 class="plh">${esc(title)}</h4><ul class="pll">${a.map((t) => `<li>${esc(t)}</li>`).join('')}</ul>` : '');

  /* a dialog with Cancel first and focused; resolves to the label value of the clicked button (or false) */
  function ask(title, html, yes, danger) {
    return new Promise((res) => {
      let out = false;
      const d = KIT.dialog({ title, html: html + `<div class="row"><button type="button" class="btn" data-un="no">Cancel</button>${yes ? `<button type="button" class="btn ${danger ? 'dng' : 'pri'}" data-un="yes">${esc(yes)}</button>` : ''}</div>`, onclose: () => res(out) });
      const no = $('[data-un=no]', d.el); no.focus(); no.onclick = () => d.close();
      const y = $('[data-un=yes]', d.el); if (y) y.onclick = () => { out = true; d.close(); };
    });
  }
  async function plan() {
    try { return await api('/uninstall/plan', {}); } catch (e) { toast(e.message, 6000); return null; }
  }
  async function finish(data) {
    const body = { confirm: true, data }; if (data === 'bin') body.confirm_data = true;
    try { await api('/uninstall', body); }
    catch (e) { if (e instanceof TypeError) { /* the service already stopped itself: that is the success path */ } else { toast(e.message, 6000); return; } }
    done = true; paint(); toast('Done. Drag the app to the Bin.', 6000);
  }
  async function onPlan() {
    const p = await plan(); if (!p) return;
    const ok = await ask('What Uninstall does', ul('This will', p.removes) + ul('This stays', p.stays) + (p.possible === false ? `<div class="note warn">${esc(p.why_not || 'Uninstall is not possible right now.')}</div>` : ''), p.possible === false ? '' : 'Continue');
    if (!ok) return;
    if (await ask('Uninstall 2T5 DIT+?', '<p>Your data is kept. The background service is stopped and its launch file is put aside.</p><p>Afterwards, drag the app to the Bin.</p>', 'Uninstall')) await finish('keep');
  }
  async function onBin() {
    const p = await plan(); if (!p) return;
    const txt = p.also_option || 'Also move my data to the Bin: the data folder goes to the Bin, and with it every report and the history.';
    if (await ask('Uninstall and move my data to the Bin?', `<p>${esc(txt)}</p><p>You can still bring it back from the Bin until you empty it.</p>`, 'Uninstall and move data to the Bin', true)) await finish('bin');
  }
  function paint() {
    const host = $('#uninstall-card'); if (!host) return;
    if (done) { host.innerHTML = '<h3>Uninstall</h3><p role="status" id="un-done">Done. Drag the app to the Bin.</p><p class="muted small">You can install it again later.</p>'; return; }
    const w = why(), dis = w ? ` disabled title="${esc(w)}"` : '';
    host.innerHTML = `<h3>Uninstall</h3><p class="muted">Stops the background service of 2T5 DIT+ and puts its launch file aside. Your footage, drives and data stay. Nothing is deleted.</p>
      <div class="row"><button type="button" class="btn pri" id="un-plan"${dis}>Show what will happen</button></div>
      <div class="unrow"><h4 class="plh">Also move my data to the Bin</h4><p class="muted small">Optional and separate. The database, reports, thumbnails and history go to the Bin. Your footage does not.</p>
      <div class="row"><button type="button" class="btn" id="un-bin"${dis}>Also move my data to the Bin</button></div></div>`;
    $('#un-plan', host).onclick = onPlan; $('#un-bin', host).onclick = onBin;
  }
  function wrap() {
    if (typeof VIEWS === 'undefined' || !VIEWS.setup) return;
    const s0 = VIEWS.setup;
    VIEWS.setup = async () => {
      await s0();
      const m = $('#main'); if (!m) return;
      let host = $('#uninstall-card'); if (!host) { host = document.createElement('div'); host.className = 'panel'; host.id = 'uninstall-card'; m.append(host); }
      paint();
    };
  }
  wrap();
  window.DITUninstall = { paint };
})();
