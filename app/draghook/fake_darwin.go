//go:build darwin && draghooktest

package draghook

/*
#cgo darwin CFLAGS: -DDRAGHOOK_TEST
#include <stdlib.h>
int dragHookFake(const char *paths, int px, int py);
int dragHookFakeText(void);
*/
import "C"

import (
	"strings"
	"unsafe"
)

// FakeDrag drives a fake view through entered, updated, exited with a real private pasteboard holding `paths`; -> the two drag operations the view answered (the hook must not change them).
func FakeDrag(paths []string, x, y int) (entered, updated int) {
	cs := C.CString(strings.Join(paths, "\n"))
	defer C.free(unsafe.Pointer(cs))
	r := int(C.dragHookFake(cs, C.int(x), C.int(y)))
	return r & 0xff, (r >> 8) & 0xff
}

// FakeText drags plain text over the fake view: -> the drag operation answered.
func FakeText() int { return int(C.dragHookFakeText()) }
