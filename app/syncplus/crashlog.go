package main

import (
	"fmt"
	"os"
	"path/filepath"
	"runtime/debug"
	"strconv"
	"strings"
	"time"
)

// sessionID reads the id the page sent: a JSON number or a numeric string. ok=false (and 0) for anything else.
func sessionID(v any) (int64, bool) {
	switch x := v.(type) {
	case float64:
		return int64(x), x == float64(int64(x))
	case int64:
		return x, true
	case int:
		return int64(x), true
	case string:
		n, err := strconv.ParseInt(strings.TrimSpace(x), 10, 64)
		return n, err == nil
	}
	return 0, false
}

// shellLog appends one line to <dir>/logs/shell.log: what the shell did (start, session set, adds, shutdown). No file names, no secrets. Best effort.
func shellLog(dir, format string, a ...any) {
	if dir == "" {
		return
	}
	_ = os.MkdirAll(filepath.Join(dir, "logs"), 0o700)
	f, err := os.OpenFile(filepath.Join(dir, "logs", "shell.log"), os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0o600)
	if err != nil {
		return
	}
	defer f.Close()
	fmt.Fprintf(f, "%s %s\n", time.Now().Format("2006-01-02 15:04:05"), fmt.Sprintf(format, a...))
}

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
