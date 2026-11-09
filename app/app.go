package main

import (
	"context"
	"encoding/json"
	"fmt"
	"html"
	"io"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"os/exec"
	"strconv"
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
		return nil, fmt.Errorf("health answered %d with something that is not JSON: %.120s", resp.StatusCode, string(b))
	}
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
	if _, err := a.Health(); err == nil {
		a.setErr("")
		return nil
	} else {
		a.setErr(err.Error())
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
<main><h1>The 2T5 DIT+ server does not answer</h1><p>Offloads run in the server, not in this window. The real reason:</p><pre>%s</pre>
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
		w.WriteHeader(http.StatusBadGateway)
		fmt.Fprintf(w, errPage, html.EscapeString(msg))
	}
	mux := http.NewServeMux()
	mux.HandleFunc("/_native/open", a.openHandler)
	mux.HandleFunc("/_native/install", a.installHandler)
	mux.HandleFunc("/_native/shell", a.shellHandler) // REPORT-LINKS
	mux.HandleFunc("/api/fs/choose", a.chooseHandler(p)) // the native folder chooser (UI round 2); in tests / a browser the server answers
	mux.Handle("/", p)
	return mux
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
