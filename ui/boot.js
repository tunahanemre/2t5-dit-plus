'use strict';
/* Starts the page once every script has registered its view (the Live, Library, Calculator, Group and Agents views live in their own files). */
(async () => {
  try { if (window.KitConn) KitConn.wrapFetch(); } catch (e) {}                    /* kit conn.js: every same-origin /api/ call feeds the one connection strip */
  try {
    const h = location.hash || '';
    if (h === '#calc') S.view = 'calc';
    else if (h.indexOf('#library') === 0) S.view = 'library';
    else if (/^#(offload|project|dailies|sync|drives|reports|settings)$/.test(h)) S.view = h.slice(1);      /* a deep link to any tab (the phone checker and a Home Screen shortcut use it) */
  } catch (e) {}
  initDrag();
  await poll();
  /* no deep link and nothing in this browser's own memory: open on the page this user last had on this Mac (layout store 'view'). DIT-CTL-02: a phone that has no memory of its own
     opens on Offload, not on whatever page the Mac last showed */
  try { if (!location.hash && !localStorage.getItem('dit-view') && typeof lastView === 'function' && !matchMedia('(max-width:760px)').matches) S.view = lastView(); } catch (e) {}
  /* first run, or a required item is missing: "Get this Mac ready" opens by itself (once per browser session); it is never left as the remembered page */
  if (window.DITReady) { try { await DITReady.load(); } catch (e) {} if (DITReady.shouldOpen()) S.view = 'ready'; else if (S.view === 'ready') S.view = 'offload'; }
  await show(S.view);
  loop();
})();
