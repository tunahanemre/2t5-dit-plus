package main

import (
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

// NATIVE POST-BODY (2026-11-11): the Wails window hands the handler a body of unknown length (ContentLength -1); ReverseProxy forwarded it chunked and the Python server read it as empty.
// The window's Handler must forward a real Content-Length with the whole body, for every route (API, chooser, /_native).
type lenReader struct{ r io.Reader }

func (l lenReader) Read(p []byte) (int, error) { return l.r.Read(p) } // hides the length, like Wails' stream reader

func TestWindowForwardsPostBodyWithContentLength(t *testing.T) {
	var got struct {
		body, cl, te string
		n            int64
	}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/api/health" {
			w.Write([]byte(`{"ok":true}`))
			return
		}
		b, _ := io.ReadAll(r.Body)
		got.body, got.cl, got.te, got.n = string(b), r.Header.Get("Content-Length"), r.Header.Get("Transfer-Encoding"), r.ContentLength
		w.Write([]byte(`{}`))
	}))
	defer srv.Close()
	a := NewApp(portOf(srv), "x", true)
	h := a.Handler()
	for _, path := range []string{"/api/project", "/api/drive/assign", "/api/settings", "/api/project/active"} {
		body := `{"name":"2026-11-TEST","pad":"` + strings.Repeat("y", 150000) + `"}`
		req := httptest.NewRequest("POST", path, io.NopCloser(lenReader{strings.NewReader(body)}))
		req.ContentLength = -1 // what the scheme handler produces
		req.Header.Set("Content-Type", "application/json")
		h.ServeHTTP(httptest.NewRecorder(), req)
		if got.body != body {
			t.Fatalf("%s: the server received %d bytes, want %d", path, len(got.body), len(body))
		}
		if got.te != "" || got.n != int64(len(body)) {
			t.Fatalf("%s: must be sent with a Content-Length, not chunked (Transfer-Encoding %q, ContentLength %d)", path, got.te, got.n)
		}
		got.body = ""
	}
}

func TestWindowRefusesAnAbsurdBody(t *testing.T) {
	a := NewApp("1", "x", true)
	h := a.Handler()
	req := httptest.NewRequest("POST", "/api/project", io.NopCloser(lenReader{io.LimitReader(zeros{}, maxBody+10)}))
	req.ContentLength = -1
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	if rec.Code != http.StatusRequestEntityTooLarge {
		t.Fatalf("an oversize body must be refused, got %d", rec.Code)
	}
}

type zeros struct{}

func (zeros) Read(p []byte) (int, error) {
	for i := range p {
		p[i] = 'a'
	}
	return len(p), nil
}
