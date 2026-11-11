//go:build nativeprobe

package main

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
	"sync"
	"time"

	"github.com/wailsapp/wails/v2"
	"github.com/wailsapp/wails/v2/pkg/options"
	"github.com/wailsapp/wails/v2/pkg/options/assetserver"
	wruntime "github.com/wailsapp/wails/v2/pkg/runtime"
)

// NATIVE POST-BODY PROBE (2026-11-11, test build only: -tags nativeprobe). Runs the REAL window path (WKWebView custom-scheme handler -> Wails asset server -> a.Handler() -> reverse proxy -> the server
// on DIT_APP_PORT) with the window HIDDEN (never ordered to the front), makes the page send the same fetch POSTs the DIT page sends (JSON body + Content-Type + X-DIT-Want-State), and prints one JSON line:
// what the page got back, and what the Go handler received for every request (Content-Length, Transfer-Encoding, bytes the body really held) BEFORE anything of ours touches the request.
// Only ever point it at a TEST server (it creates a project): DIT_APP_PORT must be set explicitly.

const probeHTML = `<!doctype html><meta charset=utf-8><title>probe</title><body>probe<script>window.__raw = window.fetch.bind(window);</script><script src="/window-token.js"></script><script>
const H = { 'Content-Type': 'application/json', 'X-DIT-Want-State': '1' };
async function post(p, b, path, xh) { const r = await fetch(path || ('/api' + p), { method: 'POST', headers: Object.assign({}, H, xh || {}), body: JSON.stringify(b) }); let j = {}; try { j = await r.json(); } catch (e) {} return { status: r.status, j }; }
(async () => {
  const out = { scheme: location.protocol, steps: {} };
  try {
    const pad = 'x'.repeat(200000);
    out.steps.create = await post('/project', { name: '2026-11-PROBE', client: 'probe', notes: '', daily_gb: 200 });
    out.steps.createBig = await post('/project', { name: '2026-11-PROBE-BIG', client: 'probe', notes: pad, daily_gb: 200 });
    const l = await (await fetch('/api/projects')).json(); out.steps.list = (l.projects || []).map((p) => p.name);
    const pid = (out.steps.create.j || {}).id;
    out.steps.active = await post('/project/active', { id: pid });
    out.steps.setting = await post('/settings', { auto_open_day: false });
    out.steps.assign = await post('/drive/assign', { drive_id: 999999, project_id: pid, role: 'A' });
    out.steps.choose = await post('/drives/nosuchdrive/choose', { role: 'A' });
    out.steps.fschoose = await post('/fs/choose', { start: '/tmp' });
    out.steps.shell = await post('', { op: 'reveal', path: '/probe-not-granted' }, '/_native/shell', { 'X-DIT-Native': '1' });
    /* WINDOW CREDENTIAL (fix/sync-zoom-window-token): the page load sets the cookie; does the scheme handler keep it? then the wrapper's renew path, then again after the server was restarted (new token) */
    const rawPost = async () => { const r = await window.__raw('/api/settings', { method: 'POST', headers: H, body: JSON.stringify({ auto_open_day: false }) }); let j = {}; try { j = await r.json(); } catch (e) {} return { status: r.status, code: j.code || '', error: j.error || '' }; };
    out.steps.cookiePage = (await window.__raw('/standalone.html')).status;
    out.steps.cookieOnly = await rawPost();
    const a = await post('/settings', { auto_open_day: false });
    out.steps.guard1 = { status: a.status, renewed: window.DITWindow.renewed() };
    await window.__raw('/__probe/gate');
    out.steps.afterRestartRaw = await rawPost();
    const b = await post('/settings', { auto_open_day: true });
    out.steps.guard2 = { status: b.status, renewed: window.DITWindow.renewed() };
  } catch (e) { out.error = String(e); }
  await fetch('/__probe/result', { method: 'POST', headers: H, body: JSON.stringify(out) });
})();
</script>`

type probeRec struct {
	Method           string   `json:"method"`
	Path             string   `json:"path"`
	ContentLength    int64    `json:"content_length"`
	TransferEncoding []string `json:"transfer_encoding"`
	BodyBytes        int64    `json:"body_bytes"`
	HeaderXBody      bool     `json:"has_x_dit_body"`
}

type countBody struct {
	io.ReadCloser
	n *int64
}

func (c countBody) Read(p []byte) (int, error) { n, err := c.ReadCloser.Read(p); *c.n += int64(n); return n, err }

func runProbe(a *App) (int, bool) {
	if os.Getenv("DIT_APP_PORT") == "" {
		fmt.Println(`{"error":"DIT_APP_PORT must be set: the probe creates a project and must only talk to a test server"}`)
		return 2, true
	}
	var mu sync.Mutex
	var recs []probeRec
	var result []byte
	done := make(chan struct{})
	var once sync.Once
	var cctx context.Context
	inner := a.Handler()
	h := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method == http.MethodGet && r.URL.Path == "/" {
			w.Header().Set("Content-Type", "text/html; charset=utf-8")
			io.WriteString(w, probeHTML)
			return
		}
		if r.URL.Path == "/__probe/gate" { // the test restarts the server while the page waits here (DIT_PROBE_GATE = a file the test writes when it is done); without it, no wait
			if g := os.Getenv("DIT_PROBE_GATE"); g != "" {
				_ = os.WriteFile(g+".ready", []byte("1"), 0o644)
				for i := 0; i < 600; i++ {
					if _, err := os.Stat(g); err == nil {
						break
					}
					time.Sleep(100 * time.Millisecond)
				}
			}
			w.WriteHeader(http.StatusNoContent)
			return
		}
		if r.URL.Path == "/__probe/result" {
			b, _ := io.ReadAll(r.Body)
			mu.Lock()
			result = b
			mu.Unlock()
			w.WriteHeader(http.StatusNoContent)
			once.Do(func() { close(done) })
			return
		}
		rec := probeRec{Method: r.Method, Path: r.URL.Path, ContentLength: r.ContentLength, TransferEncoding: r.TransferEncoding, HeaderXBody: r.Header.Get("X-DIT-Body") != ""}
		if r.Body != nil {
			r.Body = countBody{r.Body, &rec.BodyBytes}
		}
		inner.ServeHTTP(w, r)
		if r.Method == http.MethodPost {
			mu.Lock()
			recs = append(recs, rec)
			mu.Unlock()
		}
	})
	code := 0
	go func() {
		select {
		case <-done:
		case <-time.After(60 * time.Second):
			code = 3
		}
		time.Sleep(300 * time.Millisecond)
		if cctx != nil {
			wruntime.Quit(cctx)
		}
	}()
	err := wails.Run(&options.App{
		Title: "2T5 DIT+ probe", Width: 400, Height: 300, StartHidden: true,
		AssetServer: &assetserver.Options{Handler: h},
		OnStartup:   func(ctx context.Context) { cctx = ctx; a.setCtx(ctx) },
	})
	mu.Lock()
	defer mu.Unlock()
	var res any
	_ = json.Unmarshal(result, &res)
	out := map[string]any{"result": res, "received": recs, "wails_error": fmt.Sprint(err)}
	b, _ := json.Marshal(out)
	fmt.Println(string(b))
	if res == nil && code == 0 {
		code = 3
	}
	return code, true
}
