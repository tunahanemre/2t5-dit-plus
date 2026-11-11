'use strict';
/* WINDOW CREDENTIAL (fix/sync-zoom-window-token, 2026-11-11). The actions that change what the app does (settings, track names, drive roles, deletes) need the "window credential": a page token the server makes
   at each launch. It reaches the page two ways: a cookie with the page itself, and GET /api/window (this file). The cookie goes stale when the server restarts (every deploy) and a native window may not keep it at all,
   so a click then answered "reload the window and try again". The person is never asked to reload: when the server refuses with code "window_token", this file fetches a fresh credential and sends the SAME request once more.
   An agent or an outside caller gets no credential from /api/window (the server refuses Authorization / X-DIT-Agent / read-only callers), so it stays refused and uses its door.
   Loaded first on every DIT+ page; wraps window.fetch for same-origin POSTs to /api/ only. Nothing else is changed. */
(() => {
  if (window.DITWindow || typeof window.fetch !== 'function') return;
  const raw = window.fetch.bind(window);
  let token = '', inflight = null, renewed = 0;
  const sameApi = (u) => { try { const x = new URL(typeof u === 'string' ? u : (u && u.url) || '', location.href); return x.origin === location.origin && x.pathname.startsWith('/api/') ? x.pathname : ''; } catch (e) { return ''; } };
  async function renew() {
    if (inflight) return inflight;
    inflight = (async () => {
      try {
        const r = await raw('/api/window', { headers: { 'X-DIT-Window': '1' }, cache: 'no-store' });
        if (!r.ok) return false;
        const j = await r.json().catch(() => ({}));
        token = (j && j.token) || '';
        renewed++;
        return true;
      } catch (e) { return false; } finally { setTimeout(() => { inflight = null; }, 0); }
    })();
    return inflight;
  }
  window.fetch = async function (input, init) {
    const path = sameApi(input), isPost = !!path && String((init && init.method) || (input && input.method) || 'GET').toUpperCase() === 'POST';
    if (!isPost || path === '/api/window') return raw(input, init);
    const withToken = () => {
      const i = Object.assign({}, init || {});
      const h = new Headers(i.headers || (input && input.headers) || {});
      if (token) h.set('X-DIT-Page', token);
      i.headers = h;
      return i;
    };
    const keep = typeof input === 'string' ? input : input.url;                       /* a Request body can be read once: the page only ever passes a URL and a string body */
    let r = await raw(keep, withToken());
    if (r.status === 403) {
      let j = null; try { j = await r.clone().json(); } catch (e) { /* not JSON: not ours */ }
      if (j && (j.code === 'window_token' || j.code === 'page') && await renew()) r = await raw(keep, withToken());
    }
    return r;
  };
  window.DITWindow = { renew, renewed: () => renewed, has: () => !!token };
})();
