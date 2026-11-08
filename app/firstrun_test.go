package main

import (
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func bundleApp(t *testing.T) *App {
	t.Helper()
	a := NewApp("1", "test.label", false)
	a.bundle = "/nonexistent/Fake.app"
	a.home = t.TempDir()
	return a
}

func TestFirstRunOffersSetupAndNeverBrewOrInstallSh(t *testing.T) {
	a := bundleApp(t)
	if need, repair := a.SetupNeeded(); !need || repair {
		t.Fatalf("a clean home must need first-run setup: %v %v", need, repair)
	}
	h := httptest.NewServer(a.Handler())
	defer h.Close()
	r, _ := http.Get(h.URL + "/")
	b, _ := io.ReadAll(r.Body)
	s := string(b)
	if r.StatusCode != 503 || !strings.Contains(s, "Set up 2T5 DIT+") || !strings.Contains(s, "/_native/install") {
		t.Fatalf("expected the consent screen: %d %s", r.StatusCode, s)
	}
	if strings.Contains(s, "brew") || strings.Contains(s, "install.sh") {
		t.Fatalf("a built app must not send people to brew or install.sh: %s", s)
	}
}

func TestEnsureServerSaysNotSetUpInsteadOfALaunchdIOError(t *testing.T) {
	a := bundleApp(t)
	err := a.EnsureServer(0)
	if err == nil || !strings.Contains(err.Error(), "has not been set up") {
		t.Fatalf("got %v", err)
	}
}

func TestNoSetupScreenOnceTheServiceEntryExists(t *testing.T) {
	a := bundleApp(t)
	p := a.plistPath()
	os.MkdirAll(filepath.Dir(p), 0o755)
	os.WriteFile(p, []byte("x"), 0o644)
	// status cannot run (the fake bundle has no Python): do not ask again, show the server's own reason
	if need, _ := a.SetupNeeded(); need {
		t.Fatal("must not nag when the entry exists and the state cannot be read")
	}
}

func TestInstallEndpointOnlyPostAndReportsTheRealError(t *testing.T) {
	a := bundleApp(t)
	a.installFn = func() ([]byte, error) {
		return []byte(`{"ok": false, "error": "macOS is running this app from a temporary read-only copy"}`), errors.New("exit 2")
	}
	h := httptest.NewServer(a.Handler())
	defer h.Close()
	r, _ := http.Get(h.URL + "/_native/install")
	if r.StatusCode != 403 {
		t.Fatalf("GET must be refused: %d", r.StatusCode)
	}
	r, _ = http.Post(h.URL+"/_native/install", "text/plain", nil)
	b, _ := io.ReadAll(r.Body)
	if r.StatusCode != 500 || !strings.Contains(string(b), "temporary read-only copy") {
		t.Fatalf("%d %s", r.StatusCode, b)
	}
}

func TestInstallEndpointRefusesWhenSetupIsNotNeeded(t *testing.T) {
	a := bundleApp(t)
	p := a.plistPath()
	os.MkdirAll(filepath.Dir(p), 0o755)
	os.WriteFile(p, []byte("x"), 0o644) // the service entry exists and its state cannot be read: not "needed"
	called := false
	a.installFn = func() ([]byte, error) { called = true; return []byte("{}"), nil }
	h := httptest.NewServer(a.Handler())
	defer h.Close()
	r, _ := http.Post(h.URL+"/_native/install", "text/plain", nil)
	b, _ := io.ReadAll(r.Body)
	if r.StatusCode != 409 || called || !strings.Contains(string(b), "already set up") {
		t.Fatalf("a second press must not restart the service: %d called=%v %s", r.StatusCode, called, b)
	}
}

func TestInstallEndpointRefusesWhileAnOffloadIsRunning(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Write([]byte(`{"ok":true,"running":[{"id":7}]}`))
	}))
	defer srv.Close()
	a := bundleApp(t)
	a.port = strings.TrimPrefix(srv.URL, "http://127.0.0.1:")
	called := false
	a.installFn = func() ([]byte, error) { called = true; return []byte("{}"), nil }
	h := httptest.NewServer(a.Handler())
	defer h.Close()
	r, _ := http.Post(h.URL+"/_native/install", "text/plain", nil)
	b, _ := io.ReadAll(r.Body)
	if r.StatusCode != 409 || called || !strings.Contains(string(b), "copying right now") {
		t.Fatalf("setup must wait for the offload: %d called=%v %s", r.StatusCode, called, b)
	}
}

func TestSourceCheckoutIsNotAskedToSetUp(t *testing.T) {
	a := NewApp("1", "x", false)
	a.bundle = ""
	if need, _ := a.SetupNeeded(); need {
		t.Fatal("only a built app has a first run")
	}
}
