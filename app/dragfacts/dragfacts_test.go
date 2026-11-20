package dragfacts

import (
	"os"
	"path/filepath"
	"reflect"
	"testing"
	"time"
)

func touch(t *testing.T, p string) {
	t.Helper()
	os.MkdirAll(filepath.Dir(p), 0o755)
	if err := os.WriteFile(p, []byte("x"), 0o644); err != nil {
		t.Fatal(err)
	}
}

func TestFolderNamesCamerasByReelLetterAndRecordersApart(t *testing.T) {
	d := filepath.Join(t.TempDir(), "DAY1")
	for _, n := range []string{"A001C001.mov", "A001C002.mov", "B001_C001.mov", "a001c003.MOV"} {
		touch(t, filepath.Join(d, "CARD", n))
	}
	touch(t, filepath.Join(d, "SND_1", "S1.wav"))
	touch(t, filepath.Join(d, "SND_2", "S2.wav"))
	touch(t, filepath.Join(d, "CARD", "._A001C001.mov")) // a resource fork: not counted
	touch(t, filepath.Join(d, "notes.txt"))
	f := Folder([]string{d})
	if f["name"] != "DAY1" || f["nVideo"] != 4 || f["nSound"] != 2 {
		t.Fatalf("%v", f)
	}
	devs := f["devices"].([]map[string]any)
	if len(devs) != 2 || devs[0]["name"] != "A cam" || devs[0]["n"] != 3 || devs[1]["name"] != "B cam" || devs[1]["n"] != 1 {
		t.Fatalf("devices %v", devs)
	}
	recs := f["recorders"].([]map[string]any)
	if len(recs) != 2 || recs[0]["name"] != "Rec 1" || recs[1]["name"] != "Rec 2" {
		t.Fatalf("recorders %v", recs)
	}
}

func TestOnlyOneFolderHasAFactAndAFileFolderIsNotOne(t *testing.T) {
	d := t.TempDir()
	touch(t, filepath.Join(d, "a.mov"))
	if Folder([]string{d, d}) != nil || Folder([]string{filepath.Join(d, "a.mov")}) != nil || Folder(nil) != nil {
		t.Fatal("only ONE folder")
	}
	nv, ns, nf := Counts([]string{filepath.Join(d, "a.mov"), filepath.Join(d, "s.wav"), d, filepath.Join(d, "x.txt")})
	if nv != 1 || ns != 1 || nf != 1 {
		t.Fatalf("%d %d %d", nv, ns, nf)
	}
}

func TestTheWalkIsBoundedInTime(t *testing.T) {
	d := t.TempDir()
	for i := 0; i < 30; i++ {
		touch(t, filepath.Join(d, "sub", "A001C00"+itoa(i%10)+"_"+itoa(i)+".mov"))
	}
	n := 0
	now := func() time.Time { n++; return time.Unix(0, 0).Add(time.Duration(n) * 100 * time.Millisecond) } // a clock that runs fast: the walk stops by itself
	f := folderAt([]string{d}, now)
	if f == nil || f["nVideo"].(int) >= 30 {
		t.Fatalf("the walk must stop at the time limit: %v", f)
	}
}

func TestHookThrottlesCachesAndLeaves(t *testing.T) {
	d := filepath.Join(t.TempDir(), "CARD_A")
	touch(t, filepath.Join(d, "A001C001.mov"))
	var evs []string
	var data []any
	clock := time.Unix(1000, 0)
	h := NewHook(func(e string, v any) { evs = append(evs, e); data = append(data, v) })
	h.Now = func() time.Time { return clock }
	h.Handle("enter", 5, 6, []string{d})
	h.Handle("update", 6, 7, []string{d}) // inside the gap: dropped
	clock = clock.Add(70 * time.Millisecond)
	h.Handle("update", 7, 8, []string{d})
	h.Handle("update", 8, 9, nil) // no files (a text drag): nothing
	if !reflect.DeepEqual(evs, []string{"sync:dragover", "sync:dragover"}) {
		t.Fatalf("%v", evs)
	}
	ev := data[0].(map[string]any)
	fo := ev["folder"].(map[string]any)
	if ev["x"] != 5 || ev["y"] != 6 || ev["nFolder"] != 1 || fo["name"] != "CARD_A" {
		t.Fatalf("%v", ev)
	}
	if data[1].(map[string]any)["x"] != 7 {
		t.Fatal("the later event carries its own pointer")
	}
	h.Handle("exit", 0, 0, nil)
	if evs[len(evs)-1] != "sync:dragleave" {
		t.Fatalf("%v", evs)
	}
	clock = clock.Add(time.Millisecond)
	h.Handle("enter", 1, 1, []string{d}) // a new drag goes out at once after the exit
	if len(evs) != 4 {
		t.Fatalf("%v", evs)
	}
	h.Reset()
	h.Handle("update", 1, 1, []string{d})
	if len(evs) != 5 {
		t.Fatal("a reset forgets the throttle")
	}
}
