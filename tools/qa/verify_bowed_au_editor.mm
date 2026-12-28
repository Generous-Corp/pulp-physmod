// Verify the Cocoa editor of an exact AU bundle without installing it.
// clang++ -std=c++20 -fobjc-arc tools/qa/verify_bowed_au_editor.mm -framework Cocoa \
//   -framework AudioUnit -framework AudioToolbox -o build/verify-bowed-au-editor
// build/verify-bowed-au-editor /absolute/path/to/BowedString.component [--catalog|--wind-catalog|--modal|--prepared-piano|--kit|--gong|--va-drum]
#import <Cocoa/Cocoa.h>
#import <objc/runtime.h>
#import <AudioUnit/AUCocoaUIView.h>
#import <AudioUnit/AudioUnit.h>
#import <dlfcn.h>
#include <stdlib.h>
#include <cstdint>
#include <string>
#include <vector>
#include "../../ui/profile_view_identity.hpp"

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

static NSView *studio_view(NSView *view) {
    if ([NSStringFromClass(view.class) isEqualToString:@"VellumApplicationView"]) return view;
    for (NSView *child in view.subviews) {
        NSView *studio = studio_view(child);
        if (studio) return studio;
    }
    return nil;
}

@interface NSView (VellumHostCapture)
- (BOOL)capturePng:(std::vector<std::uint8_t>&)png error:(std::string&)error;
@end

static std::vector<std::uint8_t> capture_studio_png(NSView *view) {
    REQUIRE([view respondsToSelector:@selector(capturePng:error:)]);
    std::vector<std::uint8_t> png;
    std::string error;
    if (![view capturePng:png error:error]) {
        fprintf(stderr, "Could not capture hosted profile: %s\n", error.c_str());
        exit(1);
    }
    REQUIRE(!png.empty());
    return png;
}

static std::vector<std::uint8_t> capture_cello_span(NSView *view, NSString *name) {
    const auto png = capture_studio_png(view);
    NSData *data = [NSData dataWithBytes:png.data() length:png.size()];
    NSString *directory = NSProcessInfo.processInfo.environment[@"PHYSMOD_AU_EDITOR_EVIDENCE"];
    if (directory.length) {
        REQUIRE([[NSFileManager defaultManager] createDirectoryAtPath:directory
            withIntermediateDirectories:YES attributes:nil error:nil]);
        REQUIRE([data writeToFile:[directory stringByAppendingPathComponent:name] atomically:YES]);
    }
    NSBitmapImageRep *image = [NSBitmapImageRep imageRepWithData:data];
    // Match the standalone verifier's span before the moveable bow and bridge.
    constexpr NSInteger x = 365, y = 245, width = 430, height = 80;
    REQUIRE(image && !image.isPlanar && image.bitsPerSample == 8 &&
            image.pixelsWide >= x + width && image.pixelsHigh >= y + height);
    REQUIRE((image.bitsPerPixel == 24 || image.bitsPerPixel == 32) && image.bitmapData);
    const auto stride = image.bitsPerPixel / 8;
    std::vector<std::uint8_t> pixels;
    pixels.reserve(width * height * stride);
    for (NSInteger row = y; row < y + height; ++row) {
        const auto *begin = image.bitmapData + row * image.bytesPerRow + x * stride;
        pixels.insert(pixels.end(), begin, begin + width * stride);
    }
    return pixels;
}

static float render_peak(AudioUnit unit, Float64 *sample_time, unsigned blocks) {
    constexpr UInt32 frames = 512;
    float left[frames], right[frames];
    struct {
        UInt32 count;
        AudioBuffer buffers[2];
    } output = {2, {{1, sizeof(left), left}, {1, sizeof(right), right}}};
    float peak = 0;
    for (unsigned block = 0; block < blocks; ++block) {
        AudioTimeStamp time = {.mSampleTime = *sample_time, .mFlags = kAudioTimeStampSampleTimeValid};
        AudioUnitRenderActionFlags flags = 0;
        output.buffers[0].mDataByteSize = sizeof(left);
        output.buffers[1].mDataByteSize = sizeof(right);
        REQUIRE(AudioUnitRender(unit, &flags, &time, 0, frames, (AudioBufferList *)&output) == noErr);
        const float *channels[] = {static_cast<const float *>(output.buffers[0].mData),
                                   static_cast<const float *>(output.buffers[1].mData)};
        for (unsigned channel = 0; channel < 2; ++channel) {
            for (unsigned i = 0; i < frames; ++i) {
                REQUIRE(isfinite(channels[channel][i]));
                peak = fmaxf(peak, fabsf(channels[channel][i]));
            }
        }
        *sample_time += frames;
    }
    return peak;
}

int main(int argc, char **argv) {
    @autoreleasepool {
        REQUIRE(argc == 2 || argc == 3);
        const BOOL verify_catalog = argc == 3 && strcmp(argv[2], "--catalog") == 0;
        const BOOL modal = argc == 3 && strcmp(argv[2], "--modal") == 0;
        const BOOL piano = argc == 3 && strcmp(argv[2], "--prepared-piano") == 0;
        const BOOL kit = argc == 3 && strcmp(argv[2], "--kit") == 0;
        const BOOL gong = argc == 3 && strcmp(argv[2], "--gong") == 0;
        const BOOL vaDrum = argc == 3 && strcmp(argv[2], "--va-drum") == 0;
        const BOOL percussion = modal || piano || kit || gong || vaDrum;
        const BOOL normalized = modal || gong;
        const BOOL wind = argc == 3 && strcmp(argv[2], "--wind-catalog") == 0;
        REQUIRE(argc == 2 || verify_catalog || percussion || wind);
        NSString *expectedSubtype = modal ? @"PMod" : piano ? @"PPrP" : kit ? @"PKit" : gong ? @"PGng" : vaDrum ? @"PVaD" : @"PBoS";
        AudioUnitParameterID parameter = modal ? 3 : piano ? 19 : kit ? 2 : gong ? 5 : vaDrum ? 0 : wind ? 1 : 4;
        const CGFloat x = piano ? 489 : gong ? 289 : 89;
        const CGFloat y = piano || wind ? 570 : percussion ? 577 : 567;
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyProhibited];
        NSBundle *bundle = [NSBundle bundleWithPath:@(argv[1])];
        REQUIRE(bundle != nil);
        NSString *executable = bundle.executablePath;
        REQUIRE(executable != nil);
        void *image = dlopen(executable.fileSystemRepresentation, RTLD_NOW | RTLD_LOCAL);
        if (!image) {
            fprintf(stderr, "Could not load %s: %s\n", executable.fileSystemRepresentation, dlerror());
            return 1;
        }
        NSDictionary *info = [bundle objectForInfoDictionaryKey:@"AudioComponents"][0];
        AudioComponentFactoryFunction factory = reinterpret_cast<AudioComponentFactoryFunction>(
            dlsym(image, [info[@"factoryFunction"] UTF8String]));
        REQUIRE(factory != NULL);
        NSString *subtype = info[@"subtype"];
        const BOOL brass = wind && [subtype isEqual:@"PTrp"];
        REQUIRE([info[@"type"] isEqual:@"aumu"] && [info[@"manufacturer"] isEqual:@"Pulp"]);
        REQUIRE(wind ? (brass || [subtype isEqual:@"PWwd"]) : [subtype isEqual:expectedSubtype]);
        NSString *pickerClass = wind ? (brass ? @"TrumpetProfilePicker" : @"WoodwindPicker")
                                    : @"PhysicalStudioInstrumentPicker";
        const NSInteger expectedProfiles = wind ? (brass ? 15 : 14) : 8;
        // Register privately to avoid resolving an installed copy by subtype.
        AudioComponentDescription desc = {'aumu', 'PBqa', 'Pulp', 0, 0};
        AudioComponent component = AudioComponentRegister(&desc, CFSTR("Physical Studio QA"), 1, factory);
        REQUIRE(component != NULL);
        AudioUnit unit = NULL;
        REQUIRE(AudioComponentInstanceNew(component, &unit) == noErr);
        UInt32 size = 0;
        REQUIRE(AudioUnitGetPropertyInfo(unit, kAudioUnitProperty_CocoaUI, kAudioUnitScope_Global, 0, &size, NULL) == noErr);
        REQUIRE(size >= sizeof(AudioUnitCocoaViewInfo));
        AudioUnitCocoaViewInfo *viewInfo = static_cast<AudioUnitCocoaViewInfo *>(calloc(1, size));
        REQUIRE(viewInfo != NULL);
        REQUIRE(AudioUnitGetProperty(unit, kAudioUnitProperty_CocoaUI, kAudioUnitScope_Global, 0, viewInfo, &size) == noErr);
        NSBundle *viewBundle = [NSBundle bundleWithURL:(__bridge NSURL *)viewInfo->mCocoaAUViewBundleLocation];
        REQUIRE([viewBundle.bundlePath isEqualToString:bundle.bundlePath]);
        Class viewClass = [viewBundle classNamed:(__bridge NSString *)viewInfo->mCocoaAUViewClass[0]];
        REQUIRE(viewClass != Nil);
        const char *factoryClass = class_getName(viewClass);
        REQUIRE(strstr(factoryClass, "ContractViewFactory") != NULL);
        @autoreleasepool {
            if (percussion || verify_catalog) {
                AudioStreamBasicDescription format = {
                    .mSampleRate = 48000, .mFormatID = kAudioFormatLinearPCM,
                    .mFormatFlags = static_cast<AudioFormatFlags>(kAudioFormatFlagsNativeFloatPacked) |
                                    kAudioFormatFlagIsNonInterleaved,
                    .mBytesPerPacket = sizeof(float), .mFramesPerPacket = 1,
                    .mBytesPerFrame = sizeof(float), .mChannelsPerFrame = 2, .mBitsPerChannel = 32,
                };
                REQUIRE(AudioUnitSetProperty(unit, kAudioUnitProperty_StreamFormat, kAudioUnitScope_Output,
                    0, &format, sizeof(format)) == noErr);
                REQUIRE(AudioUnitInitialize(unit) == noErr);
            }
            if (percussion) {
                REQUIRE(AudioUnitSetParameter(unit, parameter, kAudioUnitScope_Global, 0,
                    normalized ? 0.3f : 30.0f, 0) == noErr);
            }
            if (wind)
                REQUIRE(AudioUnitSetParameter(unit, 11, kAudioUnitScope_Global, 0, 0.31f, 0) == noErr);
            id<AUCocoaUIBase> editor = [[viewClass alloc] init];
            NSView *view = [editor uiViewForAudioUnit:unit withSize:NSMakeSize(1280, 800)];
            REQUIRE(view != nil && view.subviews.count > 0);
            NSView *studio = studio_view(view);
            REQUIRE(studio != nil);
            REQUIRE(studio.bounds.size.width == 1280 && studio.bounds.size.height == 800);
            REQUIRE(view.bounds.size.width >= 640 && view.bounds.size.width <= 1280);
            REQUIRE(view.bounds.size.height >= 400 && view.bounds.size.height <= 800);
            NSWindow *window = [[NSWindow alloc] initWithContentRect:view.bounds
                styleMask:NSWindowStyleMaskTitled backing:NSBackingStoreBuffered defer:NO];
            window.title = @"Host project";
            window.contentView = view;
            if (!percussion && !verify_catalog) REQUIRE(AudioUnitInitialize(unit) == noErr);
            AudioUnitParameterValue before = 0, after = 0;
            REQUIRE(AudioUnitGetParameter(unit, parameter, kAudioUnitScope_Global, 0, &before) == noErr);
            NSPoint start = [studio convertPoint:NSMakePoint(x, y) toView:nil];
            NSPoint end = [studio convertPoint:NSMakePoint(x, y - 40) toView:nil];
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
            REQUIRE(AudioUnitGetParameter(unit, parameter, kAudioUnitScope_Global, 0, &after) == noErr);
            if (percussion) {
                const float seed = normalized ? 0.3f : 30.0f;
                const float scale = normalized ? 1.0f : 100.0f;
                REQUIRE(fabsf(before - seed) < 0.001f * scale);
                REQUIRE((after - before) / scale > 0.15f && (after - before) / scale < 0.3f);
                Float64 sample_time = 0;
                REQUIRE(render_peak(unit, &sample_time, 1) < 0.001f);
                const NSPoint strike_point = modal ? NSMakePoint(289, 106) :
                    piano ? NSMakePoint(430, 162.4) : gong ? NSMakePoint(537, 310) :
                    vaDrum ? NSMakePoint(640, 278) : NSMakePoint(677, 368);
                const NSPoint strike = [studio convertPoint:strike_point toView:nil];
                REQUIRE([view hitTest:strike] == studio);
                [studio mouseDown:mouse(NSEventTypeLeftMouseDown, strike)];
                [studio mouseUp:mouse(NSEventTypeLeftMouseUp, strike)];
                const float peak = render_peak(unit, &sample_time, 8);
                REQUIRE(peak > 0.01f && peak < 1.0f);
                printf("Imported %s strike produced peak %.5f in an offline AU render\n",
                    subtype.UTF8String, peak);
            } else {
                REQUIRE(fabsf((after - before) - (wind ? 0.2f : 20.f)) < (wind ? 0.005f : 0.1f));
            }
            printf("Factory %s, %s parameter %u %.2f -> %.2f\n",
                factoryClass, subtype.UTF8String, (unsigned)parameter, before, after);
            if (verify_catalog || wind) {
                NSPopUpButton *picker = instrument_picker(view, pickerClass);
                REQUIRE(picker.numberOfItems == expectedProfiles);
                const pulp::examples::ProfileViewIdentity original(studio, picker);
                REQUIRE(original.preserved(studio, picker));
                auto previousFrame = capture_studio_png(studio);
                const auto selectProfile = [&](NSInteger tag) {
                    const bool changed = picker.selectedTag != tag;
                    if (wind) {
                        REQUIRE([picker selectItemWithTag:tag]);
                        REQUIRE([picker sendAction:picker.action to:picker.target]);
                    } else {
                        NSMenuItem *item = [picker.menu itemWithTag:tag];
                        REQUIRE(item != nil);
                        REQUIRE([NSApp sendAction:item.action to:item.target from:item]);
                    }
                    REQUIRE(picker.selectedTag == tag);
                    REQUIRE([window.title isEqual:@"Host project"]);
                    REQUIRE(original.preserved(studio_view(view), instrument_picker(view, pickerClass)));
                    REQUIRE([view hitTest:start] == studio);
                    if (changed) {
                        auto frame = capture_studio_png(studio);
                        REQUIRE(frame != previousFrame);
                        previousFrame.swap(frame);
                    }
                };
                const NSInteger initial = picker.selectedTag;
                for (NSMenuItem *item in picker.itemArray) {
                    if (item.tag == initial) continue;
                    selectProfile(item.tag);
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
                selectProfile(initial);
                REQUIRE(picker.selectedTag == initial);
                AudioUnitParameterValue restored = 0;
                REQUIRE(AudioUnitGetParameter(unit, parameter, kAudioUnitScope_Global, 0, &restored) == noErr);
                REQUIRE(fabsf(restored - after) < 0.1f);

                if (verify_catalog) {
                    selectProfile(0); // solo cello
                    // Exercise the actual AU view's host-driven size path before
                    // hitting the stage through the resulting AppKit transform.
                    [window setContentSize:NSMakeSize(960, 600)];
                    REQUIRE(fabs(NSWidth(view.bounds) - 960) < 0.5 &&
                            fabs(NSHeight(view.bounds) - 600) < 0.5);
                    NSRect fitted = [studio convertRect:studio.bounds toView:view];
                    REQUIRE(fabs(NSWidth(fitted) - 960) < 0.5 && fabs(NSHeight(fitted) - 600) < 0.5);
                    NSString *snapshotPath = [bundle pathForResource:@"physical-studio.snapshot" ofType:@"json"];
                    NSData *snapshotBytes = snapshotPath ? [NSData dataWithContentsOfFile:snapshotPath] : nil;
                    REQUIRE(snapshotBytes != nil);
                    NSDictionary *snapshot = [NSJSONSerialization JSONObjectWithData:snapshotBytes options:0 error:nil];
                    NSArray *contact = snapshot[@"state"][@"model"][@"stageContacts"][@"bow"];
                    NSPoint bow = NSMakePoint(800, 267);
                    if (contact) {
                        REQUIRE([contact isKindOfClass:NSArray.class] && contact.count == 2);
                        bow = NSMakePoint([contact[0] doubleValue], [contact[1] doubleValue]);
                    }
                    const NSPoint grip = [studio convertPoint:bow toView:nil];
                    REQUIRE([view hitTest:grip] == studio);
                    Float64 sample_time = 0;
                    REQUIRE(render_peak(unit, &sample_time, 1) < 0.001f);
                    const auto resting = capture_cello_span(studio, @"cello-rest.png");
                    [studio mouseDown:mouse(NSEventTypeLeftMouseDown, grip)];
                    NSPoint dragged = grip;
                    for (unsigned step = 1; step <= 3; ++step) {
                        dragged = [studio convertPoint:NSMakePoint(bow.x + 12 * step, bow.y + 12 * step) toView:nil];
                        [studio mouseDragged:mouse(NSEventTypeLeftMouseDragged, dragged)];
                        const float peak = render_peak(unit, &sample_time, 12);
                        REQUIRE(peak > 0.001f && peak < 1.0f);
                    }
                    [NSRunLoop.currentRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.08]];
                    REQUIRE(capture_cello_span(studio, @"cello-vibrating.png") != resting);
                    [studio mouseUp:mouse(NSEventTypeLeftMouseUp, dragged)];
                    REQUIRE(capture_cello_span(studio, @"cello-released.png") == resting);
                    (void)render_peak(unit, &sample_time, 750);
                    REQUIRE(render_peak(unit, &sample_time, 16) < 0.001f);
                    puts("Imported Cello bow at 960x600 sounded across three drags; strings moved and returned exactly on release");
                }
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
