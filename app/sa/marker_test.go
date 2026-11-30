package sa

import (
	"errors"
	"os"
	"path/filepath"
	"testing"
	"time"
)

// A non-empty folder this app did not make, named by the override: start refuses, nothing is marked, Remove data's guard finds no marker, and the user's file is untouched.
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
	c := &Child{Spec: Sync, Dir: dir, Python: py, Server: srv}
	if err := c.Start(time.Second); !errors.Is(err, ErrForeignDataDir) {
		t.Fatalf("want ErrForeignDataDir, got %v", err)
	}
	if HasMarker(dir) {
		t.Fatal("a refused start must not write the marker")
	}
	if st, _ := os.Stat(dir); st.Mode().Perm() != 0o755 {
		t.Fatalf("a refused start must not change the folder mode, got %v", st.Mode().Perm())
	}
	if _, err := os.Stat(keep); err != nil {
		t.Fatal("the user's file is gone")
	}
}

func TestPrepareDataDirOverrideCases(t *testing.T) {
	root := t.TempDir()
	// does not exist: made 0700 and marked
	fresh := filepath.Join(root, "fresh")
	if err := PrepareDataDir(fresh, true); err != nil || !HasMarker(fresh) {
		t.Fatalf("a new folder is made and marked: %v", err)
	}
	if st, _ := os.Stat(fresh); st.Mode().Perm() != 0o700 {
		t.Fatalf("new folder mode %v", st.Mode().Perm())
	}
	// already carries the marker (and holds the app's own files): fine
	os.WriteFile(filepath.Join(fresh, "state.json"), []byte("{}"), 0o600)
	if err := PrepareDataDir(fresh, true); err != nil {
		t.Fatalf("a folder with the marker is ours: %v", err)
	}
	// empty pre-existing folder: marked
	empty := filepath.Join(root, "empty")
	os.Mkdir(empty, 0o755)
	if err := PrepareDataDir(empty, true); err != nil || !HasMarker(empty) {
		t.Fatalf("an empty folder is marked: %v", err)
	}
	// non-empty foreign: refused
	foreign := filepath.Join(root, "foreign")
	os.Mkdir(foreign, 0o755)
	os.WriteFile(filepath.Join(foreign, "a.txt"), []byte("x"), 0o600)
	if err := PrepareDataDir(foreign, true); !errors.Is(err, ErrForeignDataDir) || HasMarker(foreign) {
		t.Fatalf("a foreign non-empty folder is refused unmarked: %v", err)
	}
	// without the override the folder is the app's own: marked as before
	own := filepath.Join(root, "own")
	os.Mkdir(own, 0o755)
	os.WriteFile(filepath.Join(own, "a.txt"), []byte("x"), 0o600)
	if err := PrepareDataDir(own, false); err != nil || !HasMarker(own) {
		t.Fatalf("no override: %v", err)
	}
}

func TestMarkerIsWrittenOnceAndOnlyARegularFileCounts(t *testing.T) {
	d := t.TempDir()
	if HasMarker(d) {
		t.Fatal("an empty folder has no marker")
	}
	WriteMarker(d)
	if !HasMarker(d) {
		t.Fatal("the marker was not written")
	}
	WriteMarker(d) // again: no error, still one file
	if ents, _ := os.ReadDir(d); len(ents) != 1 {
		t.Fatalf("want exactly the marker, got %v", ents)
	}
	other := t.TempDir()
	os.Symlink(filepath.Join(d, DataMarker), filepath.Join(other, DataMarker))
	if HasMarker(other) {
		t.Fatal("a link named like the marker is not the marker")
	}
	dir3 := t.TempDir()
	os.Mkdir(filepath.Join(dir3, DataMarker), 0o700)
	if HasMarker(dir3) {
		t.Fatal("a folder named like the marker is not the marker")
	}
}
