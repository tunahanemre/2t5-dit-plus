// Package aboutmenu builds the first (application) menu of the three apps with an "About <app>" item that tells the PAGE to open the shared About card (ui/about.js) instead of the plain
// macOS panel. Wails' own AppMenu role cannot be edited, so the few items it holds are made here: About, Hide, Quit.
package aboutmenu

import (
	"context"

	"github.com/wailsapp/wails/v2/pkg/menu"
	"github.com/wailsapp/wails/v2/pkg/menu/keys"
	"github.com/wailsapp/wails/v2/pkg/runtime"
)

// Items is the menu's wiring, kept apart from Wails so a test can read the labels and fire the About callback.
type Items struct {
	Label string // "About 2T5 Sync+"
	Hide  string // "Hide 2T5 Sync+"
	Quit  string // "Quit 2T5 Sync+"
}

func labels(app string) Items { return Items{"About " + app, "Hide " + app, "Quit " + app} }

// AppSubmenu is the application menu: About (calls onAbout), Hide, Quit. ctx returns the running window's context (nil before startup: Hide and Quit then do nothing).
func AppSubmenu(app string, ctx func() context.Context, onAbout func()) *menu.MenuItem {
	l := labels(app)
	m := menu.NewMenu()
	m.AddText(l.Label, nil, func(_ *menu.CallbackData) { onAbout() })
	m.AddSeparator()
	m.AddText(l.Hide, keys.CmdOrCtrl("h"), func(_ *menu.CallbackData) {
		if c := ctx(); c != nil {
			runtime.Hide(c)
		}
	})
	m.AddSeparator()
	m.AddText(l.Quit, keys.CmdOrCtrl("q"), func(_ *menu.CallbackData) {
		if c := ctx(); c != nil {
			runtime.Quit(c)
		}
	})
	return menu.SubMenu(app, m)
}

// Labels exposes the item names (tests).
func Labels(app string) Items { return labels(app) }
