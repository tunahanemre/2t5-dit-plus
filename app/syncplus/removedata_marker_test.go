package main

import (
	"errors"
	"os"
	"path/filepath"
	"testing"
	"time"

	"2t5-dit-app/sa"
)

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
	c := &sa.Child{Spec: sa.Sync, Dir: dir, Python: py, Server: srv}
	if err := c.Start(time.Second); !errors.Is(err, sa.ErrForeignDataDir) {
		t.Fatalf("want ErrForeignDataDir, got %v", err)
	}
	if sa.HasMarker(dir) {
		t.Fatal("a refused start must not write the marker")
	}
	if _, err := NewSvc(c).RemoveData(); err == nil {
		t.Fatal("Remove data must refuse a folder without the marker")
	}
	if _, err := os.Stat(keep); err != nil {
		t.Fatal("the user's file is gone")
	}
}

// A data folder named by the SYNCPLUS_DIR override is emptied only when it carries the marker the app writes into its own folder.
func TestRemoveDataInAnOverrideFolderNeedsTheMarker(t *testing.T) {
	dir := filepath.Join(t.TempDir(), "any-name")
	os.MkdirAll(dir, 0o700)
	keep := filepath.Join(dir, "precious.txt")
	os.WriteFile(keep, []byte("x"), 0o600)
	t.Setenv("SYNCPLUS_DIR", dir)
	s := NewSvc(&sa.Child{Spec: sa.Sync, Dir: dir})
	if _, err := s.RemoveData(); err == nil {
		t.Fatal("a folder without the marker must be refused")
	}
	if _, err := os.Stat(keep); err != nil {
		t.Fatal("the refused delete touched the folder")
	}
	sa.WriteMarker(dir)
	removed, err := s.RemoveData()
	if err != nil || len(removed) != 2 {
		t.Fatalf("with the marker the contents go: %v %v", removed, err)
	}
	if ents, _ := os.ReadDir(dir); len(ents) != 0 {
		t.Fatal("folder not empty")
	}
}
