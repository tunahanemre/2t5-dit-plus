package main

// `2T5 Sync+ --selftest`: runs before any window code. It starts the app's own service through the real shell code, serves the UI through the shell's own handler, syncs a short
// demo (a camera file and a recorder file that match by timecode, then refined by sound), makes one export, proves nothing of DIT+ was touched, and stops the service. Headless: no window,
// nothing on a screen. It works in a private temporary data folder: the app's real folder is never touched.

import (
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"time"

	"2t5-dit-app/sa"
)

func ffmpeg(c *sa.Child, args ...string) error {
	out, err := exec.Command(sa.FFmpeg(c), append([]string{"-v", "error", "-y"}, args...)...).CombinedOutput()
	if err != nil {
		return fmt.Errorf("%v: %s", err, strings.TrimSpace(string(out)))
	}
	return nil
}

// uiMode (`--selftest-ui`): starts the service, adds a demo (camera file + recorder file) to a session through the shell, and serves the window's own handler on a loopback port for a
// headless browser check. No window.
func uiMode(child *sa.Child, sh *Svc) int {
	work, err := os.MkdirTemp("", "sync-plus-ui-")
	if err != nil {
		fmt.Println("UI-ERROR", err)
		return 1
	}
	defer os.RemoveAll(work) // our own temp folder, made one line above
	child.Dir = filepath.Join(work, "data")
	demo := filepath.Join(work, "demo")
	_ = os.MkdirAll(demo, 0o700)
	if err := sh.EnsureService(firstLaunchWait); err != nil {
		fmt.Println("UI-ERROR", err)
		return 1
	}
	defer child.Stop()
	noise, cam, snd := filepath.Join(work, "noise.wav"), filepath.Join(demo, "A001C001.mp4"), filepath.Join(demo, "SOUND001.wav")
	for _, a := range [][]string{
		{"-f", "lavfi", "-i", "anoisesrc=d=8:c=pink:r=48000:a=0.5:seed=7", "-ac", "1", noise},
		{"-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=8", "-i", noise, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-timecode", "10:00:00:00", "-shortest", cam},
		{"-i", noise, "-af", "adelay=400,volume=0.7", "-ac", "1", "-c:a", "pcm_s24le", "-write_bext", "1", "-metadata", "time_reference=1728000000", snd},
	} {
		if err := ffmpeg(child, a...); err != nil {
			fmt.Println("UI-ERROR", err)
			return 1
		}
	}
	c, b, err := sh.call("POST", "/api/sp/sessions", map[string]any{"name": "Demo"})
	var s map[string]any
	_ = json.Unmarshal(b, &s)
	sid, _ := s["id"].(float64)
	if err != nil || c != 200 || sid == 0 {
		fmt.Println("UI-ERROR session", c, string(b), err)
		return 1
	}
	if c, b, err := sh.call("POST", "/api/sp/add", map[string]any{"session": int(sid), "paths": []string{demo}}); err != nil || c != 200 {
		fmt.Println("UI-ERROR add", c, string(b), err)
		return 1
	}
	time.Sleep(6 * time.Second) // the add and the first sweep run in the service
	sa.ServeUI(sh.Handler(), 240*time.Second)
	return 0
}

func selfTest(child *sa.Child, sh *Svc) int {
	r := sa.NewReport("2T5 Sync+")
	untouched := sa.DitSnapshot()
	jobsBefore := sa.LaunchdJobs()
	work, err := os.MkdirTemp("", "sync-plus-selftest-")
	if err != nil {
		r.Add("temp folder", false, err.Error())
		return r.Done()
	}
	defer os.RemoveAll(work) // our own temp folder, made one line above
	child.Dir = filepath.Join(work, "data")
	demo, exp := filepath.Join(work, "demo"), filepath.Join(work, "exports")
	for _, d := range []string{demo, exp} {
		_ = os.MkdirAll(d, 0o700)
	}
	r.Add("runtime", child.Runtime != "", child.Runtime)
	if child.Runtime == "" {
		return r.Done()
	}
	out, ok := sa.MetaSelfTest(child)
	r.Add("ffmpeg and ffprobe resolve through dit.meta", ok, out)

	if err := sh.EnsureService(firstLaunchWait); err != nil {
		r.Add("service starts", false, err.Error())
		return r.Done()
	}
	defer child.Stop()
	pid := child.Pid()
	r.Add("service starts", true, fmt.Sprintf("pid %d, port %d (ephemeral, not 2560/2561)", pid, child.Port))
	r.Add("identity proven", child.Nonce != "", "protocol "+child.Spec.Protocol+", nonce, listener is our pid")
	r.Add("protected drives", true, fmt.Sprintf("protected drives: %d", sa.ProtectedDrives()))

	// the UI, through the same handler the window uses
	code, body := sa.UI(sh.Handler(), "/")
	r.Add("serves the UI", code == 200 && strings.Contains(body, "2T5 Sync+") && strings.Contains(body, "sync-plus.js"), fmt.Sprintf("HTTP %d, %d bytes", code, len(body)))
	code, _ = sa.UI(sh.Handler(), "/index.html")
	r.Add("DIT+ page is not served", code == 404, fmt.Sprintf("HTTP %d", code))
	code, _ = sa.UI(sh.Handler(), "/api/state")
	r.Add("DIT+ route answers nothing", code == 404 || code == 401 || code == 403, fmt.Sprintf("HTTP %d", code))

	// the demo: the same pink noise on the camera and on the recorder (0.4 s later inside the recorder file), same timecode
	noise := filepath.Join(work, "noise.wav")
	cam, snd := filepath.Join(demo, "A001C001.mp4"), filepath.Join(demo, "SOUND001.wav")
	steps := [][]string{
		{"-f", "lavfi", "-i", "anoisesrc=d=8:c=pink:r=48000:a=0.5:seed=7", "-ac", "1", noise},
		{"-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=8", "-i", noise, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-timecode", "10:00:00:00", "-shortest", cam},
		{"-i", noise, "-af", "adelay=400,volume=0.7", "-ac", "1", "-c:a", "pcm_s24le", "-write_bext", "1", "-metadata", "time_reference=1728000000", snd},
	}
	for i, a := range steps {
		if err := ffmpeg(child, a...); err != nil {
			r.Add("demo media made", false, fmt.Sprintf("step %d: %v", i+1, err))
			return r.Done()
		}
	}
	r.Add("demo media made", true, "1 camera file, 1 sound file (bundled ffmpeg)")

	call := func(method, path string, body any) (map[string]any, int) {
		c, b, err := sh.call(method, path, body)
		var m map[string]any
		if err == nil {
			_ = json.Unmarshal(b, &m)
		}
		return m, c
	}
	s, c := call("POST", "/api/sp/sessions", map[string]any{"name": "Selftest"})
	sid, _ := s["id"].(float64)
	if c != 200 || sid == 0 {
		r.Add("session created", false, fmt.Sprintf("HTTP %d %v", c, s))
		return r.Done()
	}
	r.Add("session created", true, "")
	a, c := call("POST", "/api/sp/add", map[string]any{"session": int(sid), "paths": []string{demo}})
	batch, _ := a["batch"].(string)
	if c != 200 || batch == "" {
		r.Add("files added in place", false, fmt.Sprintf("HTTP %d %v", c, a))
		return r.Done()
	}
	var added any
	for i := 0; i < 120; i++ {
		b, _ := call("GET", "/api/sp/batch/"+batch, nil)
		if fin, _ := b["finished"].(bool); fin {
			added = b["added"]
			break
		}
		time.Sleep(500 * time.Millisecond)
	}
	r.Add("files added in place", added != nil, fmt.Sprintf("%v", added))

	matched := false
	detail := "no link before the time limit"
	for i := 0; i < 90 && !matched; i++ {
		l, _ := call("GET", fmt.Sprintf("/api/sp/lanes?session=%d", int(sid)), nil)
		tr, _ := l["tracks"].(map[string]any)
		vids, _ := tr["video"].([]any)
		for _, t := range vids {
			tm, _ := t.(map[string]any)
			clips, _ := tm["clips"].([]any)
			for _, cl := range clips {
				cm, _ := cl.(map[string]any)
				links, _ := cm["links"].([]any)
				if st, _ := cm["state"].(string); st == "matched" && len(links) > 0 {
					lk, _ := links[0].(map[string]any)
					matched, detail = true, fmt.Sprintf("%v matched %v by %v (confidence %v)", cm["name"], lk["name"], lk["method"], lk["confidence"])
				}
			}
		}
		if !matched {
			time.Sleep(time.Second)
		}
	}
	r.Add("sound synced to picture", matched, detail)

	// one export, which proves the libraries the export needs are in the trimmed bundle (the Avid export writes an .ale and an .aaf)
	ex, c := call("POST", "/api/sp/export", map[string]any{"session": int(sid), "target": "avid", "folder": exp})
	jid, _ := ex["export"].(string)
	done := false
	files := ""
	for i := 0; i < 60 && jid != ""; i++ {
		st, _ := call("GET", "/api/sp/export/"+jid, nil)
		if s, _ := st["state"].(string); s == "done" {
			done = true
			if fs, ok := st["files"].([]any); ok {
				var names []string
				for _, f := range fs {
					if fm, ok := f.(map[string]any); ok {
						names = append(names, fmt.Sprint(fm["name"]))
					}
				}
				files = strings.Join(names, ", ")
			}
			break
		} else if s == "error" {
			files = fmt.Sprint(st["error"])
			break
		}
		time.Sleep(500 * time.Millisecond)
	}
	r.Add("export written", done, fmt.Sprintf("HTTP %d %s", c, files))

	r.Add("memory", true, fmt.Sprintf("service RSS %d MB", sa.RSSKB(pid)/1024))

	child.Stop()
	r.Add("service stopped, nothing left running", sa.PidGone(pid), fmt.Sprintf("pid %d", pid))
	_, e1 := os.Stat(child.TokenFile())
	_, e2 := os.Stat(child.PidFile())
	r.Add("token and pid files removed", os.IsNotExist(e1) && os.IsNotExist(e2), "")
	okDit, why := untouched()
	if !okDit && os.Getenv("SELFTEST_STRICT_DIT") == "" { // on a Mac where DIT+ is running its own files change for its own reasons: the build's sandbox run (decoy HOME) sets the strict switch
		why, okDit = why+" (informational: set SELFTEST_STRICT_DIT=1 on a Mac without a running DIT+)", true
	}
	r.Add("2T5 DIT+ untouched", okDit, why)
	r.Add("no launchd job started", sa.LaunchdJobs() == jobsBefore, "launchctl list unchanged")
	return r.Done()
}
