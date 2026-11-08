package main

import (
	"encoding/json"
	"fmt"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"time"
)

// First run of the installable app. The .app carries its own Python and program files (Contents/Resources/runtime). The background service is a
// launchd job that does not exist on a clean Mac, so the first time the window opens it asks, in plain words, and only then sets the service up
// by running the bundled installer (python -m dit.installer install --yes). Nothing is copied or started before the person presses the button.

// detectBundle returns the .app path when this program runs from inside a built bundle that holds the runtime, else "".
func detectBundle() string {
	exe, err := os.Executable()
	if err != nil {
		return ""
	}
	if r, err := filepath.EvalSymlinks(exe); err == nil {
		exe = r
	}
	macos := filepath.Dir(exe)
	contents := filepath.Dir(macos)
	if filepath.Base(macos) != "MacOS" || filepath.Base(contents) != "Contents" {
		return ""
	}
	app := filepath.Dir(contents)
	if _, err := os.Stat(filepath.Join(bundleRuntime(app), "python", "bin", "python3.12")); err != nil {
		return ""
	}
	return app
}

func bundleRuntime(app string) string { return filepath.Join(app, "Contents", "Resources", "runtime") }

func (a *App) plistPath() string {
	home, _ := os.UserHomeDir()
	if a.home != "" {
		home = a.home
	}
	return filepath.Join(home, "Library", "LaunchAgents", a.label+".plist")
}

// runInstaller runs the bundled installer. Tests replace it with a.installFn.
func (a *App) runInstaller(args ...string) ([]byte, error) {
	rt := bundleRuntime(a.bundle)
	full := append([]string{"-s", "-m", "dit.installer"}, args...)
	cmd := exec.Command(filepath.Join(rt, "python", "bin", "python3.12"), full...)
	cmd.Dir = filepath.Join(rt, "app")
	cmd.Env = append(os.Environ(), "PYTHONPATH="+filepath.Join(rt, "app"), "PYTHONNOUSERSITE=1", "PYTHONDONTWRITEBYTECODE=1")
	return cmd.CombinedOutput()
}

// SetupNeeded: inside a bundle with no service entry (first run), or whose entry points at a runtime that is gone (the app was moved or replaced).
func (a *App) SetupNeeded() (needed bool, repair bool) {
	if a.bundle == "" || a.noLaunc {
		return false, false
	}
	if _, err := os.Stat(a.plistPath()); err != nil {
		return true, false
	}
	out, err := a.runInstaller("status", "--label", a.label)
	if err != nil {
		return false, false // cannot tell: show the server's own reason instead of asking again
	}
	var st struct {
		NeedsRepair bool `json:"needs_repair"`
	}
	if json.Unmarshal(out, &st) == nil && st.NeedsRepair {
		return true, true
	}
	return false, false
}

// Install sets the service up (the person pressed the button) and waits for the server to answer.
func (a *App) Install() error {
	fn := a.installFn
	if fn == nil {
		fn = func() ([]byte, error) {
			return a.runInstaller("install", "--app", a.bundle, "--label", a.label, "--port", a.port, "--yes")
		}
	}
	out, err := fn()
	if err != nil {
		var m struct {
			Error string `json:"error"`
		}
		msg := strings.TrimSpace(string(out))
		if json.Unmarshal(out, &m) == nil && m.Error != "" {
			msg = m.Error
		}
		return fmt.Errorf("%s", msg)
	}
	return a.EnsureServer(30 * time.Second)
}

// offloadsRunning: how many offloads the running service reports in /api/health "running" (0 when it does not answer).
func (a *App) offloadsRunning() int {
	m, _ := a.Health()
	r, _ := m["running"].([]any)
	return len(r)
}

func (a *App) installHandler(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost || a.bundle == "" {
		http.Error(w, "not allowed", http.StatusForbidden)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	// Installing stops the running service first. Never do that when setup is not needed (a second press, a stale page) or while an offload is copying.
	if need, _ := a.SetupNeeded(); !need {
		w.WriteHeader(http.StatusConflict)
		json.NewEncoder(w).Encode(map[string]any{"ok": false, "error": "2T5 DIT+ is already set up on this Mac. Nothing was changed."})
		return
	}
	if n := a.offloadsRunning(); n > 0 {
		w.WriteHeader(http.StatusConflict)
		json.NewEncoder(w).Encode(map[string]any{"ok": false, "error": fmt.Sprintf("%d offload(s) are copying right now. Setting up restarts the service and would stop the copy in the middle of a file. Try again when they are finished.", n)})
		return
	}
	if err := a.Install(); err != nil {
		w.WriteHeader(http.StatusInternalServerError)
		json.NewEncoder(w).Encode(map[string]any{"ok": false, "error": err.Error()})
		return
	}
	json.NewEncoder(w).Encode(map[string]any{"ok": true})
}

const firstRunCSS = `:root{color-scheme:light dark}body{font:15px/1.5 system-ui,sans-serif;margin:0;display:grid;place-items:center;min-height:100vh}
main{max-width:640px;padding:24px}h1{font-size:20px;margin:0 0 8px}ul{margin:8px 0 12px;padding-left:20px}li{margin:4px 0}
button{font:inherit;padding:8px 16px;border-radius:0;border:1px solid rgba(127,127,127,.6);background:transparent;color:inherit;cursor:pointer}
pre{white-space:pre-wrap;border:1px solid rgba(127,127,127,.4);padding:10px;border-radius:0}.muted{opacity:.7}`

// FirstRunPage is the consent screen. repair = the app was moved, the service entry exists but points at a runtime that is gone.
func FirstRunPage(repair bool) string {
	head, lead := "Set up 2T5 DIT+", "2T5 DIT+ needs a small background service. It watches for camera cards, so offloads keep running when this window is closed."
	if repair {
		head, lead = "Set 2T5 DIT+ up again", "The background service points at program files that are no longer there (the app was moved or replaced). It needs to be set up again."
	}
	return `<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>2T5 DIT+</title><style>` + firstRunCSS + `</style><main>` +
		`<h1>` + head + `</h1><p>` + lead + `</p><p>If you press the button, the app will:</p><ul>` +
		`<li>copy its program files to <b>~/Library/Application Support/2T5 DIT+</b></li>` +
		`<li>add one start-up entry in <b>~/Library/LaunchAgents</b> so the service starts when you log in</li>` +
		`<li>start the service. macOS will say "2T5 DIT+ added items that can run in the background": leave it allowed</li></ul>` +
		`<p>Nothing is deleted, and no card or drive is touched.</p>` +
		`<p><button id="go">Set up 2T5 DIT+</button></p><pre id="msg" hidden></pre>` +
		`<script>document.getElementById('go').onclick=function(){var b=this,m=document.getElementById('msg');b.disabled=true;b.textContent='Setting up. This takes a moment.';m.hidden=true;` +
		`fetch('/_native/install',{method:'POST'}).then(function(r){return r.json()}).then(function(j){if(j.ok){location.reload()}else{throw new Error(j.error||'unknown error')}})` +
		`.catch(function(e){b.disabled=false;b.textContent='Try again';m.hidden=false;m.textContent='Setup did not finish. The real reason:\n'+e.message})}</script></main>`
}
