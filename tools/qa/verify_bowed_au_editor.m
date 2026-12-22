// Verify the Cocoa editor of an exact AU bundle without installing it.
// clang -fobjc-arc tools/qa/verify_bowed_au_editor.m -framework Cocoa \
//   -framework AudioUnit -framework AudioToolbox -o build/verify-bowed-au-editor
// build/verify-bowed-au-editor /absolute/path/to/BowedString.component [--catalog|--wind-catalog]
#import <Cocoa/Cocoa.h>
#import <objc/runtime.h>
#import <AudioUnit/AUCocoaUIView.h>
#import <AudioUnit/AudioUnit.h>
#import <dlfcn.h>
#include <stdlib.h>

#define REQUIRE(expr) do { if (!(expr)) { fprintf(stderr, "Failed: %s\n", #expr); exit(1); } } while (0)
static NSPopUpButton *instrument_picker(NSView *view, NSString *pickerClass) {
    if ([NSStringFromClass(view.class) isEqualToString:pickerClass])
        return (NSPopUpButton *)view;
    for (NSView *child in view.subviews) {
        NSPopUpButton *picker = instrument_picker(child, pickerClass);
        if (picker) return picker;
    }
    return nil;
}

int main(int argc, char **argv) {
    @autoreleasepool {
        REQUIRE(argc == 2 || (argc == 3 &&
            (strcmp(argv[2], "--catalog") == 0 || strcmp(argv[2], "--wind-catalog") == 0)));
        const BOOL verify_catalog = argc == 3;
        const BOOL wind = verify_catalog && strcmp(argv[2], "--wind-catalog") == 0;
        [[NSApplication sharedApplication] setActivationPolicy:NSApplicationActivationPolicyProhibited];
        NSBundle *bundle = [NSBundle bundleWithPath:@(argv[1])];
        REQUIRE(bundle != nil);
        void *image = dlopen(bundle.executablePath.fileSystemRepresentation, RTLD_NOW | RTLD_LOCAL);
        REQUIRE(image != NULL);
        NSDictionary *info = [bundle objectForInfoDictionaryKey:@"AudioComponents"][0];
        AudioComponentFactoryFunction factory = dlsym(image, [info[@"factoryFunction"] UTF8String]);
        REQUIRE(factory != NULL);
        NSString *subtype = info[@"subtype"];
        const BOOL brass = wind && [subtype isEqual:@"PTrp"];
        REQUIRE([info[@"type"] isEqual:@"aumu"] && [info[@"manufacturer"] isEqual:@"Pulp"]);
        REQUIRE(wind ? (brass || [subtype isEqual:@"PWwd"]) : [subtype isEqual:@"PBoS"]);
        NSString *pickerClass = wind ? (brass ? @"TrumpetProfilePicker" : @"WoodwindPicker")
                                    : @"PhysicalStudioInstrumentPicker";
        const NSInteger expectedProfiles = wind ? (brass ? 15 : 14) : 8;
        const AudioUnitParameterID dial = wind ? 1 : 4;
        const CGFloat dialY = wind ? 570 : 567;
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
            if (wind)
                REQUIRE(AudioUnitSetParameter(unit, 11, kAudioUnitScope_Global, 0, 0.31f, 0) == noErr);
            id<AUCocoaUIBase> editor = [[viewClass alloc] init];
            NSView *view = [editor uiViewForAudioUnit:unit withSize:NSMakeSize(1280, 800)];
            REQUIRE(view != nil && view.subviews.count > 0);
            REQUIRE(view.frame.size.width == 1280 && view.frame.size.height == 800);
            NSWindow *window = [[NSWindow alloc] initWithContentRect:view.bounds
                styleMask:NSWindowStyleMaskTitled backing:NSBackingStoreBuffered defer:NO];
            window.contentView = view;
            NSPoint knob = [view convertPoint:NSMakePoint(89, view.isFlipped ? dialY : 800 - dialY) toView:nil];
            NSView *studio = [view hitTest:knob];
            REQUIRE([NSStringFromClass(studio.class) isEqualToString:@"VellumApplicationView"]);
            REQUIRE(AudioUnitInitialize(unit) == noErr);
            AudioUnitParameterValue before = 0, after = 0;
            REQUIRE(AudioUnitGetParameter(unit, dial, kAudioUnitScope_Global, 0, &before) == noErr);
            const CGFloat studioY = studio.isFlipped ? dialY : 800 - dialY;
            NSPoint start = [studio convertPoint:NSMakePoint(89, studioY) toView:nil];
            NSPoint end = [studio convertPoint:NSMakePoint(89, studioY + (studio.isFlipped ? -40 : 40)) toView:nil];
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
            REQUIRE(AudioUnitGetParameter(unit, dial, kAudioUnitScope_Global, 0, &after) == noErr);
            REQUIRE(fabsf((after - before) - (wind ? 0.2f : 20.0f)) < (wind ? 0.005f : 0.1f));
            printf("Factory %s, imported dial %.2f -> %.2f\n", factoryClass, before, after);
            if (verify_catalog) {
                NSPopUpButton *picker = instrument_picker(view, pickerClass);
                REQUIRE(picker.numberOfItems == expectedProfiles);
                const NSInteger initial = picker.selectedTag;
                for (NSMenuItem *item in picker.itemArray) {
                    if (item.tag == initial) continue;
                    NSView *previous = studio;
                    REQUIRE([picker selectItemWithTag:item.tag]);
                    REQUIRE([picker sendAction:picker.action to:picker.target]);
                    studio = [view hitTest:knob];
                    REQUIRE(picker.selectedTag == item.tag);
                    REQUIRE(studio != previous &&
                            [NSStringFromClass(studio.class) isEqualToString:@"VellumApplicationView"]);
                    printf("Switched AU editor to %s\n", item.title.UTF8String);
                }
                if (wind) {
                    AudioUnitParameterValue breath = 0;
                    REQUIRE(AudioUnitGetParameter(unit, 11, kAudioUnitScope_Global, 0, &breath) == noErr);
                    REQUIRE(fabsf(breath - 0.31f) < 0.001f);
                    const NSInteger selected = picker.selectedTag;
                    REQUIRE(selected != initial);
                    CFPropertyListRef saved = NULL;
                    UInt32 savedSize = sizeof(saved);
                    REQUIRE(AudioUnitGetProperty(unit, kAudioUnitProperty_ClassInfo, kAudioUnitScope_Global,
                        0, &saved, &savedSize) == noErr && saved != NULL);
                    AudioUnit restoredUnit = NULL;
                    REQUIRE(AudioComponentInstanceNew(component, &restoredUnit) == noErr);
                    REQUIRE(AudioUnitSetProperty(restoredUnit, kAudioUnitProperty_ClassInfo, kAudioUnitScope_Global,
                        0, &saved, sizeof(saved)) == noErr);
                    CFRelease(saved);
                    @autoreleasepool {
                        id<AUCocoaUIBase> restored = [[viewClass alloc] init];
                        NSView *restoredView = [restored uiViewForAudioUnit:restoredUnit withSize:NSMakeSize(1280, 800)];
                        NSPopUpButton *restoredPicker = instrument_picker(restoredView, pickerClass);
                        REQUIRE(restoredPicker && restoredPicker.selectedTag == selected);
                        REQUIRE(AudioUnitGetParameter(restoredUnit, 11, kAudioUnitScope_Global, 0, &breath) == noErr);
                        REQUIRE(fabsf(breath - 0.31f) < 0.001f);
                    }
                    REQUIRE(AudioComponentInstanceDispose(restoredUnit) == noErr);
                    printf("Restored wind profile %ld and host Breath %.2f\n", (long)selected, breath);
                }
                REQUIRE([picker selectItemWithTag:initial]);
                REQUIRE([picker sendAction:picker.action to:picker.target]);
                REQUIRE(picker.selectedTag == initial);
                AudioUnitParameterValue restored = 0;
                REQUIRE(AudioUnitGetParameter(unit, dial, kAudioUnitScope_Global, 0, &restored) == noErr);
                REQUIRE(fabsf(restored - after) < 0.1f);
            }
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
