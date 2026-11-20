'use strict';
/* 2T5 DIT+ branding: the About panel (opened from the header logo) and the "2T5 DIT+" card that tops "Get this Mac ready".
   DITBrand.card('about' | 'ready') returns the card markup, so any screen can show it; the first-run screen (feature/first-run-ui) gets it without an edit here or there:
   when a page whose title is "Get this Mac ready" appears, the compact card is put above it. Classic script: uses KIT (kit.js) when present. */
(() => {
  const SITE = 'https://2t5.co', DONATE = 'https://github.com/sponsors/tunahanemre';      // the one place for the website and Donate links (the occasional message, nudge.js, reads them from DITBrand)
  const LINKS = [['Instagram', 'https://instagram.com/tunahanemre', 'Instagram'], ['Donate', DONATE, 'Donate']];   // the Donate link stays hidden until the setting sponsors_live is true (GitHub Sponsors approved); the label is Donate
  let sponsorsLive = false;     // the setting sponsors_live (default false). Read from the server once; the Donate link is hidden until it is true
  function showDonate(on) { sponsorsLive = !!on; document.querySelectorAll('.a-links a.spons').forEach((a) => { a.hidden = !sponsorsLive; }); }
  fetch('/api/state', { cache: 'no-store' }).then((r) => r.json()).then((s) => showDonate(s && s.settings && s.settings.sponsors_live === true)).catch(() => {});
  const mark = () => '<span class="mk" role="img" aria-label="2T5 Film logo"></span>';
  /* the 2T5 lockup, the same as 2T5 DECK+: the mark, FILM as live text (wide tracking), a smaller muted 2t5.co that is the link to the website */
  const lockup = () => `<span class="lk">${mark()}<a class="lk-url" href="${SITE}" target="_blank" rel="noopener noreferrer" data-brand-link>2t5.co</a></span>`;
  function links() {
    return `<nav class="a-links" aria-label="2T5 Film links">${LINKS.map(([t, u, k]) => `<a href="${u}" target="_blank" rel="noopener noreferrer"${k === 'Donate' ? ' class="spons" title="Donate to 2T5 DIT+" aria-label="Donate to 2T5 DIT+"' + (sponsorsLive ? '' : ' hidden') : ''} data-brand-link>${t}</a>`).join('')}</nav>`;
  }
  function card(mode) {
    const ready = mode === 'ready';
    return `<section class="about${ready ? ' ready' : ''}" aria-label="About 2T5 DIT+">
      <div class="a-logo">${lockup()}</div>
      <div class="a-txt"><h3>2T5 DIT+</h3><p class="a-by">${ready ? "" : "On-set data offload, checked copies and reports for film crews."}</p>${links()}${ready ? '' : '<p class="a-ver" id="a-ver"></p>'}</div>
    </section>`;
  }
  function about() {
    if (typeof DITAbout !== 'undefined') return DITAbout.open({ app: 'dit-plus' });          /* the one shared About card */
    const body = card('about');
    if (typeof KIT !== 'undefined' && KIT.dialog) {          // top-level const in a classic script is NOT window.KIT
      const d = KIT.dialog({ title: 'About 2T5 DIT+', html: body });
      fetch('/api/health', { cache: 'no-store' }).then((r) => r.json()).then((h) => { const v = d.el && d.el.querySelector('#a-ver'); if (v && h && h.version) v.textContent = 'Version ' + h.version; }).catch(() => {});
      return d;
    }
    { const a = document.createElement('a'); a.href = 'https://2t5.co'; a.target = '_blank'; a.rel = 'noopener noreferrer'; document.body.appendChild(a); a.click(); a.remove(); }   /* an anchor, not window.open */
  }
  if (window.runtime && window.runtime.EventsOn) window.runtime.EventsOn('dit:about', () => about());          /* the app menu's "About 2T5 DIT+" (Go shell) opens the same card */
  document.addEventListener('click', (e) => {
    const a = e.target.closest && e.target.closest('[data-brand-link]');
    if (a && window.runtime && window.runtime.BrowserOpenURL) { e.preventDefault(); window.runtime.BrowserOpenURL(a.href); }   // the native window opens links in the default browser
    const b = e.target.closest && e.target.closest('#brand');
    if (b) { e.preventDefault(); about(); }
  });
  /* the first-run screen: put the compact card above its title (idempotent; the screen repaints itself while it polls) */
  function readyHook() {
    const h = [...document.querySelectorAll('#main h1, #phead h1')].find((x) => x.textContent.trim() === 'Get this Mac ready');
    if (!h) return;
    const host = h.closest('.pgh') || h;
    if (host.previousElementSibling && host.previousElementSibling.classList.contains('about')) return;
    host.insertAdjacentHTML('beforebegin', card('ready'));
  }
  const root = document.getElementById('main');
  if (root) new MutationObserver(readyHook).observe(document.querySelector('.app') || root, { childList: true, subtree: true });
  window.DITBrand = { card, about, mark, lockup, site: SITE, donate: DONATE };
})();
