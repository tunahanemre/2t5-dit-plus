//go:build darwin

// Package draghook wraps the drag methods of Wails' web view so the Go side hears about a file drag WHILE it is over the window (see draghook_darwin.m).
package draghook

/*
#cgo darwin CFLAGS: -fobjc-arc -Wno-deprecated-declarations
#cgo darwin LDFLAGS: -framework Cocoa -framework WebKit
int dragHookInstall(void);
*/
import "C"

import (
	"strings"
	"sync"
)

var (
	mu sync.RWMutex
	cb func(kind string, x, y int, paths []string)
)

// Install sets the receiver and wraps the web view's drag methods. Safe to call before the window exists (the class is wrapped, not an instance) and more than once. -> whether the web view
// class was found (false: a build without Wails' web view, the receiver is still set).
func Install(fn func(kind string, x, y int, paths []string)) bool {
	mu.Lock()
	cb = fn
	mu.Unlock()
	return C.dragHookInstall() == 1
}

//export goDragEvent
func goDragEvent(kind C.int, x, y C.int, paths *C.char) {
	mu.RLock()
	f := cb
	mu.RUnlock()
	if f == nil {
		return
	}
	k := "update"
	switch int(kind) {
	case 0:
		k = "enter"
	case 2:
		k = "exit"
	}
	var ps []string
	if paths != nil {
		if s := C.GoString(paths); s != "" {
			ps = strings.Split(s, "\n")
		}
	}
	f(k, int(x), int(y), ps)
}
