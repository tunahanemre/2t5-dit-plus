'use strict';
/* Clips (Library), rounds 5 and 6: one calm row per clip (thumbnail, name, camera, timecode, codec, verify chips, the slate values that are set, Flag and Rating),
   click a row to open its editor (scene, shot, take, episode, label, caption, comment), plus a bulk set for the clips ticked and a grid view. Every edit is saved at once (POST /api/clip/fields, bulk: /api/clip/fields/bulk), the newest edit of a field wins on the server,
   and each row says which Mac last changed what. In-page messages and Undo only - no native dialog. Uses $, $$, esc, api, fb, KIT, VIEWS. */
(() => {
  const LABELS = ['Red', 'Orange', 'Yellow', 'Green', 'Blue', 'Purple', 'Pink', 'Grey'];      /* the STORED values (DB / API / the other Mac): never renamed */
  const SHOWN = (x) => (x === 'Grey' ? 'Gray' : x);                                           /* what the person reads: US spelling (2026-11-09) */
  const TXT = [['scene', 'Scene', 's'], ['shot', 'Shot', 's'], ['take', 'Take', 's'], ['episode', 'Episode', 's']];
  const NAMES = { scene: 'Scene', shot: 'Shot', take: 'Take', episode: 'Episode', roll: 'Roll', camera: 'Camera', flag: 'Flag', label: 'Label', rating: 'Rating', caption: 'Caption', comment: 'Comment' };
  const SHORT = { scene: 'Sc', shot: 'Sh', take: 'Tk', roll: 'Roll', camera: 'Cam', episode: 'Ep' };
  const L = { clips: [], view: [], sel: new Set(), open: new Set(), last: -1, who: {}, me: 0, group: false, q: '', grid: false, kind: 'all', under: new Set(), dk: null, dkh: null, wait: false, pend: null, busy: new Set(), limit: 300, total: 0 };
  const key = (c) => c.job_id + '|' + c.rel;
  const val = (c, f) => { const e = (c.user || {})[f]; return e && e.v != null ? e.v : (f === 'rating' ? 0 : f === 'flag' ? false : ''); };

  /* ---------- agents fill unreadable slates ----------
     A value's source is 'typed' (the server may leave src off), 'slate' or 'agent:<name>'. Setting slate_agent_fill (default on); when it is off nothing new is shown:
     no suggestion, no "waiting" count. Values an agent already filled keep their mark (honest provenance) and their Undo. */
  const AGF = ['scene', 'shot', 'take', 'roll', 'camera'];                                   // the slate fields that carry a source
  const agentOn = () => !!(S.st && S.st.settings && 'slate_agent_fill' in S.st.settings && S.st.settings.slate_agent_fill !== false);
  const srcAgent = (e) => (e && typeof e.src === 'string' && e.src.indexOf('agent:') === 0 ? e.src.slice(6) || 'agent' : '');
  const agentFields = (c) => AGF.filter((f) => srcAgent((c.user || {})[f]) && val(c, f) !== '');
  const agentNames = (c) => [...new Set(agentFields(c).map((f) => srcAgent(c.user[f])))];
  const cid = (c) => c.clip_id || (c.job_id + '~' + encodeURIComponent(c.rel));
  const sugText = (s) => { const f = (s && s.fields) || {}; return [...AGF, 'episode'].filter((k) => f[k] != null && f[k] !== '').map((k) => `${SHORT[k]} ${f[k]}`).join(' · '); };
  const noVals = (c) => !['scene', 'shot', 'take'].some((f) => val(c, f) !== '');
  /* a slate that was found but not read, nothing typed, and no suggestion yet: it waits for an agent (the server's own list wins when it sends one) */
  const waiting = (c) => { if (!agentOn() || c.kind === 'sound') return false; if (L.pend && L.pend.set) return L.pend.set.has(key(c)); return !!(c.slate && c.slate.unread && noVals(c) && !(c.suggestion && c.suggestion.fields)); };
  const waitN = () => (L.pend && typeof L.pend.n === 'number' ? L.pend.n : L.clips.filter(waiting).length);
  const macOnline = () => !S.down &&!(L.pend && L.pend.online === false);
  /* the small "agent" mark: a filled square tag, never confused with the dashed "from slate" chip */
  const agTag = (name) => `<small class="ag" title="Filled by agent ${esc(name)}">agent</small>`;

  /* "changed on <Mac>": the fields grouped by the Mac that last wrote them, newest group first; agent fills say which agent */
  function byLine(c) {
    const g = {};
    Object.entries(c.user || {}).forEach(([f, e]) => {
      if (!e || !e.ts) return;
      const ag = srcAgent(e), k = JSON.stringify([ag ? 'a' : e.src === 'slate' ? 's' : 'm', ag, e.by == null ? 0 : e.by]);
      const x = g[k] = g[k] || { f: [], ts: '' }; x.f.push(NAMES[f] || f); if (e.ts > x.ts) x.ts = e.ts;
    });
    const parts = Object.entries(g).sort((a, b) => (a[1].ts < b[1].ts ? 1 : -1)).slice(0, 2);
    if (!parts.length) return '';
    return parts.map(([k, x]) => { const [t, ag, by] = JSON.parse(k), when = ` · ${esc(KIT.ago(x.ts))}`;
      if (t === 'a') return `${esc(x.f.join(', '))} filled by agent <b>${esc(ag)}</b>${when}`;
      return `${esc(x.f.join(', '))} ${t === 's' ? 'read from the slate' : 'changed'} on <b>${esc(macName(+by))}</b>${when}`; }).join(' &nbsp;|&nbsp; ');
  }
  const macName = (slot) => { if (!L.group) return 'this Mac'; const n = L.who[slot]; return slot === L.me ? (n ? n + ' (this Mac)' : 'this Mac') : (n || 'Mac ' + slot); };

  const cname = (c) => c.name || String(c.rel || '').split('/').pop();
  /* the slate values that are set, as read-only chips on the closed row */
  function chipsHtml(c) {
    const out = [];
    [['scene', 'Scene'], ['shot', 'Shot'], ['take', 'Take'], ['roll', 'Roll'], ['camera', 'Camera'], ['episode', 'Episode']].forEach(([f, l]) => {
      const v = val(c, f); if (v === '') return;
      const e = (c.user || {})[f] || {}, fs = e.src === 'slate', ag = srcAgent(e);   // a value read from the clapperboard or filled by an agent says so; typing over it removes the mark
      if (ag) return out.push(`<span class="chip val fa" title="Filled by agent ${esc(ag)}. Click Edit to correct it: what you type is yours.">${l} ${esc(v)} ${agTag(ag)}</span>`);
      out.push(`<span class="chip val${fs ? ' fs' : ''}"${fs ? ` title="From the slate (${Math.round((e.conf || 0) * 100)}% sure). Click Edit to correct it."` : ''}>${l} ${esc(v)}${fs ? ' <small>from slate</small>' : ''}</span>`);
    });
    const lab = val(c, 'label'); if (lab) out.push(`<span class="chip val"><i class="dot c-${esc(lab)}"></i>${esc(SHOWN(lab))}</span>`);
    if (c.decode && c.decode.state && c.decode.state !== 'ok') out.push(`<span class="chip val ${c.decode.state === 'failed' ? 'bad' : 'warn'}" title="${esc(c.decode.message || c.decode.why || '')}">Decode: ${esc(String(c.decode.state).replace('_', ' '))}</span>`);   /* shown when the library payload carries the clip's decode result (card safety B.2); the per-card list is in the clearance drawer */
    const cap = val(c, 'caption'); if (cap) out.push(`<span class="chip val" title="${esc(cap)}">${esc(cap.length > 40 ? cap.slice(0, 40) + '...' : cap)}</span>`);
    if (val(c, 'comment')) out.push('<span class="chip val">Comment</span>');
    if (window.DITSync) out.push(DITSync.qc(c));                          // sound QC chips and flags (sync.js)
    return out.join('');
  }
  /* the frame a slate was read from, as a small chip on the row: click it to correct the values */
  function slateChip(c) {
    const s = c.slate; if (!s || !s.thumb) return '';
    const v = ['scene', 'shot', 'take'].map((f) => { const e = (c.user || {})[f]; return e && e.v ? f[0].toUpperCase() + f.slice(1) + ' ' + e.v : ''; }).filter(Boolean).join(' ');
    const unread = !v && s.unread;           // a slate was seen, nothing was sure enough to write: say so, never a guess
    const ags = agentNames(c), wait = unread && waiting(c);
    const anySlate = AGF.some((f) => ((c.user || {})[f] || {}).src === 'slate' && val(c, f) !== '');
    const sf = ags.length ? `<span class="sf ag">${anySlate ? 'slate + agent' : 'filled by agent'}</span>` : `<span class="sf">from slate</span>`;
    return `<button type="button" class="slate${unread ? ' unread' : ''}" data-slate title="${unread ? "A clapperboard was found but could not be read with enough certainty. Click to type scene / shot / take from the frame." : ags.length ? 'Filled by agent ' + esc(ags.join(', ')) + ' from the clapperboard frame. Click to correct it.' : 'Read from the clapperboard. Click to correct it.'}"><img alt="" loading="lazy" src="/api/thumb/${c.job_id}/${encodeURIComponent(c.rel)}?kind=slate"><span>${unread ? `<span class="sv">Slate found, couldn't read</span>${wait ? ' <span class="sf wt">waiting for an agent</span>' : ''}` : `<span class="sv">${esc(v || 'Slate')}</span> ${sf}`}</span></button>`;
  }
  /* what sits next to the slate chip: the agent's suggestion (Accept / Dismiss + its note) and, once an agent filled something, "Undo agent fill".
     Nothing at all when the setting is off and no agent filled anything. */
  function agentBlock(c) {
    const out = [], busy = L.busy.has(key(c)) ? ' disabled aria-busy="true"' : '', ro = S.ro ? ' disabled' : '', sg = c.suggestion;
    if (agentOn() && sg && sg.fields && sugText(sg) && noVals(c)) {
      const who = sg.agent || 'agent';
      out.push(`<div class="sug" role="group" aria-label="Agent suggestion"><div class="sug-t"><span class="ag">agent</span><span>Agent suggests <b>${esc(sugText(sg))}</b></span></div>
        ${sg.note ? `<div class="sug-n small">${esc(sg.note)}</div>` : ''}<div class="sug-w small muted">From ${esc(who)}. Nothing is filled until you accept.</div>
        <div class="sug-b"><button type="button" class="btn pri" data-sug-accept${busy}${ro}>Accept</button><button type="button" class="btn" data-sug-dismiss${busy}${ro}>Dismiss</button></div></div>`);
    }
    if (agentFields(c).length) out.push(`<button type="button" class="btn ghost ua" data-undo-agent title="Remove what ${esc(agentNames(c).join(', '))} filled in. Values you typed stay."${busy}${ro}>Undo agent fill</button>`);
    return `<div class="agz" data-agz>${out.join('')}</div>`;
  }
  /* the "who filled this" chip of the slate section (editor and drawer) */
  function provChip(c) {
    const ags = agentNames(c), sl = c.slate || {};
    if (!ags.length && sl.unread && noVals(c)) return `<span class="chip val">couldn't read${agentOn() && waiting(c) ? ' · waiting for an agent' : ''}</span>`;
    const a = ags.length ? `<span class="chip val fa">filled by agent ${esc(ags.join(', '))}</span>` : '';
    const anySlate = AGF.some((f) => ((c.user || {})[f] || {}).src === 'slate' && val(c, f) !== '');
    const s = (!ags.length || anySlate) ? `<span class="chip val fs">from slate${sl.conf != null ? ' · ' + Math.round(sl.conf * 100) + '% sure' : ''}</span>` : '';
    return (anySlate || !ags.length ? s : '') + a;
  }
  function editorHtml(c) {
    const ro = S.ro ? 'disabled' : '', lab = val(c, 'label');
    return `<div class="cl-ed"><div class="cl-f">${TXT.map(([f, l]) => `<label class="f${srcAgent((c.user || {})[f]) && val(c, f) !== '' ? ' fa' : ''}">${l}${srcAgent((c.user || {})[f]) && val(c, f) !== '' ? ' ' + agTag(srcAgent(c.user[f])) : ''}<input class="s" data-f="${f}" value="${esc(val(c, f))}" ${ro} maxlength="60" autocomplete="off"></label>`).join('')}
        <label class="f">Label<select data-f="label" ${ro}><option value="">No label</option>${LABELS.map((x) => `<option value="${x}" ${x === lab ? 'selected' : ''}>${SHOWN(x)}</option>`).join('')}</select></label>
        <label class="f fl">Caption<input data-f="caption" value="${esc(val(c, 'caption'))}" ${ro} maxlength="2000"></label>
        <label class="f fl">Comment<input data-f="comment" value="${esc(val(c, 'comment'))}" ${ro} maxlength="2000"></label></div>
      <div class="cl-by" data-by aria-live="polite">${byLine(c)}</div>${slateHtml(c)}${window.DITSync ? DITSync.detail(c) : ''}</div>`;
  }
  /* the frame a slate was read from, and the other things read from it (roll, camera, date ...) */
  function slateHtml(c) {
    const s = c.slate; if (!s) return '';
    const more = Object.entries(s.fields || {}).filter(([f]) => !['scene', 'shot', 'take'].includes(f)).map(([f, v]) => `${esc(f)} ${esc(v)}`).join(' · ');
    const at = s.t == null ? '' : ` at ${Math.floor(s.t / 60)}:${String(Math.floor(s.t % 60)).padStart(2, '0')} (${s.region === 'tail' ? 'end of clip' + (s.upside_down ? ', upside down' : '') : 'start of clip'})`;
    return `<div class="cl-slate">${s.thumb ? `<img alt="Slate frame" loading="lazy" src="/api/thumb/${c.job_id}/${encodeURIComponent(c.rel)}?kind=slate">` : ''}
      <div class="small muted">${agentFields(c).length ? `Slate found${at}, not read with enough certainty. Filled by agent ${esc(agentNames(c).join(', '))} from this frame; correct it if it is wrong.`
        : s.unread && !Object.keys(s.fields || {}).length ? `Slate found${at}, but not read with enough certainty, so nothing was filled in. ${agentOn() ? 'An agent may fill or suggest it. Or type' : 'Type'} scene / shot / take from this frame.` : `Slate read${at}${s.conf != null ? `, ${Math.round(s.conf * 100)}% sure` : ''}.`}${more ? `<br>Also on the slate: ${more}` : ''}</div></div>`;
  }
  function rowHtml(c, i) {
    if (L.grid && window.DITClips2) return DITClips2.card(c, i);                                     // CLIPS2: the short grid card (ui/clips2.js)
    const k = key(c), ro = S.ro ? 'disabled' : '', rate = val(c, 'rating'), isOpen = L.open.has(k);
    const tech = c.kind === 'sound' && c.sound ? [c.sound.rate && c.sound.rate + ' Hz', c.sound.bits && c.sound.bits + ' bit', c.sound.channels && c.sound.channels + ' ch', c.tc && 'TC ' + c.tc].filter(Boolean).join(' · ')
      : [c.codec, c.res, c.fps && c.fps + ' fps' + (c.fps_flag ? ' (not ' + (c.fps_expected || 'the project rate') + ')' : ''), c.tc].filter(Boolean).join(' · ');
    const cps = Object.entries(c.copies || {}).map(([r, s]) => `<span class="chip ${s === 'verified' ? 'ok' : 'warn'}">${esc(r)} ${esc(s)}</span>`).join('');
    const snd = c.kind === 'sound', cl = camLetter(c.camera), l0 = c.link && c.link.links && c.link.links[0], D = window.DITSync;
    const who = snd ? [c.sound && c.sound.recorder && ((c.sound.recorder.make || '') + ' ' + (c.sound.recorder.model || '')).trim(), c.card].filter(Boolean) : [c.camera, c.card].filter(Boolean);
    const swatch = snd ? (l0 && D ? `<i class="sw ${D.pc(l0.group)}" title="Pair color"></i>` : '') : (cl ? `<i class="sw cam-${cl}" title="Camera ${cl}"></i>` : '');
    const thumb = snd && D ? D.wave(c) : c.thumb ? `<img class="th" alt="" loading="lazy" src="/api/thumb/${c.job_id}/${encodeURIComponent(c.rel)}">` : '<span class="th"></span>';
    return `<article class="clr ${snd ? 'snd' : 'vid'}${cl ? ' cam-' + cl : ''}${L.sel.has(k) ? ' sel' : ''}${isOpen ? ' open' : ''}${snd && L.under.has(k) ? ' under' : ''}${snd && c.link && c.link.links && c.link.links.some((x) => /^camera-wav/.test(x.method || '')) ? ' camwav' : ''}" data-k="${esc(k)}" data-i="${i}" data-kind="${esc(c.kind || 'video')}">
      <div class="sel0"><input type="checkbox" data-sel aria-label="Select ${esc(cname(c))}" ${L.sel.has(k) ? 'checked' : ''}></div>
      ${thumb}
      <div class="cl-id"><div class="nm"><button type="button" class="nmb" data-drawer title="Open the details of this ${snd ? 'sound file' : 'clip'}"><b>${esc(cname(c))}</b></button>${c.parts > 1 ? ` <span class="chip">${c.parts} ${c.take === 'chapters' ? 'chapters' : 'parts'}</span>` : ''}${D ? D.pill(c) : ''}</div>
        <div class="small muted meta">${swatch}${esc(who.join(' · '))}</div><div class="small muted">${esc(tech)}</div>${snd && D ? D.tracks(c) : ''}${snd ? '<div class="cl-play"></div>' : ''}
        ${snd ? '' : slateChip(c) + agentBlock(c)}${D ? D.linkLine(c) : ''}<div class="chips">${cps}<span data-chips style="display:contents">${chipsHtml(c)}</span>${window.DITLocate ? DITLocate.listChips(c) : ''}</div></div>
      <div class="cl-act"><button type="button" class="flagb" data-flag aria-pressed="${val(c, 'flag') ? 'true' : 'false'}" ${ro}>${val(c, 'flag') ? 'Flagged' : 'Flag'}</button>
        <span class="stars" role="group" aria-label="Rating">${[1, 2, 3, 4, 5].map((n) => `<button type="button" data-rate="${n}" aria-pressed="${n <= rate}" aria-label="${n} star${n > 1 ? 's' : ''}" ${ro}>&#9733;</button>`).join('')}</span>
        ${snd ? '' : '<button type="button" class="btn ghost" data-play-clip title="Play this clip (Space)">Play</button>'}<button type="button" class="btn ghost" data-drawer>Details</button><button type="button" class="btn ghost" data-open aria-expanded="${isOpen}">${isOpen ? 'Close' : 'Edit'}</button></div>
      ${isOpen ? editorHtml(c) : ''}</article>`;
  }
  /* video and sound as equals: each sound file sits right under the first video it is linked to, unpaired sound at the end */
  function arrange(clips) {
    const kk = new Map(clips.map((c) => [key(c), c])), placed = new Set(), out = []; L.under = new Set();
    clips.forEach((c) => {
      if (c.kind === 'sound') return;
      out.push(c);
      ((c.link && c.link.links) || []).forEach((l) => { const sk = l.other.job_id + '|' + l.other.rel, s = kk.get(sk); if (s && !placed.has(sk)) { placed.add(sk); L.under.add(sk); out.push(s); } });
    });
    clips.forEach((c) => { if (c.kind === 'sound' && !placed.has(key(c))) out.push(c); });
    return out;
  }
  const waitOn = () => L.wait && agentOn();
  const visible = () => { L.under = new Set(); if (waitOn()) return L.clips.filter(waiting); return L.kind === 'sound' ? L.clips.filter((c) => c.kind === 'sound') : L.kind === 'video' ? L.clips.filter((c) => c.kind !== 'sound') : arrange(L.clips); };
  const KINDS = [['all', 'All'], ['video', 'Video'], ['sound', 'Sound'], ['match', 'Match']];
  /* the line above the "Waiting for an agent" list, and its empty state: while the Mac is offline nothing can be filled, so it says the clips wait until it is back */
  const waitNote = () => `<div class="wait-note" role="status"><span class="ag">agent</span><span>${macOnline() ? 'An agent fills these, or suggests values for you to accept, when it is connected.' : 'This Mac is offline. These slates wait until it is online again; nothing is lost.'}</span>${window.DITReady ? DITReady.need('agents') : ''}</div>`;
  const kindEmpty = () => (waitOn() ? (macOnline() ? 'Nothing is waiting for an agent. Slates that cannot be read show up here.' : 'Nothing to show while this Mac is offline. Unreadable slates will wait until it is online again.')
    : L.q ? `No clips match &ldquo;${esc(L.q)}&rdquo;. <button class="btn" data-lclear>Clear search</button>`
    : L.kind === 'sound' ? 'No sound files yet. Plug in the recorder card: it is offloaded like any other card and matched to the video by itself.' : L.kind === 'video' ? 'No video clips yet. They appear here after the first offload.' : 'No clips yet. They appear here after the first offload.');

  const find = (k) => L.clips.find((c) => key(c) === k);
  const rowOf = (c) => { const q = `.clr[data-k="${CSS.escape(key(c))}"]`; let r = $(q); if (!r && L.rest) { L.rest(true); r = $(q); } return r; };      /* INSTANT: a row not drawn yet (the list is drawn in slices) is drawn now */
  function redraw(c) { const row = rowOf(c); if (row) row.outerHTML = row.hasAttribute('data-cc') && window.DITClips2 ? DITClips2.redraw(c, +row.dataset.i, row) : rowHtml(c, +row.dataset.i); }
  function patchRow(c) {
    const row = rowOf(c); if (!row) return;
    if (row.hasAttribute('data-cc') && window.DITClips2) { DITClips2.patch(row, c); return; }       // CLIPS2: a grid card is patched in place
    const by = $('[data-by]', row); if (by) by.innerHTML = byLine(c);
    $('[data-chips]', row).innerHTML = chipsHtml(c);
    const sl = $('.slate', row); if (sl) { const h = document.createElement('div'); h.innerHTML = slateChip(c); if (h.firstElementChild) sl.replaceWith(h.firstElementChild); }   // its label follows who filled the values
    const az = $('[data-agz]', row); if (az) az.outerHTML = agentBlock(c);
    TXT.forEach(([f]) => { const inp = $(`[data-f="${f}"]`, row), lb = inp && inp.closest('label'); if (!lb) return; const a = val(c, f) !== '' && srcAgent((c.user || {})[f]); lb.classList.toggle('fa', !!a); $$('small.ag', lb).forEach((x) => x.remove()); if (a) inp.insertAdjacentHTML('beforebegin', ' ' + agTag(a)); });
    const fl = $('[data-flag]', row); fl.setAttribute('aria-pressed', !!val(c, 'flag')); fl.textContent = val(c, 'flag') ? 'Flagged' : 'Flag';
    $$('[data-rate]', row).forEach((b) => b.setAttribute('aria-pressed', +b.dataset.rate <= val(c, 'rating')));
  }
  /* "Label set to Green on A007_C042" */
  function say(c, field, v) {
    const n = cname(c), s = String(v == null ? '' : v);
    if (field === 'flag') return (v ? 'Flagged ' : 'Unflagged ') + n;
    if (field === 'rating') return v ? `Rating set to ${v} star${v > 1 ? 's' : ''} on ${n}` : `Rating cleared on ${n}`;
    if (s === '') return `${NAMES[field]} cleared on ${n}`;
    return `${NAMES[field]} set to ${s.length > 30 ? s.slice(0, 30) + '...' : s} on ${n}`;
  }
  /* one inline edit: save, update the row, offer Undo */
  async function edit(c, field, value) {
    const before = val(c, field), msg = $('#lmsg');
    if (String(before) === String(value)) return;
    try {
      const r = await api('/clip/fields', { job_id: c.job_id, rel: c.rel, fields: { [field]: value } });
      c.user = r.user; patchRow(c); KIT.say(msg, r.note || ''); if (window.DITPlayer) DITPlayer.refresh(c);
      KIT.undo(say(c, field, value) + '.', async () => { const r2 = await api('/clip/fields', { job_id: c.job_id, rel: c.rel, fields: { [field]: before } }); c.user = r2.user; if (S.view === 'library') redraw(c); if (window.DITPlayer) DITPlayer.refresh(c); });
    } catch (e) { KIT.say(msg, `${NAMES[field]} not saved on ${cname(c)}: ${e.message}`, 'bad'); redraw(c); }
  }

  /* the count of slates waiting for an agent comes from the server; an older server without the route just means we count here */
  async function pending() {
    L.pend = null; if (!agentOn()) return;
    try {
      const rp = await fetch('/api/door/slates/pending'), p = rp.ok ? await rp.json() : null;   // plain fetch: api() would turn a 403 into the page-wide read-only banner
      if (!p || typeof p !== 'object') return;
      const set = Array.isArray(p.clips) ? new Set(p.clips.map((x) => x.job_id + '|' + x.rel)) : null;
      L.pend = { n: typeof p.n === 'number' ? p.n : typeof p.count === 'number' ? p.count : set ? set.size : null, online: p.online, set };
    } catch (e) { L.pend = null; }
  }
  /* Accept / Dismiss a suggestion, or undo what an agent filled. Every result is an in-page message, Accept also offers Undo. */
  const AGR = { accept: 'accept-suggestion', dismiss: 'dismiss-suggestion', undo: 'undo-agent' };
  function repaintAgent(c, focusSel) {
    if (S.view !== 'library') return;
    if (waitOn()) { paintList(); const b = $('#lwait'); if (b && !b.hidden) b.focus({ preventScroll: true }); else { const q = $('#lq'); if (q) q.focus({ preventScroll: true }); } }
    else { redraw(c); const r = rowOf(c), t = r && ($(focusSel, r) || $('.nmb', r)); if (t) t.focus({ preventScroll: true }); paintBulk(); }
    if (L.dkh && L.dk === key(c) && window.DITSync) { const b = L.dkh.el.querySelector('.drw-body'), sc = b.scrollTop; L.dkh.set(dbody(c)); if (window.DITLocate) DITLocate.afterDrawer(L.dkh, c); b.scrollTop = sc; }
    if (window.DITPlayer) DITPlayer.refresh(c);
  }
  async function agentAct(c, what) {
    const k = key(c), n = cname(c), sg = c.suggestion; if (L.busy.has(k) || S.ro) return;
    L.busy.add(k); redraw(c);
    try {
      const r = await api(`/clip/${cid(c)}/slate/${AGR[what]}`, {});
      if (r.user) c.user = r.user;
      c.suggestion = what === 'undo' ? ('suggestion' in r ? r.suggestion : c.suggestion) : null;
      L.busy.delete(k); await pending();
      if (!r.user) { await load(); return; }                               // the server sent no new values: take the truth from the library
      repaintAgent(c, what === 'accept' ? '[data-undo-agent]' : '[data-slate]');
      if (what === 'accept') KIT.undo(`${(sg && sg.agent) || 'Agent'} filled ${sugText(sg)} on ${n}.`, async () => { const u = await api(`/clip/${cid(c)}/slate/undo-agent`, {}); if (u.user) c.user = u.user; if ('suggestion' in u) c.suggestion = u.suggestion; await pending(); repaintAgent(c, '[data-slate]'); });
      else toast(what === 'dismiss' ? `Suggestion dismissed on ${n}. The agent can suggest again.` : `Agent fill undone on ${n}. What you typed is unchanged.`);
    } catch (e) {
      L.busy.delete(k); toast(`${what === 'accept' ? 'Not accepted' : what === 'dismiss' ? 'Not dismissed' : 'Agent fill not undone'} on ${n}: ${e.message}`, 6000); if (S.view === 'library') redraw(c);
    }
  }
  /* click on the agent buttons, in a row or in the drawer; true when it was one of ours */
  function agentClick(b, c) {
    if (!b || !c) return false;
    if (b.dataset.sugAccept !== undefined) { agentAct(c, 'accept'); return true; }
    if (b.dataset.sugDismiss !== undefined) { agentAct(c, 'dismiss'); return true; }
    if (b.dataset.undoAgent !== undefined) { agentAct(c, 'undo'); return true; }
    return false;
  }

  /* ---------- bulk (CLIPS2: the form lives in the selection drawer, ui/clips2.js; this applies it) ---------- */
  async function bulkApply() {
    const f = {};
    $$('[data-b]').forEach((x) => { const v = x.value.trim ? x.value.trim() : x.value; if (v === '') return; const k = x.dataset.b; f[k] = k === 'flag' ? v === '1' : k === 'label' ? (v === '__none' ? '' : v) : k === 'rating' ? +v : v; });
    $$('[data-bclear]').forEach((x) => { if (x.checked) f[x.dataset.bclear] = ''; });
    const msg = $('#bmsg');
    if (!Object.keys(f).length) return KIT.say(msg, 'Fill in at least one box first.', 'bad');
    const chosen = [...L.sel].map(find).filter(Boolean);
    const prev = chosen.map((c) => ({ c, old: Object.fromEntries(Object.keys(f).map((k) => [k, val(c, k)])) }));
    try {
      const r = await api('/clip/fields/bulk', { clips: chosen.map((c) => ({ job_id: c.job_id, rel: c.rel })), fields: f });
      chosen.forEach((c, i) => { c.user = r.users[i]; patchRow(c); });
      KIT.say(msg, `Set ${Object.keys(f).map((k) => NAMES[k].toLowerCase()).join(', ')} on ${r.n} clip${r.n > 1 ? 's' : ''}.` + (r.note ? ' ' + r.note : ''), 'ok');
      KIT.undo(`${Object.keys(f).map((k) => NAMES[k]).join(', ')} set on ${r.n} clip${r.n > 1 ? 's' : ''}.`, async () => {
        for (const p of prev) { const r2 = await api('/clip/fields', { job_id: p.c.job_id, rel: p.c.rel, fields: p.old }); p.c.user = r2.user; patchRow(p.c); }
      });
    } catch (e) { KIT.say(msg, 'Nothing was changed: ' + e.message, 'bad'); }
  }

  /* ---------- view ---------- */
  function paintList() {
    const host = $('#lib'); if (!host) return;
    $$('#lkind [data-kind]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.kind === L.kind)));
    if (L.kind === 'match' && window.DITMatch) { host.classList.remove('lib-grid'); L.view = []; DITMatch.paint(host, L.clips, { reload: load, open: openDrawer, find }); paintBulk(); return; }
    L.view = visible();
    host.classList.toggle('lib-grid', L.grid);
    /* INSTANT: a long list is drawn in slices, the first screen at once and the rest while the browser is idle (one innerHTML of 300 rows used to hold the page for 150+ ms on a busy Mac).
       The rows keep their data-i (position in L.view); a slice never splits a video from the sound cards stacked under it; L.rest(true) draws everything that is left, now. */
    const n = L.view.length, FIRST = 24, SLICE = 36, tok = L.paintTok = (L.paintTok || 0) + 1; L.rest = null;
    const cutAt = (from, want) => { let e = Math.min(n, from + want); while (L.grid && e < n && L.view[e].kind === 'sound' && L.under.has(key(L.view[e]))) e++; return e; };
    const rows = (a, b) => (L.grid && window.DITClips2 ? DITClips2.body(L.view.slice(a, b), a) : L.view.slice(a, b).map((c, j) => rowHtml(c, a + j)).join(''));
    let upto = n > FIRST * 1.5 ? cutAt(0, FIRST) : n;
    host.innerHTML = (waitOn() ? waitNote() : '') + (n ? `<div class="lbody">${rows(0, upto)}</div>` : `<div class="panel list-empty">${kindEmpty()}</div>`);
    if (upto < n) {
      const step = (all) => {
        if (L.paintTok !== tok) return; const lb = host.querySelector('.lbody'); if (!lb) { L.rest = null; return; }
        const e = all ? n : cutAt(upto, SLICE); lb.insertAdjacentHTML('beforeend', rows(upto, e)); upto = e;
        if (upto >= n) { L.rest = null; if (window.DITClips2) DITClips2.syncBar(); return; }
        if (!all) later();
      };
      const later = () => { if (window.requestIdleCallback) requestIdleCallback(() => step(false), { timeout: 60 }); else setTimeout(() => step(false), 16); };
      L.rest = step; later();
    }
    if (window.DITClips2) { DITClips2.syncBar(); DITClips2.paintColBar(); }
    paintBulk();
  }
  function paintBulk() {
    if (window.DITClips2) DITClips2.syncSel();                                              // CLIPS2: the slim selection bar and the right drawer
    const total = L.kind === 'match' ? L.clips.length : L.view.length, n = L.sel.size; $('#lcount').textContent = `${total} ${L.kind === 'sound' && !waitOn() ? 'sound file' : 'clip'}${total === 1 ? '' : 's'}`;
    const more = L.total > L.clips.length;                  // the library is paged: say so, and offer the rest
    if (more) $('#lcount').textContent = `${L.clips.length} of ${L.total} clips`;
    const lm = $('#lmore'); if (lm) { lm.hidden = !more; lm.textContent = `Show ${Math.min(300, L.total - L.clips.length)} more`; }
    const wb = $('#lwait');                                  // "Waiting for an agent (N)": only with the setting on, and only when something waits (or the filter is on, so it can be turned off)
    if (wb) { const wn = agentOn() ? waitN() : 0; wb.hidden = !(agentOn() && (wn > 0 || L.wait)); wb.setAttribute('aria-pressed', String(waitOn())); wb.textContent = `Waiting for an agent (${wn})`; }
    $('#lall').textContent = n && n === L.clips.length ? 'Select none' : 'Select all';
    const ex = $('#lexport'); if (ex) ex.textContent = n ? `Export ${n}...` : 'Export...';
    const g = $('#lgrid'); if (g) { g.textContent = L.grid ? 'List' : 'Grid'; g.setAttribute('aria-pressed', String(L.grid)); }
  }
  async function load() {
    const qq = (L.q + (L.objq ? ' ' + L.objq : '')).trim();                                // OBJECT FINDER: "Find in the picture" adds object: tokens to the search (ui/locate.js)
    const j = window.DITClips2 && DITClips2.active() != null ? await DITClips2.collectionClips({ q: qq, limit: L.limit }) : await api('/library?q=' + encodeURIComponent(qq) + '&limit=' + L.limit);   // CLIPS2: inside a collection the clips come from the collection
    L.clips = j.clips; L.total = j.total == null ? j.clips.length : j.total; L.sel = new Set([...L.sel].filter((k) => L.clips.some((c) => key(c) === k))); L.last = -1;
    await pending();
    paintList();
    if (L.dkh && L.dk) { const c = find(L.dk); if (c) { const sc = L.dkh.el.querySelector('.drw-body').scrollTop; L.dkh.set(dbody(c)); if (window.DITLocate) DITLocate.afterDrawer(L.dkh, c); L.dkh.el.querySelector('.drw-body').scrollTop = sc; } }
  }
  /* the drawer body; in the grid the fields come first (CLIPS2: Details and Edit of a grid card are this drawer, so a card never stretches its neighbours) */
  const dbody = (c) => (L.grid && window.DITClips2 ? DITClips2.drawerFields(c) : '') + (window.DITClips2 ? DITClips2.linkSection(c) : '') + (window.DITLocate ? DITLocate.drawerSection(c) : '') + DITSync.drawerBody(c);
  /* the clip drawer: poster, slate frame, linked sound with nudge, checks, details. Esc / scrim / Close; focus returns to what opened it. */
  function openDrawer(c, o) {
    if (!window.DITSync) return;
    L.dk = key(c);
    const d = KIT.drawer({ title: cname(c), sub: esc([c.kind === 'sound' ? 'Sound file' : 'Video clip', c.camera, c.card].filter(Boolean).join(' · ')), html: dbody(c),
      foot: `${L.grid ? '' : '<button type="button" class="btn" data-drw-edit>Edit fields</button>'}<button type="button" class="btn pri" data-drw-x>Close</button>`, onclose: () => { L.dk = null; L.dkh = null; } });
    L.dkh = d; if (window.DITClips2) DITClips2.afterDrawer(d, c, o); if (window.DITLocate) DITLocate.afterDrawer(d, c);
    d.el.addEventListener('click', (e) => {
      const cc = find(L.dk); if (!cc) return;
      const b = e.target.closest && e.target.closest('button'); if (!b) return;
      if (agentClick(b, cc)) return;
      if (b.dataset.drwEdit !== undefined) { d.close(); L.open.add(L.dk); redraw(cc); const r = rowOf(cc); if (r) r.scrollIntoView({ block: 'center' }); return; }
      DITSync.click(e, cc, load, d.el);
    });
  }
  /* a link pill / coverage segment / candidate: scroll to the other clip and flash it in the pair color */
  function jump(k, pcl) {
    if (L.kind !== 'all' || L.wait) { L.kind = 'all'; L.wait = false; paintList(); }
    const c = find(k); if (!c) return; let r = rowOf(c);
    if (!r && L.q) { L.q = ''; const q = $('#lq'); if (q) q.value = ''; load().then(() => jump(k, pcl)); return; }
    if (!r) return;
    r.scrollIntoView({ block: 'center', behavior: matchMedia('(prefers-reduced-motion:reduce)').matches ? 'auto' : 'smooth' });
    r.classList.remove('p0', 'p1', 'p2', 'p3', 'p4', 'p5', 'p6', 'p7'); if (pcl) r.classList.add(pcl);
    r.classList.add('flash'); setTimeout(() => r.classList.remove('flash'), 1700);
    const nb = $('[data-drawer]', r); if (nb) nb.focus({ preventScroll: true });
  }
  async function viewLibrary() {
    let hq = '';
    try { const h = location.hash || '', qm = h.indexOf('?'); if (h.indexOf('#library') === 0 && qm >= 0) hq = new URLSearchParams(h.slice(qm + 1)).get('q') || ''; } catch (e) {}
    L.q = hq; L.objq = ''; L.sel = new Set(); L.open = new Set(); L.wait = false;
    try { L.kind = localStorage.getItem('dit-libkind') || 'all'; if (!KINDS.some((x) => x[0] === L.kind)) L.kind = 'all'; } catch (e) { L.kind = 'all'; }
    try { L.grid = localStorage.getItem('dit-libgrid') === '1'; } catch (e) { L.grid = false; }
    try { const g = await api('/group'); L.group = g.mode === 'group'; L.me = g.this_slot || 0; L.who = Object.fromEntries((g.members || []).map((m) => [m.slot, m.name])); } catch (e) { L.group = false; }
    const X = window.DITClips2 ? (DITClips2.reset(), DITClips2.bar()) : { col: '', snd: '', sel: '' };                       // CLIPS2: collections toggle, sound-card switch, selection bar
    $('#main').innerHTML = `<div class="lib-bar">${X.sel}<input id="lq" type="search" value="${esc(L.q)}" aria-label="Search clips" placeholder="Search clips: name, camera, scene, caption, codec, checksum. Filters: kind:sound qc:clipping scene:12 take:3 circled:yes wild:yes state:unmatched" autocomplete="off"><span class="muted small" id="lcount" aria-live="polite"></span><button type="button" class="btn" id="lmore" hidden>Show more</button>
      <span class="subnav" id="lkind" role="group" aria-label="Show">${KINDS.map(([v, l]) => `<button type="button" data-kind="${v}" aria-pressed="${v === L.kind}">${l}</button>`).join('')}</span>
      <button type="button" class="btn" id="lwait" aria-pressed="false" hidden>Waiting for an agent (0)</button>
      ${X.col}<button class="btn" id="lgrid" aria-pressed="false">Grid</button>${X.snd}<button class="btn" id="lall">Select all</button><button class="btn pri" id="lexport">Export...</button><button type="button" class="btn lbar-more" id="lbarmore" aria-expanded="false" aria-controls="lq" aria-label="More controls: find objects, collections, grid, select all">More</button></div>
      <div class="lib-wrap" id="libwrap"><div class="lib-main"><div id="lmsg" class="note" hidden></div><div class="colbar" id="colbar"></div><div id="lib"><span class="skel"></span><span class="skel"></span></div></div></div>`;
    if (window.DITClips2) { DITClips2.wire($('#main')); DITClips2.loadCols(); }
    { const lb = $('#lbarmore'); if (lb) lb.onclick = () => { const o = $('.lib-bar').classList.toggle('open'); lb.setAttribute('aria-expanded', String(o)); }; }      /* phone: search, Export and "More" on one row; the rest opens under it */
    $('#lq').addEventListener('input', debounce(() => { L.q = $('#lq').value; load().catch((e) => KIT.say($('#lmsg'), e.message, 'bad')); }, 250));
    const main = $('#main');
    main.onchange = (e) => {
      const t = e.target, row = t.closest && t.closest('.clr'); if (!row) return;
      if (t.dataset.sel !== undefined) {
        const k = row.dataset.k, i = +row.dataset.i, on = t.checked;
        on ? L.sel.add(k) : L.sel.delete(k); L.last = i; row.classList.toggle('sel', on); paintBulk(); return;
      }
      const c = find(row.dataset.k), f = t.dataset.f; if (c && f) edit(c, f, t.value.trim ? t.value.trim() : t.value);
    };
    main.onclick = (e) => {
      const t = e.target;
      if (t.matches && t.matches('[data-sel]') && e.shiftKey && L.last >= 0) {                 // shift-click selects the range since the last tick
        const row = t.closest('.clr'), i = +row.dataset.i, [a, b] = [Math.min(i, L.last), Math.max(i, L.last)];
        L.view.slice(a, b + 1).forEach((c) => L.sel.add(key(c))); $$('.clr').forEach((r) => { const on = L.sel.has(r.dataset.k); r.classList.toggle('sel', on); $('[data-sel]', r).checked = on; }); L.last = i; paintBulk(); return;
      }
      const b = t.closest && t.closest('button');
      const row = t.closest && t.closest('.clr'), c = row && find(row.dataset.k);
      if (b && b.dataset.kind) { L.kind = b.dataset.kind; L.wait = false; try { localStorage.setItem('dit-libkind', L.kind); } catch (x) {} paintList(); return; }
      if (b && b.id === 'lwait') { L.wait = !L.wait; if (L.wait && L.kind === 'match') L.kind = 'all'; paintList(); return; }
      if (b && c && agentClick(b, c)) return;
      if (b && c && b.dataset.drawer !== undefined) { openDrawer(c); return; }
      if (b && c && b.dataset.slate !== undefined) { L.open.add(row.dataset.k); redraw(c); const f = rowOf(c) && $('[data-f="scene"]', rowOf(c)); if (f) f.focus(); return; }
      if (b && c && window.DITSync && DITSync.click(e, c, load, row)) return;
      if (!b) {                                                                                  // a click on the row itself opens or closes its editor
        if (row && c && !t.closest('input,select,textarea,label,a,.cl-ed')) { L.open.has(row.dataset.k) ? L.open.delete(row.dataset.k) : L.open.add(row.dataset.k); redraw(c); }
        return;
      }
      if (b.dataset.open !== undefined && c) { L.open.has(row.dataset.k) ? L.open.delete(row.dataset.k) : L.open.add(row.dataset.k); redraw(c); const nb = rowOf(c) && $('[data-open]', rowOf(c)); if (nb) nb.focus(); return; }
      if (b.dataset.flag !== undefined && c) return edit(c, 'flag', !val(c, 'flag'));
      if (b.dataset.rate && c) { const n = +b.dataset.rate; return edit(c, 'rating', val(c, 'rating') === n ? 0 : n); }
      if (b.id === 'lmore') { L.limit += 300; load().catch((er) => KIT.say($('#lmsg'), er.message, 'bad')); return; }
      if (b.id === 'lall') { L.sel = L.sel.size === L.clips.length ? new Set() : new Set(L.clips.map(key)); paintList(); return; }
      if (b.id === 'lgrid') { L.grid = !L.grid; try { localStorage.setItem('dit-libgrid', L.grid ? '1' : '0'); } catch (x) {} paintList(); return; }
      if (b.dataset.lclear !== undefined) { $('#lq').value = ''; L.q = ''; load(); return; }
      if (b.dataset.bnone !== undefined) { L.sel = new Set(); paintList(); return; }
      if (b.dataset.bapply !== undefined) return bulkApply();
      if (b.id === 'lexport' || b.dataset.bexport !== undefined) { if (window.DITExport) window.DITExport.open({ clips: [...L.sel].map(find).filter(Boolean), shown: L.clips }); }
    };
    await load();
  }
  window.DITSlate = { key, L, jump, drawer: openDrawer, find, reload: () => load(), edit, val, cname, agentBlock, provChip, agentOn, bulkApply, paintList };
  if (typeof VIEWS !== 'undefined') VIEWS.library = viewLibrary;
})();
