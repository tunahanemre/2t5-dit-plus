package main

import (
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func portOf(s *httptest.Server) string {
	a := s.Listener.Addr().String()
	return a[strings.LastIndex(a, ":")+1:]
}

// The window reads this Mac's own DIT_PORT from the server plist (mini 2561, MacBook 2560); DIT_APP_PORT overrides.
func TestPortComesFromThePlist(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("DIT_APP_PORT", "")
	la := filepath.Join(home, "Library", "LaunchAgents")
	if err := os.MkdirAll(la, 0o755); err != nil {
		t.Fatal(err)
	}
	plist := `<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd"><plist version="1.0"><dict><key>EnvironmentVariables</key><dict><key>DIT_PORT</key><string>2561</string></dict></dict></plist>`
	if err := os.WriteFile(filepath.Join(la, "com.test.dit.plist"), []byte(plist), 0o644); err != nil {
		t.Fatal(err)
	}
	if p := ResolvePort("com.test.dit"); p != "2561" {
		t.Fatalf("plist port: got %q", p)
	}
	if p := ResolvePort("com.test.missing"); p != "2560" {
		t.Fatalf("no plist: got %q", p)
	}
	t.Setenv("DIT_APP_PORT", "9999")
	if p := ResolvePort("com.test.dit"); p != "9999" {
		t.Fatalf("env override: got %q", p)
	}
}

// Another program on the port (a 401 JSON, no "ok") is never loaded into the window: a plain page with the reason and "Try again", never raw JSON.
func TestForeignProgramOnThePortIsNeverShown(t *testing.T) {
	s := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(401)
		w.Write([]byte(`{"error": "unauthorized"}`))
	}))
	defer s.Close()
	a := NewApp(portOf(s), "x", true)
	if _, err := a.Health(); err == nil || !strings.Contains(err.Error(), "another program") {
		t.Fatalf("identity check should refuse it: %v", err)
	}
	if err := a.EnsureServer(time.Second); err == nil {
		t.Fatal("ensure must not report success")
	}
	h := httptest.NewServer(a.Handler())
	defer h.Close()
	req, _ := http.NewRequest("GET", h.URL+"/", nil)
	req.Header.Set("Accept", "text/html")
	r, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	b, _ := io.ReadAll(r.Body)
	if r.StatusCode != 502 || !strings.Contains(string(b), "Try again") || !strings.Contains(string(b), "another program") || strings.Contains(string(b), `"unauthorized"`) && !strings.Contains(string(b), "<main>") {
		t.Fatalf("expected the plain error page: %d %s", r.StatusCode, b)
	}
	r2, _ := http.Get(h.URL + "/api/projects") // API calls are refused too while a foreign program holds the port
	b2, _ := io.ReadAll(r2.Body)
	if r2.StatusCode != 502 || strings.Contains(string(b2), "unauthorized\"}") {
		t.Fatalf("api call must not reach the foreign program: %d %s", r2.StatusCode, b2)
	}
}

// A real DIT+ server is loaded and the page is proxied.
func TestDitServerPassesTheIdentityCheck(t *testing.T) {
	s, port := upstream(t)
	defer s.Close()
	a := NewApp(port, "x", true)
	h := httptest.NewServer(a.Handler())
	defer h.Close()
	req, _ := http.NewRequest("GET", h.URL+"/", nil)
	req.Header.Set("Accept", "text/html")
	r, _ := http.DefaultClient.Do(req)
	b, _ := io.ReadAll(r.Body)
	if r.StatusCode != 200 || !strings.Contains(string(b), "2T5 DIT page") {
		t.Fatalf("%d %s", r.StatusCode, b)
	}
}
