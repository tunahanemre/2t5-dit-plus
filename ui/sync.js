'use strict';
/* Sound / video linking (look A, round 7). Built on the server's library payload: c.kind (video | sound | other), c.link {state, locked, links[], cands[]}, c.sound, c.take / take_members /
   take_flags / sidecars, c.detected. A field the server does not send renders nothing, never an error. No native dialog.
   Pair color: the sound file's group (shared by every clip that uses the one WAV) maps to one of eight palette colors, carried as a small square swatch (.sw) and a tinted pill, never a stripe.
   Exposes DITSync = { linkLine, qc, state, wave, tracks, detail, drawerBody, click, play, nle, pc }. Uses $, $$, esc, api, toast, KIT, S, camLetter. */
(() => {
  const hash = (g) => { let h = 0; for (const ch of String(g || '')) h = (h * 31 + ch.charCodeAt(0)) >>> 0; return h; };
  const pc = (g) => 'p' + (hash(g) % 8);                                       /* sets --pc through .p0 .. .p7 in features.css */
  const off = (f) => (f == null ? '' : (f >= 0 ? '+' : '') + (+f).toFixed(2) + ' fr');
  const sec = (x) => (x == null ? '' : (+x).toFixed(2) + ' s');
  const pctn = (x) => (x == null ? '' : Math.round(+x * 100) + '%');
  const base = (n) => String(n || '').split('/').pop();
  const stem = (n) => base(n).replace(/\.[^.]+$/, '');
  const clock = (s) => { s = Math.max(0, Math.round(+s || 0)); return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'); };
  const key = (c) => c.job_id + '|' + c.rel;
  const ck = (v) => (v >= 0.9 ? 'hi' : v >= 0.7 ? 'mid' : 'lo');
  const LOCK = '<svg viewBox="0 0 24 24" width="12" height="12" fill="currentColor" aria-hidden="true"><path d="M7 10V8a5 5 0 0110 0v2h1a1 1 0 011 1v9a1 1 0 01-1 1H6a1 1 0 01-1-1v-9a1 1 0 011-1zm2 0h6V8a3 3 0 00-6 0z"/></svg>';
  const WARN = '<svg viewBox="0 0 24 24" width="12" height="12" fill="currentColor" aria-hidden="true"><path d="M12 3l10 18H2zm-1 7v5h2v-5zm0 6v2h2v-2z"/></svg>';
  const PLAY = '<svg viewBox="0 0 24 24" width="14" height="14" fill="currentColor" aria-hidden="true"><path d="M7 4.5v15l13-7.5z"/></svg>';
  const PAUSE = '<svg viewBox="0 0 24 24" width="14" height="14" fill="currentColor" aria-hidden="true"><path d="M6 4h4v16H6zM14 4h4v16h-4z"/></svg>';
  const isWav = (l) => String(l.method || '').startsWith('camera-wav');
  const METHOD = { 'timecode+waveform': 'TC + wave', waveform: 'Waveform', timecode: 'Timecode', clap: 'Clap', 'camera-wav': 'Camera WAV', 'camera-wav+waveform': 'Camera WAV + wave', manual: 'Manual' };

  /* ---- the state pill: Matched, Locked, Check drift, Candidates, No sound / No video ---- */
  function state(c) {
    const lk = c.link; if (!lk || c.kind === 'other') return null;
    const L = lk.links || [];
    if (L.length) return L.some((l) => l.drift_flag) ? { id: 'drift', text: 'Check drift' } : lk.locked ? { id: 'lock', text: 'Locked' } : { id: 'ok', text: 'Matched' };
    if (lk.state === 'candidates') return { id: 'cand', text: 'Candidates' };
    if (lk.state === 'pending') return { id: 'pend', text: 'Matching' };
    return { id: 'none', text: c.kind === 'sound' ? 'No video' : 'No sound' };
  }
  const pill = (c) => { const s = state(c); return s ? `<span class="ms ${s.id}" data-ms>${s.id === 'lock' ? LOCK : s.id === 'drift' ? WARN : ''}${s.text}</span>` : ''; };

  /* ---- the link line: one pill per link (color square, name, method, offset, confidence), jumps to the other side ---- */
  function pills(c) {
    const out = [], lk = c.link;
    if (lk && lk.links && lk.links.length) {
      lk.links.forEach((l) => out.push(`<button type="button" class="chip val sync ${pc(l.group)}${isWav(l) ? ' camwav' : ''}" data-link="${esc(l.pair)}" data-jump="${esc(l.other.job_id + '|' + l.other.rel)}" title="${esc(l.method)}, confidence ${l.confidence}${l.locked ? ', set by hand' : ''}. Click to jump to ${esc(l.other.name)}"><i class="sw"></i>${c.kind === 'sound' ? 'video' : 'synced'} ${esc(l.other.name)} · ${esc(l.method)} ${esc(off(l.offset_frames))}<em class="cn ${ck(l.confidence)}">${pctn(l.confidence)}</em>${l.locked ? ' · locked' : ''}${l.drift_flag ? ` · <span class="dw">${WARN}drift</span>` : ''}</button>`));
    } else if (lk && lk.state === 'candidates') out.push(`<button type="button" class="chip warn sync" data-link="cand">${(lk.cands || []).length} possible ${c.kind === 'sound' ? 'video' : 'sound'} match${(lk.cands || []).length === 1 ? '' : 'es'}</button>`);
    else if (lk && (c.kind === 'sound' || (c.kind === 'video' && lk.state !== 'pending'))) out.push(`<button type="button" class="chip sync" data-link="none">${c.kind === 'sound' ? 'no video linked' : 'no sound linked'}</button>`);
    return out.join('');
  }
  /* coverage strip: where each sound file sits on a clip that several files cover (a recorder split a long take, or two recorders side by side) */
  function coverage(c) {
    const L = (c.link && c.link.links) || [], dur = +c.duration || 0;
    if (c.kind !== 'video' || L.length < 2 || !dur) return '';
    const lanes = {}; L.forEach((l) => { (lanes[l.lane || 1] = lanes[l.lane || 1] || []).push(l); });
    const names = Object.keys(lanes).sort((a, b) => a - b), many = names.length > 1;
    const row = (n) => `<div class="lane"><span class="ll">${many ? 'Rec ' + n : 'Sound'}</span><span class="lt">${lanes[n].map((l) => { const s = l.seg || [0, dur], a = Math.max(0, s[0] / dur * 100), w = Math.max(3, Math.min(100 - a, (s[1] - s[0]) / dur * 100)); return `<button type="button" class="cseg ${pc(l.group)}" style="left:${a.toFixed(1)}%;width:${w.toFixed(1)}%" data-jump="${esc(l.other.job_id + '|' + l.other.rel)}" title="${esc(l.other.name)} covers ${sec(s[0])} to ${sec(s[1])}">${esc(stem(l.other.name))}</button>`; }).join('')}</span></div>`;
    return `<div class="cov" aria-label="Which sound file covers which part of this clip">${names.map(row).join('')}<div class="lane ruler"><span class="ll"></span><span class="lt"><span>0:00</span><span>${clock(dur / 2)}</span><span>${clock(dur)}</span></span></div></div>`;
  }
  /* a chaptered take (GoPro): one clip, one chip per chapter, a missing chapter dashed in red */
  function chapters(c) {
    const m = c.take_members; if (c.take !== 'chapters' || !m || m.length < 2) return '';
    const txt = [].concat(c.take_flags || [], c.note || []).join(' '), mm = /chapters?\s+([\d, ]+?)\s+missing/i.exec(txt);
    const miss = mm ? mm[1].split(/[ ,]+/).filter(Boolean).map(Number) : [], total = m.length + miss.length, have = [];
    for (let i = 1, k = 0; i <= total; i++) have.push(miss.includes(i) ? { n: i, miss: true } : { n: i, name: m[k++] });
    return `<div class="chaps" aria-label="Chapters">${have.map((x) => x.miss ? `<span class="chap miss" title="Chapter ${x.n} is missing: the take is incomplete"><b>${x.n}</b>missing</span>` : `<span class="chap" title="${esc(base(x.name))}"><b>${x.n}</b>${esc(stem(x.name).slice(-4))}</span>`).join('')}</div>`;
  }
  const sidecars = (c) => (c.sidecars && c.sidecars.length ? `<details class="side"><summary>Proxies and sidecars, ${c.sidecars.length} file${c.sidecars.length === 1 ? '' : 's'}, hidden</summary><div class="sidel">${c.sidecars.map((s) => `<span>${esc(base(s))}</span>`).join('')}</div></details>` : '');
  const linkLine = (c) => { const p = pills(c); return (p ? `<div class="links">${p}</div>` : '') + coverage(c) + chapters(c) + sidecars(c); };

  /* ---- sound facts: QC chips (each opens a one-sentence note), flags, tracks ---- */
  function qc(c) {
    const out = [], s = c.sound;
    if (s) {
      (s.chips || []).forEach((q) => out.push(`<button type="button" class="chip qc ${q.level === 'bad' ? 'bad' : 'warn'}" data-qc="${esc(q.text)}" title="${esc(q.text)}">${esc(q.id === 'rate' ? s.rate + ' Hz' : q.id)}</button>`));
      const fl = s.flags || {}, u = (n) => (c.user && c.user[n] && c.user[n].v) || fl[n];
      [['wild', 'wild track'], ['roomtone', 'room tone'], ['falsestart', 'false start'], ['nogood', 'no good']].forEach(([k, t]) => { if (u(k)) out.push(`<span class="chip val">${t}</span>`); });
      if (fl.circled) out.push('<span class="chip val circ"><i></i>circled</span>');
    }
    return out.join('');
  }
  function tracks(c) {
    const s = c.sound; if (!s || !s.track_names) return '';
    const tr = s.tracks || [];
    return `<div class="trks" aria-label="Tracks">${s.track_names.map((n, i) => { const t = tr[i] || {}; return `<span class="trk${t.dead ? ' dead' : ''}" title="${t.dead ? 'silent or dead' : t.peak_db != null ? 'peak ' + t.peak_db + ' dBFS' : ''}">${esc(n)}</span>`; }).join('')}</div>`;
  }
  /* the picture of a sound row: the server's waveform thumbnail with a play button; nothing drawn when the server made none */
  function wave(c) {
    const s = c.sound || {};
    return `<div class="th wave" data-wave>${c.thumb ? `<img alt="" loading="lazy" src="/api/thumb/${c.job_id}/${encodeURIComponent(c.rel)}">` : ''}<button type="button" class="pl" data-play="mix" aria-label="Play ${esc(c.name || base(c.rel))}">${PLAY}</button><i class="ph" aria-hidden="true"></i>${s.duration ? `<span class="dur">${clock(s.duration)}</span>` : ''}</div>`;
  }

  function linkDetail(c) {
    const lk = c.link || { links: [], cands: [] }, ro = S.ro ? 'disabled' : '';
    const rows = (lk.links || []).map((l) => `<div class="small lrow ${pc(l.group)}" data-pair="${esc(l.pair)}"><i class="sw"></i><b>${esc(l.other.name)}</b> · ${esc(l.method)} · confidence ${(+l.confidence).toFixed(2)} · offset ${esc(off(l.offset_frames))} (${l.offset_samples} samples)
        · lane ${l.lane}${l.seq > 1 || l.gap_s != null ? ', part ' + l.seq + (l.gap_s != null ? ', gap ' + sec(l.gap_s) : '') : ''} · covers ${sec(l.seg && l.seg[0])} to ${sec(l.seg && l.seg[1])}${l.drift_ppm != null ? ' · drift ' + l.drift_ppm + ' ppm' + (l.drift_over != null ? ' (' + l.drift_over + ' fr over the take' + (Math.abs(l.drift_over) >= 0.3 ? ', corrected on export' : ', too small to correct') + ')' : '') : (l.drift_frames != null ? ' · drift ' + l.drift_frames + ' fr' + (l.drift_flag ? ' (over 1 frame)' : '') : '')}${l.locked ? ' · set by hand' : ''}
        <span class="lbtns">${c.kind === 'video' ? `<button class="btn ghost" data-nudge="-1" data-a2="${l.other.job_id}" data-r2="${esc(l.other.rel)}" ${ro}>-1 fr</button><button class="btn ghost" data-nudge="1" data-a2="${l.other.job_id}" data-r2="${esc(l.other.rel)}" ${ro}>+1 fr</button>` : ''}
        <button class="btn ghost" data-unpair data-a2="${l.other.job_id}" data-r2="${esc(l.other.rel)}" data-side="${c.kind}" ${ro}>Unpair</button></span>${(l.notes || []).map((n) => `<div class="muted">${esc(n)}</div>`).join('')}</div>`).join('');
    const cands = (lk.cands || []).map((x) => `<div class="small">${esc(x.other ? x.other.name : x.aname)} · score ${(+x.score).toFixed(2)}${x.method ? ' · ' + esc(x.method) : ''}
        <button class="btn ghost" data-pairto data-a2="${x.other ? x.other.job_id : x.ajob}" data-r2="${esc(x.other ? x.other.rel : x.arel)}" data-side="${c.kind}" ${ro}>Pair</button></div>`).join('');
    const rel = lk.locked ? `<button class="btn ghost" data-release ${ro}>Give back to automatic matching</button>` : '';
    return `<div class="cl-link"><h4>${c.kind === 'sound' ? 'Linked video' : 'Linked sound'}</h4>${rows || '<div class="small muted">Nothing linked yet. It matches by itself as soon as the evidence is there.</div>'}${cands ? '<div class="small muted">Other candidates</div>' + cands : ''}${rel}</div>`;
  }
  function soundDetail(c) {
    const s = c.sound; if (!s) return '';
    const ro = S.ro ? 'disabled' : '', tr = (s.tracks || []).map((t) => `<tr><td>${t.ch}</td><td>${esc(t.name)}</td><td>${t.peak_db}</td><td>${t.rms_db}</td><td>${t.lufs == null ? '?' : t.lufs}</td><td>${t.dead ? 'dead' : t.clipped ? 'clipping' : 'ok'}</td>
        <td><button class="btn ghost" data-play="${t.ch}">Play</button></td></tr>`).join('');
    const on = (k) => !!((c.user && c.user[k] && c.user[k].v) || (s.flags || {})[k]);
    const fb2 = [['wild', 'Wild track'], ['roomtone', 'Room tone'], ['falsestart', 'False start']].map(([k, t]) => `<button type="button" class="flagb" data-sflag="${k}" aria-pressed="${on(k)}" ${ro}>${t}</button>`).join('');
    return `<div class="cl-snd"><h4>Sound</h4><div class="small muted">${esc([s.rate && s.rate + ' Hz', s.bits && s.bits + ' bit', s.channels && s.channels + ' ch', s.tc_label && 'TC ' + s.tc_label + (s.tc_source ? ' (' + s.tc_source + ')' : ''), (s.recorder && (s.recorder.make || '') + ' ' + (s.recorder.model || '')).trim()].filter(Boolean).join(' · '))}</div>
      <div class="row">${fb2}<button class="btn" data-play="mix">Play mix</button></div>
      ${tr ? `<div class="tw"><table class="small"><tr><th>Ch</th><th>Track</th><th>Peak dBFS</th><th>RMS dBFS</th><th>LUFS</th><th>State</th><th></th></tr>${tr}</table></div>` : ''}
      ${(s.chips || []).map((q) => `<div class="small ${q.level === 'bad' ? 'bad' : ''}">${esc(q.text)}</div>`).join('')}</div>`;
  }
  const detail = (c) => (c.kind === 'sound' ? soundDetail(c) : '') + (c.kind === 'video' || c.kind === 'sound' ? linkDetail(c) : '');

  /* ---- the clip drawer: poster, slate frame, linked sound with the nudge control, checks, details ---- */
  function drawerBody(c) {
    const s = state(c), sl = c.slate || null, cams = [c.camera, c.operator, c.roll && 'roll ' + c.roll].filter(Boolean).join(' · ');
    const slate = sl && sl.thumb ? `<section class="drw-sec"><h3>Slate</h3><div class="drw-slate"><img alt="Slate frame" loading="lazy" src="/api/thumb/${c.job_id}/${encodeURIComponent(c.rel)}?kind=slate"><div><div class="sv2">${esc(['scene', 'shot', 'take'].map((f) => { const e = (c.user || {})[f]; return e && e.v ? f[0].toUpperCase() + f.slice(1) + ' ' + e.v : ''; }).filter(Boolean).join(' · ') || (sl.unread ? "Slate found, couldn't read" : 'Read from the clapperboard'))}</div>${window.DITSlate && DITSlate.provChip ? DITSlate.provChip(c) : `<span class="chip val fs">from slate${sl.conf != null ? ' · ' + Math.round(sl.conf * 100) + '% sure' : ''}</span>`}
        <div class="small muted" style="margin-top:6px">${sl.t == null ? '' : 'Read at ' + clock(sl.t) + (sl.region === 'tail' ? ' (end of clip' + (sl.upside_down ? ', upside down' : '') + ')' : ' (start of clip)') + '.'}</div></div></div></section>` : '';
    const checks = [];
    Object.entries(c.copies || {}).forEach(([r, st]) => checks.push(`<span class="chip ${st === 'verified' ? 'ok' : 'warn'}">${esc(r)} ${esc(st)}</span>`));
    if (c.fps_flag) checks.push(`<span class="chip warn">${esc(c.fps)} fps, not the project rate</span>`);
    (c.take_flags || []).forEach((t) => checks.push(`<span class="chip bad">${esc(t)}</span>`));
    const kv = [['Card', c.card], ['Camera', cams], ['Codec', c.codec], ['Resolution', c.res], ['Frame rate', c.fps && c.fps + ' fps'], ['Timecode', c.tc], ['Duration', c.duration && clock(c.duration)], ['Size', c.size && fb(c.size)], ['Checksum', c.checksum], ['Files', c.parts > 1 ? c.parts + ' in this take' : '']].filter((r) => r[1]);
    return `${c.kind === 'sound' ? `<div class="drw-wavebox">${wave(c)}</div>` : c.thumb ? `<img class="drw-hero" alt="" src="/api/thumb/${c.job_id}/${encodeURIComponent(c.rel)}">` : ''}
      <div class="row"><b class="mono">${esc(c.name || base(c.rel))}</b>${s ? pill(c) : ''}${c.parts > 1 ? `<span class="chip">${c.parts} ${c.take === 'chapters' ? 'chapters' : 'parts'}</span>` : ''}</div>
      <div class="cl-play"></div>${slate}${c.kind !== 'sound' && window.DITSlate && DITSlate.agentBlock ? DITSlate.agentBlock(c) : ''}
      ${c.kind === 'video' || c.kind === 'sound' ? `<section class="drw-sec"><h3>${c.kind === 'sound' ? 'Linked video' : 'Linked sound'}</h3>${linkDetail(c).replace(/<h4>.*?<\/h4>/, '')}${coverage(c)}</section>` : ''}
      ${c.kind === 'sound' ? `<section class="drw-sec">${soundDetail(c).replace(/<div class="cl-play"><\/div>/, '')}</section>` : ''}
      ${chapters(c) ? `<section class="drw-sec"><h3>Chapters</h3>${chapters(c)}</section>` : ''}
      ${checks.length ? `<section class="drw-sec"><h3>Checks</h3><div class="chips">${checks.join('')}${qc(c)}</div></section>` : ''}
      <section class="drw-sec"><h3>Details</h3><dl class="kv">${kv.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('')}</dl>${c.note ? `<div class="small muted" style="margin-top:6px">${esc(c.note)}</div>` : ''}${sidecars(c)}</section>`;
  }

  /* ---- playing a sound: a hidden audio element, a square pause button, a time and a bar; the playhead runs over the waveform ---- */
  let cur = null;
  function play(row, c, track) {
    const host = $('.cl-play', row) || $('.cl-play'); if (!host) return;
    if (cur) { cur.a.pause(); cur.stop(); cur = null; }
    const src = `/api/audio/${c.job_id}/${encodeURIComponent(c.rel)}?track=${encodeURIComponent(track)}`;
    host.innerHTML = `<audio class="ghost-audio" controls preload="none" src="${src}" aria-label="Sound"></audio><div class="pbar"><button type="button" class="btn" data-pp aria-label="Pause">${PAUSE}</button><span class="ptime mono">0:00</span><span class="bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0" aria-label="Sound position"><i style="width:0%"></i></span></div>`;
    const a = $('audio', host), btn = $('[data-pp]', host), t = $('.ptime', host), b = $('.bar i', host), w = $('[data-wave]', row);
    const stop = () => { if (w) w.classList.remove('playing'); btn.innerHTML = PLAY; btn.setAttribute('aria-label', 'Play'); };
    a.addEventListener('timeupdate', () => { const d = a.duration || (c.sound && c.sound.duration) || 0, f = d ? a.currentTime / d : 0; t.textContent = clock(a.currentTime) + (d ? ' / ' + clock(d) : ''); b.style.width = (f * 100).toFixed(1) + '%'; b.parentNode.setAttribute('aria-valuenow', String(Math.round(f * 100))); if (w) w.style.setProperty('--at', (f * 100).toFixed(1) + '%'); });
    a.addEventListener('ended', stop); a.addEventListener('pause', stop); a.addEventListener('play', () => { if (w) w.classList.add('playing'); btn.innerHTML = PAUSE; btn.setAttribute('aria-label', 'Pause'); });
    btn.addEventListener('click', () => { a.paused ? a.play().catch(() => {}) : a.pause(); });
    cur = { a, stop }; a.play().catch(() => stop());
  }

  /* returns true when the click was ours */
  function click(e, c, reload, row) {
    const b = e.target.closest && e.target.closest('button'); if (!b || !c) return false;
    const post = async (path, body, msg) => { try { await api(path, body); if (msg) toast(msg); await reload(); } catch (er) { toast(er.message, 5000); } };
    const me = { vjob: c.job_id, vrel: c.rel };
    if (b.dataset.link !== undefined) { if (b.dataset.jump && window.DITSlate) window.DITSlate.jump(b.dataset.jump, (b.className.match(/\bp\d\b/) || [])[0]); else if (window.DITSlate) window.DITSlate.drawer(c); return true; }
    if (b.dataset.jump) { if (window.DITSlate) window.DITSlate.jump(b.dataset.jump, (b.className.match(/\bp\d\b/) || [])[0]); return true; }
    if (b.dataset.qc) { KIT.pop(b, `<b>${esc(b.textContent)}</b><span>${esc(b.dataset.qc)}</span>`); return true; }
    if (b.dataset.play) { play(row || b.closest('.clr') || b.closest('.drw-panel'), c, b.dataset.play); return true; }
    if (b.dataset.sflag) { const k = b.dataset.sflag, on = b.getAttribute('aria-pressed') !== 'true'; post('/clip/fields', { job_id: c.job_id, rel: c.rel, fields: { [k]: on } }); return true; }
    if (b.dataset.nudge) { post('/sync/nudge', { ...me, ajob: +b.dataset.a2, arel: b.dataset.r2, delta_frames: +b.dataset.nudge }, 'Offset moved by hand: locked against the automatic matching'); return true; }
    if (b.dataset.unpair !== undefined) { const v = b.dataset.side === 'video' ? me : { vjob: +b.dataset.a2, vrel: b.dataset.r2 }; post('/sync/unpair', { ...v, ajob: b.dataset.side === 'video' ? +b.dataset.a2 : c.job_id, arel: b.dataset.side === 'video' ? b.dataset.r2 : c.rel }, 'Unpaired by hand: locked'); return true; }
    if (b.dataset.pairto !== undefined) { const v = b.dataset.side === 'video' ? { vjob: c.job_id, vrel: c.rel, ajob: +b.dataset.a2, arel: b.dataset.r2 } : { vjob: +b.dataset.a2, vrel: b.dataset.r2, ajob: c.job_id, arel: c.rel }; post('/sync/pair', v, 'Paired by hand: locked'); return true; }
    if (b.dataset.release !== undefined) { const v = c.kind === 'video' ? me : null; if (v) post('/sync/release', v, 'Back to automatic matching'); else (c.link.links || []).forEach((l) => post('/sync/release', { vjob: l.other.job_id, vrel: l.other.rel })); return true; }
    return false;
  }

  /* ---------- Export to NLE: five big tiles, a four-number summary, one button that names the target ---------- */
  const NLES = [['fcpx', 'FCP', 'fcp', 'Final Cut Pro', '.fcpxml'], ['premiere', 'Pr', 'pr', 'Premiere Pro', '.xml'], ['resolve', 'Dv', 'rsv', 'DaVinci Resolve', '.xml'], ['avid', 'Av', 'avid', 'Avid', '.ale + .aaf'], ['edl', 'EDL', 'edl', 'EDL', 'CMX 3600']];
  async function nleDialog() {
    if (window.DITNle) await DITNle.load();                                  // CLIPS2: the real app icons (a null keeps the glyph)
    const cur0 = S.st && S.st.project;
    const [tg, pr, lib] = await Promise.all([api('/export/nle/targets' + (cur0 ? '?project_id=' + cur0.id : '')), api('/projects'), api('/library?q=&limit=20000').catch(() => ({ clips: [] }))]);
    const cur = S.st && S.st.project, det = cur ? await api('/project/' + cur.id).catch(() => null) : null, days = det ? det.days : [];
    /* sound and multicam options (sync-sound spec 4.6): every option is always drawn, a greyed one says why in its own reserved line */
    const OPTS = tg.options || [], OL = { multicam: ['Multicam', { auto: 'Automatic', off: 'Off', tracks: 'One track per camera', fcpx: 'Final Cut multicam clips' }], names: ['Channel names', { true: 'Use my channel names', false: 'Recorder names only' }], drift: ['Drift', { correct: 'Correct drift (resampled copy of the sound)', segments: 'Fix drift with cuts', off: 'Leave it as it is' }], not_placed: ['Clips that could not be placed', { end: 'Put them at the end', omit: 'Leave them out' }], track_attr: ['Track name attribute', { false: 'Off', true: 'On' }], channels_on: ['Sound channels switched on', { default: 'Mix only (all isolated if there is no mix)', all: 'All channels' }] };
    const optVal = {}; OPTS.forEach((o) => { optVal[o.id] = String(o.values[0]); });
    const optsHtml = () => (OPTS.length ? `<fieldset><legend>Sound and multicam</legend><div class="sn-opts">${OPTS.filter((o) => OL[o.id]).map((o) => `<label class="f">${OL[o.id][0]}<select data-opt="${o.id}" ${o.enabled && !S.ro ? '' : 'disabled'}>${o.values.map((v) => `<option value="${v}" ${String(v) === optVal[o.id] ? 'selected' : ''}>${OL[o.id][1][v] || v}</option>`).join('')}</select><span class="small muted">${o.enabled ? (o.reason || '') : (o.reason || '')}</span></label>`).join('')}</div></fieldset>` : '');
    const optBody = () => { const b = {}; OPTS.forEach((o) => { if (o.enabled) b[o.id] = o.values.find((v) => String(v) === optVal[o.id]); }); return b; };
    const mine = lib.clips.filter((c) => !cur || c.project_id === cur.id), vids = mine.filter((c) => c.kind === 'video'), snds = mine.filter((c) => c.kind === 'sound');
    const pairs = vids.reduce((n, c) => n + (((c.link || {}).links || []).length), 0), without = vids.filter((c) => !(((c.link || {}).links || []).length)).length;
    const X = { paired: false, target: 'fcpx', scope: days.length ? 'day' : 'project' };
    const dlg = KIT.dialog({ title: 'Export to editing software', wide: true, html: '<div id="nroot"></div>' }), root = $('#nroot', dlg.el);
    const nm = () => NLES.find((x) => x[0] === X.target)[3];
    function paint() {
      root.innerHTML = `<div id="nmsg" class="note" hidden role="status"></div>
        <p class="nle-lead">Video with its sound already aligned: the camera's own audio kept but switched off, scene / shot / take / notes as metadata, one bin and one sequence per day.</p>
        <fieldset><legend>Target</legend><div class="nle-tiles">${NLES.map(([k, mk, cl, t, ext]) => `<label class="nle ${cl}"><input type="radio" name="n-t" value="${k}" ${X.target === k ? 'checked' : ''}><span class="nle-in">${window.DITNle ? DITNle.mark(k, `<span class="mark">${mk}</span>`) : `<span class="mark">${mk}</span>`}<b>${t}</b><small>${k === 'avid' && !tg.aaf ? '.ale' : ext}</small></span></label>`).join('')}</div></fieldset>
        <fieldset><legend>Scope</legend><div class="row"><span class="seg" role="radiogroup"><label><input type="radio" name="n-s" value="day" ${X.scope === 'day' ? 'checked' : ''} ${days.length ? '' : 'disabled'}><span>Day</span></label><label><input type="radio" name="n-s" value="project" ${X.scope === 'project' ? 'checked' : ''}><span>Project</span></label></span>
          ${X.scope === 'day' ? `<select id="n-day" aria-label="Shooting day">${days.map((d) => `<option value="${d.id}">D${String(d.n).padStart(2, '0')} ${esc(d.date)}</option>`).join('')}</select>` : `<select id="n-proj" aria-label="Project">${pr.projects.map((p) => `<option value="${p.id}" ${cur && p.id === cur.id ? 'selected' : ''}>${esc(p.name)}</option>`).join('')}</select>`}</div></fieldset>
        <div class="nle-what" aria-label="What is in this project"><div><b>${vids.length}</b><span>video</span></div><div><b>${snds.length}</b><span>sound</span></div><div><b>${pairs}</b><span>pairs</span></div><div class="${without ? 'warn' : ''}"><b>${without}</b><span>without sound</span></div></div>
        <label class="muted small"><input type="checkbox" id="n-paired" ${X.paired ? 'checked' : ''}> Only clips with sound linked</label>
        ${without && !X.paired ? `<div class="small warn">${without} clip${without === 1 ? ' has' : 's have'} no recorder sound and will go out with the camera's own audio.</div>` : ''}
        ${optsHtml()}
        <div class="dlg-foot"><span class="why" id="n-why"></span><button class="btn" data-dlg-x2>Close</button><button class="btn pri" id="n-go" ${S.ro ? 'disabled' : ''}>Export for ${nm()}</button></div>`;
    }
    root.addEventListener('change', (e) => { if (e.target.dataset && e.target.dataset.opt) { optVal[e.target.dataset.opt] = e.target.value; return; } if (e.target.id === 'n-paired') { X.paired = e.target.checked; paint(); return; } if (e.target.name === 'n-t') { X.target = e.target.value; $('#n-go', root).textContent = 'Export for ' + nm(); } if (e.target.name === 'n-s') { X.scope = e.target.value; paint(); const r = root.querySelector('input[name="n-s"]:checked'); if (r) r.focus(); } });
    root.addEventListener('click', async (e) => {
      const b = e.target.closest('button'); if (!b) return;
      if (b.dataset.dlgX2 !== undefined) dlg.close();
      if (b.id === 'n-go') {
        const msg = $('#nmsg', root); b.disabled = true; KIT.say(msg, 'Exporting...', '');
        const scope = X.scope === 'day' ? { kind: 'day', id: +$('#n-day', root).value } : { kind: 'project', id: +$('#n-proj', root).value };
        try {
          const r = await api('/export/nle', { target: X.target, scope: X.paired ? { ...scope, only_paired: true } : scope, ...optBody() });
          const chk = r.checks && r.checks.items ? (r.checks.ok ? ' Sound offsets re-checked: all match.' : ` ${r.checks.items.length} sound offset${r.checks.items.length === 1 ? '' : 's'} differ from the recheck.`) : '';
          KIT.say(msg, `${r.clips} clip${r.clips === 1 ? '' : 's'} exported: ${r.files.map((f) => f.split('/').pop()).join(', ')}.${(Array.isArray(r.groups) ? r.groups.length : r.groups) ? ' ' + (Array.isArray(r.groups) ? r.groups.length : r.groups) + ' multicam group' + ((Array.isArray(r.groups) ? r.groups.length : r.groups) === 1 ? '' : 's') + '.' : ''}${chk} ${(r.warnings || []).join(' ')}`, 'ok');
          if (window.DITExport && window.DITExport.note) window.DITExport.note(r);
        } catch (er) { KIT.say(msg, er.message, 'bad'); }
        b.disabled = false;
      }
    });
    paint();
  }
  document.addEventListener('click', (e) => { const b = e.target.closest && e.target.closest('[data-a="nle"]'); if (b) nleDialog().catch((er) => toast(er.message, 5000)); });
  window.DITSync = { linkLine, qc, state, pill, wave, tracks, detail, drawerBody, click, play, nle: nleDialog, pc, off, clock, stem, base };
})();
