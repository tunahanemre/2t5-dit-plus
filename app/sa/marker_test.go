package sa

import (
	"os"
	"path/filepath"
	"testing"
)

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
