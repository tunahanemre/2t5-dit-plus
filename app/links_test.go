package main

import (
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// fake server: /api/report/{id}/where names files in a temp reports folder
func linkFixture(t *testing.T) (*App, string) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	rep := filepath.Join(t.TempDir(), "reports", "P")
	os.MkdirAll(rep, 0o755)
	write := func(n, body string) string { p := filepath.Join(rep, n); os.WriteFile(p, []byte(body), 0o644); return p }
	html, js := write("r1.html", "<h1>x</h1>"), write("r1.json", `{"a":1}`)
	mux := http.NewServeMux()
	mux.HandleFunc("/api/report/1/where", func(w http.ResponseWriter, r *http.Request) {
		w.Write([]byte(`{"id":1,"fmt":"html","name":"r1.html","path":"` + html + `"}`))
	})
	mux.HandleFunc("/api/report/2/where", func(w http.ResponseWriter, r *http.Request) {
		w.Write([]byte(`{"id":2,"fmt":"json","name":"r1.json","path":"` + js + `"}`))
	})
	mux.HandleFunc("/api/report/3/where", func(w http.ResponseWriter, r *http.Request) { // a lying answer: not a report path
		w.Write([]byte(`{"id":3,"fmt":"html","name":"passwd.html","path":"/etc/passwd.html"}`))
	})
	s := httptest.NewServer(mux)
	t.Cleanup(s.Close)
	port := s.Listener.Addr().String()[strings.LastIndex(s.Listener.Addr().String(), ":")+1:]
	return NewApp(port, "x", true), home
}

func TestHTMLReportOpensInDefaultViewer(t *testing.T) {
	a, _ := linkFixture(t)
	r := a.openReport(1)
	if !r.OK || r.Action != "opened" || len(a.opened) != 1 || !strings.HasSuffix(a.opened[0][0], "r1.html") {
		t.Fatalf("%+v %v", r, a.opened)
	}
}

func TestJSONIsSavedToDownloadsNeverOverwritingAndCanBeRevealed(t *testing.T) {
	a, home := linkFixture(t)
	r := a.openReport(2)
	if !r.OK || r.Action != "saved" || r.Path != filepath.Join(home, "Downloads", "r1.json") {
		t.Fatalf("%+v", r)
	}
	r2 := a.openReport(2)
	if r2.Path != filepath.Join(home, "Downloads", "r1 (1).json") {
		t.Fatalf("second save overwrote or misnamed: %+v", r2)
	}
	if rv := a.reveal(r.Path); !rv.OK || a.opened[len(a.opened)-1][0] != "-R" {
		t.Fatalf("reveal: %+v %v", rv, a.opened)
	}
}

func TestRevealRefusesAnythingNotOpenedByThisWindow(t *testing.T) {
	a, _ := linkFixture(t)
	if rv := a.reveal("/etc/hosts"); rv.OK || len(a.opened) != 0 {
		t.Fatalf("revealed an arbitrary path: %+v", rv)
	}
}

func TestOpenReportRefusesPathsOutsideReports(t *testing.T) {
	a, _ := linkFixture(t)
	if r := a.openReport(3); r.OK || len(a.opened) != 0 {
		t.Fatalf("%+v", r)
	}
	if r := a.openReport(99); r.OK {
		t.Fatalf("%+v", r)
	}
}

func TestOpenURLAllowList(t *testing.T) {
	a := NewApp("2560", "x", true)
	for _, u := range []string{"/api/job/4/log", "https://2t5.co","https://github.com/sponsors/tunahanemre", "x-apple.systempreferences:com.apple.preference.security", "http://127.0.0.1:2560/api/job/4/log"} {
		if r := a.openURL(u); !r.OK {
			t.Errorf("should open %s: %+v", u, r)
		}
	}
	for _, u := range []string{"", "file:///etc/passwd", "javascript:alert(1)", "http://evil.example/", "http://127.0.0.1:9999/api/x", "http://127.0.0.1:2560/secret", "ftp://x"} {
		if r := a.openURL(u); r.OK {
			t.Errorf("should refuse %s", u)
		}
	}
}

func TestShellEndpointNeedsTheHeaderAndPost(t *testing.T) {
	a := NewApp("2560", "x", true)
	h := httptest.NewServer(a.Handler())
	defer h.Close()
	r, _ := http.Post(h.URL+"/_native/shell", "application/json", strings.NewReader(`{"op":"url","url":"https://2t5.co"}`))
	if r.StatusCode != 403 {
		t.Fatalf("no header: %d", r.StatusCode)
	}
	req, _ := http.NewRequest("POST", h.URL+"/_native/shell", strings.NewReader(`{"op":"url","url":"https://2t5.co"}`))
	req.Header.Set("X-DIT-Native", "1")
	r, _ = http.DefaultClient.Do(req)
	if r.StatusCode != 200 || len(a.opened) != 1 {
		t.Fatalf("%d %v", r.StatusCode, a.opened)
	}
}
