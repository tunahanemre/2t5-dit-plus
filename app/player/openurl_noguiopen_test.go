package main

import "testing"

// With DIT_NO_GUI_OPEN set the Player must never launch /usr/bin/open (a browser window on his screen), same as Reveal.
func TestOpenURLHonorsNoGuiOpen(t *testing.T) {
	t.Setenv("DIT_NO_GUI_OPEN", "1")
	n := &Shell{}
	r := n.OpenURL("https://example.invalid/decoder")
	if r["ok"] != true || r["skipped"] != "DIT_NO_GUI_OPEN" {
		t.Fatalf("OpenURL must skip the launch under DIT_NO_GUI_OPEN, got %v", r)
	}
	if bad := n.OpenURL("http://example.invalid/x"); bad["ok"] != false {
		t.Fatalf("a non-https address must still be refused, got %v", bad)
	}
}
