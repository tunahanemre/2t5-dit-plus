# Format a backup drive: the page

Branch `feature/format-ui`. Spec v2: `agent-hub/specs/2026-11-09-backend-agent-dit-format-backup-drive-spec.md`. The API it reads: `docs/FORMAT-API.md` (branch `feature/format`).

**Files.** `ui/format.js` (everything: menu, drawer, steps, countdown, delivery form, the "initialize it first" row), `ui/format.css`, two hooks in `ui/drives-tab.js` (the card's `...` button, the `#fm-du` slot, `DITFormat.refreshDu()` after a load), `ui/index.html` (link + script).
Tests: `tests/ui_format.py` (mocked API in the FORMAT-API.md shapes, 550 checks, dark + light, 1440 + 390, screenshots), `tests/ui_format_real.py` (the real routes on one sandbox disk image).

**Where it is.** Drives tab, a drive card, the `...` button in the card head, menu item **Format…** (last, danger text). The server's list decides which cards get the button at all (`GET /api/drive/format/eligible`: `format: "show" | "disabled"`, the `reason` is printed under the item).
Nothing is shown, called or polled unless `drive_format_enabled` is a key of the state's settings (an older server).

**Steps.** 1 Review (verdict first, a fixed-height skeleton while the server reads the drive) · 2 Choose (This drive was used for, New name, Format radios, Who is formatting) · 3 Confirm (red box, "X will be erased and become Y", typed current name,
the server's tick sentences, the red solid **Format X** button) · countdown (fixed digit box; **Cancel** takes the place and size of the Format button and has focus; announced once) · Formatting · Done | Failed.
Cancel (button, Esc, x, scrim), the page being hidden, the link dropping (two failed heartbeats, or `offline`) and leaving the page during the countdown all POST `cancel`; the page returns to Confirm with the reason line and the FRESH token the server sends.
A reload while formatting reopens the drawer on the Formatting step (Esc and x are inert); a reload during an armed countdown cancels it.

**What the page cannot show yet (needs the backend).**
- `review.projects[]` has no `project_id`, so the **Mark as Delivered / Archived** button (the form is built and tested) appears only when the server sends it. The keep-2 refusal needs it too.
- `choices` has no project guess: "This drive was used for:" starts with the first project on the drive, else the active project.
- `GET eligible` takes about 4 seconds on the first (uncached) answer in images-only mode; the page asks for it WITHOUT waiting (a view that awaits it shows its skeleton for that long).
