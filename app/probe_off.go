//go:build !nativeprobe

package main

// runProbe exists only in the test build (go build -tags nativeprobe, see tests/native_post_probe.py). The shipped app has no probe mode.
func runProbe(a *App) (int, bool) { return 0, false }
