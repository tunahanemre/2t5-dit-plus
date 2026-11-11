'use strict';
/* INSTANT. The render and update plumbing, in one place; app.js keeps the pipeline (api, poll, fetchState,
   pushState), this file adds what rides on it. Loaded right after app.js, before every script that wraps api / poll / show / VIEWS.

   1. PUSH     The server tells the page WHEN the state changed (GET /api/state/stream, Server-Sent Events, frames carry no data); the page then fetches /api/state as any poll does, so the same
               rules and hooks apply (alerts, banner, a mocked state in a test). While frames and pings arrive (S.sseAt) polling is a 30 s safety net; the stream is closed while the tab is hidden; if it cannot be
               opened the page polls every 1.5 s exactly as before.
   2. ACTIONS  An action's answer carries the fresh state (X-DIT-Want-State, app.js api()), so the page never waits for its next poll.
   3. GUESS    A click paints its result at once (guess(): a copy of S.st is changed and pushed as 'opt'), then the answer decides: the server's state replaces the guess, a refusal undoes it
               and says why (the usual toast). While a guess is on screen a pushed state waits, so the old state never flashes back over it.
   4. TABS     api() GETs are remembered. A tab switch draws from what was last seen (stale-while-revalidate) in one frame, asks the server behind it, and draws once more ONLY if the answer
               differs and nothing is being typed. The routes each page reads are learned (localStorage dit-vpaths) and fetched while the browser is idle, and on pointerdown of a tab.
   Uses $, $$, S, api, poll, show, VIEWS, toast, pushState, navId, stackify, patchCards (app.js). */
(() => {
  const api0 = window.api, show0 = window.show;
  const clone = (j) => (typeof structuredClone === 'function' ? structuredClone(j) : JSON.parse(JSON.stringify(j)));
  const TTL = 3600e3;
  const cache = new Map();                       /* path -> { s: JSON text, t } */
  const NOCACHE = /^\/(clips?\/|job\/\d+\/log|fs\/|index\/find|browser\/|standalone|sp\/|live|drive\/format|report\/\d+\/(file|open)|drives\/pending|queue|repl\/)/;      /* media, listings and anything a popup or a poll decides on: always asked */
  /* what an action can change in the remembered pages: clip edits touch the clip list only; a setting, a pause or a retry touches none of them; anything else (a project, a drive, a camera) may touch all */
  const touched = (path) => (/^\/(clips?\/|sync\/|collections|slate)/.test(path) ? /^\/(library|collections|sync)/ : /^\/alert\//.test(path) ? /^\/alerts/ : /^\/settings$/.test(path) ? /^\/report\// : /^\/(job\/|volume\/)/.test(path) ? null : /./);      /* a setting changes the report furniture (layouts, presets, header): Save layout then Make preset must offer the new layout, not the remembered list */
  let vpaths = {}; try { vpaths = JSON.parse(localStorage.getItem('dit-vpaths') || '{}') || {}; } catch (e) {}
  const BASE = { project: ['/projects', '/project/defaults', '/gear', '/camera-catalogue', '/drives/all'], setup: ['/gear', '/group'], reports: ['/reports'], alerts: ['/alerts'], system: ['/health', '/camera-rules', '/audit?n=60'], library: ['/group', '/library?q=&limit=300'], drives: ['/index/drives?show=live', '/drives/known'] };
  let run = null;                                /* the show() in progress */
  let warming = false, warmT = 0, lastInput = 0;
  S.optPending = 0; S.sseAt = 0;
  document.addEventListener('input', () => { lastInput = Date.now(); }, true);
  document.addEventListener('keydown', () => { lastInput = Date.now(); }, true);
  document.addEventListener('pointerdown', () => { lastInput = Date.now(); }, true);
  document.addEventListener('click', () => { lastInput = Date.now(); }, true);

  /* ---------- 4. remembered GETs ---------- */
  async function fetchGet(path, keep) {
    const j = await api0(path);
    if (keep && !NOCACHE.test(path)) cache.set(path, { s: JSON.stringify(j), t: Date.now() });
    return j;
  }
  function get(path) {
    const hit = cache.get(path);
    if (run) run.learn.add(path);
    if (run && hit && Date.now() - hit.t < TTL && !NOCACHE.test(path)) {
      if (run.mode === 'swr') { run.served.set(path, hit.s); run.bg.push(fetchGet(path, true).catch(() => null)); }
      return Promise.resolve(JSON.parse(hit.s));
    }
    return fetchGet(path, !!run);
  }

  /* ---------- 3. guesses ---------- */
  function settle(o, revert) {
    clearTimeout(o.t); o.done = true;
    S.optPending = Math.max(0, S.optPending - 1);
    if (revert) { if (S.st === o.next) pushState(o.before, 'revert'); if (o.revertDom) { try { o.revertDom(); } catch (e) {} } }
    if (!S.optPending && S.sseHold) { const h = S.sseHold; S.sseHold = null; pushState(h, 'sse'); }
  }
  /* mut(next) changes a copy of the state; match(path) says which call is the action's own; revertDom undoes DOM changes made outside the state. Returns the promise of the paint, or null. */
  function guess(mut, match, revertDom) {
    if (!S.st || S.ro) return null;
    const before = S.st, next = clone(before);
    try { mut(next); } catch (e) { return null; }
    const o = { before, next, match, revertDom, t: 0 };
    if (S.opt) settle(S.opt, false);
    S.opt = o; S.optPending++;
    o.t = setTimeout(() => { if (S.opt === o) { S.opt = null; settle(o, true); } }, 3000);       /* the handler never sent the call (it refused locally): take the guess back */
    /* painted one task later, never inside the click: the page's own handler for the same click (it may look for the very button the guess is about to replace) runs first */
    return new Promise((res) => setTimeout(() => { if (o.done) return res(); res(pushState(next, 'opt')); }, 0));
  }
  async function post(path, body) {
    const o = S.opt && S.opt.match(path) ? S.opt : null;
    if (o) { S.opt = null; clearTimeout(o.t); }
    try { const r = await api0(path, body); if (o) settle(o, false); return r; }
    catch (e) { if (o) settle(o, true); throw e; }
    finally { const rx = touched(path); if (rx) { let n = 0; for (const k of [...cache.keys()]) if (rx.test(k)) { cache.delete(k); n++; } if (n) warmSoon(3000); } }
  }
  window.api = function (path, body) { return body === undefined ? get(path) : post(path, body); };
  /* figures that are bundled with the app and never change while it runs (the calculator's camera table, 70 KB): asked for once per page load, whoever asks */
  const fetch0 = window.fetch.bind(window), ONCE = new Map();
  window.fetch = function (input, init) {
    const u = typeof input === 'string' ? input : (input && input.url) || '';
    if (u === '/api/calc/cameras' && (!init || !init.method || init.method === 'GET')) {
      if (!ONCE.has(u)) ONCE.set(u, fetch0(input, init).then((r) => (r.ok ? r.text() : Promise.reject(new Error(String(r.status))))).catch((e) => { ONCE.delete(u); throw e; }));
      return ONCE.get(u).then((t) => new Response(t, { status: 200, headers: { 'Content-Type': 'application/json' } }));
    }
    /* pages that read their lists with a plain fetch (the Drives tab) get the same remembered-then-asked-again treatment while a page is being drawn */
    if (run && /^\/api\/(index\/(drives|peer-drives)\b|drives\/known$)/.test(u.split('?')[0]) && (!init || !init.method || init.method === 'GET')) {
      const path = u.slice(4);
      run.learn.add(path);
      const hit = cache.get(path), mk = (s) => new Response(s, { status: 200, headers: { 'Content-Type': 'application/json' } });
      if (hit && Date.now() - hit.t < TTL) {
        if (run.mode === 'swr') { run.served.set(path, hit.s); run.bg.push(fetchRaw(path)); }
        return Promise.resolve(mk(hit.s));
      }
      return fetch0(input, init).then(async (r) => { if (r.ok) { const s = await r.clone().text(); cache.set(path, { s, t: Date.now() }); } return r; });
    }
    return fetch0(input, init);
  };
  const fetchRaw = (path) => fetch0('/api' + path, { cache: 'no-store' }).then(async (r) => { if (r.ok) cache.set(path, { s: await r.text(), t: Date.now() }); }).catch(() => null);

  /* ---------- 4. tab switches ---------- */
  const busy = () => { const a = document.activeElement, m = $('#main'); return (a && m && m.contains(a) && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName)) || Date.now() - lastInput < 1500; };
  window.show = async function () {
    const p = show0.apply(this, arguments);
    const view = S.view, nav = navId, mine = { view, mode: 'swr', served: new Map(), bg: [], learn: new Set() };
    run = mine;
    try { await p; } finally { if (run === mine) run = null; }
    if (mine.learn.size) { vpaths[view] = [...mine.learn]; try { localStorage.setItem('dit-vpaths', JSON.stringify(vpaths)); } catch (e) {} }
    if (mine.served.size) {
      await Promise.all(mine.bg);
      let diff = false; for (const [path, s] of mine.served) { const h = cache.get(path); if (h && h.s !== s) diff = true; }
      if (diff && S.view === view && navId === nav && !busy() && VIEWS[view]) {                      /* the server knows something the remembered answer did not: draw once more, from what it just said */
        const again = { view, mode: 'cache', served: new Map(), bg: [], learn: new Set() };
        run = again;
        try { const m = $('#main'), kept = window.DITKeep && m.dataset.pj === String(S.st && S.st.project ? S.st.project.id : '') ? DITKeep.snap(m) : null; document.dispatchEvent(new CustomEvent('dit-view', { detail: { view, tab: TABOF[view] } })); await VIEWS[view](); if (kept && navId === nav) DITKeep.restore(m, kept); stackify(); } catch (e) { /* the first draw stays */ } finally { if (run === again) run = null; }
      }
    }
  };
  function warm() {
    if (warming || document.hidden) return; warming = true;
    const paths = new Set(); const proj = S.st && S.st.project;
    Object.keys(BASE).forEach((v) => BASE[v].forEach((p) => paths.add(p)));
    Object.keys(vpaths).forEach((v) => (vpaths[v] || []).forEach((p) => paths.add(p)));
    if (proj) paths.add('/project/' + proj.id);
    const list = [...paths].filter((p) => !NOCACHE.test(p) && !(cache.get(p) && Date.now() - cache.get(p).t < 30000));
    (async () => {
      for (const p of list) {
        if (document.hidden || (run && run.mode === 'swr')) break;
        await new Promise((res) => (window.requestIdleCallback ? requestIdleCallback(res, { timeout: 1500 }) : setTimeout(res, 50)));
        try { await fetchGet(p, true); } catch (e) { /* a route this Mac does not have: nothing to remember */ }
      }
      warming = false;
    })();
  }
  function warmSoon(ms) { clearTimeout(warmT); warmT = setTimeout(warm, ms || 800); }
  document.addEventListener('pointerdown', (e) => {                       /* the press-to-click gap (~80 ms) is already time to ask */
    const t = e.target.closest && e.target.closest('.tab,[data-go]'); if (!t) return;
    const v = t.dataset.v || t.dataset.go; const list = (vpaths[v] || []).concat(BASE[v] || []);
    list.forEach((p) => { const h = cache.get(p); if (!h || Date.now() - h.t > 15000) fetchGet(p, true).catch(() => null); });
  }, true);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) warmSoon(2000); });

  /* ---------- 1. push ---------- */
  let es = null, fails = 0, giveUp = 0;
  function sseOpen() {
    if (es || document.hidden || typeof EventSource === 'undefined' || Date.now() < giveUp) return;
    /* TEST-ONLY SWITCH: localStorage dit-sse = "0" keeps the page on polling. A script that fakes /api/state inside the page sets it, because a stream tells the page about the REAL server only.
       Nothing else changes the page: a robot-driven page and a person's page run the same code. */
    if ((function () { try { return localStorage.getItem('dit-sse') === '0'; } catch (e) { return false; } })()) return;
    es = new EventSource('/api/state/stream');
    es.addEventListener('changed', (e) => { fails = 0; S.sseAt = Date.now(); if (e.lastEventId && e.lastEventId === stateTag) return; poll(); });      /* the frame says THAT the state changed; the page asks /api/state (conditional, same rules as any poll) */
    es.addEventListener('ping', () => { fails = 0; S.sseAt = Date.now(); });
    es.onerror = () => {
      S.sseAt = 0; if (typeof loop === 'function') { clearTimeout(timer); loop(); }             /* polling takes over at once */
      if (++fails > 3) { es.close(); es = null; giveUp = Date.now() + 60000; setTimeout(sseOpen, 61000); fails = 0; }
    };
  }
  function sseClose() { if (es) { es.close(); es = null; } S.sseAt = 0; }
  document.addEventListener('visibilitychange', () => { document.hidden ? sseClose() : sseOpen(); });
  /* the stream starts once the first state is in: the boot never waits for it */
  const boot = setInterval(() => { if (S.st) { clearInterval(boot); sseOpen(); warmSoon(1500); } }, 200);

  /* ---------- 3. what is guessed ---------- */
  const card = (st, f) => (st.cards || []).find(f);
  function assignGuess(driveId, role) {
    return (st) => {
      let d = card(st, (c) => c.type === 'drive' && String(c.drive_id) === String(driveId));
      if (!d) {
        let bc = null;
        (st.cards || []).forEach((c) => { if (!bc && Array.isArray(c.backup_choices)) bc = c.backup_choices.find((x) => String(x.drive_id) === String(driveId)); });
        if (!bc) throw new Error('not a tile');
        d = { key: 'd:' + bc.drive_id, type: 'drive', drive_id: bc.drive_id, name: bc.name, attached: !!bc.plugged_in, state: bc.plugged_in ? 'Assigned' : 'Not attached', role, free: bc.free };
        st.cards = (st.cards || []).concat([d]);
      }
      (st.cards || []).forEach((c) => { if (c.type === 'drive' && c !== d && c.role === role) { c.role = null; if (c.state === 'Assigned') c.state = 'Unassigned'; } });
      d.role = role; if (d.state === 'Unassigned') d.state = 'Assigned';
      const anyReady = (st.cards || []).some((x) => x.type === 'drive' && (x.role === 'A' || x.role === 'B') && x.attached !== false);
      (st.cards || []).forEach((c) => { if (c.type === 'card' && Array.isArray(c.backup_choices)) { c.backup_ready = anyReady; c._guess = role + driveId; } });
    };
  }
  const repaintNew = (p) => { if (p) p.then(() => { if (window.DITNewCard) DITNewCard.render(true); }); };
  /* Copy A / Copy B are dropdowns now (feat/copy-dropdowns): a change paints the same guess a click on a drive row did, before the server answers (choosers.js then sends the real call). */
  document.addEventListener('change', (ev) => {
    const s = ev.target; if (!s || !s.dataset || !s.dataset.chSelect || !s.value || !(S.st && S.st.project) || !window.DITChoosers || !DITChoosers.driveIdOf) return;
    const id = DITChoosers.driveIdOf(s.value); if (!id) return;
    const role = s.dataset.chSelect; repaintNew(guess(assignGuess(id, role), (p) => p === '/drive/assign'));
  });
  document.addEventListener('click', (ev) => {
    const b = ev.target.closest && ev.target.closest('button'); if (!b || b.disabled || b.getAttribute('aria-disabled') === 'true') return;
    const d = b.dataset, a = d.a;
    if (a === 'assigntile') { const role = d.role; guess(assignGuess(d.id, role), (p) => p === '/drive/assign'); toast('Assigned as Copy ' + role); return; }
    if (d.chAssign && S.st && S.st.project) { const role = d.chR; repaintNew(guess(assignGuess(d.chAssign, role), (p) => p === '/drive/assign')); toast('Copy ' + role + ' chosen'); return; }
    if (a === 'pause' || a === 'retry') {
      const pause = a === 'pause', id = d.id;
      guess((st) => { const c = card(st, (x) => String(x.job_id) === String(id)); if (!c) throw new Error('gone'); c.state = pause ? 'paused' : 'running'; c.label = pause ? 'Pausing...' : 'Retrying...'; if (pause) c.progress = null; },
        (p) => p === '/job/' + id + '/' + a);
      toast(pause ? 'Pausing' : 'Retrying'); return;
    }
    if ((d.ncStart !== undefined && b.hasAttribute('data-nc-start')) || (a === 'startcard' && d.driveKey)) {
      const key = b.hasAttribute('data-nc-start') ? d.ncStart : d.driveKey, mount = d.mount || '';
      repaintNew(guess((st) => { const c = card(st, (x) => x.type === 'card' && x.drive_key === key && (!mount || x.mount === mount)) || card(st, (x) => x.type === 'card' && x.drive_key === key); if (!c) throw new Error('gone'); c.awaiting_copy = false; c.state = 'running'; c.label = 'Starting...'; c.progress = { frac: 0, phase: 'Starting', speed: 0, eta: null, files_done: 0, files_total: 0 }; },
        (p) => p === '/drives/' + encodeURIComponent(key) + '/start'));
      return;
    }
    if (a === 'activate') {
      const id = +d.id, name = b.textContent, mk = [...document.querySelectorAll('[data-a="activate"]')], was = mk.map((x) => x.classList.contains('pri'));
      const p = guess((st) => { st.project = Object.assign({}, st.project || {}, { id, name }); st.day = null; }, (path) => path === '/project/active',
        () => mk.forEach((x, i) => x.classList.toggle('pri', was[i])));
      if (p) { mk.forEach((x) => x.classList.toggle('pri', x === b)); toast('Active'); }
    }
  }, true);
  document.addEventListener('change', (ev) => {
    const t = ev.target, k = t && t.dataset && t.dataset.set; if (!k || t.type !== 'checkbox') return;
    const on = t.checked;
    if (guess((st) => { st.settings = Object.assign({}, st.settings, { [k]: on }); }, (p) => p === '/settings', () => { t.checked = !on; })) toast('Saved');
  }, true);

  /* stop(): no push from now on (tests that fake the state; an owner who wants polling only) */
  const stop = () => { sseClose(); giveUp = Date.now() + 3600e3; if (typeof loop === 'function') { clearTimeout(timer); loop(); } };
  window.DITInstant = { stop, cache, guess, warm, vpaths: () => vpaths, sse: () => ({ open: !!es, at: S.sseAt }), busy };
})();
