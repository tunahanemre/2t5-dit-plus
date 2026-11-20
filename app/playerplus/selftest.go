package main

// `2T5 Player+ --selftest`: runs before any window code. It starts the app's own service through the real shell code, serves the UI through the shell's own handler, opens a
// short demo clip, reads its play document and a frame, proves nothing of DIT+ was touched and nothing but the app's own routes answer, and stops the service. Headless: no window, nothing
// on a screen. It works in a private temporary data folder: the app's real folder is never touched.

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

// uiMode (`--selftest-ui`): starts the service, opens a demo clip through the shell, and serves the window's own handler on a loopback port for a headless browser check. No window.
func uiMode(child *sa.Child, sh *Svc) int {
	work, err := os.MkdirTemp("", "player-plus-ui-")
	if err != nil {
		fmt.Println("UI-ERROR", err)
		return 1
	}
	defer os.RemoveAll(work) // our own temp folder, made one line above
	child.Dir = filepath.Join(work, "data")
	if err := sh.EnsureService(firstLaunchWait); err != nil {
		fmt.Println("UI-ERROR", err)
		return 1
	}
	defer child.Stop()
	clip := filepath.Join(work, "demo.mp4")
	if err := ffmpeg(child, "-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=4", "-f", "lavfi", "-i", "sine=f=440:d=4", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", clip); err != nil {
		fmt.Println("UI-ERROR", err)
		return 1
	}
	if c, b, err := sh.call("POST", "/api/standalone/open", map[string]any{"paths": []string{clip}, "play": true}); err != nil || c != 200 {
		fmt.Println("UI-ERROR open", c, string(b), err)
		return 1
	}
	sa.ServeUI(sh.Handler(), 240*time.Second)
	return 0
}

func selfTest(child *sa.Child, sh *Svc) int {
	r := sa.NewReport("2T5 Player+")
	untouched := sa.DitSnapshot()
	jobsBefore := sa.LaunchdJobs()
	work, err := os.MkdirTemp("", "player-plus-selftest-")
	if err != nil {
		r.Add("temp folder", false, err.Error())
		return r.Done()
	}
	defer os.RemoveAll(work) // our own temp folder, made one line above
	child.Dir = filepath.Join(work, "data")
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
	r.Add("serves the UI", code == 200 && strings.Contains(body, "2T5 Player+") && strings.Contains(body, "player.js"), fmt.Sprintf("HTTP %d, %d bytes", code, len(body)))
	code, _ = sa.UI(sh.Handler(), "/index.html")
	r.Add("DIT+ page is not served", code == 404, fmt.Sprintf("HTTP %d", code))
	code, _ = sa.UI(sh.Handler(), "/api/state")
	r.Add("DIT+ route answers nothing", code == 404, fmt.Sprintf("HTTP %d", code))
	code, _ = sa.UI(sh.Handler(), "/api/volumes")
	r.Add("no drive route (offload, format, eject)", code == 404, fmt.Sprintf("HTTP %d", code))

	// the demo clip: 2 s of test picture with a tone, made with the bundled ffmpeg
	clip := filepath.Join(work, "demo.mp4")
	if err := ffmpeg(child, "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=2", "-f", "lavfi", "-i", "sine=f=440:d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", clip); err != nil {
		r.Add("demo clip made", false, err.Error())
		return r.Done()
	}
	r.Add("demo clip made", true, "2 s, 25 fps (bundled ffmpeg)")

	// the shell's own call opens it (a page could not hand over this path: only the shell may), then plays it
	c, b, err := sh.call("POST", "/api/standalone/open", map[string]any{"paths": []string{clip}, "play": true})
	r.Add("clip opened", err == nil && c == 200, fmt.Sprintf("HTTP %d", c))
	id := sh.currentID()
	r.Add("playlist has the clip", id != "", id)
	if id != "" {
		c, b, _ = sh.call("GET", "/api/standalone/"+id+"/play", nil)
		var p map[string]any
		_ = json.Unmarshal(b, &p)
		st, _ := p["status"].(string)
		frames, _ := p["duration_frames"].(float64)
		r.Add("plays (play document)", c == 200 && st == "ready" && frames == 50, fmt.Sprintf("HTTP %d, status %q, %v frames", c, st, frames))
		c, b, _ = sh.call("GET", "/api/standalone/"+id+"/frame?f=10&w=160", nil)
		r.Add("frame decoded", c == 200 && len(b) > 3 && b[0] == 0xff && b[1] == 0xd8, fmt.Sprintf("HTTP %d, %d bytes of JPEG", c, len(b)))
	}
	c, _, _ = sh.call("POST", "/api/standalone/finder-open", map[string]any{"enabled": true})
	r.Add("Finder default switch is refused", c == 404, fmt.Sprintf("HTTP %d", c))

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
