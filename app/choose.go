package main

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"os"

	"github.com/wailsapp/wails/v2/pkg/runtime"
)

// UI round 2: the native macOS folder chooser.
//
// The page POSTs /api/fs/choose {"start": "<folder>"}. This window answers that route ITSELF (the server cannot show a dialog): {"path": "<folder>"} or {"cancelled": true}.
// Same code as the Player app's PickFolder (app/player/main.go): runtime.OpenDirectoryDialog. The dialog only RETURNS a path; it reads and writes nothing. In a plain browser the request
// reaches the Python server instead, which answers 501 {"unavailable": true} so the page falls back to its in-page folder list (GET /api/fs/browse).
// With DIT_NO_GUI_OPEN set (tests, sandboxes) no dialog is ever shown: the request goes to the server, whose answer is a mock path.

// chooseFolder shows the dialog. Replaced in tests.
func (a *App) chooseFolder(start string) (string, error) {
	a.mu.Lock()
	ctx, fn := a.ctx, a.chooseFn
	a.mu.Unlock()
	if fn != nil {
		return fn(start)
	}
	if ctx == nil {
		return "", errors.New("the window is not ready")
	}
	if st, err := os.Stat(start); err != nil || !st.IsDir() {
		start = ""
	}
	return runtime.OpenDirectoryDialog(ctx, runtime.OpenDialogOptions{Title: "Choose a folder", DefaultDirectory: start, CanCreateDirectories: true})
}

func (a *App) setCtx(ctx context.Context) { a.mu.Lock(); a.ctx = ctx; a.mu.Unlock() }

// ChooseFolder is the same dialog for a page that calls the bound Shell directly (window.go.main.Shell.ChooseFolder). "" = cancelled.
func (s *Shell) ChooseFolder(start string) string {
	if os.Getenv("DIT_NO_GUI_OPEN") != "" {
		return ""
	}
	p, _ := s.a.chooseFolder(start)
	return p
}

// chooseHandler answers POST /api/fs/choose. next is the proxy to the server (used when no dialog may be shown).
func (a *App) chooseHandler(next http.Handler) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost || os.Getenv("DIT_NO_GUI_OPEN") != "" {
			next.ServeHTTP(w, r)
			return
		}
		var q struct {
			Start string `json:"start"`
		}
		_ = json.NewDecoder(io.LimitReader(r.Body, 1<<16)).Decode(&q)
		p, err := a.chooseFolder(q.Start)
		w.Header().Set("Content-Type", "application/json")
		w.Header().Set("X-DIT-Shell", "1")
		if err != nil {
			w.WriteHeader(http.StatusInternalServerError)
			_ = json.NewEncoder(w).Encode(map[string]any{"error": err.Error()})
			return
		}
		if p == "" {
			_ = json.NewEncoder(w).Encode(map[string]any{"cancelled": true})
			return
		}
		_ = json.NewEncoder(w).Encode(map[string]any{"path": p})
	}
}
