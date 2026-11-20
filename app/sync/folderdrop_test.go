package main

import (
	"reflect"
	"os"
	"path/filepath"
	"testing"
)

// / a dropped FOLDER carries {name, nVideo, nSound}; PlaceDrop "none" cancels; after_track reaches POST /api/sp/add.
func TestOneDroppedFolderCarriesItsFacts(t *testing.T) {
	r := newRig(t)
	dir := t.TempDir()
	f := filepath.Join(dir, "CARD_A")
	os.MkdirAll(filepath.Join(f, "sub"), 0o755)
	os.WriteFile(filepath.Join(f, "a.mov"), []byte("x"), 0o644)
	os.WriteFile(filepath.Join(f, "sub", "b.mp4"), []byte("x"), 0o644)
	os.WriteFile(filepath.Join(f, "s.wav"), []byte("x"), 0o644)
	os.WriteFile(filepath.Join(f, "._a.mov"), []byte("x"), 0o644) // a resource fork: not counted
	os.WriteFile(filepath.Join(f, "notes.txt"), []byte("x"), 0o644)
	r.svc.Dropped(10, 20, []string{f})
	r.mu.Lock()
	ev := r.evData[0].(map[string]any)
	r.mu.Unlock()
	fo, ok := ev["folder"].(map[string]any)
	if !ok || fo["name"] != "CARD_A" || fo["nVideo"] != 2 || fo["nSound"] != 1 {
		t.Fatalf("folder fact %v", ev)
	}
	r.svc.Dropped(1, 1, []string{f, filepath.Join(dir, "a.mov")}) // two things dropped: no folder fact
	r.mu.Lock()
	ev2 := r.evData[1].(map[string]any)
	r.mu.Unlock()
	if _, has := ev2["folder"]; has {
		t.Fatalf("two paths are not one folder: %v", ev2)
	}
	r.svc.DragOver(5, 6, []string{f})
	r.svc.DragEnd()
	r.mu.Lock()
	defer r.mu.Unlock()
	if r.events[2] != "sync:dragover" || r.events[3] != "sync:dragend" {
		t.Fatalf("events %v", r.events)
	}
	if d := r.evData[2].(map[string]any); d["x"] != 5 || d["folder"].(map[string]any)["name"] != "CARD_A" {
		t.Fatalf("dragover %v", d)
	}
}

func TestPlaceDropNoneCancelsAndAfterTrackIsForwarded(t *testing.T) {
	r := newRig(t)
	dir := t.TempDir()
	f := filepath.Join(dir, "CARD_B")
	os.MkdirAll(f, 0o755)
	os.WriteFile(filepath.Join(f, "a.mov"), []byte("x"), 0o644)
	id := r.svc.Dropped(1, 1, []string{f})
	out, err := r.svc.PlaceDrop(id, "none")
	if err != nil || out["cancelled"] != true {
		t.Fatalf("none: %v %v", out, err)
	}
	r.mu.Lock()
	n := len(r.posts)
	r.mu.Unlock()
	if n != 0 {
		t.Fatal("a cancelled drop adds nothing")
	}
	if _, err := r.svc.PlaceDrop(id, "auto"); err == nil {
		t.Fatal("a cancelled drop id is gone")
	}
	id = r.svc.Dropped(1, 1, []string{f})
	if _, err := r.svc.PlaceDrop(id, map[string]any{"track_id": "new-video", "after_track": "video|Camera 1", "name": "ignored", "names": "x"}); err != nil {
		t.Fatal(err)
	}
	p := r.lastPost(t)
	tg, _ := p["target"].(map[string]any)
	if p["after_track"] != "video|Camera 1" || tg["track_id"] != "new-video" || tg["name"] != nil {
		t.Fatalf("post %v", p)
	}
	id = r.svc.Dropped(1, 1, []string{f})
	r.svc.PlaceDrop(id, map[string]any{"track_id": "new-video", "devices": []any{"B cam", "A cam", 7, "", "x\ny"}, "after_track": "video|Camera 1"})
	if p := r.lastPost(t); !reflect.DeepEqual(p["devices"], []any{"B cam", "A cam"}) { // the page's camera names, in order; anything that is not a clean name is dropped
		t.Fatalf("devices %v", p["devices"])
	}
	id = r.svc.Dropped(1, 1, []string{f})
	r.svc.PlaceDrop(id, map[string]any{"track_id": "new-sound", "pos": float64(2)})
	if p := r.lastPost(t); p["pos"] != float64(2) {
		t.Fatalf("pos %v", p)
	}
	id = r.svc.Dropped(1, 1, []string{f})
	r.svc.PlaceDrop(id, map[string]any{"track_id": "video|X", "after_track": "a\nb"}) // a bad after_track is dropped, never sent
	if p := r.lastPost(t); p["after_track"] != nil {
		t.Fatalf("bad after_track %v", p)
	}
}
