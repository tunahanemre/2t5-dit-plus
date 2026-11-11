//go:build darwin

package winstate

/*
#cgo CFLAGS: -x objective-c -fobjc-arc
#cgo LDFLAGS: -framework Cocoa -framework CoreGraphics
#import <Cocoa/Cocoa.h>
#include <stdlib.h>

static int ws_direct = 0; // tests only (no run loop to service the main queue)
void ws_set_direct(int v) { ws_direct = v; }
static void ws_main(void (^b)(void)) {
	if (ws_direct) { b(); return; }
	if ([NSThread isMainThread]) { b(); } else { dispatch_sync(dispatch_get_main_queue(), b); }
}

// The app's one window (Wails creates a WailsWindow; any other window is a dialog or a sheet host).
static NSWindow* ws_window(void) {
	Class wc = NSClassFromString(@"WailsWindow");
	for (NSWindow* w in [NSApp windows]) {
		if (wc && [w isKindOfClass:wc]) return w;
	}
	for (NSWindow* w in [NSApp windows]) {
		if (w.contentView && !w.isSheet && w.level == NSNormalWindowLevel) return w;
	}
	return nil;
}

// Cocoa is bottom-left origin on the primary screen; the state is top-left, y down.
static CGFloat ws_primaryH(void) {
	NSArray<NSScreen*>* s = [NSScreen screens];
	return s.count ? s[0].frame.size.height : 0;
}
static NSDictionary* ws_rect(NSRect r) {
	CGFloat H = ws_primaryH();
	return @{@"x": @((int)lround(r.origin.x)), @"y": @((int)lround(H - (r.origin.y + r.size.height))), @"w": @((int)lround(r.size.width)), @"h": @((int)lround(r.size.height))};
}
static char* ws_json(id obj) {
	NSData* d = [NSJSONSerialization dataWithJSONObject:obj options:0 error:nil];
	if (!d) return NULL;
	char* out = malloc(d.length + 1);
	memcpy(out, d.bytes, d.length); out[d.length] = 0;
	return out;
}

char* ws_displays(void) {
	__block char* out = NULL;
	ws_main(^{
		NSMutableArray* a = [NSMutableArray array];
		NSScreen* main = [NSScreen screens].firstObject;
		for (NSScreen* s in [NSScreen screens]) {
			NSNumber* num = s.deviceDescription[@"NSScreenNumber"];
			NSString* uuid = @"";
			if (num) {
				CFUUIDRef u = CGDisplayCreateUUIDFromDisplayID((CGDirectDisplayID)num.unsignedIntValue);
				if (u) { uuid = (__bridge_transfer NSString*)CFUUIDCreateString(NULL, u); CFRelease(u); }
			}
			NSString* name = @"";
			if (@available(macOS 10.15, *)) { name = s.localizedName ?: @""; }
			[a addObject:@{@"id": uuid, @"name": name, @"main": [NSNumber numberWithBool:(s == main)], @"frame": ws_rect(s.frame), @"visible": ws_rect(s.visibleFrame)}];
		}
		out = ws_json(a);
	});
	return out;
}

char* ws_observe(void) {
	__block char* out = NULL;
	ws_main(^{
		NSWindow* w = ws_window();
		if (!w) return;
		NSDictionary* r = ws_rect(w.frame);
		BOOL full = (w.styleMask & NSWindowStyleMaskFullScreen) != 0;
		BOOL zoomed = !full && w.isZoomed;
		out = ws_json(@{@"frame": r, @"zoomed": [NSNumber numberWithBool:zoomed], @"full": [NSNumber numberWithBool:full]});
	});
	return out;
}

void ws_set_frame(int x, int y, int w, int h) {
	ws_main(^{
		NSWindow* win = ws_window();
		if (!win) return;
		CGFloat H = ws_primaryH();
		[win setFrame:NSMakeRect(x, H - (y + h), w, h) display:NO animate:NO];
	});
}

void ws_zoom(void) { ws_main(^{ NSWindow* w = ws_window(); if (w && !w.isZoomed) [w zoom:nil]; }); }
void ws_fullscreen(void) { ws_main(^{ NSWindow* w = ws_window(); if (w && !(w.styleMask & NSWindowStyleMaskFullScreen)) [w toggleFullScreen:nil]; }); }
*/
import "C"

import (
	"encoding/json"
	"unsafe"
)

// Cocoa is the real window system.
type Cocoa struct{}

type jRect struct{ X, Y, W, H int }

func (r jRect) rect() Rect { return Rect{r.X, r.Y, r.W, r.H} }

func takeJSON(p *C.char) []byte {
	if p == nil {
		return nil
	}
	defer C.free(unsafe.Pointer(p))
	return []byte(C.GoString(p))
}

func (Cocoa) Displays() []Display {
	b := takeJSON(C.ws_displays())
	var in []struct {
		ID      string `json:"id"`
		Name    string `json:"name"`
		Main    bool   `json:"main"`
		Frame   jRect  `json:"frame"`
		Visible jRect  `json:"visible"`
	}
	if json.Unmarshal(b, &in) != nil {
		return nil
	}
	out := make([]Display, 0, len(in))
	for _, d := range in {
		out = append(out, Display{ID: d.ID, Name: d.Name, Main: d.Main, Frame: d.Frame.rect(), Visible: d.Visible.rect()})
	}
	return out
}

func (Cocoa) Observe() (Observation, bool) {
	b := takeJSON(C.ws_observe())
	if b == nil {
		return Observation{}, false
	}
	var in struct {
		Frame  jRect `json:"frame"`
		Zoomed bool  `json:"zoomed"`
		Full   bool  `json:"full"`
	}
	if json.Unmarshal(b, &in) != nil {
		return Observation{}, false
	}
	return Observation{Frame: in.Frame.rect(), Zoomed: in.Zoomed, Fullscreen: in.Full}, true
}

func (Cocoa) SetFrame(r Rect)   { C.ws_set_frame(C.int(r.X), C.int(r.Y), C.int(r.W), C.int(r.H)) }
func (Cocoa) Zoom()             { C.ws_zoom() }
func (Cocoa) ToggleFullscreen() { C.ws_fullscreen() }
