// Package winstate remembers where a native 2T5 window was and how big ("app should remember its latest state; which screen and how big was it").
// One small JSON file per app and per Mac, in the app's own Application Support folder (never STUDIO-SYS-01, never a Drive). The geometry here is pure (no Cocoa): coordinates are
// GLOBAL, ORIGIN TOP-LEFT, Y DOWN (the CoreGraphics display space); native_darwin.go converts to and from Cocoa's bottom-left space.
//
// A display is identified by its UUID (CGDisplayCreateUUIDFromDisplayID) and, as a weaker second key, its name, never by its index in the screen list: the list is re-ordered when a
// screen sleeps or is plugged in (the same lesson as the Resolve screen helper).
package winstate

import (
	"encoding/json"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"time"
)

// Rect is a rectangle in the global top-left space.
type Rect struct {
	X, Y, W, H int
}

func (r Rect) inter(o Rect) int {
	x0, y0 := max(r.X, o.X), max(r.Y, o.Y)
	x1, y1 := min(r.X+r.W, o.X+o.W), min(r.Y+r.H, o.Y+o.H)
	if x1 <= x0 || y1 <= y0 {
		return 0
	}
	return (x1 - x0) * (y1 - y0)
}

// Display is one connected screen.
type Display struct {
	ID      string // the display UUID
	Name    string // localized name ("Studio Display", "Built-in Retina Display")
	Main    bool   // the screen with the menu bar
	Frame   Rect   // the whole screen
	Visible Rect   // minus the menu bar and the Dock: where a window may sit
}

// Observation is what the native layer reads from the live window.
type Observation struct {
	Frame      Rect
	Zoomed     bool // maximised (green button / zoom)
	Fullscreen bool
}

// State is what is saved. Frame is the NORMAL frame (what the window is when it is neither zoomed nor full screen), so un-maximising after a restore goes back to where he had it.
type State struct {
	Version     int    `json:"version"`
	Frame       Rect   `json:"frame"`
	RelX        int    `json:"rel_x"` // Frame origin relative to the top-left of its display: follows the display if the screens are re-arranged
	RelY        int    `json:"rel_y"`
	DisplayID   string `json:"display_id"`
	DisplayName string `json:"display_name"`
	Maximised   bool   `json:"maximised"`
	Fullscreen  bool   `json:"fullscreen"`
	Saved       string `json:"saved,omitempty"`
}

// Size is a width and a height.
type Size struct{ W, H int }

// DisplayFor is the display holding most of the frame (ties and no overlap: the nearest by centre is not needed, the main display answers).
func DisplayFor(f Rect, ds []Display) (Display, bool) {
	best, area := -1, 0
	for i, d := range ds {
		if a := f.inter(d.Frame); a > area {
			best, area = i, a
		}
	}
	if best >= 0 {
		return ds[best], true
	}
	return MainDisplay(ds)
}

// MainDisplay is the display with the menu bar (the first one if none says so).
func MainDisplay(ds []Display) (Display, bool) {
	for _, d := range ds {
		if d.Main {
			return d, true
		}
	}
	if len(ds) > 0 {
		return ds[0], true
	}
	return Display{}, false
}

// Capture turns what the window is now into a State. prev is the state saved before: while the window is maximised or full screen its frame is the screen's, not his, so the
// remembered normal frame stays and only the flags and the display change.
func Capture(o Observation, ds []Display, prev *State) (State, bool) {
	d, ok := DisplayFor(o.Frame, ds)
	if !ok || o.Frame.W <= 0 || o.Frame.H <= 0 {
		return State{}, false
	}
	s := State{Version: 1, DisplayID: d.ID, DisplayName: d.Name, Maximised: o.Zoomed && !o.Fullscreen, Fullscreen: o.Fullscreen}
	if (o.Zoomed || o.Fullscreen) && prev != nil && prev.Frame.W > 0 {
		s.Frame, s.RelX, s.RelY = prev.Frame, prev.RelX, prev.RelY
		if prev.DisplayID != d.ID { // moved to another screen while maximised: the normal frame is re-based onto it, same size, same relative spot, clamped
			s.RelX, s.RelY = 0, 0
			s.Frame = Rect{X: d.Visible.X, Y: d.Visible.Y, W: prev.Frame.W, H: prev.Frame.H}
			s.Frame = clampInto(s.Frame, d.Visible)
			s.RelX, s.RelY = s.Frame.X-d.Frame.X, s.Frame.Y-d.Frame.Y
		}
		return s, true
	}
	s.Frame = o.Frame
	s.RelX, s.RelY = o.Frame.X-d.Frame.X, o.Frame.Y-d.Frame.Y
	return s, true
}

// Same: two states say the same thing (the Saved stamp is not part of it).
func Same(a, b State) bool {
	a.Saved, b.Saved = "", ""
	return a == b
}

// Placement is where to open the window.
type Placement struct {
	Frame     Rect
	Display   Display
	Matched   bool // the remembered display is connected
	Fallback  bool // it is not: the main display took over
	Maximised bool
	FullScr   bool
}

func clampInto(f, vis Rect) Rect {
	f.W, f.H = min(f.W, vis.W), min(f.H, vis.H)
	f.X = max(vis.X, min(f.X, vis.X+vis.W-f.W))
	f.Y = max(vis.Y, min(f.Y, vis.Y+vis.H-f.H))
	return f
}

// Resolve decides where the window opens. Same display (by UUID, else by an unambiguous name): the same size at the same spot on it. That display is gone: the main display, the same
// size and relative spot, clamped to fit. Never off screen. min is the window's minimum size (never smaller than that, unless the screen itself is smaller).
func Resolve(s State, ds []Display, min_ Size) (Placement, bool) {
	if s.Frame.W <= 0 || s.Frame.H <= 0 {
		return Placement{}, false
	}
	main, ok := MainDisplay(ds)
	if !ok {
		return Placement{}, false
	}
	var d Display
	matched := false
	for _, x := range ds {
		if s.DisplayID != "" && x.ID == s.DisplayID {
			d, matched = x, true
			break
		}
	}
	if !matched && s.DisplayName != "" { // a display that came back under another UUID (rare), or the same model: only when exactly one carries that name
		var hit []Display
		for _, x := range ds {
			if x.Name == s.DisplayName {
				hit = append(hit, x)
			}
		}
		if len(hit) == 1 {
			d, matched = hit[0], true
		}
	}
	if !matched {
		d = main
	}
	f := Rect{X: d.Frame.X + s.RelX, Y: d.Frame.Y + s.RelY, W: max(s.Frame.W, min_.W), H: max(s.Frame.H, min_.H)}
	f = clampInto(f, d.Visible)
	return Placement{Frame: f, Display: d, Matched: matched, Fallback: !matched, Maximised: s.Maximised, FullScr: s.Fullscreen}, true
}

// DisplaysKey is a signature of which displays are connected (UUIDs, sorted): a change means a screen came or went.
func DisplaysKey(ds []Display) string {
	ids := make([]string, 0, len(ds))
	for _, d := range ds {
		ids = append(ids, d.ID)
	}
	sort.Strings(ids)
	return strings.Join(ids, ",")
}

// ---- file ----

// Path is where an app keeps its window state: <Application Support>/<app>/window-state.json. DIT_WINDOW_STATE_DIR replaces the folder (tests).
func Path(app string) string {
	if d := os.Getenv("DIT_WINDOW_STATE_DIR"); d != "" {
		return filepath.Join(d, "window-state.json")
	}
	h, err := os.UserHomeDir()
	if err != nil || h == "" {
		return ""
	}
	return filepath.Join(h, "Library", "Application Support", app, "window-state.json")
}

// Load reads the saved state. A missing or unreadable file is "nothing saved".
func Load(path string) (State, bool) {
	if path == "" {
		return State{}, false
	}
	b, err := os.ReadFile(path)
	if err != nil {
		return State{}, false
	}
	var s State
	if json.Unmarshal(b, &s) != nil || s.Frame.W <= 0 || s.Frame.H <= 0 {
		return State{}, false
	}
	return s, true
}

// Save writes the state atomically (temp file, rename): a crash mid-write never leaves half a file.
func Save(path string, s State) error {
	if path == "" {
		return os.ErrInvalid
	}
	s.Version = 1
	s.Saved = time.Now().Format(time.RFC3339)
	b, err := json.MarshalIndent(s, "", " ")
	if err != nil {
		return err
	}
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		return err
	}
	tmp := path + ".tmp"
	if err := os.WriteFile(tmp, b, 0o644); err != nil {
		return err
	}
	return os.Rename(tmp, path)
}
