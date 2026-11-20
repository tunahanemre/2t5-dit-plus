package aboutmenu

import (
	"context"
	"testing"
)

func TestAboutItemFirstAndFiresTheCallback(t *testing.T) {
	n := 0
	it := AppSubmenu("2T5 Sync+", func() context.Context { return nil }, func() { n++ })
	if it.Label != "2T5 Sync+" || it.SubMenu == nil || len(it.SubMenu.Items) < 3 {
		t.Fatalf("%+v", it)
	}
	first := it.SubMenu.Items[0]
	if first.Label != "About 2T5 Sync+" || Labels("2T5 Sync+").Quit != "Quit 2T5 Sync+" {
		t.Fatalf("%q", first.Label)
	}
	first.Click(nil)
	if n != 1 {
		t.Fatal("About must call the page callback, not the plain panel")
	}
	for _, x := range it.SubMenu.Items { // Hide and Quit with no window yet: nothing happens, nothing crashes
		if x.Label == "Hide 2T5 Sync+" || x.Label == "Quit 2T5 Sync+" {
			x.Click(nil)
		}
	}
}
