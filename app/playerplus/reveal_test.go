package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestRevealOnlyShowsWhatTheUserChoseOrOpened(t *testing.T) {
	d := t.TempDir()
	clip := filepath.Join(d, "A001C001.mov")
	os.WriteFile(clip, []byte("x"), 0o600)
	out := filepath.Join(d, "exports")
	os.MkdirAll(out, 0o700)
	exp := filepath.Join(out, "a-proxy.mov")
	os.WriteFile(exp, []byte("x"), 0o600)
	elsewhere := filepath.Join(t.TempDir(), "other.mov")
	os.WriteFile(elsewhere, []byte("x"), 0o600)
	s := &Svc{debounce: time.Hour}
	if s.CanReveal(clip) || s.CanReveal("/etc/passwd") {
		t.Fatal("nothing was chosen yet")
	}
	s.Grant(clip, out)
	for _, ok := range []string{clip, exp, filepath.Join(out, "..", "exports", "a-proxy.mov")} {
		if !s.CanReveal(ok) {
			t.Fatalf("%s was chosen or lies inside what was chosen", ok)
		}
	}
	for _, bad := range []string{"", "relative/path.mov", "-R", "/etc/passwd", elsewhere, filepath.Join(out, "missing.mov"), filepath.Join(out, "..", "..", "etc", "passwd"), exp + "\n/etc/passwd", d + "x"} {
		if s.CanReveal(bad) {
			t.Fatalf("%q must be refused", bad)
		}
	}
	s.Queue(elsewhere) // opened from Finder: it counts too
	if !s.CanReveal(elsewhere) {
		t.Fatal("a file opened from Finder can be revealed")
	}
}

func TestRevealPassesTheEndOfOptionsMarkerBeforeThePath(t *testing.T) {
	a := revealArgv("/Volumes/X/-R weird.mov")
	if strings.Join(a, "|") != "/usr/bin/open|-R|--|/Volumes/X/-R weird.mov" {
		t.Fatalf("%v", a)
	}
}

func TestOpenURLParsesAndAllowsOnlyHttpsWithAHost(t *testing.T) {
	for _, ok := range []string{"https://example.com/decoder", "https://example.com:8443/x?a=b#c"} {
		a, good := openURLArgv(ok)
		if !good || a[0] != "/usr/bin/open" || a[1] != "--" {
			t.Fatalf("%s should pass: %v", ok, a)
		}
	}
	for _, bad := range []string{"", "http://example.com/x", "https://", "https:///path-only", "https://user:pw@example.com/x", "https://exa mple.com/x", "https://example.com/x\n-a", "file:///etc/passwd", "javascript:alert(1)", "-a Calculator", "https:example.com"} {
		if a, good := openURLArgv(bad); good {
			t.Fatalf("%q must be refused: %v", bad, a)
		}
	}
}
