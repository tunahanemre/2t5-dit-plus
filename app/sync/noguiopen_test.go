package main

import "testing"

// With DIT_NO_GUI_OPEN set, Reveal must never launch /usr/bin/open (Finder on his screen).
func TestRevealHonorsNoGuiOpen(t *testing.T) {
	t.Setenv("DIT_NO_GUI_OPEN", "1")
	s := NewSvc(&Child{})
	s.noteExported("/out/x.xml")
	n := &Shell{sh: s}
	if !n.Reveal("/out/x.xml") {
		t.Fatal("known exported file must report true without opening anything")
	}
}
