package main

import (
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"
)

func init() {
	os.Setenv("DIT_NO_GUI_OPEN", "1")
	os.Setenv("DIT_NO_MACOS_NOTIFY", "1")
}

func fakeChild(t *testing.T, mode string) *Child {
	t.Helper()
	py, err := exec.LookPath("python3")
	if err != nil {
		t.Skip("no python3")
	}
	dir := t.TempDir()
	if mode != "" {
		os.WriteFile(filepath.Join(dir, "fake-mode"), []byte(mode), 0o600)
	}
	abs, _ := filepath.Abs("testdata/fake_service.py")
	c := &Child{Dir: dir, Python: py, Server: abs, Plist: filepath.Join(dir, "none.plist"), StopWait: 3 * time.Second, ListenerPIDs: lsofListeners}
	t.Cleanup(c.Stop)
	return c
}

// ---- X1: the scrubbed environment ----
func TestScrubbedEnvOnlyAllowedVariables(t *testing.T) {
	t.Setenv("DIT_PEER", "http://evil")
	t.Setenv("DIT_ROLE", "primary")
	t.Setenv("DIT_PAGE_TOKEN", "secret")
	t.Setenv("DIT_REPL_TOKEN_FILE", "/x")
	t.Setenv("TELEGRAM_TOKEN", "y")
	plist := filepath.Join(t.TempDir(), "g.plist")
	os.WriteFile(plist, []byte(`<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd"><plist version="1.0"><dict><key>EnvironmentVariables</key><dict>
<key>DIT_EXCLUDED_VOLUMES</key><string>Excluded One,Off Limits</string><key>DIT_EXCLUDED_UUIDS</key><string>AAA</string><key>DIT_SYSTEM_VOLUMES</key><string>Drive Copy</string><key>DIT_DRIVE_COPY_VOLUME</key><string>Drive Copy</string><key>DIT_PEER</key><string>http://nope</string><key>DIT_ROLE</key><string>primary</string></dict></dict></plist>`), 0o600)
	c := fakeChild(t, "")
	c.Plist = plist
	if err := c.Start(15 * time.Second); err != nil {
		t.Fatal(err)
	}
	b, err := os.ReadFile(filepath.Join(c.Dir, "fake-env.json"))
	if err != nil {
		t.Fatal(err)
	}
	var env map[string]string
	json.Unmarshal(b, &env)
	allowed := map[string]bool{"PATH": true, "HOME": true, "LANG": true, "DIT_SYNC_ONLY": true, "DIT_DATA": true, "DIT_STATE_DIR": true, "DIT_DB_PATH": true, "DIT_STANDALONE_DIR": true,
		"DIT_PORT": true, "DIT_BIND_TAILNET": true, "DIT_NO_GUI_OPEN": true, "DIT_NO_MACOS_NOTIFY": true, "DIT_PARENT_PID": true,
		"DIT_EXCLUDED_VOLUMES": true, "DIT_EXCLUDED_UUIDS": true, "DIT_SYSTEM_VOLUMES": true, "DIT_DRIVE_COPY_VOLUME": true,
		"LC_CTYPE": true, "__CF_USER_TEXT_ENCODING": true} // python/macOS add the last two themselves
	for _, kv := range c.BuildEnv(1234) { // what the shell itself builds: strictly the allowed set
		k := strings.SplitN(kv, "=", 2)[0]
		if !allowed[k] {
			t.Errorf("BuildEnv puts %s in the child environment", k)
		}
	}
	for k := range env {
		if strings.HasPrefix(k, "PYENV") || k == "PWD" || k == "SHLVL" || k == "_" || k == "OLDPWD" { // added by the python shim / its shell, not by SYNC+
			continue
		}
		if !allowed[k] {
			t.Errorf("variable %s leaked into the child environment", k)
		}
	}
	if env["DIT_SYNC_ONLY"] != "1" || env["DIT_BIND_TAILNET"] != "0" || env["DIT_EXCLUDED_VOLUMES"] != "Excluded One,Off Limits" || env["DIT_DRIVE_COPY_VOLUME"] != "Drive Copy" {
		t.Errorf("bad values: %v", env)
	}
	for _, k := range []string{"DIT_DATA", "DIT_STATE_DIR", "DIT_DB_PATH", "DIT_STANDALONE_DIR"} {
		if !strings.HasPrefix(env[k], c.Dir) {
			t.Errorf("%s=%s is outside the SYNC+ folder %s", k, env[k], c.Dir)
		}
	}
	if _, bad := env["DIT_PEER"]; bad {
		t.Error("DIT_PEER must never reach the child, even from the plist")
	}
}

func TestEphemeralPortNeverLive(t *testing.T) {
	n := 0
	old := listenPort
	listenPort = func() (int, error) {
		n++
		switch n {
		case 1:
			return 2560, nil
		case 2:
			return 2561, nil
		}
		return 49321, nil
	}
	defer func() { listenPort = old }()
	p, err := pickPort()
	if err != nil || p != 49321 {
		t.Fatalf("got %d %v", p, err)
	}
	listenPort = old
	for i := 0; i < 20; i++ {
		p, _ := pickPort()
		if p == 2560 || p == 2561 || p < 1024 {
			t.Fatalf("bad port %d", p)
		}
	}
}

func TestStartProvesIdentityThenTokenAndStopDeletesFiles(t *testing.T) {
	c := fakeChild(t, "")
	if err := c.Start(15 * time.Second); err != nil {
		t.Fatal(err)
	}
	if c.Token() == "" || c.Port == 2560 || c.Port == 2561 {
		t.Fatalf("token %q port %d", c.Token(), c.Port)
	}
	pid := c.Pid()
	c.Stop()
	for _, f := range []string{c.TokenFile(), c.PortFile(), c.PidFile()} {
		if _, err := os.Stat(f); err == nil {
			t.Errorf("%s still there after Stop", f)
		}
	}
	if pidAlive(pid) && !isZombie(pid) {
		t.Error("child still alive after Stop")
	}
}

func TestOldBuildIsKilledWithPlainMessage(t *testing.T) {
	c := fakeChild(t, "old")
	err := c.Start(15 * time.Second)
	if err == nil || err.Error() != msgOlder {
		t.Fatalf("want the plain older-service message, got %v", err)
	}
	if pid := c.Pid(); pid != 0 {
		t.Errorf("child pid kept: %d", pid)
	}
}

func TestForeignListenerGetsNoToken(t *testing.T) {
	c := fakeChild(t, "badnonce")
	err := c.Start(15 * time.Second)
	if err == nil || !strings.Contains(err.Error(), "not the SYNC+ service") {
		t.Fatalf("want a refusal, got %v", err)
	}
	if c.Token() != "" {
		t.Error("the token file must be gone and never read")
	}
}

func TestListenerNotOurPidIsRefused(t *testing.T) {
	c := fakeChild(t, "")
	c.ListenerPIDs = func(int) ([]int, error) { return []int{1}, nil }
	if err := c.Start(15 * time.Second); err == nil || !strings.Contains(err.Error(), "another program") {
		t.Fatalf("got %v", err)
	}
}

func TestNotSetUpMessage(t *testing.T) {
	c := &Child{Dir: t.TempDir(), Python: "/nonexistent/python", Server: "/nonexistent/server.py"}
	if err := c.Start(time.Second); err == nil || err.Error() != msgNotSetUp {
		t.Fatalf("got %v", err)
	}
}

func TestChildExitsWhenParentDies(t *testing.T) {
	parent := exec.Command("/bin/sleep", "60")
	if err := parent.Start(); err != nil {
		t.Fatal(err)
	}
	c := fakeChild(t, "")
	c.Parent = parent.Process.Pid
	if err := c.Start(15 * time.Second); err != nil {
		t.Fatal(err)
	}
	pid := c.Pid()
	parent.Process.Kill()
	parent.Wait()
	deadline := time.Now().Add(6 * time.Second)
	for time.Now().Before(deadline) && pidAlive(pid) && !isZombie(pid) {
		time.Sleep(100 * time.Millisecond)
	}
	if pidAlive(pid) && !isZombie(pid) {
		t.Fatal("the child outlived its parent")
	}
}

func TestStalePidReapedByExactPid(t *testing.T) {
	parent := exec.Command("/bin/sleep", "60")
	parent.Start()
	c := fakeChild(t, "immortal")
	c.Parent = parent.Process.Pid
	if err := c.Start(15 * time.Second); err != nil {
		t.Fatal(err)
	}
	pid := c.Pid()
	// an unrelated process with a similar life must be left alone
	bystander := exec.Command("/bin/sleep", "60")
	bystander.Start()
	defer func() { bystander.Process.Kill(); bystander.Wait() }()
	if c.ReapStale() {
		t.Fatal("must not reap while the parent is alive")
	}
	parent.Process.Kill()
	parent.Wait()
	// a second shell instance (no cmd of its own) finds the stale service through the pid file
	other := &Child{Dir: c.Dir, Python: c.Python, Server: c.Server, StopWait: 3 * time.Second}
	if !other.ReapStale() {
		t.Fatal("stale service was not reaped")
	}
	deadline := time.Now().Add(5 * time.Second)
	for time.Now().Before(deadline) && pidAlive(pid) && !isZombie(pid) {
		time.Sleep(50 * time.Millisecond)
	}
	if pidAlive(pid) && !isZombie(pid) {
		t.Fatal("stale pid still alive")
	}
	if !pidAlive(bystander.Process.Pid) {
		t.Fatal("an unrelated process was killed")
	}
}

func TestReapStaleIgnoresForeignPidInFile(t *testing.T) {
	c := &Child{Dir: t.TempDir(), Server: "/x/server.py", StopWait: time.Second}
	by := exec.Command("/bin/sleep", "60")
	by.Start()
	defer func() { by.Process.Kill(); by.Wait() }()
	b, _ := json.Marshal(map[string]any{"pid": by.Process.Pid, "ppid": 999999})
	os.WriteFile(c.PidFile(), b, 0o600)
	if c.ReapStale() || !pidAlive(by.Process.Pid) {
		t.Fatal("a process whose command line is not our server must not be killed")
	}
}

// ---- single instance hand-over ----
func TestSecondInstancePaths(t *testing.T) {
	got := pathsFromArgs([]string{"/Applications/2T5 SYNC+.app/x", "-psn_0_1", "relative.mov", "/Volumes/CARD1/A.mov"})
	if len(got) != 2 || got[1] != "/Volumes/CARD1/A.mov" {
		t.Fatalf("%v", got)
	}
}

// ---- drops, queue, proxy ----
type fakeTimers struct {
	mu sync.Mutex
	fs []func()
	ds []time.Duration
}

func (f *fakeTimers) after(d time.Duration, fn func()) *time.Timer {
	f.mu.Lock()
	f.fs = append(f.fs, fn)
	f.ds = append(f.ds, d)
	f.mu.Unlock()
	return time.NewTimer(time.Hour)
}
func (f *fakeTimers) fire(i int) { f.mu.Lock(); fn := f.fs[i]; f.mu.Unlock(); fn() }

type rig struct {
	svc   *Svc
	srv   *httptest.Server
	mu    sync.Mutex
	posts []map[string]any
	seen  []string
	events []string
	evData []any
	tim   *fakeTimers
}

func newRig(t *testing.T) *rig {
	r := &rig{tim: &fakeTimers{}}
	r.srv = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, q *http.Request) {
		r.mu.Lock()
		defer r.mu.Unlock()
		r.seen = append(r.seen, q.Method+" "+q.URL.Path+" tok="+q.Header.Get(tokenHeader))
		if q.Header.Get(tokenHeader) != "tok1" && strings.HasPrefix(q.URL.Path, "/api/sp/") {
			w.WriteHeader(401)
			io.WriteString(w, `{"error":"token required"}`)
			return
		}
		if q.Method == "POST" {
			var m map[string]any
			json.NewDecoder(q.Body).Decode(&m)
			m["_path"] = q.URL.Path
			r.posts = append(r.posts, m)
			if ps, _ := m["paths"].([]any); len(ps) > 0 && m["confirm_drive_mirror"] == nil {
				if s0, _ := ps[0].(string); strings.Contains(s0, "GoogleDriveACCOUNT") { // the service asks once about a Google Drive folder
					io.WriteString(w, `{"needs_confirm":"drive_mirror","root":"`+s0+`","message":"This folder is on Google Drive. Reading it may download its files first. Read it anyway?"}`)
					return
				}
			}
			io.WriteString(w, `{"batch":"b1"}`)
			return
		}
		if strings.HasPrefix(q.URL.Path, "/api/sp/export/") {
			io.WriteString(w, `{"state":"done","files":[{"name":"a.xml","path":"/out/a.xml"}]}`)
			return
		}
		if q.URL.Path == "/api/sp/settings" {
			io.WriteString(w, `{"export_folder":"/saved/folder"}`)
			return
		}
		w.WriteHeader(404)
	}))
	t.Cleanup(r.srv.Close)
	port := 0
	_, p, _ := strings.Cut(strings.TrimPrefix(r.srv.URL, "http://"), ":")
	for _, ch := range p {
		port = port*10 + int(ch-'0')
	}
	c := &Child{Dir: t.TempDir(), Port: port}
	os.WriteFile(c.TokenFile(), []byte("tok1"), 0o600)
	// the child is "running": a closed-open done channel
	c.done = make(chan struct{})
	r.svc = NewSvc(c)
	r.svc.ready.Store(true) // this fake child stands for one that already proved itself
	r.svc.afterFunc = r.tim.after
	r.svc.newID = func() string { return "d" + string(rune('0'+len(r.evData))) }
	r.svc.notify = func(ev string, data any) {
		r.mu.Lock()
		r.events = append(r.events, ev)
		r.evData = append(r.evData, data)
		r.mu.Unlock()
	}
	r.svc.session = 7
	return r
}

func (r *rig) lastPost(t *testing.T) map[string]any {
	r.mu.Lock()
	defer r.mu.Unlock()
	if len(r.posts) == 0 {
		t.Fatal("no POST reached the service")
	}
	return r.posts[len(r.posts)-1]
}

func TestDroppedEmitsCountsAndPlaceDropTargets(t *testing.T) {
	r := newRig(t)
	dir := t.TempDir()
	os.MkdirAll(filepath.Join(dir, "folder"), 0o755)
	paths := []string{filepath.Join(dir, "a.mov"), filepath.Join(dir, "b.mp4"), filepath.Join(dir, "s.wav"), filepath.Join(dir, "folder"), filepath.Join(dir, "x.txt")}
	id := r.svc.Dropped(120, 340, paths)
	r.mu.Lock()
	ev := r.evData[0].(map[string]any)
	r.mu.Unlock()
	if ev["x"] != 120 || ev["y"] != 340 || ev["nVideo"] != 2 || ev["nSound"] != 1 || ev["nFolder"] != 1 || ev["dropId"] != id {
		t.Fatalf("event %v", ev)
	}
	if _, has := ev["paths"]; has {
		t.Fatal("the page must never be given the paths")
	}
	if r.tim.ds[0] != 1500*time.Millisecond {
		t.Fatalf("auto fallback delay %v", r.tim.ds[0])
	}
	out, err := r.svc.PlaceDrop(id, map[string]any{"track_id": "video|A cam"})
	if err != nil || out["batch"] != "b1" {
		t.Fatalf("%v %v", out, err)
	}
	p := r.lastPost(t)
	tg, _ := p["target"].(map[string]any)
	if tg["track_id"] != "video|A cam" || p["session"] != float64(7) || len(p["paths"].([]any)) != 5 {
		t.Fatalf("post %v", p)
	}
	if _, err := r.svc.PlaceDrop(id, "auto"); err == nil {
		t.Fatal("a drop id works once")
	}
	if _, err := r.svc.PlaceDrop("made-up", "auto"); err == nil {
		t.Fatal("an id the shell did not make must be refused")
	}
	for _, tgt := range []any{"new-video", "new-sound", "auto"} {
		id := r.svc.Dropped(1, 1, paths[:1])
		r.svc.PlaceDrop(id, tgt)
		if r.lastPost(t)["target"] != tgt {
			t.Fatalf("target %v", tgt)
		}
	}
	id = r.svc.Dropped(1, 1, paths[:1])
	r.svc.PlaceDrop(id, "rm -rf") // a bad target never loses the files: auto
	if r.lastPost(t)["target"] != "auto" {
		t.Fatal("bad target must become auto")
	}
}

func TestDropFallsBackToAutoAfterTimer(t *testing.T) {
	r := newRig(t)
	r.svc.Dropped(5, 5, []string{"/Volumes/X/a.mov"})
	n := len(r.tim.fs)
	r.tim.fire(n - 1) // the 1.5 s timer
	if r.lastPost(t)["target"] != "auto" {
		t.Fatal("no answer = auto")
	}
	// the page answering late is refused
	if _, err := r.svc.PlaceDrop("d0", "new-video"); err == nil {
		t.Fatal("a drop already placed by the timer must not be placeable again")
	}
}

func TestQueueOfTenFilesIsOneAdd(t *testing.T) {
	r := newRig(t)
	for i := 0; i < 10; i++ {
		r.svc.Queue("/Volumes/X/clip" + string(rune('0'+i)) + ".mov")
	}
	r.tim.fire(len(r.tim.fs) - 1) // only the last debounce timer fires
	r.mu.Lock()
	n := len(r.posts)
	r.mu.Unlock()
	if n != 1 {
		t.Fatalf("%d adds", n)
	}
	if got := r.lastPost(t)["paths"].([]any); len(got) != 10 {
		t.Fatalf("%d paths", len(got))
	}
}

func TestProxyAddsTokenAndRefusesPageMadePaths(t *testing.T) {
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
	if c := post("/api/sp/add", `{"session":7,"paths":["/etc/passwd"],"target":"auto"}`); c != 403 {
		t.Fatalf("ungranted path: %d", c)
	}
	if c := post("/api/sp/track", `{"paths":["/etc/passwd"]}`); c != 403 {
		t.Fatalf("paths on another route: %d", c)
	}
	r.svc.Grant("/Volumes/X/a.mov")
	if c := post("/api/sp/add", `{"session":7,"paths":["/Volumes/X/a.mov"],"target":"auto"}`); c != 200 {
		t.Fatalf("granted path: %d", c)
	}
	if c := post("/api/sp/add", `{"session":7,"paths":["/Volumes/X/a.mov"],"target":"auto"}`); c != 403 {
		t.Fatalf("a grant is single use: %d", c)
	}
	if c := post("/api/sp/export", `{"session":7,"target":"resolve","folder":"/home/x/Desktop"}`); c != 403 {
		t.Fatalf("ungranted folder: %d", c)
	}
	r.svc.Grant("/home/x/Out")
	if c := post("/api/sp/export", `{"session":7,"target":"resolve","folder":"/home/x/Out"}`); c != 200 {
		t.Fatalf("granted folder: %d", c)
	}
	if c := post("/api/sp/export", `{"session":7,"target":"resolve","folder":"/saved/folder"}`); c != 200 {
		t.Fatalf("the saved export folder is allowed: %d", c)
	}
	// a token sent by the page is replaced, and a non-plain address is refused
	req, _ := http.NewRequest("GET", h.URL+"/api/sp/lanes?session=7", nil)
	req.Header.Set(tokenHeader, "attacker")
	resp, _ := http.DefaultClient.Do(req)
	resp.Body.Close()
	r.mu.Lock()
	last := r.seen[len(r.seen)-1]
	r.mu.Unlock()
	if !strings.HasSuffix(last, "tok=tok1") {
		t.Fatalf("service saw %q", last)
	}
	for _, bad := range []string{"/api/sp//add", "/api/sp/../sp/add", "/api/sp/a%2fb"} {
		resp, err := http.Get(h.URL + bad)
		if err != nil {
			continue
		}
		resp.Body.Close()
		if resp.StatusCode != 400 && resp.StatusCode != 404 {
			t.Errorf("%s -> %d", bad, resp.StatusCode)
		}
	}
	// a non-/api/sp address never carries the token
	resp, _ = http.Get(h.URL + "/sync-plus.html")
	b, _ := io.ReadAll(resp.Body)
	resp.Body.Close()
	if resp.StatusCode != 200 || !strings.Contains(string(b), "2T5 SYNC+") {
		t.Fatalf("placeholder %d %s", resp.StatusCode, b)
	}
}

func TestProxyRetriesOnceOn401WithFreshToken(t *testing.T) {
	r := newRig(t)
	r.svc.token = "stale"
	h := httptest.NewServer(r.svc.Handler())
	defer h.Close()
	resp, _ := http.Get(h.URL + "/api/sp/settings")
	b, _ := io.ReadAll(resp.Body)
	resp.Body.Close()
	if resp.StatusCode != 200 || !strings.Contains(string(b), "export_folder") {
		t.Fatalf("%d %s", resp.StatusCode, b)
	}
}

func TestRevealOnlyExportedFiles(t *testing.T) {
	r := newRig(t)
	n := &Shell{sh: r.svc}
	if n.Reveal("/out/a.xml") {
		t.Fatal("not exported yet")
	}
	h := httptest.NewServer(r.svc.Handler())
	defer h.Close()
	resp, _ := http.Get(h.URL + "/api/sp/export/e1")
	io.Copy(io.Discard, resp.Body)
	resp.Body.Close()
	if !n.Reveal("/out/a.xml") {
		t.Fatal("exported file must be revealable (DIT_NO_GUI_OPEN keeps Finder closed)")
	}
	if n.Reveal("/etc/passwd") || n.Reveal("/out/../etc/passwd") {
		t.Fatal("any other path is ignored")
	}
}

func TestRemoveDataDeletesOnlyContents(t *testing.T) {
	parent := t.TempDir()
	dir := filepath.Join(parent, "2T5 SYNC+")
	os.MkdirAll(filepath.Join(dir, "cache"), 0o700)
	os.WriteFile(filepath.Join(dir, "sync-plus.db"), []byte("x"), 0o600)
	outside := filepath.Join(parent, "keep.txt")
	os.WriteFile(outside, []byte("keep"), 0o600)
	os.Symlink(outside, filepath.Join(dir, "link"))
	s := NewSvc(&Child{Dir: dir})
	removed, err := s.RemoveData()
	if err != nil || len(removed) != 3 {
		t.Fatalf("%v %v", removed, err)
	}
	if _, err := os.Stat(outside); err != nil {
		t.Fatal("a symlink target outside the folder was touched")
	}
	if ents, _ := os.ReadDir(dir); len(ents) != 0 {
		t.Fatal("folder not empty")
	}
	if _, err := (&Svc{child: &Child{Dir: "/"}}).RemoveData(); err == nil {
		t.Fatal("must refuse /")
	}
	if _, err := (&Svc{child: &Child{Dir: parent}}).RemoveData(); err == nil {
		t.Fatal("must refuse a folder not called 2T5 SYNC+")
	}
}

// 2026-11-10: a service that refuses the window's page must never show raw JSON in the window (the Player showed {"error": "unauthorized"}).
func TestAServiceThatRefusesThePageIsAPlainPageNotJSON(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, q *http.Request) {
		w.WriteHeader(401)
		io.WriteString(w, `{"error": "unauthorized"}`)
	}))
	defer srv.Close()
	port := 0
	_, p, _ := strings.Cut(strings.TrimPrefix(srv.URL, "http://"), ":")
	for _, ch := range p {
		port = port*10 + int(ch-'0')
	}
	c := &Child{Dir: t.TempDir(), Port: port}
	os.WriteFile(c.TokenFile(), []byte("tok1"), 0o600)
	c.done = make(chan struct{})
	s := NewSvc(c)
	s.ready.Store(true)
	w := httptest.NewRecorder()
	s.Handler().ServeHTTP(w, httptest.NewRequest("GET", "/", nil))
	body := w.Body.String()
	if strings.Contains(body, `"error"`) || !strings.Contains(body, "Try again") || !strings.Contains(body, "did not accept the window") || w.Code != http.StatusBadGateway {
		t.Fatalf("not a plain page (%d): %q", w.Code, body)
	}
}
