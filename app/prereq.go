package main

import (
	"fmt"
	"html"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strings"
)

// When the server cannot start or answer because of something missing on this Mac, the native app says what is missing and how to get it, in the same plain
// wording as the first-run screen of the page (docs/first-run.md). It looks only at this Mac's standard places: nothing here knows any studio, drive or tool of ours.

// How is the way to fix one thing. Kind is one of: command (paste in Terminal), link (a download page), settings (a System Settings pane).
type How struct {
	Kind    string
	Label   string
	URL     string
	Command string
	Note    string
}

// Missing is one thing the server cannot start without.
type Missing struct {
	ID   string
	Name string
	Why  string
	How  How
}

// Prober is how the checks look at the Mac. Tests give it a fake home and fake answers.
type Prober struct {
	Home   string
	Exists func(path string) bool
	// Run runs a program and returns its combined output.
	Run func(name string, args ...string) (string, error)
}

func RealProber() Prober {
	home, _ := os.UserHomeDir()
	return Prober{
		Home:   home,
		Exists: func(p string) bool { _, err := os.Stat(p); return err == nil },
		Run: func(name string, args ...string) (string, error) {
			out, err := exec.Command(name, args...).CombinedOutput()
			return string(out), err
		},
	}
}

var noModule = regexp.MustCompile(`No module named '([A-Za-z0-9_.]+)'`)

// Prereqs lists what is missing, most basic first. Empty = nothing missing that the app can see (the page then shows the server's own reason).
func Prereqs(p Prober) []Missing {
	root := filepath.Join(p.Home, ".2t5-dit")
	venvPy := filepath.Join(root, "venv", "bin", "python")
	installer := filepath.Join(root, "app", "bin", "install.sh")
	runInstaller := How{Kind: "command", Label: "Set up 2T5 DIT+ again", Command: "/bin/bash \"" + installer + "\"",
		Note: "Paste this in Terminal and press Return. If that file is not there, open the 2T5 DIT+ folder you got the app from, drag the file install.sh into the Terminal window and press Return."}
	var out []Missing
	havePython := false
	for _, c := range []string{"/opt/homebrew/bin/python3.12", "/opt/homebrew/bin/python3.13", "/opt/homebrew/bin/python3.11"} {
		if p.Exists(c) {
			havePython = true
		}
	}
	if !p.Exists(venvPy) {
		if !havePython {
			out = append(out, Missing{ID: "python_runtime", Name: "Python", Why: "Python 3.11 or newer is not on this Mac. The server is written in it and cannot be set up without it.",
				How: How{Kind: "command", Label: "Install Python", Command: "brew install python@3.12",
					Note: "Paste this in Terminal. If Terminal says brew is not found, install Homebrew first from https://brew.sh, then come back and paste it again."}})
		} else {
			out = append(out, Missing{ID: "program_setup", Name: "The 2T5 DIT+ server", Why: "The server has not been set up on this Mac yet.", How: runInstaller})
		}
		return out
	}
	if !p.Exists(filepath.Join(root, "app", "server.py")) || !p.Exists(filepath.Join(p.Home, "Library", "LaunchAgents", "com.2t5.dit-server.plist")) {
		out = append(out, Missing{ID: "program_setup", Name: "The 2T5 DIT+ server", Why: "The server is not fully set up on this Mac (its program files or its start-up entry are missing).", How: runInstaller})
	}
	if o, err := p.Run(venvPy, "-I", "-c", "import xxhash, reportlab, ascmhl"); err != nil {
		why := "A part the server needs is missing or damaged."
		if m := noModule.FindStringSubmatch(o); m != nil {
			why = fmt.Sprintf("A part the server needs (%s) is missing.", m[1])
		}
		out = append(out, Missing{ID: "python_parts", Name: "Program parts (checksums, reports, MHL)", Why: why, How: runInstaller})
	}
	return out
}

// allowedLinks is every web address on the page: the only addresses the open button may open.
func allowedLinks(ms []Missing) map[string]bool {
	m := map[string]bool{}
	for _, x := range ms {
		if strings.HasPrefix(x.How.URL, "https://") {
			m[x.How.URL] = true
		}
	}
	return m
}

const prereqCSS = `:root{color-scheme:light dark}body{font:15px/1.5 system-ui,sans-serif;margin:0;display:grid;place-items:center;min-height:100vh}
main{max-width:680px;padding:24px}h1{font-size:20px;margin:0 0 4px}h2{font-size:16px;margin:0}section{border:1px solid rgba(127,127,127,.4);border-radius:0;padding:12px 14px;margin:12px 0}
code{display:block;white-space:pre-wrap;word-break:break-all;background:rgba(127,127,127,.15);padding:8px 10px;border-radius:0;margin:8px 0}
button,a.btn{font:inherit;padding:7px 12px;border-radius:0;border:1px solid rgba(127,127,127,.5);background:transparent;color:inherit;text-decoration:none;cursor:pointer;display:inline-block}p{margin:6px 0}.muted{opacity:.7}`

// PrereqPage is the plain page for a Mac that is missing something. detail is the real reason the server did not answer (shown small, at the bottom).
func PrereqPage(ms []Missing, detail string) string {
	var b strings.Builder
	b.WriteString(`<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>2T5 DIT+</title><style>` + prereqCSS + `</style><main>`)
	b.WriteString(`<h1>2T5 DIT+ cannot start yet</h1><p>Something it needs is missing on this Mac. Nothing is wrong with your cards or files.</p>`)
	for i, m := range ms {
		b.WriteString("<section><h2>" + html.EscapeString(m.Name) + "</h2><p>" + html.EscapeString(m.Why) + "</p>")
		switch m.How.Kind {
		case "command":
			b.WriteString(fmt.Sprintf(`<code id="c%d">%s</code><p><button onclick="navigator.clipboard.writeText(document.getElementById('c%d').innerText).then(function(){this.textContent='Copied'}.bind(this))">Copy</button> <button onclick="fetch('/_native/open?app=Terminal')">Open Terminal</button></p>`, i, html.EscapeString(m.How.Command), i))
		case "link":
			b.WriteString(fmt.Sprintf(`<p><a class="btn" href="/_native/open?u=%s" onclick="fetch(this.href);return false">%s</a></p>`, html.EscapeString(urlQuery(m.How.URL)), html.EscapeString(m.How.Label)))
		case "settings":
			b.WriteString(fmt.Sprintf(`<p><a class="btn" href="/_native/open?u=%s" onclick="fetch(this.href);return false">%s</a></p>`, html.EscapeString(urlQuery(m.How.URL)), html.EscapeString(m.How.Label)))
		}
		if m.How.Note != "" {
			b.WriteString(`<p class="muted">` + html.EscapeString(m.How.Note) + `</p>`)
		}
		b.WriteString("</section>")
	}
	b.WriteString(`<p><button onclick="location.reload()">Check again</button></p>`)
	if detail != "" {
		b.WriteString(`<p class="muted">What the server said: ` + html.EscapeString(detail) + `</p>`)
	}
	b.WriteString("</main>")
	return b.String()
}

func urlQuery(u string) string {
	return strings.NewReplacer("&", "%26", "#", "%23", "+", "%2B", " ", "%20").Replace(u)
}

// prereqs: a built app carries its own Python, ffmpeg and program parts, so there is nothing to install with brew or install.sh. Only a source checkout checks the Mac.
func (a *App) prereqs() []Missing {
	if a.bundle != "" {
		return nil
	}
	return Prereqs(a.prober())
}
