package main

import "2t5-dit-app/dragfacts"

// dragQueue takes the native drag callbacks OFF the AppKit thread. The native hook (app/draghook) is called by AppKit on the main thread, inside the drag, and Go work done right there
// (listing a folder, JSON, the event to the page) runs on the thread Wails keeps locked for its run loop: Sync+ 0.1.0 died with SIGSEGV on the first real Finder drag that way.
// Wails itself only copies the string and hands it to a channel in such a callback (processMessage); this does the same: Native copies, queues and returns at once, never blocks.
// One worker handles everything IN ORDER, including the drop, so a late dragover can never arrive after the drop's own event.
type dragMsg struct {
	kind  string // "enter" | "update" | "exit" | "drop"
	x, y  int
	paths []string
}

type dragQueue struct {
	ch   chan dragMsg
	hook *dragfacts.Hook
	drop func(x, y int, paths []string)
}

func newDragQueue(h *dragfacts.Hook, drop func(x, y int, paths []string)) *dragQueue {
	q := &dragQueue{ch: make(chan dragMsg, 256), hook: h, drop: drop}
	go q.run()
	return q
}

func (q *dragQueue) run() {
	for m := range q.ch {
		if m.kind == "drop" {
			q.hook.Reset()
			q.drop(m.x, m.y, m.paths)
			continue
		}
		q.hook.Handle(m.kind, m.x, m.y, m.paths)
	}
}

// Native is the callback for the native hook (main thread): copy, queue, return. It never blocks. The queue holds 256 events and the worker drains far faster than AppKit produces them;
// if it ever were full, the event is dropped (the next one follows; a lost exit is cleared by the drop or the next drag).
func (q *dragQueue) Native(kind string, x, y int, paths []string) {
	select {
	case q.ch <- dragMsg{kind: kind, x: x, y: y, paths: append([]string(nil), paths...)}:
	default:
	}
}

// Dropped is for Wails' OnFileDrop (not the main thread): ordered behind every queued drag event.
func (q *dragQueue) Dropped(x, y int, paths []string) {
	q.ch <- dragMsg{kind: "drop", x: x, y: y, paths: append([]string(nil), paths...)}
}
