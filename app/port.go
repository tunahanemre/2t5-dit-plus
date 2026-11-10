package main

import (
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
)

// The port is NOT a constant: the mini's DIT+ listens on 2561 (another program owns 2560 there), the MacBook's on 2560. The window reads DIT_PORT from this Mac's own
// server plist, the same way the Player does (app/player/shell.go ResolvePort) and the Dock launcher did. Before 2026-11-10 this app assumed 2560.

// portFromPlist reads EnvironmentVariables.DIT_PORT from the launchd plist. "" when the file or key is missing or the value is not a port.
func portFromPlist(plist string) string {
	out, err := exec.Command("/usr/bin/plutil", "-extract", "EnvironmentVariables.DIT_PORT", "raw", "-o", "-", plist).Output()
	if err != nil {
		return ""
	}
	p := strings.TrimSpace(string(out))
	if n, err := strconv.Atoi(p); err != nil || n < 1 || n > 65535 {
		return ""
	}
	return p
}

// ResolvePort: DIT_APP_PORT, else the port in this Mac's DIT+ server plist, else 2560.
func ResolvePort(label string) string {
	if v := os.Getenv("DIT_APP_PORT"); v != "" {
		return v
	}
	home, _ := os.UserHomeDir()
	if p := portFromPlist(filepath.Join(home, "Library", "LaunchAgents", label+".plist")); p != "" {
		return p
	}
	return "2560"
}
