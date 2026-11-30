package main

import (
	"os"
	"path/filepath"
	"testing"
)

// A data folder named by the SYNCPLUS_DIR override is emptied only when it carries the marker the app writes into its own folder.
func TestRemoveDataInAnOverrideFolderNeedsTheMarker(t *testing.T) {
	dir := filepath.Join(t.TempDir(), "any-name")
	os.MkdirAll(dir, 0o700)
	keep := filepath.Join(dir, "precious.txt")
	os.WriteFile(keep, []byte("x"), 0o600)
	t.Setenv("SYNCPLUS_DIR", dir)
	s := NewSvc(&Child{Dir: dir})
	if _, err := s.RemoveData(); err == nil {
		t.Fatal("a folder without the marker must be refused")
	}
	if _, err := os.Stat(keep); err != nil {
		t.Fatal("the refused delete touched the folder")
	}
	writeDataMarker(dir)
	removed, err := s.RemoveData()
	if err != nil || len(removed) != 2 {
		t.Fatalf("with the marker the contents go: %v %v", removed, err)
	}
	if ents, _ := os.ReadDir(dir); len(ents) != 0 {
		t.Fatal("folder not empty")
	}
}

func TestStartWritesTheMarkerIntoTheDataFolder(t *testing.T) {
	d := filepath.Join(t.TempDir(), "data")
	os.MkdirAll(d, 0o700)
	writeDataMarker(d)
	if !hasDataMarker(d) {
		t.Fatal("marker not found after writing")
	}
	writeDataMarker(d)
	if ents, _ := os.ReadDir(d); len(ents) != 1 {
		t.Fatalf("one marker only, got %v", ents)
	}
}
