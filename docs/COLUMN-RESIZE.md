# Column widths

"add an option to resize column widths in list view areas, i saw many wide columns unnecessarily, so user sets it, and it stays as it"

## What the person sees
- Drag the right edge of any column heading (a thin line shows on hover, the cursor becomes the column cursor). Or focus the edge (Tab) and press Left / Right (8 px, Shift 32 px, Home = narrowest).
- A column never gets narrower than its longest word (so no word is ever broken) and never narrower than 44 px.
- The other columns do not move. The table is as wide as its columns; when that is wider than the space it scrolls sideways inside its own box (the page never does).
- Widths stay: kept per user per Mac, restored on every load.
- Reset: right-click a heading, "Reset column widths" (that list only). Settings > Layout, "Reset column widths" (all lists), next to Reset tab order and Reset section order.
- Defaults are content based: a table is as wide as its content needs (`width:auto` in app.css), no longer stretched over the whole page.

## Where it lives
- `ui/colresize.js` + `ui/colresize.css`: ONE helper. Every `<table>` whose first row is all `<th>` (2+ cells, no colspan) is found by itself (MutationObserver), no per-table wiring. `DITColResize.grid(host, spec)` does the same for a grid list (the file browser header `#bw-lh`).
- Loaded by index.html (the app, which includes SYNC+ tab, Calculator, Settings...), standalone.html (the Player window) and sync-plus.html (SYNC+), each with `layoutstore.js`.
- Not touched: a table without a header row (the "Written" list), a table shown as cards on a phone (`table.rt` at 640 px and below; the desktop widths wait), `data-cr-off`.
- Row lists without column headings (Clips cards, Drives rows, the Player playlist, SYNC+ lanes) have no columns to resize.

## Storage
`DITLayout` kind `cols` (layoutstore.js): server setting `ui_layout[<macOS user>].cols` + browser cache `dit-layout:<user>`. Local to the Mac (the settings table is never replicated).
- Table: `cols["<view>/<section>/<class>|<n>.<hash of the header texts>"] = {w: [px per column]}`. A different column set is a different key: widths are never misapplied.
- File browser: `cols["browser"] = {m: {<column key>: px}}` (by column key, so showing or hiding a column keeps the others).
- Server (`server.py`, setting validation): `cols` must be `{key: {w: [numbers 0 < px <= 5000]} | {m: {name: px}}}` or the POST is refused with 400.

## Tests
`tests/ui_column_resize.py` (65 checks): coverage over every view, content-based defaults, drag, hover, ARIA, keyboard, minimum width + no word broken (+ a mutation the check must catch), sideways scroll, saved on the server and the browser cache, restored after a reload, column-set keys, a different person's widths, header-menu reset, Settings > Layout reset, 390 px, the file browser list, Player and SYNC+ pages. `UI_BROWSER=webkit` runs WebKit. Port 2870-2879.
