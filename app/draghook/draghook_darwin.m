// The native drag hook: Wails v2 tells Go about a file drag only when it is DROPPED (performDragOperation). The live ghost-track preview needs the pointer and the dragged
// file URLs while the drag is still over the window. Wails' web view (class WailsWebView, an NSDraggingDestination) already receives draggingEntered: / draggingUpdated: / draggingExited:;
// this file wraps those three methods: the ORIGINAL implementation runs first and its answer is returned unchanged (so Finder drops into every view behave exactly as before), then the
// pasteboard's file URLs and the pointer are handed to Go (goDragEvent). Nothing is read from the files, nothing is retained, nothing is accepted or refused here.
#import <Cocoa/Cocoa.h>
#import <WebKit/WebKit.h>
#import <objc/runtime.h>

extern void goDragEvent(int kind, int x, int y, char *paths);

enum { kEnter = 0, kUpdate = 1, kExit = 2 };

static NSString *fileURLsOf(id info) {
    @try {
        NSPasteboard *pb = [info draggingPasteboard];
        if (!pb) return @"";
        NSArray *urls = [pb readObjectsForClasses:@[[NSURL class]] options:@{NSPasteboardURLReadingFileURLsOnlyKey: @YES}];
        NSMutableArray *out = [NSMutableArray array];
        for (NSURL *u in urls) {
            if ([u isFileURL] && u.path.length) [out addObject:u.path];
        }
        return [out componentsJoinedByString:@"\n"];
    } @catch (NSException *e) {
        return @"";
    }
}

static void tell(id view, id info, int kind) {
    NSString *joined = fileURLsOf(info);
    if (kind != kExit && joined.length == 0) return;           // a drag of text or an image is not ours
    int x = 0, y = 0;
    if ([view isKindOfClass:[NSView class]]) {
        NSPoint p = [info draggingLocation];
        NSRect f = [(NSView *)view frame];
        x = (int)(p.x - f.origin.x);                           // the same arithmetic Wails uses for the drop, so a dragover and the drop that follows agree
        y = (int)(f.size.height - p.y);
    }
    goDragEvent(kind, x, y, (char *)[joined UTF8String]);
}

static void hookOp(Class c, SEL sel, int kind) {
    Method m = class_getInstanceMethod(c, sel);
    if (!m) return;
    IMP orig = method_getImplementation(m);
    IMP wrapped = imp_implementationWithBlock(^NSDragOperation(id self, id info) {
        NSDragOperation r = ((NSDragOperation (*)(id, SEL, id))orig)(self, sel, info);
        tell(self, info, kind);
        return r;
    });
    class_replaceMethod(c, sel, wrapped, method_getTypeEncoding(m));
}

static void hookExit(Class c, SEL sel) {
    Method m = class_getInstanceMethod(c, sel);
    if (!m) return;
    IMP orig = method_getImplementation(m);
    IMP wrapped = imp_implementationWithBlock(^void(id self, id info) {
        ((void (*)(id, SEL, id))orig)(self, sel, info);
        goDragEvent(kExit, 0, 0, (char *)"");
    });
    class_replaceMethod(c, sel, wrapped, method_getTypeEncoding(m));
}

// 1 when the class was found and wrapped (once per class), 0 when it does not exist here
int dragHookInstallClass(const char *name) {
    static NSMutableSet *done;
    static dispatch_once_t once;
    dispatch_once(&once, ^{ done = [NSMutableSet set]; });
    Class c = NSClassFromString([NSString stringWithUTF8String:name]);
    if (!c) return 0;
    @synchronized (done) {
        if ([done containsObject:NSStringFromClass(c)]) return 1;
        [done addObject:NSStringFromClass(c)];
    }
    hookOp(c, @selector(draggingEntered:), kEnter);
    hookOp(c, @selector(draggingUpdated:), kUpdate);
    hookExit(c, @selector(draggingExited:));
    return 1;
}

int dragHookInstall(void) { return dragHookInstallClass("WailsWebView"); }

#ifdef DRAGHOOK_TEST
// ---- test double (go test -tags draghooktest): a view class with the three methods, a fake dragging info and a real private pasteboard -----------------------------------------------
@interface FakeDragView : NSView
@end
@implementation FakeDragView
- (NSDragOperation)draggingEntered:(id)sender { return NSDragOperationCopy; }
- (NSDragOperation)draggingUpdated:(id)sender { return NSDragOperationLink; }
- (void)draggingExited:(id)sender {}
@end

@interface FakeInfo : NSObject
@property(strong) NSPasteboard *pb;
@property NSPoint loc;
@end
@implementation FakeInfo
- (NSPasteboard *)draggingPasteboard { return self.pb; }
- (NSPoint)draggingLocation { return self.loc; }
@end

// returns the three drag operations the (hooked) view answered, packed: entered | updated << 8 | 100 when the hook was not installed
int dragHookFake(const char *paths, int px, int py) {
    if (!dragHookInstallClass("FakeDragView")) return -1;
    FakeDragView *v = [[FakeDragView alloc] initWithFrame:NSMakeRect(10, 0, 800, 600)];
    NSPasteboard *pb = [NSPasteboard pasteboardWithUniqueName];
    [pb clearContents];
    NSMutableArray *urls = [NSMutableArray array];
    for (NSString *p in [[NSString stringWithUTF8String:paths] componentsSeparatedByString:@"\n"]) {
        if (p.length) [urls addObject:[NSURL fileURLWithPath:p]];
    }
    [pb writeObjects:urls];
    FakeInfo *info = [FakeInfo new];
    info.pb = pb;
    info.loc = NSMakePoint(px, py);
    int a = (int)[v draggingEntered:(id)info];
    int b = (int)[v draggingUpdated:(id)info];
    [v draggingExited:(id)info];
    [pb releaseGlobally];
    return a | (b << 8);
}

// a drag of text (not files) must send nothing but the exit
int dragHookFakeText(void) {
    if (!dragHookInstallClass("FakeDragView")) return -1;
    FakeDragView *v = [[FakeDragView alloc] initWithFrame:NSMakeRect(0, 0, 800, 600)];
    NSPasteboard *pb = [NSPasteboard pasteboardWithUniqueName];
    [pb clearContents];
    [pb setString:@"hello" forType:NSPasteboardTypeString];
    FakeInfo *info = [FakeInfo new];
    info.pb = pb;
    info.loc = NSMakePoint(5, 5);
    int a = (int)[v draggingEntered:(id)info];
    [pb releaseGlobally];
    return a;
}
#endif
