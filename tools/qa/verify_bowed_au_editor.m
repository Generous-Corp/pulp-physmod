// Verify the Cocoa editor of an exact AU bundle without installing it.
// clang -fobjc-arc tools/qa/verify_bowed_au_editor.m -framework Cocoa \
//   -framework AudioUnit -framework AudioToolbox -o build/verify-bowed-au-editor
// build/verify-bowed-au-editor /absolute/path/to/BowedString.component
#import <Cocoa/Cocoa.h>
#import <objc/runtime.h>
#import <AudioUnit/AUCocoaUIView.h>
#import <AudioUnit/AudioUnit.h>
#import <dlfcn.h>
#include <stdlib.h>

#define REQUIRE(expr) do { if (!(expr)) { fprintf(stderr, "Failed: %s\n", #expr); exit(1); } } while (0)
int main(int argc, char **argv) {
    @autoreleasepool {
        REQUIRE(argc == 2);
        [NSApplication sharedApplication];
        NSBundle *bundle = [NSBundle bundleWithPath:@(argv[1])];
        REQUIRE(bundle != nil);
        void *image = dlopen(bundle.executablePath.fileSystemRepresentation, RTLD_NOW | RTLD_LOCAL);
        REQUIRE(image != NULL);
        NSDictionary *info = [bundle objectForInfoDictionaryKey:@"AudioComponents"][0];
        AudioComponentFactoryFunction factory = dlsym(image, [info[@"factoryFunction"] UTF8String]);
        REQUIRE(factory != NULL);
        REQUIRE([info[@"type"] isEqual:@"aumu"] && [info[@"subtype"] isEqual:@"PBoS"] &&
                [info[@"manufacturer"] isEqual:@"Pulp"]);
        // Register privately to avoid resolving an installed copy by subtype.
        AudioComponentDescription desc = {'aumu', 'PBqa', 'Pulp', 0, 0};
        AudioComponent component = AudioComponentRegister(&desc, CFSTR("BowedString QA"), 1, factory);
        REQUIRE(component != NULL);
        AudioUnit unit = NULL;
        REQUIRE(AudioComponentInstanceNew(component, &unit) == noErr);
        UInt32 size = 0;
        REQUIRE(AudioUnitGetPropertyInfo(unit, kAudioUnitProperty_CocoaUI, kAudioUnitScope_Global, 0, &size, NULL) == noErr);
        REQUIRE(size >= sizeof(AudioUnitCocoaViewInfo));
        AudioUnitCocoaViewInfo *viewInfo = calloc(1, size);
        REQUIRE(viewInfo != NULL);
        REQUIRE(AudioUnitGetProperty(unit, kAudioUnitProperty_CocoaUI, kAudioUnitScope_Global, 0, viewInfo, &size) == noErr);
        NSBundle *viewBundle = [NSBundle bundleWithURL:(__bridge NSURL *)viewInfo->mCocoaAUViewBundleLocation];
        REQUIRE([viewBundle.bundlePath isEqualToString:bundle.bundlePath]);
        Class viewClass = [viewBundle classNamed:(__bridge NSString *)viewInfo->mCocoaAUViewClass[0]];
        REQUIRE(viewClass != Nil);
        const char *factoryClass = class_getName(viewClass);
        REQUIRE(strstr(factoryClass, "ContractViewFactory") != NULL);
        @autoreleasepool {
            id<AUCocoaUIBase> editor = [[viewClass alloc] init];
            NSView *view = [editor uiViewForAudioUnit:unit withSize:NSMakeSize(1280, 800)];
            REQUIRE(view != nil && view.subviews.count > 0);
            REQUIRE(view.frame.size.width == 1280 && view.frame.size.height == 800);
            NSView *studio = nil;
            for (NSView *child in view.subviews) {
                if ([NSStringFromClass(child.class) isEqualToString:@"VellumApplicationView"])
                    studio = child;
            }
            REQUIRE(studio != nil);
            NSWindow *window = [[NSWindow alloc] initWithContentRect:view.bounds
                styleMask:NSWindowStyleMaskTitled backing:NSBackingStoreBuffered defer:NO];
            window.contentView = view;
            REQUIRE(AudioUnitInitialize(unit) == noErr);
            AudioUnitParameterValue before = 0, after = 0;
            REQUIRE(AudioUnitGetParameter(unit, 4, kAudioUnitScope_Global, 0, &before) == noErr);
            NSPoint start = [studio convertPoint:NSMakePoint(89, 567) toView:nil];
            NSPoint end = [studio convertPoint:NSMakePoint(89, 527) toView:nil];
            NSView *target = [view hitTest:start];
            REQUIRE(target == studio);
            NSEvent *(^mouse)(NSEventType, NSPoint) = ^NSEvent *(NSEventType type, NSPoint point) {
                return [NSEvent mouseEventWithType:type location:point
                    modifierFlags:0 timestamp:NSProcessInfo.processInfo.systemUptime
                    windowNumber:window.windowNumber context:nil eventNumber:0 clickCount:1
                    pressure:type == NSEventTypeLeftMouseUp ? 0 : 1];
            };
            [target mouseDown:mouse(NSEventTypeLeftMouseDown, start)];
            [target mouseDragged:mouse(NSEventTypeLeftMouseDragged, end)];
            [target mouseUp:mouse(NSEventTypeLeftMouseUp, end)];
            REQUIRE(AudioUnitGetParameter(unit, 4, kAudioUnitScope_Global, 0, &after) == noErr);
            REQUIRE(fabsf((after - before) - 20) < 0.1f);
            printf("Factory %s, imported Bow Pressure %.2f -> %.2f\n", factoryClass, before, after);
            window.contentView = nil;
            REQUIRE(AudioUnitUninitialize(unit) == noErr);
            printf("Mounted %s at %.0fx%.0f from %s\n", NSStringFromClass(view.class).UTF8String,
                   view.frame.size.width, view.frame.size.height, bundle.bundlePath.UTF8String);
        }
        CFRelease(viewInfo->mCocoaAUViewBundleLocation);
        CFRelease(viewInfo->mCocoaAUViewClass[0]);
        free(viewInfo);
        REQUIRE(AudioComponentInstanceDispose(unit) == noErr);
    }
}
