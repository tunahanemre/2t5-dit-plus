//go:build darwin && winstatetest

package winstate

/*
#cgo CFLAGS: -x objective-c -fobjc-arc
#cgo LDFLAGS: -framework Cocoa
#import <Cocoa/Cocoa.h>

extern void ws_set_direct(int v);

// A window that is created and NEVER ordered front: nothing appears on any screen. Used only by the native test (go test -tags winstatetest).
static NSWindow* ws_test_win = nil;
void ws_test_make(void) {
	ws_set_direct(1); // the test process has no run loop: the helpers run on the calling thread
	[NSApplication sharedApplication];
	ws_test_win = [[NSWindow alloc] initWithContentRect:NSMakeRect(0, 0, 800, 600) styleMask:(NSWindowStyleMaskTitled | NSWindowStyleMaskResizable | NSWindowStyleMaskClosable) backing:NSBackingStoreBuffered defer:YES];
	ws_test_win.contentView = [[NSView alloc] initWithFrame:NSMakeRect(0, 0, 800, 600)];
	ws_test_win.releasedWhenClosed = NO;
}
*/
import "C"

func testMakeWindow() { C.ws_test_make() }
