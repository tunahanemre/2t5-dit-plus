package main

import (
	"os"
	"path/filepath"
	"testing"
)

// ConfirmDrop: a Google Drive folder is held in the SHELL; the page answers; "Read anyway" re-sends the same paths with the confirmation, "Cancel" drops them.
func TestConfirmDropResendsHeldPathsAfterTheDriveWarning(t *testing.T) {
	r := newRig(t)
	p := "/Users/x/Library/CloudStorage/GoogleDriveACCOUNT/My Drive/clips"
	id := r.svc.Dropped(1, 1, []string{p})
	if _, err := r.svc.PlaceDrop(id, "new-video"); err != nil {
		t.Fatal(err)
	}
	r.mu.Lock()
	n := len(r.posts)
	last := r.evData[len(r.evData)-1].(map[string]any)
	ev := r.events[len(r.events)-1]
	r.mu.Unlock()
	hold, _ := last["holdId"].(string)
	if ev != "sync:confirm" || hold == "" || last["needs_confirm"] != "drive_mirror" || n != 1 {
		t.Fatalf("expected a held add: event %q data %v posts %d", ev, last, n)
	}
	if _, has := last["paths"]; has {
		t.Fatal("the held paths must never be given to the page")
	}
	out, err := r.svc.ConfirmDrop(hold, true)
	if err != nil || out["batch"] != "b1" {
		t.Fatalf("confirm: %v %v", out, err)
	}
	post := r.lastPost(t)
	if post["confirm_drive_mirror"] != true || post["target"] != "new-video" || post["paths"].([]any)[0] != p {
		t.Fatalf("re-sent add is wrong: %v", post)
	}
	if _, err := r.svc.ConfirmDrop(hold, true); err == nil {
		t.Fatal("a hold can be answered only once")
	}
	// Cancel: nothing is sent
	id2 := r.svc.Dropped(1, 1, []string{p})
	_, _ = r.svc.PlaceDrop(id2, "auto")
	r.mu.Lock()
	hold2, _ := r.evData[len(r.evData)-1].(map[string]any)["holdId"].(string)
	before := len(r.posts)
	r.mu.Unlock()
	if out, err := r.svc.ConfirmDrop(hold2, false); err != nil || out["cancelled"] != true {
		t.Fatalf("cancel: %v %v", out, err)
	}
	r.mu.Lock()
	after := len(r.posts)
	r.mu.Unlock()
	if after != before {
		t.Fatal("Cancel must send nothing")
	}
	if _, err := r.svc.ConfirmDrop("nope", true); err == nil {
		t.Fatal("an unknown hold id is refused")
	}
}

func TestOpenDitPlusOpensOnlyTheDitPlusApp(t *testing.T) {
	app := filepath.Join(t.TempDir(), "2T5 DIT+.app")
	os.MkdirAll(app, 0o755)
	t.Setenv("SYNCPLUS_DITPLUS_APP", app)
	var got [][]string
	old := runOpen
	runOpen = func(args ...string) error { got = append(got, args); return nil }
	defer func() { runOpen = old }()
	sh := &Shell{}
	t.Setenv("DIT_NO_GUI_OPEN", "1") // sandbox guard: nothing opens
	if out := sh.OpenDitPlus(); out["ok"] != true || out["skipped"] == nil || len(got) != 0 {
		t.Fatalf("with DIT_NO_GUI_OPEN nothing may be opened: %v %v", out, got)
	}
	t.Setenv("DIT_NO_GUI_OPEN", "")
	out := sh.OpenDitPlus()
	if out["ok"] != true || len(got) != 1 || len(got[0]) != 1 || got[0][0] != app {
		t.Fatalf("it must open exactly the DIT+ app: %v %v", out, got)
	}
	t.Setenv("SYNCPLUS_DITPLUS_APP", filepath.Join(t.TempDir(), "missing.app"))
	t.Setenv("HOME", t.TempDir())
	if out := sh.OpenDitPlus(); out["ok"] != false || out["error"] == nil {
		t.Fatalf("a missing app is a plain error: %v", out)
	}
}
