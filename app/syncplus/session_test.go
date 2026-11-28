package main

import (
	"encoding/json"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strings"
	"testing"
	"time"

	"2t5-dit-app/sa"
)

// the page calls Shell.SetSession(String(P.sid)). Wails decodes each argument with encoding/json into the method's parameter type; an int64 parameter rejects "12", the call failed
// silently and every drop went to the service with session 0 ("No such session"). This decodes exactly like Wails does.
func TestSetSessionTakesWhatThePageSends(t *testing.T) {
	sh := NewSvc(&sa.Child{Dir: t.TempDir()})
	m := reflect.ValueOf(&Shell{sh: sh}).MethodByName("SetSession")
	for _, in := range []string{`"12"`, `12`} {
		arg := reflect.New(m.Type().In(0))
		if err := json.Unmarshal([]byte(in), arg.Interface()); err != nil {
			t.Fatalf("Wails could not decode %s for SetSession: %v", in, err)
		}
		sh.session = 0
		m.Call([]reflect.Value{arg.Elem()})
		if sh.session != 12 {
			t.Fatalf("%s -> session %d", in, sh.session)
		}
	}
}

// A drop into a freshly created session (the page told the shell its id) reaches the service with THAT id.
func TestDropGoesToTheSessionThePageChose(t *testing.T) {
	var got map[string]any
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/api/sp/add" {
			b, _ := io.ReadAll(r.Body)
			_ = json.Unmarshal(b, &got)
		}
		io.WriteString(w, `{"ok":true}`)
	}))
	defer srv.Close()
	port := srv.Listener.Addr().(*net.TCPAddr).Port
	s := NewSvc(&sa.Child{Port: port, Dir: t.TempDir()})
	s.runningFn = func() bool { return true }
	s.startFn = func(time.Duration) error { return nil }
	n := &Shell{sh: s}
	n.SetSession("7") // what ui/sync-plus.js sends
	id := s.Dropped(10, 10, []string{"/Volumes/X/A001.wav"})
	if _, err := s.PlaceDrop(id, "auto"); err != nil {
		t.Fatal(err)
	}
	if got == nil || got["session"] != float64(7) {
		t.Fatalf("the add carried session %v, want 7: %v", got["session"], got)
	}
}

func TestSessionIDParsing(t *testing.T) {
	for in, want := range map[string]int64{"5": 5, " 9 ": 9} {
		if v, ok := sessionID(in); !ok || v != want {
			t.Fatalf("%q -> %d %v", in, v, ok)
		}
	}
	if _, ok := sessionID("abc"); ok {
		t.Fatal("abc is not a session id")
	}
	if _, ok := sessionID(nil); ok || strings.Contains("", "x") {
		t.Fatal("nil is not a session id")
	}
}
