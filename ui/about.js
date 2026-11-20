'use strict';
/* ABOUT CARD: ONE component for 2T5 Sync+, 2T5 Player+ and 2T5 DIT+.   DITAbout.open({ app: 'sync-plus' | 'player-plus' | 'dit-plus', back? })
   Content: the logo, the app name, version and build (read from the running app), links (2t5.co, the app's own page, GitHub, Check for updates when the app has an update check), "Open-source notices" (the bundled notices),
   one copyright line. Every string goes in with textContent. Tokens from app.css, radius 0, US spelling. Classic script; uses KIT (kit.js) for the dialog.
   Reads: GET /api/health {version} (all three apps have it) and, when the server has it, GET /api/about { app, version, build, commit, components:[{name, version}], notices:[{name, file}] }
   with GET /api/about/notice?name=<name> returning the text of one bundled notice (Contents/Resources/Notices). Without /api/about the card shows what /api/health gives and the plain notices pointer. */
const DITAbout = (() => {
  const SITE = 'https://2t5.co', REPO = 'https://github.com/tunahanemre/2t5-dit-plus';
  const APPS = {
    'sync-plus': { name: '2T5 Sync+', page: SITE + '/pages/sync-plus.html' },
    'player-plus': { name: '2T5 Player+', page: SITE + '/pages/player-plus.html' },
    'dit-plus': { name: '2T5 DIT+', page: SITE + '/pages/dit-plus.html' }
  };
  const NOTICE_FALLBACK = [
    ['FFmpeg', 'FFmpeg is licensed under the LGPL and GPL. Its license text ships with the app. Source: https://ffmpeg.org/download.html'],
    ['Blackmagic RAW', 'The Blackmagic RAW SDK is used under its two license files, which ship with the app in Contents/Resources/Notices.']
  ];
  const h = (tag, a, ...kids) => {
    const e = document.createElement(tag);
    if (a) for (const [n, v] of Object.entries(a)) { if (v == null || v === false) continue; if (n === 'class') e.className = v; else if (n === 'text') e.textContent = v; else e.setAttribute(n, v === true ? '' : v); }
    kids.flat(Infinity).forEach((k) => { if (k == null || k === false) return; e.append(k.nodeType ? k : document.createTextNode(String(k))); });
    return e;
  };
  const getJ = (u) => fetch(u, { cache: 'no-store', headers: { Accept: 'application/json' } }).then((r) => (r.ok ? r.json() : null)).catch(() => null);
  const getT = (u) => fetch(u, { cache: 'no-store' }).then((r) => (r.ok ? r.text() : null)).catch(() => null);
  const open = (o) => {
    o = o || {}; const app = APPS[o.app] || APPS['dit-plus'];
    const link = (text, href, extra) => h('a', Object.assign({ href, target: '_blank', rel: 'noopener noreferrer', 'data-ab-link': '' }, extra || {}), text);
    const ver = h('p', { class: 'ab-ver', 'data-ab-ver': '', text: 'Version …' });
    const upd = h('button', { type: 'button', class: 'ab-lk', 'data-ab-upd': '', text: 'Check for updates', hidden: true }), updMsg = h('span', { class: 'ab-um', role: 'status', 'aria-live': 'polite', 'data-ab-um': '' });
    const nbtn = h('button', { type: 'button', class: 'btn ab-nb', 'data-ab-notices': '', 'aria-expanded': 'false', 'aria-controls': 'ab-notices', text: 'Open-source notices' });
    const nbox = h('div', { class: 'ab-notices', id: 'ab-notices', hidden: true });
    const card = h('div', { class: 'ab' },
      h('div', { class: 'ab-head' }, h('span', { class: 'mk', role: 'img', 'aria-label': '2T5 Film logo' }), h('div', { class: 'ab-id' }, h('h3', { text: app.name }), ver)),
      h('nav', { class: 'ab-links', 'aria-label': app.name + ' links' }, link('2t5.co', SITE), link(app.name + ' page', app.page), link('GitHub', REPO), upd, updMsg),
      h('div', { class: 'ab-sec' }, nbtn, nbox),
      h('p', { class: 'ab-c', text: '© ' + new Date().getFullYear() + ' 2T5 Film. All rights reserved.' }),
      h('div', { class: 'dlg-foot' }, h('button', { type: 'button', class: 'btn pri', 'data-ab-x': '', text: 'Close' })));
    let dlg = null;
    if (typeof KIT !== 'undefined' && KIT.dialog) { dlg = KIT.dialog({ title: 'About ' + app.name, html: '<div data-ab-host></div>' }); dlg.el.querySelector('[data-ab-host]').replaceWith(card); }
    else { document.body.append(card); card.classList.add('ab-bare'); }
    const close = () => { if (dlg) dlg.close(); else card.remove(); if (o.back && o.back.focus && document.contains(o.back)) o.back.focus(); };
    card.querySelector('[data-ab-x]').addEventListener('click', close);
    card.addEventListener('click', (e) => { const a = e.target.closest && e.target.closest('[data-ab-link]'); if (a && window.runtime && window.runtime.BrowserOpenURL) { e.preventDefault(); window.runtime.BrowserOpenURL(a.href); } });
    /* version and build: what the running app says */
    /* /api/about is asked for only when /api/health says it exists ("about": true), and the update check only where the app has one (DIT+, or "update": true): no 404 noise in the console */
    getJ('/api/health').then(async (hl) => {
      const ab = hl && hl.about ? await getJ('/api/about') : null;
      if (o.app === 'dit-plus' || (hl && hl.update)) getJ('/api/update').then((u) => { if (u && u.enabled !== false) upd.hidden = false; });
      const v = (ab && ab.version) || (hl && hl.version) || '', parts = [];
      if (v) parts.push('Version ' + v); if (ab && ab.build) parts.push('Build ' + ab.build + (ab.commit ? ' (' + ab.commit + ')' : '')); else if (ab && ab.commit) parts.push('Build ' + ab.commit);
      ver.textContent = parts.join(' · ') || 'Version not available';
      if (ab && Array.isArray(ab.components) && ab.components.length) card.querySelector('.ab-id').append(h('p', { class: 'ab-comp', text: ab.components.map((c) => c.name + (c.version ? ' ' + c.version : '')).join(' · ') }));
      card._notices = ab && Array.isArray(ab.notices) ? ab.notices : [];
    });
    upd.addEventListener('click', async () => {
      updMsg.textContent = 'Checking…'; const u = await getJ('/api/update');
      updMsg.textContent = !u ? 'Could not check right now.' : u.available ? 'Version ' + (u.tag || '') + ' is available.' : 'You have the latest version.';
    });
    /* the bundled notices: each file's text from the app, or the plain pointer when the app does not list them */
    nbtn.addEventListener('click', async () => {
      const on = nbox.hidden; nbox.hidden = !on; nbtn.setAttribute('aria-expanded', String(on)); if (!on || nbox.dataset.done) return; nbox.dataset.done = '1';
      const list = card._notices || [];
      if (!list.length) { NOTICE_FALLBACK.forEach(([n, t]) => nbox.append(h('section', { class: 'ab-n' }, h('h4', { text: n }), h('p', { text: t })))); return; }
      for (const n of list) {
        const pre = h('pre', { class: 'ab-pre', tabindex: '0', 'aria-label': n.name + ' notice', text: 'Loading…' }); nbox.append(h('section', { class: 'ab-n' }, h('h4', { text: n.name }), pre));
        getT('/api/about/notice?name=' + encodeURIComponent(n.name)).then((t) => { pre.textContent = t || 'This notice could not be read.'; });
      }
    });
    return { el: card, close };
  };
  return { open, APPS };
})();
