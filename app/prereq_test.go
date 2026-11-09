package main

import (
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"regexp"
	"strings"
	"testing"
)

func fake(files map[string]bool, runErr string) Prober {
	return Prober{
		Home:   "/home/x",
		Exists: func(p string) bool { return files[p] },
		Run: func(name string, args ...string) (string, error) {
			if runErr != "" {
				return runErr, errors.New("exit 1")
			}
			return "", nil
		},
	}
}

const (
	venv = "/home/x/.2t5-dit/venv/bin/python"
	srv  = "/home/x/.2t5-dit/app/server.py"
	plst = "/home/x/Library/LaunchAgents/com.2t5.dit-server.plist"
	brew = "/opt/homebrew/bin/python3.12"
)

func TestNothingSetUpAndNoPythonSaysInstallPython(t *testing.T) {
	ms := Prereqs(fake(map[string]bool{}, ""))
	if len(ms) != 1 || ms[0].ID != "python_runtime" || ms[0].How.Command != "brew install python@3.12" {
		t.Fatalf("%+v", ms)
	}
}

func TestPythonButNotSetUpSaysRunTheInstaller(t *testing.T) {
	ms := Prereqs(fake(map[string]bool{brew: true}, ""))
	if len(ms) != 1 || ms[0].ID != "program_setup" || !strings.Contains(ms[0].How.Command, "install.sh") {
		t.Fatalf("%+v", ms)
	}
}

func TestMissingPartIsNamed(t *testing.T) {
	ms := Prereqs(fake(map[string]bool{venv: true, srv: true, plst: true}, "ModuleNotFoundError: No module named 'xxhash'"))
	if len(ms) != 1 || ms[0].ID != "python_parts" || !strings.Contains(ms[0].Why, "xxhash") {
		t.Fatalf("%+v", ms)
	}
}

func TestEverythingPresentMeansNothingIsMissing(t *testing.T) {
	if ms := Prereqs(fake(map[string]bool{venv: true, srv: true, plst: true}, "")); len(ms) != 0 {
		t.Fatalf("%+v", ms)
	}
}

func TestNothingAssumesTheStudio(t *testing.T) {
	page := PrereqPage(Prereqs(fake(map[string]bool{}, "")), "x")
	// patterns, not literals: this file ships in the public tree and must not spell the studio's own names
	for _, bad := range []*regexp.Regexp{regexp.MustCompile(`WS-0[0-9]`), regexp.MustCompile(`2t5-sec` + `rets`), regexp.MustCompile(`Claude-v[0-9]`), regexp.MustCompile(`/Volumes`)} {
		if bad.MatchString(page) {
			t.Fatalf("page mentions %s", bad)
		}
	}
}

func TestDownServerShowsWhatIsMissingNotOnlyDoesNotAnswer(t *testing.T) {
	a := NewApp("1", "x", true) // nothing listens
	p := fake(map[string]bool{brew: true}, "")
	a.probe = &p
	h := httptest.NewServer(a.Handler())
	defer h.Close()
	r, _ := http.Get(h.URL + "/")
	b, _ := io.ReadAll(r.Body)
	s := string(b)
	if r.StatusCode != 503 || !strings.Contains(s, "cannot start yet") || !strings.Contains(s, "install.sh") || !strings.Contains(s, "Check again") || !strings.Contains(s, "connection refused") {
		t.Fatalf("%d %s", r.StatusCode, s)
	}
}

func TestOpenOnlyAllowsTheShownAddressesAndTerminal(t *testing.T) {
	a := NewApp("1", "x", true)
	p := fake(map[string]bool{}, "")
	a.probe = &p
	h := httptest.NewServer(a.Handler())
	defer h.Close()
	if r, _ := http.Get(h.URL + "/_native/open?u=https://evil.example"); r.StatusCode != 403 {
		t.Fatalf("an address that is not on the page must be refused: %d", r.StatusCode)
	}
	if r, _ := http.Get(h.URL + "/_native/open?app=Terminal"); r.StatusCode != 204 || len(a.opened) != 1 {
		t.Fatalf("terminal: %d %v", r.StatusCode, a.opened)
	}
}
