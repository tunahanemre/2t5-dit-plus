'use strict';
/* Setup, Slates: "Slate reading AI". Which AI reads a slate frame the built-in reader could not: None / Claude / Gemini / ChatGPT, through its command-line tool (CLI) or an API key.
   Per-Mac settings (server, dit/slateai.py): slate_ai_provider none|claude|gemini|openai|local, slate_ai_mode cli|api_key, slate_ai_model (optional), slate_ai_key_set {provider: bool} (also in /api/state.settings and top level).
   Keys never go through settings: POST /api/slates/ai/key {provider, key} puts one in this Mac's Keychain ('' removes it). POST /api/slates/ai/test -> {ok, fields, confidence, note}.
   CLI found / signed in comes from the first-run items slate-ai-cli-<provider> (status ok = found and signed in, broken = found, not signed in, missing = not found).
   In-page messages only. Classic script: uses $, $$, esc, api, poll, KIT, S. */
(() => {
  const P = { claude: { name: 'Claude', by: 'Anthropic' }, gemini: { name: 'Gemini', by: 'Google' }, openai: { name: 'ChatGPT', by: 'OpenAI' } };
  const supported = (s) => !!s && 'slate_ai_provider' in s;
  const cur = () => (S.st && S.st.settings) || {};
  const prov = (s) => (P[s.slate_ai_provider] ? s.slate_ai_provider : 'none');
  const mode = (s) => (s.slate_ai_mode === 'api_key' ? 'api_key' : 'cli');
  /* the first-run item 'slate_ai' lists providers under the same ids as the setting (claude | gemini | openai | local); `cli` is the tool's command name (openai -> codex) */
  const prov1 = (p) => { const it = window.DITReady && DITReady.item('slate_ai'); return it && (it.providers || []).find((x) => x.id === p) || null; };

  function service(s) {
    const p = prov(s);
    if (p === 'none') return 'No AI is used. Slates the built-in reader cannot read wait for you to type them, or for a connected agent. Nothing leaves this Mac.';
    const by = P[p].by;
    return `When a slate cannot be read on this Mac, that one frame (a single picture of the clapperboard, nothing else from the clip) is sent to ${by}, ${mode(s) === 'cli' ? 'through the ' + P[p].name + ' command-line tool you are signed in with' : 'with your API key'}.`;
  }
  function cliHtml(p) {
    const pr = prov1(p), h = (pr && pr.how) || {}, nm = P[p].name + ' command-line tool';
    if (!pr) return `<div class="ai-box"><span class="chip warn">Not checked yet</span> <span class="small muted">Press Check to look for the ${esc(nm)} on this Mac.</span> <button type="button" class="btn" data-ai-check>Check</button></div>`;
    const st = pr.installed && pr.signed_in ? ['Found and signed in', 'ok'] : pr.installed ? ['Found, not signed in', 'warn'] : ['Not found on this Mac', 'bad'];
    const u = /^https?:\/\//i.test(h.url || '') ? h.url : '';
    return `<div class="ai-box"><span class="chip ${st[1]}">${st[0]}</span> <span class="small muted">${esc(nm)}${pr.version ? ' ' + esc(pr.version) : ''}${pr.found_at ? ' at ' + esc(pr.found_at) : ''}</span>
      ${pr.usable ? '' : `<p class="small">${esc(pr.installed ? 'Open Terminal, type ' + (pr.cli || pr.id) + ' and sign in once, then press Check.' : (h.note || 'Install it, sign in once, then press Check.'))}${u && !pr.installed ? ` <a class="btn" href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(h.label || 'Get the ' + nm)}<span class="vh"> (opens in a new tab)</span></a>` : ''}</p>`}
      <button type="button" class="btn" data-ai-check>Check</button></div>`;
  }
  function html(s, ro) {
    if (!supported(s)) return '';
    const p = prov(s), m = mode(s), dis = ro ? 'disabled' : '', set = !!(s.slate_ai_key_set && s.slate_ai_key_set[p]);
    const opt = (v, l) => `<label class="ai-opt"><input type="radio" name="ai-p" value="${v}" ${p === v ? 'checked' : ''} ${dis}><span>${l}</span></label>`;
    return `<div class="rule" id="sl-ai"><div class="ai"><h4>Slate reading AI</h4>
      <p class="small muted">Pick the AI you already use. It reads the slates the built-in reader cannot. Its answer fills only empty fields and is marked with the AI's name.</p>
      <div id="ai-msg" class="note" role="status" hidden></div>
      <fieldset class="ai-pick"><legend class="small muted">Which AI</legend><div class="ai-row">${opt('none', 'None')}${opt('claude', 'Claude')}${opt('gemini', 'Gemini')}${opt('openai', 'ChatGPT')}</div></fieldset>
      ${p === 'none' ? '' : `<fieldset class="ai-pick"><legend class="small muted">How to connect to ${esc(P[p].name)}</legend><div class="ai-row">
        <label class="ai-opt"><input type="radio" name="ai-m" value="cli" ${m === 'cli' ? 'checked' : ''} ${dis}><span>Its command-line tool (CLI)</span></label>
        <label class="ai-opt"><input type="radio" name="ai-m" value="api_key" ${m === 'api_key' ? 'checked' : ''} ${dis}><span>An API key</span></label></div></fieldset>
        ${m === 'cli' ? cliHtml(p) : `<div class="ai-box"><label class="f">${esc(P[p].name)} API key<input id="ai-key" type="password" autocomplete="off" spellcheck="false" placeholder="${set ? 'A key is saved. Paste a new one to replace it.' : 'Paste your key'}" ${dis}></label>
          <button type="button" class="btn pri" data-ai-save ${dis}>Save key</button>${set ? ' <button type="button" class="btn dng" data-ai-rm ' + dis + '>Remove key</button>' : ''}
          <p class="small muted">${set ? '<span class="chip ok">Key saved</span> ' : ''}The key is stored in this Mac's Keychain only. It is never written to a file or shown again.</p></div>`}
        <div class="ai-box"><label class="f">Model (optional)<input id="ai-model" value="${esc(s.slate_ai_model || '')}" placeholder="Leave empty for the default" maxlength="80" autocomplete="off" ${dis}></label></div>
        <div class="ai-box"><button type="button" class="btn" data-ai-test ${dis}>Test with a sample slate</button><span id="ai-res" class="ai-res small" role="status" aria-live="polite"></span></div>`}
      <p class="ai-svc small" id="ai-svc"><b>Where the slate goes.</b> ${esc(service(s))}</p></div></div>`;
  }
  function bind(host) {
    if (!host) return;
    const say = (t, k) => KIT.say($('#ai-msg', host), t, k);
    const redraw = () => { const keep = document.activeElement && document.activeElement.name; host.outerHTML = html(cur(), S.ro); const n = $('#sl-ai'); bind(n); if (keep) { const f = $(`#sl-ai [name="${keep}"]:checked`) || $(`#sl-ai [name="${keep}"]`); if (f) f.focus({ preventScroll: true }); } };
    const save = async (patch, ok, back) => {
      try { await api('/settings', patch); await poll(); redraw(); const n = $('#ai-msg'); KIT.say(n, ok, 'ok'); if (back) KIT.undo(ok.replace(/\.$/, '') + '.', async () => { await api('/settings', back); await poll(); redraw(); }); }
      catch (e) { say('Not saved: ' + e.message, 'bad'); redraw(); }
    };
    host.addEventListener('change', (e) => {
      const t = e.target, s = cur();
      if (t.name === 'ai-p') { const v = t.value, old = prov(s); if (v === old) return; save({ slate_ai_provider: v }, v === 'none' ? 'No AI will read slates.' : P[v].name + ' will read slates the built-in reader cannot.', { slate_ai_provider: old }); }
      else if (t.name === 'ai-m') { const old = mode(s); save({ slate_ai_mode: t.value }, t.value === 'cli' ? 'Using the command-line tool.' : 'Using an API key.', { slate_ai_mode: old }); }
      else if (t.id === 'ai-model') save({ slate_ai_model: t.value.trim() }, t.value.trim() ? 'Model set to ' + t.value.trim() + '.' : 'Using the default model.');
    });
    host.addEventListener('click', async (e) => {
      const b = e.target.closest('button'); if (!b) return; const p = prov(cur());
      if (b.dataset.aiCheck !== undefined) { b.disabled = true; b.textContent = 'Checking...'; if (window.DITReady) await DITReady.load(); redraw(); return; }
      if (b.dataset.aiSave !== undefined) {
        const k = $('#ai-key', host).value.trim(); if (!k) return say('Paste your key first.', 'bad');
        try { await api('/slates/ai/key', { provider: p, key: k }); $('#ai-key', host).value = ''; await poll(); redraw(); KIT.say($('#ai-msg'), 'Key saved in this Mac\'s Keychain.', 'ok'); } catch (x) { say('The key was not saved: ' + x.message, 'bad'); }
        return;
      }
      if (b.dataset.aiRm !== undefined) { try { await api('/slates/ai/key', { provider: p, key: '' }); await poll(); redraw(); KIT.say($('#ai-msg'), 'Key removed from this Mac\'s Keychain.', 'ok'); } catch (x) { say('The key was not removed: ' + x.message, 'bad'); } return; }
      if (b.dataset.aiTest !== undefined) {
        const out = $('#ai-res', host); b.disabled = true; b.setAttribute('aria-busy', 'true'); out.className = 'ai-res small'; out.textContent = 'Sending a sample slate to ' + P[p].by + '...';
        try {
          const r = await api('/slates/ai/test', {}), f = r.fields || {};
          const v = [['scene', 'Scene'], ['shot', 'Shot'], ['take', 'Take'], ['roll', 'Roll'], ['camera', 'Camera']].filter(([k]) => f[k] != null && f[k] !== '').map(([k, l]) => `${l} ${f[k]}`).join(' · ');
          out.className = 'ai-res small ' + (r.ok ? 'okc' : 'badc');
          out.textContent = r.ok ? `It works. ${P[p].name} read ${v || 'the sample'}${r.confidence != null ? ' (' + Math.round(r.confidence * 100) + '% sure)' : ''}.${r.note ? ' ' + r.note : ''}` : `The test did not work. ${r.note || 'No answer from ' + P[p].name + '.'}`;
        } catch (x) { out.className = 'ai-res small badc'; out.textContent = 'The test did not work. ' + x.message; }
        b.disabled = false; b.removeAttribute('aria-busy');
      }
    });
  }
  window.DITSlateAI = { html, bind, supported, prov };
})();
