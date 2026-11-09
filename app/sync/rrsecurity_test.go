package main

// Release-review security fixes (fix/rr-security): proxy body handling, ReapStale identity proof, installed-layout discovery.

import (
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
)

func TestProxyRefusesBodiesJSONGoCannotParse(t *testing.T) {
	r := newRig(t)
	h := httptest.NewServer(r.svc.Handler())
	defer h.Close()
	post := func(path, body string) int {
		resp, err := http.Post(h.URL+path, "application/json", strings.NewReader(body))
		if err != nil {
			t.Fatal(err)
		}
		resp.Body.Close()
		return resp.StatusCode
	}
	// Python's json.loads accepts these; Go does not: the grant checks would be skipped, so the proxy must refuse (400), not forward.
	for _, body := range []string{
		`{"session":7,"target":"resolve","export_folder":"/Volumes/Any/Place","x":NaN}`,
		`{"export_folder":"/Volumes/Any/Place","x":Infinity}`,
		`{"paths":["/etc/passwd"],"x":-Infinity}`,
		`[1,2]`,
		`{"a":1} {"paths":["/etc/passwd"]}`,
	} {
		for _, p := range []string{"/api/sp/settings", "/api/sp/export", "/api/sp/track"} {
			if c := post(p, body); c != 400 {
				t.Errorf("%s %q -> %d, want 400", p, body, c)
			}
		}
	}
}

func TestProxyRefusesOversizeBodyWith413(t *testing.T) {
	r := newRig(t)
	h := httptest.NewServer(r.svc.Handler())
	defer h.Close()
	big := `{"keys":["` + strings.Repeat("a", maxBody) + `"]}`
	resp, err := http.Post(h.URL+"/api/sp/names", "application/json", strings.NewReader(big))
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	if resp.StatusCode != 413 {
		t.Fatalf("oversize body -> %d, want 413", resp.StatusCode)
	}
	// a body past the old 256 KiB cut but within the cap goes through whole
	mid := `{"keys":["` + strings.Repeat("a", 300<<10) + `"]}`
	resp, err = http.Post(h.URL+"/api/sp/names", "application/json", strings.NewReader(mid))
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	if resp.StatusCode == 413 || resp.StatusCode == 400 {
		t.Fatalf("a 300 KiB body must be forwarded, got %d", resp.StatusCode)
	}
}

// A pid file that names a live process with the right script name and a dead parent is NOT enough: no proc record of ours = never signalled.
func TestReapStaleNeverSignalsWithoutProof(t *testing.T) {
	dir := t.TempDir()
	srv := filepath.Join(dir, "server.py")
	os.WriteFile(srv, []byte("import time; time.sleep(60)\n"), 0o600)
	py, err := exec.LookPath("python3")
	if err != nil {
		t.Skip("no python3")
	}
	victim := exec.Command(py, srv)
	if err := victim.Start(); err != nil {
		t.Fatal(err)
	}
	defer func() { victim.Process.Kill(); victim.Wait() }()
	c := &Child{Dir: dir, Server: srv, StopWait: 1e9}
	writePid := func() {
		os.WriteFile(c.PidFile(), []byte(`{"pid":`+itoa(victim.Process.Pid)+`,"ppid":999999,"nonce":"n"}`), 0o600)
	}
	writePid()
	if c.ReapStale() || !pidAlive(victim.Process.Pid) {
		t.Fatal("signalled a process without a recorded identity")
	}
	// a record for the same pid but another start time / command line (a reused pid) is refused too
	os.WriteFile(c.ProcFile(), []byte(`{"pid":`+itoa(victim.Process.Pid)+`,"lstart":"Mon Jan  1 00:00:00 2001","command":"`+py+` `+srv+`"}`), 0o600)
	if c.ReapStale() || !pidAlive(victim.Process.Pid) {
		t.Fatal("signalled a process whose start time differs from the record")
	}
	os.WriteFile(c.ProcFile(), []byte(`{"pid":`+itoa(victim.Process.Pid)+`,"lstart":"`+lstartOf(victim.Process.Pid)+`","command":"something else server.py"}`), 0o600)
	if c.ReapStale() || !pidAlive(victim.Process.Pid) {
		t.Fatal("signalled a process whose command line differs from the record")
	}
}

func itoa(n int) string { return strconv.Itoa(n) }

func TestFindRuntimeInstalledAndBundleLayouts(t *testing.T) {
	mk := func(rt string) {
		os.MkdirAll(filepath.Join(rt, "python", "bin"), 0o755)
		os.MkdirAll(filepath.Join(rt, "app"), 0o755)
		os.WriteFile(filepath.Join(rt, "python", "bin", "python3.12"), []byte("x"), 0o755)
		os.WriteFile(filepath.Join(rt, "app", "server.py"), []byte("x"), 0o644)
	}
	home := t.TempDir()
	if findRuntime(home, "") != "" {
		t.Fatal("nothing installed: dev tree expected")
	}
	// the bundle: <DIT+>.app/Contents/Resources/{runtime, 2T5 SYNC+.app/Contents/MacOS/exe}
	res := filepath.Join(t.TempDir(), "2T5 DIT+.app", "Contents", "Resources")
	mk(filepath.Join(res, "runtime"))
	exe := filepath.Join(res, "2T5 SYNC+.app", "Contents", "MacOS", "2T5SyncPlus")
	if got := findRuntime(home, exe); got != filepath.Join(res, "runtime") {
		t.Fatalf("bundle layout: %q", got)
	}
	// the installer's copy wins, and its env carries PYTHONPATH + PYTHONNOUSERSITE
	inst := filepath.Join(home, "Library", "Application Support", "2T5 DIT+", "runtime")
	mk(inst)
	got := findRuntime(home, exe)
	if got != inst {
		t.Fatalf("installed layout: %q", got)
	}
	c := &Child{Dir: t.TempDir(), Runtime: got}
	env := strings.Join(c.BuildEnv(1234), "\n")
	if !strings.Contains(env, "PYTHONNOUSERSITE=1") || !strings.Contains(env, "PYTHONPATH="+filepath.Join(inst, "app")+":"+filepath.Join(inst, "site-packages")) {
		t.Fatalf("env without the runtime paths:\n%s", env)
	}
	if strings.Contains(strings.Join((&Child{Dir: t.TempDir()}).BuildEnv(1), "\n"), "PYTHONPATH") {
		t.Fatal("dev tree must not get PYTHONPATH")
	}
}
