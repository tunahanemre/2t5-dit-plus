'use strict';
/* Agents tab: everything an agent did through the door (dit, the read-only agent), newest first, with Undo where an action can be undone.
   In-page messages only, never a native confirm dialog. Uses $, esc, api, toast, VIEWS from app.js. */
(() => {
  async function viewAgents() {
    const j = await (await fetch('/api/door/read/door_log?n=100')).json();
    const rows = j.log || [];
    $('#main').innerHTML = `<h2 class="sec">What agents did</h2><div id="dmsg" class="note" hidden></div>
      <table><tr><th>When</th><th>Agent</th><th>Action</th><th>Result</th><th></th></tr>${rows.map((r) => `<tr><td>${esc(r.ts)}</td><td>${esc(r.agent)}</td><td>${esc(r.verb)}</td>
      <td class="${r.outcome.startsWith('refused') ? 'bad' : ''}">${esc(r.outcome)}</td><td>${r.undo ? `<button class="btn" data-undo="${esc(r.undo)}">Undo</button>` : ''}</td></tr>`).join('') || '<tr><td colspan="5" class="muted">Nothing yet.</td></tr>'}</table>`;
    $$('[data-undo]').forEach((b) => b.addEventListener('click', async () => {
      const m = $('#dmsg');
      try { await api(b.dataset.undo.replace(/^\/api/, ''), {}); m.hidden = false; m.className = 'note ok'; m.textContent = 'Undone.'; setTimeout(viewAgents, 600); }
      catch (e) { m.hidden = false; m.className = 'note bad'; m.textContent = 'Could not undo: ' + e.message; }
    }));
  }
  if (typeof VIEWS !== 'undefined') VIEWS.agents = viewAgents;
})();
