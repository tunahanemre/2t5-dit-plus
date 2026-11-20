// Command app is the native macOS window for the 2T5 DIT+ server (Wails v2, same approach as 2T5 DECK+: Go shell + webview).
// The window shows the DIT page served by the local server; the launchd job stays the server. See app.go.
package main

import (
	"context"
	_ "embed"
	"encoding/json"
	"fmt"
	"os"
	"time"

	"2t5-dit-app/aboutmenu"
	"2t5-dit-app/dragfacts"
	"2t5-dit-app/draghook"
	"2t5-dit-app/winstate"
	"github.com/wailsapp/wails/v2"
	"github.com/wailsapp/wails/v2/pkg/menu"
	"github.com/wailsapp/wails/v2/pkg/options"
	"github.com/wailsapp/wails/v2/pkg/options/assetserver"
	"github.com/wailsapp/wails/v2/pkg/options/mac"
	wruntime "github.com/wailsapp/wails/v2/pkg/runtime"
)

var buildStamp = "dev"

// icon is the 2T5 mark on the app tile (same art as launcher/.../AppIcon.icns), shown in the native About panel.
//
//go:embed icon.png
var icon []byte

func env(k, d string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return d
}

func main() {
	label := env("DIT_APP_LABEL", "com.2t5.dit-server")
	port := ResolvePort(label) // this Mac's own server plist: the mini is on 2561, the MacBook on 2560 (the app assumed 2560 before 2026-11-10)
	a := NewApp(port, label, os.Getenv("DIT_APP_NO_LAUNCHD") == "1")
	if len(os.Args) > 1 && os.Args[1] == "--selftest" { // no window: attach / start / error logic only (used by the tests and the build script)
		os.Exit(selftest(a))
	}
	if len(os.Args) > 1 && os.Args[1] == "--native-probe" { // test build only (-tags nativeprobe): the real window path, hidden, against a TEST server
		if code, ok := runProbe(a); ok {
			os.Exit(code)
		}
	}
	appMenu := menu.NewMenu()
	appMenu.Append(aboutmenu.AppSubmenu("2T5 DIT+", a.getCtx, func() {
		if c := a.getCtx(); c != nil {
			wruntime.EventsEmit(c, "dit:about") // the page opens the same About card as Sync+ and Player+
		}
	}))
	appMenu.Append(menu.EditMenu())
	appMenu.Append(menu.WindowMenu())
	opts := &options.App{
		Menu:      appMenu,
		Title:     "2T5 DIT+",
		Width:     1280,
		Height:    860,
		MinWidth:  900,
		MinHeight: 600,
		AssetServer: &assetserver.Options{
			Handler: a.Handler(),
		},
		// ONE window: a second launch (Dock click while it runs, `open` again) brings the existing window to the front instead of starting another app or server.
		SingleInstanceLock: &options.SingleInstanceLock{
			UniqueId: "com.2t5.dit-app." + port,
			OnSecondInstanceLaunch: func(options.SecondInstanceData) {
				if c := a.getCtx(); c != nil {
					wruntime.WindowUnminimise(c)
					wruntime.Show(c)
				}
			},
		},
		OnStartup: func(ctx context.Context) {
			a.setCtx(ctx)
			a.startup()
			hook := dragfacts.NewHook(func(ev string, d any) { wruntime.EventsEmit(ctx, ev, d) }) // the native drag hook: sync:dragover / sync:dragleave while a Finder drag is over the window
			draghook.Install(func(kind string, x, y int, paths []string) { hook.Handle(kind, x, y, paths) })
		},
		Bind:      []interface{}{&Shell{a: a}}, // REPORT-LINKS: window.go.main.Shell.{OpenURL,OpenReport,Reveal}
		Mac: &mac.Options{
			TitleBar:   mac.TitleBarDefault(),
			About:      &mac.AboutInfo{Title: "2T5 DIT+", Message: "On-set data offload, checked copies and reports.\n2t5.co", Icon: icon},
			Appearance: mac.DefaultAppearance,
		},
	}
	// the window reopens where it was (size, position, display, maximised / full screen), set while it is still hidden.
	winstate.Attach(opts, winstate.New("2T5 DIT+", winstate.Size{W: 900, H: 600}, winstate.Cocoa{}))
	err := wails.Run(opts)
	if err != nil {
		fmt.Fprintln(os.Stderr, "2T5 DIT+:", err)
		os.Exit(1)
	}
}

func selftest(a *App) int {
	err := a.EnsureServer(20 * time.Second)
	m, _ := a.Health()
	// "dit": the health answer carries the DIT+ marker ("ok" key); a foreign program on the port fails the probe (EnsureServer/Health return foreignErr).
	_, hasOK := m["ok"]
	out := map[string]any{"ok": err == nil, "port": a.port, "dit": hasOK && err == nil, "health": m}
	if err != nil {
		out["error"] = err.Error()
	}
	b, _ := json.Marshal(out)
	fmt.Println(string(b))
	if err != nil {
		return 1
	}
	return 0
}
