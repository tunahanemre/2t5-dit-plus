// Package dragfacts turns the file URLs of a drag in flight into what the page needs to preview it ("the live ghost preview"): folder or files, the folder's name, how many
// picture and sound files it holds and a cheap guess of how many devices (cameras, recorders) they come from. It reads file NAMES and folder listings only, never a media file, and is
// bounded (entries and time). The real device labels come from the service when the drop lands; these are for the preview.
// Hook throttles the drag events (many per second) and remembers the last classification, so a long drag over a big folder costs one listing.
package dragfacts

import (
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"sync"
	"time"
)

var videoExt = map[string]bool{".braw": true, ".r3d": true, ".ari": true, ".arx": true, ".mxf": true, ".mov": true, ".mp4": true, ".m4v": true, ".mts": true, ".m2ts": true, ".avi": true, ".mkv": true, ".mpg": true, ".webm": true}
var audioExt = map[string]bool{".wav": true, ".bwf": true, ".w64": true, ".aif": true, ".aiff": true, ".mp3": true, ".m4a": true, ".aac": true, ".flac": true, ".caf": true}

const (
	maxEntries = 20000
	maxWalk    = 200 * time.Millisecond
)

// camera letter of a reel-style clip name: A001C001, A001_C002, B003_C010_0101AB ...
var reelRx = regexp.MustCompile(`(?i)^([A-Z])\d{3}[_\-]?C\d{2,4}`)

// Counts is the top-level classification of the paths dragged: how many picture files, sound files and folders (not looking inside).
func Counts(paths []string) (nv, ns, nf int) {
	for _, p := range paths {
		if st, err := os.Stat(p); err == nil && st.IsDir() {
			nf++
			continue
		}
		e := strings.ToLower(filepath.Ext(p))
		switch {
		case audioExt[e]:
			ns++
		case videoExt[e]:
			nv++
		}
	}
	return
}

// Folder describes ONE dragged folder: {name, nVideo, nSound, devices:[{kind, label, n}]}; nil when `paths` is not exactly one folder.
func Folder(paths []string) map[string]any { return folderAt(paths, time.Now) }

func folderAt(paths []string, now func() time.Time) map[string]any {
	if len(paths) != 1 {
		return nil
	}
	root := paths[0]
	st, err := os.Stat(root)
	if err != nil || !st.IsDir() {
		return nil
	}
	vg, sg := map[string]int{}, map[string]int{}
	nv, ns, seen := 0, 0, 0
	deadline := now().Add(maxWalk)
	_ = filepath.WalkDir(root, func(p string, d os.DirEntry, err error) error {
		if err != nil {
			return nil
		}
		n := d.Name()
		if p != root && strings.HasPrefix(n, ".") {
			if d.IsDir() {
				return filepath.SkipDir
			}
			return nil
		}
		if seen++; seen > maxEntries || now().After(deadline) {
			return filepath.SkipAll
		}
		if d.IsDir() {
			return nil
		}
		e := strings.ToLower(filepath.Ext(n))
		rel, _ := filepath.Rel(root, p)
		sub := ""
		if i := strings.IndexRune(rel, filepath.Separator); i > 0 {
			sub = rel[:i]
		}
		switch {
		case audioExt[e]:
			ns++
			sg[sub]++
		case videoExt[e]:
			nv++
			key := sub
			if m := reelRx.FindStringSubmatch(n); m != nil {
				key = strings.ToUpper(m[1]) + " cam"
			}
			vg[key]++
		}
		return nil
	})
	devs, recs := []map[string]any{}, []map[string]any{}
	for _, k := range sortedKeys(vg) { // cameras: {name, n} (the page reads `name`; the service names the real tracks from the files' own camera labels)
		label := k
		if label == "" {
			label = "Camera"
		}
		devs = append(devs, map[string]any{"name": label, "kind": "video", "n": vg[k]})
	}
	for i, k := range sortedKeys(sg) { // sound recorders, kept apart so `devices` is cameras only
		recs = append(recs, map[string]any{"name": "Rec " + itoa(i+1), "kind": "sound", "n": sg[k]})
	}
	return map[string]any{"name": filepath.Base(filepath.Clean(root)), "nVideo": nv, "nSound": ns, "devices": devs, "recorders": recs}
}

func sortedKeys(m map[string]int) []string {
	out := make([]string, 0, len(m))
	for k := range m {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}

func itoa(n int) string {
	if n == 0 {
		return "0"
	}
	var b []byte
	for n > 0 {
		b = append([]byte{byte('0' + n%10)}, b...)
		n /= 10
	}
	return string(b)
}

// Hook turns native drag events into the page events. Kinds: "enter" and "update" (the same: a drag is over the window at x, y) -> `sync:dragover`, "exit" -> `sync:dragleave`.
// At most one dragover per Gap while the pointer moves; a change of the dragged set or the first event always goes out. The listing is cached for the same set of paths.
type Hook struct {
	Emit func(event string, data any)
	Gap  time.Duration
	Now  func() time.Time

	mu     sync.Mutex
	key    string
	facts  map[string]any
	counts [3]int
	last   time.Time
}

func NewHook(emit func(string, any)) *Hook { return &Hook{Emit: emit, Gap: 60 * time.Millisecond, Now: time.Now} }

// Handle is called by the native hook (main thread): cheap unless the dragged set changed.
func (h *Hook) Handle(kind string, x, y int, paths []string) {
	h.mu.Lock()
	defer h.mu.Unlock()
	if kind == "exit" || kind == "end" {
		h.key, h.facts, h.last = "", nil, time.Time{}
		h.Emit("sync:dragleave", nil)
		return
	}
	if len(paths) == 0 {
		return
	}
	key := strings.Join(paths, "\n")
	now := h.Now()
	if key == h.key && now.Sub(h.last) < h.Gap {
		return
	}
	if key != h.key {
		h.key = key
		h.facts = Folder(paths)
		h.counts[0], h.counts[1], h.counts[2] = Counts(paths)
	}
	h.last = now
	ev := map[string]any{"x": x, "y": y, "nVideo": h.counts[0], "nSound": h.counts[1], "nFolder": h.counts[2]}
	if h.facts != nil {
		ev["folder"] = h.facts
	}
	h.Emit("sync:dragover", ev)
}

// Reset forgets the drag (a drop landed): the next drag classifies afresh.
func (h *Hook) Reset() {
	h.mu.Lock()
	h.key, h.facts, h.last = "", nil, time.Time{}
	h.mu.Unlock()
}
