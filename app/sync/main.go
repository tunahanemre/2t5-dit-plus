// 2T5 SYNC+ (Wails v2): syncs sound to picture from files where they are. See shell.go, child.go and docs/sync-plus-shell.md.
package main

import (
	"context"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"time"

	"2t5-dit-app/aboutmenu"
	"2t5-dit-app/dragfacts"
	"2t5-dit-app/draghook"
	"2t5-dit-app/winstate"
	"github.com/wailsapp/wails/v2"
	"github.com/wailsapp/wails/v2/pkg/menu"
	"github.com/wailsapp/wails/v2/pkg/menu/keys"
	"github.com/wailsapp/wails/v2/pkg/options"
	"github.com/wailsapp/wails/v2/pkg/options/assetserver"
	"github.com/wailsapp/wails/v2/pkg/options/mac"
	"github.com/wailsapp/wails/v2/pkg/runtime"
)

var buildStamp = "dev"

// Shell is the object the page may call (window.go.main.Shell). Only what a page cannot do itself: native dialogs, Finder, drops, quit.
// Paths the user picks in a dialog are GRANTED to the page for one use: the proxy lets the page send exactly those to the service and nothing else.
type Shell struct {
	ctx context.Context
	sh  *Svc
}

// PickFiles: the Add Files dialog. Returns the chosen paths (granted: the page then POSTs them to /api/sp/add). [] = cancelled.
func (n *Shell) PickFiles(_ string) []string { // the page passes the track id (unused: a drop places, a dialog adds)
	ps, _ := runtime.OpenMultipleFilesDialog(n.ctx, runtime.OpenDialogOptions{Title: "Add video and sound files"})
	n.sh.Grant(ps...)
	return append([]string{}, ps...)
}

// PickFolder: choose a folder to add (granted, for adding). "" = cancelled.
func (n *Shell) PickFolder(_ string) string {
	p, _ := runtime.OpenDirectoryDialog(n.ctx, runtime.OpenDialogOptions{Title: "Add a folder of video and sound files"})
	if p != "" {
		n.sh.Grant(p)
	}
	return p
}

// PickExportFolder: the export folder (granted once for /api/sp/export and /api/sp/settings). "" = cancelled.
func (n *Shell) PickExportFolder(defaultDir string) string {
	if st, err := os.Stat(defaultDir); err != nil || !st.IsDir() {
		defaultDir = ""
	}
	p, _ := runtime.OpenDirectoryDialog(n.ctx, runtime.OpenDialogOptions{Title: "Choose an export folder", DefaultDirectory: defaultDir, CanCreateDirectories: true})
	if p != "" {
		n.sh.Grant(p)
	}
	return p
}

// Reveal shows a file in Finder, but ONLY a file the service exported in this run; any other path is ignored. -> whether it was shown.
func (n *Shell) Reveal(path string) bool {
	if !n.sh.isExported(path) {
		return false
	}
	if os.Getenv("DIT_NO_GUI_OPEN") != "" { // tests/sandboxes: never pop Finder on his screen
		return true
	}
	_ = exec.Command("/usr/bin/open", "-R", path).Start()
	return true
}

// PlaceDrop: the page's answer to `sync:drop`. target = {track_id} | "new-video" | "new-sound" | "auto". Only a drop id the shell made, once.
func (n *Shell) PlaceDrop(dropID string, target any) map[string]any {
	out, err := n.sh.PlaceDrop(dropID, target)
	if err != nil {
		if out == nil {
			out = map[string]any{}
		}
		out["error"] = err.Error()
	}
	return out
}

// ConfirmDrop: the page's answer to `sync:confirm` (the Google Drive folder warning). read=true re-sends the held paths with the confirmation; read=false drops them. The paths never reach the page.
func (n *Shell) ConfirmDrop(holdID string, read bool) map[string]any {
	out, err := n.sh.ConfirmDrop(holdID, read)
	if err != nil {
		if out == nil {
			out = map[string]any{}
		}
		out["error"] = err.Error()
	}
	return out
}

// runOpen starts /usr/bin/open (replaced in tests: nothing may open on a screen there).
var runOpen = func(args ...string) error { return exec.Command("/usr/bin/open", args...).Start() }

// ditPlusApp finds the installed 2T5 DIT+ app (SYNCPLUS_DITPLUS_APP overrides, for tests): /Applications, then ~/Applications.
func ditPlusApp() string {
	for _, c := range []string{os.Getenv("SYNCPLUS_DITPLUS_APP"), "/Applications/2T5 DIT+.app", filepath.Join(os.Getenv("HOME"), "Applications", "2T5 DIT+.app")} {
		if c == "" {
			continue
		}
		if st, err := os.Stat(c); err == nil && st.IsDir() {
			return c
		}
	}
	return ""
}

// OpenDitPlus opens the 2T5 DIT+ app, and nothing else (the page has no other way to open an app). {ok, error?}.
func (n *Shell) OpenDitPlus() map[string]any {
	p := ditPlusApp()
	if p == "" {
		return map[string]any{"ok": false, "error": "2T5 DIT+ is not installed on this Mac yet."}
	}
	if os.Getenv("DIT_NO_GUI_OPEN") != "" { // tests/sandboxes: never open an app on his screen
		return map[string]any{"ok": true, "skipped": "DIT_NO_GUI_OPEN", "app": p}
	}
	if err := runOpen(p); err != nil {
		return map[string]any{"ok": false, "error": err.Error()}
	}
	return map[string]any{"ok": true, "app": p}
}

// SetSession: the page tells the shell which session new files are added to.
// The page sends the id as a STRING (ui/sync-plus.js: SetSession(String(P.sid))); Wails decodes arguments with encoding/json, which cannot put "12" into an int64, so the call was rejected
// silently and every add went out with session 0 ("No such session"). Any JSON number or numeric string is accepted.
func (n *Shell) SetSession(id any) {
	v, ok := sessionID(id)
	shellLog(n.sh.child.Dir, "SetSession %v -> %d ok=%v", id, v, ok)
	n.sh.mu.Lock()
	n.sh.session = v
	n.sh.mu.Unlock()
}

// sessionID reads the id the page sent: a JSON number or a numeric string. ok=false (and 0) for anything else.
func sessionID(v any) (int64, bool) {
	switch x := v.(type) {
	case float64:
		return int64(x), x == float64(int64(x))
	case int64:
		return x, true
	case int:
		return int64(x), true
	case string:
		n, err := strconv.ParseInt(strings.TrimSpace(x), 10, 64)
		return n, err == nil
	}
	return 0, false
}

// TextFocus: the page reports whether a text field has focus; Cmd-Z then belongs to the field, not to the session.
func (n *Shell) TextFocus(on bool) { n.sh.mu.Lock(); n.sh.textFoc = on; n.sh.mu.Unlock() }

// RemoveData (Settings > Remove SYNC+ data...): stops the service and deletes ONLY the contents of the SYNC+ data folder. -> the names it removed.
func (n *Shell) RemoveData() map[string]any {
	removed, err := n.sh.RemoveData()
	out := map[string]any{"removed": removed, "dir": n.sh.child.Dir}
	if err != nil {
		out["error"] = err.Error()
	}
	return out
}

// Quit quits SYNC+ (the private service is stopped at shutdown).
func (n *Shell) Quit() { runtime.Quit(n.ctx) }

func (n *Shell) menuAdd(folder bool) {
	if folder {
		if p, _ := runtime.OpenDirectoryDialog(n.ctx, runtime.OpenDialogOptions{Title: "Add a folder of video and sound files"}); p != "" {
			n.sh.Queue(p)
		}
		return
	}
	if ps, _ := runtime.OpenMultipleFilesDialog(n.ctx, runtime.OpenDialogOptions{Title: "Add video and sound files"}); len(ps) > 0 {
		n.sh.Queue(ps...)
	}
}

// undoKey: Cmd-Z / Shift-Cmd-Z. A focused text field gets the browser's own undo; otherwise the page gets the session Undo.
func (n *Shell) undoKey(redo bool) {
	n.sh.mu.Lock()
	foc := n.sh.textFoc
	n.sh.mu.Unlock()
	if foc {
		cmd := "undo"
		if redo {
			cmd = "redo"
		}
		runtime.WindowExecJS(n.ctx, "document.execCommand('"+cmd+"')")
		return
	}
	ev := "sync:undo"
	if redo {
		ev = "sync:redo"
	}
	runtime.EventsEmit(n.ctx, ev)
}

func (n *Shell) menuEvent(id string) {
	runtime.EventsEmit(n.ctx, "sync:menu", map[string]any{"id": id})
}

func main() {
	child := NewChild()
	shellLog(child.Dir, "start %s", buildStamp)
	keepCrashLog(child.Dir) // a Go fatal error prints to stderr, which is nowhere when Finder starts the app: keep it in <data folder>/logs/crash.log
	sh := NewSvc(child)
	if len(os.Args) > 1 && os.Args[1] == "--selftest" { // no window: start the private service, prove its identity, stop it
		err := sh.EnsureService(30 * time.Second)
		fmt.Printf("{\"ok\":%v,\"port\":%d}\n", err == nil, child.Port)
		child.Stop()
		if err != nil {
			fmt.Println(err)
			os.Exit(1)
		}
		return
	}
	nat := &Shell{sh: sh}
	var ctx context.Context
	early := []string{}
	onOpen := func(p string) { // Finder events can arrive before the window exists: they are held and sent once it is up
		if ctx == nil {
			early = append(early, p)
			return
		}
		sh.Queue(p)
	}
	early = append(early, pathsFromArgs(os.Args[1:])...)

	fileMenu := menu.NewMenu()
	fileMenu.AddText("Add Files…", keys.CmdOrCtrl("o"), func(_ *menu.CallbackData) { nat.menuAdd(false) })
	fileMenu.AddText("Add Folder…", keys.Combo("o", keys.CmdOrCtrlKey, keys.ShiftKey), func(_ *menu.CallbackData) { nat.menuAdd(true) })
	fileMenu.AddSeparator()
	fileMenu.AddText("New Session", keys.CmdOrCtrl("n"), func(_ *menu.CallbackData) { nat.menuEvent("new-session") })
	fileMenu.AddText("Export…", keys.CmdOrCtrl("e"), func(_ *menu.CallbackData) { nat.menuEvent("export") })
	editMenu := menu.NewMenu()
	editMenu.AddText("Undo", keys.CmdOrCtrl("z"), func(_ *menu.CallbackData) { nat.undoKey(false) })
	editMenu.AddText("Redo", keys.Combo("z", keys.CmdOrCtrlKey, keys.ShiftKey), func(_ *menu.CallbackData) { nat.undoKey(true) })
	editMenu.AddSeparator()
	for _, it := range []struct{ t, k, js string }{{"Cut", "x", "cut"}, {"Copy", "c", "copy"}, {"Paste", "v", "paste"}, {"Select All", "a", "selectAll"}} {
		js := it.js
		editMenu.AddText(it.t, keys.CmdOrCtrl(it.k), func(_ *menu.CallbackData) { runtime.WindowExecJS(nat.ctx, "document.execCommand('"+js+"')") })
	}
	trackMenu := menu.NewMenu()
	trackMenu.AddText("Add Camera Track", nil, func(_ *menu.CallbackData) { nat.menuEvent("add-camera-track") })
	trackMenu.AddText("Add Sound Track", nil, func(_ *menu.CallbackData) { nat.menuEvent("add-sound-track") })
	trackMenu.AddText("Remove Track", nil, func(_ *menu.CallbackData) { nat.menuEvent("remove-track") })
	appMenu := menu.NewMenu()
	appMenu.Append(aboutmenu.AppSubmenu("2T5 SYNC+", func() context.Context { return nat.ctx }, func() { nat.menuEvent("about") })) // About opens the page's card (sync:menu {id:"about"}), not the plain macOS panel
	appMenu.Append(menu.SubMenu("File", fileMenu))
	appMenu.Append(menu.SubMenu("Edit", editMenu))
	appMenu.Append(menu.SubMenu("Track", trackMenu))
	appMenu.Append(menu.WindowMenu())

	opts := &options.App{
		Title:     "2T5 SYNC+",
		Width:     1440,
		Height:    900,
		MinWidth:  960,
		MinHeight: 600,
		Menu:      appMenu,
		AssetServer: &assetserver.Options{
			Handler: sh.Handler(),
		},
		DragAndDrop: &options.DragAndDrop{EnableFileDrop: true},
		Bind:        []interface{}{nat},
		SingleInstanceLock: &options.SingleInstanceLock{
			UniqueId: "com.2t5.sync-plus",
			OnSecondInstanceLaunch: func(d options.SecondInstanceData) { // a second launch hands its paths to the running window
				if ps := pathsFromArgs(d.Args); len(ps) > 0 {
					sh.Queue(ps...)
				}
				if ctx != nil {
					runtime.WindowUnminimise(ctx)
					runtime.WindowShow(ctx)
				}
			},
		},
		OnStartup: func(c context.Context) {
			ctx = c
			nat.ctx = c
			sh.notify = func(ev string, data any) { runtime.EventsEmit(c, ev, data) }
			// the native drag hook: the pointer and the dragged file URLs reach the page WHILE the drag is over the window (sync:dragover / sync:dragleave); the drop path below is unchanged
			hook := dragfacts.NewHook(func(ev string, d any) { runtime.EventsEmit(c, ev, d) })
			dq := newDragQueue(hook, func(x, y int, paths []string) { sh.Dropped(x, y, paths) }) // the AppKit callback only queues (see dragqueue.go)
			draghook.Install(dq.Native)
			runtime.OnFileDrop(c, dq.Dropped)
			go func() {
				if err := sh.EnsureService(30 * time.Second); err != nil {
					runtime.EventsEmit(c, "sync:error", map[string]any{"error": err.Error()})
				}
				if len(early) > 0 {
					sh.Queue(early...)
					early = nil
				}
			}()
		},
		OnShutdown: func(_ context.Context) { shellLog(child.Dir, "shutdown (the window closed or Quit)"); child.Stop() },
		Mac: &mac.Options{
			TitleBar:   mac.TitleBarDefault(),
			About:      &mac.AboutInfo{Title: "2T5 SYNC+", Message: "Syncs sound to picture from files where they are. Reads your files, never changes them; part of 2T5 DIT+."},
			Appearance: mac.DefaultAppearance,
			OnFileOpen: onOpen,
		},
	}
	// the window reopens where it was (size, position, display, maximised / full screen), set while it is still hidden. Own folder: "Remove data" (RemoveData) empties "2T5 SYNC+" and must not decide this.
	winstate.Attach(opts, winstate.New("2T5 SYNC+ Window", winstate.Size{W: 960, H: 600}, winstate.Cocoa{}))
	err := wails.Run(opts)
	if err != nil {
		child.Stop()
		fmt.Fprintln(os.Stderr, "2T5 SYNC+:", err)
		os.Exit(1)
	}
}

// RemoveData stops the service and deletes ONLY the contents of the SYNC+ data folder. The folder must be absolute, not "/" or HOME, and named "2T5 SYNC+"
// (or come from SYNCPLUS_DIR, the test override). Symlinks inside are removed as links, never followed.
func (s *Svc) RemoveData() ([]string, error) {
	dir := s.child.Dir
	home := os.Getenv("HOME")
	clean := filepath.Clean(dir)
	if !filepath.IsAbs(clean) || clean == "/" || clean == home || filepath.Dir(clean) == clean {
		return nil, fmt.Errorf("refusing to remove %q", dir)
	}
	if os.Getenv("SYNCPLUS_DIR") == "" && filepath.Base(clean) != "2T5 SYNC+" {
		return nil, fmt.Errorf("refusing to remove %q: not the SYNC+ folder", dir)
	}
	if os.Getenv("SYNCPLUS_DIR") != "" && !hasDataMarker(clean) {
		return nil, fmt.Errorf("refusing to remove %q: the folder given by SYNCPLUS_DIR does not carry the marker this app writes into its own folder", dir)
	}
	s.child.Stop()
	ents, err := os.ReadDir(clean)
	if err != nil {
		return nil, err
	}
	var removed []string
	for _, e := range ents {
		if err := os.RemoveAll(filepath.Join(clean, e.Name())); err != nil {
			return removed, err
		}
		removed = append(removed, e.Name())
	}
	return removed, nil
}
