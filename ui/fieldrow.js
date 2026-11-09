'use strict';
/* SHARED FIELD + BUTTON ROW and the folder chooser (feature/ui2-shell; other UI2 branches reuse this file as it is).
   Classic script, loaded after app.js and kit.js. Uses $, $$, esc, api, toast (app.js) and KIT (kit.js).

   DITFieldRow.html({ id, label, value, placeholder, hint, side, keep, mono, type, attrs, options, browse, buttons })
     -> markup of ONE row: label, then input (or select) and its buttons on one line at one height, then the hint 8 px below.
        id        input id (also what data-browse points at)
        side      label beside the controls (Setup rows, dialogs); default: label above
        keep      reserve the hint line even when empty (nothing below the row moves when a hint appears)
        options   [[value, text], ...] draws a <select> instead of an <input>
        browse    true | { label } adds a "Browse..." button that fills the input with a folder (see below)
        buttons   [{ label, cls, attrs, title }] more buttons (e.g. "Add", "Save this set", "Clear all")
   DITFieldRow.choose(input)  opens the folder chooser for that input (what a Browse button does).

   Folder chooser, one rule: in the Mac app (the Wails shell, window.runtime) it is the NATIVE macOS chooser, asked through the server
   (POST /api/fs/choose {start} -> {path} | {cancelled:true}); in a plain browser (a phone, another computer) the viewer's own Mac is not the server's, so an in-page browser lists
   the server's MOUNTED volumes (GET /api/fs/browse?path= -> {path, parent, dirs:[{name,path}], volumes:[{name,path}]}). Protected drives are hidden by the server.
   localStorage 'dit-fs-mode' = 'native' | 'page' overrides the guess (tests). No native confirm / alert / prompt anywhere. */
const DITFieldRow = (() => {
  const FOLDER = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>';
  const DRIVE = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="9" width="18" height="8"/><path d="M7 13h.01M11 13h4"/></svg>';
  const lsGet = (k) => { try { return localStorage.getItem(k); } catch (e) { return null; } };

  function html(o) {
    const id = o.id || ('fr' + Math.random().toString(36).slice(2, 7)), label = o.label || '';
    let attrs = o.attrs || '';
    const ro = o.ro ? ' disabled' : '';
    /* the hint is tied to the control for assistive tech (merged with a caller's own aria-describedby) */
    if (o.hint || o.keep) {
      const m = /aria-describedby="([^"]*)"/.exec(attrs);
      if (!m) attrs = `${attrs} aria-describedby="${esc(id)}-h"`;
      else if (!m[1].split(/\s+/).includes(id + '-h')) attrs = attrs.replace(m[0], `aria-describedby="${m[1]} ${esc(id)}-h"`);
    }
    const ctl = o.options
      ? `<select id="${esc(id)}" ${attrs}${ro}>${o.options.map(([v, t]) => `<option value="${esc(v)}"${String(v) === String(o.value) ? ' selected' : ''}>${esc(t)}</option>`).join('')}</select>`
      : `<input id="${esc(id)}" type="${esc(o.type || 'text')}" value="${esc(o.value == null ? '' : o.value)}"${o.placeholder ? ` placeholder="${esc(o.placeholder)}"` : ''} spellcheck="false" autocomplete="off" ${attrs}${ro}>`;
    const bs = [];
    if (o.browse) bs.push(`<button type="button" class="btn" data-browse="${esc(id)}" aria-label="Browse for a folder${label ? ' for ' + esc(label) : ''}"${ro}>${esc((o.browse && o.browse.label) || 'Browse…')}</button>`);
    (o.buttons || []).forEach((b) => bs.push(`<button type="button" class="btn${b.cls ? ' ' + esc(b.cls) : ''}" ${b.attrs || ''}${b.title ? ` title="${esc(b.title)}"` : ''}${b.disabled || o.ro ? ' disabled' : ''}>${esc(b.label)}</button>`));
    return `<div class="fr${o.side ? ' side' : ''}${o.keep ? ' keep' : ''}${o.mono ? ' mono' : ''}${o.cls ? ' ' + esc(o.cls) : ''}" data-fr>${label ? `<label class="fr-l" for="${esc(id)}">${esc(label)}</label>` : ''}<div class="fr-c">${ctl}${bs.join('')}</div>${o.hint || o.keep ? `<div class="fr-h" id="${esc(id)}-h">${o.hint || ''}</div>` : ''}</div>`;
  }

  const native = () => { const m = lsGet('dit-fs-mode'); if (m) return m === 'native'; return !!(window.runtime && window.runtime.BrowserOpenURL); };
  function setValue(input, p) {
    input.value = p; input.dispatchEvent(new Event('input', { bubbles: true })); input.dispatchEvent(new Event('change', { bubbles: true }));
    input.focus({ preventScroll: true });
  }

  /* the in-page folder browser: a dialog with a fixed-height list (nothing resizes while it loads) */
  function pageBrowse(input) {
    return new Promise((resolve) => {
      let cur = '', parent = null, done = false;
      const d = KIT.dialog({ title: 'Choose a folder', onclose: () => { if (!done) { done = true; resolve(null); } },
        html: `<div class="fb-path"><button type="button" class="btn" data-fb-up disabled>Up</button><select data-fb-vol aria-label="Drive or Home" hidden></select><span class="fb-p" data-fb-p>Drives</span></div>
          <div class="fb-list" data-fb-list role="group" aria-label="Folders"></div><p class="fb-h" data-fb-h role="status"></p>
          <div class="dlg-foot"><button type="button" class="btn" data-fb-cancel>Cancel</button><button type="button" class="btn pri" data-fb-ok disabled>Choose this folder</button></div>` });
      const el = d.el, list = $('[data-fb-list]', el), hint = $('[data-fb-h]', el), up = $('[data-fb-up]', el), ok = $('[data-fb-ok]', el), pth = $('[data-fb-p]', el);
      const say = (t, bad) => { hint.textContent = t || ''; hint.classList.toggle('bad', !!bad); };
      async function load(p) {
        say('Loading…');
        let j; try { j = await api('/fs/browse?path=' + encodeURIComponent(p || '')); } catch (e) { say('Could not list folders: ' + e.message, true); return; }
        cur = j.path || ''; parent = j.parent == null ? null : j.parent;
        const vs = $('[data-fb-vol]', el), vols = j.volumes || [];                       /* Home and the mounted drives (the server hides protected ones) */
        vs.hidden = !vols.length; vs.innerHTML = '<option value="">Go to…</option>' + vols.map((x) => `<option value="${esc(x.path)}">${esc(x.name)}</option>`).join('');
        pth.textContent = cur || 'Drives'; pth.title = cur;
        up.disabled = !cur; ok.disabled = !cur;
        const rows = cur || !(j.volumes || []).length ? (j.dirs || []).map((x) => `<button type="button" class="fb-i" data-p="${esc(x.path)}">${FOLDER}<span>${esc(x.name)}</span></button>`)
          : (j.volumes || []).map((x) => `<button type="button" class="fb-i" data-p="${esc(x.path)}">${DRIVE}<span>${esc(x.name)}</span></button>`);
        list.innerHTML = rows.join('') || `<div class="fb-e">${cur ? 'No folders in here.' : 'No drives are mounted.'}</div>`;
        list.scrollTop = 0; say(cur ? '' : 'Drives that are plugged in. Protected drives are not listed.');
      }
      el.addEventListener('change', (e) => { const s = e.target.closest('[data-fb-vol]'); if (s && s.value) { const v = s.value; s.value = ''; load(v); } });
      el.addEventListener('click', (e) => {
        const it = e.target.closest('.fb-i'); if (it) return load(it.dataset.p);
        if (e.target.closest('[data-fb-up]')) return load(parent || '');
        if (e.target.closest('[data-fb-cancel]')) return d.close();
        if (e.target.closest('[data-fb-ok]')) { done = true; resolve(cur); d.close(); }
      });
      load(input && input.value.trim() && input.value.trim().startsWith('/') ? input.value.trim() : '');
    });
  }

  async function choose(input) {
    if (!input || input.disabled) return;
    let p = null;
    if (native()) {
      try { const j = await api('/fs/choose', { start: input.value.trim() }); if (j && j.cancelled) return; p = j && j.path; } catch (e) { p = await pageBrowse(input); }
    } else p = await pageBrowse(input);
    if (p) setValue(input, p);
  }

  document.addEventListener('click', (e) => {
    const b = e.target.closest && e.target.closest('[data-browse]'); if (!b) return;
    e.preventDefault(); const inp = document.getElementById(b.dataset.browse) || (b.closest('.fr-c') && $('input', b.closest('.fr-c')));
    choose(inp);
  });
  return { html, choose, pageBrowse, native };
})();
