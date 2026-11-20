/* EARLY (head, before first paint): tells the CSS which page will open, so boxes that are drawn a moment later (the page-head row of Settings and Sync) are reserved from the first frame (no layout shift, DIT-ST-02). */
(function () {
  try {
    var h = (location.hash || '').replace(/[?].*$/, '').slice(1), v = /^(offload|project|library|dailies|sync|drives|reports|calc|settings)$/.test(h) ? h : (localStorage.getItem('dit-view') || '');
    if (v) document.documentElement.setAttribute('data-v0', v);
  } catch (e) {}
})();
