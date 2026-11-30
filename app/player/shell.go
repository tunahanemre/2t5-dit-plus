// Package main is "2T5 DIT+ Player": a small separate app that plays video and RAW files opened from Finder in ONE window with a playlist.
// It never opens the main DIT+ window. It talks to the background service (the launchd server) through /api/standalone/* on loopback with the
// per-launch token that the service writes to ~/Library/Application Support/2T5 DIT+/standalone.token. The page never sees the token: this shell adds it.
// The page cannot open paths either: only the shell does (Finder events, drops, its own dialogs). See docs/standalone-player.md.
package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"html"
	"io"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"os/exec"
	pathpkg "path"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"time"
)

const tokenHeader = "X-DIT-Standalone"

// Svc is everything the Player does that is not drawing a window. (The object the PAGE may call is `Shell` in main.go: window.go.main.Shell.)
type Svc struct {
	port      string
	label     string
	noLaunchd bool
	tokenFile string
	client    *http.Client

	mu      sync.Mutex
	token   string
	pending []string // paths waiting for the debounce
	timer   *time.Timer
	opened  []string // every path this session was given, to re-open after a service restart
	lastErr string
	notify  func(event string) // tells the page (Wails event); nil in tests
	debounce time.Duration
	waitSound []string // sound files dropped while no clip was open: attached to the next clip that opens
	grants  map[string]time.Time // paths the USER just chose in a native dialog: the page may hand exactly these to the service once
	revealable map[string]bool   // every path the user chose or opened in this session (kept, not used up): the only places Reveal may show in Finder, with what lies inside them
}

// noteRevealable remembers paths the user chose in a dialog or opened from Finder, for Reveal.
func (s *Svc) noteRevealable(paths ...string) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.revealable == nil {
		s.revealable = map[string]bool{}
	}
	for _, p := range paths {
		if p != "" && filepath.IsAbs(p) {
			s.revealable[filepath.Clean(p)] = true
		}
	}
}

// CanReveal: the path is absolute, exists, and is a path the user chose or opened, or lies inside one (an export written into the folder he chose).
func (s *Svc) CanReveal(p string) bool {
	if s == nil || p == "" || !filepath.IsAbs(p) || strings.ContainsAny(p, "\x00\r\n") {
		return false
	}
	c := filepath.Clean(p)
	if _, err := os.Lstat(c); err != nil {
		return false
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	for r := range s.revealable {
		if c == r || strings.HasPrefix(c, strings.TrimRight(r, "/")+"/") {
			return true
		}
	}
	return false
}

// revealArgv is the command that shows a file in Finder: `--` ends the options, so a path can never be read as one.
func revealArgv(p string) []string { return []string{"/usr/bin/open", "-R", "--", filepath.Clean(p)} }

// openURLArgv: the command that opens an address in the browser, only for a plain https address with a host (no user name, no control characters).
func openURLArgv(raw string) ([]string, bool) {
	if len(raw) < 12 || len(raw) > 2000 || strings.ContainsAny(raw, " \t\r\n\x00") {
		return nil, false
	}
	u, err := url.Parse(raw)
	if err != nil || u.Scheme != "https" || u.Hostname() == "" || u.User != nil {
		return nil, false
	}
	return []string{"/usr/bin/open", "--", u.String()}, true
}

const grantTTL = 10 * time.Minute

// Grant records paths chosen by the user in a native dialog (PickFiles, PickSounds ...). The page then sends them back (POST /open, POST /{id}/sound {path}).
func (s *Svc) Grant(paths ...string) {
	s.noteRevealable(paths...)
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.grants == nil {
		s.grants = map[string]time.Time{}
	}
	for _, p := range paths {
		s.grants[p] = time.Now().Add(grantTTL)
	}
}

// takeGrants: true when EVERY path was granted (and still is); then they are used up. A path nobody chose is refused as a whole.
func (s *Svc) takeGrants(paths []string) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	if len(paths) == 0 {
		return false
	}
	now := time.Now()
	for _, p := range paths {
		if t, ok := s.grants[p]; !ok || now.After(t) {
			return false
		}
	}
	for _, p := range paths {
		delete(s.grants, p)
	}
	return true
}

// canonicalStandalonePath: the service strips slashes in its own dispatch, so the shell must only ever see the plain form of a /api/standalone address
// (no trailing slash, no double slash, no dot segments, no encoded slash or dot). Anything else is refused, never "cleaned", so both sides read the same thing.
func canonicalStandalonePath(r *http.Request) bool {
	p := r.URL.Path
	esc := strings.ToLower(r.URL.EscapedPath())
	if !strings.HasPrefix(strings.Trim(pathpkg.Clean("/"+p), "/")+"/", "api/standalone/") && !strings.HasPrefix(strings.TrimLeft(p, "/")+"/", "api/standalone/") {
		return true // not a standalone address at all
	}
	if strings.Contains(esc, "%2f") || strings.Contains(esc, "%2e") || strings.Contains(esc, "%5c") || strings.Contains(p, "\\") {
		return false
	}
	return p == pathpkg.Clean(p) && strings.HasPrefix(p, "/api/standalone/")
}

// takeFolderGrants: every folder must have been chosen in a dialog (granted, used up) or be the one the service already has saved under that setting.
func (s *Svc) takeFolderGrants(dirs, keys []string) bool {
	saved := map[string]bool{}
	if code, b, err := s.call("GET", "/api/standalone/settings", nil); err == nil && code == 200 {
		var cur map[string]any
		if json.Unmarshal(b, &cur) == nil {
			for _, k := range keys {
				if v, ok := cur[k].(string); ok && v != "" {
					saved[v] = true
				}
			}
		}
	}
	var need []string
	for _, d := range dirs {
		if !saved[d] {
			need = append(need, d)
		}
	}
	if len(need) == 0 {
		return true
	}
	return s.takeGrants(need)
}

func NewShell(port, label string, noLaunchd bool, tokenFile string) *Svc {
	return &Svc{port: port, label: label, noLaunchd: noLaunchd, tokenFile: tokenFile, client: &http.Client{Timeout: 5 * time.Second}, debounce: 250 * time.Millisecond}
}

func (s *Svc) base() string { return "http://127.0.0.1:" + s.port }

func (s *Svc) setErr(e string) { s.mu.Lock(); s.lastErr = e; s.mu.Unlock() }
func (s *Svc) getErr() string  { s.mu.Lock(); defer s.mu.Unlock(); return s.lastErr }

// readToken re-reads the token file (the service makes a new token at every start).
func (s *Svc) readToken() string {
	b, err := os.ReadFile(s.tokenFile)
	if err != nil {
		return ""
	}
	t := strings.TrimSpace(string(b))
	s.mu.Lock()
	s.token = t
	s.mu.Unlock()
	return t
}

func (s *Svc) curToken() string {
	s.mu.Lock()
	t := s.token
	s.mu.Unlock()
	if t == "" {
		return s.readToken()
	}
	return t
}

func (s *Svc) health() error {
	resp, err := s.client.Get(s.base() + "/api/health")
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	b, _ := io.ReadAll(resp.Body)
	var m map[string]any
	if json.Unmarshal(b, &m) != nil {
		return fmt.Errorf("the service answered %d with something that is not JSON", resp.StatusCode)
	}
	if _, has := m["ok"]; !has { // the DIT+ health answer always has "ok"; another program's JSON (a 401 {"error":...}) does not
		return fmt.Errorf("another program answers on port %s (HTTP %d), not the DIT+ service", s.port, resp.StatusCode)
	}
	if ok, _ := m["ok"].(bool); !ok {
		return fmt.Errorf("the service is starting: %v", m["starting"])
	}
	return nil
}

// portFromPlist reads DIT_PORT from this Mac's server plist (the mini's DIT+ listens on 2561, the MacBook's on 2560; another program can own 2560 on the mini). "" when not found.
func portFromPlist(plist string) string {
	out, err := exec.Command("/usr/bin/plutil", "-extract", "EnvironmentVariables.DIT_PORT", "raw", "-o", "-", plist).Output()
	if err != nil {
		return ""
	}
	p := strings.TrimSpace(string(out))
	if n, err := strconv.Atoi(p); err != nil || n < 1 || n > 65535 {
		return ""
	}
	return p
}

// ResolvePort: DIT_APP_PORT, else the port in this Mac's DIT+ server plist, else 2560. The Player used to assume 2560 and, on the mini, talked to a different program there.
func ResolvePort(label string) string {
	if v := os.Getenv("DIT_APP_PORT"); v != "" {
		return v
	}
	if p := portFromPlist(filepath.Join(os.Getenv("HOME"), "Library", "LaunchAgents", label+".plist")); p != "" {
		return p
	}
	return "2560"
}

func (s *Svc) launchctl(args ...string) (string, error) {
	out, err := exec.Command("/bin/launchctl", args...).CombinedOutput()
	return string(out), err
}

// NotSetUp is returned when the background service is not installed on this Mac: the Player says so in plain words.
type NotSetUp struct{ Label string }

func (e NotSetUp) Error() string {
	return "2T5 DIT+ is not set up on this Mac yet (the background service " + e.Label + " is not installed). Open 2T5 DIT+ once to set it up, then open this file again."
}

// EnsureService attaches to the service, or starts it headless through launchd (never `kickstart -k`, which would kill a running offload). It never opens the DIT+ app.
func (s *Svc) EnsureService(wait time.Duration) error {
	if err := s.health(); err == nil {
		s.setErr("")
		return nil
	} else {
		s.setErr(err.Error())
	}
	if s.noLaunchd {
		return fmt.Errorf("the DIT+ background service does not answer at %s (%s)", s.base(), s.getErr())
	}
	dom := "gui/" + strconv.Itoa(os.Getuid())
	plist := os.Getenv("HOME") + "/Library/LaunchAgents/" + s.label + ".plist"
	if _, err := s.launchctl("print", dom+"/"+s.label); err != nil {
		if _, serr := os.Stat(plist); serr != nil {
			return NotSetUp{Label: s.label}
		}
		if out, err := s.launchctl("bootstrap", dom, plist); err != nil {
			return fmt.Errorf("launchd would not load %s: %s %s", s.label, err, out)
		}
	} else if out, err := s.launchctl("kickstart", dom+"/"+s.label); err != nil {
		return fmt.Errorf("launchd would not start %s: %s %s", s.label, err, out)
	}
	deadline := time.Now().Add(wait)
	var last error
	for time.Now().Before(deadline) {
		if last = s.health(); last == nil {
			s.setErr("")
			return nil
		}
		time.Sleep(500 * time.Millisecond)
	}
	return fmt.Errorf("started %s but the service still does not answer after %s: %v", s.label, wait, last)
}

// call is a request made by the shell itself (it may open paths).
func (s *Svc) call(method, path string, body any) (int, []byte, error) {
	var rd io.Reader
	if body != nil {
		b, _ := json.Marshal(body)
		rd = bytes.NewReader(b)
	}
	for attempt := 0; attempt < 2; attempt++ {
		req, _ := http.NewRequest(method, s.base()+path, rd)
		req.Header.Set(tokenHeader, s.curToken())
		if body != nil {
			req.Header.Set("Content-Type", "application/json")
		}
		resp, err := s.client.Do(req)
		if err != nil {
			return 0, nil, err
		}
		b, _ := io.ReadAll(resp.Body)
		resp.Body.Close()
		if resp.StatusCode == 401 && attempt == 0 { // the service restarted: new token
			s.readToken()
			if body != nil {
				bb, _ := json.Marshal(body)
				rd = bytes.NewReader(bb)
			}
			continue
		}
		return resp.StatusCode, b, nil
	}
	return 0, nil, fmt.Errorf("the service refused the token")
}

// Queue adds paths from Finder (double-click, Open With, Dock drop) or a drop on the window. They are collected for a moment and sent in ONE open call, so ten files
// opened together become one playlist, not ten calls and not ten windows.
func (s *Svc) Queue(paths ...string) {
	s.noteRevealable(paths...)
	s.mu.Lock()
	s.pending = append(s.pending, paths...)
	if s.timer != nil {
		s.timer.Stop()
	}
	s.timer = time.AfterFunc(s.debounce, func() { s.Flush() })
	s.mu.Unlock()
}

// Flush sends what is pending now. -> the service's answer, or an error to show.
func (s *Svc) Flush() error {
	s.mu.Lock()
	paths := s.pending
	s.pending = nil
	s.mu.Unlock()
	if len(paths) == 0 {
		return nil
	}
	if err := s.EnsureService(25 * time.Second); err != nil {
		s.setErr(err.Error())
		s.mu.Lock()
		s.pending = append(paths, s.pending...) // keep them: "Try again" re-sends
		s.mu.Unlock()
		s.emit("standalone:error")
		return err
	}
	s.readToken()
	code, b, err := s.call("POST", "/api/standalone/open", map[string]any{"paths": paths, "play": true})
	if err != nil || code != 200 {
		e := fmt.Errorf("opening failed (%d): %s %v", code, strings.TrimSpace(string(b)), err)
		s.setErr(e.Error())
		s.emit("standalone:error")
		return e
	}
	s.mu.Lock()
	s.opened = append(s.opened, paths...)
	s.mu.Unlock()
	s.setErr("")
	s.attachWaiting()
	s.emit("standalone:playlist")
	return nil
}

// attachWaiting gives the sound files that were dropped before any clip was open to the clip that is current now.
func (s *Svc) attachWaiting() {
	s.mu.Lock()
	w := s.waitSound
	s.waitSound = nil
	s.mu.Unlock()
	if len(w) == 0 {
		return
	}
	id := s.currentID()
	if id == "" {
		s.mu.Lock()
		s.waitSound = append(w, s.waitSound...)
		s.mu.Unlock()
		return
	}
	for _, p := range w {
		if err := s.AttachSound(id, p); err != nil {
			s.setErr(err.Error())
			s.emit("standalone:error")
		}
	}
}

func (s *Svc) emit(ev string) {
	if s.notify != nil {
		s.notify(ev)
	}
}

// AttachSound attaches an audio file to a clip (a drop on the window, or the sound dialog). Only the shell sends paths.
func (s *Svc) AttachSound(id, path string) error {
	code, b, err := s.call("POST", "/api/standalone/"+id+"/sound", map[string]any{"path": path})
	if err != nil || code != 200 {
		return fmt.Errorf("could not attach the sound (%d): %s %v", code, strings.TrimSpace(string(b)), err)
	}
	s.emit("standalone:sound")
	return nil
}

// currentID asks the service which playlist item is current.
func (s *Svc) currentID() string {
	code, b, err := s.call("GET", "/api/standalone/playlist", nil)
	if err != nil || code != 200 {
		return ""
	}
	var m struct {
		Current string `json:"current"`
	}
	_ = json.Unmarshal(b, &m)
	return m.Current
}

var audioExt = map[string]bool{".wav": true, ".bwf": true, ".aif": true, ".aiff": true, ".mp3": true, ".m4a": true, ".flac": true, ".caf": true}

// Dropped splits a drop: audio files go to the current clip as sound, everything else into the playlist.
func (s *Svc) Dropped(paths []string) {
	var media, sound []string
	for _, p := range paths {
		if audioExt[strings.ToLower(filepath.Ext(p))] {
			sound = append(sound, p)
		} else {
			media = append(media, p)
		}
	}
	if len(media) > 0 {
		s.Queue(media...)
	}
	if len(sound) > 0 {
		if id := s.currentID(); id != "" {
			for _, p := range sound {
				if err := s.AttachSound(id, p); err != nil {
					s.setErr(err.Error())
					s.emit("standalone:error")
				}
			}
		} else {
			// Nothing is open yet: keep the sound for the next clip instead of dropping it silently.
			s.mu.Lock()
			s.waitSound = append(s.waitSound, sound...)
			s.mu.Unlock()
			s.setErr("Open a clip first: the dropped sound is kept and goes to the next clip you open")
			s.emit("standalone:error")
		}
	}
}

// recover re-opens this session's files after the service restarted (its ids are gone); the page reloads the playlist.
func (s *Svc) recover() {
	s.mu.Lock()
	paths := append([]string(nil), s.opened...)
	s.mu.Unlock()
	if len(paths) == 0 {
		return
	}
	s.readToken()
	_, _, _ = s.call("POST", "/api/standalone/open", map[string]any{"paths": paths})
	s.emit("standalone:playlist")
}

const errPage = `<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>2T5 DIT+ Player</title>
<style>:root{color-scheme:light dark}body{font:15px/1.5 system-ui,sans-serif;margin:0;display:grid;place-items:center;min-height:100vh}
main{max-width:640px;padding:24px}h1{font-size:20px}pre{white-space:pre-wrap;background:rgba(127,127,127,.15);padding:12px;border-radius:8px}
button{font:inherit;padding:8px 14px;border-radius:8px;border:1px solid rgba(127,127,127,.5);background:transparent;color:inherit}</style>
<main><h1>%s</h1><p>%s</p><p><button onclick="location.reload()">Try again</button></p></main>`

// Handler proxies the window's requests to the service. It adds the token to /api/standalone/*, refuses anything from the page that would hand a path to the service,
// and shows the real reason when the service is not there.
func (s *Svc) Handler() http.Handler {
	target, _ := url.Parse(s.base())
	rp := httputil.NewSingleHostReverseProxy(target)
	rp.FlushInterval = 100 * time.Millisecond
	rp.Transport = &retryTransport{s: s, rt: http.DefaultTransport}
	rp.ModifyResponse = func(resp *http.Response) error {
		if isDocument(resp.Request.URL.Path) && resp.StatusCode >= 400 { // never raw JSON in the window: say what is wrong and offer Try again
			resp.Body.Close()
			body := fmt.Sprintf(errPage, html.EscapeString("The DIT+ service did not accept the Player"), html.EscapeString(plainWhy(resp.StatusCode, s.port)))
			resp.Body = io.NopCloser(strings.NewReader(body))
			resp.StatusCode, resp.Status = http.StatusBadGateway, "502 Bad Gateway"
			resp.Header.Set("Content-Type", "text/html; charset=utf-8")
			resp.Header.Del("Content-Length")
			resp.ContentLength = -1
		}
		return nil
	}
	rp.ErrorHandler = func(w http.ResponseWriter, r *http.Request, err error) {
		msg := err.Error()
		title := "The DIT+ background service does not answer"
		if e := s.getErr(); e != "" {
			msg = e + "\n\n" + msg
		}
		if strings.Contains(msg, "is not set up") {
			title = "2T5 DIT+ is not set up on this Mac"
		}
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		w.WriteHeader(http.StatusBadGateway)
		fmt.Fprintf(w, errPage, html.EscapeString(title), html.EscapeString(msg))
	}
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/" || r.URL.Path == "" {
			r.URL.Path = "/standalone.html"
		}
		if !canonicalStandalonePath(r) {
			http.Error(w, `{"error":"that address is not in its plain form"}`, http.StatusBadRequest)
			return
		}
		if isDocument(r.URL.Path) { // the window's own page: first make sure the DIT+ service (not another program) is on this port
			if err := s.EnsureService(8 * time.Second); err != nil {
				w.Header().Set("Content-Type", "text/html; charset=utf-8")
				w.WriteHeader(http.StatusBadGateway)
				title := "The DIT+ background service does not answer"
				if strings.Contains(err.Error(), "is not set up") {
					title = "2T5 DIT+ is not set up on this Mac"
				} else if strings.Contains(err.Error(), "another program") {
					title = "Another program answers where the Player expects DIT+"
				}
				fmt.Fprintf(w, errPage, html.EscapeString(title), html.EscapeString(err.Error()))
				return
			}
			s.readToken()
		}
		if strings.HasPrefix(r.URL.Path, "/api/standalone/") {
			if r.URL.Path == "/api/standalone/peek" {
				// The Player page never asks for a frame of an arbitrary path (it plays clips the service already holds), so the shell refuses it rather than let page script read any file.
				http.Error(w, `{"error":"the Player page cannot ask for a frame of a path"}`, http.StatusForbidden)
				return
			}
			if r.Method == http.MethodPost && (r.URL.Path == "/api/standalone/open" || strings.HasSuffix(r.URL.Path, "/sound")) {
				// A path may come from the page ONLY if the user just chose it in a native dialog (Shell.PickFiles / PickOpenFolder / PickSounds): the shell granted exactly those.
				b, _ := io.ReadAll(io.LimitReader(r.Body, 256<<10))
				var m map[string]any
				_ = json.Unmarshal(b, &m)
				var paths []string
				if ps, ok := m["paths"].([]any); ok {
					for _, p := range ps {
						if str, ok := p.(string); ok {
							paths = append(paths, str)
						}
					}
				}
				if p, ok := m["path"].(string); ok {
					paths = append(paths, p)
				}
				if len(paths) > 0 || r.URL.Path == "/api/standalone/open" {
					if !s.takeGrants(paths) {
						http.Error(w, `{"error":"the page cannot hand over a path the user did not just choose in the Open or sound dialog"}`, http.StatusForbidden)
						return
					}
				}
				r.Body = io.NopCloser(bytes.NewReader(b))
				r.ContentLength = int64(len(b))
			}
			if r.Method == http.MethodPost && (r.URL.Path == "/api/standalone/settings" || r.URL.Path == "/api/standalone/export") {
				// Folders (the LUT library, the export folder) come from the page ONLY when the user just chose them in a native dialog, or are the one already saved.
				b, _ := io.ReadAll(io.LimitReader(r.Body, 256<<10))
				var m map[string]any
				_ = json.Unmarshal(b, &m)
				var dirs []string
				keys := []string{"lut_library_dir", "export_dir"}
				if r.URL.Path == "/api/standalone/export" {
					keys = []string{"out_dir"}
				}
				for _, k := range keys {
					if v, ok := m[k].(string); ok && strings.TrimSpace(v) != "" {
						dirs = append(dirs, v)
					}
				}
				if len(dirs) > 0 && !s.takeFolderGrants(dirs, keys) {
					http.Error(w, `{"error":"the page cannot hand over a folder the user did not just choose with the Choose button"}`, http.StatusForbidden)
					return
				}
				r.Body = io.NopCloser(bytes.NewReader(b))
				r.ContentLength = int64(len(b))
			}
			r.Header.Set(tokenHeader, s.curToken())
		} else {
			r.Header.Del(tokenHeader) // the page cannot smuggle a token (or a wrong one) onto other routes
		}
		rp.ServeHTTP(w, r)
	})
}

// isDocument: the window's own page (not an API or media request).
func isDocument(p string) bool { return p == "/standalone.html" }

// plainWhy turns a status the service answered into a sentence a person can act on.
func plainWhy(code int, port string) string {
	switch code {
	case 401, 403:
		return fmt.Sprintf("The DIT+ service on port %s refused the Player's key (HTTP %d). The service was probably restarted. Choose Try again; if it stays, quit the Player and open it again.", port, code)
	case 404:
		return fmt.Sprintf("The program on port %s has no Player page (HTTP 404). It is not the current DIT+ service, or the DIT+ install is older than this Player. Open 2T5 DIT+ once, then choose Try again.", port)
	default:
		return fmt.Sprintf("The DIT+ service on port %s answered with an error (HTTP %d). Choose Try again.", port, code)
	}
}

// retryTransport: a 401 on a standalone route means the service restarted (new token): read the file again and send the request once more (GET/HEAD only).
// A 404 with X-DIT-Standalone-Unknown means the ids are gone: re-open this session's files and let the page reload its playlist.
type retryTransport struct {
	s  *Svc
	rt http.RoundTripper
}

func (t *retryTransport) RoundTrip(r *http.Request) (*http.Response, error) {
	resp, err := t.rt.RoundTrip(r)
	if err != nil || !strings.HasPrefix(r.URL.Path, "/api/standalone/") {
		return resp, err
	}
	safe := r.Method == http.MethodGet || r.Method == http.MethodHead
	if resp.StatusCode == 401 && safe {
		resp.Body.Close()
		t.s.readToken()
		r2 := r.Clone(r.Context())
		r2.Header.Set(tokenHeader, t.s.curToken())
		return t.rt.RoundTrip(r2)
	}
	if resp.StatusCode == 404 && resp.Header.Get("X-DIT-Standalone-Unknown") == "1" {
		go t.s.recover()
	}
	return resp, nil
}
