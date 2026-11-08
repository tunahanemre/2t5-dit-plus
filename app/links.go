package main

// REPORT-LINKS (fix/report-links): the native window cannot follow target=_blank links or save a download by itself, so the page asks this shell.
// Bound as window.go.main.Shell (OpenURL, OpenReport, Reveal) and also reachable as POST /_native/shell (same code), so it works even if the
// webview did not inject the Wails bindings. The page never sends a file path to open: it sends a report ID, the server names the file (only
// under its reports folder) and this shell re-checks it. Reveal is only for files this shell opened or saved itself.

import (
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strings"
)

// LinkResult is what the page gets back.
type LinkResult struct {
	OK     bool   `json:"ok"`
	Action string `json:"action,omitempty"` // opened | saved | external
	Name   string `json:"name,omitempty"`
	Path   string `json:"path,omitempty"`
	Folder string `json:"folder,omitempty"`
	Error  string `json:"error,omitempty"`
}

// Shell is the object the page sees as window.go.main.Shell.
type Shell struct{ a *App }

func (s *Shell) OpenURL(u string) LinkResult      { return s.a.openURL(u) }
func (s *Shell) OpenReport(id int) LinkResult     { return s.a.openReport(id) }
func (s *Shell) Reveal(path string) LinkResult    { return s.a.reveal(path) }

func fail(msg string) LinkResult { return LinkResult{Error: msg} }

// openURL: https pages, System Settings panes, and this server's own /api/ pages (job log). Nothing else (no file:, javascript:, other ports).
func (a *App) openURL(raw string) LinkResult {
	if strings.HasPrefix(raw, "/api/") { // a page of this server, named by path (the window's own origin is not the server's port)
		raw = a.base() + raw
	}
	u, err := url.Parse(strings.TrimSpace(raw))
	if err != nil || raw == "" {
		return fail("not an address")
	}
	switch {
	case u.Scheme == "https" && u.Host != "":
	case u.Scheme == "x-apple.systempreferences":
	case u.Scheme == "http" && (u.Host == "127.0.0.1:"+a.port || u.Host == "localhost:"+a.port) && strings.HasPrefix(u.Path, "/api/"):
	default:
		return fail("this address is not allowed")
	}
	a.opener(u.String())
	return LinkResult{OK: true, Action: "external"}
}

type whereDoc struct {
	ID   int    `json:"id"`
	Fmt  string `json:"fmt"`
	Name string `json:"name"`
	Path string `json:"path"`
}

func (a *App) openReport(id int) LinkResult {
	if id <= 0 {
		return fail("no such report")
	}
	resp, err := a.client.Get(fmt.Sprintf("%s/api/report/%d/where", a.base(), id))
	if err != nil {
		return fail("the server does not answer")
	}
	defer resp.Body.Close()
	if resp.StatusCode != 200 {
		return fail("this report file is not on this Mac")
	}
	var d whereDoc
	if json.NewDecoder(io.LimitReader(resp.Body, 1<<16)).Decode(&d) != nil || d.ID != id {
		return fail("unreadable answer from the server")
	}
	ok := map[string]bool{"html": true, "pdf": true, "json": true, "csv": true}
	p := filepath.Clean(d.Path)
	if !ok[d.Fmt] || !filepath.IsAbs(p) || strings.TrimPrefix(strings.ToLower(filepath.Ext(p)), ".") != d.Fmt || strings.Contains(p, "/reports/") == false {
		return fail("not a report file")
	}
	st, err := os.Stat(p)
	if err != nil || !st.Mode().IsRegular() {
		return fail("the report file is missing")
	}
	a.allow(p)
	if d.Fmt == "html" || d.Fmt == "pdf" { // the Mac's default viewer
		a.opener(p)
		return LinkResult{OK: true, Action: "opened", Name: filepath.Base(p), Path: p, Folder: filepath.Dir(p)}
	}
	home, err := os.UserHomeDir() // json / csv: a copy in Downloads, never overwriting
	if err != nil {
		return fail("no home folder")
	}
	dl := filepath.Join(home, "Downloads")
	if err := os.MkdirAll(dl, 0o755); err != nil {
		return fail("cannot use Downloads")
	}
	dst, err := copyUnique(p, dl)
	if err != nil {
		return fail("could not save: " + err.Error())
	}
	a.allow(dst)
	return LinkResult{OK: true, Action: "saved", Name: filepath.Base(dst), Path: dst, Folder: dl}
}

func copyUnique(src, dir string) (string, error) {
	base := filepath.Base(src)
	ext := filepath.Ext(base)
	stem := strings.TrimSuffix(base, ext)
	in, err := os.Open(src)
	if err != nil {
		return "", err
	}
	defer in.Close()
	for i := 0; i < 500; i++ {
		name := base
		if i > 0 {
			name = fmt.Sprintf("%s (%d)%s", stem, i, ext)
		}
		dst := filepath.Join(dir, name)
		out, err := os.OpenFile(dst, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o644)
		if os.IsExist(err) {
			continue
		}
		if err != nil {
			return "", err
		}
		if _, err = io.Copy(out, in); err != nil {
			out.Close()
			os.Remove(dst)
			return "", err
		}
		return dst, out.Close()
	}
	return "", fmt.Errorf("too many files with this name")
}

func (a *App) allow(p string) {
	a.mu.Lock()
	if a.granted == nil {
		a.granted = map[string]bool{}
	}
	a.granted[p] = true
	a.mu.Unlock()
}

func (a *App) reveal(p string) LinkResult {
	p = filepath.Clean(p)
	a.mu.Lock()
	ok := a.granted[p]
	a.mu.Unlock()
	if !ok {
		return fail("this file was not opened or saved by this window")
	}
	a.opener("-R", p)
	return LinkResult{OK: true, Action: "opened", Path: p}
}

// shellHandler is POST /_native/shell with {"op":"url"|"report"|"reveal", ...}. The X-DIT-Native header keeps a stray cross-site form from reaching it.
func (a *App) shellHandler(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("X-DIT-Shell", "1") // the page asks once with a GET to learn it is inside the native window
	if r.Method == http.MethodGet {
		w.WriteHeader(http.StatusNoContent)
		return
	}
	if r.Method != http.MethodPost || r.Header.Get("X-DIT-Native") != "1" {
		http.Error(w, "not allowed", http.StatusForbidden)
		return
	}
	var q struct {
		Op   string `json:"op"`
		URL  string `json:"url"`
		ID   int    `json:"id"`
		Path string `json:"path"`
	}
	if json.NewDecoder(io.LimitReader(r.Body, 1<<16)).Decode(&q) != nil {
		http.Error(w, "bad request", http.StatusBadRequest)
		return
	}
	var res LinkResult
	switch q.Op {
	case "url":
		res = a.openURL(q.URL)
	case "report":
		res = a.openReport(q.ID)
	case "reveal":
		res = a.reveal(q.Path)
	default:
		res = fail("unknown operation")
	}
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(res)
}
