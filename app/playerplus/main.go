// 2T5 Player+ (Wails v2), the STANDALONE app: one window, one playlist. Borrowed from app/player (the embedded "DIT+ Player"). It carries its own runtime and starts its own
// private service (shared child package app/sa); it never looks for 2T5 DIT+, never reads ~/.2t5-dit, never calls launchctl, never opens DIT+.
package main

import (
	"context"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"time"

	"2t5-dit-app/sa"
	"2t5-dit-app/aboutmenu"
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

const firstLaunchWait = 90 * time.Second // the first start of a freshly downloaded app can be slow (macOS checks every file once); a child that is still loading is not killed before this

// newChild: the Player+ service. Exports go to ~/Movies/2T5 Player+ (outside the data folder, so "Remove data" never touches them).
func newChild() *sa.Child {
	sp := sa.Player
	sp.Extra = []string{"DIT_PLAYER_EXPORT_DEFAULT=" + filepath.Join("~", "Movies", "2T5 Player+")}
	return sa.NewChild(sp, "PLAYERPLUS_RUNTIME")
}

// Shell is the object the page may call (window.go.main.Shell). Only what a page cannot do itself: native dialogs, Finder, quit.
// Paths the user picks in a dialog are GRANTED to the page for one use: the shell's proxy lets the page send exactly those to the service (open / sound) and nothing else.
type Shell struct {
	ctx context.Context
	sh  *Svc
}

// PickFolder asks for a folder (export folder). "" = cancelled. (Not granted: it is a destination, never read as media.)
func (n *Shell) PickFolder(defaultDir string) string {
	if st, err := os.Stat(defaultDir); err != nil || !st.IsDir() {
		defaultDir = ""
	}
	p, _ := runtime.OpenDirectoryDialog(n.ctx, runtime.OpenDialogOptions{Title: "Choose a folder", DefaultDirectory: defaultDir, CanCreateDirectories: true})
	if p != "" {
		n.sh.Grant(p) // the page may hand exactly this folder to the service once (export folder / out_dir)
	}
	return p
}

// PickFiles: the Open dialog. Returns the chosen paths (the page then POSTs them to /api/standalone/open). [] = cancelled.
func (n *Shell) PickFiles() []string {
	ps, _ := runtime.OpenMultipleFilesDialog(n.ctx, runtime.OpenDialogOptions{Title: "Open video or RAW files"})
	n.sh.Grant(ps...)
	return append([]string{}, ps...)
}

// PickOpenFolder: choose a folder of clips; the path is returned and granted. "" = cancelled.
func (n *Shell) PickOpenFolder() string {
	p, _ := runtime.OpenDirectoryDialog(n.ctx, runtime.OpenDialogOptions{Title: "Open a folder of clips"})
	if p != "" {
		n.sh.Grant(p)
	}
	return p
}

// PickSounds: choose sound files; returns the paths (the page POSTs each to /api/standalone/{id}/sound).
func (n *Shell) PickSounds() []string {
	ps, _ := runtime.OpenMultipleFilesDialog(n.ctx, runtime.OpenDialogOptions{Title: "Choose sound files", Filters: []runtime.FileFilter{{DisplayName: "Audio", Pattern: "*.wav;*.bwf;*.aif;*.aiff;*.mp3;*.m4a;*.flac;*.caf"}}})
	n.sh.Grant(ps...)
	return append([]string{}, ps...)
}

// PickLutFolder: choose the folder of .cube files (set as `lut_library_dir` through /settings). "" = cancelled.
func (n *Shell) PickLutFolder() string {
	p, _ := runtime.OpenDirectoryDialog(n.ctx, runtime.OpenDialogOptions{Title: "Choose your LUT folder"})
	if p != "" {
		n.sh.Grant(p)
	}
	return p
}

// Reveal shows a file in Finder: only an absolute path that exists and that the user chose or opened (or that lies inside one), and `--` ends the options of `open`.
func (n *Shell) Reveal(path string) {
	if !n.sh.CanReveal(path) {
		return
	}
	if os.Getenv("DIT_NO_GUI_OPEN") != "" { // tests/sandboxes: never pop Finder on his screen (2026-11-08)
		return
	}
	a := revealArgv(path)
	_ = exec.Command(a[0], a[1:]...).Start()
}

// OpenURL opens an https page in the default browser: the Player's "get the decoder" links do nothing in a webview otherwise. Only a parsed https address with a host.
func (n *Shell) OpenURL(u string) map[string]any {
	a, ok := openURLArgv(u)
	if !ok {
		return map[string]any{"ok": false, "error": "this address is not allowed"}
	}
	if os.Getenv("DIT_NO_GUI_OPEN") != "" { // tests/sandboxes: never open a browser on his screen (2026-11-08)
		return map[string]any{"ok": true, "skipped": "DIT_NO_GUI_OPEN"}
	}
	_ = exec.Command(a[0], a[1:]...).Start()
	return map[string]any{"ok": true, "action": "external"}
}

// Quit quits Player+. The private service is stopped at shutdown.
func (n *Shell) Quit() { runtime.Quit(n.ctx) }

// menuOpen is File > Open: the shell itself queues the chosen files (no page involved).
func (n *Shell) menuOpen(folder bool) {
	if folder {
		if p, _ := runtime.OpenDirectoryDialog(n.ctx, runtime.OpenDialogOptions{Title: "Open a folder of clips"}); p != "" {
			n.sh.Queue(p)
		}
		return
	}
	if ps, _ := runtime.OpenMultipleFilesDialog(n.ctx, runtime.OpenDialogOptions{Title: "Open video or RAW files"}); len(ps) > 0 {
		n.sh.Queue(ps...)
	}
}

func main() {
	child := newChild()
	sh := NewSvc(child)
	if len(os.Args) > 1 && os.Args[1] == "--selftest" { // before any window code: starts the real service through the real shell code, serves the UI, plays a demo clip, headless
		os.Exit(selfTest(child, sh))
	}
	if len(os.Args) > 1 && os.Args[1] == "--selftest-ui" { // the same, but serves the window's page on a loopback port for scripts/standalone-ui-check.py (a headless browser check)
		os.Exit(uiMode(child, sh))
	}
	nat := &Shell{sh: sh}
	var ctx context.Context
	early := []string{}
	// Finder events can arrive before the window exists: they are held and sent once it is up.
	onOpen := func(p string) {
		if ctx == nil {
			early = append(early, p)
			return
		}
		sh.Queue(p)
	}
	// command-line paths (dev, `open -a ... --args file`)
	for _, a := range os.Args[1:] {
		if len(a) > 0 && a[0] == '/' {
			early = append(early, a)
		}
	}
	fileMenu := menu.NewMenu()
	fileMenu.AddText("Open…", keys.CmdOrCtrl("o"), func(_ *menu.CallbackData) { nat.menuOpen(false) })
	fileMenu.AddText("Open Folder…", keys.Combo("o", keys.CmdOrCtrlKey, keys.ShiftKey), func(_ *menu.CallbackData) { nat.menuOpen(true) })
	appMenu := menu.NewMenu()
	appMenu.Append(aboutmenu.AppSubmenu("2T5 Player+", func() context.Context { return nat.ctx }, func() { runtime.EventsEmit(nat.ctx, "standalone:about") })) // About opens the page's card
	appMenu.Append(menu.SubMenu("File", fileMenu))
	appMenu.Append(menu.EditMenu())
	appMenu.Append(menu.WindowMenu())
	opts := &options.App{
		Title:     "2T5 Player+",
		Width:     1280,
		Height:    800,
		MinWidth:  720,
		MinHeight: 480,
		Menu:      appMenu,
		AssetServer: &assetserver.Options{
			Handler: sh.Handler(),
		},
		DragAndDrop: &options.DragAndDrop{EnableFileDrop: true},
		Bind:        []interface{}{nat},
		SingleInstanceLock: &options.SingleInstanceLock{
			UniqueId: "com.2t5.player-plus",
			OnSecondInstanceLaunch: func(d options.SecondInstanceData) { // a second launch hands its paths to the running window
				for _, a := range d.Args {
					if len(a) > 0 && a[0] == '/' {
						sh.Queue(a)
					}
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
			sh.notify = func(ev string) { runtime.EventsEmit(c, ev) }
			runtime.OnFileDrop(c, func(x, y int, paths []string) { sh.Dropped(paths) })
			go func() {
				if len(early) > 0 {
					sh.Queue(early...)
					early = nil
				} else {
					_ = sh.EnsureService(firstLaunchWait)
				}
			}()
		},
		OnShutdown: func(_ context.Context) { child.Stop() }, // closing the window quits the app and ends the service: nothing keeps running
		Mac: &mac.Options{
			TitleBar:   mac.TitleBarDefault(),
			About:      &mac.AboutInfo{Title: "2T5 Player+", Message: "Plays video and RAW files. Reads only.\n2t5.co"},
			Appearance: mac.DefaultAppearance,
			OnFileOpen: onOpen,
		},
	}
	// the window reopens where it was (size, position, display, maximised / full screen), set while it is still hidden.
	winstate.Attach(opts, winstate.New("2T5 Player+ Window", winstate.Size{W: 720, H: 480}, winstate.Cocoa{}))
	err := wails.Run(opts)
	if err != nil {
		child.Stop()
		fmt.Fprintln(os.Stderr, "2T5 Player+:", err)
		os.Exit(1)
	}
}
