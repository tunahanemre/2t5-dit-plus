/* 2T5 shared UI kit: ONE connection state and ONE stale strip (round 2, K-03; ).
   live | reconnecting | offline, with the age of the last good answer. The strip is 40 px, sticky, calm; the data under it is dimmed and marked stale
   (html[data-conn], and anything with [data-kit-data] is dimmed); it clears itself on the next good answer. The product name is never repeated in it.

   KitConn.wrapFetch();                 // once, at boot: every same-origin /api/ call feeds the state (ok -> ok(), network error or 5xx -> fail())
   KitConn.ok(); KitConn.fail();        // for anything else: an EventSource message / error, a manual poll
   KitConn.state()  -> 'live'|'reconnecting'|'offline'      KitConn.lastOkAt() -> ms epoch      document event 'kit-conn-change' {state, ageMs}
   Rules: offline = the device says so (navigator.onLine) OR no good answer for 30 s; reconnecting = failing for 5 s or more; otherwise live.
   A 401/403/404 is an answer, not a lost connection. Options before wrapFetch(): KitConn.config({match: /^\/(api|shared)\//, failAfterMs: 5000, offlineAfterMs: 30000}). */
(function () {
  'use strict';
  var cfg = { match: /^\/(api|shared)\//, failAfterMs: 5000, offlineAfterMs: 30000 };
  var lastOk = Date.now(), failSince = 0, state = 'live', strip = null, timer = null, wrapped = false;

  function age(ms) {
    var s = Math.max(0, Math.round(ms / 1000));
    if (s < 60) return s + ' s';
    var m = Math.round(s / 60); if (m < 60) return m + ' min';
    var h = Math.round(m / 60); return h + ' h';
  }
  function compute() {
    var now = Date.now();
    if (typeof navigator !== 'undefined' && navigator.onLine === false) return 'offline';
    if (!failSince) return 'live';
    if (now - lastOk >= cfg.offlineAfterMs) return 'offline';
    if (now - failSince >= cfg.failAfterMs || now - lastOk >= cfg.failAfterMs * 2) return 'reconnecting';
    return 'live';
  }
  function ensureStrip() {
    if (strip && strip.isConnected) return strip;
    strip = document.createElement('div'); strip.className = 'kit-conn'; strip.setAttribute('role', 'status'); strip.setAttribute('aria-live', 'polite'); strip.hidden = true;
    strip.innerHTML = '<span class="kit-conn__sw" aria-hidden="true"></span><span class="kit-conn__msg"></span>';
    (document.body || document.documentElement).insertBefore(strip, (document.body || document.documentElement).firstChild);
    return strip;
  }
  function paint() {
    var s = compute(), changed = s !== state; state = s;
    document.documentElement.setAttribute('data-conn', s);
    if (s === 'live') { if (strip) strip.hidden = true; }
    else {
      var el = ensureStrip(), a = age(Date.now() - lastOk);
      el.hidden = false; el.setAttribute('data-state', s);
      el.querySelector('.kit-conn__msg').textContent = (s === 'offline' ? 'Offline. ' : 'Live link lost. Reconnecting… ') + 'Last updated ' + a + ' ago';
    }
    if (changed) document.dispatchEvent(new CustomEvent('kit-conn-change', { detail: { state: s, ageMs: Date.now() - lastOk } }));
    if ((s !== 'live' || failSince) && !timer) timer = setInterval(paint, 1000);       // keep ticking while failing: the first second is still 'live'
    if (s === 'live' && !failSince && timer) { clearInterval(timer); timer = null; }
  }
  function ok() { lastOk = Date.now(); failSince = 0; paint(); }
  function fail() { if (!failSince) failSince = Date.now(); if (!timer) timer = setInterval(paint, 1000); paint(); }

  function wrapFetch() {
    if (wrapped || !window.fetch) return; wrapped = true;
    var of = window.fetch.bind(window);
    window.fetch = function (input, init) {
      var url = typeof input === 'string' ? input : (input && input.url) || '';
      var rel = url; try { var u = new URL(url, location.href); rel = u.origin === location.origin ? u.pathname : ''; } catch (e) { rel = ''; }
      var track = rel && cfg.match.test(rel);
      var p = of(input, init);
      if (!track) return p;
      return p.then(function (r) { if (r.status >= 500 || (r.headers && r.headers.get('x-kit-stale'))) { if (r.headers && r.headers.get('x-kit-stale') && +r.headers.get('x-kit-stale') > 1e12) lastOk = Math.min(lastOk, +r.headers.get('x-kit-stale')); fail(); } else ok(); return r; }, function (e) { if (!(e && e.name === 'AbortError')) fail(); throw e; });
    };
  }
  window.addEventListener('online', function () { paint(); });
  window.addEventListener('offline', function () { paint(); });
  document.addEventListener('visibilitychange', function () { if (!document.hidden) paint(); });

  window.KitConn = {
    ok: ok, fail: fail, wrapFetch: wrapFetch, state: function () { return state; }, lastOkAt: function () { return lastOk; },
    config: function (o) { for (var k in o) if (Object.prototype.hasOwnProperty.call(o, k)) cfg[k] = o[k]; }
  };
})();
