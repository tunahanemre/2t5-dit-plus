# 2T5 SYNC+ app shell (`app/sync`)

Go + Wails v2, package `./sync` of module `app/`. Build only: `scripts/build-sync.sh` -> `app/build/bin/2T5 SYNC+.app` (ad-hoc signed; never installs, launches or registers file types).
Tests: `CGO_LDFLAGS="-framework UniformTypeIdentifiers" GOFLAGS=-mod=mod GOPROXY=off go test ./sync` (needs `python3` for `testdata/fake_service.py`).

Files: `child.go` (private service: spawn, scrubbed env, identity, stop, reap), `shell.go` (proxy, grants, drops, queue), `main.go` (window, menu, page-facing `Shell`).

## The three new parts
1. **Child service.** Runs `~/.2t5-dit/venv/bin/python ~/.2t5-dit/app/server.py` (env `SYNCPLUS_PYTHON`, `SYNCPLUS_SERVER`, `SYNCPLUS_PLIST`, `SYNCPLUS_DIR` override paths for tests). Environment is built from scratch (`Child.BuildEnv`): PATH, HOME, LANG, `DIT_SYNC_ONLY=1`, `DIT_DATA/STATE_DIR/DB_PATH/STANDALONE_DIR` inside `~/Library/Application Support/2T5 SYNC+/`, ephemeral `DIT_PORT` (never 2560/2561), `DIT_BIND_TAILNET=0`, `DIT_PARENT_PID`, `DIT_NO_GUI_OPEN` / `DIT_NO_MACOS_NOTIFY` when set, and the four guard variables read from the installed launchd plist (`plutil -convert json`). Identity before the token: `/api/health` must say `sync_only:true`, `protocol:"syncplus-1"`, and a `nonce` equal to the one in `sync-plus.pid`; `lsof` must show OUR child pid listening on the port. An older server (no `sync_only`) is killed by exact pid with the plain "older than SYNC+" message. Stop = SIGTERM, 10 s, SIGKILL, token/port/pid files removed. Stale child (pid file names a process whose command line holds `server.py` and whose parent is gone) is reaped by exact pid at start. Never `pkill`.
2. **Single instance.** `SingleInstanceLock` id `com.2t5.sync-plus`; the second launch's absolute-path args go to `Queue`.
3. **Drops.** `OnFileDrop(x, y, paths)` -> `Svc.Dropped` keeps the paths in the shell under a one-time id and emits `sync:drop {dropId,x,y,nVideo,nSound,nFolder}`. The page answers `Shell.PlaceDrop(dropId, target)`; after 1.5 s without an answer the shell places it as `"auto"`. The shell POSTs `/api/sp/add` itself and emits `sync:added` (or `sync:error`).

## Page-facing `Shell`
`PickFiles`, `PickFolder` (granted for adding), `PickExportFolder(default)` (granted for `folder`/`export_folder`), `Reveal(path)` (only files seen in a `GET /api/sp/export/<id>` answer this run), `PlaceDrop`, `SetSession(id)`, `TextFocus(bool)`, `RemoveData()` (stops the service, deletes only the contents of the SYNC+ folder), `Quit`.
Events to the page: `sync:drop`, `sync:added`, `sync:error`, `sync:undo`, `sync:redo` (Cmd-Z only when `TextFocus(false)`; else the field gets `execCommand('undo')`), `sync:menu {id}` with ids `new-session`, `export`, `add-camera-track`, `add-sound-track`, `remove-track`.
Proxy: token added on `/api/sp/*` only; a page-sent token is replaced; non-plain addresses refused; `paths` accepted from the page on `/api/sp/add` only if every path was granted by a native dialog (single use, 10 min); `folder`/`export_folder` only if granted or equal to the saved export folder; 401 on GET -> token re-read, one retry. `/` serves `/sync-plus.html` from the service static route; if that page is missing the shell shows a plain placeholder.

## Wails drag-over: finding (source of wails v2.12.0 read, not run)
* **Proven in source:** Go gets coordinates only on release (`runtime.OnFileDrop(ctx, func(x, y int, paths []string))`); there is no Go drag-over callback. Wails' injected JS handles `dragover` for file drags (calls `preventDefault`) and, when `DragAndDrop.CSSDropProperty` / `--wails-drop-target: drop` is used, toggles a class on the element under the pointer: element-level highlighting exists in v2.12 without Go.
* **Unproven:** that the page's own `dragover` handlers (clientX/clientY, per-track highlight) fire for file drags in the WKWebView on his Mac while `EnableFileDrop` is on, and whether the `x, y` of `OnFileDrop` are in CSS pixels of the page (assumed; the page maps them to a track). Baseline per spec 4 (one outline over the lanes) does not depend on it.

## Unproven / not done
The real app was never launched. Real service integration (`dit/syncplus.py`, `/api/sp/*`, `nonce` in `/api/health`, pid-file JSON `{pid,ppid,nonce,port,protocol}`) is the backend's side of docs/SYNCPLUS-API.md 1.1: the shell is tested against `testdata/fake_service.py` only. Cut/Copy/Paste in the Edit menu use `document.execCommand` (paste may be blocked by WKWebView). The `Wails` menu has no per-item enable state, so Remove Track is always enabled and the page decides.
