package main

// The private service of 2T5 SYNC+ (spec 2.1): the shell starts its OWN copy of the DIT+ server in DIT_SYNC_ONLY mode as a child process, with a SCRUBBED environment,
// on an ephemeral port, and checks who answers before it ever sends the token. Never pkill: every kill is by the exact PID the shell started or read from its own pid file.

import (
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"
)

const expectProtocol = "syncplus-1"

const (
	msgNotSetUp = "2T5 DIT+ is not set up on this Mac yet. Open 2T5 DIT+ once to set it up, then open SYNC+ again."
	msgOlder    = "The DIT+ service on this Mac is older than SYNC+. Update 2T5 DIT+, then open SYNC+ again."
)

// ErrNotSetUp / ErrOlder carry the plain sentences the window shows.
var (
	ErrNotSetUp = errors.New(msgNotSetUp)
	ErrOlder    = errors.New(msgOlder)
)

// guardVars are copied from the installed launchd plist; an empty list would let an export into the Drive-copy volume through (spec 2.1, cd-4).
var guardVars = []string{"DIT_OFF_LIMITS_VOLUMES", "DIT_EXCLUDED_VOLUMES", "DIT_EXCLUDED_UUIDS", "DIT_SYSTEM_VOLUMES", "DIT_DRIVE_COPY_VOLUME"}

func getenvDefault(k, d string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return d
}

// dataDir is the shell's own folder (never DIT_STANDALONE_DIR: that one belongs to the Player).
func dataDir() string {
	if v := os.Getenv("SYNCPLUS_DIR"); v != "" {
		return v
	}
	return filepath.Join(os.Getenv("HOME"), "Library", "Application Support", "2T5 SYNC+")
}

// dataMarker is the file the app writes into its own data folder when it uses it. "Remove data" in a folder that came from SYNCPLUS_DIR deletes only a folder that carries it. With the
// override, the marker is written only into a folder that did not exist, is empty, or already carries it (prepareDataDir); a non-empty folder the app did not make is refused at start.
// So the delete can only reach a folder this app created or was started in while it was empty, never one that already held someone else's files.
const dataMarker = ".2t5-app-data"

// errForeignDataDir is returned when SYNCPLUS_DIR points at a folder that holds files and was not made by this app.
var errForeignDataDir = errors.New("the data folder override points at a folder that is not empty and was not made by this app")

func writeDataMarker(dir string) {
	if f, err := os.OpenFile(filepath.Join(dir, dataMarker), os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o600); err == nil {
		f.Close()
	}
}

// prepareDataDir creates (0700) and marks the data folder. With the override it refuses a folder that holds anything and carries no marker, and then changes nothing in it.
func prepareDataDir(dir string, override bool) error {
	if override {
		if _, err := os.Lstat(dir); err == nil && !hasDataMarker(dir) {
			ents, rerr := os.ReadDir(dir)
			if rerr != nil {
				return rerr
			}
			if len(ents) > 0 {
				return errForeignDataDir
			}
		}
	}
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return err
	}
	_ = os.Chmod(dir, 0o700)
	writeDataMarker(dir)
	return nil
}

func hasDataMarker(dir string) bool {
	st, err := os.Lstat(filepath.Join(dir, dataMarker))
	return err == nil && st.Mode().IsRegular()
}

// Child is one private service process.
type Child struct {
	Dir    string // the SYNC+ data folder
	Python string
	Server string
	Plist  string
	Parent int // the pid the child watches (default: this process)
	// Runtime is the bundled runtime folder (python/, app/, site-packages/) when the installed layout is used; "" = the dev tree (~/.2t5-dit).
	Runtime string

	// injectable for tests
	ListenerPIDs func(port int) ([]int, error)
	StopWait     time.Duration
	Log          io.Writer

	mu    sync.Mutex
	cmd   *exec.Cmd
	pid   int
	Port  int
	Nonce string
	done  chan struct{}
}

func isFile(p string) bool { st, err := os.Stat(p); return err == nil && st.Mode().IsRegular() }

// findRuntime looks for the bundled runtime in the real layouts, in order: the one the installer copied (~/Library/Application Support/2T5 DIT+/runtime, dit/installer.py),
// then the one inside the app bundle this SYNC+ sits in (<DIT+>.app/Contents/Resources/<SYNC+>.app/Contents/MacOS/x -> Contents/Resources/runtime, scripts/build-bundle.sh).
// -> the runtime folder, or "" (then the dev tree ~/.2t5-dit is used).
func findRuntime(home, exe string) string {
	cands := []string{filepath.Join(home, "Library", "Application Support", "2T5 DIT+", "runtime")}
	if exe != "" {
		cands = append(cands, filepath.Join(filepath.Dir(exe), "..", "..", "..", "runtime"))
	}
	for _, rt := range cands {
		rt = filepath.Clean(rt)
		if isFile(filepath.Join(rt, "python", "bin", "python3.12")) && isFile(filepath.Join(rt, "app", "server.py")) {
			return rt
		}
	}
	return ""
}

func NewChild() *Child {
	home := os.Getenv("HOME")
	exe, _ := os.Executable()
	rt := ""
	pyDef, srvDef := filepath.Join(home, ".2t5-dit", "venv", "bin", "python"), filepath.Join(home, ".2t5-dit", "app", "server.py")
	if os.Getenv("SYNCPLUS_PYTHON") == "" && os.Getenv("SYNCPLUS_SERVER") == "" {
		if rt = findRuntime(home, exe); rt != "" {
			pyDef, srvDef = filepath.Join(rt, "python", "bin", "python3.12"), filepath.Join(rt, "app", "server.py")
		}
	}
	return &Child{
		Dir:          dataDir(),
		Runtime:      rt,
		Python:       getenvDefault("SYNCPLUS_PYTHON", pyDef),
		Server:       getenvDefault("SYNCPLUS_SERVER", srvDef),
		Plist:        getenvDefault("SYNCPLUS_PLIST", filepath.Join(home, "Library", "LaunchAgents", "com.2t5.dit-server.plist")),
		ListenerPIDs: lsofListeners,
		StopWait:     10 * time.Second,
	}
}

func (c *Child) file(n string) string { return filepath.Join(c.Dir, n) }
func (c *Child) PidFile() string      { return c.file("sync-plus.pid") }
func (c *Child) PortFile() string     { return c.file("sync-plus.port") }
func (c *Child) TokenFile() string    { return c.file("sync-plus.token") }

// listenPort asks the OS for a free port; replaced in tests.
var listenPort = func() (int, error) {
	l, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		return 0, err
	}
	defer l.Close()
	return l.Addr().(*net.TCPAddr).Port, nil
}

// pickPort: an ephemeral port, never 2560 / 2561 (2561 can be a standby Mac's live DIT+ port).
func pickPort() (int, error) {
	for i := 0; i < 50; i++ {
		p, err := listenPort()
		if err != nil {
			return 0, err
		}
		if p != 2560 && p != 2561 {
			return p, nil
		}
	}
	return 0, errors.New("no free port found")
}

// plistGuardVars reads the four guard variables from the installed launchd plist (plutil -> JSON). Missing plist or key = absent.
func plistGuardVars(plist string) map[string]string {
	out := map[string]string{}
	if _, err := os.Stat(plist); err != nil {
		return out
	}
	b, err := exec.Command("/usr/bin/plutil", "-convert", "json", "-o", "-", plist).Output()
	if err != nil {
		return out
	}
	var m struct {
		Env map[string]any `json:"EnvironmentVariables"`
	}
	if json.Unmarshal(b, &m) != nil {
		return out
	}
	for _, k := range guardVars {
		if v, ok := m.Env[k].(string); ok {
			out[k] = v
		}
	}
	return out
}

// BuildEnv is the WHOLE environment of the child: nothing else is inherited (no token, no DIT_PEER*, no secrets).
func (c *Child) BuildEnv(port int) []string {
	parent := c.Parent
	if parent == 0 {
		parent = os.Getpid()
	}
	e := []string{
		"PATH=" + getenvDefault("PATH", "/usr/bin:/bin:/usr/sbin:/sbin"),
		"HOME=" + os.Getenv("HOME"),
		"LANG=" + getenvDefault("LANG", "en_US.UTF-8"),
		"DIT_SYNC_ONLY=1",
		"DIT_DATA=" + c.Dir,
		"DIT_STATE_DIR=" + filepath.Join(c.Dir, "state"),
		"DIT_DB_PATH=" + filepath.Join(c.Dir, "sync-plus.db"),
		"DIT_STANDALONE_DIR=" + c.Dir,
		"DIT_PORT=" + strconv.Itoa(port),
		"DIT_BIND_TAILNET=0",
		"DIT_PARENT_PID=" + strconv.Itoa(parent),
	}
	if c.Runtime != "" { // the bundled interpreter finds its code and wheels only through these (the installer's plist sets the same two)
		e = append(e, "PYTHONNOUSERSITE=1", "PYTHONPATH="+filepath.Join(c.Runtime, "app")+string(os.PathListSeparator)+filepath.Join(c.Runtime, "site-packages"))
	}
	for _, k := range []string{"DIT_NO_GUI_OPEN", "DIT_NO_MACOS_NOTIFY"} {
		if v := os.Getenv(k); v != "" {
			e = append(e, k+"="+v)
		}
	}
	g := plistGuardVars(c.Plist)
	for _, k := range guardVars {
		if v, ok := g[k]; ok {
			e = append(e, k+"="+v)
		}
	}
	return e
}

func pidAlive(pid int) bool {
	if pid <= 1 {
		return false
	}
	err := syscall.Kill(pid, 0)
	return err == nil || errors.Is(err, syscall.EPERM)
}

func commandOf(pid int) string {
	b, err := exec.Command("/bin/ps", "-o", "command=", "-p", strconv.Itoa(pid)).Output()
	if err != nil {
		return ""
	}
	return strings.TrimSpace(string(b))
}

type pidInfo struct {
	Pid      int    `json:"pid"`
	Ppid     int    `json:"ppid"`
	Nonce    string `json:"nonce"`
	Port     int    `json:"port"`
	Protocol string `json:"protocol"`
}

func (c *Child) readPidFile() (pidInfo, bool) {
	var p pidInfo
	b, err := os.ReadFile(c.PidFile())
	if err != nil || json.Unmarshal(b, &p) != nil || p.Pid <= 1 {
		return p, false
	}
	return p, true
}

func lstartOf(pid int) string {
	b, err := exec.Command("/bin/ps", "-o", "lstart=", "-p", strconv.Itoa(pid)).Output()
	if err != nil {
		return ""
	}
	return strings.TrimSpace(string(b))
}

// procFile is what only the shell that started the child writes: its pid, process start time and exact command line. ReapStale signals a pid only if all three still match.
func (c *Child) ProcFile() string { return c.file("sync-plus.proc") }

type procInfo struct {
	Pid     int    `json:"pid"`
	Lstart  string `json:"lstart"`
	Command string `json:"command"`
}

func (c *Child) recordProc(pid int) {
	pi := procInfo{Pid: pid, Lstart: lstartOf(pid), Command: commandOf(pid)}
	if pi.Lstart == "" || pi.Command == "" {
		return // cannot prove it later: never signalled later either
	}
	if b, err := json.Marshal(pi); err == nil {
		_ = os.WriteFile(c.ProcFile(), b, 0o600)
	}
}

// provenChild: the pid is alive and is the very process this shell family started (same start time, same exact command line "python server.py").
func (c *Child) provenChild(pid int) bool {
	b, err := os.ReadFile(c.ProcFile())
	if err != nil {
		return false
	}
	var pi procInfo
	if json.Unmarshal(b, &pi) != nil || pi.Pid != pid || pi.Lstart == "" || pi.Command == "" {
		return false
	}
	return lstartOf(pid) == pi.Lstart && commandOf(pid) == pi.Command && strings.Contains(pi.Command, filepath.Base(c.Server))
}

func (c *Child) removeFiles() {
	for _, f := range []string{c.TokenFile(), c.PortFile(), c.PidFile(), c.ProcFile()} {
		_ = os.Remove(f)
	}
}

// terminate: SIGTERM, wait, SIGKILL; always the exact pid.
func terminate(pid int, wait time.Duration) {
	if !pidAlive(pid) {
		return
	}
	_ = syscall.Kill(pid, syscall.SIGTERM)
	deadline := time.Now().Add(wait)
	for time.Now().Before(deadline) {
		if !pidAlive(pid) || isZombie(pid) {
			return
		}
		time.Sleep(50 * time.Millisecond)
	}
	_ = syscall.Kill(pid, syscall.SIGKILL)
	for i := 0; i < 40 && pidAlive(pid) && !isZombie(pid); i++ {
		time.Sleep(50 * time.Millisecond)
	}
}

func isZombie(pid int) bool {
	b, err := exec.Command("/bin/ps", "-o", "stat=", "-p", strconv.Itoa(pid)).Output()
	return err == nil && strings.HasPrefix(strings.TrimSpace(string(b)), "Z")
}

// ReapStale ends a SYNC+ service left behind by a shell that died: the pid file names a process whose command line is our server script and whose parent is gone.
// Exact PID only. -> true when something was reaped.
func (c *Child) ReapStale() bool {
	p, ok := c.readPidFile()
	if !ok {
		return false
	}
	reaped := false
	if pidAlive(p.Pid) && !isZombie(p.Pid) && !pidAlive(p.Ppid) && c.provenChild(p.Pid) { // identity proven (start time + exact argv), never a bare pid or a script name
		terminate(p.Pid, c.StopWait)
		reaped = true
	}
	if !pidAlive(p.Pid) || isZombie(p.Pid) {
		c.removeFiles()
	}
	return reaped
}

func lsofListeners(port int) ([]int, error) {
	out, err := exec.Command("/usr/sbin/lsof", "-nP", "-iTCP:"+strconv.Itoa(port), "-sTCP:LISTEN", "-t").Output()
	var pids []int
	for _, f := range strings.Fields(string(out)) {
		if n, e := strconv.Atoi(f); e == nil {
			pids = append(pids, n)
		}
	}
	if len(pids) == 0 && err != nil {
		return nil, err
	}
	return pids, nil
}

type health struct {
	Ok       bool   `json:"ok"`
	SyncOnly bool   `json:"sync_only"`
	Protocol string `json:"protocol"`
	Nonce    string `json:"nonce"`
	Starting any    `json:"starting"`
}

func fetchHealth(port int) (health, bool) {
	var h health
	cl := &http.Client{Timeout: 2 * time.Second}
	r, err := cl.Get("http://127.0.0.1:" + strconv.Itoa(port) + "/api/health")
	if err != nil {
		return h, false
	}
	defer r.Body.Close()
	b, _ := io.ReadAll(io.LimitReader(r.Body, 1<<16))
	return h, json.Unmarshal(b, &h) == nil
}

// Start spawns the child and returns only when the identity is proven: sync_only, the expected protocol, the nonce from the pid file, and the listener on the port is OUR pid.
// It does not read the token (Token() does, after this succeeded).
func (c *Child) Start(wait time.Duration) error {
	if _, err := os.Stat(c.Python); err != nil {
		return ErrNotSetUp
	}
	if _, err := os.Stat(c.Server); err != nil {
		return ErrNotSetUp
	}
	if err := prepareDataDir(c.Dir, os.Getenv("SYNCPLUS_DIR") != ""); err != nil {
		return err
	}
	_ = os.MkdirAll(filepath.Join(c.Dir, "logs"), 0o700)
	c.ReapStale()
	c.removeFiles() // anything left now belongs to no live child
	port, err := pickPort()
	if err != nil {
		return err
	}
	cmd := exec.Command(c.Python, c.Server)
	cmd.Env = c.BuildEnv(port)
	cmd.Dir = c.Dir
	logw := c.Log
	if logw == nil {
		lf, e := os.OpenFile(filepath.Join(c.Dir, "logs", "shell-child.log"), os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0o600)
		if e == nil {
			defer lf.Close()
			logw = lf
		} else {
			logw = io.Discard
		}
	}
	cmd.Stdout, cmd.Stderr = logw, logw
	if err := cmd.Start(); err != nil {
		return fmt.Errorf("could not start the SYNC+ service: %v", err)
	}
	done := make(chan struct{})
	c.mu.Lock()
	c.cmd, c.pid, c.Port, c.done = cmd, cmd.Process.Pid, port, done
	c.mu.Unlock()
	go func() { _ = cmd.Wait(); close(done) }()

	deadline := time.Now().Add(wait)
	for time.Now().Before(deadline) {
		select {
		case <-done:
			c.removeFiles()
			return errors.New("the SYNC+ service stopped while starting (see logs/shell-child.log in the SYNC+ folder)")
		default:
		}
		h, ok := fetchHealth(port)
		pi, havePid := c.readPidFile()
		if ok && (h.Ok || h.SyncOnly) {
			if !h.SyncOnly || h.Protocol != expectProtocol {
				c.Stop() // an older server ignored DIT_SYNC_ONLY: kill THAT child by its exact pid
				return ErrOlder
			}
			if havePid && h.Nonce != "" && h.Nonce == pi.Nonce && pi.Pid == c.pid {
				pids, _ := c.ListenerPIDs(port)
				mine := false
				for _, p := range pids {
					if p == c.pid {
						mine = true
					}
				}
				if !mine {
					c.Stop()
					return errors.New("another program is listening on the SYNC+ port, so the token was not sent")
				}
				c.recordProc(c.pid) // identity is proven and the exec is long done: this is the process image ReapStale must see again
				c.mu.Lock()
				c.Nonce = h.Nonce
				c.mu.Unlock()
				return nil
			}
			if ok && h.Nonce != "" && havePid && h.Nonce != pi.Nonce {
				c.Stop()
				return errors.New("the program answering on the SYNC+ port is not the SYNC+ service, so the token was not sent")
			}
		}
		time.Sleep(100 * time.Millisecond)
	}
	c.Stop()
	return errors.New("the SYNC+ service did not become ready in time")
}

// Token reads sync-plus.token; only call after Start succeeded.
func (c *Child) Token() string {
	b, err := os.ReadFile(c.TokenFile())
	if err != nil {
		return ""
	}
	return strings.TrimSpace(string(b))
}

func (c *Child) Pid() int { c.mu.Lock(); defer c.mu.Unlock(); return c.pid }

// Running: the child we started is still alive.
func (c *Child) Running() bool {
	c.mu.Lock()
	d := c.done
	c.mu.Unlock()
	if d == nil {
		return false
	}
	select {
	case <-d:
		return false
	default:
		return true
	}
}

// Stop ends the child by its exact pid and deletes token / port / pid files.
func (c *Child) Stop() {
	c.mu.Lock()
	pid, d := c.pid, c.done
	c.mu.Unlock()
	if pid > 1 {
		terminate(pid, c.StopWait)
		if d != nil {
			select {
			case <-d:
			case <-time.After(2 * time.Second):
			}
		}
	}
	c.removeFiles()
	c.mu.Lock()
	c.pid, c.cmd = 0, nil
	c.mu.Unlock()
}
