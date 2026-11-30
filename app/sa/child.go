// Package sa is what the two standalone apps (2T5 Player+, 2T5 Sync+) share: the private child service. Borrowed from app/sync/child.go (the embedded SYNC+ shell),
// made parameterised by a Spec and cut loose from DIT+: it never reads ~/.2t5-dit, never calls launchctl, never reads DIT+'s launchd plist and never opens DIT+.
//
// The shell starts its OWN copy of server.py from the bundled runtime as a child process, with a SCRUBBED environment, on an ephemeral port (never 2560 / 2561), and checks who answers
// before it ever sends the token. Never pkill: every kill is by the exact PID the shell started or read from its own pid file.
package sa

import (
	"bufio"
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

// Spec is everything that differs between the two apps.
type Spec struct {
	Display    string // "2T5 Player+": what a person reads
	Protocol   string // the service's handshake protocol: "player-1" / "syncplus-1"
	ModeEnv    string // "DIT_PLAYER_ONLY" / "DIT_SYNC_ONLY"
	HealthFlag string // the /api/health key that must be true: "player_only" / "sync_only"
	Folder     string // data folder name under Application Support: "2T5 Player+" / "2T5 Sync+"
	DirEnv     string // test override of the data folder: "PLAYERPLUS_DIR" / "SYNCPLUS_DIR"
	TokenName  string // file names inside the data folder
	PortName   string
	PidName    string
	ProcName   string
	DBName     string
	Extra      []string // fixed extra environment of the child ("KEY=VALUE"), e.g. the default export folder
}

// Player and Sync are the two apps' identities. Different folder, different files, different ids from DIT+ and from the embedded companions by construction.
var (
	Player = Spec{Display: "2T5 Player+", Protocol: "player-1", ModeEnv: "DIT_PLAYER_ONLY", HealthFlag: "player_only", Folder: "2T5 Player+", DirEnv: "PLAYERPLUS_DIR",
		TokenName: "standalone.token", PortName: "standalone.port", PidName: "player-plus.pid", ProcName: "player-plus.proc", DBName: "player.db"}
	Sync = Spec{Display: "2T5 Sync+", Protocol: "syncplus-1", ModeEnv: "DIT_SYNC_ONLY", HealthFlag: "sync_only", Folder: "2T5 Sync+", DirEnv: "SYNCPLUS_DIR",
		TokenName: "sync-plus.token", PortName: "sync-plus.port", PidName: "sync-plus.pid", ProcName: "sync-plus.proc", DBName: "sync-plus.db"}
)

// ErrNoRuntime: the bundled runtime is not where the app expects it (a damaged copy).
var ErrNoRuntime = errors.New("this copy of the app is incomplete (its bundled runtime is missing). Download it again.")

// GuardKeys are the only lines read from guard.env: the drives this Mac keeps out of reach.
var GuardKeys = []string{"DIT_OFF_LIMITS_VOLUMES", "DIT_EXCLUDED_VOLUMES", "DIT_EXCLUDED_UUIDS", "DIT_SYSTEM_VOLUMES", "DIT_DRIVE_COPY_VOLUME"}

func Getenv(k, d string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return d
}

// DataDir is the app's own folder (the spec's DirEnv overrides it for tests).
func (sp Spec) DataDir() string {
	if v := os.Getenv(sp.DirEnv); v != "" {
		return v
	}
	return filepath.Join(os.Getenv("HOME"), "Library", "Application Support", sp.Folder)
}

// DataMarker is the file the app writes into its own data folder when it uses it. "Remove data" in a folder that came from the test override (the spec's DirEnv) deletes only a folder that
// carries it. The marker is written into an override folder only when that folder did not exist, is empty, or already carries it (PrepareDataDir); a non-empty folder the app did not make is
// refused at start. So the guarantee is: the delete can only reach a folder this app created or was started in while it was empty, never one that already held someone else's files.
const DataMarker = ".2t5-app-data"

// ErrForeignDataDir is returned when the data folder override points at a folder that holds files and was not made by this app.
var ErrForeignDataDir = errors.New("the data folder override points at a folder that is not empty and was not made by this app")

// WriteMarker puts DataMarker into dir (kept if it is there already).
func WriteMarker(dir string) {
	f, err := os.OpenFile(filepath.Join(dir, DataMarker), os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o600)
	if err == nil {
		f.Close()
	}
}

// PrepareDataDir makes the data folder ready and marks it. Without an override it creates the folder (0700) and marks it. With an override (override=true) it marks the folder only if it did not
// exist, is empty, or already carries the marker; a folder that holds anything else is refused with ErrForeignDataDir and left exactly as it was (no mode change, no marker).
func PrepareDataDir(dir string, override bool) error {
	if override {
		if _, err := os.Lstat(dir); err == nil && !HasMarker(dir) {
			ents, rerr := os.ReadDir(dir)
			if rerr != nil {
				return rerr
			}
			if len(ents) > 0 {
				return ErrForeignDataDir
			}
		}
	}
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return err
	}
	_ = os.Chmod(dir, 0o700)
	WriteMarker(dir)
	return nil
}

// HasMarker reports whether dir carries DataMarker as a regular file (a link or a folder of that name does not count).
func HasMarker(dir string) bool {
	st, err := os.Lstat(filepath.Join(dir, DataMarker))
	return err == nil && st.Mode().IsRegular()
}

// GuardFile is the one file, shared by all 2T5 apps on this Mac, that names the drives to keep out of reach. It sits OUTSIDE any app folder (Remove data never touches it) and is parsed
// as data (KEY=VALUE lines), never sourced. A Mac without it gets empty lists.
func GuardFile() string {
	return filepath.Join(os.Getenv("HOME"), "Library", "Application Support", "2T5", "guard.env")
}

// ReadGuard parses guard.env: only the GuardKeys, one KEY=VALUE per line, `#` comments, optional quotes. Anything else is ignored.
func ReadGuard(path string) map[string]string {
	out := map[string]string{}
	f, err := os.Open(path)
	if err != nil {
		return out
	}
	defer f.Close()
	ok := map[string]bool{}
	for _, k := range GuardKeys {
		ok[k] = true
	}
	sc := bufio.NewScanner(io.LimitReader(f, 1<<16))
	for sc.Scan() {
		l := strings.TrimSpace(sc.Text())
		if l == "" || strings.HasPrefix(l, "#") {
			continue
		}
		k, v, found := strings.Cut(l, "=")
		k = strings.TrimSpace(k)
		if !found || !ok[k] {
			continue
		}
		out[k] = strings.Trim(strings.TrimSpace(v), `"'`)
	}
	return out
}

// Child is one private service process.
type Child struct {
	Spec    Spec
	Dir     string // the app's data folder
	Python  string
	Server  string
	Runtime string // the bundled runtime folder (python/, app/, site-packages/)
	Parent  int    // the pid the child watches (default: this process)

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
func isDir(p string) bool  { st, err := os.Stat(p); return err == nil && st.IsDir() }

// FindRuntime: the runtime sits inside the app bundle: <App>.app/Contents/MacOS/<exe> -> Contents/Resources/runtime. RuntimeEnv-style overrides are for dev trees and tests only.
func FindRuntime(exe string) string {
	rt := filepath.Clean(filepath.Join(filepath.Dir(exe), "..", "Resources", "runtime"))
	if isFile(filepath.Join(rt, "python", "bin", "python3.12")) && isFile(filepath.Join(rt, "app", "server.py")) {
		return rt
	}
	return ""
}

// NewChild builds the child of an app. The runtime comes from the bundle the executable sits in, or from <PREFIX>_RUNTIME (dev trees and the build's own checks).
func NewChild(sp Spec, runtimeEnv string) *Child {
	exe, _ := os.Executable()
	rt := os.Getenv(runtimeEnv)
	if rt == "" {
		rt = FindRuntime(exe)
	}
	c := &Child{Spec: sp, Dir: sp.DataDir(), Runtime: rt, ListenerPIDs: lsofListeners, StopWait: 10 * time.Second}
	if rt != "" {
		c.Python, c.Server = filepath.Join(rt, "python", "bin", "python3.12"), filepath.Join(rt, "app", "server.py")
	}
	return c
}

func (c *Child) file(n string) string { return filepath.Join(c.Dir, n) }
func (c *Child) PidFile() string      { return c.file(c.Spec.PidName) }
func (c *Child) PortFile() string     { return c.file(c.Spec.PortName) }
func (c *Child) TokenFile() string    { return c.file(c.Spec.TokenName) }
func (c *Child) ProcFile() string     { return c.file(c.Spec.ProcName) }

// listenPort asks the OS for a free port; replaced in tests.
var listenPort = func() (int, error) {
	l, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		return 0, err
	}
	defer l.Close()
	return l.Addr().(*net.TCPAddr).Port, nil
}

// PickPort: an ephemeral port, never 2560 / 2561 (2561 can be a standby Mac's live DIT+ port).
func PickPort() (int, error) {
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

// BuildEnv is the WHOLE environment of the child: nothing else is inherited (no token, no DIT_PEER*, no secrets, no PYTHON* of the parent).
func (c *Child) BuildEnv(port int) []string {
	parent := c.Parent
	if parent == 0 {
		parent = os.Getpid()
	}
	e := []string{
		"PATH=" + Getenv("PATH", "/usr/bin:/bin:/usr/sbin:/sbin"),
		"HOME=" + os.Getenv("HOME"),
		"LANG=" + Getenv("LANG", "en_US.UTF-8"),
		c.Spec.ModeEnv + "=1",
		"DIT_STANDALONE_APP=1",
		"DIT_DATA=" + c.Dir,
		"DIT_STATE_DIR=" + filepath.Join(c.Dir, "state"),
		"DIT_DB_PATH=" + filepath.Join(c.Dir, c.Spec.DBName),
		"DIT_STANDALONE_DIR=" + c.Dir,
		"DIT_TELEGRAM_ENV=" + filepath.Join(c.Dir, "state", "none-telegram.env"), // never read: inside the folder so the fence holds
		"DIT_REPL_TOKEN_FILE=" + filepath.Join(c.Dir, "state", "none-repl.env"),
		"DIT_PORT=" + strconv.Itoa(port),
		"DIT_BIND_TAILNET=0",
		"DIT_BIND_LAN=0",
		"DIT_PARENT_PID=" + strconv.Itoa(parent),
		"PYTHONNOUSERSITE=1",
		"PYTHONDONTWRITEBYTECODE=1", // a .pyc written into the bundle would break its signature
		"PYTHONPATH=" + filepath.Join(c.Runtime, "app") + string(os.PathListSeparator) + filepath.Join(c.Runtime, "site-packages"),
	}
	e = append(e, c.Spec.Extra...)
	// Blackmagic RAW: the unmodified runtime in <App>.app/Contents/Frameworks and the two prebuilt helpers in the runtime, when the bundle has them (the same variables the DIT+ installer sets).
	if fw := filepath.Join(c.Runtime, "..", "..", "Frameworks"); isDir(filepath.Join(fw, "BlackmagicRawAPI.framework")) {
		e = append(e, "DIT_BRAW_LIB="+filepath.Clean(fw))
	}
	for _, h := range [][2]string{{"DIT_BRAW2RAW", "braw2raw"}, {"DIT_BRAW_FRAME", "dit-braw-frame"}} {
		if f := filepath.Join(c.Runtime, "app", "bin", h[1]); isFile(f) {
			e = append(e, h[0]+"="+f)
		}
	}
	for _, k := range []string{"DIT_NO_GUI_OPEN", "DIT_NO_MACOS_NOTIFY"} {
		if v := os.Getenv(k); v != "" {
			e = append(e, k+"="+v)
		}
	}
	g := ReadGuard(GuardFile())
	for _, k := range GuardKeys {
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

func lstartOf(pid int) string {
	b, err := exec.Command("/bin/ps", "-o", "lstart=", "-p", strconv.Itoa(pid)).Output()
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

// procFile is what only the shell that started the child writes: its pid, process start time and exact command line. ReapStale signals a pid only if all three still match.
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

// ReapStale ends a service left behind by a shell that died: the pid file names a process whose command line is our server script and whose parent is gone. Exact PID only.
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

// Health is what the service answers on /api/health, as a loose map (the flag key differs per app).
func FetchHealth(port int) (map[string]any, bool) {
	cl := &http.Client{Timeout: 2 * time.Second}
	r, err := cl.Get("http://127.0.0.1:" + strconv.Itoa(port) + "/api/health")
	if err != nil {
		return nil, false
	}
	defer r.Body.Close()
	b, _ := io.ReadAll(io.LimitReader(r.Body, 1<<16))
	var h map[string]any
	return h, json.Unmarshal(b, &h) == nil
}

// Start spawns the child and returns only when the identity is proven: the app's flag, the expected protocol, the nonce from the pid file, and the listener on the port is OUR pid.
// It does not read the token (Token() does, after this succeeded). The first start of a freshly downloaded app can be slow (macOS checks every file once): the caller passes ~90 s and
// a child that is still loading is never killed before that.
func (c *Child) Start(wait time.Duration) error {
	if c.Python == "" || !isFile(c.Python) || !isFile(c.Server) {
		return ErrNoRuntime
	}
	if err := PrepareDataDir(c.Dir, c.Spec.DirEnv != "" && os.Getenv(c.Spec.DirEnv) != ""); err != nil {
		return err
	}
	_ = os.MkdirAll(filepath.Join(c.Dir, "logs"), 0o700)
	c.ReapStale()
	c.removeFiles() // anything left now belongs to no live child
	port, err := PickPort()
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
		return fmt.Errorf("could not start the %s service: %v", c.Spec.Display, err)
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
			return fmt.Errorf("the %s service stopped while starting (see logs/shell-child.log in the %s folder)", c.Spec.Display, c.Spec.Folder)
		default:
		}
		h, ok := FetchHealth(port)
		pi, havePid := c.readPidFile()
		if ok {
			flag, _ := h[c.Spec.HealthFlag].(bool)
			proto, _ := h["protocol"].(string)
			nonce, _ := h["nonce"].(string)
			_, hasOK := h["ok"]
			if flag || hasOK {
				if !flag || proto != c.Spec.Protocol {
					c.Stop() // an older server ignored the mode flag: end THAT child by its exact pid
					return fmt.Errorf("the %s service is not the version this app expects. Download the app again.", c.Spec.Display)
				}
				if havePid && nonce != "" && nonce == pi.Nonce && pi.Pid == c.pid {
					pids, _ := c.ListenerPIDs(port)
					mine := false
					for _, p := range pids {
						if p == c.pid {
							mine = true
						}
					}
					if !mine {
						c.Stop()
						return fmt.Errorf("another program is listening on the %s port, so the token was not sent", c.Spec.Display)
					}
					c.recordProc(c.pid) // identity is proven and the exec is long done: this is the process image ReapStale must see again
					c.mu.Lock()
					c.Nonce = nonce
					c.mu.Unlock()
					return nil
				}
				if nonce != "" && havePid && nonce != pi.Nonce {
					c.Stop()
					return fmt.Errorf("the program answering on the %s port is not the %s service, so the token was not sent", c.Spec.Display, c.Spec.Display)
				}
			}
		}
		time.Sleep(100 * time.Millisecond)
	}
	c.Stop()
	return fmt.Errorf("the %s service did not become ready in time", c.Spec.Display)
}

// Token reads the token file; only call after Start succeeded.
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
