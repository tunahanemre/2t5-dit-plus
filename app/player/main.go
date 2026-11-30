// 2T5 DIT+ Player (Wails v2): one window, one playlist. See shell.go and docs/standalone-player.md.
package main

import (
	"context"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"time"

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

func env(k, d string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return d
}

func appSupport() string {
	if v := os.Getenv("DIT_STANDALONE_DIR"); v != "" {
		return v
	}
	return filepath.Join(os.Getenv("HOME"), "Library", "Application Support", "2T5 DIT+")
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

// OpenURL (REPORT-LINKS) opens an https page in the default browser: the Player's "get the decoder" links do nothing in a webview otherwise. Only a parsed https address with a host.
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

// Quit quits the Player. The background service is left as it was.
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
	label := env("DIT_APP_LABEL", "com.2t5.dit-server")
	port := ResolvePort(label)                       // the mini's DIT+ is on 2561: read this Mac's own server plist instead of assuming 2560
	sh := NewShell(port, label, os.Getenv("DIT_APP_NO_LAUNCHD") == "1", filepath.Join(appSupport(), "standalone.token"))
	if len(os.Args) > 1 && os.Args[1] == "--selftest" { // no window: attach logic only
		err := sh.EnsureService(20 * time.Second)
		fmt.Printf("{\"ok\":%v,\"port\":%q}\n", err == nil, port)
		if err != nil {
			fmt.Println(err)
			os.Exit(1)
		}
		return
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
	appMenu.Append(menu.AppMenu())
	appMenu.Append(menu.SubMenu("File", fileMenu))
	appMenu.Append(menu.EditMenu())
	appMenu.Append(menu.WindowMenu())
	opts := &options.App{
		Title:     "2T5 DIT+ Player",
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
					_ = sh.EnsureService(20 * time.Second)
				}
			}()
		},
		Mac: &mac.Options{
			TitleBar:   mac.TitleBarDefault(),
			About:      &mac.AboutInfo{Title: "2T5 DIT+ Player", Message: "Plays video and RAW files from Finder. Reads only; part of 2T5 DIT+.\n2t5.co"},
			Appearance: mac.DefaultAppearance,
			OnFileOpen: onOpen,
		},
	}
	// the window reopens where it was (size, position, display, maximised / full screen), set while it is still hidden.
	winstate.Attach(opts, winstate.New("2T5 DIT+ Player", winstate.Size{W: 720, H: 480}, winstate.Cocoa{}))
	err := wails.Run(opts)
	if err != nil {
		fmt.Fprintln(os.Stderr, "2T5 DIT+ Player:", err)
		os.Exit(1)
	}
}
