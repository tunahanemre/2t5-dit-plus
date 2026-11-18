'use strict';
/* UPDATE: "Update available vX" under the header, a release-notes link and ONE "Update to vX" button, a confirm (Cancel focused) that says what happens,
   the progress lines, and the real failure text. Routes: GET /api/update {enabled,current,tag,url,available,installable}, POST /api/update/install, POST /api/update/dismiss.
   Click only: nothing downloads by itself. The install runs in a separate one-shot job and the service restarts, so after the click the page waits for the new version to answer.
   Classic script, loaded after kit.js: uses $, esc, S, api, toast from app.js and KIT.dialog from kit.js. Everything from the server goes in escaped. */
(() => {
  const STEPS = ['Downloading', 'Checking', 'Installing', 'Restarting'];
  const WAIT_MS = 180000;
  let lastAt = '';
  let U = null, bar = null, target = null, since = 0, timer = null, err = '', stepAt = 0, sig = '';
  const v = (t) => 'v' + String(t == null ? '' : t).replace(/^v/i, '');
  const running = () => !!(S.st && (S.st.cards || []).some((c) => c.state === 'running'));
  const why = () => (S.ro ? 'Updating is done on the Mac itself.' : running() ? 'An offload is running. Update when it finishes.' : U && U.installable === false ? 'This copy is not the installed app, so it cannot update itself.' : '');

  function ensure() {
    if (bar) return true; const h = document.querySelector('header.top'); if (!h) return false;
    bar = document.createElement('div'); bar.className = 'updbar'; bar.id = 'updbar'; bar.setAttribute('role', 'status'); bar.hidden = true; h.after(bar); return true;
  }
  async function load() {
    try { U = await api('/update'); } catch (e) { return; }
    const lr = U && U.last_result;
    if (target && U && String(U.current) === String(target).replace(/^v/i, '')) { toast('Updated to ' + v(target) + '.', 6000); target = null; err = ''; stop(); }
    else if (target && lr && lr.at && lr.at !== lastAt && lr.ok === false) { err = lr.text || 'The update did not finish.'; target = null; stop(); }   /* the server says what happened, in words */
    else if (!target && !err && lr && lr.ok === false && lr.at && seen() !== lr.at) err = lr.text || 'The last update did not finish.';
    render();
  }
  const seen = () => { try { return localStorage.getItem('dit-upd-seen') || ''; } catch (e) { return ''; } };
  const mark = () => { try { if (U && U.last_result && U.last_result.at) localStorage.setItem('dit-upd-seen', U.last_result.at); } catch (e) {} };
  function stop() { if (timer) { clearInterval(timer); timer = null; } }
  function wait() {
    if (timer) return; since = Date.now(); stepAt = 0;
    timer = setInterval(async () => {
      stepAt = Math.min(STEPS.length - 1, Math.floor((Date.now() - since) / 12000));
      await load();
      if (target && Date.now() - since > WAIT_MS) {
        err = 'The update to ' + v(target) + ' did not finish. The previous version is back and running.'; target = null; stop(); render();
      } else if (target) render();
    }, 2000);
  }
  function render() {
    if (!ensure()) return;
    const ok = !!U && U.enabled !== false && U.available === true && !!U.tag, live = ok || !!target || !!err, w = why();
    const s = JSON.stringify([live, U && U.tag, !!target, stepAt, err, w]); if (s === sig) return; sig = s;
    bar.hidden = !live; bar.classList.toggle('bad', !!err && !target); if (!live) { bar.textContent = ''; return; }
    if (target) { bar.innerHTML = `<span class="updmsg">Updating to ${esc(v(target))}: ${esc(STEPS[stepAt])}...</span>`; return; }
    if (err) { bar.innerHTML = `<span class="updmsg" role="alert">${esc(err)}</span><button type="button" class="btn ghost" id="upd-x">Dismiss</button>`; $('#upd-x').onclick = () => { mark(); err = ''; render(); }; return; }
    const link = U.url && /^https:\/\//.test(U.url) ? `<a class="updlink" href="${esc(U.url)}" target="_blank" rel="noopener noreferrer">Release notes</a>` : '';
    bar.innerHTML = `<span class="updmsg">Update available: ${esc(v(U.tag))}</span>${link}<button type="button" class="btn pri" id="upd-go"${w ? ' disabled' : ''}${w ? ` title="${esc(w)}"` : ''}>Update to ${esc(v(U.tag))}</button>`;
    $('#upd-go').onclick = confirmInstall;
  }
  function confirmInstall() {
    const tag = U.tag, sz = +U.size > 0 ? 'Size ' + fb(U.size) + '. ' : '', d = KIT.dialog({ title: 'Update to ' + v(tag) + '?', html:
      `<p>${esc(sz)}Your data is kept.</p><p>2T5 DIT+ checks the download before installing it, keeps the old version aside, and restarts. This takes about a minute.</p><div class="row"><button type="button" class="btn" id="upd-cancel">Cancel</button><button type="button" class="btn pri" id="upd-yes">Update and restart</button></div>` });
    const c = $('#upd-cancel', d.el); c.focus(); c.onclick = () => d.close();
    $('#upd-yes', d.el).onclick = async () => {
      d.close(); err = ''; mark(); lastAt = (U.last_result && U.last_result.at) || ''; target = tag; stepAt = 0; render();
      try { await api('/update/install', {}); wait(); }
      catch (e) { target = null; err = 'The update to ' + v(tag) + ' did not install: ' + (e.message || 'unknown error').replace(/\.+$/, '') + '. The previous version is back and running.'; render(); }
    };
  }
  window.DITUpdate = { reload: load, state: () => U };
  window.addEventListener('load', () => { load(); setInterval(() => { if (!document.hidden && !target) load(); }, 300000); });
  setInterval(() => { if (U) render(); }, 3000);   /* the reason (an offload started or ended, read-only) can change without a new answer */
})();
