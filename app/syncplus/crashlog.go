package main

import (
	"os"
	"path/filepath"
	"runtime/debug"
)

// keepCrashLog sends the Go runtime's fatal-error report (goroutine dump after "fatal error: unexpected signal", an unrecovered panic) to <dir>/logs/crash.log. An app started from Finder
// has no stderr, and a fatal error exits the process without a macOS crash report, so before this a crash left no trace. Best effort: a failure here never stops the app.
func keepCrashLog(dir string) {
	if dir == "" {
		return
	}
	logs := filepath.Join(dir, "logs")
	if os.MkdirAll(logs, 0o700) != nil {
		return
	}
	f, err := os.OpenFile(filepath.Join(logs, "crash.log"), os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0o600)
	if err != nil {
		return
	}
	if debug.SetCrashOutput(f, debug.CrashOptions{}) != nil {
		f.Close()
	}
}
