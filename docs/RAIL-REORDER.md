# Re-order the rail tabs (feat/rail-reorder)

Requirement: the user can re-order the tab items; each Mac keeps its own layout, set in settings.

## What it does
- The left rail (the phone's bottom bar) can be re-ordered by dragging a tab, by Option+Arrow / Option+Home / Option+End on a focused tab, by the right-click menu (Shift+F10 / Menu key on the keyboard), or by the arrows in Settings > Layout.
- It works on whatever tabs are in `#tabs`. Nothing lists them. A tab added later (the Project tab) takes the place it was built in; an order saved before it existed does not name it, so it keeps that place.
- Settings can be moved, never hidden. Phone: the first four tabs of the order are the bar, the rest are in More in the same order.
- The strip "Your order of the sections is saved for both Macs / Reset order" is gone from every page. Settings > Layout has "Reset tab order" and "Reset section order".

## Where the order is kept
- Per Mac and per macOS user, never replicated. `S.st.os_user` (new in `/api/state`, `getpass.getuser()` of the server process) keys the setting `ui_layout` = `{user: {rail: [tab ids], sections: {page: [section ids]}}}` (the settings table is machine local). Browser cache: `localStorage['dit-layout:<user>']`.
- A reset is stored as an empty value, so the old order never comes back. A user with nothing saved starts from this Mac's older section order (setting `ui_order`, `localStorage['dit-sec-order']`).
- There is no person / operator profile in DIT+ (operator is a field on a camera), so the macOS account is the only key.

## Files
`ui/layoutstore.js` (DITLayout), `ui/railorder.js` + `railorder.css`, `ui/sections.js` (uses the store, strip removed), `server.py` (`os_user`, `ui_layout` check), `dit/config.py` (`ui_layout`), `tests/ui_rail_reorder.py` (Chromium then WebKit, one browser at a time), `tests/ui_looka.py` (Reset moved to Settings > Layout).
