'use strict';
/* LAYOUT STORE (feat/rail-reorder). Where the layout a person chose is kept: the order of the left rail tabs ('rail', a list of tab ids) and the order of the page sections ('sections', {page: [ids]}).
   - Per Mac AND per user: keyed by the macOS account the server runs as (S.st.os_user). It is never replicated: the settings table is machine local, and each user has their own entry.
   - Server: the setting `ui_layout` = {user: {rail, sections}} (POST /api/settings). Browser cache: localStorage 'dit-layout:<user>' so the first paint (before /api/state) is already right.
   - An EMPTY value is a real answer ("the person reset it"), it is stored, so the old order below never comes back. Nothing set yet: the legacy section order (setting ui_order, localStorage
     'dit-sec-order') is the starting point, so every Mac keeps the order it had.
   - A save is held for 5 s against a stale /api/state that was built just before it landed.
   Uses S, api (app.js). API: DITLayout.user(), get(kind), set(kind, value), reset(kind), isCustom(kind). */
(() => {
  const LS = 'dit-layout:', HOLD = 5000;
  const st = () => (typeof S !== 'undefined' && S.st) || null;
  const ls = { get: (k) => { try { return localStorage.getItem(k); } catch (e) { return null; } }, set: (k, v) => { try { localStorage.setItem(k, v); } catch (e) {} } };
  const parse = (s) => { try { const v = JSON.parse(s); return v && typeof v === 'object' ? v : null; } catch (e) { return null; } };
  const clone = (v) => JSON.parse(JSON.stringify(v));
  const empty = (kind) => (kind === 'rail' || kind === 'tiles' ? [] : kind === 'view' ? '' : {});          /* 'view': the id of the page he was on, a string */
  const held = {};
  function user() {
    const u = st() && st().os_user;
    if (u) { if (ls.get('dit-os-user') !== u) ls.set('dit-os-user', u); return u; }
    return ls.get('dit-os-user') || '_';
  }
  const srvAll = () => { const s = st() && st().settings; return s && 'ui_layout' in s ? (s.ui_layout || {}) : null; };
  function get(kind) {
    const u = user(), h = held[kind];
    if (h && h.until > Date.now() && h.user === u) return clone(h.val);
    const a = srvAll(), mine = a && a[u] ? a[u][kind] : undefined;
    if (mine !== undefined && mine !== null) return clone(mine);
    const loc = (parse(ls.get(LS + u)) || {})[kind];
    if (loc !== undefined && loc !== null) return clone(loc);
    if (kind === 'sections') {                                   /* the starting point: the order this Mac already had */
      const s = st() && st().settings, old = s && s.ui_order;
      if (old && typeof old === 'object' && Object.keys(old).length) return clone(old);
      const l = parse(ls.get('dit-sec-order')); if (l && Object.keys(l).length) return l;
    }
    return empty(kind);
  }
  function set(kind, val) {
    const u = user(); val = clone(val);
    held[kind] = { val, until: Date.now() + HOLD, user: u };
    const loc = parse(ls.get(LS + u)) || {}; loc[kind] = val; ls.set(LS + u, JSON.stringify(loc));
    const s = st() && st().settings; if (!s || !('ui_layout' in s)) return;      /* an older server ignores the key: the browser cache keeps it */
    const all = clone(s.ui_layout || {}); all[u] = { ...(all[u] || {}), [kind]: val };
    s.ui_layout = all;
    try { Promise.resolve(api('/settings', { ui_layout: all })).catch(() => {}); } catch (e) {}
  }
  const isCustom = (kind) => { const v = get(kind); return typeof v === 'string' ? v.length > 0 : Array.isArray(v) ? v.length > 0 : Object.keys(v).length > 0; };
  window.DITLayout = { user, get, set, reset: (kind) => set(kind, empty(kind)), isCustom };
})();
