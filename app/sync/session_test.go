package main

import (
	"encoding/json"
	"reflect"
	"testing"
)

// The page calls Shell.SetSession(String(P.sid)). Wails decodes each argument with encoding/json into the method's parameter type; an int64 parameter rejects "12", the call failed silently and
// every add went to the service with session 0 ("No such session"). This decodes exactly like Wails does.
func TestSetSessionTakesWhatThePageSends(t *testing.T) {
	sh := &Svc{child: &Child{Dir: t.TempDir()}}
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
	if _, ok := sessionID("abc"); ok {
		t.Fatal("abc is not a session id")
	}
}
