package main

import (
	"os"
	"path/filepath"
	"testing"
)

func TestFolderFactAndTargets(t *testing.T) {
	d := filepath.Join(t.TempDir(), "CARD_A")
	os.MkdirAll(d, 0o755)
	os.WriteFile(filepath.Join(d, "a.mov"), []byte("x"), 0o644)
	os.WriteFile(filepath.Join(d, "s.wav"), []byte("x"), 0o644)
	f := folderFact([]string{d})
	if f == nil || f["name"] != "CARD_A" || f["nVideo"] != 1 || f["nSound"] != 1 {
		t.Fatalf("%v", f)
	}
	if folderFact([]string{d, d}) != nil || folderFact([]string{filepath.Join(d, "a.mov")}) != nil {
		t.Fatal("only ONE folder has a fact")
	}
	if v, ok := validTarget("none"); !ok || v != "none" {
		t.Fatal("none is a valid target (cancel)")
	}
	v, ok := validTarget(map[string]any{"track_id": "new-video", "after_track": "video|Camera 1"})
	m, _ := v.(map[string]any)
	if !ok || m["after_track"] != "video|Camera 1" {
		t.Fatalf("%v", v)
	}
	if v, _ := validTarget(map[string]any{"track_id": "video|A", "after_track": "x\ny"}); v.(map[string]any)["after_track"] != nil {
		t.Fatal("a bad after_track is dropped")
	}
}
