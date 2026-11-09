# UI2 shell (feature/ui2-shell)

What the other UI2 branches (clips, player, drives) can rely on.

## Rail and pages
Rail (8): Offload, Clips, Dailies, Sync, Drives, Reports, Calculator, Settings. `TABOF[page]` says which tab is lit; `VIEWS[page]` draws the page into `#main`.

| tab | pages (VIEWS keys) | where it lives |
|---|---|---|
| Offload | `offload` | app.js |
| Clips | `library` | slate.js (the Clips branch edits it) |
| Dailies | `dailies` | proxies.js (`mount()` of the queue panel) |
| Sync | `lanes` (default), `match` | sound.js, shell.js (Match = the library in its Match view) |
| Drives | `drives` (alias `disks`) | app.js `viewDisks` today; the Drives branch REPLACES `VIEWS.drives` |
| Reports | `reports` | app.js |
| Calculator | `calc` | calc.js |
| Settings | `setup`, `alerts`, `group`, `agents`, `system` (+ `ready`) | app.js, group.js, door.js, ... |

`show('settings')` / `show('sync')` open the page this viewer used last (localStorage `dit-sub-<tab>`). `document` fires `dit-view` {view, tab}; `body[data-view]` and `body[data-tab]` are set for CSS and tests.
Phone: five slots (Offload, Clips, Dailies, Sync, More); the other four tabs (`[data-ov]`) are in the More sheet. Tests on a phone width call `show('x')` for those.

## Field + button row, folder chooser (ui/fieldrow.js, fieldrow.css)
`DITFieldRow.html({id, label, value, placeholder, hint, side, keep, mono, options, browse, buttons:[{label, cls, attrs, title}]})`.
Input and buttons one height (var(--tap)), hint 8 px under, label above (`side` = beside). `browse:true` adds "Browse..." (`data-browse=<input id>`): native macOS chooser in the Wails shell (`POST /api/fs/choose {start}`), in a plain browser an in-page folder browser (`GET /api/fs/browse?path=`). `DITFieldRow.choose(input)` does the same from code. localStorage `dit-fs-mode` = `native` | `page` overrides the guess.
Folder fields today: the two "Folder (remembered)" fields in export.js. There is no proxy / dailies destination, LUT library or report logo FOLDER field in the page yet (the logo is a file picker); they get `DITFieldRow` when they exist.

## Header and link state
One sticky header (brand left). The link state is one icon `#stat` (class `ok` green, `bad` red, `neutral`; `aria-label` / `title` carry the words). repl.js fires `dit-link` {state: both|away|paused|single|checking, label, line} and keeps `window.__link`. alerts.js raises the "other Mac is away" / "sync paused" ALERT from it (after 8 s for away, never dismissable, resolves by itself, Details opens `#stp`). `DITAlerts.virtual()` lists it (Settings, Alerts shows it too).

## Other shell rules
- `#bars` (connection lost, drive question) floats under the header: it never moves the page.
- `h2.sec` groups collapse / expand (shell.js, localStorage `dit-collapsed`, per viewer).
- Spacing scale in shell.css: hint 8, control group 12, section 24. Sections in one row are equal height.
- KIT.dialog: only the x is pinned (`.dlg-pin`), the title scrolls.
- Every new component goes into `tests/ui_no_jumps.py`; shots with `tests/ui2_shots.py`; shared rig `tests/ui2_rig.py`.
