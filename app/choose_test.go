package main

import (
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func chooseRig(t *testing.T) (*App, http.Handler, *int) {
	t.Setenv("DIT_NO_GUI_OPEN", "")
	hits := 0
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		hits++
		w.Write([]byte(`{"path":"/mock/from/server","mock":true}`))
	}))
	t.Cleanup(srv.Close)
	port := srv.Listener.Addr().String()[strings.LastIndex(srv.Listener.Addr().String(), ":")+1:]
	a := NewApp(port, "x", true)
	return a, a.Handler(), &hits
}

func post(h http.Handler, body string) (int, string) {
	r := httptest.NewRequest(http.MethodPost, "/api/fs/choose", strings.NewReader(body))
	w := httptest.NewRecorder()
	h.ServeHTTP(w, r)
	b, _ := io.ReadAll(w.Result().Body)
	return w.Code, string(b)
}

// The window answers the chooser route itself: the dialog's answer, or cancelled. The server is not asked.
func TestChooseAnswersWithTheDialogPathOrCancelled(t *testing.T) {
	a, h, hits := chooseRig(t)
	var got string
	a.chooseFn = func(start string) (string, error) { got = start; return "/Users/x/Exports", nil }
	if code, body := post(h, `{"start":"/Users/x"}`); code != 200 || !strings.Contains(body, `"path":"/Users/x/Exports"`) || got != "/Users/x" {
		t.Fatalf("choose: %d %s start=%q", code, body, got)
	}
	a.chooseFn = func(string) (string, error) { return "", nil }
	if code, body := post(h, `{}`); code != 200 || !strings.Contains(body, `"cancelled":true`) {
		t.Fatalf("cancel: %d %s", code, body)
	}
	if *hits != 0 {
		t.Fatalf("the server must not be asked when the window shows the dialog, got %d", *hits)
	}
}

// With DIT_NO_GUI_OPEN no dialog is ever shown: the request goes through to the server, which answers with its mock.
func TestChooseNeverShowsADialogUnderNoGUIOpen(t *testing.T) {
	a, h, hits := chooseRig(t)
	t.Setenv("DIT_NO_GUI_OPEN", "1")
	a.chooseFn = func(string) (string, error) { t.Fatal("the dialog must not open under DIT_NO_GUI_OPEN"); return "", nil }
	if code, body := post(h, `{"start":"/"}`); code != 200 || !strings.Contains(body, "/mock/from/server") || *hits != 1 {
		t.Fatalf("mock: %d %s hits=%d", code, body, *hits)
	}
	if p := (&Shell{a}).ChooseFolder("/"); p != "" {
		t.Fatalf("the bound call must not open a dialog under DIT_NO_GUI_OPEN, got %q", p)
	}
}

// A window that is not ready (no Wails context yet) says so instead of crashing.
func TestChooseBeforeTheWindowIsReady(t *testing.T) {
	_, h, _ := chooseRig(t)
	if code, body := post(h, `{}`); code != 500 || !strings.Contains(body, "not ready") {
		t.Fatalf("not ready: %d %s", code, body)
	}
}
