package main

import (
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// 2026-11-10: on the mini the Player (which assumed port 2560) talked to ANOTHER program there and its window showed the raw JSON {"error": "unauthorized"}.
// The Player now reads the port from this Mac's server plist, checks who answers before it shows anything, and shows a plain page with Try again instead of JSON.

func otherProgram(t *testing.T) *httptest.Server {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(401)
		io.WriteString(w, `{"error": "unauthorized"}`)
	}))
	t.Cleanup(srv.Close)
	return srv
}

func shellFor(t *testing.T, srv *httptest.Server, token string) *Svc {
	dir := t.TempDir()
	tf := filepath.Join(dir, "standalone.token")
	os.WriteFile(tf, []byte(token), 0o600)
	u, _ := url.Parse(srv.URL)
	s := NewShell(u.Port(), "com.2t5.test-not-installed", true, tf)
	s.debounce = 30 * time.Millisecond
	return s
}

func TestAnotherProgramOnThePortIsNeverShownAsRawJSON(t *testing.T) {
	s := shellFor(t, otherProgram(t), "tok")
	w := get(s.Handler(), "GET", "/", "", nil)
	body := w.Body.String()
	if strings.Contains(body, `"error"`) || strings.HasPrefix(strings.TrimSpace(body), "{") {
		t.Fatalf("raw JSON reached the window: %q", body)
	}
	if !strings.Contains(body, "Try again") || !strings.Contains(strings.ToLower(body), "another program") {
		t.Fatalf("the page does not say what is wrong and offer Try again: %q", body)
	}
	if ct := w.Header().Get("Content-Type"); !strings.HasPrefix(ct, "text/html") {
		t.Fatalf("content type %q", ct)
	}
}

func TestAServiceThatRefusesThePageIsAPlainPageNotJSON(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/api/health" {
			io.WriteString(w, `{"ok":true,"version":"0.2.0"}`)
			return
		}
		w.WriteHeader(401) // the DIT+ service itself says no to the page
		io.WriteString(w, `{"error": "unauthorized"}`)
	}))
	defer srv.Close()
	s := shellFor(t, srv, "tok")
	w := get(s.Handler(), "GET", "/standalone.html", "", nil)
	body := w.Body.String()
	if strings.Contains(body, `"error"`) || !strings.Contains(body, "Try again") || !strings.Contains(body, "refused the Player") {
		t.Fatalf("not a plain explanation with Try again: %q", body)
	}
	if w.Code != http.StatusBadGateway {
		t.Fatalf("status %d", w.Code)
	}
}

func TestThePageAndTheTokenPathWorkAgainstTheRealService(t *testing.T) {
	f := newFake(t, "tok-9")
	s, _ := newShell(t, f, "tok-9")
	h := s.Handler()
	if w := get(h, "GET", "/", "", nil); w.Code != 200 || !strings.Contains(w.Body.String(), "player") {
		t.Fatalf("the page did not load: %d %q", w.Code, w.Body.String())
	}
	if w := get(h, "GET", "/api/standalone/playlist", "", nil); w.Code != 200 || !f.saw("GET /api/standalone/playlist tok-9") {
		t.Fatalf("the token path: %d %v", w.Code, f.seen)
	}
}

func writePlist(t *testing.T, home, label, port string) {
	dir := filepath.Join(home, "Library", "LaunchAgents")
	os.MkdirAll(dir, 0o755)
	xml := `<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd"><plist version="1.0"><dict><key>Label</key><string>` + label +
		`</string><key>EnvironmentVariables</key><dict><key>DIT_PORT</key><string>` + port + `</string></dict></dict></plist>`
	os.WriteFile(filepath.Join(dir, label+".plist"), []byte(xml), 0o644)
}

func TestThePortComesFromThisMacsServerPlist(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("DIT_APP_PORT", "")
	if got := ResolvePort("com.2t5.dit-server"); got != "2560" {
		t.Fatalf("no plist: %q", got)
	}
	writePlist(t, home, "com.2t5.dit-server", "2561") // the mini
	if got := ResolvePort("com.2t5.dit-server"); got != "2561" {
		t.Fatalf("the mini's plist says 2561, got %q", got)
	}
	writePlist(t, home, "com.2t5.dit-server", "not-a-port")
	if got := ResolvePort("com.2t5.dit-server"); got != "2560" {
		t.Fatalf("a bad value must fall back, got %q", got)
	}
	writePlist(t, home, "com.2t5.dit-server", "2561")
	t.Setenv("DIT_APP_PORT", "2599")
	if got := ResolvePort("com.2t5.dit-server"); got != "2599" {
		t.Fatalf("the environment wins, got %q", got)
	}
}
