'use strict';
/* BLACKMAGIC RAW RUNTIME: a card in Setup. The app carries its own unmodified copy of Blackmagic's BlackmagicRawAPI.framework. "Use a newer Blackmagic RAW from..." lets the owner pick the copy
   that Blackmagic RAW Player or DaVinci Resolve keeps on this Mac instead (off by default). Reads GET /api/braw/runtimes, writes the setting braw_runtime_dir (a detected folder, or empty).
   This Mac's own window only. Classic script after app.js and kit.js: uses $, esc, S, api, toast. */
(() => {
  const LOOP = ['127.0.0.1', 'localhost', '[::1]'].includes(location.hostname);
  async function paint() {
    const host = $('#braw-card'); if (!host) return;
    let j; try { j = await api('/braw/runtimes'); } catch (e) { host.hidden = true; return; }
    const others = (j.runtimes || []).filter((r) => r.id !== 'bundled');
    const dis = !LOOP || S.ro ? ' disabled title="Change this on the Mac"' : '';
    const used = (j.runtimes || []).find((r) => r.id === j.in_use);
    const opts = [`<option value="" ${j.chosen ? '' : 'selected'}>${j.bundled ? 'The copy inside this app (default)' : 'Automatic'}</option>`]
      .concat(others.map((r) => `<option value="${esc(r.dir)}" ${j.chosen === r.dir ? 'selected' : ''}${r.compatible ? '' : ' disabled'}>${esc(r.label)}${r.version ? ' ' + esc(r.version) : ''}${r.compatible ? '' : ' (' + esc(r.why || 'not usable with this app') + ')'}</option>`)).join('');
    host.hidden = false;
    host.innerHTML = `<h3>Blackmagic RAW</h3><p class="muted">Compatible with Blackmagic RAW (.braw). ${used ? 'In use: ' + esc(used.label) + (used.version ? ' ' + esc(used.version) : '') + '.' : 'No Blackmagic RAW runtime was found on this Mac.'}</p>
      <div class="row"><label class="f">Use a newer Blackmagic RAW from...<select id="braw-sel" aria-label="Use a newer Blackmagic RAW from"${dis}>${opts}</select></label></div>
      <p class="muted small">Off by default. Pick Blackmagic RAW Player or DaVinci Resolve only if a newer camera is not read by the copy inside the app. Nothing is copied or changed; the file is read in place.</p>`;
    const sel = $('#braw-sel', host);
    if (sel) sel.onchange = async () => {
      try { await api('/settings', { braw_runtime_dir: sel.value }); toast('Saved'); paint(); } catch (e) { toast(e.message, 6000); paint(); }
    };
  }
  function wrap() {
    if (typeof VIEWS === 'undefined' || !VIEWS.setup) return;
    const s0 = VIEWS.setup;
    VIEWS.setup = async () => {
      await s0();
      const m = $('#main'); if (!m) return;
      let host = $('#braw-card'); if (!host) { host = document.createElement('div'); host.className = 'panel'; host.id = 'braw-card'; m.append(host); }
      paint();
    };
  }
  wrap();
  window.DITBrawSetup = { paint };
})();
