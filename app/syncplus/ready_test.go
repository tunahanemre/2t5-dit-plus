package main

import (
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"2t5-dit-app/sa"
)

// the window asks for the page while the service is still starting. Child.Running() is already true then (the process exists), but nothing listens yet; the shell used to dial
// the port anyway and show "The Sync+ service does not answer / connection refused". It must wait for the start in flight and never show the error page for a service that comes up in time.
func TestWindowWaitsForALateService(t *testing.T) {
	l, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	port := l.Addr().(*net.TCPAddr).Port
	l.Close() // nobody listens until the fake service "finishes loading"

	var running atomic.Bool
	var srv *httptest.Server
	s := NewSvc(&sa.Child{Port: port, Dir: t.TempDir()})
	s.runningFn = running.Load
	s.startFn = func(time.Duration) error {
		running.Store(true) // like Child.Start: the process exists and the port is chosen at once ...
		time.Sleep(600 * time.Millisecond)
		ln, err := net.Listen("tcp", fmt.Sprintf("127.0.0.1:%d", port)) // ... but the listener comes late
		if err != nil {
			return err
		}
		srv = httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { io.WriteString(w, "SYNC+ PAGE") }))
		srv.Listener.Close()
		srv.Listener = ln
		srv.Start()
		return nil
	}
	defer func() {
		if srv != nil {
			srv.Close()
		}
	}()

	go s.EnsureService(5 * time.Second) // the shell's own start at launch
	time.Sleep(100 * time.Millisecond)  // the page request arrives while it is starting
	win := httptest.NewServer(s.Handler())
	defer win.Close()
	resp, err := http.Get(win.URL + "/")
	if err != nil {
		t.Fatal(err)
	}
	b, _ := io.ReadAll(resp.Body)
	resp.Body.Close()
	if resp.StatusCode != 200 || !strings.Contains(string(b), "SYNC+ PAGE") || strings.Contains(string(b), "does not answer") {
		t.Fatalf("the window got the error page: %d %.200s", resp.StatusCode, b)
	}
}

// A real failure still ends in the error page after the bounded wait.
func TestAServiceThatNeverComesUpStillShowsTheErrorPage(t *testing.T) {
	s := NewSvc(&sa.Child{Port: 1, Dir: t.TempDir()})
	s.readyWait = 300 * time.Millisecond
	s.runningFn = func() bool { return false }
	s.startFn = func(time.Duration) error { return fmt.Errorf("could not start the Sync+ service") }
	win := httptest.NewServer(s.Handler())
	defer win.Close()
	resp, err := http.Get(win.URL + "/")
	if err != nil {
		t.Fatal(err)
	}
	b, _ := io.ReadAll(resp.Body)
	resp.Body.Close()
	if resp.StatusCode != 502 || !strings.Contains(string(b), "does not answer") {
		t.Fatalf("expected the error page: %d %.200s", resp.StatusCode, b)
	}
}
