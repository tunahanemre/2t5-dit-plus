// Package main is "2T5 Sync+" (standalone, borrowed from app/sync): syncs sound to picture from files where they are. This file is everything that is not drawing a window: the proxy between the page and the
// private service (token added here, page-made paths refused), drops with coordinates, the queue for Finder / Dock / second-instance paths.
// The page never sees the token or makes a path. See docs/sync-plus-shell.md and docs/SYNCPLUS-API.md.
package main

import (
	"2t5-dit-app/dragfacts"
	"bytes"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"html"
	"io"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	pathpkg "path"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"2t5-dit-app/sa"
)

const tokenHeader = "X-DIT-Standalone"
const grantTTL = 10 * time.Minute
const apiPrefix = "/api/sp/"
const maxBody = 2000000 // the same cap as the Python server's request-body limit (server.py _body)

var videoExt = map[string]bool{".braw": true, ".r3d": true, ".ari": true, ".arx": true, ".mxf": true, ".mov": true, ".mp4": true, ".m4v": true, ".mts": true, ".m2ts": true, ".avi": true, ".mkv": true, ".mpg": true, ".webm": true}
var audioExt = map[string]bool{".wav": true, ".bwf": true, ".w64": true, ".aif": true, ".aiff": true, ".mp3": true, ".m4a": true, ".aac": true, ".flac": true, ".caf": true}

type drop struct {
	paths  []string
	timer  *time.Timer
	target any // only for a held add
}

// Svc is the shell's service layer. (The object the PAGE may call is `Shell` in main.go: window.go.main.Shell.)
type Svc struct {
	child  *sa.Child
	client *http.Client

	startMu   sync.Mutex  // one start of the service at a time
	ready     atomic.Bool // the child proved itself (not merely started)
	readyWait time.Duration
	startFn   func(time.Duration) error // tests only: replaces child.Start
	runningFn func() bool               // tests only: replaces child.Running

	mu       sync.Mutex
	token    string
	session  int64
	pending  []string
	timer    *time.Timer
	debounce time.Duration
	lastErr  string
	grants   map[string]time.Time
	drops    map[string]*drop
	held     map[string]*drop // an add the service asked to confirm (a Google Drive folder): kept here, never given to the page, until ConfirmDrop
	dropWait time.Duration
	exported map[string]bool
	textFoc  bool

	notify    func(event string, data any)                    // tells the page (Wails event); nil in tests
	afterFunc func(d time.Duration, f func()) *time.Timer     // injectable clock
	newID     func() string
}

func NewSvc(child *sa.Child) *Svc {
	return &Svc{child: child, readyWait: 15 * time.Second, client: &http.Client{Timeout: 10 * time.Second}, debounce: 250 * time.Millisecond, dropWait: 1500 * time.Millisecond,
		drops: map[string]*drop{}, held: map[string]*drop{}, exported: map[string]bool{}, afterFunc: time.AfterFunc, newID: randID}
}

func randID() string {
	b := make([]byte, 8)
	_, _ = rand.Read(b)
	return hex.EncodeToString(b)
}

func (s *Svc) base() string { return fmt.Sprintf("http://127.0.0.1:%d", s.child.Port) }
func (s *Svc) setErr(e string) { s.mu.Lock(); s.lastErr = e; s.mu.Unlock() }
func (s *Svc) getErr() string  { s.mu.Lock(); defer s.mu.Unlock(); return s.lastErr }

func (s *Svc) emit(ev string, data any) {
	if s.notify != nil {
		s.notify(ev, data)
	}
}

// ---------------------------------------------------------------------------------------------------------------- service + token
// EnsureService starts the private service when it is not running and proves who answers. Never opens a window.
// One start at a time (startMu), and "ready" means the child PROVED itself (Child.Start returned nil), not just "its process exists": Child.Running() is already true while the python
// child is still loading, so a window request that trusted it dialed a port nobody listened on yet (the "connection refused" page).
func (s *Svc) EnsureService(wait time.Duration) error {
	s.startMu.Lock()
	defer s.startMu.Unlock()
	if s.isRunning() && s.ready.Load() {
		return nil
	}
	s.ready.Store(false)
	if err := s.startChild(wait); err != nil {
		s.setErr(err.Error())
		return err
	}
	s.mu.Lock()
	s.token = s.child.Token()
	s.mu.Unlock()
	s.setErr("")
	s.ready.Store(true)
	return nil
}

func (s *Svc) isRunning() bool {
	if s.runningFn != nil {
		return s.runningFn()
	}
	return s.child.Running()
}

func (s *Svc) startChild(wait time.Duration) error {
	if s.startFn != nil {
		return s.startFn(wait)
	}
	return s.child.Start(wait)
}

// waitReady is what a window request calls before it is proxied: if a start is in flight it waits for it (short backoff, at most `wait`); if nothing is starting it starts the service itself.
// The error page is for a real failure only (the start failed, or it is still not up after `wait`).
func (s *Svc) waitReady(wait time.Duration) error {
	deadline := time.Now().Add(wait)
	backoff := 25 * time.Millisecond
	for {
		if s.isRunning() && s.ready.Load() {
			return nil
		}
		if s.startMu.TryLock() { // nobody is starting it: do it here (EnsureService takes the lock itself)
			s.startMu.Unlock()
			return s.EnsureService(25 * time.Second)
		}
		if time.Now().After(deadline) {
			return fmt.Errorf("the Sync+ service is still starting (waited %d s). Choose Try again.", int(wait.Seconds()))
		}
		time.Sleep(backoff)
		if backoff < 500*time.Millisecond {
			backoff *= 2
		}
	}
}

func (s *Svc) readToken() string {
	t := s.child.Token()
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

// call is a request made by the shell itself (it may send paths).
func (s *Svc) call(method, path string, body any) (int, []byte, error) {
	var raw []byte
	if body != nil {
		raw, _ = json.Marshal(body)
	}
	for attempt := 0; attempt < 2; attempt++ {
		var rd io.Reader
		if raw != nil {
			rd = bytes.NewReader(raw)
		}
		req, _ := http.NewRequest(method, s.base()+path, rd)
		req.Header.Set(tokenHeader, s.curToken())
		if raw != nil {
			req.Header.Set("Content-Type", "application/json")
		}
		resp, err := s.client.Do(req)
		if err != nil {
			return 0, nil, err
		}
		b, _ := io.ReadAll(resp.Body)
		resp.Body.Close()
		if resp.StatusCode == 401 && attempt == 0 {
			s.readToken()
			continue
		}
		return resp.StatusCode, b, nil
	}
	return 0, nil, fmt.Errorf("the service refused the token")
}

// ---------------------------------------------------------------------------------------------------------------- grants
func (s *Svc) Grant(paths ...string) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.grants == nil {
		s.grants = map[string]time.Time{}
	}
	for _, p := range paths {
		s.grants[p] = time.Now().Add(grantTTL)
	}
}

// takeGrants: true when EVERY path was granted (and still is); then they are used up.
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

// takeFolderGrants: a folder must have been chosen in a dialog (granted) or be the one the service already has saved under that setting.
func (s *Svc) takeFolderGrants(dirs []string) bool {
	saved := ""
	if code, b, err := s.call("GET", "/api/sp/settings", nil); err == nil && code == 200 {
		var cur map[string]any
		if json.Unmarshal(b, &cur) == nil {
			saved, _ = cur["export_folder"].(string)
		}
	}
	var need []string
	for _, d := range dirs {
		if saved == "" || d != saved {
			need = append(need, d)
		}
	}
	if len(need) == 0 {
		return true
	}
	return s.takeGrants(need)
}

// ---------------------------------------------------------------------------------------------------------------- adding files (the shell sends paths, the page never does)
// add posts the paths to the service. target: "auto" | "new-video" | "new-sound" | map{track_id}.
func (s *Svc) add(paths []string, target any) (map[string]any, error) { return s.addConfirm(paths, target, false) }

// ConfirmDrop answers the Drive-mirror warning of a held add. read=true sends the SAME paths again with confirm_drive_mirror (the shell kept them; the page never saw them); read=false
// drops them. An unknown or already-answered hold id is an error.
func (s *Svc) ConfirmDrop(holdID string, read bool) (map[string]any, error) {
	s.mu.Lock()
	h, ok := s.held[holdID]
	if ok {
		delete(s.held, holdID)
	}
	s.mu.Unlock()
	if !ok {
		return nil, fmt.Errorf("that question is not known (or was already answered)")
	}
	if !read {
		return map[string]any{"ok": true, "cancelled": true}, nil
	}
	return s.addConfirm(h.paths, h.target, true)
}

func (s *Svc) addConfirm(paths []string, target any, confirm bool) (map[string]any, error) {
	if err := s.EnsureService(25 * time.Second); err != nil {
		s.emit("sync:error", map[string]any{"error": err.Error()})
		return nil, err
	}
	s.mu.Lock()
	sess := s.session
	s.mu.Unlock()
	shellLog(s.child.Dir, "add: session=%d paths=%d", sess, len(paths))
	body := map[string]any{"session": sess, "paths": paths, "target": target}
	if m, ok := target.(map[string]any); ok { // where a folder's new track goes: forwarded as after_track / pos of POST /api/sp/add
		if a, ok := m["after_track"].(string); ok && a != "" {
			body["after_track"] = a
		}
		if p, ok := m["pos"].(int); ok {
			body["pos"] = p
		}
		if d, ok := m["devices"].([]string); ok {
			body["devices"] = d
		}
	}
	if confirm {
		body["confirm_drive_mirror"] = true
	}
	code, b, err := s.call("POST", "/api/sp/add", body)
	if err != nil {
		s.setErr(err.Error())
		s.emit("sync:error", map[string]any{"error": err.Error()})
		return nil, err
	}
	var out map[string]any
	_ = json.Unmarshal(b, &out)
	if out == nil {
		out = map[string]any{}
	}
	if code != 200 {
		msg, _ := out["error"].(string)
		if msg == "" {
			msg = fmt.Sprintf("adding failed (%d)", code)
		}
		s.emit("sync:error", map[string]any{"error": msg, "status": code})
		return out, fmt.Errorf("%s", msg)
	}
	if nc, _ := out["needs_confirm"].(string); nc != "" { // a Google Drive folder: ask once, hold the paths here
		id := s.newID()
		s.mu.Lock()
		s.held[id] = &drop{paths: append([]string(nil), paths...), target: target}
		s.mu.Unlock()
		out["holdId"] = id
		s.emit("sync:confirm", out) // {needs_confirm, root, message, holdId}: the page shows `Read anyway` / `Cancel` and answers Shell.ConfirmDrop(holdId, bool)
		return out, nil
	}
	s.emit("sync:added", out)
	return out, nil
}

// Queue collects paths from Finder / Dock / Open With / a second launch / the menu for a moment and sends them in ONE add (ten files opened together are one add).
func (s *Svc) Queue(paths ...string) {
	s.mu.Lock()
	s.pending = append(s.pending, paths...)
	if s.timer != nil {
		s.timer.Stop()
	}
	s.timer = s.afterFunc(s.debounce, func() { _ = s.Flush() })
	s.mu.Unlock()
}

func (s *Svc) Flush() error {
	s.mu.Lock()
	paths := s.pending
	s.pending = nil
	s.mu.Unlock()
	if len(paths) == 0 {
		return nil
	}
	_, err := s.add(paths, "auto")
	return err
}

// pathsFromArgs: the paths a second launch (or `open -a ... --args`) hands over: absolute paths only.
func pathsFromArgs(args []string) []string {
	var out []string
	for _, a := range args {
		if strings.HasPrefix(a, "/") {
			out = append(out, a)
		}
	}
	return out
}

// ---------------------------------------------------------------------------------------------------------------- drops with coordinates
type dropCounts struct {
	NVideo  int `json:"nVideo"`
	NSound  int `json:"nSound"`
	NFolder int `json:"nFolder"`
}

func classify(paths []string) dropCounts {
	var c dropCounts
	for _, p := range paths {
		if st, err := os.Stat(p); err == nil && st.IsDir() {
			c.NFolder++
			continue
		}
		e := strings.ToLower(filepath.Ext(p))
		switch {
		case audioExt[e]:
			c.NSound++
		case videoExt[e]:
			c.NVideo++
		}
	}
	return c
}

// folderFact is what the page needs to preview a dropped FOLDER (one folder dragged): {name, nVideo, nSound, devices:[{kind,label,n}]}; see package dragfacts (names and listings only).
func folderFact(paths []string) map[string]any { return dragfacts.Folder(paths) }

// DragOver tells the page where a drag is over the window and, for one folder, what it holds (the page shows its ghost track). End = DragEnd. The shell has the paths only when the platform gives them.
func (s *Svc) DragOver(x, y int, paths []string) {
	c := classify(paths)
	m := map[string]any{"x": x, "y": y, "nVideo": c.NVideo, "nSound": c.NSound, "nFolder": c.NFolder}
	if f := folderFact(paths); f != nil {
		m["folder"] = f
	}
	s.emit("sync:dragover", m)
}

func (s *Svc) DragEnd() { s.emit("sync:dragend", nil) }

// Dropped keeps the paths in the SHELL under a one-time id and tells the page where the drop landed and what it holds. No answer in dropWait = "auto".
func (s *Svc) Dropped(x, y int, paths []string) string {
	if len(paths) == 0 {
		return ""
	}
	id := s.newID()
	d := &drop{paths: append([]string(nil), paths...)}
	s.mu.Lock()
	s.drops[id] = d
	d.timer = s.afterFunc(s.dropWait, func() { _, _ = s.PlaceDrop(id, "auto") })
	s.mu.Unlock()
	c := classify(paths)
	ev := map[string]any{"dropId": id, "x": x, "y": y, "nVideo": c.NVideo, "nSound": c.NSound, "nFolder": c.NFolder}
	if f := folderFact(paths); f != nil {
		ev["folder"] = f // ONE folder dropped: {name, nVideo, nSound}
	}
	s.emit("sync:drop", ev)
	return id
}

// validTarget: "auto" | "new-video" | "new-sound" | "none" (cancel: nothing is added) | {track_id: "<kind>|<label>" | "new-video" | "new-sound", after_track?: "<kind>|<label>", pos?: n}. Returns the value to send on.
func validTarget(t any) (any, bool) {
	switch v := t.(type) {
	case string:
		if v == "auto" || v == "new-video" || v == "new-sound" || v == "none" {
			return v, true
		}
	case map[string]any:
		if id, ok := v["track_id"].(string); ok && id != "" && len(id) <= 300 && !strings.ContainsAny(id, "\x00\n\r") {
			out := map[string]any{"track_id": id}
			if a, ok := v["after_track"].(string); ok && a != "" && len(a) <= 300 && !strings.ContainsAny(a, "\x00\n\r") {
				out["after_track"] = a
			}
			if p, ok := v["pos"].(float64); ok && p >= 0 && p <= 1000 && p == float64(int(p)) {
				out["pos"] = int(p)
			}
			if ds, ok := v["devices"].([]any); ok { // the camera names the page showed as ghost rows, in order
				var names []string
				for _, d := range ds {
					if s, ok := d.(string); ok && s != "" && len(s) <= 80 && !strings.ContainsAny(s, "\x00\n\r") && len(names) < 32 {
						names = append(names, s)
					}
				}
				if len(names) > 0 {
					out["devices"] = names
				}
			}
			return out, true
		}
	}
	return nil, false
}

// PlaceDrop answers a drop: only an id the shell made, once. A bad target is treated as "auto" (the paths are never lost).
func (s *Svc) PlaceDrop(dropID string, target any) (map[string]any, error) {
	s.mu.Lock()
	d, ok := s.drops[dropID]
	if ok {
		delete(s.drops, dropID)
		if d.timer != nil {
			d.timer.Stop()
		}
	}
	s.mu.Unlock()
	if !ok {
		return nil, fmt.Errorf("that drop is not known (or was already placed)")
	}
	t, good := validTarget(target)
	if !good {
		t = "auto"
	}
	if t == "none" { // the page says: this drop is not for anywhere (a folder dropped where nothing can take it): nothing is added, nothing is lost
		return map[string]any{"ok": true, "cancelled": true}, nil
	}
	return s.add(d.paths, t)
}

// ---------------------------------------------------------------------------------------------------------------- exported files (Reveal)
func (s *Svc) noteExported(paths ...string) {
	s.mu.Lock()
	for _, p := range paths {
		if p != "" && filepath.IsAbs(p) {
			s.exported[filepath.Clean(p)] = true
		}
	}
	s.mu.Unlock()
}

func (s *Svc) isExported(p string) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.exported[filepath.Clean(p)]
}

// ---------------------------------------------------------------------------------------------------------------- proxy
func canonicalAPIPath(r *http.Request) bool {
	p := r.URL.Path
	esc := strings.ToLower(r.URL.EscapedPath())
	if !strings.HasPrefix(strings.TrimLeft(pathpkg.Clean("/"+p), "/")+"/", "api/sp/") && !strings.HasPrefix(strings.TrimLeft(p, "/")+"/", "api/sp/") {
		return true
	}
	if strings.Contains(esc, "%2f") || strings.Contains(esc, "%2e") || strings.Contains(esc, "%5c") || strings.Contains(p, "\\") {
		return false
	}
	return p == pathpkg.Clean(p) && strings.HasPrefix(p, apiPrefix)
}

const placeholder = `<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>2T5 Sync+</title>
<style>:root{color-scheme:light dark}body{font:15px/1.5 system-ui,sans-serif;margin:0;display:grid;place-items:center;min-height:100vh}main{max-width:640px;padding:24px}</style>
<main><h1>2T5 Sync+</h1><p>The window is not installed yet. The service is running.</p></main>`

const errPage = `<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>2T5 Sync+</title>
<style>:root{color-scheme:light dark}body{font:15px/1.5 system-ui,sans-serif;margin:0;display:grid;place-items:center;min-height:100vh}
main{max-width:640px;padding:24px}h1{font-size:20px}pre{white-space:pre-wrap;background:rgba(127,127,127,.15);padding:12px}
button{font:inherit;padding:8px 14px;border:1px solid rgba(127,127,127,.5);background:transparent;color:inherit}</style>
<main><h1>%s</h1><pre>%s</pre><p><button onclick="location.reload()">Try again</button></p></main>`

func pathStrings(m map[string]any, keys ...string) []string {
	var out []string
	for _, k := range keys {
		switch v := m[k].(type) {
		case string:
			out = append(out, v)
		case []any:
			for _, x := range v {
				if str, ok := x.(string); ok {
					out = append(out, str)
				}
			}
		}
	}
	return out
}

// Handler proxies the window's requests to the service: adds the token on /api/sp/*, refuses page-made paths and folders, never forwards a token the page sent.
func (s *Svc) Handler() http.Handler {
	director := func(r *http.Request) {
		r.URL.Scheme, r.URL.Host = "http", fmt.Sprintf("127.0.0.1:%d", s.child.Port)
		r.Host = r.URL.Host
	}
	rp := &httputil.ReverseProxy{Director: director, FlushInterval: 100 * time.Millisecond}
	rp.Transport = &retryTransport{s: s, rt: http.DefaultTransport}
	rp.ModifyResponse = func(resp *http.Response) error {
		p := resp.Request.URL.Path
		if p == "/sync-plus.html" && resp.StatusCode == 404 { // the page is written by the frontend builder; until it is there, show a plain placeholder
			resp.Body.Close()
			resp.Body = io.NopCloser(strings.NewReader(placeholder))
			resp.StatusCode, resp.Status = 200, "200 OK"
			resp.Header.Set("Content-Type", "text/html; charset=utf-8")
			resp.Header.Del("Content-Length")
			resp.ContentLength = -1
		}
		if p == "/sync-plus.html" && resp.StatusCode >= 400 && resp.StatusCode != 404 { // never raw JSON in the window (2026-11-10): say what is wrong, offer Try again
			resp.Body.Close()
			why := fmt.Sprintf("The Sync+ service answered with an error (HTTP %d). If it says unauthorized, the service was restarted: choose Try again, or quit Sync+ and open it again.", resp.StatusCode)
			resp.Body = io.NopCloser(strings.NewReader(fmt.Sprintf(errPage, html.EscapeString("The Sync+ service did not accept the window"), html.EscapeString(why))))
			resp.StatusCode, resp.Status = http.StatusBadGateway, "502 Bad Gateway"
			resp.Header.Set("Content-Type", "text/html; charset=utf-8")
			resp.Header.Del("Content-Length")
			resp.ContentLength = -1
		}
		if resp.Request.Method == http.MethodGet && strings.HasPrefix(p, "/api/sp/export/") && resp.StatusCode == 200 && !strings.HasSuffix(p, "/preview") {
			b, _ := io.ReadAll(io.LimitReader(resp.Body, 4<<20))
			resp.Body.Close()
			resp.Body = io.NopCloser(bytes.NewReader(b))
			var m struct {
				Files []struct {
					Path string `json:"path"`
				} `json:"files"`
			}
			if json.Unmarshal(b, &m) == nil {
				for _, f := range m.Files {
					s.noteExported(f.Path)
				}
			}
		}
		return nil
	}
	rp.ErrorHandler = func(w http.ResponseWriter, r *http.Request, err error) {
		msg, title := err.Error(), "The Sync+ service does not answer"
		if e := s.getErr(); e != "" {
			msg = e + "\n\n" + msg
		}
		if strings.Contains(msg, "incomplete") {
			title = "This copy of 2T5 Sync+ is incomplete"
		}
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		w.WriteHeader(http.StatusBadGateway)
		fmt.Fprintf(w, errPage, html.EscapeString(title), html.EscapeString(msg))
	}
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/" || r.URL.Path == "" {
			r.URL.Path = "/sync-plus.html"
		}
		if !canonicalAPIPath(r) {
			http.Error(w, `{"error":"that address is not in its plain form"}`, http.StatusBadRequest)
			return
		}
		if !strings.HasPrefix(r.URL.Path, apiPrefix) {
			if err := s.waitReady(s.readyWait); err != nil {
				rp.ErrorHandler(w, r, err)
				return
			}
		}
		if strings.HasPrefix(r.URL.Path, apiPrefix) {
			if r.Method == http.MethodPost {
				b, _ := io.ReadAll(io.LimitReader(r.Body, maxBody+1))
				if int64(len(b)) > maxBody { // never forward a cut-off body (the guards below would have seen only a prefix)
					http.Error(w, `{"error":"that request is too large"}`, http.StatusRequestEntityTooLarge)
					return
				}
				var m map[string]any
				if len(bytes.TrimSpace(b)) > 0 {
					// Fail closed: a body Go cannot parse (NaN, Infinity, ...) is one Python's json.loads might accept, with the grant checks skipped. What is forwarded is the
					// re-encoded document Go itself checked, so both sides see the same JSON.
					dec := json.NewDecoder(bytes.NewReader(b))
					dec.UseNumber()
					var tail json.RawMessage
					if err := dec.Decode(&m); err != nil || m == nil || dec.Decode(&tail) != io.EOF {
						http.Error(w, `{"error":"that request is not a plain JSON object"}`, http.StatusBadRequest)
						return
					}
					if nb, err := json.Marshal(m); err == nil {
						b = nb
					}
				}
				if r.URL.Path == "/api/sp/add" { // a path may come from the page ONLY if the user just chose it in a native dialog
					if !s.takeGrants(pathStrings(m, "paths", "path")) {
						http.Error(w, `{"error":"the page cannot hand over a path the user did not just choose in the Add dialog"}`, http.StatusForbidden)
						return
					}
				} else if _, has := m["paths"]; has {
					http.Error(w, `{"error":"the page cannot hand over paths"}`, http.StatusForbidden)
					return
				}
				if r.URL.Path == "/api/sp/export" || r.URL.Path == "/api/sp/settings" {
					if dirs := pathStrings(m, "folder", "export_folder"); len(dirs) > 0 && !s.takeFolderGrants(dirs) {
						http.Error(w, `{"error":"the page cannot hand over a folder the user did not just choose with the Choose button"}`, http.StatusForbidden)
						return
					}
				}
				r.Body = io.NopCloser(bytes.NewReader(b))
				r.ContentLength = int64(len(b))
			}
			r.Header.Set(tokenHeader, s.curToken())
		} else {
			r.Header.Del(tokenHeader)
		}
		rp.ServeHTTP(w, r)
	})
}

// retryTransport: a 401 on an /api/sp/ route means the service has a new token: read the file again and send the request once more (GET/HEAD only; the body of a POST is gone).
type retryTransport struct {
	s  *Svc
	rt http.RoundTripper
}

func (t *retryTransport) RoundTrip(r *http.Request) (*http.Response, error) {
	resp, err := t.rt.RoundTrip(r)
	if err != nil || !strings.HasPrefix(r.URL.Path, apiPrefix) {
		return resp, err
	}
	if resp.StatusCode == 401 && (r.Method == http.MethodGet || r.Method == http.MethodHead) {
		resp.Body.Close()
		t.s.readToken()
		r2 := r.Clone(r.Context())
		r2.Header.Set(tokenHeader, t.s.curToken())
		return t.rt.RoundTrip(r2)
	}
	return resp, nil
}

var _ = url.Parse
