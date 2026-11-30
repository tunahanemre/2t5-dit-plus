package main

import (
	"errors"
	"os"
	"path/filepath"
	"testing"
	"time"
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

// A non-empty folder the app did not make, named by SYNCPLUS_DIR: start refuses, and Remove data then deletes nothing.
func TestStartRefusesAForeignNonEmptyOverrideFolder(t *testing.T) {
	root := t.TempDir()
	dir := filepath.Join(root, "foreign")
	os.MkdirAll(dir, 0o755)
	keep := filepath.Join(dir, "precious.txt")
	os.WriteFile(keep, []byte("x"), 0o600)
	t.Setenv("SYNCPLUS_DIR", dir)
	py, srv := filepath.Join(root, "py"), filepath.Join(root, "server.py")
	os.WriteFile(py, []byte("x"), 0o700)
	os.WriteFile(srv, []byte("x"), 0o600)
	c := &Child{Dir: dir, Python: py, Server: srv}
	if err := c.Start(time.Second); !errors.Is(err, errForeignDataDir) {
		t.Fatalf("want errForeignDataDir, got %v", err)
	}
	if hasDataMarker(dir) {
		t.Fatal("a refused start must not write the marker")
	}
	if st, _ := os.Stat(dir); st.Mode().Perm() != 0o755 {
		t.Fatalf("a refused start must not change the folder mode, got %v", st.Mode().Perm())
	}
	if _, err := NewSvc(c).RemoveData(); err == nil {
		t.Fatal("Remove data must refuse a folder without the marker")
	}
	if _, err := os.Stat(keep); err != nil {
		t.Fatal("the user's file is gone")
	}
}

func TestPrepareDataDirOverrideCases(t *testing.T) {
	root := t.TempDir()
	fresh := filepath.Join(root, "fresh")
	if err := prepareDataDir(fresh, true); err != nil || !hasDataMarker(fresh) {
		t.Fatalf("a new folder is made and marked: %v", err)
	}
	os.WriteFile(filepath.Join(fresh, "state.json"), []byte("{}"), 0o600)
	if err := prepareDataDir(fresh, true); err != nil {
		t.Fatalf("a folder with the marker is ours: %v", err)
	}
	empty := filepath.Join(root, "empty")
	os.Mkdir(empty, 0o755)
	if err := prepareDataDir(empty, true); err != nil || !hasDataMarker(empty) {
		t.Fatalf("an empty folder is marked: %v", err)
	}
	foreign := filepath.Join(root, "foreign")
	os.Mkdir(foreign, 0o755)
	os.WriteFile(filepath.Join(foreign, "a.txt"), []byte("x"), 0o600)
	if err := prepareDataDir(foreign, true); !errors.Is(err, errForeignDataDir) || hasDataMarker(foreign) {
		t.Fatalf("a foreign non-empty folder is refused unmarked: %v", err)
	}
	own := filepath.Join(root, "own")
	os.Mkdir(own, 0o755)
	os.WriteFile(filepath.Join(own, "a.txt"), []byte("x"), 0o600)
	if err := prepareDataDir(own, false); err != nil || !hasDataMarker(own) {
		t.Fatalf("no override: %v", err)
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
