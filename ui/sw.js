/* 2T5 shared UI kit: service worker for Home Screen apps (round 2, K-02; ).
   When the Mac is not reachable, a Home Screen app shows its LAST page and LAST data with a calm strip
   "Can't reach the Mac. Last updated <time>." instead of Safari's error page. With no saved copy: one calm page and one 44 px Retry.

   Serve this file from the app's ROOT as /sw.js (a worker controls only its own path and below), no cache headers needed, then load kit boot.js:
     <script src="/boot.js" data-sw="/sw.js"></script>
   Strategy (same-origin GET only):
     - page navigations: network first (gives up after 8 s of silence), the answer is saved; offline -> the saved page with the strip injected, else the calm page.
     - /api/ and /shared/api/ JSON: network first with NO timeout (a slow listing is not an outage; only a real network failure falls back), saved; offline -> the saved copy with header x-kit-stale (conn.js reads it and shows the strip).
       Never saved: responses with Cache-Control no-store (unless registered as /sw.js?ns=1), URLs with token= or key=, /api/media, streams (text/event-stream), Range requests, bodies over 1.5 MB.
     - other files (css, js, fonts, images): the saved copy at once, refreshed in the background.
   Never touches POST/PUT/PATCH/DELETE. Bump VER to drop every saved copy. */
'use strict';
var VER = 'kit-sw-1';
var PAGES = VER + '-pages', DATA = VER + '-data', FILES = VER + '-files';
var NAV_TIMEOUT = 8000, MAXBODY = 1500000;   // only a PAGE navigation gives up on a silent network (so the calm page appears in seconds); API calls NEVER time out here: a slow listing is not an outage

self.addEventListener('install', function () { self.skipWaiting(); });
self.addEventListener('activate', function (e) {
  e.waitUntil(caches.keys().then(function (ks) {
    return Promise.all(ks.filter(function (k) { return k.indexOf('kit-sw-') === 0 && k.indexOf(VER) !== 0; }).map(function (k) { return caches.delete(k); }));
  }).then(function () { return self.clients.claim(); }));
});

function timed(req) {
  return new Promise(function (resolve, reject) {
    var done = false, t = req.mode === 'navigate' ? setTimeout(function () { if (!done) { done = true; reject(new Error('timeout')); } }, NAV_TIMEOUT) : null;
    // a navigate-mode Request cannot be re-used with an init: fetch its URL instead (same credentials; revalidate so a stale HTTP-cache copy is never mistaken for "online")
    (req.mode === 'navigate' ? fetch(req.url, { cache: 'no-cache', credentials: 'same-origin', redirect: 'follow' }) : fetch(req, { cache: 'no-cache' })).then(function (r) { if (!done) { done = true; if (t) clearTimeout(t); resolve(r); } }, function (e) { if (!done) { done = true; if (t) clearTimeout(t); reject(e); } });
  });
}
var KEEP_NS = /[?&]ns=1\b/.test(self.location.search);   // register as /sw.js?ns=1 in an owner-only app whose pages say Cache-Control: no-store but should still show "last data" on the owner's own phone
function savable(res, url) {
  if (!res || res.status !== 200 || res.type === 'opaque') return false;
  var cc = (res.headers.get('cache-control') || '').toLowerCase();
  if (cc.indexOf('no-store') >= 0 && !KEEP_NS) return false;
  if (/[?&](token|key)=/i.test(url)) return false;
  var len = +res.headers.get('content-length') || 0;
  return len <= MAXBODY;
}
function stamp(res) {
  var h = new Headers(res.headers); h.set('x-kit-saved-at', String(Date.now()));
  return res.clone().blob().then(function (b) { return new Response(b, { status: res.status, statusText: res.statusText, headers: h }); });
}
function keep(e, cacheName, url, res) {   // save a copy; never throws, never delays the answer
  var p = stamp(res).then(function (s) { return caches.open(cacheName).then(function (ca) { return ca.put(url, s); }); }).catch(function () {});
  try { e.waitUntil(p); } catch (x) {}
}
function when(ts) {
  try { return new Date(+ts).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }); } catch (e) { return ''; }
}
function esc(s) { return String(s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); }

var NOTE_STYLE = 'position:sticky;top:0;z-index:2147483000;box-sizing:border-box;min-height:40px;display:flex;align-items:center;gap:10px;padding:8px 16px;background:#151820;color:#EEF1F6;border-bottom:1px solid #FFB224;font:600 14px/1.3 system-ui,-apple-system,sans-serif';
function withStrip(res) {
  var ts = res.headers.get('x-kit-saved-at');
  return res.clone().text().then(function (html) {
    var note = '<div id="kit-offline-note" role="status" style="' + NOTE_STYLE + '"><span aria-hidden="true" style="width:10px;height:10px;background:#FFB224;flex:none"></span><span>Can’t reach the Mac. Last updated ' + esc(when(ts)) + '.</span></div>';
    var out = /<body[^>]*>/i.test(html) ? html.replace(/<body[^>]*>/i, function (m) { return m + note; }) : note + html;
    var h = new Headers(res.headers); h.set('content-type', 'text/html; charset=utf-8'); h.delete('content-length');
    return new Response(out, { status: 200, headers: h });
  });
}
function calmPage() {
  var html = '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><meta name="theme-color" content="#06070A"><title>Can’t reach the Mac</title></head>' +
    '<body style="margin:0;background:#06070A;color:#EEF1F6;font:16px/1.5 system-ui,-apple-system,sans-serif;display:flex;min-height:100dvh;align-items:center;justify-content:center;padding:24px;box-sizing:border-box">' +
    '<main style="max-width:360px;width:100%"><h1 style="font-size:20px;margin:0 0 8px">Can’t reach the Mac.</h1><p style="margin:0 0 24px;color:#A3ACBA">Nothing is saved on this phone for this page yet. Check that the Mac is awake and on the network, then try again.</p>' +
    '<button type="button" onclick="location.reload()" style="box-sizing:border-box;width:100%;min-height:44px;border:1px solid #6E7788;border-radius:0;background:#151820;color:#EEF1F6;font:700 15px system-ui,sans-serif;cursor:pointer">Retry</button></main></body></html>';
  return new Response(html, { status: 200, headers: { 'content-type': 'text/html; charset=utf-8' } });
}

self.addEventListener('fetch', function (e) {
  var req = e.request;
  if (req.method !== 'GET') return;
  var url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (req.headers.get('range')) return;
  if (url.pathname === self.location.pathname) return;                       // the worker file itself
  var accept = req.headers.get('accept') || '';

  if (req.mode === 'navigate') {
    // two-argument then(): ONLY a failed network answer falls back; a problem while saving a good answer must never turn into the offline page
    e.respondWith(timed(req).then(function (res) {
      try { if (savable(res, req.url) && /text\/html/i.test(res.headers.get('content-type') || '')) keep(e, PAGES, req.url, res); } catch (x) {}
      return res;
    }, function () {
      return caches.open(PAGES).then(function (ca) { return ca.match(req.url, { ignoreSearch: false }); }).then(function (hit) { return hit ? withStrip(hit) : calmPage(); }, calmPage);
    }));
    return;
  }
  if (/text\/event-stream/.test(accept)) return;
  var isData = /^\/(api|shared\/api)\//.test(url.pathname) && !/^\/api\/media/.test(url.pathname) && !/[?&](token|key)=/i.test(url.search);
  if (isData) {
    e.respondWith(timed(req).then(function (res) {
      try { if (savable(res, req.url) && /json/i.test(res.headers.get('content-type') || '')) keep(e, DATA, req.url, res); } catch (x) {}
      return res;
    }, function (err) {
      return caches.open(DATA).then(function (ca) { return ca.match(req.url); }).then(function (hit) {
        if (!hit) throw err;
        var h = new Headers(hit.headers); h.set('x-kit-stale', hit.headers.get('x-kit-saved-at') || '1');
        return hit.blob().then(function (b) { return new Response(b, { status: 200, headers: h }); });
      });
    }));
    return;
  }
  if (/^\/api\//.test(url.pathname)) return;
  e.respondWith(caches.open(FILES).then(function (ca) {
    return ca.match(req).then(function (hit) {
      var net = fetch(req).then(function (res) { if (savable(res, req.url)) ca.put(req, res.clone()); return res; }).catch(function () { return hit; });
      return hit || net;
    });
  }));
});
