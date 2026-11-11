//go:build !darwin

package winstate

// Cocoa is not available here: the apps are macOS only, this keeps the package compiling elsewhere.
type Cocoa struct{}

func (Cocoa) Displays() []Display          { return nil }
func (Cocoa) Observe() (Observation, bool) { return Observation{}, false }
func (Cocoa) SetFrame(Rect)                {}
func (Cocoa) Zoom()                        {}
func (Cocoa) ToggleFullscreen()            {}
