package winstate

import (
	"context"
	"time"

	"github.com/wailsapp/wails/v2/pkg/options"
	wruntime "github.com/wailsapp/wails/v2/pkg/runtime"
)

// Attach wires a controller into a Wails app. The window starts HIDDEN; OnStartup puts the frame where it was (the window is not on screen yet, so nothing jumps) and then shows it.
// It never moves the window to another screen by itself and never takes focus beyond what showing a launched app already does. The caller's own OnStartup / OnBeforeClose /
// OnShutdown still run (after ours).
func Attach(o *options.App, c *Controller) {
	o.StartHidden = true
	startup, before, shutdown := o.OnStartup, o.OnBeforeClose, o.OnShutdown
	o.OnStartup = func(ctx context.Context) {
		shown := make(chan struct{})
		go func() { // a failsafe: whatever goes wrong below, the window is never left hidden
			select {
			case <-shown:
			case <-time.After(4 * time.Second):
				wruntime.WindowShow(ctx)
			}
		}()
		c.Restore()
		wruntime.WindowShow(ctx)
		close(shown)
		c.AfterShow()
		c.Start()
		if startup != nil {
			startup(ctx)
		}
	}
	o.OnBeforeClose = func(ctx context.Context) bool {
		c.SaveNow()
		if before != nil {
			return before(ctx)
		}
		return false
	}
	o.OnShutdown = func(ctx context.Context) {
		c.SaveNow()
		c.Stop()
		if shutdown != nil {
			shutdown(ctx)
		}
	}
}
