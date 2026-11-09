'use strict';
/* THE MACS IN THIS TEAM (fix/rel-icons).
   The header shows ONE small computer icon per Mac, drawn from a LIST (L.macs of /api/node/link), never from fixed slots: a third or fourth Mac is one more entry.
   State is color AND shape, in the owner's words (green / red):
     this Mac     neutral, a filled screen and a bar under it (the list always starts with this Mac)
     connected    green, a check mark on the screen          ("Catching up" stays green, with a note)
     away/paused  red, a cross on the screen                 (two texts: "Not reachable from this Mac" / "Different version, sync paused")
   Hover or keyboard focus opens the app's own tooltip (#mac-tip, role=tooltip; it stays open while the pointer is on it; Esc or opening the popup closes it).
   On touch a tap goes straight to the popup. A click opens an in-page dialog (KIT.dialog) with the details of that Mac (GET /api/node/mac, loopback only).
   Peer names are untrusted text: they reach the page only through textContent and setAttribute, never as HTML.
   The popup draws ALL its rows at once ("…" while loading) and updates them in place, so it never jumps. Rename is inline (Enter saves, Esc cancels, empty = Computer Name).
   Uses $, $$, api, toast (app.js), KIT (kit.js), DITFieldRow (fieldrow.js). The only writer of the header icons is render(). */
(() => {
  const host = document.getElementById('stat');
  if (!host) return;
  const SHAPE = {
    self: '<rect x="3" y="2" width="18" height="12" fill="currentColor" fill-opacity=".28"/><path d="M1 18h22"/>',
    ok: '<rect x="3" y="2" width="18" height="12"/><path d="M1 18h22M7.5 8.2l3 3 6-6"/>',
    bad: '<rect x="3" y="2" width="18" height="12"/><path d="M1 18h22M8.5 5l7 6M15.5 5l-7 6"/>',
    neutral: '<rect x="3" y="2" width="18" height="12"/><path d="M1 18h22"/>',
  };
  const svg = (k) => '<svg class="mx-svg" viewBox="0 0 24 20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + SHAPE[k] + '</svg>';
  const mk = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };
  let tip = document.getElementById('mac-tip');
  if (!tip) { tip = mk('div', 'mac-tip'); tip.id = 'mac-tip'; tip.setAttribute('role', 'tooltip'); tip.hidden = true; document.body.appendChild(tip); }
  let items = [], hideT = 0;
  const fmtTime = (sec) => {
    if (!sec) return '';
    const d = new Date(sec * 1000), t = d.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });
    return d.toDateString() === new Date().toDateString() ? t : d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' }) + ', ' + t;
  };
  /* the text of a Mac as lines: name, state (+ last seen), computer name when it was renamed */
  function lines(m) {
    if (m.legacy) return [m.name];
    const out = [m.name];
    if (m.self) out.push('This Mac');
    else if (m.state === 'connected') out.push(m.note ? 'Connected. ' + m.note : 'Connected');
    else out.push((m.cause || 'Away') + (m.last_seen ? '. Last seen ' + fmtTime(m.last_seen) : ''));
    if (m.computer_name && m.computer_name !== m.name) out.push('Computer name: ' + m.computer_name);
    return out;
  }
  const kind = (m) => (m.legacy ? m.cls : m.self ? 'self' : m.state === 'connected' ? 'ok' : 'bad');

  /* ---------- header icons ---------- */
  function render(L, info) {
    const macs = L && L.role === 'node' && Array.isArray(L.macs) && L.macs.length ? L.macs : null;
    const list = macs || [{ id: 'legacy', legacy: true, name: info.label, cls: info.state === 'both' ? 'ok' : info.state === 'away' || info.state === 'paused' ? 'bad' : 'neutral' }];
    items = list;
    const have = new Map($$('button[data-mac]', host).map((b) => [b.dataset.mac, b]));
    const seen = new Set();
    list.forEach((m, i) => {
      const id = String(m.id == null ? 'mac' + i : m.id); seen.add(id);
      let b = have.get(id);
      if (!b) { b = mk('button', ''); b.type = 'button'; b.dataset.mac = id; b.setAttribute('aria-haspopup', m.legacy ? 'true' : 'dialog'); }
      const k = kind(m);
      if (b.dataset.cls !== k) { b.dataset.cls = k; b.className = 'mac-ic ' + k; b.innerHTML = svg(k); }
      const ls = lines(m), lab = ls.join('. ');
      if (b.getAttribute('aria-label') !== lab) b.setAttribute('aria-label', lab);
      b._lines = ls;
      if (host.children[i] !== b) host.insertBefore(b, host.children[i] || null);
      if (tip.dataset.for === id && !tip.hidden) fillTip(b);
    });
    have.forEach((b, id) => { if (!seen.has(id)) b.remove(); });
    host.dataset.count = String(list.length);
  }

  /* ---------- the app's own tooltip ---------- */
  function fillTip(b) {
    tip.textContent = '';
    (b._lines || []).forEach((t, i) => tip.appendChild(mk('span', i === 0 ? 'mt-n' : 'mt-s', t)));
    tip.dataset.for = b.dataset.mac;
  }
  function showTip(b) {
    clearTimeout(hideT); fillTip(b); tip.hidden = false;
    const r = b.getBoundingClientRect(), w = tip.offsetWidth;
    tip.style.top = (r.bottom + 4) + 'px';
    tip.style.left = Math.max(8, Math.min(innerWidth - w - 8, r.left + r.width / 2 - w / 2)) + 'px';
  }
  const hideNow = () => { clearTimeout(hideT); tip.hidden = true; tip.dataset.for = ''; };
  const hideSoon = () => { clearTimeout(hideT); hideT = setTimeout(hideNow, 160); };       /* a short grace period: the pointer can travel onto the tip, which then stays */
  host.addEventListener('pointerover', (e) => { const b = e.target.closest && e.target.closest('button[data-mac]'); if (b && e.pointerType !== 'touch') showTip(b); });
  host.addEventListener('pointerout', (e) => { if (e.target.closest && e.target.closest('button[data-mac]') && e.pointerType !== 'touch') hideSoon(); });
  tip.addEventListener('pointerenter', () => clearTimeout(hideT));
  tip.addEventListener('pointerleave', hideSoon);
  host.addEventListener('focusin', (e) => { const b = e.target.closest('button[data-mac]'); if (b && b.matches(':focus-visible')) showTip(b); });
  host.addEventListener('focusout', hideNow);
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !tip.hidden) hideNow(); }, true);
  addEventListener('scroll', hideNow, true);
  addEventListener('resize', hideNow);

  /* ---------- the popup ---------- */
  const RELAY = { fra: 'Frankfurt', nyc: 'New York', sfo: 'San Francisco', lhr: 'London', ams: 'Amsterdam', par: 'Paris', mad: 'Madrid', waw: 'Warsaw', sin: 'Singapore', tok: 'Tokyo', syd: 'Sydney', sao: 'Sao Paulo', dfw: 'Dallas', sea: 'Seattle', lax: 'Los Angeles', mia: 'Miami', ord: 'Chicago', den: 'Denver', hkg: 'Hong Kong', blr: 'Bangalore', dbi: 'Dubai', jnb: 'Johannesburg', nai: 'Nairobi', tor: 'Toronto', hnl: 'Honolulu', syd2: 'Sydney' };
  const SYNC_TXT = { synced: 'Up to date', catching_up: 'Catching up', starting: 'Looking for the Mac', not_syncing: 'Not syncing' };
  const DASH = '—', LOADING = '…';
  /* the rows, in the agreed order. key = where a value goes; copy = a Copy button for that row's text */
  const ROWS = [
    [null, [['st', 'Status'], ['nm', 'Name']]],
    ['Sync', [['wait', 'Changes waiting'], ['last', 'Last sync']]],
    ['Connection', [['path', 'Path'], ['lat', 'Latency'], ['ip4', 'IP address', 1], ['ip6', 'IPv6 address', 1]]],
    ['Tailscale device', [['dn', 'Name', 1], ['os', 'OS'], ['seen', 'Last seen']]],
    [null, [['dit', 'DIT+']]],
  ];
  let dlgOpen = null;
  function build() {
    const wrap = mk('div', 'mx-wrap'), sc = mk('div', 'mx-scroll'), dl = mk('dl', 'mx-dl'), cells = {};
    ROWS.forEach(([h, rows]) => {
      if (h) dl.appendChild(mk('h3', 'mx-h', h));
      rows.forEach(([key, label, copy]) => {
        const r = mk('div', 'mx-r' + (key === 'st' || key === 'path' || key === 'dit' ? ' mx-2' : '')), dt = mk('dt', '', label), dd = mk('dd'), v = mk('span', 'mx-v', LOADING);
        dd.appendChild(v); cells[key] = v;
        if (copy) { const c = mk('button', 'btn mx-copy', 'Copy'); c.type = 'button'; c.disabled = true; c.dataset.mxCopy = key; c.setAttribute('aria-label', 'Copy ' + label.toLowerCase()); dd.appendChild(c); cells[key + '_c'] = c; }
        if (key === 'nm') { const b = mk('button', 'btn mx-ren', 'Rename'); b.type = 'button'; b.dataset.mxRename = '1'; b.hidden = true; dd.appendChild(b); cells.ren = b; }
        r.append(dt, dd); dl.appendChild(r);
      });
    });
    sc.appendChild(dl);
    const foot = mk('div', 'dlg-foot mx-foot'), close = mk('button', 'btn', 'Close'), err = mk('p', 'mx-err'); close.type = 'button'; close.dataset.mxClose = '1'; err.setAttribute('role', 'alert'); cells.err = err; foot.append(err, close);
    wrap.append(sc, foot);
    return { wrap, cells };
  }
  /* set one cell in place; an empty value is a dash, never a gap */
  const put = (c, v, dim) => { if (!c) return; const t = v == null || v === '' ? DASH : String(v); if (c.textContent !== t) c.textContent = t; if (c.title !== t) c.title = t; c.classList.toggle('muted', !!dim || t === DASH); };
  function fillAll(U, d, state) {
    const m = d.mac, ts = d.tailscale || {}, dev = ts.device, dit = d.dit || {}, sy = d.sync, c = U.cells;
    /* ONE status line, with the cause in plain words when something is wrong */
    put(c.st, m.self ? 'This Mac' + (state.pending ? '. Not synced to ' + state.pending + ' yet' : '')
      : m.state === 'connected' ? 'Connected' + (m.note ? '. ' + m.note : '')
        : (m.state === 'away' ? 'Away. ' : 'Paused. ') + (m.cause || '') + (m.state === 'away' && m.last_seen ? '. Last seen ' + fmtTime(m.last_seen) : ''));
    c.st.dataset.state = m.self ? 'self' : m.state;
    if (!state.editing) { put(c.nm, m.name); c.ren.hidden = !m.self; }
    put(c.wait, m.self ? '' : sy && sy.rows_waiting != null ? sy.rows_waiting + ' changes' + (sy.files_waiting ? ', ' + sy.files_waiting + ' files' : '') : '');
    put(c.last, m.self ? '' : sy && sy.last_sync ? fmtTime(sy.last_sync) : 'Not yet');
    /* Path says what is wrong when Tailscale is missing, signed out or does not see that Mac (the plain sentence from the server) */
    put(c.path, ts.state !== 'running' ? ts.message || 'Tailscale is not available' : !dev ? ts.message || 'Not seen on the Tailscale network'
      : !dev.online ? 'Offline on the Tailscale network' : dev.direct ? 'Direct' : dev.relay ? 'Through a relay (' + (RELAY[String(dev.relay).toLowerCase()] || String(dev.relay).toUpperCase()) + '): slower' : 'Not connected yet');
    put(c.lat, m.self ? '' : m.state !== 'away' && m.rtt_ms != null ? 'Round trip: ' + m.rtt_ms + ' ms' : '');      /* the timed status call sync already makes; away or this Mac: a dash */
    put(c.ip4, dev && dev.ipv4); put(c.ip6, dev && dev.ipv6);
    put(c.dn, dev && (dev.dns || dev.host)); put(c.os, dev && dev.os);
    put(c.seen, dev ? (dev.online ? 'Online now' : dev.last_seen ? fmtTime(dev.last_seen) : 'Not seen') : '');
    put(c.dit, dit.port != null || dit.version ? 'Port ' + (dit.port != null ? dit.port : DASH) + '  ·  Version ' + (dit.version || DASH) + '  ·  Sync version ' + (dit.sync_version != null ? dit.sync_version : DASH) : '');
    c.ip6.classList.add('mx-ip6');
    U.vals = { ip4: dev && dev.ipv4, ip6: dev && dev.ipv6, dn: dev && (dev.dns || dev.host) };
    ['ip4', 'ip6', 'dn'].forEach((k) => { c[k + '_c'].disabled = !U.vals[k]; });
  }
  async function open(id) {
    if (dlgOpen) return;
    const m0 = items.find((m) => String(m.id) === String(id)) || {};
    const U = build(), state = { editing: false, pending: '' };
    let data = null, timer = 0, closed = false;
    const d = KIT.dialog({ title: m0.name || 'Mac', html: '', wide: false,
      onesc: () => { if (state.editing) { cancelEdit(); return true; } return false; },
      onclose: () => { closed = true; clearInterval(timer); dlgOpen = null; const b = $$('button[data-mac]', host).find((x) => x.dataset.mac === String(id)); if (b) b.focus(); } });
    dlgOpen = d; d.el.classList.add('mx'); d.body.appendChild(U.wrap);
    const title = $('h2', d.el);
    const load = async () => {
      try {
        data = await api('/node/mac?id=' + encodeURIComponent(m0.self ? 'self' : id));
        state.pending = (data.mac.pending_for || []).join(', ');
        fillAll(U, data, state); if (title) title.textContent = data.mac.name;
      U.cells.err.textContent = ''; } catch (e) { U.cells.err.textContent = e.message; }
    };
    function startEdit() {
      state.editing = true; const dd = U.cells.nm.parentNode; U.cells.nm.hidden = true; U.cells.ren.hidden = true;
      const inp = mk('input', 'mx-in'); inp.type = 'text'; inp.maxLength = 32; inp.spellcheck = false; inp.autocomplete = 'off'; inp.setAttribute('aria-label', 'Name of this Mac');
      inp.value = data && data.mac.custom ? data.mac.name : ''; inp.placeholder = (data && data.mac.computer_name) || '';
      const sv = mk('button', 'btn pri', 'Save'), cn = mk('button', 'btn', 'Cancel'); sv.type = cn.type = 'button'; sv.dataset.mxSave = '1'; cn.dataset.mxCancel = '1';
      const box = mk('span', 'mx-editbox'); box.append(inp, sv, cn); dd.insertBefore(box, U.cells.nm); U.box = box; inp.focus(); inp.select();
    }
    function cancelEdit() { state.editing = false; if (U.box) { U.box.remove(); U.box = null; } U.cells.nm.hidden = false; U.cells.ren.hidden = !(data && data.mac.self); const r = U.cells.ren; if (!r.hidden) r.focus(); }
    async function save() {
      const inp = $('.mx-in', U.box), v = inp.value.trim().replace(/\s+/g, ' ');
      try { await api('/node/name', { name: v }); toast('Saved'); state.editing = false; U.box.remove(); U.box = null; U.cells.nm.hidden = false; await load(); if (window.__linkRefresh) window.__linkRefresh(); U.cells.ren.focus(); }
      catch (e) { U.cells.err.textContent = e.message; inp.focus(); }
    }
    d.el.addEventListener('click', async (e) => {
      const b = e.target.closest('button'); if (!b) return;
      if (b.dataset.mxClose) return d.close();
      if (b.dataset.mxRename) return startEdit();
      if (b.dataset.mxCancel) return cancelEdit();
      if (b.dataset.mxSave) return save();
      if (b.dataset.mxCopy) {
        const v = U.vals && U.vals[b.dataset.mxCopy]; if (!v) return;
        try { await navigator.clipboard.writeText(v); } catch (er) { const t = document.createElement('textarea'); t.value = v; document.body.appendChild(t); t.select(); try { document.execCommand('copy'); } catch (e2) { /* nothing */ } t.remove(); }
        b.textContent = 'Copied'; setTimeout(() => { if (b.isConnected) b.textContent = 'Copy'; }, 1500);
      }
    });
    d.el.addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target.classList && e.target.classList.contains('mx-in')) { e.preventDefault(); save(); } });
    await load();
    if (closed) return d;                                          /* closed while the first answer was on its way: no poll, no focus on a removed button */
    timer = setInterval(() => { if (!document.hidden && !state.editing) load(); }, 5000);          /* values change in place; nothing is rebuilt */
    const f = $('[data-mx-close]', d.el); if (f) f.focus();
    return d;
  }
  /* app.js asks first on every click inside #stat: true = handled here (the old status panel stays for the legacy roles) */
  function click(b) {
    const ic = b.closest && b.closest('button[data-mac]'); if (!ic || ic.dataset.mac === 'legacy') return false;
    hideNow(); open(ic.dataset.mac); return true;
  }
  /* the link alert's "Details": the Mac that is away, else the first other Mac */
  function openFor() {
    const m = items.find((x) => !x.self && !x.legacy && x.state !== 'connected') || items.find((x) => !x.self && !x.legacy);
    if (!m) return false; open(m.id); return true;
  }

  /* ---------- Settings > Setup: the name of this Mac ---------- */
  async function setupPanel() {
    let d; try { d = await api('/node/mac?id=self'); } catch (e) { return; }
    const main = $('#main'); if (!main) return;
    const old = $('#mx-set'); if (old) old.remove();
    const m = d.mac, w = mk('div'); w.id = 'mx-set';
    w.innerHTML = '<h2 class="sec">This Mac</h2><div class="panel"><div data-mx-row></div><div class="note" data-mx-msg role="status" aria-live="polite" hidden></div></div>';
    $('[data-mx-row]', w).innerHTML = DITFieldRow.html({ id: 'mx-set-name', label: 'Name of this Mac', keep: true, attrs: 'maxlength="32"', hint: 'Shown on the header icons and on your other Mac. DIT+ keeps this name itself; the macOS Computer Name is not changed. Leave it empty to use the Computer Name.', buttons: [{ label: 'Save', cls: 'pri', attrs: 'data-mx-set-save' }] });
    const inp = $('#mx-set-name', w); inp.value = m.custom ? m.name : ''; inp.placeholder = m.computer_name || '';     /* names go in as values, never as markup */
    main.appendChild(w);
    const msg = (t, bad) => { const n = $('[data-mx-msg]', w); n.hidden = !t; n.className = 'note ' + (bad ? 'bad' : 'ok'); n.textContent = t || ''; };
    const save = async () => {
      try { const r = await api('/node/name', { name: inp.value.trim() }); msg(r.custom ? 'Saved. This Mac is called ' + r.display_name + '.' : 'Saved. This Mac uses its Computer Name: ' + r.display_name + '.'); if (window.__linkRefresh) window.__linkRefresh(); } catch (e) { msg(e.message, true); }
    };
    $('[data-mx-set-save]', w).addEventListener('click', save);
    inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); save(); } });
  }
  if (typeof VIEWS !== 'undefined' && VIEWS.setup) { const s0 = VIEWS.setup; VIEWS.setup = async () => { await s0(); await setupPanel(); }; }

  window.DITMacs = { render, click, open, openFor, lines, items: () => items };
})();
