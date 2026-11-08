package main

import (
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func upstream(t *testing.T) (*httptest.Server, string) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/health", func(w http.ResponseWriter, r *http.Request) { w.Write([]byte(`{"ok":true,"version":"0.2.0","role":"node"}`)) })
	mux.HandleFunc("/api/starting", func(w http.ResponseWriter, r *http.Request) { w.Write([]byte("x")) })
	mux.HandleFunc("/stream", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/event-stream")
		fl := w.(http.Flusher)
		w.Write([]byte("data: one\n\n")); fl.Flush()
		time.Sleep(400 * time.Millisecond)
		w.Write([]byte("data: two\n\n")); fl.Flush()
	})
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) { w.Write([]byte("<h1>2T5 DIT page</h1>")) })
	s := httptest.NewServer(mux)
	return s, s.Listener.Addr().String()[strings.LastIndex(s.Listener.Addr().String(), ":")+1:]
}

func TestHealthAndProxyAttachToTheServer(t *testing.T) {
	s, port := upstream(t)
	defer s.Close()
	a := NewApp(port, "x", true)
	m, err := a.Health()
	if err != nil || m["version"] != "0.2.0" {
		t.Fatalf("health: %v %v", m, err)
	}
	if err := a.EnsureServer(time.Second); err != nil {
		t.Fatal(err)
	}
	h := httptest.NewServer(a.Handler())
	defer h.Close()
	r, _ := http.Get(h.URL + "/")
	b, _ := io.ReadAll(r.Body)
	if !strings.Contains(string(b), "2T5 DIT page") {
		t.Fatalf("page not proxied: %s", b)
	}
}

func TestServerSentEventsAreNotBuffered(t *testing.T) {
	s, port := upstream(t)
	defer s.Close()
	h := httptest.NewServer(NewApp(port, "x", true).Handler())
	defer h.Close()
	r, err := http.Get(h.URL + "/stream")
	if err != nil {
		t.Fatal(err)
	}
	defer r.Body.Close()
	start := time.Now()
	buf := make([]byte, 64)
	n, _ := r.Body.Read(buf)
	if !strings.Contains(string(buf[:n]), "one") || time.Since(start) > 300*time.Millisecond {
		t.Fatalf("first event must arrive before the second is produced, got %q after %v", buf[:n], time.Since(start))
	}
}

func TestWhenTheServerIsDownThePageShowsTheRealError(t *testing.T) {
	a := NewApp("1", "x", true) // port 1: nothing listens
	full := fake(map[string]bool{venv: true, srv: true, plst: true}, "") // a Mac with everything: the plain "does not answer" page, not the missing-items page
	a.probe = &full
	err := a.EnsureServer(time.Second)
	if err == nil || !strings.Contains(err.Error(), "does not answer") {
		t.Fatalf("expected the real error, got %v", err)
	}
	h := httptest.NewServer(a.Handler())
	defer h.Close()
	r, _ := http.Get(h.URL + "/")
	b, _ := io.ReadAll(r.Body)
	if r.StatusCode != 502 || !strings.Contains(string(b), "connection refused") || !strings.Contains(string(b), "Try again") {
		t.Fatalf("error page should carry the reason and a retry: %d %s", r.StatusCode, b)
	}
}
