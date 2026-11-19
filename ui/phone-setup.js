'use strict';
/* SETUP, PHONE: the Mac's own panel for the iPhone companion. Window only: the server refuses every route here over a network address.
   Switches:  "Allow paired phones to act (Remote actions)"  ·  "Phone on this network (no internet needed)"  ·  "Start over from the phone"  ·  the age after which a stopped job may come off the list.
   Addresses with a QR to scan: the Tailscale address (the icon named "2T5 DIT+") and, with the network switch on, the .local address (the icon named "2T5 DIT+ LAN").
   Pair a phone: a code, XXXX-XXXX, 5 minutes, one use. Paired phones can be forgotten here. Jobs a phone took off the list can be brought back here at any time.
   Below: the controls for BOTH Macs (ui/pctl.js), the same panel the phone shows. Uses $, esc, api, poll, S, KIT, PCtl. */
(() => {
  let timer = 0, code = null;
  const mine = () => api('/phone/macs');
  const addr = (label, a, name) => !a || (!a.url && !a.ip_url) ? '' : `<div class="ps-addr"><div class="ps-qr" role="img" aria-label="QR code for ${esc(label)}">${a.qr_svg || ''}</div><div class="ps-at"><b>${esc(label)}</b><div class="mono">${esc(a.url || a.ip_url)}</div>${a.url && a.ip_url ? `<div class="mono muted small">${esc(a.ip_url)}</div>` : ''}<div class="muted small">On the phone: scan, then Share, Add to Home Screen. The icon is named <b>${esc(name)}</b>.</div></div></div>`;
  async function panel() {
    const main = $('#main'); if (!main || S.view !== 'setup') return;
    const v = await api('/phone/setup'), dis = S.ro ? 'disabled' : '';
    const tog = (k, on, l) => `<label class="chk"><input type="checkbox" data-ps="${k}" ${on ? 'checked' : ''} ${dis}> ${l}</label>`;
    const lan = v.lan;
    const html = `<h2 class="sec" id="ps-title">Phone</h2><div class="panel" id="ps">
      <div class="row" style="flex-direction:column;align-items:flex-start;gap:10px">
        ${tog('remote_actions', v.remote_actions, 'Allow paired phones to act (Remote actions). Off = phones only watch')}
        ${tog('phone_lan', v.phone_lan, 'Phone on this network (no internet needed): the same Wi-Fi or hotspot as this Mac')}
        ${tog('phone_start_over', v.phone_start_over, 'Allow Start over from the phone: abandon a stopped job and copy the card again into a new folder')}
        <label class="chk">A stopped or failed job may be taken off the phone's list after <input type="number" min="1" max="720" step="1" id="ps-hours" value="${esc(v.stale_hours)}" style="width:64px" ${dis}> hours without activity <button type="button" class="btn" id="ps-hours-save" ${dis}>Save</button></label>
      </div>
      <div class="muted small" style="margin-top:8px">A phone is reachable from this Mac's own network or Tailscale only, never from the internet. A phone acts only after it is paired with a code shown here, and only while Remote actions is on. It can never format, erase or delete anything.</div>
      <div class="note" id="ps-msg" hidden></div>
      ${addr('Tailscale (anywhere there is internet)', v.tailnet, v.tailnet.home_screen_name) || '<div class="muted small" style="margin-top:10px">Tailscale is not running on this Mac, so there is no Tailscale address.</div>'}
      ${v.phone_lan ? (lan.listening ? addr('This network (no internet needed)', lan, lan.home_screen_name) : `<div class="note bad" style="margin-top:10px">The network address is on but this Mac is not listening: ${esc(lan.why || '')}</div>`) : ''}
      <div class="row" style="margin-top:14px"><button type="button" class="btn pri" id="ps-pair" ${dis}>Pair a phone</button><span class="muted small">A code is shown for 5 minutes. It works once.</span></div>
      <div id="ps-code" aria-live="polite"></div>
      <h3 class="pc-sub">Paired phones</h3>
      ${v.devices.filter((d) => !d.revoked).length ? `<table><tr><th>Phone</th><th>Paired</th><th>Last seen</th><th>Icon</th><th></th></tr>${v.devices.filter((d) => !d.revoked).map((d) => `<tr><td>${esc(d.name)}</td><td>${esc(d.created)}</td><td>${esc(d.last_seen || '')}</td><td>${d.kind === 'lan' ? 'DIT+ LAN' : 'DIT+'}</td><td><button type="button" class="btn" data-ps-forget="${esc(d.id)}" ${dis}>Forget</button></td></tr>`).join('')}</table>` : '<div class="muted small">No phone is paired.</div>'}
      <h3 class="pc-sub">Jobs removed from the list</h3>
      ${v.hidden_jobs.length ? `<table><tr><th>Card</th><th>State</th><th>Removed</th><th>From</th><th></th></tr>${v.hidden_jobs.map((j) => `<tr><td>${esc(j.card_label || j.source_name || 'Job ' + j.job_id)}</td><td>${esc(j.state || '')}</td><td>${esc(j.at)}</td><td>${esc(j.device || j.via || '')}</td><td><button type="button" class="btn" data-ps-back="${esc(j.job_id)}" ${dis}>Bring back</button></td></tr>`).join('')}</table>` : '<div class="muted small">None. A removed job stays in the database, the audit log and the reports.</div>'}
    </div>
    <h2 class="sec">Control both Macs</h2><div class="muted small" style="margin-bottom:6px">Start, stop, restart, remove from the list and eject, on this Mac or on the other Mac of the group. The action runs on the Mac where the card is plugged in, after that Mac checks it is safe.</div><div id="pctl-desk"></div>`;
    const wrap = document.createElement('div'); wrap.id = 'ps-wrap'; wrap.innerHTML = html;
    const prev = $('#ps-wrap'); if (prev) prev.remove();
    main.appendChild(wrap);
    wire(v);
    if (typeof PCtl !== 'undefined') PCtl.mount($('#pctl-desk'), { get: (p) => api(p), act: (slot, verb, args) => api('/mac/' + slot + '/act', Object.assign({ verb }, args)), can: () => (S.ro ? { ok: false, why: 'This page is read-only.' } : { ok: true, why: '' }), say: (t) => KIT.say($('#ps-msg'), t, 'ok') });
  }
  function say(t, k) { KIT.say($('#ps-msg'), t, k); }
  /* the pairing code on screen: drawn from `code` (kept across redraws of the page), counted down from its own deadline */
  function drawCode() {
    const host = $('#ps-code'); if (!host) { clearInterval(timer); return; }
    const left = code ? Math.max(0, Math.round((code.until - Date.now()) / 1000)) : 0;
    if (!code || code.cancelled) { host.innerHTML = ''; return; }
    host.innerHTML = left > 0 ? `<div class="ps-code"><div class="ps-big mono" aria-label="Pairing code ${esc(code.code.split('').join(' '))}">${esc(code.code)}</div><div class="muted small">Type this on the phone (More, Pair this phone). Valid ${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}, works once.</div><button type="button" class="btn" id="ps-cancel">Cancel</button></div>` : '<div class="muted small">The code expired.</div>';
    const c = $('#ps-cancel'); if (c) c.addEventListener('click', async () => { clearInterval(timer); code.cancelled = true; try { await api('/phone/pair/cancel', {}); } catch (e) { /* the code runs out by itself */ } drawCode(); });
    if (left <= 0) clearInterval(timer);
  }
  function startClock() { clearInterval(timer); drawCode(); timer = setInterval(drawCode, 1000); }
  function wire(v) {
    $$('[data-ps]').forEach((i) => i.addEventListener('change', async () => {
      try { await api('/settings', { [i.dataset.ps]: i.checked }); await poll(); say('Saved.', 'ok'); setTimeout(() => panel().catch(() => {}), 400); } catch (e) { i.checked = !i.checked; say(e.message, 'bad'); }
    }));
    $('#ps-hours-save').addEventListener('click', async () => { const h = +$('#ps-hours').value; try { await api('/settings', { phone_stale_hours: h }); say('Saved: a job can come off the phone list after ' + h + ' hours without activity.', 'ok'); } catch (e) { say(e.message, 'bad'); } });
    $('#ps-pair').addEventListener('click', async () => {
      try { code = await api('/phone/pair/start', {}); code.until = Date.now() + code.expires_in_s * 1000; startClock(); } catch (e) { say(e.message, 'bad'); }
    });
    if (code && code.until > Date.now()) startClock();                              /* the page redraws itself when the state changes: the code on screen survives it */
    $$('[data-ps-forget]').forEach((b) => b.addEventListener('click', async () => { try { await api('/phone/device/revoke', { id: b.dataset.psForget }); say('Forgotten.', 'ok'); panel().catch(() => {}); } catch (e) { say(e.message, 'bad'); } }));
    $$('[data-ps-back]').forEach((b) => b.addEventListener('click', async () => { try { const m = await mine(); await api('/mac/' + m.this + '/act', { verb: 'undismiss', job: +b.dataset.psBack }); say('Brought back.', 'ok'); panel().catch(() => {}); } catch (e) { say(e.message, 'bad'); } }));
  }
  if (typeof VIEWS !== 'undefined' && VIEWS.setup) { const s0 = VIEWS.setup; VIEWS.setup = async () => { await s0(); await panel().catch((e) => { const n = document.createElement('div'); n.className = 'note'; n.textContent = 'Phone: ' + e.message; $('#main').appendChild(n); }); }; }
})();
