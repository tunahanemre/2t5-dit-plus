package main

import "testing"

// With DIT_NO_GUI_OPEN set, OpenReport, Reveal and OpenURL must never launch /usr/bin/open, even when the app is NOT in the no-launchd test mode.
// They go through App.opener, which returns early and only records the call; a.opened holds what would have been opened.
func TestShellNeverOpensWhenNoGUIOpenIsSet(t *testing.T) {
	t.Setenv("DIT_NO_GUI_OPEN", "1")
	a, _ := linkFixture(t)
	a.noLaunc = false // the guard must come from the environment alone
	if r := (&Shell{a}).OpenReport(1); !r.OK || len(a.opened) != 1 {
		t.Fatalf("OpenReport: %+v %v", r, a.opened)
	}
	if r := (&Shell{a}).OpenURL("https://example.com/x"); !r.OK || len(a.opened) != 2 {
		t.Fatalf("OpenURL: %+v %v", r, a.opened)
	}
	saved := (&Shell{a}).OpenReport(2)
	if rv := (&Shell{a}).Reveal(saved.Path); !rv.OK || a.opened[len(a.opened)-1][0] != "-R" {
		t.Fatalf("Reveal: %+v %v", rv, a.opened)
	}
}
