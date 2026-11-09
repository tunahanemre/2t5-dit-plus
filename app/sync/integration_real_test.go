package main

// Integration against the REAL Python service (server.py in DIT_SYNC_ONLY mode). Skipped unless SYNCPLUS_REAL_PYTHON points at a Python with the DIT+ requirements
// (the test venv): the shell's own tests use the fake service.

import (
	"encoding/json"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"time"
)

func TestRealServiceIdentityTokenAndRoutes(t *testing.T) {
	py := os.Getenv("SYNCPLUS_REAL_PYTHON")
	if py == "" {
		t.Skip("SYNCPLUS_REAL_PYTHON not set")
	}
	server, _ := filepath.Abs("../../server.py")
	dir := t.TempDir()
	c := &Child{Dir: dir, Python: py, Server: server, Plist: filepath.Join(dir, "none.plist"), StopWait: 5 * time.Second, ListenerPIDs: lsofListeners}
	t.Cleanup(c.Stop)
	if err := c.Start(60 * time.Second); err != nil {
		t.Fatalf("real service did not start: %v", err)
	}
	tok := c.Token()
	if tok == "" {
		t.Fatal("no token")
	}
	b, _ := os.ReadFile(c.PortFile())
	port, _ := strconv.Atoi(strings.TrimSpace(string(b)))
	if port == 2560 || port == 2561 || port == 0 {
		t.Fatalf("bad port %d", port)
	}
	get := func(path, token string) (int, string) {
		req, _ := http.NewRequest("GET", "http://127.0.0.1:"+strconv.Itoa(port)+path, nil)
		if token != "" {
			req.Header.Set("X-DIT-Standalone", token)
		}
		r, err := http.DefaultClient.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		defer r.Body.Close()
		body, _ := io.ReadAll(r.Body)
		return r.StatusCode, string(body)
	}
	if code, _ := get("/api/sp/sessions", ""); code != 401 {
		t.Fatalf("no token should be 401, got %d", code)
	}
	code, body := get("/api/sp/sessions", tok)
	if code != 200 {
		t.Fatalf("sessions: %d %s", code, body)
	}
	var d map[string]any
	json.Unmarshal([]byte(body), &d)
	if _, ok := d["sessions"]; !ok {
		t.Fatalf("no sessions key: %s", body)
	}
	if code, _ := get("/api/state", tok); code != 404 {
		t.Fatalf("a DIT+ route must answer 404 in sync-only mode, got %d", code)
	}
	pid := c.Pid()
	c.Stop()
	if pidAlive(pid) {
		t.Fatal("child still alive after Stop")
	}
	for _, n := range []string{"sync-plus.token", "sync-plus.port", "sync-plus.pid"} {
		if _, err := os.Stat(filepath.Join(dir, n)); err == nil {
			t.Fatalf("%s left behind", n)
		}
	}
}
