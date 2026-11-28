package main

import (
	"os"
	"reflect"
	"regexp"
	"testing"
)

// The page calls the shell as `s.Name(args)`. Wails rejects a call whose argument COUNT differs from the Go method ("received 1 arguments to method ..., expected 0"), silently for the page:
// Add files / Add folder passed a track id to a method with no parameter. This reads every `s.Method(...)` call in ui/sync-plus.js and checks the count against the bound Shell method.
func TestPageCallsMatchTheShellMethods(t *testing.T) {
	src, err := os.ReadFile("../../ui/sync-plus.js")
	if err != nil {
		t.Skip("page not found: ", err)
	}
	typ := reflect.TypeOf(&Shell{})
	call := regexp.MustCompile(`\bs\.([A-Z][A-Za-z]*)\(`)
	seen := 0
	for _, m := range call.FindAllSubmatchIndex(src, -1) {
		name := string(src[m[2]:m[3]])
		meth, ok := typ.MethodByName(name)
		if !ok {
			continue // not a Shell method (guarded optional hooks of the other shell)
		}
		depth, args, i := 1, 0, m[1]
		empty := true
		for ; i < len(src) && depth > 0; i++ {
			switch src[i] {
			case '(', '[', '{':
				depth++
				empty = false
			case ')', ']', '}':
				depth--
			case ',':
				if depth == 1 {
					args++
				}
				empty = false
			case ' ', '\n', '\t':
			default:
				empty = false
			}
		}
		if !empty {
			args++
		}
		if want := meth.Type.NumIn() - 1; args != want { // minus the receiver
			t.Errorf("ui/sync-plus.js calls s.%s with %d argument(s); the Go method takes %d", name, args, want)
		}
		seen++
	}
	if seen < 8 {
		t.Fatalf("only %d shell calls found: the scan is broken", seen)
	}
}
