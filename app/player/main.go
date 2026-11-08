// 2T5 DIT+ Player (Wails v2): one window, one playlist. See shell.go and docs/standalone-player.md.
package main

import (
	"context"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"time"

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

// Native is the object the page may call (window.go.main.Native). Only what a page cannot do itself: native dialogs, Finder, quit.
type Native struct {
	ctx context.Context
	sh  *Shell
}

// PickFolder asks for a folder (export folder, LUT library). "" = cancelled.
func (n *Native) PickFolder(defaultDir string) string {
	if st, err := os.Stat(defaultDir); err != nil || !st.IsDir() {
		defaultDir = ""
	}
	p, _ := runtime.OpenDirectoryDialog(n.ctx, runtime.OpenDialogOptions{Title: "Choose a folder", DefaultDirectory: defaultDir, CanCreateDirectories: true})
	return p
}

// PickFiles opens video / RAW files (or folders through PickOpenFolder) into the playlist.
func (n *Native) PickFiles() int {
	ps, _ := runtime.OpenMultipleFilesDialog(n.ctx, runtime.OpenDialogOptions{Title: "Open video or RAW files"})
	if len(ps) > 0 {
		n.sh.Queue(ps...)
	}
	return len(ps)
}

// PickOpenFolder opens a folder of clips into the playlist.
func (n *Native) PickOpenFolder() bool {
	p, _ := runtime.OpenDirectoryDialog(n.ctx, runtime.OpenDialogOptions{Title: "Open a folder of clips"})
	if p != "" {
		n.sh.Queue(p)
	}
	return p != ""
}

// PickSounds attaches the chosen audio files to the clip `id`.
func (n *Native) PickSounds(id string) int {
	ps, _ := runtime.OpenMultipleFilesDialog(n.ctx, runtime.OpenDialogOptions{Title: "Choose sound files", Filters: []runtime.FileFilter{{DisplayName: "Audio", Pattern: "*.wav;*.bwf;*.aif;*.aiff;*.mp3;*.m4a;*.flac;*.caf"}}})
	k := 0
	for _, p := range ps {
		if err := n.sh.AttachSound(id, p); err == nil {
			k++
		}
	}
	return k
}

// Reveal shows a file in Finder.
func (n *Native) Reveal(path string) { _ = exec.Command("/usr/bin/open", "-R", path).Start() }

// Quit quits the Player. The background service is left as it was.
func (n *Native) Quit() { runtime.Quit(n.ctx) }

func main() {
	port := env("DIT_APP_PORT", "2560")
	sh := NewShell(port, env("DIT_APP_LABEL", "com.2t5.dit-server"), os.Getenv("DIT_APP_NO_LAUNCHD") == "1", filepath.Join(appSupport(), "standalone.token"))
	if len(os.Args) > 1 && os.Args[1] == "--selftest" { // no window: attach logic only
		err := sh.EnsureService(20 * time.Second)
		fmt.Printf("{\"ok\":%v,\"port\":%q}\n", err == nil, port)
		if err != nil {
			fmt.Println(err)
			os.Exit(1)
		}
		return
	}
	nat := &Native{sh: sh}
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
	fileMenu.AddText("Open…", keys.CmdOrCtrl("o"), func(_ *menu.CallbackData) { nat.PickFiles() })
	fileMenu.AddText("Open Folder…", keys.Combo("o", keys.CmdOrCtrlKey, keys.ShiftKey), func(_ *menu.CallbackData) { nat.PickOpenFolder() })
	appMenu := menu.NewMenu()
	appMenu.Append(menu.AppMenu())
	appMenu.Append(menu.SubMenu("File", fileMenu))
	appMenu.Append(menu.EditMenu())
	appMenu.Append(menu.WindowMenu())
	err := wails.Run(&options.App{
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
			About:      &mac.AboutInfo{Title: "2T5 DIT+ Player", Message: "Plays video and RAW files from Finder. Reads only; part of 2T5 DIT+."},
			Appearance: mac.DefaultAppearance,
			OnFileOpen: onOpen,
		},
	})
	if err != nil {
		fmt.Fprintln(os.Stderr, "2T5 DIT+ Player:", err)
		os.Exit(1)
	}
}
