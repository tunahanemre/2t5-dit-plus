package winstate

import (
	"sync"
	"time"
)

// Native is what the controller needs from the window system (Cocoa in the apps, a fake in the tests).
type Native interface {
	Displays() []Display
	Observe() (Observation, bool) // the live window; false when there is none yet
	SetFrame(Rect)                // move and size the window (it may be hidden), no animation
	Zoom()                        // maximise
	ToggleFullscreen()
}

// Controller restores the window at launch and saves it while it moves, resizes and at quit. One per app.
type Controller struct {
	Name   string // the app's folder name in Application Support
	Min    Size   // the window's minimum size
	Path   string // window-state.json (Path(Name) when empty)
	Tick   time.Duration
	Freeze time.Duration // after a screen came or went, nothing is saved for this long: macOS moves the windows by itself then, and that is not his doing

	nat Native

	mu       sync.Mutex
	saved    State // what is on disk
	haveSave bool
	pending  State // seen on the last tick, not yet saved: written when the next tick sees the same (so a drag is not written per tick)
	havePend bool
	dispKey  string
	frozenTo time.Time
	stop     chan struct{}
	done     chan struct{}
	now      func() time.Time
}

// New makes a controller on the native layer.
func New(name string, min Size, nat Native) *Controller {
	return &Controller{Name: name, Min: min, nat: nat, Tick: 700 * time.Millisecond, Freeze: 5 * time.Second, now: time.Now}
}

func (c *Controller) path() string {
	if c.Path != "" {
		return c.Path
	}
	return Path(c.Name)
}

// Restore puts the window where it was. Call it with the window still hidden; the caller shows the window right after. Returns what it did ("none" when nothing was saved or the
// window did not need to move). It never panics out: a bad file means the default frame.
func (c *Controller) Restore() (how string) {
	defer func() {
		if r := recover(); r != nil {
			how = "error"
		}
	}()
	ds := c.nat.Displays()
	c.mu.Lock()
	c.dispKey = DisplaysKey(ds)
	c.mu.Unlock()
	s, ok := Load(c.path())
	if !ok {
		return "none"
	}
	pl, ok := Resolve(s, ds, c.Min)
	if !ok {
		return "none"
	}
	c.nat.SetFrame(pl.Frame)
	c.mu.Lock()
	c.saved, c.haveSave = s, true
	c.mu.Unlock()
	switch {
	case pl.Fallback:
		how = "main-display"
	default:
		how = "same-display"
	}
	if pl.Maximised {
		c.nat.Zoom()
		how += "+maximised"
	}
	return how
}

// AfterShow applies the one state that needs the window on screen first: full screen (a Space change, by design what he left).
func (c *Controller) AfterShow() {
	if s, ok := Load(c.path()); ok && s.Fullscreen {
		c.nat.ToggleFullscreen()
	}
}

// Start begins watching the window (move, resize, maximise, full screen, a screen that comes or goes).
func (c *Controller) Start() {
	c.mu.Lock()
	if c.stop != nil {
		c.mu.Unlock()
		return
	}
	c.stop, c.done = make(chan struct{}), make(chan struct{})
	stop, done := c.stop, c.done
	c.mu.Unlock()
	go func() {
		defer close(done)
		t := time.NewTicker(c.Tick)
		defer t.Stop()
		for {
			select {
			case <-stop:
				return
			case <-t.C:
				c.Poll()
			}
		}
	}()
}

// Poll is one look at the window (the ticker calls it; tests call it directly). It writes nothing unless the state changed and has settled.
func (c *Controller) Poll() {
	o, ok := c.nat.Observe()
	if !ok {
		return
	}
	ds := c.nat.Displays()
	key := DisplaysKey(ds)
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.dispKey == "" { // never looked before (Restore normally has)
		c.dispKey = key
	}
	if key != c.dispKey { // a screen came or went (or woke): the windows are being moved by the system. Wait it out.
		c.dispKey = key
		c.frozenTo = c.now().Add(c.Freeze)
		c.havePend = false
		return
	}
	if c.now().Before(c.frozenTo) {
		return
	}
	var prev *State
	if c.haveSave {
		p := c.saved
		prev = &p
	}
	s, ok := Capture(o, ds, prev)
	if !ok {
		return
	}
	if c.haveSave && Same(s, c.saved) {
		c.havePend = false
		return
	}
	if c.havePend && Same(s, c.pending) { // the same on two looks in a row: it has settled
		if Save(c.path(), s) == nil {
			c.saved, c.haveSave, c.havePend = s, true, false
		}
		return
	}
	c.pending, c.havePend = s, true
}

// SaveNow writes the window as it is right now (before close and at quit), whatever the ticker has seen. During a display change it keeps what is on disk.
func (c *Controller) SaveNow() {
	o, ok := c.nat.Observe()
	if !ok {
		return
	}
	ds := c.nat.Displays()
	c.mu.Lock()
	defer c.mu.Unlock()
	if DisplaysKey(ds) != c.dispKey || c.now().Before(c.frozenTo) {
		return
	}
	var prev *State
	if c.haveSave {
		p := c.saved
		prev = &p
	}
	s, ok := Capture(o, ds, prev)
	if !ok || (c.haveSave && Same(s, c.saved)) {
		return
	}
	if Save(c.path(), s) == nil {
		c.saved, c.haveSave, c.havePend = s, true, false
	}
}

// Stop ends the watching.
func (c *Controller) Stop() {
	c.mu.Lock()
	stop, done := c.stop, c.done
	c.stop, c.done = nil, nil
	c.mu.Unlock()
	if stop != nil {
		close(stop)
		<-done
	}
}
