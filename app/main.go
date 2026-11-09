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

	"github.com/wailsapp/wails/v2"
	"github.com/wailsapp/wails/v2/pkg/options"
	"github.com/wailsapp/wails/v2/pkg/options/assetserver"
	"github.com/wailsapp/wails/v2/pkg/options/mac"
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
	port := env("DIT_APP_PORT", "2560")
	a := NewApp(port, env("DIT_APP_LABEL", "com.2t5.dit-server"), os.Getenv("DIT_APP_NO_LAUNCHD") == "1")
	if len(os.Args) > 1 && os.Args[1] == "--selftest" { // no window: attach / start / error logic only (used by the tests and the build script)
		os.Exit(selftest(a))
	}
	err := wails.Run(&options.App{
		Title:     "2T5 DIT+",
		Width:     1280,
		Height:    860,
		MinWidth:  900,
		MinHeight: 600,
		AssetServer: &assetserver.Options{
			Handler: a.Handler(),
		},
		OnStartup: func(ctx context.Context) { a.setCtx(ctx); a.startup() },
		Bind:      []interface{}{&Shell{a: a}}, // REPORT-LINKS: window.go.main.Shell.{OpenURL,OpenReport,Reveal}
		Mac: &mac.Options{
			TitleBar:   mac.TitleBarDefault(),
			About:      &mac.AboutInfo{Title: "2T5 DIT+", Message: "by 2T5 Film\nOn-set data offload, checked copies and reports.\n2t5.co", Icon: icon},
			Appearance: mac.DefaultAppearance,
		},
	})
	if err != nil {
		fmt.Fprintln(os.Stderr, "2T5 DIT+:", err)
		os.Exit(1)
	}
}

func selftest(a *App) int {
	err := a.EnsureServer(20 * time.Second)
	m, _ := a.Health()
	out := map[string]any{"ok": err == nil, "port": a.port, "health": m}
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
