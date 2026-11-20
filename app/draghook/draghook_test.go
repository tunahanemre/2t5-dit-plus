//go:build darwin && draghooktest

package draghook

import (
	"os"
	"path/filepath"
	"sync"
	"testing"
)

type ev struct {
	kind string
	x, y int
	p    []string
}

func TestHookReportsTheDragAndChangesNothing(t *testing.T) {
	var mu sync.Mutex
	var got []ev
	Install(func(k string, x, y int, p []string) { mu.Lock(); got = append(got, ev{k, x, y, p}); mu.Unlock() })
	d := t.TempDir()
	f := filepath.Join(d, "CARD_A")
	os.MkdirAll(f, 0o755)
	a, b := FakeDrag([]string{f}, 110, 40)
	if a != 1 || b != 2 { // NSDragOperationCopy = 1, NSDragOperationLink = 2: the original answers come back untouched
		t.Fatalf("the hook changed the drag operations: %d %d", a, b)
	}
	mu.Lock()
	defer mu.Unlock()
	if len(got) != 3 || got[0].kind != "enter" || got[1].kind != "update" || got[2].kind != "exit" {
		t.Fatalf("events %+v", got)
	}
	r, _ := filepath.EvalSymlinks(f)
	if len(got[0].p) != 1 || (got[0].p[0] != f && got[0].p[0] != r) {
		t.Fatalf("paths %v", got[0].p)
	}
	if got[0].x != 100 || got[0].y != 560 { // x = pointer - the view's origin (10), y = the view's height (600) - pointer: the arithmetic Wails uses on a drop
		t.Fatalf("coordinates %d %d", got[0].x, got[0].y)
	}
	if len(got[2].p) != 0 {
		t.Fatal("exit carries no paths")
	}
}

func TestATextDragSendsNothing(t *testing.T) {
	var mu sync.Mutex
	n := 0
	Install(func(k string, x, y int, p []string) { mu.Lock(); n++; mu.Unlock() })
	if op := FakeText(); op != 1 {
		t.Fatalf("operation %d", op)
	}
	mu.Lock()
	defer mu.Unlock()
	if n != 0 {
		t.Fatalf("%d events for a text drag", n)
	}
}
