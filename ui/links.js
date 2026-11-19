'use strict';
/* REPORT-LINKS (fix/report-links): links and report buttons that work in the NATIVE window (Wails webview, where target=_blank and downloads do nothing) and in a normal browser.
   Native: the Go shell (window.go.main.Shell, or POST /_native/shell when the bindings are not injected) opens HTML / PDF in the Mac's viewer, saves JSON / CSV to ~/Downloads, opens
   external pages in the default browser and reveals saved files in Finder. Browser: real anchors, so new tab / normal download, plus the same button states.
   Exposes DITLinks.{buttons, openReport, openPage, openExternal, native}. Classic script; needs nothing else. */
(() => {
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const tab = (u) => { const a = document.createElement('a'); a.href = u; a.target = '_blank'; a.rel = 'noopener noreferrer'; document.body.appendChild(a); a.click(); a.remove(); };   /* an anchor, not window.open */
  const shell = () => (window.go && window.go.main && window.go.main.Shell) || null;
  let probed = null;                                   // null = asking, true = the Go shell answers /_native/shell, false = a normal browser
  const native = () => !!shell() || probed === true || (probed === null && !!window.runtime && !!window.runtime.BrowserOpenURL);
  fetch('/_native/shell', { cache: 'no-store' }).then((r) => { probed = r.headers.get('X-DIT-Shell') === '1'; }).catch(() => { probed = false; });

  async function call(op, a) {
    const s = shell();
    try {
      if (s && op === 'url' && s.OpenURL) return await s.OpenURL(a.url);
      if (s && op === 'report' && s.OpenReport) return await s.OpenReport(a.id);
      if (s && op === 'reveal' && s.Reveal) return await s.Reveal(a.path);
    } catch (e) { /* fall through to the HTTP route */ }
    try {
      const r = await fetch('/_native/shell', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-DIT-Native': '1' }, body: JSON.stringify(Object.assign({ op }, a)) });
      if (r.ok) return await r.json();
    } catch (e) { /* no shell */ }
    return null;
  }

  /* ---- the in-page message: role=status, with a Show in Finder button when a file was saved */
  let msgT = 0;
  function say(text, path, kind) {
    let m = document.getElementById('rl-msg');
    if (!m) { m = document.createElement('div'); m.id = 'rl-msg'; m.className = 'rl-msg'; m.setAttribute('role', 'status'); m.setAttribute('aria-live', 'polite'); document.body.appendChild(m); }
    m.className = 'rl-msg on' + (kind ? ' ' + kind : '');
    m.innerHTML = `<span>${esc(text)}</span>${path ? '<button type="button" class="rl-b sec" data-rl-reveal>Show in Finder</button>' : ''}`;
    m.dataset.path = path || '';
    clearTimeout(msgT); msgT = setTimeout(() => m.classList.remove('on'), path ? 14000 : 5000);
  }

  /* ---- the four buttons of a report row. reps = the rows of ONE revision ({id, fmt, name}); label names the report for assistive tech */
  const ICON = '<svg class="rl-i" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 3H7a2 2 0 00-2 2v14a2 2 0 002 2h10a2 2 0 002-2V8z"/><path d="M14 3v5h5"/></svg>';
  const FORMATS = [['json', 'JSON', 'sec', 'Saves a copy in Downloads'], ['csv', 'CSV', 'sec', 'Saves a copy in Downloads'], ['pdf', 'PDF', 'pri', 'Opens in your PDF viewer'], ['html', 'HTML', 'pri', 'Opens in your browser']];
  function buttons(reps, label) {
    const by = {}; (reps || []).forEach((r) => { by[r.fmt] = r; });
    return `<span class="rl-grp" role="group" aria-label="${esc('Open ' + (label || 'report'))}">${FORMATS.map(([f, F, kind, what]) => {
      const r = by[f];
      if (!r) return `<button type="button" class="rl-b ${kind}" disabled aria-disabled="true" title="${esc(F + ' is not available for this report yet')}">${ICON}<span class="rl-t">${F}</span></button>`;
      const tip = `${r.name || (label + '.' + f)} · ${what}`, dl = f === 'json' || f === 'csv';
      return `<a class="rl-b ${kind}" data-rl="${r.id}" data-fmt="${f}" data-name="${esc(r.name || '')}" href="/api/report/${r.id}${dl ? '?download=1' : ''}" ${dl ? `download="${esc(r.name || 'report.' + f)}"` : 'target="_blank" rel="noopener"'} title="${esc(tip)}" aria-label="${esc(F + ', ' + tip)}">${ICON}<span class="rl-t">${F}</span><span class="rl-s" aria-hidden="true"></span></a>`;
    }).join('')}</span>`;
  }

  /* ---- button states: busy (disabled, spinner) -> done (label says what happened) -> back to rest */
  function state(b, st, text, path) {
    clearTimeout(b._t);
    b.classList.remove('busy', 'done', 'err');
    const t = b.querySelector('.rl-t'); if (!b.dataset.lbl) b.dataset.lbl = t.textContent;
    if (st === 'busy') { b.classList.add('busy'); b.setAttribute('aria-busy', 'true'); b.setAttribute('aria-disabled', 'true'); t.textContent = b.dataset.lbl; return; }
    b.removeAttribute('aria-busy'); b.removeAttribute('aria-disabled');
    if (st === 'done' || st === 'err') {
      b.classList.add(st); t.textContent = text; if (path) b.dataset.path = path; else delete b.dataset.path;
      b._t = setTimeout(() => state(b, 'rest'), path ? 14000 : 3500);
    } else { t.textContent = b.dataset.lbl; delete b.dataset.path; }
  }

  async function openReport(id, fmt, name, btn) {
    const dl = fmt === 'json' || fmt === 'csv';
    if (btn) state(btn, 'busy');
    if (native()) {
      const r = await call('report', { id: +id });
      if (r && r.ok) {
        if (r.action === 'saved') { say('Saved ' + r.name + ' in Downloads', r.path); if (btn) state(btn, 'done', 'Saved · Show in Finder', r.path); }
        else { say('Opened ' + (r.name || 'the report')); if (btn) state(btn, 'done', 'Opened'); }
        return r;
      }
      if (r || probed) { say(((r && r.error) || 'Could not open the report') + '.', '', 'bad'); if (btn) state(btn, 'err', 'Failed'); return r; }
    }
    // a normal browser: a new tab for HTML / PDF, a download for JSON / CSV
    if (dl) { const a = document.createElement('a'); a.href = '/api/report/' + id + '?download=1'; a.download = name || ''; document.body.appendChild(a); a.click(); a.remove(); }
    else tab('/api/report/' + id);
    if (btn) state(btn, 'done', dl ? 'Downloading' : 'Opened');
    return { ok: true, action: 'browser' };
  }

  async function openExternal(url) {
    if (native()) {
      const r = await call('url', { url });
      if (r && r.ok) return r;
      if (window.runtime && window.runtime.BrowserOpenURL && /^https:/i.test(url)) { window.runtime.BrowserOpenURL(url); return { ok: true }; }
      say((r && r.error) || 'Could not open that link.', '', 'bad'); return r;
    }
    tab(url); return { ok: true };
  }
  const openPage = (path) => (native() ? openExternal(path) : (tab(path), Promise.resolve({ ok: true })));   // path = a page of this server

  document.addEventListener('click', (e) => {
    const t = e.target.closest && e.target.closest('[data-rl-reveal], a[data-rl], a[href]');
    if (!t) return;
    if (t.matches('[data-rl-reveal]')) { const m = document.getElementById('rl-msg'); if (m && m.dataset.path) call('reveal', { path: m.dataset.path }); return; }
    if (t.matches('a[data-rl]')) {
      if (t.classList.contains('busy')) { e.preventDefault(); return; }
      if (t.dataset.path) { e.preventDefault(); call('reveal', { path: t.dataset.path }); return; }       // the done state "Saved · Show in Finder"
      if (native() || probed === null) { e.preventDefault(); openReport(t.dataset.rl, t.dataset.fmt, t.dataset.name, t); }
      else { state(t, 'done', t.dataset.fmt === 'json' || t.dataset.fmt === 'csv' ? 'Downloading' : 'Opened'); }   // the browser does the work itself
      return;
    }
    /* every other external or new-tab link: the default browser, from the native window (the browser's own handling stays as it is) */
    if (!native() || e.defaultPrevented || t.hasAttribute('download')) return;
    let u; try { u = new URL(t.href, location.href); } catch (x) { return; }
    if (u.origin === location.origin && t.target !== '_blank') return;
    if (u.origin === location.origin) { if (!u.pathname.startsWith('/api/')) return; e.preventDefault(); e.stopPropagation(); openPage(u.pathname + u.search); return; }
    if (/^(https:|x-apple\.systempreferences:)$/.test(u.protocol)) { e.preventDefault(); e.stopPropagation(); openExternal(u.href); }
  }, true);

  window.DITLinks = { buttons, openReport, openPage, openExternal, native, say };
})();
