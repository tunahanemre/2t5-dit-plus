'use strict';
/* Group tab: single-machine mode, make a group, invite (code + QR), members, revoke, rotate. In-page messages only; owner actions work on this machine's own address. */
(() => {
  async function viewGroup() {
    const g = await api('/group'), single = g.mode === 'single';
    $('#main').innerHTML = `${window.DITReady && DITReady.need('group') ? `<div class="note rdy-inline">${DITReady.need('group')} <span class="muted">Group sync cannot work without it.</span></div>` : ''}<h2 class="sec">${single ? 'Single machine' : 'Group ' + esc(g.group_id) + ' · key epoch ' + g.epoch}</h2><div id="gmsg" class="note" hidden></div>
      <div class="panel">${single ? 'This machine works on its own: nothing is shared. Make it a group to add more machines (no cloud: they reach each other over Tailscale, the LAN or a hotspot).<div class="row"><input id="gname" aria-label="Name of this machine" placeholder="name of this machine"><input id="gurl" aria-label="Address of this machine" placeholder="its address, e.g. 100.64.0.1:2560"><button class="btn pri" id="gmake">Make a group</button></div>'
        : `<div class="row"><button class="btn pri" id="ginv">Invite a machine</button><button class="btn" id="grot">Rotate the group secret</button></div><div id="gcode"></div>`}</div>
      ${single ? '<div class="panel"><b>Join a group</b><div class="row"><input id="jk" aria-label="Address of the machine that made the group" placeholder="address of the machine that made the group, e.g. 100.64.0.1:2560"><input id="jc" aria-label="Join code" placeholder="join code"><input id="jn" aria-label="Name of this machine, joining" placeholder="name of this machine"><input id="ju" aria-label="Address of this machine, joining" placeholder="address of this machine, e.g. 100.64.0.2:2560"><button class="btn" id="jgo">Join</button></div></div>' : ''}
      <h2 class="sec">Members</h2><table><tr><th>Slot</th><th>Name</th><th>Address</th><th>Joined</th><th>Last seen</th><th></th></tr>${(g.members || []).map((m) => `<tr><td>${m.slot}</td><td>${esc(m.name)}</td><td>${esc(m.url || '')}</td><td>${esc(m.joined)}</td><td>${esc(m.last_seen || '')}</td>
        <td>${m.revoked_at ? 'revoked ' + esc(m.revoked_at) : (m.slot === g.this_slot ? 'this machine' : `<button class="btn" data-rev="${m.slot}">Revoke</button>`)}</td></tr>`).join('') || '<tr><td colspan="6" class="muted">No members: this is a single machine.</td></tr>'}</table>`;
    const say = (t, bad) => { const m = $('#gmsg'); m.hidden = false; m.className = 'note ' + (bad ? 'bad' : 'ok'); m.textContent = t; };
    const run = async (path, body, ok) => { try { const r = await api(path, body); say(ok); return r; } catch (e) { say(e.message, true); } };
    const on = (id, f) => { const e = $(id); if (e) e.addEventListener('click', f); };
    on('#gmake', async () => { if (await run('/group/make', { name: $('#gname').value, url: $('#gurl').value }, 'Group made.')) viewGroup(); });
    on('#ginv', async () => { const r = await run('/group/invite', { url: ((g.members.find((m) => m.slot === g.this_slot)) || g.members[0] || {}).url }, 'Code made: single use, valid 10 minutes.'); if (r) $('#gcode').innerHTML = `<p>Code <b class="mono">${esc(r.code)}</b> (expires in ${Math.round(r.expires_in / 60)} min)</p><div style="width:180px">${r.qr_svg}</div>`; });
    on('#grot', async () => { if (await run('/group/rotate', {}, 'Secret rotated: members re-key from here.')) viewGroup(); });
    on('#jgo', async () => { if (await run('/group/accept', { keeper: /^https?:/.test($('#jk').value) ? $('#jk').value : 'http://' + $('#jk').value, code: $('#jc').value, name: $('#jn').value, url: $('#ju').value }, 'Joined.')) viewGroup(); });
    $$('[data-rev]').forEach((b) => b.addEventListener('click', async () => { if (await run('/group/revoke', { slot: +b.dataset.rev }, 'Revoked.')) viewGroup(); }));
  }
  if (typeof VIEWS !== 'undefined') VIEWS.group = viewGroup;
})();
