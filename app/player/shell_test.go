package main

import (
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"
)

// fakeService stands in for the DIT+ background service.
type fakeService struct {
	mu     sync.Mutex
	token  string
	opens  [][]string
	seen   []string // "METHOD path token"
	sounds []string
	unknown bool
	noCurrent bool // the playlist is empty: no current clip
	srv    *httptest.Server
}

func newFake(t *testing.T, token string) *fakeService {
	f := &fakeService{token: token}
	f.srv = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		f.mu.Lock()
		defer f.mu.Unlock()
		f.seen = append(f.seen, r.Method+" "+r.URL.Path+" "+r.Header.Get(tokenHeader))
		if r.URL.Path == "/api/health" {
			io.WriteString(w, `{"ok":true}`)
			return
		}
		if strings.HasPrefix(r.URL.Path, "/api/standalone/") && r.Header.Get(tokenHeader) != f.token {
			w.WriteHeader(401)
			io.WriteString(w, `{"error":"token required"}`)
			return
		}
		switch {
		case r.URL.Path == "/api/standalone/open":
			var b struct {
				Paths []string `json:"paths"`
				Play  bool     `json:"play"`
			}
			json.NewDecoder(r.Body).Decode(&b)
			f.opens = append(f.opens, b.Paths)
			io.WriteString(w, `{"ok":true,"current":"c1"}`)
		case r.URL.Path == "/api/standalone/playlist":
			if f.noCurrent {
				io.WriteString(w, `{"items":[],"current":""}`)
				return
			}
			io.WriteString(w, `{"items":[],"current":"c1"}`)
		case strings.HasSuffix(r.URL.Path, "/sound"):
			var b map[string]any
			json.NewDecoder(r.Body).Decode(&b)
			f.sounds = append(f.sounds, r.URL.Path)
			io.WriteString(w, `{"ok":true}`)
		case r.URL.Path == "/api/standalone/gone/play" && f.unknown:
			w.Header().Set("X-DIT-Standalone-Unknown", "1")
			w.WriteHeader(404)
			io.WriteString(w, `{"error":"unknown standalone id"}`)
		case r.URL.Path == "/standalone.html":
			io.WriteString(w, "<html>player</html>")
		default:
			io.WriteString(w, `{"ok":true}`)
		}
	}))
	t.Cleanup(f.srv.Close)
	return f
}

func newShell(t *testing.T, f *fakeService, token string) (*Svc, string) {
	dir := t.TempDir()
	tf := filepath.Join(dir, "standalone.token")
	os.WriteFile(tf, []byte(token), 0o600)
	u, _ := url.Parse(f.srv.URL)
	s := NewShell(u.Port(), "com.2t5.test-not-installed", true, tf)
	s.debounce = 30 * time.Millisecond
	return s, tf
}

func (f *fakeService) saw(sub string) bool {
	f.mu.Lock()
	defer f.mu.Unlock()
	for _, l := range f.seen {
		if strings.Contains(l, sub) {
			return true
		}
	}
	return false
}

func get(h http.Handler, method, path, body string, hdr map[string]string) *httptest.ResponseRecorder {
	r := httptest.NewRequest(method, path, strings.NewReader(body))
	for k, v := range hdr {
		r.Header.Set(k, v)
	}
	w := httptest.NewRecorder()
	h.ServeHTTP(w, r)
	return w
}

func TestTheShellAddsTheTokenOnlyToStandaloneRoutesAndThePageCannotChooseOne(t *testing.T) {
	f := newFake(t, "tok-1")
	s, _ := newShell(t, f, "tok-1")
	h := s.Handler()
	if w := get(h, "GET", "/api/standalone/playlist", "", map[string]string{tokenHeader: "evil"}); w.Code != 200 {
		t.Fatalf("playlist: %d", w.Code)
	}
	if !f.saw("GET /api/standalone/playlist tok-1") {
		t.Fatalf("the shell's token was not used: %v", f.seen)
	}
	get(h, "GET", "/api/health", "", map[string]string{tokenHeader: "tok-1"})
	if !f.saw("GET /api/health \n") && !strings.Contains(strings.Join(f.seen, "|"), "GET /api/health ") {
		t.Fatalf("health not seen")
	}
	for _, l := range f.seen {
		if strings.HasPrefix(l, "GET /api/health") && strings.HasSuffix(l, "tok-1") {
			t.Fatalf("a token went to a non-standalone route: %q", l)
		}
	}
}

func TestThePageCannotOpenPathsOrHandOverASoundPath(t *testing.T) {
	f := newFake(t, "t")
	s, _ := newShell(t, f, "t")
	h := s.Handler()
	if w := get(h, "POST", "/api/standalone/open", `{"paths":["/etc/passwd"]}`, nil); w.Code != 403 {
		t.Fatalf("page open: %d", w.Code)
	}
	if len(f.opens) != 0 {
		t.Fatal("the service saw an open from the page")
	}
	if w := get(h, "POST", "/api/standalone/abcd/sound", `{"path":"/Users/x/secret.wav"}`, nil); w.Code != 403 {
		t.Fatalf("page sound path: %d", w.Code)
	}
	// a path the user chose in the native dialog is granted ONCE; a second path in the same call that was not chosen refuses the whole call
	s.Grant("/Volumes/CARD/A001.braw")
	if w := get(h, "POST", "/api/standalone/open", `{"paths":["/Volumes/CARD/A001.braw","/etc/passwd"]}`, nil); w.Code != 403 {
		t.Fatalf("mixed open: %d", w.Code)
	}
	if w := get(h, "POST", "/api/standalone/open", `{"paths":["/Volumes/CARD/A001.braw"],"play":true}`, nil); w.Code != 200 {
		t.Fatalf("granted open: %d", w.Code)
	}
	if w := get(h, "POST", "/api/standalone/open", `{"paths":["/Volumes/CARD/A001.braw"]}`, nil); w.Code != 403 {
		t.Fatalf("a grant is used up: %d", w.Code)
	}
	s.Grant("/Volumes/CARD/rec.wav")
	if w := get(h, "POST", "/api/standalone/abcd/sound", `{"path":"/Volumes/CARD/rec.wav"}`, nil); w.Code != 200 {
		t.Fatalf("granted sound: %d", w.Code)
	}
	f.mu.Lock()
	f.sounds = nil
	f.mu.Unlock()
	if w := get(h, "POST", "/api/standalone/abcd/sound", `{"aid":"0123456789"}`, nil); w.Code != 200 {
		t.Fatalf("a candidate by aid must pass: %d", w.Code)
	}
	if len(f.sounds) != 1 {
		t.Fatalf("sounds: %v", f.sounds)
	}
}

func TestSeveralFinderOpensBecomeOneOpenCall(t *testing.T) {
	f := newFake(t, "t")
	s, _ := newShell(t, f, "t")
	s.Queue("/Volumes/CARD/A001.braw")
	s.Queue("/Volumes/CARD/A002.braw", "/Volumes/CARD/A003.braw")
	time.Sleep(300 * time.Millisecond)
	f.mu.Lock()
	defer f.mu.Unlock()
	if len(f.opens) != 1 || len(f.opens[0]) != 3 {
		t.Fatalf("expected one open call with 3 paths, got %v", f.opens)
	}
}

func TestAServiceRestartIsSurvived(t *testing.T) {
	f := newFake(t, "old")
	s, tf := newShell(t, f, "old")
	h := s.Handler()
	if w := get(h, "GET", "/api/standalone/playlist", "", nil); w.Code != 200 {
		t.Fatal("first call")
	}
	f.mu.Lock()
	f.token = "new" // the service restarted
	f.mu.Unlock()
	os.WriteFile(tf, []byte("new"), 0o600)
	if w := get(h, "GET", "/api/standalone/playlist", "", nil); w.Code != 200 {
		t.Fatalf("after restart: %d", w.Code)
	}
	// ids gone: the shell re-opens what this session was given and tells the page
	s.mu.Lock()
	s.opened = []string{"/x/a.mp4"}
	s.mu.Unlock()
	var mu sync.Mutex
	var events []string
	s.notify = func(e string) { mu.Lock(); events = append(events, e); mu.Unlock() }
	f.mu.Lock()
	f.unknown = true
	f.mu.Unlock()
	if w := get(h, "GET", "/api/standalone/gone/play", "", nil); w.Code != 404 {
		t.Fatalf("unknown id: %d", w.Code)
	}
	time.Sleep(200 * time.Millisecond)
	mu.Lock()
	defer mu.Unlock()
	if len(events) == 0 || events[0] != "standalone:playlist" {
		t.Fatalf("the page was not told to reload: %v", events)
	}
}

func TestDropsSplitAudioFromMedia(t *testing.T) {
	f := newFake(t, "t")
	s, _ := newShell(t, f, "t")
	s.Dropped([]string{"/a/clip.mov", "/a/rec.WAV", "/a/B.r3d"})
	time.Sleep(300 * time.Millisecond)
	f.mu.Lock()
	defer f.mu.Unlock()
	if len(f.opens) != 1 || len(f.opens[0]) != 2 || f.opens[0][0] != "/a/clip.mov" {
		t.Fatalf("media: %v", f.opens)
	}
	if len(f.sounds) != 1 || f.sounds[0] != "/api/standalone/c1/sound" {
		t.Fatalf("sound goes to the current clip: %v", f.sounds)
	}
}

func TestTheWindowOpensTheStandalonePageNotTheMainApp(t *testing.T) {
	f := newFake(t, "t")
	s, _ := newShell(t, f, "t")
	w := get(s.Handler(), "GET", "/", "", nil)
	if !strings.Contains(w.Body.String(), "player") {
		t.Fatalf("root did not map to /standalone.html: %q", w.Body.String())
	}
	if !f.saw("GET /standalone.html") {
		t.Fatal("not requested")
	}
}

func TestNotSetUpIsSaidPlainlyAndNothingIsLaunched(t *testing.T) {
	t.Setenv("HOME", t.TempDir()) // no LaunchAgents plist here
	s := NewShell("1", "com.2t5.test-not-installed", false, filepath.Join(t.TempDir(), "x"))
	err := s.EnsureService(time.Second)
	var ns NotSetUp
	if !errors.As(err, &ns) || !strings.Contains(err.Error(), "not set up") {
		t.Fatalf("expected NotSetUp, got %v", err)
	}
}

func TestThePlayerNeverStartsTheMainApp(t *testing.T) {
	for _, f := range []string{"shell.go", "main.go"} {
		b, _ := os.ReadFile(f)
		src := string(b)
		for _, bad := range []string{"2T5 DIT.app", "2T5 DIT+.app", "com.2t5.dit-app", `"-a"`, "kickstart\", \"-k"} {
			if strings.Contains(src, bad) {
				t.Errorf("%s mentions %q", f, bad)
			}
		}
	}
}

func TestASoundDroppedWithNothingOpenWaitsForTheNextClip(t *testing.T) {
	f := newFake(t, "t")
	f.noCurrent = true
	s, _ := newShell(t, f, "t")
	s.Dropped([]string{"/a/rec.wav"})
	f.mu.Lock()
	if len(f.sounds) != 0 || len(s.waitSound) != 1 {
		t.Fatalf("the sound must wait: sounds=%v wait=%v", f.sounds, s.waitSound)
	}
	f.noCurrent = false
	f.mu.Unlock()
	if s.getErr() == "" {
		t.Fatal("the user is told the sound is waiting")
	}
	s.Queue("/a/clip.mov")
	time.Sleep(400 * time.Millisecond)
	f.mu.Lock()
	defer f.mu.Unlock()
	if len(f.sounds) != 1 || f.sounds[0] != "/api/standalone/c1/sound" {
		t.Fatalf("the waiting sound goes to the clip that opened: %v", f.sounds)
	}
}

func TestThePageCannotAskForAFrameOfAPath(t *testing.T) {
	f := newFake(t, "t")
	s, _ := newShell(t, f, "t")
	if w := get(s.Handler(), "GET", "/api/standalone/peek?path=/etc/passwd&w=320", "", nil); w.Code != 403 {
		t.Fatalf("peek: %d", w.Code)
	}
}

// R3: a trailing slash, a double slash, dot segments or an encoded slash must not slip past the exact-string checks (the service strips slashes itself).
func TestPathVariantsAreRefusedNotCleaned(t *testing.T) {
	f := newFake(t, "t")
	s, _ := newShell(t, f, "t")
	h := s.Handler()
	for _, p := range []string{
		"/api/standalone/peek/?path=/etc/passwd", "/api/standalone//peek?path=/etc/passwd", "/api/standalone/x/../peek?path=/etc/passwd",
		"/api/standalone/./peek", "/api/standalone%2Fpeek?path=/etc/passwd", "/api/standalone/%2e%2e/peek", "/api/standalone/peek//",
	} {
		if w := get(h, "GET", p, "", nil); w.Code != 400 && w.Code != 403 {
			t.Fatalf("%s: %d", p, w.Code)
		}
	}
	for _, p := range []string{"/api/standalone/open/", "/api/standalone//open", "/api/standalone/./open", "/api/standalone/abcd/sound/", "/api/standalone/abcd//sound"} {
		if w := get(h, "POST", p, `{"paths":["/etc/passwd"],"path":"/etc/passwd"}`, nil); w.Code != 400 && w.Code != 403 {
			t.Fatalf("%s: %d", p, w.Code)
		}
	}
	if len(f.opens) != 0 || len(f.sounds) != 0 {
		t.Fatalf("the service saw a variant: %v %v", f.opens, f.sounds)
	}
	for _, l := range f.seen {
		if strings.Contains(l, "/etc/passwd") || strings.Contains(l, "peek") {
			t.Fatalf("a variant reached the service: %q", l)
		}
	}
	if w := get(h, "GET", "/api/standalone/playlist", "", nil); w.Code != 200 { // the plain form still works
		t.Fatalf("playlist: %d", w.Code)
	}
}

// R3: folders from the page (LUT library, export folder, out_dir) need a dialog grant, like file paths.
func TestThePageCannotHandOverAFolderItDidNotChoose(t *testing.T) {
	f := newFake(t, "t")
	s, _ := newShell(t, f, "t")
	h := s.Handler()
	for _, c := range [][2]string{
		{"/api/standalone/settings", `{"lut_library_dir":"/Users/x/Documents"}`},
		{"/api/standalone/settings", `{"export_dir":"/Users/x/Library"}`},
		{"/api/standalone/export", `{"out_dir":"/Users/x/Library"}`},
	} {
		if w := get(h, "POST", c[0], c[1], nil); w.Code != 403 {
			t.Fatalf("%s %s: %d", c[0], c[1], w.Code)
		}
	}
	s.Grant("/Volumes/LUTS")
	if w := get(h, "POST", "/api/standalone/settings", `{"lut_library_dir":"/Volumes/LUTS","theme":"dark"}`, nil); w.Code != 200 {
		t.Fatalf("granted folder: %d", w.Code)
	}
	if w := get(h, "POST", "/api/standalone/settings", `{"lut_library_dir":"/Volumes/LUTS"}`, nil); w.Code != 403 {
		t.Fatalf("a folder grant is used up: %d", w.Code)
	}
	if w := get(h, "POST", "/api/standalone/settings", `{"lut_library_dir":""}`, nil); w.Code != 200 {
		t.Fatalf("clearing the folder: %d", w.Code)
	}
	if w := get(h, "POST", "/api/standalone/settings", `{"zebra":{"hi_pct":95,"lo_pct":5}}`, nil); w.Code != 200 {
		t.Fatalf("an ordinary setting: %d", w.Code)
	}
}
