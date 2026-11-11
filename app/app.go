package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"html"
	"io"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"os/exec"
	"strconv"
	"strings"
	"sync"
	"time"
)

// App is the native window around the DIT server. The server is a launchd job (com.2t5.dit-server) and stays the server: offloads keep running with
// the window closed. This app only attaches to it (or asks launchd to start it) and shows its page; it never copies anything itself.
type App struct {
	port      string
	label     string
	noLaunc   bool // sandbox / tests: never touch launchd
	client    *http.Client
	mu        sync.Mutex
	ensureMu  sync.Mutex // one start attempt at a time (the window start-up and a "Try again" reload must not both kickstart)
	foreign   bool       // the last health probe found another program on the port
	lastErr   string
	probe     *Prober                // tests only: a fake Mac
	bundle    string                 // the .app this program runs from, when it holds the runtime (an installed or downloaded build); "" when run from a source checkout
	home      string                 // tests only: a fake home for the service entry
	installFn func() ([]byte, error) // tests only: replaces the bundled installer
	opened    [][]string             // tests only: what would have been opened
	granted   map[string]bool        // REPORT-LINKS: files this window opened or saved (the only ones Reveal accepts)
	ctx       context.Context        // the Wails window context (set at startup): the folder chooser needs it
	chooseFn  func(start string) (string, error) // tests only: replaces the native folder dialog
}

func NewApp(port, label string, noLaunchd bool) *App {
	return &App{port: port, label: label, noLaunc: noLaunchd, bundle: detectBundle(), client: &http.Client{Timeout: 2 * time.Second}}
}

func (a *App) base() string { return "http://127.0.0.1:" + a.port }

// foreignErr: something answers on the port but it is not the DIT+ service. The window never loads it (it could be any program's page or API).
type foreignErr struct {
	port string
	code int
}

func (e foreignErr) Error() string {
	return fmt.Sprintf("another program answers on port %s (HTTP %d), not the 2T5 DIT+ service. Nothing was loaded from it", e.port, e.code)
}

func (a *App) getCtx() context.Context { a.mu.Lock(); defer a.mu.Unlock(); return a.ctx }
func (a *App) setForeign(v bool) { a.mu.Lock(); a.foreign = v; a.mu.Unlock() }
func (a *App) isForeign() bool   { a.mu.Lock(); defer a.mu.Unlock(); return a.foreign }

func (a *App) setErr(s string) { a.mu.Lock(); a.lastErr = s; a.mu.Unlock() }
func (a *App) getErr() string  { a.mu.Lock(); defer a.mu.Unlock(); return a.lastErr }

// Health asks the server. The returned error is the REAL reason (connection refused, 503 starting: data volume ..., bad JSON).
func (a *App) Health() (map[string]any, error) {
	resp, err := a.client.Get(a.base() + "/api/health")
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	b, _ := io.ReadAll(resp.Body)
	var m map[string]any
	if err := json.Unmarshal(b, &m); err != nil {
		a.setForeign(true)
		return nil, foreignErr{port: a.port, code: resp.StatusCode}
	}
	if _, has := m["ok"]; !has { // the DIT+ health answer always has "ok"; another program's JSON (e.g. a 401 {"error":"unauthorized"}) does not
		a.setForeign(true)
		return nil, foreignErr{port: a.port, code: resp.StatusCode}
	}
	a.setForeign(false)
	if ok, _ := m["ok"].(bool); !ok {
		why := fmt.Sprint(m["starting"])
		if e, has := m["error"]; has {
			why = fmt.Sprint(e)
		}
		return m, fmt.Errorf("the server is up but not ready: %s", why)
	}
	return m, nil
}

func (a *App) launchctl(args ...string) (string, error) {
	out, err := exec.Command("/bin/launchctl", args...).CombinedOutput()
	return string(out), err
}

// EnsureServer: attach if it answers; else bootstrap/kickstart the launchd job (never `kickstart -k`, which would kill a running offload) and wait up to wait.
func (a *App) EnsureServer(wait time.Duration) error {
	a.ensureMu.Lock()
	defer a.ensureMu.Unlock()
	if _, err := a.Health(); err == nil {
		a.setErr("")
		return nil
	} else {
		a.setErr(err.Error())
		if errors.As(err, new(foreignErr)) { // starting launchd cannot fix a port another program holds
			return err
		}
	}
	if a.noLaunc {
		return fmt.Errorf("the 2T5 DIT+ server does not answer at %s (%s). Starting it through launchd is switched off here", a.base(), a.getErr())
	}
	uid := strconv.Itoa(os.Getuid())
	dom := "gui/" + uid
	if _, err := a.launchctl("print", dom+"/"+a.label); err != nil {
		plist := a.plistPath()
		if _, serr := os.Stat(plist); serr != nil && a.bundle != "" {
			return fmt.Errorf("2T5 DIT+ has not been set up on this Mac yet (there is no start-up entry %s). The window asks before it sets up", a.label)
		}
		if out, err := a.launchctl("bootstrap", dom, plist); err != nil {
			return fmt.Errorf("the 2T5 DIT+ server does not answer and launchd would not load %s: %s %s", a.label, err, out)
		}
	} else if out, err := a.launchctl("kickstart", dom+"/"+a.label); err != nil {
		return fmt.Errorf("the 2T5 DIT+ server does not answer and launchd would not start it: %s %s", err, out)
	}
	deadline := time.Now().Add(wait)
	var last error
	for time.Now().Before(deadline) {
		if _, last = a.Health(); last == nil {
			a.setErr("")
			return nil
		}
		time.Sleep(500 * time.Millisecond)
	}
	return fmt.Errorf("started %s through launchd but the server still does not answer after %s: %v", a.label, wait, last)
}

func (a *App) startup() {
	go func() {
		if need, _ := a.SetupNeeded(); need {
			return // the window shows the set-up screen; nothing is started before the person agrees
		}
		if err := a.EnsureServer(20 * time.Second); err != nil {
			a.setErr(err.Error())
		} else {
			a.recheck()
		}
	}()
}

const errPage = `<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>2T5 DIT+</title>
<style>:root{color-scheme:light dark}body{font:15px/1.5 system-ui,sans-serif;margin:0;display:grid;place-items:center;min-height:100vh}
main{max-width:640px;padding:24px}h1{font-size:20px}pre{white-space:pre-wrap;background:rgba(127,127,127,.15);padding:12px;border-radius:0}
button{font:inherit;padding:8px 14px;border-radius:0;border:1px solid rgba(127,127,127,.5);background:transparent;color:inherit}</style>
<main><h1>%s</h1><p>Offloads run in the server, not in this window. The real reason:</p><pre>%s</pre>
<p><button onclick="location.reload()">Try again</button></p></main>`

// Handler proxies everything to the local server (same origin for the page, the API and the live stream). When the server is down it shows the real error.
func (a *App) Handler() http.Handler {
	target, _ := url.Parse(a.base())
	p := httputil.NewSingleHostReverseProxy(target)
	p.FlushInterval = 100 * time.Millisecond // server-sent events must not be buffered
	p.ErrorHandler = func(w http.ResponseWriter, r *http.Request, err error) {
		msg := err.Error()
		if e := a.getErr(); e != "" {
			msg = e + "\n\n" + msg
		}
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		if need, repair := a.SetupNeeded(); need { // a built app has everything inside: the only thing missing is the service entry, which it offers to set up
			w.WriteHeader(http.StatusServiceUnavailable)
			fmt.Fprint(w, FirstRunPage(repair))
			return
		}
		if ms := a.prereqs(); len(ms) > 0 { // something this Mac lacks: say what and how to get it, not only "the server does not answer"
			w.WriteHeader(http.StatusServiceUnavailable)
			fmt.Fprint(w, PrereqPage(ms, msg))
			return
		}
		a.writeErrPage(w, msg)
	}
	mux := http.NewServeMux()
	mux.HandleFunc("/_native/open", a.openHandler)
	mux.HandleFunc("/_native/install", a.installHandler)
	mux.HandleFunc("/_native/shell", a.shellHandler) // REPORT-LINKS
	mux.HandleFunc("/api/fs/choose", a.chooseHandler(p)) // the native folder chooser (UI round 2); in tests / a browser the server answers
	mux.Handle("/", a.gate(p))
	return fixBody(mux)
}

// maxBody is the largest request body the window forwards (the server's own caps are lower: 2 MB, a 20 MB LUT).
const maxBody = 32 << 20

// fixBody: NATIVE POST-BODY (2026-11-11). Wails' macOS scheme handler hands the handler a request whose body is a stream of unknown length (ContentLength -1). httputil.ReverseProxy then forwards it as
// Transfer-Encoding: chunked, and the Python server only ever read Content-Length, so EVERY POST from the window reached it EMPTY ("Type a project name first." with the name typed; project switch,
// drive roles, settings and the rest silently did nothing). The window never lost the body: the server did not read chunked. Here the body is read whole and forwarded with a real Content-Length, so the
// server (which now also reads chunked) sees exactly what the page sent, and /_native/* and the folder chooser read the same bytes.
func fixBody(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Body != nil && r.Body != http.NoBody && r.ContentLength < 0 && r.Method != http.MethodGet && r.Method != http.MethodHead {
			b, err := io.ReadAll(http.MaxBytesReader(w, r.Body, maxBody))
			if err != nil {
				http.Error(w, `{"error":"the request body could not be read: `+strings.ReplaceAll(err.Error(), `"`, `'`)+`"}`, http.StatusRequestEntityTooLarge)
				return
			}
			r.Body = io.NopCloser(bytes.NewReader(b))
			r.ContentLength = int64(len(b))
			r.TransferEncoding = nil
			r.Header.Del("Transfer-Encoding")
			r.Header.Set("Content-Length", strconv.Itoa(len(b)))
		}
		next.ServeHTTP(w, r)
	})
}

func (a *App) writeErrPage(w http.ResponseWriter, msg string) {
	head := "The 2T5 DIT+ server does not answer"
	if a.isForeign() {
		head = "Another program is using the 2T5 DIT+ port"
	}
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.WriteHeader(http.StatusBadGateway)
	fmt.Fprintf(w, errPage, head, html.EscapeString(msg))
}

// isDocument: the page load itself (not an API call or a script).
func isDocument(r *http.Request) bool {
	if r.Method != http.MethodGet || strings.HasPrefix(r.URL.Path, "/api/") || strings.HasPrefix(r.URL.Path, "/_native/") {
		return false
	}
	return r.URL.Path == "/" || strings.Contains(r.Header.Get("Accept"), "text/html")
}

// gate runs in front of the proxy. Every page load verifies that the program on the port really is the DIT+ service (health carries "ok"); if the service is down it
// asks launchd to start it (never -k) and tries again, so "Try again" on the error page really retries. Another program's answer is never loaded or shown raw.
func (a *App) gate(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if isDocument(r) {
			_, err := a.Health()
			var fe foreignErr
			if err != nil && !errors.As(err, &fe) && !a.noLaunc {
				if need, _ := a.SetupNeeded(); !need {
					if e2 := a.EnsureServer(20 * time.Second); e2 != nil {
						a.setErr(e2.Error())
					}
					_, err = a.Health()
				}
			}
			if errors.As(err, &fe) {
				a.setErr(err.Error())
				a.writeErrPage(w, err.Error())
				return
			}
		} else if a.isForeign() {
			a.writeErrPage(w, a.getErr())
			return
		}
		next.ServeHTTP(w, r)
	})
}

func (a *App) prober() Prober {
	if a.probe != nil {
		return *a.probe
	}
	return RealProber()
}

// openHandler opens a download page or Terminal for the person. Only the addresses shown on the missing-items page are accepted, and only https ones.
func (a *App) openHandler(w http.ResponseWriter, r *http.Request) {
	q := r.URL.Query()
	switch {
	case q.Get("app") == "Terminal":
		a.opener("-a", "Terminal")
	case allowedLinks(a.prereqs())[q.Get("u")]:
		a.opener(q.Get("u"))
	default:
		http.Error(w, "not allowed", http.StatusForbidden)
		return
	}
	w.WriteHeader(http.StatusNoContent)
}

func (a *App) opener(args ...string) {
	if a.noLaunc || os.Getenv("DIT_NO_GUI_OPEN") != "" { // sandbox / tests: never open anything (DIT_NO_GUI_OPEN added 2026-11-08)
		a.opened = append(a.opened, args)
		return
	}
	_ = exec.Command("/usr/bin/open", args...).Start()
}

// recheck asks the server to look again at what this Mac has (cheap, in the background) every time the app opens, so something that went missing since last time shows at once.
func (a *App) recheck() {
	go func() {
		c := &http.Client{Timeout: 10 * time.Second}
		if resp, err := c.Get(a.base() + "/api/setup/deps?refresh=1"); err == nil {
			resp.Body.Close()
		}
	}()
}
