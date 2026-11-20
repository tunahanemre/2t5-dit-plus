package sa

// The pieces both apps' --selftest use. `--selftest` runs BEFORE any window code: it starts the real service through the real shell code, makes the checks and exits.
// Nothing opens on a screen. It works in a private temporary data folder, so it never touches the app's real folder, and it proves that DIT+'s folders and its launchd job were not touched.

import (
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

// Report collects the checks and prints one JSON line per check and a final summary line.
type Report struct {
	App    string
	Checks []Check
	start  time.Time
}

type Check struct {
	Name   string `json:"check"`
	OK     bool   `json:"ok"`
	Detail string `json:"detail,omitempty"`
}

func NewReport(app string) *Report { return &Report{App: app, start: time.Now()} }

// Add records one check and prints it at once.
func (r *Report) Add(name string, ok bool, detail string) bool {
	c := Check{Name: name, OK: ok, Detail: detail}
	r.Checks = append(r.Checks, c)
	b, _ := json.Marshal(c)
	fmt.Println(string(b))
	return ok
}

// Done prints the summary and returns the exit code (0 only when every check passed).
func (r *Report) Done() int {
	bad := 0
	for _, c := range r.Checks {
		if !c.OK {
			bad++
		}
	}
	b, _ := json.Marshal(map[string]any{"selftest": r.App, "ok": bad == 0, "checks": len(r.Checks), "failed": bad, "seconds": int(time.Since(r.start).Seconds())})
	fmt.Println(string(b))
	if bad > 0 {
		return 1
	}
	return 0
}

// FFmpeg is the bundled, checksum-pinned ffmpeg of the runtime.
func FFmpeg(c *Child) string { return filepath.Join(c.Runtime, "app", "vendor", "ffmpeg", "ffmpeg") }

// MetaSelfTest runs `python -m dit.meta --selftest` in the child's own environment: the bundled ffmpeg and ffprobe must RESOLVE through dit.meta.tool() (the checksum of the signed binary
// matches the bundle's manifest), not merely run. A hash failure after signing is caught here.
func MetaSelfTest(c *Child) (string, bool) {
	_ = os.MkdirAll(c.Dir, 0o700)
	cmd := exec.Command(c.Python, "-m", "dit.meta", "--selftest")
	cmd.Env = c.BuildEnv(0)
	cmd.Dir = c.Dir
	out, err := cmd.CombinedOutput()
	return strings.TrimSpace(string(out)), err == nil
}

// UI fetches a path through the shell's own handler (the one the window uses), the way the window does: no network listener of ours, nothing on a screen.
func UI(h http.Handler, path string) (int, string) {
	srv := httptest.NewServer(h)
	defer srv.Close()
	r, err := http.Get(srv.URL + path)
	if err != nil {
		return 0, err.Error()
	}
	defer r.Body.Close()
	b, _ := io.ReadAll(io.LimitReader(r.Body, 4<<20))
	return r.StatusCode, string(b)
}

// ServeUI serves the shell's own handler (the one the window uses) on a loopback port of its own and blocks until stdin closes or `limit` passes: a headless browser check (Python Playwright)
// can then load exactly what the window loads. Prints one line `UI http://127.0.0.1:<port>/`. Nothing opens on a screen.
func ServeUI(h http.Handler, limit time.Duration) {
	l, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		fmt.Println("UI-ERROR", err)
		return
	}
	srv := &http.Server{Handler: h}
	go func() { _ = srv.Serve(l) }()
	fmt.Printf("UI http://%s/\n", l.Addr().String())
	done := make(chan struct{})
	go func() { _, _ = io.Copy(io.Discard, os.Stdin); close(done) }()
	select {
	case <-done:
	case <-time.After(limit):
	}
	_ = srv.Close()
}

// RSSKB is the resident size of a process in KB (0 when unknown).
func RSSKB(pid int) int {
	b, err := exec.Command("/bin/ps", "-o", "rss=", "-p", strconv.Itoa(pid)).Output()
	if err != nil {
		return 0
	}
	n, _ := strconv.Atoi(strings.TrimSpace(string(b)))
	return n
}

// ProtectedDrives is the number of drives named in this Mac's guard.env (the five lists together).
func ProtectedDrives() int {
	n := 0
	for _, v := range ReadGuard(GuardFile()) {
		for _, x := range strings.Split(v, ",") {
			if strings.TrimSpace(x) != "" {
				n++
			}
		}
	}
	return n
}

// DitSnapshot records what 2T5 DIT+ leaves on this Mac (its data and state folders, its server folder, its launchd job file) and returns a function that says whether anything changed.
// Only names that exist are compared (a Mac without DIT+ has nothing to protect): an app that wrote into one of them would show a new modification time.
func DitSnapshot() func() (bool, string) {
	home := os.Getenv("HOME")
	paths := []string{
		filepath.Join(home, "Library", "Application Support", "2T5 DIT+"),
		filepath.Join(home, "Library", "Application Support", "2T5-DIT"),
		filepath.Join(home, "Library", "Application Support", "2T5-DIT-state"),
		filepath.Join(home, ".2t5-dit"),
		filepath.Join(home, "Library", "LaunchAgents", "com.2t5.dit-server.plist"),
	}
	type snap struct {
		mod  time.Time
		size int64
	}
	before := map[string]snap{}
	for _, p := range paths {
		if st, err := os.Stat(p); err == nil {
			before[p] = snap{st.ModTime(), st.Size()}
		}
	}
	return func() (bool, string) {
		for p, b := range before {
			st, err := os.Stat(p)
			if err != nil || !st.ModTime().Equal(b.mod) || st.Size() != b.size {
				return false, p + " changed"
			}
		}
		return true, fmt.Sprintf("%d DIT+ locations present and unchanged", len(before))
	}
}

// LaunchdJobs lists the label column of `launchctl list` (read-only): a standalone app must start no launchd job.
func LaunchdJobs() string {
	b, _ := exec.Command("/bin/launchctl", "list").Output()
	var labels []string
	for _, l := range strings.Split(string(b), "\n") {
		f := strings.Fields(l)
		if len(f) == 3 && strings.Contains(strings.ToLower(f[2]), "2t5") { // only 2T5's own jobs: unrelated ones start and stop by themselves
			labels = append(labels, f[2])
		}
	}
	return strings.Join(labels, "\n")
}

// PidGone reports whether the pid is not running any more (after Stop).
func PidGone(pid int) bool { return !pidAlive(pid) }
