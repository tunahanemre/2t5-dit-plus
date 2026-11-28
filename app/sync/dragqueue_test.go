package main

import (
	"os"
	"path/filepath"
	"sync"
	"testing"
	"time"

	"2t5-dit-app/dragfacts"
)

// the native callback must return at once even when everything behind it is slow or stuck (it runs on AppKit's main thread), and the drop must come after every queued drag event.
func TestNativeDragCallbackNeverBlocksAndDropIsOrdered(t *testing.T) {
	d := filepath.Join(t.TempDir(), "A001.wav")
	os.WriteFile(d, []byte("x"), 0o644)
	release := make(chan struct{})
	var mu sync.Mutex
	var seq []string
	h := dragfacts.NewHook(func(ev string, _ any) {
		<-release // the page event is stuck
		mu.Lock()
		seq = append(seq, ev)
		mu.Unlock()
	})
	h.Gap = 0
	done := make(chan struct{})
	q := newDragQueue(h, func(x, y int, p []string) { mu.Lock(); seq = append(seq, "drop"); mu.Unlock(); close(done) })

	start := time.Now()
	for i := 0; i < 1000; i++ { // far more than the queue holds, with the consumer stuck: Native must still return every time
		q.Native("update", i, 1, []string{d})
	}
	if el := time.Since(start); el > 500*time.Millisecond {
		t.Fatalf("the native callback blocked: %v", el)
	}
	q.Native("exit", 0, 0, nil)
	go q.Dropped(5, 5, []string{d})
	close(release)
	select {
	case <-done:
	case <-time.After(5 * time.Second):
		t.Fatal("the drop never arrived")
	}
	mu.Lock()
	defer mu.Unlock()
	if len(seq) == 0 || seq[len(seq)-1] != "drop" {
		t.Fatalf("a drag event came after the drop: %v", seq)
	}
}
