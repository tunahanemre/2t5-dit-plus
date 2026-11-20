'use strict';
/* The built-in player (look A). A thumbnail click, the Play button on a clip row, or Space on a clip row opens a large in-app viewer over the page (a bottom sheet on a phone).
   One calm screen: picture, scrub bar, transport, sound toggle, a few view tools, and the clip's own Flag / Rating / Circle take / slate fields on the side.
   Talks to the server through four routes only:  GET /clips/<id>/play  ·  GET /clips/<id>/frame?f=&w=  ·  POST /clips/<id>/proxy  ·  GET /luts.   Uses $, $$, esc, api, toast, KIT, S, DITSlate, DITGL.
   Zoom: Command + scroll or a trackpad pinch over the picture zooms about the pointer (fit .. 800%, no 100% mode); a mini-map shows at the bottom right of the picture while zoomed (drag it, or click in it, to pan); a drag on the zoomed picture
   (or a middle-button drag) pans; Fit (the button, lit while fitted) or Command 0 goes back. Space stays Play, so it is not a pan key.
   Keys: Space play/pause · J reverse · K pause · Shift+L forward (L is the LUT) · arrows 1 frame · Shift+arrows 1 s · I / O in and out · R loop · X clear marks · A sound source · L LUT · F false color · Z zebra · P peaking · O overlay sets.
   Sound is WebAudio: the camera sound comes from the picture element, a linked recorder file is decoded and started at a sample-exact position from offset_samples (the sound sample that lines up with the first frame),
   so switching Camera / Recorder / Both only moves gains and never jumps. */
(() => {
  const G = DITGL;
  const ls = (k, d) => { try { const v = localStorage.getItem(k); return v == null ? d : JSON.parse(v); } catch (e) { return d; } };
  const lsSet = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} };
  const pad = (n, w = 2) => String(Math.max(0, Math.floor(n))).padStart(w, '0');
  const clamp = (x, a, b) => Math.max(a, Math.min(b, x));
  const reduced = () => matchMedia('(prefers-reduced-motion:reduce)').matches;
  const saver = () => reduced() || (typeof DITPower !== 'undefined' && DITPower.on());          /* Power saver mode (or reduced motion): no animated zebra, slower refresh */
  const SVG = {
    play: '<svg viewBox="0 0 24 24" width="22" height="22" fill="currentColor" aria-hidden="true"><path d="M7 4.5v15l13-7.5z"/></svg>',
    pause: '<svg viewBox="0 0 24 24" width="22" height="22" fill="currentColor" aria-hidden="true"><path d="M6 4h4v16H6zM14 4h4v16h-4z"/></svg>',
    prev: '<svg viewBox="0 0 24 24" width="20" height="20" fill="currentColor" aria-hidden="true"><path d="M16 5v14l-9-7zM5 5h2v14H5z"/></svg>',
    next: '<svg viewBox="0 0 24 24" width="20" height="20" fill="currentColor" aria-hidden="true"><path d="M8 5v14l9-7zM17 5h2v14h-2z"/></svg>',
    max: '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/></svg>',
    tools: '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M3 4h18v16H3zM15 4v16"/></svg>',
  };
  /* aspect presets: label, ratio, palette color of the frame line. Sorted by value, narrowest to widest; 2.35:1 sits before 2.39:1. 2.35 has its own color (p8) so it never reads as 2.39. */
  const RATIOS = [['9:16', 9 / 16, 'p0'], ['4:5', .8, 'p5'], ['1:1', 1, 'p3'], ['4:3', 4 / 3, 'p4'], ['16:9', 16 / 9, 'p1'], ['1.85:1', 1.85, 'p6'], ['2:1', 2, 'p7'], ['2.35:1', 2.35, 'p8'], ['2.39:1', 2.39, 'p2']];     /* the ONE ratio list, sorted by value narrowest to widest; menu, mask select and frame order all follow it (custom ratios are sorted in by value) */
  const OPS = [['mask', 'Outside the frame'], ['lines', 'Frame lines and labels'], ['grid', 'Grid, center and safe areas'], ['fc', 'False color'], ['zebra', 'Zebra'], ['peak', 'Focus peaking']];
  const DOCK = { min: 280, max: 560, def: 340 };       /* the tools drawer: width range in px, default width */
  const KEYS = [['Space', 'Play / pause'], ['J K Shift+L', 'Shuttle'], ['&larr; &rarr;', 'One frame'], ['Shift+&larr; &rarr;', 'One second'], ['I &nbsp;O', 'Marks (Shift+O = out)'], ['R &nbsp;X', 'Loop &nbsp;/ clear marks'],
    ['A', 'Sound source'], ['L', 'LUT'], ['F &nbsp;Z &nbsp;P', 'False color &nbsp;/ zebra &nbsp;/ peaking'], ['O', 'Overlay sets'], ['T', 'Tools panel'], ['Esc', 'Close']];
  const SQUEEZES = [['auto', 'Auto'], ['1', 'None (1x)'], ['1.25', '1.25x'], ['1.33', '1.33x'], ['1.5', '1.5x'], ['1.66', '1.66x'], ['1.8', '1.8x'], ['2', '2x']];
  const PEAK = { red: [1, .1, .1], green: [.1, 1, .25], white: [1, 1, 1] }, PSENS = [.30, .18, .10];
  const defCfg = () => ({ r: [], custom: '', active: '', off: {}, cross: false, thirds: false, safe: 'off', op: { mask: 60, lines: 100, grid: 100, fc: 100, zebra: 100, peak: 100 } });
  const ratioOf = (s) => { const f = RATIOS.find((x) => x[0] === s); if (f) return f[1]; const m = /^\s*([\d.]+)\s*[:x/]\s*([\d.]+)\s*$/.exec(s || ''); return m && +m[2] ? +m[1] / +m[2] : 0; };
  const colOf = (s) => { const f = RATIOS.find((x) => x[0] === s); return f ? f[2] : 'pc'; };
  const projKey = () => String((S.st && S.st.project && S.st.project.id) || 0);
  let P = null, LUTS = null;
  /* ZOOM GESTURE, shared (exported as window.DITZoomGesture): the one place that says what a zoom gesture is and how fast it zooms, so the Player and the Sync+ timeline feel the same.
     isZoom(e): Command + scroll, or a trackpad pinch (browsers send a pinch as a wheel event with ctrlKey). factor(e): the scale step of one wheel event (> 1 zooms in). anchor(p, off, s0, s1): the new offset that keeps the content under pointer p
     still when the scale goes from s0 to s1 (off = where the content starts, in the same units as p). */
  const ZG = {
    isZoom: (e) => !!(e.metaKey || e.ctrlKey),
    factor: (e) => { const dy = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaMode === 2 ? e.deltaY * 400 : e.deltaY; return clamp(Math.exp(-dy * (e.ctrlKey && !e.metaKey ? .012 : .0035)), .7, 1.45); },
    anchor: (p, off, s0, s1) => p - (p - off) * s1 / s0,
  };
  if (!window.DITZoomGesture) window.DITZoomGesture = ZG;
  const ZMAX = 8;                                                    /* the most the picture zooms: 800% of fit (no 100% pixel mode, by his decision) */

  /* ------------------------------------------------------------ small helpers */
  const base = (c) => c.base || `/clips/${c.clip_id || c.job_id + '~' + encodeURIComponent(c.rel)}`;   /* SOLO: the 2T5 DIT+ Player window gives a clip its own route base (ui/solo.js) */       /* the server's clip id: <job id>~<url-encoded rel> (library rows carry it as clip_id) */
  const nameOf = (c) => (c.name || String(c.rel || '').split('/').pop());
  const fmtOff = (smp, sr, fps) => { if (smp == null || !sr) return ''; const s = smp / sr; return `${s >= 0 ? '+' : '-'}${Math.abs(s).toFixed(3)} s (${(s * fps).toFixed(1)} fr)`; };
  /* drop frame (as dit/tc.py): only 29.97 / 59.94 (nominal 30 / 60), 2 / 4 frame numbers skipped each minute except every tenth */
  const dfK = (fps) => { const nf = Math.round(fps); return nf === 30 ? 2 : (nf === 60 ? 4 : 0); };
  const isDF = (t) => /^\d+[:;]\d+[:;]\d+;\d+$/.test(String(t || '').trim());          /* a ';' before the frames = drop frame */
  function tcFrames(t, fps) {
    const m = /^(\d+)[:;](\d+)[:;](\d+)([:;])(\d+)$/.exec(String(t || '').trim()); if (!m) return null;
    const nf = Math.round(fps); let n = ((+m[1] * 60 + +m[2]) * 60 + +m[3]) * nf + +m[5];
    const k = m[4] === ';' ? dfK(fps) : 0; if (k) { const mins = +m[1] * 60 + +m[2]; n -= k * (mins - Math.floor(mins / 10)); } return n;
  }
  function tcText(frames, fps, drop) {
    const nf = Math.round(fps) || 25; let f = Math.max(0, Math.round(frames)); const k = drop ? dfK(fps) : 0;
    if (k) { const per10 = nf * 600 - 9 * k, per1 = nf * 60 - k, d = Math.floor(f / per10), r = f % per10; f += 9 * k * d + (r >= k ? k * Math.floor((r - k) / per1) : 0); }
    const ff = f % nf; f = (f - ff) / nf; const s = f % 60; f = (f - s) / 60; const m = f % 60, h = (f - m) / 60;
    return `${pad(h)}:${pad(m)}:${pad(s)}${k ? ';' : ':'}${pad(ff)}`;
  }
  const dur = (fr, fps) => { const s = fr / fps; return `${Math.floor(s / 60)}:${pad(s % 60)}`; };

  /* ------------------------------------------------------------ markup */
  const slider = (k, label, v, text) => `<label class="pl-sl"><span>${text || label}</span><input type="range" min="0" max="100" step="1" value="${v}" data-op="${k}" aria-label="${label} opacity"><output>${v}%</output></label>`;
  function shell(c) {
    return `<div class="pl-scrim" data-pl-x></div>
    <section class="pl-win" role="dialog" aria-modal="true" aria-labelledby="pl-t">
      <span class="pl-grab" data-pl-x aria-hidden="true"></span>
      <header class="pl-head"><div class="pl-title"><h2 id="pl-t">${esc(nameOf(c))}</h2><div class="pl-chips" id="pl-chips"></div></div>
        <button type="button" class="btn" data-pl="tools" aria-pressed="true" aria-controls="pl-side" title="Show or hide the tools panel (T)">${SVG.tools}<span>Tools</span></button>
        <button type="button" class="btn ghost" data-pl="max" aria-pressed="false" aria-label="Full screen" title="Full screen (double-click the picture)">${SVG.max}</button>
        <button type="button" class="btn ghost" data-pl-x aria-label="Close player" title="Close (Esc)">&times;</button></header>
      <div class="pl-body">
        <div class="pl-main">
          <div class="pl-stage" id="pl-stage"><div class="pl-frame" id="pl-frame"><div class="pl-zm" id="pl-zm"><video playsinline preload="auto" aria-label="Clip picture"></video><canvas class="pl-cv" hidden></canvas><img class="pl-still" alt="" hidden></div><div class="pl-guides" id="pl-guides"></div><div class="pl-wipe" id="pl-wipe" role="slider" tabindex="0" hidden aria-valuemin="0" aria-valuemax="100" aria-valuenow="50" aria-label="Compare: move the split between the source and the LUT. Arrow keys move it, Enter centers it"><i class="pl-wl"></i><b class="pl-wh" aria-hidden="true"></b></div><span class="pl-wlab l" id="pl-wls" hidden>Source</span><span class="pl-wlab r" id="pl-wlr" hidden></span><div class="pl-mm" id="pl-mm" hidden tabindex="0" role="group" aria-label="Zoom map: the whole frame; the rectangle is the part you see. Drag it or click the map to move the view. Arrow keys move it, Command 0 fits."><canvas aria-hidden="true"></canvas><i class="pl-mr" aria-hidden="true"></i></div></div>
            <div class="pl-legend" id="pl-legend" hidden></div></div>
          <div class="pl-status" id="pl-status"><div id="pl-state" class="pl-state" hidden></div><div class="pl-badge" id="pl-badge" role="status" aria-live="polite"></div></div>
          <div class="pl-tl" id="pl-tl" aria-hidden="true"></div>
          <div class="pl-bar" id="pl-bar" role="slider" tabindex="0" aria-label="Position" aria-valuemin="0" aria-valuemax="0" aria-valuenow="0"><div class="pl-fs" id="pl-fs" aria-hidden="true"></div><i class="pl-fill"></i><span class="pl-tks" id="pl-tks" aria-hidden="true"></span><span class="pl-chs"></span><i class="pl-io" hidden></i><i class="pl-ph"></i>
            <div class="pl-hov" hidden><img alt=""><b></b></div></div>
          <div class="pl-tc"><b class="pl-tcv mono" id="pl-tcv">--:--:--:--</b><span class="muted mono" id="pl-fr"></span><span class="grow"></span><span class="chip" id="pl-spd" hidden></span><span class="chip" id="pl-ioc" hidden></span></div>
          <div class="pl-ctl">
            <div class="pl-tr" role="group" aria-label="Transport">
              <button type="button" class="btn" data-pl="start" aria-label="First frame" title="First frame (Home)">${SVG.prev}</button>
              <button type="button" class="btn" data-pl="stepb" aria-label="Back one frame" title="Back one frame (Left)">&lsaquo;</button>
              <button type="button" class="btn pri pl-pp" data-pl="play" aria-label="Play" title="Play / pause (Space)">${SVG.play}</button>
              <button type="button" class="btn" data-pl="stepf" aria-label="Forward one frame" title="Forward one frame (Right)">&rsaquo;</button>
              <button type="button" class="btn" data-pl="end" aria-label="Last frame" title="Last frame (End)">${SVG.next}</button>
              <button type="button" class="btn" data-pl="rev" aria-label="Reverse shuttle" title="Reverse shuttle (J; more presses go faster)">J</button>
              <button type="button" class="btn" data-pl="fwd" aria-label="Forward shuttle" title="Forward shuttle (Shift+L; more presses go faster)">&#9655;&#9655;</button>
              <button type="button" class="btn" data-pl="in" aria-label="Mark in" title="Mark in (I)">I</button>
              <button type="button" class="btn" data-pl="out" aria-label="Mark out" title="Mark out (O is overlays; use Shift+O)">O</button>
              <button type="button" class="btn" data-pl="loop" aria-pressed="false" title="Loop between in and out (R)">Loop</button></div>
            <div class="pl-row2">
            <div class="pl-snd" id="pl-snd"></div>
            <div class="pl-tools" role="group" aria-label="View tools">
              <button type="button" class="btn" data-pl="lut" aria-pressed="false" title="Choose the LUT (L)"><span class="pl-lutn">No LUT</span></button>
              <button type="button" class="btn pl-tg" data-pl="false" aria-pressed="false" title="False color (F)"><i class="ck" aria-hidden="true"></i><span>False color</span></button>
              <button type="button" class="btn pl-tg" data-pl="zebra" aria-pressed="false" title="Zebra (Z)"><i class="ck" aria-hidden="true"></i><span>Zebra</span></button>
              <button type="button" class="btn pl-tg" data-pl="peak" aria-pressed="false" title="Focus peaking (P)"><i class="ck" aria-hidden="true"></i><span>Peaking</span></button>
              <button type="button" class="btn" data-pl="ov" aria-pressed="false" aria-haspopup="true" aria-expanded="false" title="Overlays: frame lines, masks, grids (O cycles saved sets)">Overlays</button>
              <button type="button" class="btn" data-pl="sq" aria-pressed="false" aria-haspopup="true" aria-expanded="false" title="Anamorphic squeeze: desqueeze the picture and the frame lines">Squeeze</button>
              <button type="button" class="btn" data-pl="fit" aria-pressed="true" title="Fit the picture to the window (Command 0). Lit while the picture is fitted. Command + scroll or pinch zooms.">Fit</button></div></div></div>
        </div>
        <span class="pl-rz" id="pl-rz" role="separator" aria-orientation="vertical" aria-label="Resize the tools panel" aria-valuemin="${DOCK.min}" aria-valuemax="${DOCK.max}" tabindex="0" title="Drag to resize the tools panel"></span>
        <aside class="pl-side" id="pl-side" aria-label="Player tools">
          <section class="pl-sec" data-g="sound"><h3>Sound</h3><div id="pl-tracks"></div></section>
          <div id="pl-view"></div>
          <section class="pl-sec" data-g="clip"><h3>Clip</h3><div id="pl-clip"></div></section>
        </aside>
      </div></section>`;
  }

  /* ------------------------------------------------------------ open / close */
  function open(c) {
    if (!c || c.kind === 'sound' || c.kind === 'other') return;
    if (P) close(true);
    const root = document.createElement('div'); root.className = 'plyr' + (c.standalone ? ' solo' : ''); root.innerHTML = shell(c); document.body.appendChild(root);
    const V = $('video', root), cv = $('.pl-cv', root), img = $('.pl-still', root);
    const vw = ls('dit-pl-view', {}), cam = c.camera || '-';
    P = { c, root, V, cv, img, back: document.activeElement, info: null, ready: false, mode: 'still', fps: +c.fps || 25, n: Math.max(1, Math.round((+c.duration || 0) * (+c.fps || 25))), w: 1920, h: 1080,
      frame: 0, playing: false, rate: 1, rev: 0, inF: null, outF: null, loop: false, exact: false, wantStills: !!vw.stills, tool: 'none', peak: false, pcol: vw.pcol || 'red', psens: vw.psens == null ? 1 : vw.psens, psv: vw.psv != null ? +vw.psv : [0, 60, 100][vw.psens == null ? 1 : vw.psens], z1: vw.z1 || .95, z2: !!vw.z2,
      sqSel: (ls('dit-pl-sq', {})[cam]) || 'auto', sq: 1, dock: Object.assign({ open: true, w: DOCK.def }, ls('dit-pl-dock', {})), film: { state: 'idle', slots: 0, frames: {} }, y0: window.scrollY,
      split: false, splitX: .5, fit: true, z: 1, cx: .5, cy: .5, lutOn: false, lutName: '', lutParsed: null, camName: cam, cam: { key: "cam", group: "camera", label: nameOf(c), mute: false }, rec: [], audio: [], chapters: [], srcSel: ls('dit-pl-aud', 'camera'), A: null, gl: null, menu: null, tok: 0, ovS: ls('dit-pl-ov', {})[projKey()] || { cfg: defCfg(), sets: [], idx: -1 }, curve: G.curveOf(null), lutTried: false, errs: 0 };
    if (!P.ovS.cfg) P.ovS = { cfg: defCfg(), sets: [], idx: -1 }; P.cfg = P.ovS.cfg; P.cfg.op = Object.assign(defCfg().op, P.cfg.op || {});
    try { P.gl = G.create(cv); } catch (e) { P.gl = null; }
    const me = { el: root, close: () => close() }; P.me = me; KIT.layers.push(me);
    document.addEventListener('keydown', onWipeKey, true); document.addEventListener('keydown', onKey, true); root.addEventListener('click', onClick); root.addEventListener('input', onInput); root.addEventListener('pointerdown', onWipeDown); root.addEventListener('dblclick', onWipeDbl); root.addEventListener('change', onInput);
    root.addEventListener('pointerdown', onPointer); root.addEventListener('dblclick', (e) => { if (e.target.closest('.pl-stage') && !e.target.closest('.pl-mm,#pl-wipe')) toggleMax(); });
    root.addEventListener('mousedown', (e) => { if (e.button === 1 && e.target.closest('.pl-frame')) e.preventDefault(); });                 /* a middle-button drag pans: no browser autoscroll */
    ['gesturestart', 'gesturechange', 'gestureend'].forEach((n) => root.addEventListener(n, onGesture));                                         /* Safari: the trackpad pinch arrives as gesture events */
    P.ro = new ResizeObserver(() => layout()); P.ro.observe($('#pl-stage', root));
    P.bro = new ResizeObserver(() => scrubLayout()); P.bro.observe($('#pl-bar', root));
    root.addEventListener('wheel', onWheel, { passive: false }); window.addEventListener('scroll', onPageScroll, true); document.documentElement.classList.add('pl-open');
    applyDock();
    P.meterT = setInterval(meters, 100);
    V.addEventListener('loadedmetadata', () => { P.vready = true; if (V.videoWidth) { P.w = V.videoWidth; P.h = V.videoHeight; } layout(); seek(P.frame, true); });
    V.addEventListener('seeked', () => { P.seeking = false; afterSeek(); });
    V.addEventListener('ended', () => pause());
    V.addEventListener('error', () => { if (P.mode === 'video') { P.mode = 'still'; stateBanner('The picture could not be played here. Showing exact frames instead.', 'warn'); showStill(P.frame); } });
    requestAnimationFrame(() => root.classList.add('on'));
    drawStatic(); loadInfo().then(() => { const b = $('[data-pl="play"]', root); if (b && !b.disabled) b.focus(); });
    if (window.DITLocate && !c.standalone) DITLocate.player(P);                                   /* OBJECT FINDER: Objects (boxes on demand) and Find objects in the view tools (ui/locate.js) */
    return P;
  }
  function close(silent) {
    if (!P) return; if (P.c.standalone && silent !== true) { if (document.fullscreenElement) try { document.exitFullscreen(); } catch (e) {} return; }   /* SOLO: the window is the player, Esc only leaves full screen */
    const p = P; P = null;
    pauseRaw(p); cancelAnimationFrame(p.vq); clearTimeout(p.zT); clearInterval(p.meterT); clearInterval(p.pollT); clearInterval(p.revT); clearTimeout(p.filmT); if (p.ro) p.ro.disconnect(); if (p.bro) p.bro.disconnect();
    window.removeEventListener('scroll', onPageScroll, true); document.documentElement.classList.remove('pl-open');
    document.removeEventListener('keydown', onWipeKey, true); document.removeEventListener('keydown', onKey, true);
    const i = KIT.layers.indexOf(p.me); if (i >= 0) KIT.layers.splice(i, 1);
    try { if (p.A) p.A.ctx.close(); } catch (e) {}
    try { if (document.fullscreenElement) document.exitFullscreen(); } catch (e) {}
    p.root.classList.remove('on'); const fin = () => p.root.remove(); if (reduced() || silent === true) fin(); else setTimeout(fin, 220);
    try { p.V.removeAttribute('src'); p.V.load(); } catch (e) {}
    if (silent !== true && p.back && p.back.focus && document.contains(p.back)) p.back.focus();
  }

  /* ------------------------------------------------------------ tools drawer (toggle + resize) and the scroll lock */
  function applyDock() {
    const p = P; if (!p) return; const d = p.dock; d.w = clamp(Math.round(+d.w || DOCK.def), DOCK.min, DOCK.max); p.root.style.setProperty('--pl-dw', d.w + 'px');
    p.root.classList.toggle('dock-off', !d.open); const b = $('[data-pl="tools"]', p.root); if (b) b.setAttribute('aria-pressed', String(!!d.open));
    const rz = $('#pl-rz', p.root); if (rz) { rz.setAttribute('aria-valuenow', d.w); rz.hidden = !d.open; }
    const sd = $('#pl-side', p.root); if (sd) sd.inert = !d.open;                 /* a hidden drawer is out of the tab order too */
  }
  function setDock(patch, save) { const p = P; if (!p) return; Object.assign(p.dock, patch); applyDock(); if (save !== false) lsSet('dit-pl-dock', { open: p.dock.open, w: p.dock.w }); layout(); }
  /* The page behind never scrolls while the player is open (desktop: the wheel anywhere over the player, the picture side and the scrim included, scrolls the tools drawer; phone: the sheet scrolls). */
  const scroller = () => { const p = P; if (!p) return null; const s = $('#pl-side', p.root), b = $('.pl-body', p.root); const can = (e) => e && e.scrollHeight > e.clientHeight + 1 && /(auto|scroll)/.test(getComputedStyle(e).overflowY); return can(s) ? s : can(b) ? b : null; };
  function onWheel(e) {
    const p = P; if (!p) return; const t = e.target;
    if (ZG.isZoom(e) && t.closest && t.closest('#pl-stage')) {                      /* Command + scroll, or a trackpad pinch, over the picture: zoom about the pointer (plain scroll keeps its job) */
      e.preventDefault(); const r = $('#pl-frame', p.root).getBoundingClientRect(); zoomTo(p.z * ZG.factor(e), clamp(e.clientX - r.left, 0, r.width), clamp(e.clientY - r.top, 0, r.height)); return;
    }
    if (e.ctrlKey) return; if (t.closest && t.closest('.pl-menu')) { const m = t.closest('.pl-menu'), up = e.deltaY < 0; if ((up && m.scrollTop <= 0) || (!up && m.scrollTop + m.clientHeight >= m.scrollHeight - 1) || m.scrollHeight <= m.clientHeight + 1) e.preventDefault(); return; }
    const sc = scroller(), dy = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaMode === 2 ? e.deltaY * (sc ? sc.clientHeight : 400) : e.deltaY;
    if (sc && sc.contains(t) && ((dy < 0 && sc.scrollTop > 0) || (dy > 0 && sc.scrollTop + sc.clientHeight < sc.scrollHeight - 1))) return;     /* inside the drawer: the browser scrolls it, smoothly */
    e.preventDefault(); if (sc) sc.scrollTop += dy;                                                                                                  /* anywhere else on the player: the drawer takes the wheel, the page never does */
  }
  function onGesture(e) {
    const p = P; if (!p || !e.target.closest || !e.target.closest('#pl-stage')) return; e.preventDefault();
    if (e.type === 'gesturestart') { p.g0 = p.z; return; } if (e.type !== 'gesturechange') return;
    const r = $('#pl-frame', p.root).getBoundingClientRect(); zoomTo((p.g0 || 1) * e.scale, clamp((e.clientX == null ? r.left + r.width / 2 : e.clientX) - r.left, 0, r.width), clamp((e.clientY == null ? r.top + r.height / 2 : e.clientY) - r.top, 0, r.height));
  }
  function onPageScroll(e) { const p = P; if (!p) return; const t = e.target; if (t !== document && t !== document.documentElement && t !== document.scrollingElement) return; if (window.scrollY !== p.y0) window.scrollTo(window.scrollX, p.y0); }

  /* ------------------------------------------------------------ scrub bar: minute and 15 s ticks, filmstrip */
  const TC_W = 78;                 /* px a minute label needs */
  function scrubLayout() { const p = P; if (!p) return; ticks(); filmSlots(); }
  function ticks() {
    const p = P, bar = $('#pl-bar', p.root); if (!bar) return; const W = bar.clientWidth, n = p.n, fps = p.fps || 25, hold = $('#pl-tks', p.root), lab = $('#pl-tl', p.root);
    if (!W || n < 2) { hold.innerHTML = ''; lab.innerHTML = ''; return; }
    const secs = (n - 1) / fps, pps = W / secs, key = [W, n, fps, p.tc0, p.drop].join('|'); if (p.tkKey === key) return; p.tkKey = key;
    const q = pps * 15 >= 6;                                                       /* 15 s ticks drop out when they are closer than ~6 px */
    let mstep = 60; for (const s of [60, 300, 600, 1800, 3600, 7200]) { mstep = s; if (pps * s >= 6) break; }       /* a very long clip: minute ticks thin out to 5 / 10 / 30 min */
    let h = '', hl = '', lastLab = -1e9; const pos = (s) => (s * fps / (n - 1) * 100);
    const every = Math.max(1, Math.ceil(TC_W / Math.max(1, pps * mstep)));        /* label every k-th minute so labels never overlap */
    for (let s = 15, i = 0; s <= secs + 1e-6; s += 15) {
      const m = s % mstep === 0, mn = s % 60 === 0;
      if (m) { const k = s / mstep; h += `<i class="tk m" style="left:${pos(s).toFixed(3)}%"></i>`; if (k % every === 0) { const x = s * pps, edge = x < TC_W / 2 ? 'l' : (W - x < TC_W / 2 ? 'r' : ''); hl += `<span class="${edge}" style="left:${pos(s).toFixed(3)}%">${tcText(p.tc0 + Math.round(s * fps), fps, p.drop)}</span>`; } }
      else if (q && !mn) h += `<i class="tk q" style="left:${pos(s).toFixed(3)}%"></i>`;
      else if (q && mn && mstep > 60) h += `<i class="tk q" style="left:${pos(s).toFixed(3)}%"></i>`;
    }
    hold.innerHTML = h; lab.innerHTML = hl;
  }
  /* The filmstrip: GET /api/clip/<id>/filmstrip?n=<slots> -> {state: ready|building|off, frames: [{i, t, url}]}. The slots exist from the start (fixed count for the bar width), so frames only fade in. Power saver, a clip without a database id (the
     standalone Player) and state "off" keep the plain bar. */
  const filmUrl = (c, n) => `/clip/${c.clip_id || c.job_id + '~' + encodeURIComponent(c.rel)}/filmstrip?n=${n}`;
  function filmSlots() {
    const p = P, f = p.film, bar = $('#pl-bar', p.root); if (!bar || !bar.clientWidth) return;
    if (!bar.clientHeight) return; const n = Math.max(4, Math.ceil(bar.clientWidth / (bar.clientHeight * 16 / 9))); if (f.slots === n) return;
    f.slots = n; const fs = $('#pl-fs', p.root); fs.innerHTML = '<i></i>'.repeat(n); f.drawn = {}; filmPaint();
    if (f.state === 'idle' || f.state === 'ready') filmFetch();
  }
  function filmOff() { const p = P; p.film.state = 'off'; $('#pl-bar', p.root).classList.remove('film'); }
  async function filmFetch() {
    const p = P, f = p.film, c = p.c; clearTimeout(p.filmT);
    if (saver() || c.base || c.standalone || !f.slots) return filmOff();
    const my = f.slots; f.state = f.state === 'building' ? 'building' : 'loading'; let j;
    try { j = await api(filmUrl(c, my)); } catch (e) { if (P === p) filmOff(); return; }
    if (P !== p || f.slots !== my) return;
    f.state = j && j.state || 'off'; if (f.state === 'off') return filmOff();
    (j.frames || []).forEach((x) => { f.frames[x.i] = x.url; }); filmPaint();
    if (f.state === 'building') { f.tries = (f.tries || 0) + 1; if (f.tries < 60) p.filmT = setTimeout(filmFetch, 2500); }
  }
  function filmPaint() {
    const p = P, f = p.film, fs = $('#pl-fs', p.root), kids = fs.children; let any = false;
    for (let i = 0; i < kids.length; i++) {
      const u = f.frames[i]; if (!u) continue; any = true; if (f.drawn[i] === u) continue; f.drawn[i] = u;
      const im = new Image(); im.onload = () => { if (P === p && kids[i]) { kids[i].style.backgroundImage = `url("${u.replace(/"/g, '%22')}")`; kids[i].classList.add('on'); } }; im.src = u;
    }
    $('#pl-bar', p.root).classList.toggle('film', any);
  }

  /* ------------------------------------------------------------ loading the clip */
  async function loadInfo() {
    const p = P, c = p.c; let info;
    try { info = await api(base(c) + '/play'); } catch (e) { info = { status: 'error', error: e.message }; }
    if (P !== p) return;
    p.info = info; apply();
    clearInterval(p.pollT);
    if (info.status === 'building') p.pollT = setInterval(async () => { try { const j = await api(base(c) + '/play'); if (P !== p) return; p.info = j; if (j.status !== 'building') { clearInterval(p.pollT); } apply(); } catch (e) {} }, 2000);
  }
  function apply() {
    const p = P, c = p.c, i = p.info || {}, first = !p.applied; p.applied = true;
    p.fps = +i.fps || +c.fps || p.fps; if (i.width) { p.w = +i.width; p.h = +i.height || p.h; }
    p.n = Math.max(1, +i.duration_frames || Math.round((+c.duration || 0) * p.fps) || p.n);
    p.drop = isDF(i.tc_start || c.tc); p.tc0 = tcFrames(i.tc_start || c.tc, p.fps) || 0; p.curve = G.curveFor(i); p.fileSq = squeezeOf(i, c); setSqueeze();
    /* a clip that is on the other Mac or on an unplugged drive has no frames here: never ask /frame for it, show the synced poster */
    p.noStill = !!(i.on_other_mac || (i.location && i.location !== 'here') || i.status === 'other_mac' || c.on_peer || c.peer);
    p.audio = (i.audio || []).slice(); p.chapters = i.chapters || [];
    const kindTxt = i.kind === 'native' ? 'Original file' : i.kind === 'proxy' ? 'Proxy' : '';
    $('#pl-chips', p.root).innerHTML = [c.camera, kindTxt, i.codec || c.codec, (i.width ? i.width + 'x' + i.height : c.res), p.fps + ' fps', i.camera_log].concat(c.standalone ? [i.tc_start && 'TC ' + i.tc_start, p.n && dur(p.n, p.fps)] : []).filter(Boolean).map((x) => `<span class="chip">${esc(x)}</span>`).join('');
    const st = i.status;
    if (st === 'ready' && i.src) {
      if (p.mode !== 'video' || p.srcUrl !== i.src) { p.mode = 'video'; p.srcUrl = i.src; p.vready = false; p.V.src = i.src; p.V.load(); }
      stateBanner('');
    } else {
      p.mode = 'still'; p.vready = false; p.srcUrl = null;
      if (st === 'building') {
        const pr = i.progress != null ? i.progress : (i.build && (i.build.frac != null ? i.build.frac : i.build.progress)), pct = pr == null ? null : Math.round(clamp(+pr, 0, 1) * 100);
        stateBanner(`<b>Building a proxy</b> ${pct == null ? '· this takes a moment' : '· ' + pct + '%'} · exact frames meanwhile`, 'info', `${pct == null ? '' : `<span class="bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct}" aria-label="Proxy build progress"><i style="width:${pct}%"></i></span>`}<button type="button" class="btn" data-pl="build">Build now</button>`);
      } else if (st === 'other_mac' || i.on_other_mac || i.location === 'other_mac' || i.on_peer || c.on_peer || c.peer) stateBanner(`<b>This clip is on the other Mac.</b> Open the player on ${esc(i.peer || 'the other Mac')}.`, 'info');
      else if (st === 'offline' || i.location === 'missing') { const o = i.offline || {}; stateBanner(`<b>Media Offline</b> &middot; ${esc(o.reason || 'The file is not on a drive that is plugged in.')}`, 'warn', c.job_id != null && !c.standalone && !S.ro ? '<button type="button" class="btn" data-pl-relink>Relink&hellip;</button>' : ''); }   /* Resolve calls it Media Offline; Relink... opens the same dialog as the Clips tab */
      else if (st === 'needs_decoder') { const sg = i.signup; stateBanner(`<b>Needs a decoder.</b> ${esc(i.decoder_note || 'This format needs a decoder that is not installed here. Nothing is wrong with the clip.')}`, 'info', `${window.DITReady ? (i.needs ? DITReady.gate(i.needs) : DITReady.need('raw')) : ''}${sg && sg.url ? ` <a href="${esc(sg.url)}" target="_blank" rel="noopener">${esc(sg.what || 'Get the decoder')}</a>` : ''}`); }
      else if (st === 'unsupported') stateBanner(`<b>Cannot be played here.</b> ${esc(i.decoder_note || ('The ' + (i.codec || c.codec || 'format') + ' format is not supported by the player.'))}`, 'info', i.can_build_proxy ? '<button type="button" class="btn" data-pl="build">Build proxy</button>' : '');
      else if (st === 'error') stateBanner(`<b>The player could not start.</b> ${esc(i.error || '')}`, 'warn', `<button type="button" class="btn" data-pl="retry">Try again</button>`);
      else stateBanner(`<b>No playable picture yet.</b>`, 'info', `<button type="button" class="btn" data-pl="build">Build proxy</button>`);
      showStill(p.frame);
    }
    if (first) { audioSetup(); lutSetup(); }
    drawStatic(); layout(); ui(); p.tkKey = null; scrubLayout();
  }
  function stateBanner(html, kind, btn) {
    const e = $('#pl-state', P.root); if (!html) { e.hidden = true; e.innerHTML = ''; return; }
    e.hidden = false; e.className = 'pl-state note ' + (kind === 'warn' ? '' : 'info'); e.innerHTML = `<span class="grow pl-stx">${html}</span>${btn || ''}`; e.dataset.state = (P.info && P.info.status) || '';
    const tx = $('.pl-stx', e); if (tx) tx.title = tx.textContent;                  /* one line in the status slot; the full sentence is in the tooltip */
  }

  /* ------------------------------------------------------------ layout, painting */
  /* Anamorphic media: the stored pixels are squeezed. The picture and EVERY frame line use the desqueezed (display) shape, so a 2.35 mask is right on anamorphic files (review dp-4).
     The squeeze comes from the file (info.squeeze, or the pixel aspect info.pixel_aspect / info.sar as a number, "n:m" or {num, den}); the Frame section of the tools panel can override it per camera. */
  function squeezeOf(i, c) {
    const num = (v) => { if (v == null || v === '') return 0; if (typeof v === 'number') return v; if (typeof v === 'object') return +v.num && +v.den ? +v.num / +v.den : 0; const m = /^\s*([\d.]+)\s*[:/]\s*([\d.]+)\s*$/.exec(String(v)); return m ? (+m[2] ? +m[1] / +m[2] : 0) : (+v || 0); };
    const s = num(i.squeeze) || num(i.anamorphic_squeeze) || num(i.pixel_aspect) || num(i.sar) || num(c.squeeze); return s > 1.01 && s < 4 ? s : 1;
  }
  function setSqueeze() { const p = P; p.sq = p.sqSel === 'auto' ? (p.fileSq || 1) : (+p.sqSel || 1); }
  function layout() {
    if (!P) return; const st = $('#pl-stage', P.root), fr = $('#pl-frame', P.root), ar = (P.w * (P.sq || 1)) / P.h || 16 / 9, dpr = window.devicePixelRatio || 1;
    const sw = st.clientWidth, sh = st.clientHeight; if (!sw || !sh) return;
    const fw = Math.min(sw, sh * ar); fr.style.width = Math.round(fw) + 'px'; fr.style.height = Math.round(fw / ar) + 'px';        /* the frame is always the fitted box; zoom is a transform inside it (no 100% mode) */
    const cw = Math.min(Math.round(fw * dpr), 1920); const chh = Math.round(cw / ar);
    if (P.cv.width !== cw || P.cv.height !== chh) { P.cv.width = cw; P.cv.height = chh; }
    applyView(true); paint();
  }

  /* ------------------------------------------------------------ zoom and pan (Command + scroll / pinch, mini-map, Fit)
     State: p.z (1 = fit .. ZMAX) and p.cx, p.cy (the middle of the view, 0..1 of the picture). The picture (video, canvas, still) moves with ONE GPU transform on .pl-zm. Every overlay is drawn on a layer that has the size of the ZOOMED
     picture and the same translation (guides: frame lines, mask, grid, safe areas; the object boxes), so lines keep their pixel width and labels their size, and all of them stay exactly on the picture. The Compare wipe maps its x the same way. */
  function view() {
    const p = P, fr = p.fr || (p.fr = $('#pl-frame', p.root)), W = fr.clientWidth, H = fr.clientHeight, z = p.z || 1;
    if (!W || !H) return { W: 0, H: 0, z, pw: 0, ph: 0, tx: 0, ty: 0 };
    const pw = W * z, ph = H * z, tx = clamp(W / 2 - p.cx * pw, W - pw, 0), ty = clamp(H / 2 - p.cy * ph, H - ph, 0);
    p.cx = (W / 2 - tx) / pw; p.cy = (H / 2 - ty) / ph;                                     /* the pan never leaves the picture */
    return { W, H, z, pw, ph, tx, ty };
  }
  function applyView(full) {
    const p = P; if (!p) return; const v = view(); if (!v.W) return;
    p.fit = p.z <= 1.001; if (p.fit) { p.z = 1; p.cx = p.cy = .5; }
    const r = p.root, T = p.fit ? '' : `translate3d(${v.tx.toFixed(2)}px,${v.ty.toFixed(2)}px,0)`;
    r.classList.toggle('zoomed', !p.fit);
    $('#pl-zm', r).style.transform = p.fit ? '' : `${T} scale(${v.z.toFixed(4)})`;
    const lay = (el) => { if (!el) return; el.style.right = 'auto'; el.style.bottom = 'auto'; el.style.left = '0'; el.style.top = '0'; el.style.width = v.pw.toFixed(2) + 'px'; el.style.height = v.ph.toFixed(2) + 'px'; el.style.transform = T; };
    lay($('#pl-guides', r)); lay($('.loc-ov', r));
    const key = [v.W, v.H, v.z.toFixed(4)].join('|'), changed = full || p.vkey !== key; p.vkey = key;
    if (changed) { guides(); clearTimeout(p.zT); p.zT = setTimeout(() => { if (P === p && p.showStill && p.stillW && frameW() !== p.stillW) showStill(p.frame); }, 220); }        /* a still is fetched sharper when the zoom needs it */
    const fb = $('[data-pl="fit"]', r); if (fb) fb.setAttribute('aria-pressed', String(p.fit));
    wipeSync(); mmSync(v, changed); badge();
  }
  function queueView() { const p = P; if (!p || p.vq) return; p.vq = requestAnimationFrame(() => { p.vq = 0; if (P === p) applyView(); }); }
  function zoomTo(z1, mx, my) {                                                   /* zoom to z1, keeping the picture point under (mx, my) (frame pixels) where it is */
    const p = P; if (!p) return; const v = view(); if (!v.W) return; z1 = clamp(z1, 1, ZMAX); if (z1 < 1.001) z1 = 1;
    if (Math.abs(z1 - p.z) < 1e-4) return;
    const tx = ZG.anchor(mx, v.tx, v.z, z1), ty = ZG.anchor(my, v.ty, v.z, z1);
    p.z = z1; p.cx = (v.W / 2 - tx) / (v.W * z1); p.cy = (v.H / 2 - ty) / (v.H * z1); queueView();
  }
  function fitView() { const p = P; if (!p) return; p.z = 1; p.cx = p.cy = .5; applyView(); }
  function panBy(dx, dy) { const p = P; if (!p || p.z <= 1.001) return; const v = view(); p.cx -= dx / v.pw; p.cy -= dy / v.ph; view(); queueView(); }
  function panTo(nx, ny) { const p = P; if (!p || p.z <= 1.001) return; p.cx = nx; p.cy = ny; view(); queueView(); }
  /* the mini-map: the whole current frame as a small live picture at the bottom right of the picture, the visible part marked by a rectangle. Hidden while fitted. */
  function mmSync(v, redraw) {
    const p = P, mm = $('#pl-mm', p.root); if (!mm) return;
    const on = p.z > 1.001 && v.W >= 120 && v.H >= 80; if (mm.hidden === on) { mm.hidden = !on; if (on) redraw = true; } if (!on) return;
    let w = Math.min(200, v.W * .22), h = w * v.H / v.W; if (h > v.H * .4) { h = v.H * .4; w = h * v.W / v.H; } w = Math.round(w); h = Math.round(h);
    if (mm._w !== w || mm._h !== h) { const c = $('canvas', mm), d = Math.min(2, window.devicePixelRatio || 1); mm._w = w; mm._h = h; mm.style.width = w + 'px'; mm.style.height = h + 'px'; c.width = Math.round(w * d); c.height = Math.round(h * d); redraw = true; }
    const r = $('.pl-mr', mm); r.style.left = (-v.tx / v.pw * 100).toFixed(3) + '%'; r.style.top = (-v.ty / v.ph * 100).toFixed(3) + '%'; r.style.width = (v.W / v.pw * 100).toFixed(3) + '%'; r.style.height = (v.H / v.ph * 100).toFixed(3) + '%';
    if (redraw) { if (!p.cv.hidden) { p.mmT = 0; paint(); } else mmDraw(); }          /* a WebGL canvas can only be copied in the task that drew it, so the GL picture is repainted (paint() copies it) */
  }
  function mmDraw() {
    const p = P; if (!p) return; const mm = $('#pl-mm', p.root); if (!mm || mm.hidden) return; const c = $('canvas', mm), s = !p.cv.hidden ? p.cv : curSrc(); if (!s) return;
    try { c.getContext('2d').drawImage(s, 0, 0, c.width, c.height); } catch (e) { /* a source that is not ready yet: the next paint draws it */ }
  }
  const curSrc = () => { const p = P; if (p.mode === 'still' || (p.showStill && p.img.complete && p.img.naturalWidth)) return p.img.naturalWidth ? p.img : null; return p.V.readyState >= 2 ? p.V : null; };
  function lutActive() { return !!(P.lutOn && P.lutParsed && P.gl && P.gl.hasLut()); }
  function paint() {
    const p = P; if (!p || document.hidden) return; const s = curSrc();      /* nothing is drawn while the tab is hidden */
    const gl = p.gl && (lutActive() || p.tool !== 'none' || p.peak);
    p.cv.hidden = !gl;
    const showImg = p.mode === 'still' || p.showStill;
    p.img.hidden = !showImg; p.V.style.opacity = (showImg || gl) ? 0 : 1; if (gl) p.img.style.opacity = 0; else p.img.style.opacity = 1;
    if (gl && s) {
      const o = { lut: lutActive(), split: p.split && lutActive(), splitX: p.splitX, mode: (p.tool === 'false' && p.curve.unknown) ? 'none' : p.tool, curve: p.curve.i, z1: p.z1, skin2: p.z2, peak: p.peak, pcol: PEAK[p.pcol], pt: .30 - p.psv * .002, t: saver() ? 0 : performance.now() / 1000, fcA: p.cfg.op.fc / 100, zbA: p.cfg.op.zebra / 100, pkA: p.cfg.op.peak / 100 };
      p.drawn = p.gl.draw(s, o);
    }
    if (p.z > 1.001) { const now = performance.now(); if (!p.playing || now - (p.mmT || 0) > 66) { p.mmT = now; mmDraw(); } }      /* the mini-map follows the picture (at most ~15 a second while playing) */
    legend(); badge();
  }
  const frameW = () => { const z = Math.min(P.z || 1, 3), w = Math.min(z > 1.001 ? 1920 : 1280, Math.max(320, Math.round(($('#pl-frame', P.root).clientWidth || 640) * z * (window.devicePixelRatio || 1) / 160) * 160)); return w; };
  function showStill(f) {
    const p = P; if (!p) return; const my = ++p.tok; p.showStill = true; p.stillW = frameW();
    const im = p.img; im.onload = () => { if (P === p && my === p.tok) { if (!p.w || p.mode === 'still') { p.w = im.naturalWidth; p.h = im.naturalHeight; layout(); } paint(); } };
    im.onerror = () => { if (P === p && my === p.tok) { im.removeAttribute('src'); const c = p.c; if (c.thumb) im.src = `/api/thumb/${c.job_id}/${encodeURIComponent(c.rel)}`; p.stillMissing = true; ui(); } };
    if (p.noStill) { p.stillMissing = true; const c = p.c; if (c.thumb || (p.info && p.info.status === 'offline' && c.job_id != null)) { const u = `/api/thumb/${c.job_id}/${encodeURIComponent(c.rel)}`; if (im.getAttribute('src') !== u) im.src = u; } else im.removeAttribute('src'); return; }
    p.stillMissing = false; im.src = `/api${base(p.c)}/frame?f=${f}&w=${p.stillW}`;
  }

  /* ------------------------------------------------------------ transport */
  const curFrame = () => (P.mode === 'video' && P.vready ? clamp(Math.floor(P.V.currentTime * P.fps + 1e-3), 0, P.n - 1) : P.frame);
  function seek(f, quiet) {
    const p = P; if (!p) return; f = clamp(Math.round(f), 0, p.n - 1); p.frame = f;
    if (p.mode === 'video' && p.vready) { p.seeking = true; p.V.currentTime = (f + .5) / p.fps; if (p.wantStills || p.exact) showStill(f); else p.showStill = false; }
    else showStill(f);
    if (p.playing && p.mode === 'video') audioStart();
    ui(); if (!quiet) paint();
  }
  function afterSeek() {
    const p = P; if (!p) return;
    if (!p.wantStills && !p.exact && 'requestVideoFrameCallback' in p.V && !p.playing) {
      p.V.requestVideoFrameCallback((now, md) => { if (P !== p) return; const got = Math.round(md.mediaTime * p.fps - .5); if (Math.abs(got - p.frame) >= 2 && p.mode === 'video') { p.exact = true; showStill(p.frame); } else paint(); });
    }
    paint(); ui();
  }
  function play() {
    const p = P; if (!p || p.mode !== 'video' || !p.vready) { toast('Play opens when the proxy is ready. You can step through exact frames meanwhile.', 3000); return; }
    stopRev(); if (p.frame >= p.n - 1) seek(0, true);
    p.showStill = false; p.img.hidden = true; p.playing = true; p.V.playbackRate = p.rate;
    audioInit(); if (p.A && p.A.ctx.state === 'suspended') p.A.ctx.resume();
    p.V.play().then(() => { audioStart(); }).catch(() => { p.playing = false; ui(); });
    tick(); ui();
  }
  function pauseRaw(p) { if (!p) return; p.playing = false; try { p.V.pause(); } catch (e) {} audioStop(p); cancelAnimationFrame(p.raf); try { if (p.vcb && p.V.cancelVideoFrameCallback) p.V.cancelVideoFrameCallback(p.vcb); } catch (e) {} }
  function pause() { const p = P; if (!p) return; pauseRaw(p); animCheck(); p.rate = 1; p.V.playbackRate = 1; stopRev(); p.frame = curFrame(); if (p.wantStills || p.exact) showStill(p.frame); ui(); paint(); }
  const toggle = () => (P.playing || P.rev ? pause() : play());
  function tick() {
    const p = P; if (!p || !p.playing) return;
    p.frame = curFrame(); p.tickN = (p.tickN || 0) + 1;
    if (p.loop && p.inF != null && p.outF != null && p.frame >= p.outF) seek(p.inF, true);
    if (p.tickN % 20 === 0) audioDrift();
    ui(); paint(); nextTick();
  }
  /* one repaint per NEW picture (requestVideoFrameCallback) instead of one per display refresh; the display refresh is only the fallback */
  function nextTick() { const p = P; if (!p || !p.playing) return; if (p.V.requestVideoFrameCallback) p.vcb = p.V.requestVideoFrameCallback(() => tick()); else p.raf = requestAnimationFrame(tick); }
  function step(df) { const p = P; if (p.playing || p.rev) pause(); seek(p.frame + df); }
  function shuttle(dir) {
    const p = P; if (!p) return; const sp = [1, 2, 4, 8];
    if (dir > 0) { if (p.rev) { stopRev(); } const i = p.playing && p.rate >= 1 ? Math.min(sp.indexOf(p.rate) + 1, 3) : 0; p.rate = sp[Math.max(i, 0)] || 1; if (!p.playing) { play(); } p.V.playbackRate = p.rate; audioStart(); }
    else {
      const cur = p.rev ? Math.abs(p.rev) : 0, nx = sp[Math.min(sp.indexOf(cur) + 1, 3)] || 1; pauseRaw(p); p.rate = 1; stopRev(); p.rev = -nx;
      p.revT = setInterval(() => { if (!P) return; if (p.frame <= 0) { pause(); return; } seek(p.frame + p.rev, false); }, 100);
    }
    ui();
  }
  function stopRev() { if (P && P.revT) { clearInterval(P.revT); P.revT = null; } if (P) P.rev = 0; }

  /* ------------------------------------------------------------ sound: WebAudio */
  function audioInit() {
    const p = P; if (p.A || p.noAudio) return; const Ctx = window.AudioContext || window.webkitAudioContext; if (!Ctx) { p.noAudio = true; return; }
    const ctx = new Ctx(), g = ctx.createGain(), an = ctx.createAnalyser(); an.fftSize = 1024;
    try { const s = ctx.createMediaElementSource(p.V); s.connect(g); } catch (e) {}
    g.connect(an); an.connect(ctx.destination); p.A = { ctx }; p.cam.gain = g; p.cam.an = an; audioGains(); loadRecorders();
  }
  function audioSetup() {
    const p = P, c = p.c, list = p.audio, camE = list.find((a) => a.kind === 'camera');
    p.cam = { key: 'cam', group: 'camera', label: (camE && camE.label) || nameOf(c), mute: false };
    p.rec = list.filter((a) => a.kind !== 'camera').map((a, n) => {
      const L = ((c.link && c.link.links) || []).find((l) => (l.other && (a.label || '').indexOf(l.other.name) >= 0)) || ((c.link && c.link.links) || [])[n] || {};
      return { key: 'r' + n, group: 'rec', label: a.label || (L.other && L.other.name) || 'Recorder', src: a.src, ab: a.ab, kind: a.kind, sr: +a.sample_rate || 48000, off: a.offset_samples == null ? null : +a.offset_samples / (+a.sample_rate || 48000), offS: a.offset_samples, ch: a.channels, method: a.method || L.method || '', mute: false, st: 'idle' };
    });
    renderSound();
  }
  function loadRecorders() {
    const p = P; if (!p.A) return;
    p.rec.forEach(async (t) => {
      if (t.st !== 'idle' || !t.src) return; t.st = 'loading'; renderSound();
      try {
        let ab = t.ab; if (!ab) { const r = await fetch(t.src); if (!r.ok) throw new Error(r.statusText); ab = await r.arrayBuffer(); }  if (P !== p) return;
        t.buf = await p.A.ctx.decodeAudioData(ab); t.gain = p.A.ctx.createGain(); t.an = p.A.ctx.createAnalyser(); t.an.fftSize = 1024; t.gain.connect(t.an); t.an.connect(p.A.ctx.destination); t.st = 'ready';
        audioGains(); if (p.playing) audioStart();
      } catch (e) { t.st = 'failed'; t.err = e.message; }
      if (P === p) renderSound();
    });
  }
  const hasRec = () => P.rec && P.rec.length > 0;
  const effSrc = () => (hasRec() ? P.srcSel : 'camera');
  function audioGains() {
    const p = P; if (!p || !p.A) return; const sel = effSrc(), ok = p.rate === 1 && !p.rev, t0 = p.A.ctx.currentTime;
    const on = (t) => !t.mute && ok && ((t.group === 'camera' && sel !== 'recorder') || (t.group === 'rec' && sel !== 'camera'));
    if (p.cam.gain) p.cam.gain.gain.setTargetAtTime(on(p.cam) ? 1 : 0, t0, .008);
    p.rec.forEach((t) => { if (t.gain) t.gain.gain.setTargetAtTime(on(t) ? 1 : 0, t0, .008); });
  }
  function audioStop(p) { (p.rec || []).forEach((t) => { if (t.node) { try { t.node.stop(); } catch (e) {} try { t.node.disconnect(); } catch (e) {} t.node = null; } }); }
  function audioStart() {
    const p = P; if (!p || !p.A || !p.playing) return; audioStop(p); audioGains();
    const ctx = p.A.ctx, lead = .04, vt = p.V.currentTime + lead * p.rate;
    p.rec.forEach((t) => {
      if (!t.buf || t.off == null) return; const n = ctx.createBufferSource(); n.buffer = t.buf; n.playbackRate.value = p.rate; n.connect(t.gain);
      const pos = vt + t.off, when = ctx.currentTime + lead;      /* pos = the recorder sample position that lines up with the picture at the moment the sound starts */
      if (pos >= 0) { if (pos < t.buf.duration) n.start(when, pos); } else n.start(when + (-pos) / p.rate, 0);
      t.node = n; t.t0 = when; t.p0 = pos;
    });
  }
  function audioDrift() {
    const p = P; if (!p.A || !p.playing) return; const ctx = p.A.ctx;
    for (const t of p.rec) { if (!t.node || t.t0 == null) continue; const want = p.V.currentTime + t.off, got = t.p0 + (ctx.currentTime - t.t0) * p.rate; if (ctx.currentTime > t.t0 && Math.abs(want - got) > .045) { audioStart(); return; } }
  }
  function meters() {
    const p = P; if (!p || !p.A || document.hidden || !(p.playing || p.meterTail > 0)) return; p.meterTail = p.playing ? 6 : (p.meterTail || 0) - 1; const buf = new Float32Array(512);
    [p.cam].concat(p.rec).forEach((t) => {
      const el = $(`[data-mtr="${t.key}"] i`, p.root); if (!el || !t.an) return; t.an.getFloatTimeDomainData(buf); let s = 0; for (let k = 0; k < buf.length; k++) s += buf[k] * buf[k];
      const db = 20 * Math.log10(Math.sqrt(s / buf.length) + 1e-6); el.style.width = clamp((db + 60) / 60 * 100, 0, 100).toFixed(0) + '%';
    });
  }
  function renderSound() {
    const p = P; if (!p) return; const c = p.c, rc = p.rec[0], eff = effSrc(), nc = ((c.link && c.link.cands) || []).length;
    const noRecWhy = nc ? `${nc} possible recorder file${nc > 1 ? 's' : ''}, none paired yet. Pair one in Match.` : 'No recorder file is linked to this clip yet.';
    const sub = {
      camera: p.cam.label,
      recorder: rc ? `${rc.label}${rc.offS != null ? ' · ' + fmtOff(rc.offS, rc.sr, p.fps) : ''}${rc.method ? ' · ' + (window.DITSync && DITSync.METHOD ? rc.method : rc.method) : ''}` : 'not linked',
      both: 'camera and recorder together',
    };
    /* short labels only; the file, offset and method are the tooltip (and a hidden line for screen readers) and the Sound list in the tools panel. A missing recorder says "not linked" in its own tooltip. */
    const btn = (k, l, dis) => `<button type="button" role="radio" class="pl-sb" data-src="${k}" aria-checked="${eff === k}" ${dis ? 'disabled' : ''} title="${esc(dis ? noRecWhy : l + ': ' + sub[k])}"><b>${l}</b><small class="sr">${esc(sub[k])}</small></button>`;
    $('#pl-snd', p.root).innerHTML = `<div class="pl-src" role="radiogroup" aria-label="Sound source (A)">${btn('camera', 'Camera')}${btn('recorder', 'Recorder', !hasRec())}${btn('both', 'Both', !hasRec())}</div>`;
    const row = (t, name, line) => `<div class="pl-trk" data-trk="${t.key}"><button type="button" class="btn pl-mute" data-mute="${t.key}" aria-pressed="${t.mute}" title="${t.mute ? 'Unmute' : 'Mute'} this track" aria-label="Mute ${esc(name)}">${t.mute ? 'Muted' : 'On'}</button>
      <div class="pl-tn" title="${esc([].concat(line).join(' · '))}"><b class="mono">${esc(name)}</b>${[].concat(line).map((l) => `<span class="small muted pl-ln">${esc(l)}</span>`).join('')}</div><span class="mtr" data-mtr="${t.key}" aria-hidden="true"><i></i></span></div>`;
    $('#pl-tracks', p.root).innerHTML = row(p.cam, p.cam.label, 'Camera sound, in the picture file') + (p.rec.length ? p.rec.map((t) => row(t, t.label, [`${t.kind === 'camera_wav' ? 'Camera WAV' : 'Recorder'} · ${t.method || 'linked'}${t.st === 'loading' ? ' · loading' : t.st === 'failed' ? ' · could not load' : ''}`, t.offS != null ? 'offset ' + fmtOff(t.offS, t.sr, p.fps) : 'offset unknown'])).join('')       /* two deliberate lines, each kept on ONE line: no lone "fr)" on a line of its own */ : `<div class="small muted">${esc(noRecWhy)}</div>`);
    drawWaves(p);
  }
  /* a small waveform under each recorder track once its file is decoded (peaks per pixel column, drawn in the page ink) */
  function drawWaves(p) {
    p.rec.forEach((t) => {
      if (!t.buf && !t.wv && (t.src || t.ab) && !t.wvTried) {      /* not decoded for playback yet (no key pressed): decode once, offline, only to draw the waveform */
        t.wvTried = true; (async () => { try { const ab = t.ab ? t.ab.slice(0) : await (await fetch(t.src)).arrayBuffer(); t.wv = await new (window.OfflineAudioContext || window.webkitOfflineAudioContext)(1, 1, 44100).decodeAudioData(ab); if (P === p) drawWaves(p); } catch (e) {} })();
      }
      const buf = t.buf || t.wv; if (!buf) return; const row = $(`[data-trk="${t.key}"] .pl-tn`, p.root); if (!row || $('canvas.pl-wv', row)) return;
      const cv = document.createElement('canvas'); cv.className = 'pl-wv'; cv.width = 480; cv.height = 28; cv.setAttribute('role', 'img'); cv.setAttribute('aria-label', 'Waveform of ' + t.label); row.appendChild(cv);
      const d = buf.getChannelData(0), step = Math.max(1, Math.floor(d.length / cv.width)), g = cv.getContext('2d'), ink = getComputedStyle(cv).color || '#888'; g.fillStyle = ink;
      for (let x = 0; x < cv.width; x++) { let mx = 0; for (let k = 0; k < step; k += Math.max(1, step >> 5)) { const v = Math.abs(d[x * step + k] || 0); if (v > mx) mx = v; } const h = Math.max(1, mx * cv.height); g.fillRect(x, (cv.height - h) / 2, 1, h); }
    });
  }
  function setSrc(k) { const p = P; if (k === 'recorder' || k === 'both') { if (!hasRec()) return; } p.srcSel = k; lsSet('dit-pl-aud', k); audioGains(); renderSound(); toast({ camera: 'Camera sound', recorder: 'Recorder sound', both: 'Camera and recorder together' }[k], 1200); }
  function cycleSrc() { const o = hasRec() ? ['camera', 'recorder', 'both'] : ['camera']; setSrc(o[(o.indexOf(effSrc()) + 1) % o.length]); }

  /* ------------------------------------------------------------ view tools: LUT, false color, zebra, peaking */
  async function lutSetup() {
    const p = P, cams = ls('dit-pl-lut', {}), sv = cams[p.camName];
    if (!LUTS) { try { const j = await api('/luts'); LUTS = (Array.isArray(j) ? j : j.luts || []).filter((x) => !(x && x.dim === 1)).map((x) => (typeof x === 'string' ? { name: x } : { ...x, src: x.src || x.url })); } catch (e) { LUTS = []; } }
    if (P !== p) return; let auto = p.info && p.info.view_lut; if (auto && typeof auto === 'object') auto = auto.name || auto.id || auto.src;
    const it = LUTS.find((l) => l.id === auto || l.name === auto); p.baked = !!(p.info && p.info.view_lut_baked); p.rec709 = !!(p.info && p.info.rec709);
    p.autoLut = it ? it.name : (auto || ''); p.lutName = (sv && sv.name) || p.autoLut; p.lutOn = sv ? !!sv.on : !!p.autoLut;
    if (p.lutName && !LUTS.some((l) => l.name === p.lutName)) LUTS.push({ name: p.lutName, src: typeof (p.info && p.info.view_lut) === 'object' ? p.info.view_lut.src : undefined });
    await loadLut(); drawStatic(); ui();
  }
  async function loadLut() {
    const p = P; p.lutParsed = null; if (!p.gl || !p.lutName) return; const it = LUTS.find((l) => l.name === p.lutName); if (!it) return;
    try { const u = it.src || it.url || ('/api/lut/' + encodeURIComponent(it.name)); const t = await (await fetch(u)).text(); if (P !== p) return; const parsed = G.parseCube(t); if (parsed) { p.gl.setLut(parsed); p.lutParsed = parsed; } else p.lutBad = true; } catch (e) { p.lutBad = true; }
    paint();
  }
  function setLut(on) { const p = P; p.lutOn = on; const m = ls('dit-pl-lut', {}); m[p.camName] = { on, name: p.lutName }; lsSet('dit-pl-lut', m); if (!on) p.split = false; ui(); paint(); }
  function setTool(t) { const p = P; p.tool = p.tool === t ? 'none' : t; ui(); paint(); animCheck(); }
  /* the zebra stripes move at ~10 frames a second, only while the tab is visible, nothing is playing (a playing picture repaints anyway) and Power saver / reduced motion are off */
  function animCheck() { const p = P; if (!p) return; clearTimeout(p.animR); if (p.tool === 'zebra' && !saver() && !p.playing && !document.hidden) { const f = () => { if (!P || P !== p || p.tool !== 'zebra' || saver() || document.hidden) return; if (!p.playing) paint(); p.animR = setTimeout(f, 100); }; p.animR = setTimeout(f, 100); } }
  function legend() {
    const p = P, e = $('#pl-legend', p.root), on = p.tool === 'false' && !p.curve.unknown; e.hidden = !on; if (!on) { e.innerHTML = ''; return; }
    const clip = G.CLIP[p.curve.i], B = G.BANDS(clip), f = (x) => (x >= 0 ? '+' : '&minus;') + Math.abs(x).toFixed(1);
    const lab = { wc95: f(clip - .15), wc80: f(clip - .45), mg1: '+1', mg: '0', nbdl: f(-2.5), bdl: '&lt; &minus;3' }, by = Object.fromEntries(B.map((b) => [b.id, b]));
    const row = (id) => `<span class="pl-lgi" style="--c:rgb(${by[id].col.join(',')})" title="${esc(by[id].note)}"><i></i><b>${by[id].name}</b><small>${lab[id]} st</small></span>`, gap = (c) => `<span class="pl-lgi gap" style="--c:${c}"><i></i></span>`;
    e.innerHTML = `<div class="pl-lg" role="img" aria-label="False color legend, ${esc(p.curve.label)}">${row('wc95')}${row('wc80')}${gap('#cfcfcf')}${row('mg1')}${gap('#727272')}${row('mg')}${gap('#3a3a3a')}${row('nbdl')}${row('bdl')}</div><div class="pl-lgn">${esc(p.curve.label)}${p.curve.unknown ? ': IRE on raw signal' : p.curve.i === 0 ? ': IRE' : ': stops from 18% gray'}</div>`;
  }
  function badge() {
    const p = P, e = $('#pl-badge', p.root), t = [];
    /* the status labels live OUTSIDE the picture, in the status slot under it: short text, the long explanation is the tooltip */
    const tip = [];
    if (p.tool === 'false') { t.push(p.curve.unknown ? 'False color is off: curve not known yet' : `False color · ${p.curve.label}`); tip.push(p.curve.unknown ? 'This camera\'s log curve is not known yet' : p.curve.note); }
    else if (p.tool === 'zebra') { t.push(`Zebra ${Math.round(p.z1 * 100)}%${p.z2 ? ' + skin' : ''}`); tip.push(lutActive() ? 'Measured on the LUT picture' : 'Measured on the log signal as recorded'); }
    if (p.peak) { t.push(`Peaking · ${p.pcol} · ${p.psv}%`); tip.push(''); }
    if (p.split && lutActive()) { t.push('Left: No LUT · Right: LUT'); tip.push(''); }
    else if (!lutActive()) { t.push(p.lutOn && p.lutBad ? 'LUT could not be read' : 'No LUT · as recorded'); tip.push('No LUT: the picture is shown as recorded'); } else { t.push('LUT: ' + p.lutName); tip.push(''); }
    if (p.mode === 'still' || p.showStill) { t.push(p.stillMissing ? 'poster only' : 'exact frame still'); tip.push(p.stillMissing ? 'Only the synced poster is available for this clip' : 'The server\'s exact frame'); }
    if (p.z > 1.001) { t.push(`Zoom ${+p.z.toFixed(1)}x`); tip.push('Command + scroll or pinch zooms, drag moves the view, Fit (Command 0) goes back'); }
    if ((p.sq || 1) > 1) { t.push(`${+p.sq.toFixed(2)}x desqueeze`); tip.push('Anamorphic picture shown at its true shape; the frame lines use it too'); }
    e.innerHTML = t.map((x, k) => `<span${tip[k] ? ` title="${esc(tip[k])}"` : ''}>${esc(x)}</span>`).join('');
  }

  /* ------------------------------------------------------------ overlays: frame lines, mask, grid, safe areas, sets */
  function frames() {
    const p = P, cfg = p.cfg, list = cfg.r.map((s) => [s, ratioOf(s)]); if (cfg.custom && ratioOf(cfg.custom) && !cfg.r.includes(cfg.custom)) list.push([cfg.custom, ratioOf(cfg.custom)]);
    /* sorted by value, custom ratios slot in by value */
    return list.filter((x) => x[1] > 0).sort((a, b) => a[1] - b[1]);
  }
  function guides() {
    const p = P; if (!p) return; const g = $('#pl-guides', p.root), v = view(), W = v.pw, H = v.ph, a = W / H, cfg = p.cfg, F = frames();     /* W, H: the size of the (zoomed) picture, so every line sits on it */
    if (!W || !H) return; const rects = F.map(([s, r]) => { let w, h, x, y; if (r >= a) { w = W; h = W / r; x = 0; y = (H - h) / 2; } else { h = H; w = H * r; y = 0; x = (W - w) / 2 + ((cfg.off && cfg.off[s]) || 0) * (W - w) / 2; } return { s, x, y, w, h }; });
    /* the label tab sits INSIDE the frame line at its TOP RIGHT, never at the top left where a burned-in timecode or name usually is; two tabs closer than a tab (same corner) stack downward, one tab lower each (q.k) */
    rects.forEach((q, i) => { q.k = rects.slice(0, i).filter((o) => Math.abs(o.y - q.y) < 24 && Math.abs((o.x + o.w) - (q.x + q.w)) < 80).length; });
    const act = rects.find((q) => q.s === cfg.active) || rects[0] || { x: 0, y: 0, w: W, h: H };
    const px = (q) => `left:${q.x.toFixed(1)}px;top:${q.y.toFixed(1)}px;width:${q.w.toFixed(1)}px;height:${q.h.toFixed(1)}px`;
    let h = '';
    if (rects.length && cfg.op.mask > 0) h += `<div class="ov-mask" style="${px(act)};--ma:${cfg.op.mask / 100}"></div>`;
    h += `<div class="ov-lines" style="--lo:${cfg.op.lines / 100}">${rects.map((q) => { const drag = q.w < W - 1; return `<div class="ov-fr ${colOf(q.s)}" style="${px(q)}"><button type="button" class="ov-lab${drag ? ' drag' : ''}${q.k ? ' stk' : ''}" style="--k:${q.k || 0}" data-ovdrag="${esc(q.s)}" ${drag ? `title="Drag left or right (or Left / Right keys) to check a reframe"` : 'tabindex="-1"'} aria-label="${esc(q.s)} frame${drag ? ', adjustable' : ''}">${esc(q.s)}${drag ? ' &#8596;' : ''}</button></div>`; }).join('')}</div>`;
    let gr = ''; const L = (cls, st) => `<i class="${cls}" style="${st}"></i>`;
    if (cfg.thirds) for (let k = 1; k < 3; k++) { gr += L('gv', `left:${(act.x + act.w * k / 3).toFixed(1)}px;top:${act.y}px;height:${act.h}px`); gr += L('gh', `top:${(act.y + act.h * k / 3).toFixed(1)}px;left:${act.x}px;width:${act.w}px`); }
    if (cfg.cross) { const cx = act.x + act.w / 2, cy = act.y + act.h / 2; gr += L('gh cr', `left:${(cx - 14).toFixed(1)}px;top:${cy.toFixed(1)}px;width:28px`) + L('gv cr', `left:${cx.toFixed(1)}px;top:${(cy - 14).toFixed(1)}px;height:28px`); }
    if (cfg.safe !== 'off') { const [A, T] = cfg.safe === '93/90' ? [.93, .90] : [.90, .80]; [[A, 'Action ' + Math.round(A * 100) + '%'], [T, 'Title ' + Math.round(T * 100) + '%']].forEach(([k, t]) => { const w = act.w * k, hh = act.h * k; gr += `<div class="sf" style="left:${(act.x + (act.w - w) / 2).toFixed(1)}px;top:${(act.y + (act.h - hh) / 2).toFixed(1)}px;width:${w.toFixed(1)}px;height:${hh.toFixed(1)}px"><span>${t}</span></div>`; }); }
    h += `<div class="ov-grid" style="--go:${cfg.op.grid / 100}">${gr}</div>`;
    g.innerHTML = h; p.rects = rects;
  }
  function saveOv() { const all = ls('dit-pl-ov', {}); all[projKey()] = P.ovS; lsSet('dit-pl-ov', all); }
  function setCfg(mut) { mut(P.cfg); saveOv(); guides(); paint(); ui(); if (P.menu) renderMenu(); }
  function ovOn() { const c = P.cfg; return !!(frames().length || c.cross || c.thirds || c.safe !== 'off'); }
  function ovCycle() {
    const p = P, S2 = p.ovS; if (!S2.sets.length) { if (ovOn()) { S2.stash = JSON.parse(JSON.stringify(p.cfg)); const op = p.cfg.op; p.cfg = Object.assign(defCfg(), { op }); S2.cfg = p.cfg; } else if (S2.stash) { p.cfg = S2.stash; S2.cfg = p.cfg; } else { p.cfg.r = ['16:9']; } }
    else { S2.idx = (S2.idx + 1) % (S2.sets.length + 1); if (S2.idx === S2.sets.length) { const op = p.cfg.op; p.cfg = Object.assign(defCfg(), { op }); } else p.cfg = JSON.parse(JSON.stringify(S2.sets[S2.idx].cfg)); S2.cfg = p.cfg; toast(S2.idx === S2.sets.length ? 'Overlays off' : 'Overlay set: ' + S2.sets[S2.idx].name, 1400); }
    saveOv(); guides(); paint(); ui(); if (p.menu) renderMenu();
  }
  function menuHtml() {
    const cfg = P.cfg, F = frames().map((x) => x[0]), has = (s) => cfg.r.includes(s);
    return `<div class="pl-m"><h4>Frame lines <small>(several at once)</small></h4>
      <div class="pl-rs">${RATIOS.map(([s, , c]) => `<button type="button" class="pl-rb ${c}" data-ovr="${s}" aria-pressed="${has(s)}"><i class="sw"></i>${s}</button>`).join('')}</div>
      ${DITFieldRow.html({ id: 'ov-cu', label: 'Custom W:H', value: cfg.custom, placeholder: 'e.g. 5:4', buttons: [{ label: cfg.custom ? 'Update' : 'Add', attrs: 'data-ovcu' }] })}
      <label class="f">Mask frame<select data-ovact aria-label="Frame that the outside mask follows">${F.length ? F.map((s) => `<option ${((cfg.active || F[0]) === s) ? 'selected' : ''}>${esc(s)}</option>`).join('') : '<option>no frame on</option>'}</select></label>
      <div class="pl-ex"><label class="chk"><input type="checkbox" data-ovx="cross" ${cfg.cross ? 'checked' : ''}> Center cross</label><label class="chk"><input type="checkbox" data-ovx="thirds" ${cfg.thirds ? 'checked' : ''}> Rule of thirds</label>
        <label class="f">Safe areas<select data-ovsafe><option value="off" ${cfg.safe === 'off' ? 'selected' : ''}>Off</option><option value="93/90" ${cfg.safe === '93/90' ? 'selected' : ''}>Action 93% / Title 90%</option><option value="90/80" ${cfg.safe === '90/80' ? 'selected' : ''}>Action 90% / Title 80%</option></select></label></div>
      ${['mask', 'lines', 'grid'].map((k) => slider(k, OPS.find((o) => o[0] === k)[1], cfg.op[k])).join('')}
      <h4>Saved sets <small>(O cycles them)</small></h4>
      <div class="row">${P.ovS.sets.map((s, i) => `<span class="pl-set"><button type="button" class="btn" data-ovset="${i}" aria-pressed="${P.ovS.idx === i}">${esc(s.name)}</button><button type="button" class="btn dng" data-ovdel="${i}" aria-label="Delete set ${esc(s.name)}">&times;</button></span>`).join('') || '<span class="small muted">None yet. Set up the overlays, then save them.</span>'}</div>
      ${DITFieldRow.html({ id: 'ov-nm', label: 'Name', placeholder: 'Social 9:16', buttons: [{ label: 'Save this set', cls: 'pri', attrs: 'data-ovsave' }, { label: 'Clear all', cls: 'dng', attrs: 'data-ovclear' }] })}</div>`;
  }
  function renderMenu() { const m = P.menu; if (!m) return; const keepName = ($('#ov-nm', m) || {}).value; m.innerHTML = menuHtml(); if (keepName) $('#ov-nm', m).value = keepName; }
  /* the Squeeze menu (one click from the toolbar): the same choice as the Anamorphic squeeze select in the tools drawer; one SQUEEZES list for both, the Player window and the dailies preview */
  function setSqSel(v) { const p = P; if (!p) return; p.sqSel = v; const m = ls('dit-pl-sq', {}); m[p.camName] = v; lsSet('dit-pl-sq', m); setSqueeze(); layout(); drawStatic(); ui(); }
  function toggleSq(force) {
    const p = P; if (!p) return; const btn = $('.pl-tools [data-pl="sq"]', p.root);
    if (p.sqm && force !== true) { p.sqm.remove(); p.sqm = null; btn.setAttribute('aria-expanded', 'false'); return; }
    if (p.menu) toggleMenu();
    const m = document.createElement('div'); m.className = 'pl-sqm'; m.setAttribute('role', 'dialog'); m.setAttribute('aria-label', 'Anamorphic squeeze'); p.sqm = m;
    m.innerHTML = `<h4>Squeeze <small>${p.fileSq > 1 ? 'file says ' + +p.fileSq.toFixed(2) + 'x' : 'file does not say'}</small></h4><div class="pl-sqs" role="radiogroup" aria-label="Squeeze">${SQUEEZES.map(([v, l]) => `<button type="button" role="radio" class="pl-sqo" data-sqopt="${v}" aria-checked="${p.sqSel === v}">${l}</button>`).join('')}</div>`;
    $('.pl-win', p.root).appendChild(m); btn.setAttribute('aria-expanded', 'true'); const f = $('[aria-checked="true"]', m) || $('button', m); if (f) f.focus();
  }
  function toggleMenu(force) {
    const p = P; if (p.sqm) toggleSq(); if (p.menu && force !== true) { p.menu.remove(); p.menu = null; $('[data-pl="ov"]', p.root).setAttribute('aria-expanded', 'false'); $('[data-pl="ov"]', p.root).setAttribute('aria-pressed', String(ovOn())); return; }
    const m = document.createElement('div'); m.className = 'pl-menu'; m.setAttribute('role', 'dialog'); m.setAttribute('aria-label', 'Overlays'); p.menu = m; $('.pl-win', p.root).appendChild(m); renderMenu();
    $('[data-pl="ov"]', p.root).setAttribute('aria-expanded', 'true'); const f = $('button,input,select', m); if (f) f.focus();
  }

  /* ------------------------------------------------------------ side panel: View + Clip */
  function drawStatic() {
    const p = P; if (!p) return; const c = p.c, ro = S.ro ? 'disabled' : '', val = DITSlate.val, flag = val(c, 'flag'), rate = val(c, 'rating'), circ = !!(val(c, 'circled') || (c.sound && c.sound.flags && c.sound.flags.circled));
    const grp = {}; (LUTS || []).forEach((l) => { (grp[l.group || 'LUTs'] = grp[l.group || 'LUTs'] || []).push(l); });
    const lutOpts = Object.entries(grp).map(([g, L]) => `<optgroup label="${esc(g)}">${L.map((l) => `<option ${l.name === p.lutName ? 'selected' : ''}>${esc(l.name)}</option>`).join('')}</optgroup>`).join('');
    const ckh = (k, t, label) => `<h3><label class="pl-ck" title="${t}"><input type="checkbox" data-plck="${k}" aria-label="${label} on or off"><span>${label}</span></label></h3>`;
    const fa = frames().map((x) => x[0]).join(', ');
    $('#pl-view', p.root).innerHTML = `
      <section class="pl-sec" data-g="lut"><div class="pl-gh">${ckh('lut', 'LUT on or off', 'LUT')}</div>
      <div class="fr" data-fr><label class="fr-l" for="pl-lutsel">View LUT</label><div class="fr-c"><select id="pl-lutsel" data-lutsel ${p.gl ? '' : 'disabled'}><option value="">${LUTS && LUTS.length ? 'No LUT chosen' : 'no LUTs found'}</option>${lutOpts}</select>
        <button type="button" class="btn pl-tg" data-pl="split" aria-pressed="${p.split}" ${p.gl ? '' : 'disabled'} title="Compare: a split line on the picture, the source on the left, the LUT on the right (C)"><i class="ck" aria-hidden="true"></i><span>Compare</span></button></div></div>
      <div class="small muted">${p.baked ? 'This picture already went through the camera maker\'s own Rec.709 conversion, so it needs no LUT. ' : ''}${p.gl ? (p.autoLut ? `Picked for ${esc(p.curve.label)}: ${esc(p.autoLut)}.` : p.rec709 ? 'This clip is already Rec.709 (the file says so), so it needs no LUT. You can still pick one.' : 'No LUT was picked for this clip: the file does not say which log it is. Pick one if it is log.') : 'The view tools need WebGL2, which this browser does not have. The plain picture still plays.'} The choice is remembered per camera.</div></section>
      <section class="pl-sec" data-g="zebra"><div class="pl-gh">${ckh('zebra', 'Zebra on or off (Z)', 'Zebra')}</div>
      <div class="pl-vg"><label class="chk"><input type="checkbox" data-z2 ${p.z2 ? 'checked' : ''}> Skin zebra</label></div>
      <label class="pl-sl"><span>Level</span><input type="range" min="50" max="100" step="1" value="${Math.round(p.z1 * 100)}" data-zl aria-label="Zebra level in percent"><output>${Math.round(p.z1 * 100)}%</output></label>
      ${slider('zebra', OPS.find((o) => o[0] === 'zebra')[1], p.cfg.op.zebra, 'Opacity')}</section>
      <section class="pl-sec" data-g="peak"><div class="pl-gh">${ckh('peak', 'Focus peaking on or off (P)', 'Peaking')}</div>
      <div class="pl-vg"><div class="seg" role="group" aria-label="Peaking color">${['red', 'green', 'white'].map((k) => `<label><input type="radio" name="pl-pc" data-pcol="${k}" ${p.pcol === k ? 'checked' : ''}><span>${k[0].toUpperCase() + k.slice(1)}</span></label>`).join('')}</div>
      </div>
      <label class="pl-sl"><span>Sensitivity</span><input type="range" min="0" max="100" step="1" value="${p.psv}" data-psv aria-label="Focus peaking sensitivity"><output>${p.psv}%</output></label></section>
      <section class="pl-sec" data-g="false"><div class="pl-gh">${ckh('false', 'False color on or off (F)', 'False color')}</div>
      ${slider('fc', OPS.find((o) => o[0] === 'fc')[1], p.cfg.op.fc)}</section>
      <section class="pl-sec" data-g="frame"><div class="pl-gh"><h3>Frame</h3></div>
      <div class="pl-fsum small"><label class="pl-ck" title="Show or hide the frame lines"><input type="checkbox" data-frck ${fa ? 'checked' : ''} aria-label="Frame lines on or off"><span>Frame lines</span></label> <b class="mono" id="pl-fsum">${esc(fa)}</b> <button type="button" class="btn" data-pl="ov" title="Overlays: frame lines, masks, grids (O cycles saved sets)">Edit overlays</button></div>
      ${DITFieldRow.html({ id: 'pl-sqsel', label: 'Anamorphic squeeze', value: p.sqSel, options: SQUEEZES, attrs: 'data-sqsel' })}
      <div class="small muted">${p.fileSq > 1 ? `The file says ${+p.fileSq.toFixed(2)}x.` : 'The file does not say it is anamorphic.'} The picture and the frame lines use the desqueezed shape. Remembered per camera.</div>
      <label class="chk"><input type="checkbox" data-stills ${p.wantStills ? 'checked' : ''}> Exact frame stills when paused</label></section>`;
    $('#pl-clip', p.root).innerHTML = c.standalone ? '' : `<div class="row"><button type="button" class="flagb" data-fld="flag" aria-pressed="${!!flag}" ${ro}>${flag ? 'Flagged' : 'Flag'}</button>
      <span class="stars" role="group" aria-label="Rating">${[1, 2, 3, 4, 5].map((n) => `<button type="button" data-rate="${n}" aria-pressed="${n <= rate}" aria-label="${n} star${n > 1 ? 's' : ''}" ${ro}>&#9733;</button>`).join('')}</span>
      <button type="button" class="flagb" data-fld="circled" aria-pressed="${circ}" ${ro} title="Circle this take">${circ ? 'Circled' : 'Circle take'}</button>
      <button type="button" class="btn" data-pl-proxy title="Make proxies or dailies of this clip">Proxies...</button></div>
      <div class="cl-f">${[['scene', 'Scene'], ['shot', 'Shot'], ['take', 'Take'], ['episode', 'Episode']].map(([f, l]) => `<label class="f">${l}<input class="s" data-f="${f}" value="${esc(val(c, f))}" ${ro} maxlength="60" autocomplete="off"></label>`).join('')}</div>`;
    renderSound();
  }
  function refresh(c) { if (!P || DITSlate.key(P.c) !== DITSlate.key(c)) return; P.c = c; const keep = document.activeElement && document.activeElement.dataset && document.activeElement.dataset.f; const pos = keep ? document.activeElement.selectionStart : 0; drawStatic(); if (keep) { const e = $(`[data-f="${keep}"]`, P.root); if (e) { e.focus(); try { e.setSelectionRange(pos, pos); } catch (x) {} } } }

  /* ------------------------------------------------------------ UI state, events */
  function ui() {
    const p = P; if (!p) return; const r = p.root, f = p.frame, n = p.n, pl = p.playing || !!p.rev, set = (s, v) => { $$(s, r).forEach((e) => e.setAttribute('aria-pressed', String(!!v))); };
    $('#pl-tcv', r).textContent = tcText(p.tc0 + f, p.fps, p.drop); $('#pl-fr', r).textContent = `frame ${f + 1} / ${n}  ·  ${dur(f, p.fps)} / ${dur(n, p.fps)}`;
    const pp = $('[data-pl="play"]', r); pp.innerHTML = pl ? SVG.pause : SVG.play; pp.setAttribute('aria-label', pl ? 'Pause' : 'Play'); pp.disabled = p.mode !== 'video';
    $('.pl-ph', r).style.left = (n > 1 ? f / (n - 1) * 100 : 0) + '%'; const bar = $('#pl-bar', r); bar.setAttribute('aria-valuemax', n - 1); bar.setAttribute('aria-valuenow', f); bar.setAttribute('aria-valuetext', tcText(p.tc0 + f, p.fps, p.drop));
    $('.pl-fill', r).style.width = (n > 1 ? f / (n - 1) * 100 : 0) + '%';
    const io = $('.pl-io', r); io.hidden = p.inF == null && p.outF == null; if (!io.hidden) { const a = p.inF == null ? 0 : p.inF, b = p.outF == null ? n - 1 : p.outF; io.style.left = a / Math.max(1, n - 1) * 100 + '%'; io.style.width = Math.max(0, b - a) / Math.max(1, n - 1) * 100 + '%'; }
    const ioc = $('#pl-ioc', r); ioc.hidden = io.hidden; ioc.textContent = `${p.inF == null ? 'in -' : 'in ' + tcText(p.tc0 + p.inF, p.fps, p.drop)} · ${p.outF == null ? 'out -' : 'out ' + tcText(p.tc0 + p.outF, p.fps, p.drop)}`;
    const sp = $('#pl-spd', r); sp.hidden = !(p.rate !== 1 || p.rev); sp.textContent = p.rev ? `${Math.abs(p.rev)}x back` : `${p.rate}x`;
    const csig = JSON.stringify(p.chapters || []) + n; if (p.csig !== csig) { p.csig = csig; $('.pl-chs', r).innerHTML = (p.chapters || []).map((c, i) => `<b style="left:${n > 1 ? (+c.start_frame || 0) / (n - 1) * 100 : 0}%" title="Chapter ${i + 1}: ${esc(String(c.file || '').split('/').pop())}"></b>`).join(''); }
    set('[data-pl="loop"]', p.loop); set('[data-pl="false"]', p.tool === 'false'); set('[data-pl="zebra"]', p.tool === 'zebra'); set('[data-pl="peak"]', p.peak); $$('.pl-tools [data-pl="sq"]', r).forEach((e) => e.setAttribute('aria-pressed', String((p.sq || 1) > 1))); set('[data-pl="split"]', p.split);
    set('[data-pl="lut"]', lutActive() || (p.lutOn && !!p.lutName)); const lb = $('.pl-tools [data-pl="lut"]', r); { const ln = $('.pl-lutn', lb); if (ln) ln.textContent = (p.lutName || 'No LUT').split(' ').join(String.fromCharCode(160)); else lb.textContent = p.lutName || 'No LUT'; } lb.title = (p.lutName ? `LUT: ${p.lutName}` : 'No LUT for this clip') + '. Click to choose (L)'; lb.setAttribute('aria-pressed', 'false'); $$('[data-pl="lut"]', r).forEach((e) => { e.disabled = !p.gl; });
    const fsm = $('#pl-fsum', r), fl = frames().map((x) => x[0]).join(', '); if (fsm) fsm.textContent = fl; wipeSync();
    { const on = { lut: lutActive() || (p.lutOn && !!p.lutName), false: p.tool === 'false', zebra: p.tool === 'zebra', peak: !!p.peak };      /* the panel's check boxes follow the same state as the toolbar chips and the keys */
      $$('input[data-plck]', r).forEach((e) => { const s = !!on[e.dataset.plck]; e.checked = s; e.disabled = !p.gl; const sec = e.closest('.pl-sec'); if (sec) sec.toggleAttribute('data-off', !s); });
      $$('input[data-frck]', r).forEach((e) => { e.checked = !!fl; }); }
    ['false', 'zebra', 'peak'].forEach((k) => $$(`[data-pl="${k}"]`, r).forEach((b) => { b.disabled = !p.gl; }));
    set('[data-pl="fit"]', p.fit); $$('.pl-tools [data-pl="ov"]', r).forEach((e) => e.setAttribute('aria-pressed', String(ovOn())));
    $('[data-pl="rev"]', r).setAttribute('aria-pressed', String(!!p.rev)); $('[data-pl="fwd"]', r).setAttribute('aria-pressed', String(p.playing && p.rate > 1));
    r.classList.toggle('stills', p.mode === 'still');
  }
  function saveView() { lsSet('dit-pl-view', { z1: P.z1, z2: P.z2, pcol: P.pcol, psens: P.psv < 30 ? 0 : P.psv < 80 ? 1 : 2, psv: P.psv, fit: P.fit, stills: P.wantStills }); }
  function toggleMax() { const p = P; const on = !p.root.classList.contains('max'); p.root.classList.toggle('max', on); $('[data-pl="max"]', p.root).setAttribute('aria-pressed', String(on)); try { if (on && p.root.requestFullscreen) p.root.requestFullscreen().catch(() => {}); else if (!on && document.fullscreenElement) document.exitFullscreen(); } catch (e) {} setTimeout(layout, 60); }
  async function fieldSet(field, value) {
    const c = P.c; if (field === 'circled') {
      try { const r = await api('/clip/fields', { job_id: c.job_id, rel: c.rel, fields: { circled: value } }); c.user = r.user; refresh(c); toast(value ? 'Take circled' : 'Circle removed', 1500); if (window.DITSlate && DITSlate.L) DITSlate.reload(); } catch (e) { toast('Circle take is not saved by this server yet: ' + e.message, 5000); }
      return;
    }
    await DITSlate.edit(c, field, value);
  }
  function onClick(e) {
    const p = P; if (!p) return; const t = e.target;
    if (t.closest('[data-pl-x]')) { if (p.menu) toggleMenu(); close(); return; }
    if (p.menu && !t.closest('.pl-menu') && !t.closest('[data-pl="ov"]')) toggleMenu();
    if (p.sqm && !t.closest('.pl-sqm') && !t.closest('[data-pl="sq"]')) toggleSq();
    { const so = t.closest('[data-sqopt]'); if (so) { setSqSel(so.dataset.sqopt); toggleSq(); const sb = $('.pl-tools [data-pl="sq"]', p.root); if (sb) sb.focus(); return; } }
    const b = t.closest('button'); if (!b) return;
    const a = b.dataset.pl;
    if (a) { act(a, b); return; }
    if (b.dataset.plProxy !== undefined) { const c = p.c; close(); return DITProxies.open({ clips: [c] }); }
    if (b.dataset.src) return setSrc(b.dataset.src);
    if (b.dataset.mute) { const tr = [p.cam].concat(p.rec).find((x) => x.key === b.dataset.mute); if (tr) { tr.mute = !tr.mute; audioGains(); renderSound(); } return; }
    if (b.dataset.fld) { const c = p.c, cur = b.dataset.fld === 'flag' ? !!DITSlate.val(c, 'flag') : b.getAttribute('aria-pressed') === 'true'; return fieldSet(b.dataset.fld, !cur); }
    if (b.dataset.rate) { const n = +b.dataset.rate; return fieldSet('rating', DITSlate.val(p.c, 'rating') === n ? 0 : n); }
    if (b.dataset.ovr) return setCfg((c) => { const s = b.dataset.ovr; c.r = c.r.includes(s) ? c.r.filter((x) => x !== s) : c.r.concat(s); if (c.active && !c.r.includes(c.active)) c.active = ''; });
    if (b.dataset.ovcu !== undefined) { const v = ($('#ov-cu', p.menu).value || '').trim(); if (v && !ratioOf(v)) { toast('Write it like 5:4 or 2.2:1', 3000); return; } return setCfg((c) => { c.custom = v; }); }
    if (b.dataset.ovset !== undefined) { p.ovS.idx = +b.dataset.ovset; p.cfg = JSON.parse(JSON.stringify(p.ovS.sets[+b.dataset.ovset].cfg)); p.ovS.cfg = p.cfg; saveOv(); guides(); paint(); ui(); renderMenu(); drawStatic(); return; }
    if (b.dataset.ovdel !== undefined) { p.ovS.sets.splice(+b.dataset.ovdel, 1); p.ovS.idx = -1; saveOv(); renderMenu(); return; }
    if (b.dataset.ovsave !== undefined) { const nm = ($('#ov-nm', p.menu).value || '').trim() || 'Set ' + (p.ovS.sets.length + 1); p.ovS.sets.push({ name: nm, cfg: JSON.parse(JSON.stringify(p.cfg)) }); p.ovS.idx = p.ovS.sets.length - 1; saveOv(); renderMenu(); toast('Overlay set saved: ' + nm, 1800); return; }
    if (b.dataset.ovclear !== undefined) return setCfg((c) => { Object.assign(c, defCfg(), { op: c.op }); });
  }
  /* COMPARE as a wipe on the picture: a vertical line with a handle; left of it the source, right of it the LUT (the same GPU pass: uSplitX). Drag, arrow keys (Shift = 10 points), Enter or a double click centers it.
     The zebra / false color / peaking passes measure the picture that is displayed on each side, so they stay consistent while comparing. */
  function wipeSync() {
    const p = P; if (!p) return; const w = $('#pl-wipe', p.root); if (!w) return;
    const on = !!(p.split && lutActive()), x = Math.round(p.splitX * 1000) / 10;
    w.hidden = !on; $('#pl-wls', p.root).hidden = !on; const r = $('#pl-wlr', p.root); r.hidden = !on; r.textContent = p.lutName || 'LUT';
    if (on) {                                                                                         /* the line sits at splitX of the ZOOMED picture (px), the labels share what is visible either side */
      const v = view(), px = v.W ? v.tx + p.splitX * v.pw : 0, fit = !v.W || p.z <= 1.001;
      w.style.left = fit ? x + '%' : px.toFixed(1) + 'px'; w.style.visibility = !fit && (px < -14 || px > v.W + 14) ? 'hidden' : ''; w.setAttribute('aria-valuenow', String(Math.round(x)));
      $('#pl-wls', p.root).style.maxWidth = fit ? Math.max(0, x) + '%' : Math.max(0, px) + 'px'; r.style.maxWidth = fit ? Math.max(0, 100 - x) + '%' : Math.max(0, v.W - px) + 'px';
    }
  }
  function setSplitX(v) { const p = P; if (!p) return; p.splitX = clamp(v, .02, .98); wipeSync(); paint(); }
  function onWipeDown(e) {
    const p = P, h = e.target.closest && e.target.closest('#pl-wipe'); if (!p || !h || e.button > 0) return;
    const fr = $('#pl-frame', p.root); h.setPointerCapture && h.setPointerCapture(e.pointerId); h.focus({ preventScroll: true }); e.preventDefault();
    const mv = (ev) => { const r = fr.getBoundingClientRect(), v = view(); setSplitX((ev.clientX - r.left - v.tx) / Math.max(v.pw || r.width, 1)); };      /* x on the zoomed picture */
    const up = () => { h.removeEventListener('pointermove', mv); h.removeEventListener('pointerup', up); h.removeEventListener('pointercancel', up); };
    h.addEventListener('pointermove', mv); h.addEventListener('pointerup', up); h.addEventListener('pointercancel', up);
  }
  function onWipeDbl(e) { if (e.target.closest && e.target.closest('#pl-wipe')) setSplitX(.5); }
  function onWipeKey(e) {
    const p = P; if (!p || !e.target || e.target.id !== 'pl-wipe') return;
    const step = e.shiftKey ? .1 : .02; let v = null;
    if (e.key === 'ArrowLeft') v = p.splitX - step; else if (e.key === 'ArrowRight') v = p.splitX + step; else if (e.key === 'Home') v = .02; else if (e.key === 'End') v = .98; else if (e.key === 'Enter') v = .5;
    if (v == null) return; e.preventDefault(); e.stopImmediatePropagation(); setSplitX(v);
  }
  /* the LUT chip and the L key: open the tools panel at the LUT section and put the list under the cursor (a list the browser can open is opened) */
  function openLut() {
    const p = P; if (!p) return;
    if (!p.dock.open) setDock({ open: true });
    const sel = $('#pl-lutsel', p.root), sec = $('[data-g="lut"]', p.root);
    if (sec) sec.scrollIntoView({ block: 'nearest' });
    if (sel && !sel.disabled) { sel.focus(); try { if (sel.showPicker) sel.showPicker(); } catch (e) { /* needs a fresh user gesture; the focused list is enough */ } }
  }
  /* "Frame lines" check box: off keeps the chosen lines to bring back, on restores them (or opens the overlay list when none was ever chosen) */
  function frameLines(box) {
    const p = P; if (!p) return;
    if (!box.checked) { p.lastR = (p.cfg.r || []).slice(); p.lastActive = p.cfg.active; return setCfg((c) => { c.r = []; c.active = ''; }); }
    if (p.lastR && p.lastR.length) return setCfg((c) => { c.r = p.lastR.slice(); c.active = p.lastActive || ''; });
    box.checked = false; toggleMenu(true);
  }
  function act(a, b) {
    const p = P;
    switch (a) {
      case 'play': return toggle(); case 'start': return seek(0); case 'end': return seek(p.n - 1);
      case 'stepb': return step(-1); case 'stepf': return step(1); case 'rev': return shuttle(-1); case 'fwd': return shuttle(1);
      case 'in': p.inF = p.frame; if (p.outF != null && p.outF <= p.inF) p.outF = null; return ui();
      case 'out': p.outF = p.frame; if (p.inF != null && p.inF >= p.outF) p.inF = null; return ui();
      case 'loop': p.loop = !p.loop; if (p.loop && p.inF == null && p.outF == null) toast('Mark an in and an out with I and O first', 2500); return ui();
      case 'lut': if (!b || b.tagName !== 'INPUT') return openLut();      /* the toolbar chip and the L key: straight to the LUT list */
        if (!p.lutName) { toast('No LUT for this clip. Choose one in the list.', 2500); ui(); return openLut(); } return setLut(!p.lutOn);
      case 'false': return setTool('false'); case 'zebra': return setTool('zebra');
      case 'peak': p.peak = !p.peak; ui(); paint(); return;
      case 'split': p.split = !p.split; if (p.split && !p.lutOn) setLut(true); ui(); paint(); return drawStatic();
      case 'fit': fitView(); saveView(); return ui();
      case 'ov': return toggleMenu();
      case 'sq': return toggleSq();
      case 'max': return toggleMax();
      case 'tools': return setDock({ open: !p.dock.open });
      case 'build': { b.disabled = true; return api(base(p.c) + '/proxy', {}).then(() => { toast('Building the proxy', 2000); loadInfo(); }).catch((e) => { b.disabled = false; toast(e.message, 5000); }); }
      case 'retry': return loadInfo();
    }
  }
  function onInput(e) {
    const p = P; if (!p) return; const t = e.target;
    if (t.dataset.op) { const k = t.dataset.op; p.cfg.op[k] = +t.value; const o = t.parentNode.querySelector('output'); if (o) o.textContent = t.value + '%'; $$(`[data-op="${k}"]`, p.root).forEach((x) => { if (x !== t) { x.value = t.value; const oo = x.parentNode.querySelector('output'); if (oo) oo.textContent = t.value + '%'; } }); saveOv(); guides(); paint(); return; }
    if (t.dataset.zl !== undefined) { p.z1 = clamp(+t.value || 95, 50, 100) / 100; const o = t.parentNode.querySelector('output'); if (o) o.textContent = Math.round(p.z1 * 100) + '%'; if (e.type === 'change') saveView(); return paint(); }
    if (t.dataset.psv !== undefined) { p.psv = clamp(+t.value || 0, 0, 100); const o = t.parentNode.querySelector('output'); if (o) o.textContent = p.psv + '%'; if (e.type === 'change') saveView(); return paint(); }
    if (e.type !== 'change') return;
    if (t.dataset.plck) return act(t.dataset.plck, t);                       /* the check box before a section title: the same switch as the toolbar chip and the key */
    if (t.dataset.frck !== undefined) return frameLines(t);
    if (t.dataset.lutsel !== undefined) { p.lutName = t.value; p.lutBad = false; const m = ls('dit-pl-lut', {}); m[p.camName] = { on: !!t.value, name: t.value }; lsSet('dit-pl-lut', m); p.lutOn = !!t.value; loadLut().then(() => { ui(); paint(); }); return; }
    if (t.dataset.z1) { p.z1 = +t.dataset.z1; saveView(); drawStatic(); return paint(); }
    if (t.dataset.zn !== undefined) { p.z1 = clamp((+t.value || 95), 50, 100) / 100; saveView(); drawStatic(); return paint(); }
    if (t.dataset.z2 !== undefined) { p.z2 = t.checked; saveView(); return paint(); }
    if (t.dataset.pcol) { p.pcol = t.dataset.pcol; saveView(); return paint(); }
    if (t.dataset.sqsel !== undefined) return setSqSel(t.value);
    if (t.dataset.stills !== undefined) { p.wantStills = t.checked; saveView(); p.exact = false; if (!p.playing) seek(p.frame); return; }
    if (t.dataset.ovx) return setCfg((c) => { c[t.dataset.ovx] = t.checked; }); if (t.dataset.ovsafe !== undefined) return setCfg((c) => { c.safe = t.value; }); if (t.dataset.ovact !== undefined) return setCfg((c) => { c.active = t.value; });
    if (t.dataset.f) { const v = t.value.trim(); return fieldSet(t.dataset.f, v); }
  }
  /* scrub bar (drag, with a frame preview on hover) and the draggable frame labels */
  function onPointer(e) {
    const p = P; if (!p) return; const bar = e.target.closest('.pl-bar'), lab = e.target.closest('[data-ovdrag]'), rz = e.target.closest('.pl-rz');
    if (rz) {                                              /* drag the tools drawer wider or narrower (its left edge) */
      const x0 = e.clientX, w0 = p.dock.w; rz.setPointerCapture && rz.setPointerCapture(e.pointerId);
      const mv = (ev) => { p.dock.w = clamp(w0 + (x0 - ev.clientX), DOCK.min, DOCK.max); applyDock(); layout(); }, up = () => { rz.removeEventListener('pointermove', mv); rz.removeEventListener('pointerup', up); lsSet('dit-pl-dock', { open: p.dock.open, w: p.dock.w }); };
      rz.addEventListener('pointermove', mv); rz.addEventListener('pointerup', up); e.preventDefault(); return;
    }
    if (bar) {
      const at = (ev) => { const r = bar.getBoundingClientRect(); return clamp(Math.round((ev.clientX - r.left) / r.width * (p.n - 1)), 0, p.n - 1); };
      const was = p.playing; if (was) pauseRaw(p); bar.setPointerCapture && bar.setPointerCapture(e.pointerId); seek(at(e));
      const mv = (ev) => seek(at(ev)), up = () => { bar.removeEventListener('pointermove', mv); bar.removeEventListener('pointerup', up); if (was) play(); }; bar.addEventListener('pointermove', mv); bar.addEventListener('pointerup', up); e.preventDefault(); return;
    }
    if (lab && lab.classList.contains('drag')) {
      const s = lab.dataset.ovdrag, q = (p.rects || []).find((x) => x.s === s); if (!q) return; const x0 = e.clientX, o0 = (p.cfg.off && p.cfg.off[s]) || 0, room = (view().pw - q.w) / 2;
      const mv = (ev) => { p.cfg.off = p.cfg.off || {}; p.cfg.off[s] = clamp(o0 + (ev.clientX - x0) / room, -1, 1); guides(); }, up = () => { document.removeEventListener('pointermove', mv); document.removeEventListener('pointerup', up); saveOv(); };
      document.addEventListener('pointermove', mv); document.addEventListener('pointerup', up); e.preventDefault(); return;
    }
    const mm = e.target.closest('.pl-mm');
    if (mm && e.button === 0) {                                      /* the mini-map: click moves the view there, a drag (on the rectangle or anywhere in the map) pans it */
      const at = (ev) => { const r = mm.getBoundingClientRect(); return [(ev.clientX - r.left) / Math.max(r.width, 1), (ev.clientY - r.top) / Math.max(r.height, 1)]; };
      const v = view(), [nx, ny] = at(e), inside = Math.abs(nx - p.cx) <= v.W / v.pw / 2 && Math.abs(ny - p.cy) <= v.H / v.ph / 2, ox = inside ? nx - p.cx : 0, oy = inside ? ny - p.cy : 0;
      mm.setPointerCapture && mm.setPointerCapture(e.pointerId); mm.focus({ preventScroll: true }); if (!inside) panTo(nx, ny); e.preventDefault();
      const mv = (ev) => { const [x, y] = at(ev); panTo(clamp(x - ox, 0, 1), clamp(y - oy, 0, 1)); }, up = () => { mm.removeEventListener('pointermove', mv); mm.removeEventListener('pointerup', up); mm.removeEventListener('pointercancel', up); };
      mm.addEventListener('pointermove', mv); mm.addEventListener('pointerup', up); mm.addEventListener('pointercancel', up); return;
    }
    const fz = e.target.closest('.pl-frame');                          /* zoomed: a drag on the picture (left button) or a middle-button drag moves the view. The wipe handle, the frame labels and the map keep their own drags; Space stays Play. */
    if (fz && p.z > 1.001 && (e.button === 0 || e.button === 1) && !e.target.closest('#pl-wipe,[data-ovdrag],.pl-mm')) {
      let lx = e.clientX, ly = e.clientY; fz.setPointerCapture && fz.setPointerCapture(e.pointerId); p.root.classList.add('panning'); e.preventDefault();
      const mv = (ev) => { panBy(ev.clientX - lx, ev.clientY - ly); lx = ev.clientX; ly = ev.clientY; }, up = () => { fz.removeEventListener('pointermove', mv); fz.removeEventListener('pointerup', up); fz.removeEventListener('pointercancel', up); p.root.classList.remove('panning'); };
      fz.addEventListener('pointermove', mv); fz.addEventListener('pointerup', up); fz.addEventListener('pointercancel', up);
    }
  }
  document.addEventListener('visibilitychange', () => { if (!P) return; if (document.hidden) clearTimeout(P.animR); else { paint(); animCheck(); } });
  document.addEventListener('pointermove', (e) => {
    const p = P; if (!p) return; const bar = e.target.closest && e.target.closest('.pl-bar'); const hov = p.root.querySelector('.pl-hov'); if (!hov) return;
    if (!bar || p.noStill) { hov.hidden = true; return; }      /* no frames to preview for a clip that is not on this Mac */
    const r = bar.getBoundingClientRect(), f = clamp(Math.round((e.clientX - r.left) / r.width * (p.n - 1)), 0, p.n - 1); hov.hidden = false; hov.style.left = clamp(e.clientX - r.left, 62, r.width - 62) + 'px'; $('b', hov).textContent = tcText(p.tc0 + f, p.fps, p.drop);
    clearTimeout(p.hovT); p.hovT = setTimeout(() => { $('img', hov).src = `/api${base(p.c)}/frame?f=${f}&w=240`; }, 70);
  });
  function onKey(e) {
    const p = P; if (!p || KIT.layers[KIT.layers.length - 1] !== p.me) return;
    const t = e.target, typing = (t.matches && t.matches('input:not([type=range]):not([type=radio]):not([type=checkbox]),textarea,select')) || (t.closest && t.closest('[data-own-keys]'));   /* SOLO: the playlist keeps its own keys */
    if (e.key === 'Escape') { e.stopPropagation(); e.preventDefault(); if (p.sqm) { toggleSq(); $('.pl-tools [data-pl="sq"]', p.root).focus(); } else if (p.menu) { toggleMenu(); $('[data-pl="ov"]', p.root).focus(); } else close(); return; }
    if (e.key === 'Tab') { const f = $$('button:not([disabled]),input:not([disabled]),select:not([disabled]),[tabindex="0"]', p.root).filter((x) => x.offsetParent !== null); if (!f.length) return; const a = f[0], z = f[f.length - 1]; if (e.shiftKey && (document.activeElement === a || !p.root.contains(document.activeElement))) { e.preventDefault(); z.focus(); } else if (!e.shiftKey && (document.activeElement === z || !p.root.contains(document.activeElement))) { e.preventDefault(); a.focus(); } return; }
    if (t.matches && t.matches('input[type=range]') && ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(e.key)) {      /* square sliders: arrow = 5%, Shift+arrow = 1% */
      e.preventDefault(); e.stopPropagation(); const d = (e.key === 'ArrowRight' || e.key === 'ArrowUp' ? 1 : -1) * (e.shiftKey ? 1 : 5); t.value = clamp(+t.value + d, 0, 100); t.dispatchEvent(new Event('input', { bubbles: true })); return;
    }
    if ((e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && e.key === '0') { e.preventDefault(); e.stopPropagation(); fitView(); ui(); return; }                  /* Command 0 (Ctrl 0): Fit */
    if (t.classList && t.classList.contains('pl-mm') && p.z > 1.001 && ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(e.key)) {      /* the focused mini-map: arrows move the view */
      e.preventDefault(); e.stopPropagation(); const s = e.shiftKey ? .5 : .1, v = view(); panTo(p.cx + (e.key === 'ArrowRight' ? s : e.key === 'ArrowLeft' ? -s : 0) * v.W / v.pw, p.cy + (e.key === 'ArrowDown' ? s : e.key === 'ArrowUp' ? -s : 0) * v.H / v.ph); return;
    }
    if (typing || e.ctrlKey || e.metaKey || e.altKey) return;
    const k = e.key, K = k.length === 1 ? k.toLowerCase() : k, sh = e.shiftKey; let used = true;
    if (K === ' ') toggle();
    else if (k === 'ArrowLeft' || k === 'ArrowRight') { if (t.matches && t.matches('[data-ovdrag]') && t.classList.contains('drag')) { const s = t.dataset.ovdrag; p.cfg.off = p.cfg.off || {}; p.cfg.off[s] = clamp(((p.cfg.off[s]) || 0) + (k === 'ArrowRight' ? .05 : -.05), -1, 1); guides(); saveOv(); } else step((k === 'ArrowRight' ? 1 : -1) * (sh ? Math.round(p.fps) : 1)); }
    else if (K === ',') step(-1); else if (K === '.') step(1);
    else if (K === 'Home') seek(0); else if (K === 'End') seek(p.n - 1);
    else if (K === 'j') shuttle(-1); else if (K === 'k') { pause(); } else if (K === 'l' && sh) shuttle(1);
    else if (K === 'l') act('lut'); else if (K === 'f') setTool('false'); else if (K === 'z') setTool('zebra'); else if (K === 'p') act('peak');
    else if ((K === 'o' && sh) || K === ']') act('out'); else if (K === 'o') ovCycle(); else if (K === 'i' || K === '[') act('in'); else if (K === 'r') act('loop');
    else if (K === 'c') act('split'); else if (K === 'x') { p.inF = p.outF = null; p.loop = false; ui(); } else if (K === 'a') cycleSrc(); else if (K === 't') act('tools');
    else if (k === 'ArrowUp' || k === 'ArrowDown' || k === 'PageUp' || k === 'PageDown') { const sc = scroller(); if (sc) sc.scrollTop += (k === 'ArrowUp' ? -48 : k === 'ArrowDown' ? 48 : (k === 'PageUp' ? -1 : 1) * sc.clientHeight * .85); }
    else used = false;
    if (used) { e.preventDefault(); e.stopPropagation(); }
  }

  /* ------------------------------------------------------------ entry points on the Clips page */
  const hot = { k: null };
  const clipOf = (row) => (row && window.DITSlate ? DITSlate.find(row.dataset.k) : null);
  document.addEventListener('pointerover', (e) => { const r = e.target.closest && e.target.closest('.clr'); if (r) hot.k = r.dataset.k; });
  document.addEventListener('focusin', (e) => { const r = e.target.closest && e.target.closest('.clr'); if (r) hot.k = r.dataset.k; });
  document.addEventListener('click', (e) => {
    if (P) return; const t = e.target;
    const row = t.closest && t.closest('.clr.vid'), pb = t.closest && t.closest('[data-play-clip]');
    if ((pb && row) || (row && t.closest('.th'))) { const c = clipOf(row); if (c) { e.stopPropagation(); e.preventDefault(); open(c); } return; }
    const hero = t.closest && t.closest('.drw-hero'); if (hero && window.DITSlate && DITSlate.L.dk) { const c = DITSlate.find(DITSlate.L.dk); if (c) { e.stopPropagation(); open(c); } }
  }, true);
  document.addEventListener('keydown', (e) => {
    if (P || e.key !== ' ' || e.ctrlKey || e.metaKey || e.altKey) return; const t = e.target;
    if (t.matches && t.matches('input,textarea,select,[contenteditable]')) return; if (KIT.layers.length && !(window.DITSlate && DITSlate.L.dk && KIT.layers.every((l) => l.drawer))) return;
    if (!document.querySelector('#lib')) return; const c = window.DITSlate && (DITSlate.L.dk ? DITSlate.find(DITSlate.L.dk) : (hot.k && DITSlate.find(hot.k)));
    if (c && c.kind !== 'sound') { e.preventDefault(); open(c); }
  });
  /* SOLO: a sound file the user dropped on the window (or found beside the clip) joins the Recorder tracks; {label, src, sample_rate, offset_samples, method} as in /play audio[] */
  function addAudio(a) { const p = P; if (!p) return; p.audio.push(Object.assign({ kind: 'recorder' }, a)); const keep = p.rec.filter((t) => t.buf); audioSetup(); p.rec.forEach((t) => { const k = keep.find((x) => x.src === t.src); if (k) Object.assign(t, { buf: k.buf, gain: k.gain, an: k.an, st: 'ready' }); }); if (p.A) loadRecorders(); renderSound(); }
  /* SOLO: the marks, the clip's fps and the sound the window would use, for the Export panel */
  const solo = () => P && ({ audio: P.audio, inF: P.inF, outF: P.outF, n: P.n, fps: P.fps, tc0: P.tc0, src: effSrc(), lut: lutActive() && P.lutName, info: P.info });
  /* the dailies preview shares the squeeze choice: the file's squeeze, or the viewer's manual choice for that camera */
  const squeezeFor = (info, c) => { const s = (ls('dit-pl-sq', {})[(c && c.camera) || '-']) || 'auto'; return s === 'auto' ? squeezeOf(info || {}, c || {}) : (+s || 1); };
  window.DITPlayer = { clip: () => (P ? P.c : null), ratios: RATIOS.map((r) => r.slice()), SQUEEZES, squeezeFor, open, close: (s) => close(s), refresh, addAudio, solo, state: () => P && ({ z: P.z, cx: P.cx, cy: P.cy, fit: P.fit, splitX: P.splitX, pending: !!P.vq, frame: P.frame, playing: P.playing, mode: P.mode, src: effSrc(), tool: P.tool, peak: P.peak, lut: lutActive(), cfg: P.cfg, curve: P.curve.label, n: P.n, fps: P.fps, exact: P.exact, rate: P.rate, loop: P.loop, inF: P.inF, outF: P.outF, ctx: P.A ? P.A.ctx.state : null, gl: !!P.gl, gains: P.A ? { cam: P.cam.gain ? P.cam.gain.gain.value : 0, rec: Math.max(0, ...P.rec.map((t) => (t.gain ? t.gain.gain.value : 0))) } : null }) };
})();
