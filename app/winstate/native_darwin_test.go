//go:build darwin && winstatetest

package winstate

import (
	"runtime"
	"testing"
)

// The real Cocoa layer against a window that is never shown (go test -tags winstatetest ./winstate): display UUIDs and names come back, the coordinate conversion round-trips, and
// a restore of the saved state through the controller puts the hidden window where it was.
func TestCocoaDisplaysAndHiddenWindowRoundTrip(t *testing.T) {
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()
	testMakeWindow()
	n := Cocoa{}
	ds := n.Displays()
	if len(ds) == 0 {
		t.Fatal("no displays")
	}
	mains := 0
	for _, d := range ds {
		if d.ID == "" || d.Frame.W <= 0 || d.Visible.W <= 0 || d.Visible.H > d.Frame.H {
			t.Fatalf("bad display %+v", d)
		}
		if d.Main {
			mains++
		}
		t.Logf("display %q uuid=%s main=%v frame=%+v visible=%+v", d.Name, d.ID, d.Main, d.Frame, d.Visible)
	}
	if mains != 1 {
		t.Fatalf("%d main displays", mains)
	}
	if _, ok := n.Observe(); !ok {
		t.Fatal("the hidden window was not found")
	}
	main, _ := MainDisplay(ds)
	want := Rect{X: main.Visible.X + 40, Y: main.Visible.Y + 30, W: 820, H: 610}
	n.SetFrame(want)
	o, ok := n.Observe()
	if !ok || o.Frame != want || o.Zoomed || o.Fullscreen {
		t.Fatalf("round trip: got %+v want %+v", o, want)
	}
	// through the controller: save what the window is, move it somewhere else, restore
	c := New("t", Size{700, 500}, n)
	c.Path = t.TempDir() + "/window-state.json"
	c.dispKey = DisplaysKey(ds)
	c.Poll()
	c.Poll()
	n.SetFrame(Rect{X: main.Visible.X + 200, Y: main.Visible.Y + 200, W: 700, H: 500})
	if how := c.Restore(); how != "same-display" {
		t.Fatalf("how %s", how)
	}
	if o, _ := n.Observe(); o.Frame != want {
		t.Fatalf("restore: got %+v want %+v", o.Frame, want)
	}
	n.Zoom()
	if o, _ := n.Observe(); !o.Zoomed {
		t.Logf("zoom on a hidden window did not report zoomed (frame %+v): restore of maximised relies on the window being ordered in", o.Frame)
	}
}
