package sa

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func envMap(e []string) map[string]string {
	m := map[string]string{}
	for _, kv := range e {
		k, v, _ := strings.Cut(kv, "=")
		m[k] = v
	}
	return m
}

func TestBuildEnvIsScrubbedAndFenced(t *testing.T) {
	t.Setenv("HOME", t.TempDir())
	t.Setenv("DIT_PEER", "http://other:2561")
	t.Setenv("DIT_TOKEN", "secret")
	t.Setenv("PYTHONHOME", "/elsewhere")
	for _, sp := range []Spec{Player, Sync} {
		c := &Child{Spec: sp, Dir: filepath.Join(os.Getenv("HOME"), sp.Folder), Runtime: "/rt"}
		e := envMap(c.BuildEnv(40123))
		for _, bad := range []string{"DIT_PEER", "DIT_TOKEN", "PYTHONHOME"} {
			if _, ok := e[bad]; ok {
				t.Errorf("%s: %s leaked into the child", sp.Display, bad)
			}
		}
		if e[sp.ModeEnv] != "1" || e["DIT_STANDALONE_APP"] != "1" || e["PYTHONDONTWRITEBYTECODE"] != "1" || e["PYTHONNOUSERSITE"] != "1" || e["DIT_BIND_TAILNET"] != "0" {
			t.Errorf("%s: mode / fence variables missing: %v", sp.Display, e)
		}
		for _, k := range []string{"DIT_DATA", "DIT_STATE_DIR", "DIT_DB_PATH", "DIT_STANDALONE_DIR", "DIT_TELEGRAM_ENV", "DIT_REPL_TOKEN_FILE"} {
			if !strings.HasPrefix(e[k], c.Dir) {
				t.Errorf("%s: %s=%s is outside %s", sp.Display, k, e[k], c.Dir)
			}
		}
		if e["DIT_PORT"] != "40123" {
			t.Errorf("port %s", e["DIT_PORT"])
		}
	}
}

func TestIdentitiesDoNotCollideWithDitPlus(t *testing.T) {
	if Player.Folder == Sync.Folder || Player.PidName == Sync.PidName || Player.TokenName == Sync.TokenName || Player.DBName == Sync.DBName {
		t.Fatal("the two apps share a folder or file name")
	}
	for _, sp := range []Spec{Player, Sync} {
		for _, dit := range []string{"2T5 DIT+", "2T5-DIT", "2T5 DIT+ Sync", "DIT+ Sync"} {
			if sp.Folder == dit {
				t.Fatalf("%s uses the DIT+ folder name %q", sp.Display, dit)
			}
		}
	}
}

func TestPickPortNeverTheDitPorts(t *testing.T) {
	n := 0
	old := listenPort
	defer func() { listenPort = old }()
	listenPort = func() (int, error) { n++; return []int{2560, 2561, 51234}[(n-1)%3], nil }
	p, err := PickPort()
	if err != nil || p != 51234 {
		t.Fatalf("got %d %v", p, err)
	}
}

func TestReadGuardIsDataOnly(t *testing.T) {
	f := filepath.Join(t.TempDir(), "guard.env")
	_ = os.WriteFile(f, []byte("# comment\nDIT_OFF_LIMITS_VOLUMES=\"a001,b\"\nDIT_EXCLUDED_UUIDS=AAA\nEVIL=$(touch /tmp/x)\nSTRICT=1\nnot a line\n"), 0o600)
	g := ReadGuard(f)
	if g["DIT_OFF_LIMITS_VOLUMES"] != "a001,b" || g["DIT_EXCLUDED_UUIDS"] != "AAA" || len(g) != 2 {
		t.Fatalf("parsed %v", g)
	}
	if len(ReadGuard(filepath.Join(t.TempDir(), "none"))) != 0 {
		t.Fatal("a missing file must give empty lists")
	}
}

func TestNoRuntimeIsAPlainError(t *testing.T) {
	c := &Child{Spec: Player, Dir: t.TempDir()}
	if err := c.Start(0); err != ErrNoRuntime {
		t.Fatalf("got %v", err)
	}
}

func TestShellSourcesNeverTouchDit(t *testing.T) {
	// the standalone shells must not read ~/.2t5-dit, call launchctl or read DIT+'s plist (spec 10.1)
	for _, dir := range []string{".", "../playerplus", "../syncplus"} {
		ents, _ := os.ReadDir(dir)
		for _, e := range ents {
			if !strings.HasSuffix(e.Name(), ".go") || strings.HasSuffix(e.Name(), "_test.go") || (dir == "." && e.Name() == "selftest.go") { // selftest.go names DIT+'s locations only to prove they were not touched
				continue
			}
			b, _ := os.ReadFile(filepath.Join(dir, e.Name()))
			code := ""
			for _, l := range strings.Split(string(b), "\n") {
				if i := strings.Index(l, "//"); i >= 0 && !strings.Contains(l[:i], `"`) {
					l = l[:i]
				}
				code += l + "\n"
			}
			for _, bad := range []string{".2t5-dit", `"/bin/launchctl", "bootstrap`, "com.2t5.dit-server", "LaunchAgents"} {
				if strings.Contains(code, bad) {
					t.Errorf("%s/%s uses %q", dir, e.Name(), bad)
				}
			}
			if dir != "." && strings.Contains(code, `exec.Command("/bin/launchctl"`) {
				t.Errorf("%s/%s calls launchctl", dir, e.Name())
			}
		}
	}
}
