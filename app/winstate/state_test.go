package winstate

import (
	"os"
	"path/filepath"
	"testing"
	"time"
)

// A built-in screen (main) and a Studio Display to its right, both 1440x900 / 2560x1440 logical, menu bar 25 px, Dock on the bottom of the main one.
func twoScreens() []Display {
	return []Display{
		{ID: "UUID-BUILTIN", Name: "Built-in Retina Display", Main: true, Frame: Rect{0, 0, 1440, 900}, Visible: Rect{0, 25, 1440, 800}},
		{ID: "UUID-STUDIO", Name: "Studio Display", Frame: Rect{1440, -270, 2560, 1440}, Visible: Rect{1440, -245, 2560, 1415}},
	}
}
func oneScreen() []Display { return twoScreens()[:1] }

func TestCaptureIsRelativeToItsDisplay(t *testing.T) {
	s, ok := Capture(Observation{Frame: Rect{1600, 100, 1200, 800}}, twoScreens(), nil)
	if !ok || s.DisplayID != "UUID-STUDIO" || s.DisplayName != "Studio Display" || s.RelX != 160 || s.RelY != 370 {
		t.Fatalf("capture: %+v", s)
	}
}

func TestSameDisplayRestoresSameSizeAndSpot(t *testing.T) {
	s, _ := Capture(Observation{Frame: Rect{1600, 100, 1200, 800}}, twoScreens(), nil)
	pl, ok := Resolve(s, twoScreens(), Size{900, 600})
	if !ok || !pl.Matched || pl.Fallback || pl.Display.ID != "UUID-STUDIO" || pl.Frame != (Rect{1600, 100, 1200, 800}) {
		t.Fatalf("same display: %+v", pl)
	}
}

// The display is matched by UUID, not by its place in the list: the list order changes when a screen sleeps.
func TestMatchIsByUUIDNotIndex(t *testing.T) {
	s, _ := Capture(Observation{Frame: Rect{1600, 100, 1200, 800}}, twoScreens(), nil)
	ds := twoScreens()
	ds[0], ds[1] = ds[1], ds[0] // the Studio Display is now index 0, and not main
	pl, ok := Resolve(s, ds, Size{900, 600})
	if !ok || !pl.Matched || pl.Display.ID != "UUID-STUDIO" {
		t.Fatalf("index change: %+v", pl)
	}
}

// The screens are re-arranged (the Studio Display now sits to the LEFT): the window follows its display, same relative spot.
func TestFollowsTheDisplayWhenRearranged(t *testing.T) {
	s, _ := Capture(Observation{Frame: Rect{1600, 100, 1200, 800}}, twoScreens(), nil)
	ds := twoScreens()
	ds[1].Frame, ds[1].Visible = Rect{-2560, 0, 2560, 1440}, Rect{-2560, 25, 2560, 1415}
	pl, _ := Resolve(s, ds, Size{900, 600})
	if pl.Frame != (Rect{-2400, 370, 1200, 800}) {
		t.Fatalf("rearranged: %+v", pl.Frame)
	}
}

func TestMissingDisplayFallsBackToMainClamped(t *testing.T) {
	s, _ := Capture(Observation{Frame: Rect{1600, 100, 1200, 800}}, twoScreens(), nil)
	pl, ok := Resolve(s, oneScreen(), Size{900, 600})
	if !ok || !pl.Fallback || pl.Matched || pl.Display.ID != "UUID-BUILTIN" {
		t.Fatalf("fallback: %+v", pl)
	}
	vis := oneScreen()[0].Visible
	f := pl.Frame
	if f.W != 1200 || f.H != 800 || f.X < vis.X || f.Y < vis.Y || f.X+f.W > vis.X+vis.W || f.Y+f.H > vis.Y+vis.H {
		t.Fatalf("not on screen at the same size: %+v inside %+v", f, vis)
	}
}

// A window bigger than the only screen left is shrunk to fit, never left hanging off it.
func TestTooBigIsClampedToTheScreen(t *testing.T) {
	s, _ := Capture(Observation{Frame: Rect{1440, -270, 2560, 1400}}, twoScreens(), nil)
	pl, _ := Resolve(s, oneScreen(), Size{900, 600})
	vis := oneScreen()[0].Visible
	if pl.Frame != vis {
		t.Fatalf("clamp: got %+v want %+v", pl.Frame, vis)
	}
}

func TestNeverOffScreenWhateverIsSaved(t *testing.T) {
	for _, s := range []State{
		{Frame: Rect{9000, 9000, 1000, 700}, RelX: 9000, RelY: 9000, DisplayID: "GONE"},
		{Frame: Rect{-9000, -9000, 1000, 700}, RelX: -9000, RelY: -9000, DisplayID: "UUID-BUILTIN"},
		{Frame: Rect{0, 0, 50, 20}, DisplayID: "UUID-BUILTIN"}, // below the minimum
	} {
		pl, ok := Resolve(s, oneScreen(), Size{900, 600})
		vis := oneScreen()[0].Visible
		f := pl.Frame
		if !ok || f.X < vis.X || f.Y < vis.Y || f.X+f.W > vis.X+vis.W || f.Y+f.H > vis.Y+vis.H || f.W < 900 || f.H < 600 {
			t.Fatalf("%+v -> %+v", s, pl)
		}
	}
}

func TestNameMatchOnlyWhenUnambiguous(t *testing.T) {
	s := State{Frame: Rect{1500, 0, 1000, 700}, RelX: 60, DisplayID: "OLD-UUID", DisplayName: "Studio Display"}
	pl, _ := Resolve(s, twoScreens(), Size{900, 600})
	if !pl.Matched || pl.Display.ID != "UUID-STUDIO" {
		t.Fatalf("one display carries the name: %+v", pl)
	}
	ds := append(twoScreens(), Display{ID: "UUID-STUDIO2", Name: "Studio Display", Frame: Rect{4000, 0, 2560, 1440}, Visible: Rect{4000, 25, 2560, 1415}})
	pl, _ = Resolve(s, ds, Size{900, 600})
	if pl.Matched || pl.Display.ID != "UUID-BUILTIN" {
		t.Fatalf("two displays carry the name: it is not a match: %+v", pl)
	}
}

func TestNothingSavedOrEmptyIsNoRestore(t *testing.T) {
	if _, ok := Resolve(State{}, twoScreens(), Size{900, 600}); ok {
		t.Fatal("an empty state restored")
	}
	if _, ok := Resolve(State{Frame: Rect{0, 0, 1000, 700}}, nil, Size{900, 600}); ok {
		t.Fatal("no displays restored")
	}
}

// While maximised or full screen the window's frame is the screen's: the normal frame he had is kept, so un-maximising goes back to it.
func TestMaximisedKeepsTheNormalFrame(t *testing.T) {
	prev, _ := Capture(Observation{Frame: Rect{100, 100, 1100, 700}}, twoScreens(), nil)
	s, _ := Capture(Observation{Frame: Rect{0, 25, 1440, 800}, Zoomed: true}, twoScreens(), &prev)
	if !s.Maximised || s.Frame != prev.Frame {
		t.Fatalf("maximised: %+v", s)
	}
	pl, _ := Resolve(s, twoScreens(), Size{900, 600})
	if !pl.Maximised || pl.Frame != (Rect{100, 100, 1100, 700}) {
		t.Fatalf("restore maximised: %+v", pl)
	}
	f, _ := Capture(Observation{Frame: Rect{0, 0, 1440, 900}, Zoomed: true, Fullscreen: true}, twoScreens(), &prev)
	if !f.Fullscreen || f.Maximised || f.Frame != prev.Frame {
		t.Fatalf("fullscreen: %+v", f)
	}
}

// Maximised on the Studio Display, then it is gone: the normal frame is re-based onto the display that is there.
func TestMaximisedOnAnotherDisplayRebases(t *testing.T) {
	prev, _ := Capture(Observation{Frame: Rect{100, 100, 1100, 700}}, twoScreens(), nil)
	s, _ := Capture(Observation{Frame: Rect{1440, -245, 2560, 1415}, Zoomed: true}, twoScreens(), &prev)
	if s.DisplayID != "UUID-STUDIO" || s.Frame.W != 1100 || s.Frame.H != 700 {
		t.Fatalf("%+v", s)
	}
	vis := twoScreens()[1].Visible
	if s.Frame.X < vis.X || s.Frame.Y < vis.Y {
		t.Fatalf("not on its display: %+v", s.Frame)
	}
}

func TestSaveLoadRoundTripAndBadFile(t *testing.T) {
	p := filepath.Join(t.TempDir(), "x", "window-state.json")
	s, _ := Capture(Observation{Frame: Rect{1600, 100, 1200, 800}}, twoScreens(), nil)
	if err := Save(p, s); err != nil {
		t.Fatal(err)
	}
	g, ok := Load(p)
	if !ok || !Same(g, s) || g.Saved == "" {
		t.Fatalf("round trip: %+v", g)
	}
	if _, err := os.Stat(p + ".tmp"); err == nil {
		t.Fatal("temp file left behind")
	}
	os.WriteFile(p, []byte("{not json"), 0o644)
	if _, ok := Load(p); ok {
		t.Fatal("a corrupt file loaded")
	}
	if _, ok := Load(filepath.Join(t.TempDir(), "none.json")); ok {
		t.Fatal("a missing file loaded")
	}
}

func TestPathIsPerAppInApplicationSupport(t *testing.T) {
	t.Setenv("DIT_WINDOW_STATE_DIR", "")
	t.Setenv("HOME", "/Users/x")
	if p := Path("2T5 DIT+"); p != "/Users/x/Library/Application Support/2T5 DIT+/window-state.json" {
		t.Fatalf("%q", p)
	}
	if Path("2T5 DIT+ Player") == Path("2T5 DIT+") {
		t.Fatal("two apps share a file")
	}
}

// ---- the controller, on a fake window system ----

type fake struct {
	ds     []Display
	obs    Observation
	have   bool
	set    []Rect
	zoomed int
	full   int
}

func (f *fake) Displays() []Display          { return f.ds }
func (f *fake) Observe() (Observation, bool) { return f.obs, f.have }
func (f *fake) SetFrame(r Rect)              { f.set = append(f.set, r); f.obs.Frame = r; f.have = true }
func (f *fake) Zoom()                        { f.zoomed++ }
func (f *fake) ToggleFullscreen()            { f.full++ }

func ctl(t *testing.T, f *fake) (*Controller, *time.Time) {
	c := New("t", Size{900, 600}, f)
	c.Path = filepath.Join(t.TempDir(), "window-state.json")
	now := time.Unix(1_800_000_000, 0)
	c.now = func() time.Time { return now }
	return c, &now
}

func TestControllerSavesOnlyWhenSettled(t *testing.T) {
	f := &fake{ds: twoScreens(), have: true, obs: Observation{Frame: Rect{100, 100, 1100, 700}}}
	c, now := ctl(t, f)
	c.Restore() // nothing saved yet
	c.Poll()
	if _, ok := Load(c.Path); ok {
		t.Fatal("saved on the first look (a drag is not settled)")
	}
	c.Poll()
	s, ok := Load(c.Path)
	if !ok || s.Frame != (Rect{100, 100, 1100, 700}) {
		t.Fatalf("settled: %+v %v", s, ok)
	}
	f.obs.Frame = Rect{150, 120, 1100, 700} // moved
	c.Poll()
	if g, _ := Load(c.Path); g.Frame.X != 100 {
		t.Fatal("a move mid-drag was written")
	}
	c.Poll()
	if g, _ := Load(c.Path); g.Frame.X != 150 {
		t.Fatalf("the settled move was not written: %+v", g)
	}
	*now = now.Add(time.Minute)
	before, _ := os.Stat(c.Path)
	c.Poll()
	c.Poll()
	after, _ := os.Stat(c.Path)
	if !after.ModTime().Equal(before.ModTime()) {
		t.Fatal("rewrote an unchanged state")
	}
}

func TestControllerResizeMaximiseAndQuit(t *testing.T) {
	f := &fake{ds: twoScreens(), have: true, obs: Observation{Frame: Rect{100, 100, 1100, 700}}}
	c, _ := ctl(t, f)
	c.Poll()
	c.Poll()
	f.obs.Frame = Rect{100, 100, 1300, 780} // resized, then quit before it settled
	c.SaveNow()
	if s, _ := Load(c.Path); s.Frame.W != 1300 {
		t.Fatalf("quit did not save the last size: %+v", s)
	}
	f.obs = Observation{Frame: Rect{0, 25, 1440, 800}, Zoomed: true}
	c.SaveNow()
	s, _ := Load(c.Path)
	if !s.Maximised || s.Frame.W != 1300 {
		t.Fatalf("maximised: %+v", s)
	}
}

// A screen goes away (or sleeps): macOS moves the window to the screen that is left. That is not his move: nothing is written for a few seconds, so the Studio Display is not forgotten.
func TestControllerIgnoresTheSystemMovingTheWindowWhenAScreenGoes(t *testing.T) {
	f := &fake{ds: twoScreens(), have: true, obs: Observation{Frame: Rect{1600, 100, 1200, 800}}}
	c, now := ctl(t, f)
	c.Poll()
	c.Poll()
	want, _ := Load(c.Path)
	if want.DisplayID != "UUID-STUDIO" {
		t.Fatalf("setup: %+v", want)
	}
	f.ds = oneScreen()
	f.obs.Frame = Rect{120, 60, 1200, 740}
	for i := 0; i < 4; i++ {
		c.Poll()
	}
	c.SaveNow()
	if got, _ := Load(c.Path); got.DisplayID != "UUID-STUDIO" || got.Frame != want.Frame {
		t.Fatalf("the system's move overwrote the remembered display: %+v", got)
	}
	*now = now.Add(10 * time.Second) // he really works on the one screen now
	f.obs.Frame = Rect{200, 80, 1200, 740}
	c.Poll()
	c.Poll()
	if got, _ := Load(c.Path); got.DisplayID != "UUID-BUILTIN" || got.Frame.X != 200 {
		t.Fatalf("after the wait his own move is saved: %+v", got)
	}
}

func TestControllerRestoreSetsFrameBeforeShowAndHandlesMissingDisplay(t *testing.T) {
	f := &fake{ds: twoScreens(), have: true, obs: Observation{Frame: Rect{1600, 100, 1200, 800}}}
	c, _ := ctl(t, f)
	c.Poll()
	c.Poll()
	// next launch: the Studio Display is not connected
	g := &fake{ds: oneScreen(), have: true}
	c2 := New("t", Size{900, 600}, g)
	c2.Path = c.Path
	if how := c2.Restore(); how != "main-display" {
		t.Fatalf("how: %s", how)
	}
	if len(g.set) != 1 {
		t.Fatalf("frame set %d times", len(g.set))
	}
	vis := oneScreen()[0].Visible
	r := g.set[0]
	if r.W != 1200 || r.H != 800 || r.X < vis.X || r.Y < vis.Y || r.X+r.W > vis.X+vis.W || r.Y+r.H > vis.Y+vis.H {
		t.Fatalf("not on the main display: %+v", r)
	}
	// and with both connected: same display
	h := &fake{ds: twoScreens(), have: true}
	c3 := New("t", Size{900, 600}, h)
	c3.Path = c.Path
	if how := c3.Restore(); how != "same-display" || h.set[0] != (Rect{1600, 100, 1200, 800}) {
		t.Fatalf("%s %+v", how, h.set)
	}
}

func TestControllerRestoresMaximisedAndFullscreen(t *testing.T) {
	f := &fake{ds: twoScreens(), have: true, obs: Observation{Frame: Rect{0, 25, 1440, 800}, Zoomed: true}}
	c, _ := ctl(t, f)
	Save(c.Path, State{Frame: Rect{100, 100, 1100, 700}, DisplayID: "UUID-BUILTIN", RelX: 100, RelY: 100, Maximised: true})
	g := &fake{ds: twoScreens(), have: true}
	c2 := New("t", Size{900, 600}, g)
	c2.Path = c.Path
	if how := c2.Restore(); how != "same-display+maximised" || g.zoomed != 1 || g.full != 0 {
		t.Fatalf("%s zoom=%d full=%d", how, g.zoomed, g.full)
	}
	Save(c.Path, State{Frame: Rect{100, 100, 1100, 700}, DisplayID: "UUID-BUILTIN", RelX: 100, RelY: 100, Fullscreen: true})
	c2.AfterShow()
	if g.full != 1 {
		t.Fatalf("full screen not restored: %d", g.full)
	}
}

func TestControllerNoSavedStateLeavesTheDefaultFrame(t *testing.T) {
	g := &fake{ds: twoScreens(), have: true}
	c, _ := ctl(t, g)
	if how := c.Restore(); how != "none" || len(g.set) != 0 {
		t.Fatalf("%s %v", how, g.set)
	}
}

func TestStartStopDoNotLeakOrPanic(t *testing.T) {
	f := &fake{ds: twoScreens(), have: true, obs: Observation{Frame: Rect{100, 100, 1100, 700}}}
	c, _ := ctl(t, f)
	c.Tick = 5 * time.Millisecond
	c.Start()
	c.Start()
	time.Sleep(60 * time.Millisecond)
	c.Stop()
	c.Stop()
	if _, ok := Load(c.Path); !ok {
		t.Fatal("the ticker never saved")
	}
}
